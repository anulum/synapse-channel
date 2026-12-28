# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — shared blackboard: the task plan and the progress stream
"""Shared blackboard for the Synapse hub: a task ledger and a progress ledger.

The blackboard is the team's shared plan, kept separate from the lease registry
in :mod:`synapse_channel.core.state`. A :class:`LedgerTask` *declares* a unit of work
— its title, description, and dependencies — so any agent can read the board and
pick something ready to do; a :class:`~synapse_channel.core.state.TaskClaim` is the
*lease* on actually doing it. The two share a ``task_id`` namespace but stay
independent: a task can sit on the board with no claim, and an ad-hoc claim can
exist with no board entry, so the simple claim flow keeps working untouched.

* **Task ledger** (:attr:`Blackboard.tasks`) — the plan: declared tasks with a
  coarse planning ``status`` (``open``/``in_progress``/``blocked``/``done``/
  ``cancelled``) and a dependency edge set. Dependency cycles are refused so the
  plan stays a DAG and :meth:`Blackboard.ready_tasks` is well-defined.
* **Progress ledger** (:attr:`Blackboard.progress`) — an append-only, bounded
  stream of structured progress notes (``note``/``blocked``/``assessment``) that
  a supervisor can read to spot stalls, distinct from human-facing chat.

The blackboard is transport-agnostic and synchronous: the hub owns one instance
and mutates it from its event loop, with injectable ``now`` for deterministic
tests.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from synapse_channel.core.assignment_origin import AssignmentOrigin
from synapse_channel.core.identity_namespace import project_of
from synapse_channel.core.owned_index import OwnedWorkIndex
from synapse_channel.core.pending_index import (
    PendingRecipientIndex,
    assignment_key,
    scoped_owner,
    task_scope_agrees,
)
from synapse_channel.core.plan_spine import PlanSpine, spine_from_frame

LEDGER_TASK_STATUSES = frozenset({"open", "in_progress", "blocked", "done", "cancelled"})
"""Allowed planning statuses for a :class:`LedgerTask`."""

DEFAULT_LEDGER_TASK_STATUS = "open"
"""Status a freshly declared task starts in."""

PROGRESS_KINDS = frozenset(
    {"note", "blocked", "assessment", "usage", "approval", "evidence", "verdict", "correction"}
)
"""Allowed kinds for a :class:`ProgressNote`.

``evidence``, ``verdict`` and ``correction`` carry the canonical bodies of
:mod:`synapse_channel.core.verdict_records`; the hub validates and authorises
them before they are appended.

``usage`` marks an opt-in model cost/token record whose text body follows the
canonical accounting format (see :mod:`synapse_channel.core.accounting`).
``approval`` marks a human-in-the-loop approval request or decision whose text
body follows the canonical approval format (see
:mod:`synapse_channel.core.approvals`).
"""

DEFAULT_MAX_PROGRESS = 5000
"""Default cap on retained progress notes before the oldest are dropped."""

DEFAULT_MAX_PROGRESS_PER_AUTHOR = 1000
"""Default cap on retained progress notes per author."""

DEFAULT_MAX_PROGRESS_PER_TASK = 1000
"""Default cap on retained progress notes per task."""

MAX_PROGRESS_NOTE_BYTES = 1024 * 1024
"""The longest progress-note text the hub accepts, in UTF-8 bytes.

A longer note is refused, never trimmed. The hub, the Python SDK and the
commands that post notes all check this one bound. It equals the default frame
limit, so raising a hub's frame limit (``--max-msg-bytes``) does not let notes
grow with it. It holds every verdict record within its own limits (1,024 inputs
and 1,024 acknowledged corrections) and an evidence manifest of about 15,000
members; the largest note a working installation had journalled was about
16 KiB.
"""

TERMINAL_LEDGER_STATUSES = frozenset({"done", "cancelled"})
"""Planning statuses that satisfy a dependency edge (the task is finished)."""


def progress_note_refusal(text: str) -> str | None:
    """Return why ``text`` is too long for a progress note, or ``None`` when it fits.

    Parameters
    ----------
    text : str
        The note's text as it would be posted.

    Returns
    -------
    str | None
        The refusal naming :data:`MAX_PROGRESS_NOTE_BYTES`, or ``None``.
    """
    # The journal keeps half of a UTF-16 pair as an escape, so it is counted, not refused.
    if len(text.encode("utf-8", errors="surrogatepass")) > MAX_PROGRESS_NOTE_BYTES:
        return f"progress note text exceeds {MAX_PROGRESS_NOTE_BYTES} UTF-8 bytes"
    return None


@dataclass
class LedgerTask:
    """A declared unit of work on the shared plan.

    Attributes
    ----------
    task_id : str
        Stable identifier, shared with any claim taken on the task.
    title : str
        Short human-readable name of the work.
    created_at : float
        Wall-clock seconds when the task was first declared.
    updated_at : float
        Wall-clock seconds when the task was last changed.
    description : str, default=""
        Optional longer description or acceptance notes.
    depends_on : tuple[str, ...], default=()
        Task ids that must reach a terminal status before this task is ready.
    status : str, default=DEFAULT_LEDGER_TASK_STATUS
        Coarse planning status from :data:`LEDGER_TASK_STATUSES`.
    suggested_owner : str, default=""
        Optional agent name proposed to take the task; advisory only.
    project : str, default=""
        Optional project namespace the task belongs to. ``""`` means unscoped
        (legacy); an unscoped task is never eligible for automated dispatch.
    version : int, default=1
        Monotonic mutation counter: ``1`` at declaration, ``+1`` on every
        accepted re-declare or update. Enables compare-and-set via
        ``expected_version``.
    created_by : str, default=""
        Agent that first declared the task.
    assignment_origin : AssignmentOrigin | None, default=None
        Trusted event-only recovery provenance, excluded from public task dictionaries.
    plan_item : str, default=""
        Opaque plan reference. Empty means this task has no spine, and the
        public dictionary omits it.
    registration_sha256 : str, default=""
        Registration digest paired with ``plan_item``. Empty when unset.
        The pair is immutable once both are written.
    """

    task_id: str
    title: str
    created_at: float
    updated_at: float
    description: str = ""
    depends_on: tuple[str, ...] = ()
    status: str = DEFAULT_LEDGER_TASK_STATUS
    suggested_owner: str = ""
    project: str = ""
    version: int = 1
    created_by: str = ""
    assignment_origin: AssignmentOrigin | None = None
    plan_item: str = ""
    registration_sha256: str = ""

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable snapshot of this task.

        A task with no plan item keeps the historical field set. A written
        spine adds ``plan_item`` and ``registration_sha256``.
        """
        snapshot = {
            "task_id": self.task_id,
            "title": self.title,
            "description": self.description,
            "depends_on": list(self.depends_on),
            "status": self.status,
            "suggested_owner": self.suggested_owner,
            "project": self.project,
            "version": self.version,
            "created_by": self.created_by,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }
        if self.plan_item:
            snapshot["plan_item"] = self.plan_item
        if self.registration_sha256:
            snapshot["registration_sha256"] = self.registration_sha256
        return snapshot


@dataclass
class ProgressNote:
    """One structured entry in the append-only progress ledger.

    Attributes
    ----------
    task_id : str
        Task the note concerns; ``""`` for a board-wide note.
    author : str
        Agent that posted the note.
    kind : str
        One of :data:`PROGRESS_KINDS`.
    text : str
        Free-form body of the note.
    posted_at : float, default=field(default_factory=time.time)
        Wall-clock seconds when the note was posted.
    """

    task_id: str
    author: str
    kind: str
    text: str
    posted_at: float = field(default_factory=time.time)

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable snapshot of this note."""
        return {
            "task_id": self.task_id,
            "author": self.author,
            "kind": self.kind,
            "text": self.text,
            "posted_at": self.posted_at,
        }


def _clean_depends_on(task_id: str, depends_on: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    """Normalise a dependency list: strip, drop blanks, self, and duplicates."""
    seen: dict[str, None] = {}
    for raw in depends_on:
        dep = str(raw).strip()
        if dep and dep != task_id:
            seen.setdefault(dep, None)
    return tuple(seen)


def created_scope(project: str, default_project: str) -> str:
    """Return the scope stored when a task is created.

    An explicit project wins. Otherwise the create-only default is used.
    Both empty leaves the task unscoped.
    """
    scope = project.strip()
    return scope or default_project.strip()


def _author_project(author: str) -> str:
    """Return the caller's project namespace when ``author`` is ``PROJECT/seat``."""
    candidate = str(author or "")
    if candidate.strip() != candidate:
        return ""
    prefix, separator, rest = candidate.partition("/")
    if not (separator and prefix and rest):
        return ""
    return project_of(candidate)


def _project_scope_refusal(task_id: str, scope: str, author: str) -> str | None:
    """Refuse a non-empty ``scope`` that disagrees with ``task_id`` or ``author``.

    A namespaced identifier ``P/...`` may be scoped only to ``P``. A bare
    identifier (no ``/``) may be scoped only to a namespaced caller's own
    project (``P/seat``); a bare caller cannot scope a bare identifier.
    """
    if not scope:
        return None
    if "/" in task_id:
        if not task_scope_agrees(task_id, scope):
            return (
                f"Task '{task_id}' project conflict: namespaced task id "
                f"disagrees with project '{scope}'."
            )
        return None
    caller_project = _author_project(author)
    if not caller_project or caller_project != scope:
        return (
            f"Task '{task_id}' project conflict: bare task id may be scoped "
            f"only to caller project (cannot scope to '{scope}')."
        )
    return None


def _resolve_update_project(
    task_id: str, current: str, project: str | None, author: str
) -> tuple[str | None, str | None]:
    """Validate an update's ``project`` argument under set-once and namespace rules."""
    if project is None:
        return None, None
    scope = project.strip()
    if current and scope != current:
        if not scope:
            return None, (
                f"Task '{task_id}' project conflict: already scoped to "
                f"'{current}', cannot clear scope."
            )
        return None, (
            f"Task '{task_id}' project conflict: already scoped to "
            f"'{current}', cannot re-scope to '{scope}'."
        )
    if scope:
        conflict = _project_scope_refusal(task_id, scope, author)
        if conflict is not None:
            return None, conflict
    return (scope if scope and not current else None), None


class Blackboard:
    """The team's shared plan: a task ledger plus an append-only progress stream.

    The board is single-threaded and synchronous; the hub owns one instance and
    mutates it from its event loop. Posting a task is an upsert — the same id
    re-declares the task and replaces its planning fields — so a planner can
    refine the plan idempotently.

    Parameters
    ----------
    max_progress : int, default=DEFAULT_MAX_PROGRESS
        Maximum progress notes retained; the oldest are dropped beyond this
        bound so the stream cannot grow without limit. Clamped up to ``1``.
        Defaults to :data:`DEFAULT_MAX_PROGRESS`.
    max_progress_per_author : int, default=DEFAULT_MAX_PROGRESS_PER_AUTHOR
        Maximum progress notes retained for one author. Clamped up to ``1``.
        Defaults to :data:`DEFAULT_MAX_PROGRESS_PER_AUTHOR`.
    max_progress_per_task : int, default=DEFAULT_MAX_PROGRESS_PER_TASK
        Maximum progress notes retained for one task id. Clamped up to ``1``.
        Defaults to :data:`DEFAULT_MAX_PROGRESS_PER_TASK`.
    """

    def __init__(
        self,
        max_progress: int = DEFAULT_MAX_PROGRESS,
        *,
        max_progress_per_author: int = DEFAULT_MAX_PROGRESS_PER_AUTHOR,
        max_progress_per_task: int = DEFAULT_MAX_PROGRESS_PER_TASK,
    ) -> None:
        self.tasks: dict[str, LedgerTask] = {}
        self.pending_assignments = PendingRecipientIndex()
        self.owned_tasks = OwnedWorkIndex("tasks")
        self.progress: list[ProgressNote] = []
        self.max_progress = max(int(max_progress), 1)
        self.max_progress_per_author = max(int(max_progress_per_author), 1)
        self.max_progress_per_task = max(int(max_progress_per_task), 1)

    def publish_from(self, candidate: Blackboard) -> None:
        """Publish one fully prepared board candidate without changing this identity."""
        if not isinstance(candidate, Blackboard):
            raise TypeError("blackboard candidate must be a Blackboard")
        self.tasks = candidate.tasks
        self.pending_assignments = candidate.pending_assignments
        self.owned_tasks = candidate.owned_tasks
        self.progress = candidate.progress

    def _index_task(self, task: LedgerTask, *, current_assignment: bool = False) -> None:
        """Keep provenance and the recipient index in the same board mutation."""
        origin = task.assignment_origin
        if current_assignment or origin is None:
            origin = AssignmentOrigin(task.suggested_owner, task.version, False)
            task.assignment_origin = origin
        if origin.owner != task.suggested_owner or origin.anchor > task.version:
            raise ValueError("assignment origin does not match its task")
        if task.status not in ("done", "cancelled") and task.suggested_owner:
            project = (
                task.project if task.project and task.task_id.startswith(task.project + "/") else ""
            )
            self.owned_tasks.set(task.task_id, task.suggested_owner, project)
        else:
            self.owned_tasks.remove(task.task_id)
        if (
            origin.legacy
            and task.status not in ("done", "cancelled")
            and scoped_owner(task.task_id, task.suggested_owner, task.project)
        ):
            self.pending_assignments.set(
                task.task_id,
                task.suggested_owner,
                assignment_key("tasks", task.task_id, task.suggested_owner, origin.anchor),
            )
        else:
            self.pending_assignments.remove(task.task_id)

    def restore_task(self, task: LedgerTask, *, notification_recorded: bool = False) -> None:
        """Restore durable provenance or retain unknown historical pending work.

        Parameters
        ----------
        task : LedgerTask
            Decoded native task snapshot. Missing provenance is historical only
            when no trusted activity notification covers its assignment.
        notification_recorded : bool, default=False
            Whether the original event already carries a valid directed pointer.
            A version-one task created by its recipient is known self-work.
        """
        previous = self.tasks.get(task.task_id)
        if task.assignment_origin is None:
            if notification_recorded:
                task.assignment_origin = AssignmentOrigin(task.suggested_owner, task.version, False)
            elif previous is not None and previous.suggested_owner == task.suggested_owner:
                task.assignment_origin = previous.assignment_origin
            if task.assignment_origin is None:
                task.assignment_origin = AssignmentOrigin(
                    task.suggested_owner,
                    task.version,
                    not (
                        notification_recorded
                        or (task.version == 1 and task.created_by == task.suggested_owner)
                    ),
                )
        self._index_task(task)
        self.tasks[task.task_id] = task

    def prepare_plan_spine(
        self, task_id: str, frame: Mapping[str, Any]
    ) -> tuple[PlanSpine | None, str | None]:
        """Return the spine ``frame`` would write, without changing the board.

        Parameters
        ----------
        task_id : str
            Task the frame names.
        frame : Mapping[str, Any]
            Declared fields. Spine keys that are absent leave the pair as it is.

        Returns
        -------
        tuple[PlanSpine | None, str | None]
            The spine to store after a successful write, ``(None, None)`` when
            the frame leaves the pair untouched, or ``(None, reason)`` when
            the write must be refused.
        """
        existing = self.tasks.get(task_id.strip())
        current_item = existing.plan_item if existing is not None else ""
        current_digest = existing.registration_sha256 if existing is not None else ""
        return spine_from_frame(
            task_id.strip(),
            frame,
            current_item=current_item,
            current_digest=current_digest,
        )

    def remember_plan_spine(self, task_id: str, spine: PlanSpine) -> None:
        """Store ``spine`` on a task this board already holds.

        Parameters
        ----------
        task_id : str
            Task created or updated by the same write.
        spine : PlanSpine
            Pair this write accepted. It does not bump the task version.
        """
        task = self.tasks[task_id.strip()]
        task.plan_item = spine.plan_item
        task.registration_sha256 = spine.registration_sha256

    def post_task(
        self,
        *,
        task_id: str,
        title: str,
        author: str,
        description: str = "",
        depends_on: tuple[str, ...] | list[str] = (),
        suggested_owner: str = "",
        project: str = "",
        default_project: str = "",
        expected_version: int | None = None,
        now: float | None = None,
    ) -> tuple[bool, str]:
        """Declare or re-declare a task on the plan (an upsert).

        Parameters
        ----------
        task_id : str
            Id of the task; required, whitespace-stripped.
        title : str
            Short name of the task; required, whitespace-stripped.
        author : str
            Agent declaring the task; recorded as ``created_by`` on first post.
        description : str, default=""
            Longer description.
        depends_on : tuple[str, ...] | list[str], default=()
            Prerequisite task ids; self-references and duplicates are dropped.
        suggested_owner : str, default=""
            Advisory proposed owner.
        project : str, default=""
            Project namespace. On a first declaration ``""`` leaves the task
            unscoped unless ``default_project`` is set; on a re-declaration
            ``""`` keeps the existing scope, and a non-empty value conflicting
            with an already-scoped task is refused (fail-closed against
            accidental re-scoping).
        default_project : str, default=""
            Namespace used only when the task is created and ``project`` is
            empty. A re-declaration ignores it.
        expected_version : int | None, default=None
            Compare-and-set guard: when given, the mutation is refused unless
            the task's current ``version`` equals it (a missing task counts as
            version ``0``).
        now : float | None, default=None
            Override for the current wall-clock time, in seconds.

        Returns
        -------
        tuple[bool, str]
            ``(True, message)`` on success, ``(False, reason)`` when the id or
            title is missing, the dependencies would form a cycle, the project
            scope conflicts, or the version check fails.
        """
        tid = task_id.strip()
        name = title.strip()
        if not tid:
            return False, "Task ID is required."
        if not name:
            return False, "Task title is required."

        deps = _clean_depends_on(tid, depends_on)
        if self._would_cycle(tid, deps):
            return False, f"Task '{tid}' dependencies would form a cycle."

        ts = time.time() if now is None else float(now)
        scope = project.strip()
        existing = self.tasks.get(tid)
        current_version = existing.version if existing is not None else 0
        if expected_version is not None and expected_version != current_version:
            return False, (
                f"Task '{tid}' version conflict: expected v{expected_version}, "
                f"board has v{current_version}."
            )
        if existing is None:
            effective_scope = created_scope(project, default_project)
            conflict = _project_scope_refusal(tid, effective_scope, author)
            if conflict is not None:
                return False, conflict
            self.tasks[tid] = LedgerTask(
                task_id=tid,
                title=name,
                created_at=ts,
                updated_at=ts,
                description=description.strip(),
                depends_on=deps,
                suggested_owner=suggested_owner.strip(),
                project=effective_scope,
                created_by=author,
            )
            self._index_task(self.tasks[tid], current_assignment=True)
            return True, f"Task '{tid}' declared by {author}."

        if scope and existing.project and scope != existing.project:
            return False, (
                f"Task '{tid}' project conflict: already scoped to "
                f"'{existing.project}', cannot re-scope to '{scope}'."
            )
        if scope:
            conflict = _project_scope_refusal(tid, scope, author)
            if conflict is not None:
                return False, conflict
        changed_owner = existing.suggested_owner != suggested_owner.strip()
        existing.title = name
        existing.description = description.strip()
        existing.depends_on = deps
        existing.suggested_owner = suggested_owner.strip()
        if scope:
            existing.project = scope
        existing.version += 1
        existing.updated_at = ts
        self._index_task(existing, current_assignment=changed_owner)
        return True, f"Task '{tid}' re-declared by {author}."

    def update_task(
        self,
        task_id: str,
        *,
        status: str | None = None,
        suggested_owner: str | None = None,
        project: str | None = None,
        author: str = "",
        expected_version: int | None = None,
        now: float | None = None,
    ) -> tuple[bool, str]:
        """Change a declared task's planning status, owner, or initial project scope.

        Parameters
        ----------
        task_id : str
            Identifier of the task to update.
        status : str | None, default=None
            New planning status; must be in :data:`LEDGER_TASK_STATUSES`.
        suggested_owner : str | None, default=None
            Replacement advisory owner (``""`` clears it).
        project : str | None, default=None
            Initial project scope for a previously unscoped task. Once a task
            carries a non-empty project, changing or clearing it is refused.
        author : str, default=""
            Calling identity; required to be ``P/seat`` matching ``project``
            when scoping a bare task identifier.
        expected_version : int | None, default=None
            Compare-and-set guard: when given, the update is refused unless the
            task's current ``version`` equals it.
        now : float | None, default=None
            Override for the current wall-clock time, in seconds.

        Returns
        -------
        tuple[bool, str]
            ``(True, message)`` on success, ``(False, reason)`` when the task is
            unknown, the status is not a recognised planning status, the project
            scope conflicts, or the version check fails.
        """
        tid = task_id.strip()
        task = self.tasks.get(tid)
        if task is None:
            return False, f"Task '{tid}' is not on the board."
        if status is not None and status not in LEDGER_TASK_STATUSES:
            return False, f"Unknown ledger status '{status}'."
        if expected_version is not None and expected_version != task.version:
            return False, (
                f"Task '{tid}' version conflict: expected v{expected_version}, "
                f"board has v{task.version}."
            )

        new_project, project_conflict = _resolve_update_project(tid, task.project, project, author)
        if project_conflict is not None:
            return False, project_conflict

        previous_owner, previous_status = task.suggested_owner, task.status
        if status is not None:
            task.status = status
        if suggested_owner is not None:
            task.suggested_owner = suggested_owner.strip()
        if new_project is not None:
            task.project = new_project
        task.version += 1
        task.updated_at = time.time() if now is None else float(now)
        self._index_task(
            task,
            current_assignment=(
                previous_owner != task.suggested_owner
                or (
                    previous_status in ("done", "cancelled")
                    and task.status not in ("done", "cancelled")
                )
            ),
        )
        return True, f"Task '{tid}' plan updated."

    def post_progress(
        self,
        *,
        task_id: str,
        author: str,
        text: str,
        kind: str = "note",
        now: float | None = None,
    ) -> tuple[bool, ProgressNote | str]:
        """Append a structured progress note, dropping the oldest past the bound.

        Parameters
        ----------
        task_id : str
            Task the note concerns; ``""`` for a board-wide note.
        author : str
            Agent posting the note.
        text : str
            Body of the note.
        kind : str, default="note"
            One of :data:`PROGRESS_KINDS`. Defaults to ``"note"``.
        now : float | None, default=None
            Override for the current wall-clock time, in seconds.

        Returns
        -------
        tuple[bool, ProgressNote | str]
            ``(True, note)`` on success, ``(False, reason)`` for an unknown kind.
        """
        if kind not in PROGRESS_KINDS:
            return False, f"Unknown progress kind '{kind}'."
        ts = time.time() if now is None else float(now)
        return True, self._append(
            ProgressNote(task_id=task_id.strip(), author=author, kind=kind, text=text, posted_at=ts)
        )

    def note(
        self, *, task_id: str, author: str, text: str, now: float | None = None
    ) -> ProgressNote:
        """Append a plain ``note``-kind progress entry, returning it directly.

        A convenience over :meth:`post_progress` for callers that always use the
        ``note`` kind (so the kind cannot be rejected) and want the appended
        :class:`ProgressNote` without unpacking a result tuple.

        Parameters
        ----------
        task_id : str
            Task the note concerns; ``""`` for a board-wide note.
        author : str
            Agent posting the note.
        text : str
            Body of the note.
        now : float | None, default=None
            Override for the current wall-clock time, in seconds.

        Returns
        -------
        ProgressNote
            The appended note.
        """
        ts = time.time() if now is None else float(now)
        return self._append(
            ProgressNote(
                task_id=task_id.strip(), author=author, kind="note", text=text, posted_at=ts
            )
        )

    def _append(self, note: ProgressNote) -> ProgressNote:
        """Append a note, dropping the oldest beyond each bound, and return it."""
        self.progress.append(note)
        self._drop_oldest_matching(lambda _candidate: True, self.max_progress)
        self._drop_oldest_matching(
            lambda candidate: candidate.author == note.author,
            self.max_progress_per_author,
        )
        self._drop_oldest_matching(
            lambda candidate: candidate.task_id == note.task_id,
            self.max_progress_per_task,
        )
        return note

    def restore_progress(self, note: ProgressNote) -> ProgressNote:
        """Restore one persisted progress note while applying retention bounds.

        Parameters
        ----------
        note : ProgressNote
            Persisted note to insert into the retained progress stream.

        Returns
        -------
        ProgressNote
            The restored note.
        """
        return self._append(note)

    def _drop_oldest_matching(
        self, predicate: Callable[[ProgressNote], bool], max_count: int
    ) -> None:
        """Drop oldest retained notes matching ``predicate`` until under ``max_count``."""
        matching_indexes = [
            index for index, candidate in enumerate(self.progress) if predicate(candidate)
        ]
        excess = len(matching_indexes) - max_count
        if excess <= 0:
            return
        drop_indexes = set(matching_indexes[:excess])
        self.progress = [
            note for index, note in enumerate(self.progress) if index not in drop_indexes
        ]

    def blocking_dependencies(self, task_id: str) -> list[str]:
        """Return the unmet dependencies of a task, in declaration order.

        A dependency is unmet when the prerequisite is absent from the board or
        has not reached a terminal status. Returns an empty list for an unknown
        task.

        Parameters
        ----------
        task_id : str
            Identifier of the task to inspect.

        Returns
        -------
        list[str]
            Task ids that still block this task.
        """
        task = self.tasks.get(task_id.strip())
        if task is None:
            return []
        blocking: list[str] = []
        for dep in task.depends_on:
            other = self.tasks.get(dep)
            if other is None or other.status not in TERMINAL_LEDGER_STATUSES:
                blocking.append(dep)
        return blocking

    def ready_tasks(self) -> list[LedgerTask]:
        """Return open tasks whose every dependency has reached a terminal status.

        Returns
        -------
        list[LedgerTask]
            Tasks with planning status ``open`` and no blocking dependency,
            sorted by ``task_id``.
        """
        ready = [
            task
            for task in self.tasks.values()
            if task.status == "open" and not self.blocking_dependencies(task.task_id)
        ]
        return sorted(ready, key=lambda t: t.task_id)

    def _would_cycle(self, task_id: str, depends_on: tuple[str, ...]) -> bool:
        """Return whether giving ``task_id`` these dependencies closes a cycle.

        Walks the existing dependency graph from each proposed dependency; a
        cycle exists if any walk reaches ``task_id`` again. Dependencies on tasks
        not yet on the board cannot close a cycle and are ignored by the walk.
        """
        stack = list(depends_on)
        seen: set[str] = set()
        while stack:
            current = stack.pop()
            if current == task_id:
                return True
            if current in seen:
                continue
            seen.add(current)
            other = self.tasks.get(current)
            if other is not None:
                stack.extend(other.depends_on)
        return False

    def snapshot(self, *, task_cap: int | None = None) -> dict[str, Any]:
        """Return a consistent view of the plan and the recent progress stream.

        Parameters
        ----------
        task_cap : int | None, default=None
            When set, bound the served ``tasks`` list (floored at ``1``):
            every live task is kept ahead of any terminal one, the newest
            ``updated_at`` wins inside each class when trimming, and the
            reply carries ``total_tasks`` and ``truncated`` so a consumer
            sees the bound instead of mistaking the page for the whole
            plan. ``ready`` always lists every ready id — ids are cheap,
            the task bodies are what outgrow a frame. ``None`` serves the
            full board unchanged.

        Returns
        -------
        dict[str, Any]
            Mapping with ``tasks`` (sorted by id), ``ready`` (ready task
            ids), and ``progress`` (the retained notes in order); under a
            cap also ``total_tasks``, ``truncated``, and ``task_cap`` (the
            applied bound, so a consumer can render a "kept / cap" gauge).
        """
        ordered = sorted(self.tasks.values(), key=lambda t: t.task_id)
        ready = [task.task_id for task in self.ready_tasks()]
        notes = [note.as_dict() for note in self.progress]
        if task_cap is None:
            return {
                "tasks": [task.as_dict() for task in ordered],
                "ready": ready,
                "progress": notes,
            }
        cap = max(1, int(task_cap))
        live = [task for task in ordered if task.status not in TERMINAL_LEDGER_STATUSES]
        terminal = [task for task in ordered if task.status in TERMINAL_LEDGER_STATUSES]
        if len(live) >= cap:
            kept = sorted(live, key=lambda t: t.updated_at, reverse=True)[:cap]
        else:
            fill = sorted(terminal, key=lambda t: t.updated_at, reverse=True)[: cap - len(live)]
            kept = live + fill
        kept_ordered = sorted(kept, key=lambda t: t.task_id)
        return {
            "tasks": [task.as_dict() for task in kept_ordered],
            "ready": ready,
            "progress": notes,
            "total_tasks": len(ordered),
            "truncated": len(kept_ordered) < len(ordered),
            "task_cap": cap,
        }
