# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — dashboard JSON feeds built from the durable stores
"""Build the dashboard's store-backed JSON feeds for cockpit clients.

The dashboard's live snapshot rides the hub connection; these feeds ride the
**durable stores** instead — the hub event log and the operator's federation
store — so they project retained sequences and timestamps and can remain
available with the hub down when their stores and keys are accessible. Stored
metadata does not independently prove vendor processing or external effects.
Three feeds:

- **events tail** — the raw event log past a cursor, in the exact
  ``multihub_wire`` snapshot shape (one wire encoding for stored events,
  whether a peer hub pulls them or a cockpit polls them);
- **causality** — one causality query rendered by the same
  ``causality_to_json`` the CLI emits, with an optional task-id resolver so a
  client can hop from a log row to its causal cone without knowing sequences;
- **federation** — the imported peerings with their provenance and bundle
  fingerprints. Namespace outcomes (local/remote/ungoverned/partitioned) are
  hub-runtime state that no durable store carries, so the section ships empty
  with its absence stated rather than guessed.

Eight further store-derived feeds serve the cockpit's operational panels, all
measured against the log's own timestamps (never the wall clock) so each is
deterministic and available with the hub down: **metrics** (event counts by
kind over trailing windows), **state-at** (coordination state reconstructed by
bounded replay to a sequence — whole-fleet time-travel), **merkle proof** (an
inclusion proof for one event so a cockpit row can be verified against the
computed tree root; authenticating that root needs a separately trusted
commitment), **health anomalies** (orphaned, dangling, and stale
coordination signals the causality graph makes visible — the honest hub-side
alert surface), **sessions** (the opt-in ``session_metric`` telemetry the fleet
left in the log, each record indexed by ``seq`` for a cost-to-causality join),
**waits** (the pending coordination gates — non-terminal tasks blocked on
dependencies that have not completed — reconstructed from the plan),
**operator actions** (the governed cross-hub relay audit trail, normalised for
review), and **findings** (the ``finding`` events the hub recorded, newest
first, with their honesty axes and provenance, paged by a sequence cursor).
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, cast

from synapse_channel.core.causality import DEFAULT_MAX_GRAPH_NODES, causality_to_json, run_causality
from synapse_channel.core.causality_health import (
    DEFAULT_STALE_AFTER,
    health_to_json,
    run_causal_health,
)
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.event_description import describe_event
from synapse_channel.core.federation_lifecycle import classify_federation_lifecycle
from synapse_channel.core.federation_store import load_store
from synapse_channel.core.federation_wire import bundle_fingerprint
from synapse_channel.core.fleet_health import local_fleet_health_to_json, run_local_fleet_health
from synapse_channel.core.journal import EventKind
from synapse_channel.core.journal_replay import replay
from synapse_channel.core.ledger import TERMINAL_LEDGER_STATUSES, Blackboard
from synapse_channel.core.merkle import proof_to_json, run_proof
from synapse_channel.core.multihub_wire import LogSnapshot, encode_log_snapshot
from synapse_channel.core.persistence import StoredEvent
from synapse_channel.core.persistence_reader import EventLogReader
from synapse_channel.core.universal_receipts import (
    UNIVERSAL_RECEIPT_EVENT_KINDS,
    universal_receipt_to_json,
    universal_receipts_from_events,
)
from synapse_channel.participants.session_metric_report import (
    run_session_metric_report,
    session_metric_report_to_json,
)

Clock = Callable[[], float]


class DashboardCausalityInputError(SynapseError, ValueError):
    """An authored causality query refusal safe for an HTTP 400 response."""

    code = "dashboard_causality_input"


class DashboardCausalityTaskNotFoundError(DashboardCausalityInputError):
    """An authored absent-task refusal safe for an HTTP 404 response."""

    code = "dashboard_causality_task_not_found"


_event_store_key_file: ContextVar[str | Path | None] = ContextVar(
    "dashboard_event_store_key_file", default=None
)
"""Optional SQLCipher key for store-backed dashboard feeds (set by the HTTP handler)."""


@contextmanager
def event_store_key(key_file: str | Path | None) -> Iterator[None]:
    """Bind ``key_file`` for :func:`_open_event_store` within a feed build."""
    token = _event_store_key_file.set(key_file)
    try:
        yield
    finally:
        _event_store_key_file.reset(token)


def _open_event_store(db_path: str | Path) -> EventLogReader:
    """Open a hub event store read-only, honouring an optional SQLCipher key context."""
    return EventLogReader(db_path, key_file=_event_store_key_file.get())


DEFAULT_EVENTS_LIMIT = 200
"""Events returned per tail request when the client names no limit."""

MAX_EVENTS_LIMIT = 1000
"""Hard ceiling per tail request — a cockpit polls forward, it never bulk-dumps."""

DEFAULT_OPERATOR_ACTIONS_LIMIT = 50
"""Operator-action history rows returned when the client names no limit."""

DEFAULT_RECEIPTS_LIMIT = 100
"""Universal receipt rows returned when the client names no limit."""

DEFAULT_FINDINGS_LIMIT = 50
"""Recorded findings one page carries when the client names no limit."""

MAX_FINDINGS_LIMIT = 200
"""The most recorded findings one page may carry."""

FINDINGS_SCAN_SPAN = 4096
"""Sequence numbers one backward step of the findings walk reads."""

_FINDING_PROVENANCE = ("project", "actor", "session", "source_event_seq", "ts")
"""The provenance fields a finding row keeps; everything else stays in the log."""

_FINDING_AXES = ("evidence_kind", "claim_status", "freshness", "lifecycle")
"""The honesty axes and lifecycle a finding row serves as recorded."""

CAUSALITY_FEED_DIRECTIONS = ("causes", "effects")
"""Query directions the feed answers; the CLI's other modes stay CLI-only."""


def build_events_tail(
    db_path: str | Path, *, since: int = 0, limit: int = DEFAULT_EVENTS_LIMIT
) -> dict[str, object]:
    """Return the event log past a cursor in the multihub snapshot shape.

    Parameters
    ----------
    db_path : str | Path
        The hub event store.
    since : int, default=0
        Exclusive sequence cursor; ``0`` starts at the log's beginning.
    limit : int, default=DEFAULT_EVENTS_LIMIT
        Batch cap, clamped to ``1..MAX_EVENTS_LIMIT``.

    Returns
    -------
    dict[str, object]
        ``encode_log_snapshot`` output: ``events`` (each with real ``seq``,
        ``ts``, ``kind``, ``payload``) and ``next_cursor`` for the next poll.
        Each event of a kind the hub knows also carries the hub's words for it,
        ``actor`` and ``summary`` (:func:`describe_event`). They are added here,
        after the multihub wire encoding, so that wire shape stays as it is.

    Raises
    ------
    ValueError
        If the store does not exist.
    """
    path = Path(db_path)
    if not path.exists():
        msg = f"missing event store: {path}"
        raise ValueError(msg)
    bounded = max(1, min(int(limit), MAX_EVENTS_LIMIT))
    store = _open_event_store(path)
    try:
        log_end_seq = store.max_seq()
        events = store.read_since(max(0, int(since)), limit=bounded)
    finally:
        store.close()
    next_cursor = events[-1].seq if events else max(0, int(since))
    document = encode_log_snapshot(
        LogSnapshot(events=tuple(events), next_cursor=next_cursor, log_end_seq=log_end_seq)
    )
    worded = [_with_words(event) for event in cast("list[dict[str, Any]]", document["events"])]
    return {**document, "events": worded}


def _with_words(event: dict[str, Any]) -> dict[str, Any]:
    """Return one encoded event with the hub's ``actor`` and ``summary``, when it knows its kind."""
    words = describe_event(str(event.get("kind", "")), event.get("payload") or {})
    return event if words is None else {**event, "actor": words.actor, "summary": words.summary}


METRIC_WINDOWS_SECONDS = {"last_hour": 3600.0, "last_day": 86400.0}
"""Log-relative aggregation windows the metrics feed reports."""

STATE_AT_EVENT_KINDS = frozenset(
    {
        EventKind.CLAIM,
        EventKind.TASK_UPDATE,
        EventKind.CHECKPOINT,
        EventKind.HANDOFF,
        EventKind.RELEASE,
        EventKind.RESOURCE,
        EventKind.LEDGER_TASK,
        EventKind.LEDGER_PROGRESS,
        EventKind.CORRUPT,
    }
)
"""Kinds that can alter the claims, resources, or board exposed by state-at."""


def build_state_at_feed(db_path: str | Path, *, seq: int) -> dict[str, object]:
    """Reconstruct coordination state as of event ``seq`` by bounded replay.

    Replays the durable event store up to and including ``seq`` and returns the
    reconstructed state and board in the same shape the live hub's state and
    board snapshots use, plus ``as_of_seq`` and ``log_end_seq`` so a caller
    scrubbing a timeline knows where it is. Store-derived and deterministic —
    the same log and seq always rebuild the same state — so a cockpit can
    time-travel the whole fleet's claims and board, not just the event log.

    Honest scope: **presence/roster is not in the durable log** (live socket
    connections are not journalled), so this feed reconstructs *claims and the
    board*, not who was online. ``seq`` is clamped into ``0..log_end_seq``; a
    seq at or past the end yields the current reconstructed state.

    Parameters
    ----------
    db_path : str | Path
        Durable event store to replay.
    seq : int
        Event sequence to reconstruct state at; clamped into ``0..log_end_seq``.

    Returns
    -------
    dict[str, object]
        The reconstructed state and board in the live snapshot shapes, with
        ``as_of_seq`` and ``log_end_seq``.

    Raises
    ------
    ValueError
        If the event store does not exist.
    """
    path = Path(db_path)
    if not path.exists():
        msg = f"missing event store: {path}"
        raise ValueError(msg)
    store = _open_event_store(path)
    try:
        log_end_seq = store.max_seq()
        bounded = max(0, min(int(seq), log_end_seq))
        # Reconstruct as of the bounded event's own timestamp, never the wall
        # clock — so lease expiry is judged at that point in time and the
        # document is deterministic (a lease live at seq N reads live).
        latest = store.latest_at_or_before(bounded)
        as_of_ts = None if latest is None else latest.ts
        result = replay(
            store,
            up_to_seq=bounded,
            now=as_of_ts,
            event_kinds=STATE_AT_EVENT_KINDS,
        )
    finally:
        store.close()
    snapshot_now = as_of_ts if as_of_ts is not None else 0.0
    return {
        "as_of_seq": bounded,
        "log_end_seq": log_end_seq,
        "state": result.state.snapshot(now=snapshot_now),
        "board": result.blackboard.snapshot(),
        "note": (
            "claims and board reconstructed from the durable log up to as_of_seq; "
            "live presence/roster is not journalled and is omitted"
        ),
    }


def _store_board(db_path: str | Path) -> tuple[Blackboard, int]:
    """Rebuild the board from the durable log as of its last event; return it and that sequence.

    Parameters
    ----------
    db_path : str | Path
        Durable event store to replay.

    Returns
    -------
    tuple[Blackboard, int]
        The board as of the log's last event, and that event's sequence.

    Raises
    ------
    ValueError
        If the event store does not exist.
    """
    path = Path(db_path)
    if not path.exists():
        msg = f"missing event store: {path}"
        raise ValueError(msg)
    store = _open_event_store(path)
    try:
        log_end_seq = store.max_seq()
        latest = store.latest_at_or_before(log_end_seq)
        as_of_ts = None if latest is None else latest.ts
        result = replay(
            store,
            up_to_seq=log_end_seq,
            now=as_of_ts,
            event_kinds=STATE_AT_EVENT_KINDS,
        )
    finally:
        store.close()
    return result.blackboard, log_end_seq


def store_task_projects(db_path: str | Path) -> dict[str, str]:
    """Return each task the durable log declared, with its ``project`` field (empty for none).

    A dashboard scope places a feed row that names a task by this field only.

    Parameters
    ----------
    db_path : str | Path
        Durable event store to read.

    Returns
    -------
    dict[str, str]
        Each declared task id mapped to its ``project`` field, empty when it declared
        none.

    Raises
    ------
    ValueError
        If the event store does not exist.
    """
    board, _ = _store_board(db_path)
    return {task.task_id: task.project for task in board.tasks.values()}


def _pending_gates(board: Blackboard) -> list[dict[str, object]]:
    """Return each non-terminal task blocked on a dependency, by task id, as a wait row."""
    waits: list[dict[str, object]] = []
    for task in sorted(board.tasks.values(), key=lambda item: item.task_id):
        if task.status in TERMINAL_LEDGER_STATUSES:
            continue
        blocking = board.blocking_dependencies(task.task_id)
        if not blocking:
            continue
        waits.append(
            {
                "task_id": task.task_id,
                "title": task.title,
                "who": task.suggested_owner or task.created_by,
                "on_what": blocking,
                "since": task.created_at,
                "status": task.status,
            }
        )
    return waits


def build_waits_feed(db_path: str | Path) -> dict[str, object]:
    """Report the coordination gates the plan is currently waiting on.

    Reconstructs the board from the durable log and lists the pending gates: each
    non-terminal task whose declared dependencies have not all reached a terminal
    status, with **who** is waiting (the task's suggested owner, or whoever
    declared it), **on** which dependency ids it is blocked, and **since** when it
    was declared. This is the "what is the fleet stuck behind" panel — the gates
    an operator clears by finishing a prerequisite.

    Store-derived and deterministic like every store feed: the same log rebuilds
    the same gates, dependency satisfaction is judged from the log's own recorded
    task statuses, and it answers with the hub down. Honest scope: live socket
    waiters (a client's ``-rx`` connection parked on the bus) are transient hub
    state, never journalled, so they are omitted — this is the *coordination*
    gates the durable plan can prove, not who currently holds a socket open.

    Parameters
    ----------
    db_path : str | Path
        Durable event store to replay.

    Returns
    -------
    dict[str, object]
        The waits feed document: each pending gate with who waits, the dependency ids it
        waits on, and since when.

    Raises
    ------
    ValueError
        If the event store does not exist.
    """
    board, log_end_seq = _store_board(db_path)
    waits = _pending_gates(board)
    return {
        "present": True,
        "waits": waits,
        "wait_count": len(waits),
        "log_end_seq": log_end_seq,
        "note": (
            "pending coordination gates reconstructed from the durable log: "
            "non-terminal tasks whose declared dependencies have not reached a "
            "terminal status; transient socket waiters are not journalled and "
            "are omitted"
        ),
    }


def build_operator_actions_feed(
    db_path: str | Path, *, since: int = 0, limit: int = DEFAULT_OPERATOR_ACTIONS_LIMIT
) -> dict[str, object]:
    """Return recent governed operator relay actions from the durable log.

    The feed is audit-only and store-derived: it reads journalled
    :data:`~synapse_channel.core.journal.EventKind.OPERATOR_RELAY` events, keeps
    their real ``seq`` and ``ts`` join anchors, and normalises the provenance
    fields both inbound and outbound relay events carry. It never infers actions
    from ordinary release events; a release without cross-hub provenance is not
    an operator relay.

    Parameters
    ----------
    db_path : str | Path
        Hub event store containing operator relay audit events.
    since : int, default=0
        Exclusive sequence cursor. Defaults to ``0``.
    limit : int, default=DEFAULT_OPERATOR_ACTIONS_LIMIT
        Maximum action rows to return, clamped to ``1..MAX_EVENTS_LIMIT``.

    Returns
    -------
    dict[str, object]
        ``present``, normalised ``actions``, ``action_count``, ``next_cursor``,
        ``log_end_seq``, and a note describing the audit-only scope.

    Raises
    ------
    ValueError
        If the event store does not exist.
    """
    path = Path(db_path)
    if not path.exists():
        msg = f"missing event store: {path}"
        raise ValueError(msg)
    bounded_limit = max(1, min(int(limit), MAX_EVENTS_LIMIT))
    bounded_since = max(0, int(since))
    store = _open_event_store(path)
    try:
        log_end_seq = store.max_seq()
        relay_events = [
            event
            for event in store.read_since(bounded_since)
            if event.kind == EventKind.OPERATOR_RELAY
        ][-bounded_limit:]
    finally:
        store.close()
    actions = [_operator_action_row(event.seq, event.ts, event.payload) for event in relay_events]
    next_cursor = relay_events[-1].seq if relay_events else bounded_since
    return {
        "present": True,
        "actions": actions,
        "action_count": len(actions),
        "next_cursor": next_cursor,
        "log_end_seq": log_end_seq,
        "note": (
            "governed operator actions reconstructed from operator_relay audit events; "
            "ordinary releases without relay provenance are omitted"
        ),
    }


def build_receipts_feed(
    db_path: str | Path, *, since: int = 0, limit: int = DEFAULT_RECEIPTS_LIMIT
) -> dict[str, object]:
    """Return universal receipts projected from the durable event log.

    The feed reads the log's receipt-bearing event families and normalises them
    into one shape for dashboards and cockpit clients: claim release evidence,
    minimised claim, guard, cell and operation refusals, delivery receipts,
    dead-letter escalations,
    identity-pin reclaim decisions, sandbox runs, approval/policy/verification
    progress, operator relays, cross-hub pointers, A2A validation notes, and
    postmortem notes. It preserves the real ``seq``/``ts`` anchors and never
    infers a receipt from an ordinary event that did not carry receipt semantics.

    Parameters
    ----------
    db_path : str | Path
        Hub event store.
    since : int, default=0
        Exclusive sequence cursor. Defaults to ``0``.
    limit : int, default=DEFAULT_RECEIPTS_LIMIT
        Maximum receipt rows to return, clamped to ``1..MAX_EVENTS_LIMIT``.

    Returns
    -------
    dict[str, object]
        ``present``, normalised ``receipts``, ``receipt_count``,
        ``next_cursor``, ``log_end_seq``, and a scope note.

    Raises
    ------
    ValueError
        If the event store does not exist.
    """
    path = Path(db_path)
    if not path.exists():
        msg = f"missing event store: {path}"
        raise ValueError(msg)
    bounded_since = max(0, int(since))
    bounded_limit = max(1, min(int(limit), MAX_EVENTS_LIMIT))
    store = _open_event_store(path)
    try:
        log_end_seq = store.max_seq()
        events = store.read_window(
            min_seq=bounded_since + 1,
            kinds=UNIVERSAL_RECEIPT_EVENT_KINDS,
        )
    finally:
        store.close()
    receipts = universal_receipts_from_events(events)[-bounded_limit:]
    rows = [universal_receipt_to_json(receipt) for receipt in receipts]
    next_cursor = receipts[-1].seq if receipts else bounded_since
    return {
        "present": True,
        "receipts": rows,
        "receipt_count": len(rows),
        "next_cursor": next_cursor,
        "log_end_seq": log_end_seq,
        "note": (
            "universal receipt view projected from receipt-bearing durable events; "
            "ordinary events without receipt semantics are omitted"
        ),
    }


def _operator_action_row(seq: int, ts: float, payload: dict[str, object]) -> dict[str, object]:
    """Return one normalised operator action history row."""
    applied = bool(payload.get("applied", False))
    pending = bool(payload.get("pending", False))
    status = _text(payload, "status")
    if not status:
        status = "applied" if applied else "pending" if pending else "refused"
    return {
        "seq": seq,
        "ts": ts,
        "action": _text(payload, "action"),
        "direction": _text(payload, "direction"),
        "status": status,
        "applied": applied,
        "pending": pending or status == "pending",
        "namespace": _text(payload, "namespace"),
        "task_id": _text(payload, "task_id"),
        "operator": _text(payload, "operator"),
        "origin_hub_id": _text(payload, "origin_hub_id"),
        "owner_hub_id": _text(payload, "owner_hub_id"),
        "peer": _text(payload, "peer"),
        "agent": _text(payload, "agent"),
        "approver": _text(payload, "approver"),
        "requester": _text(payload, "requester"),
        "previous_owner": _text(payload, "previous_owner"),
        "reason": _text(payload, "reason"),
        "break_glass": bool(payload.get("break_glass", False)),
        "detail": _text(payload, "detail"),
    }


def _text(payload: dict[str, object], key: str) -> str:
    """Return ``payload[key]`` as text when present, else an empty string."""
    value = payload.get(key, "")
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def build_metrics_feed(db_path: str | Path) -> dict[str, object]:
    """Aggregate the event store into operational metrics for the cockpit.

    Store-derived log metrics — total and per-kind event counts, plus the
    same split over trailing windows — measured against the log's own final
    timestamp, never the wall clock, so the document is deterministic over a
    given log and replayable byte-for-byte (the causality-health doctrine).
    Available with the hub down, like every store feed. Honest scope: these
    are *log* metrics; the live process's Prometheus registry (connection
    gauges, handler timings) is served by the hub's own ``/metrics`` endpoint
    and is deliberately not duplicated here — the ``note`` says so.

    Parameters
    ----------
    db_path : str | Path
        Durable event store to aggregate.

    Returns
    -------
    dict[str, object]
        The metrics document: total and per-kind event counts, overall and over trailing
        windows, with its ``note``.

    Raises
    ------
    ValueError
        If the store does not exist.
    """
    path = Path(db_path)
    if not path.exists():
        msg = f"missing event store: {path}"
        raise ValueError(msg)
    store = _open_event_store(path)
    try:
        metrics = store.event_metrics(METRIC_WINDOWS_SECONDS)
    finally:
        store.close()
    return {
        "source": "event-store",
        **metrics,
        "note": (
            "log metrics measured against the log's final timestamp; the live "
            "process registry is the hub's own /metrics endpoint"
        ),
    }


def build_merkle_proof_feed(db_path: str | Path, *, seq: int) -> dict[str, object]:
    """Build one event's inclusion proof against the current stored log root.

    Builds an RFC 6962 Merkle inclusion proof for event ``seq`` against the
    durable log and returns it in the same JSON shape ``synapse debug merkle``
    emits, so a cockpit's per-row *verify* button can hand the proof straight to
    the client-side :func:`~synapse_channel.core.merkle.verify_inclusion` (via
    ``proof_from_json``) and confirm the row is committed to the tree root —
    consistency against that supplied root. Authenticating the root requires
    a separately trusted commitment or signed tree head; a proof supplied by
    the same dashboard is not independent provenance.

    Store-derived and deterministic: the same log and ``seq`` always yield the
    same proof (the tree is built over the committed leaves, not the wall
    clock), and it answers with the hub down like every store feed. Honest
    scope: a ``seq`` with no event in the committed log returns
    ``{"present": False}`` with a note rather than a fabricated proof — the
    tree can only attest sequences it actually holds.

    Parameters
    ----------
    db_path : str | Path
        Durable event store whose committed leaves form the tree.
    seq : int
        Sequence of the event to prove.

    Returns
    -------
    dict[str, object]
        The inclusion proof in the ``synapse debug merkle`` JSON shape, or ``{"present":
        False}`` with a note when the log holds no event at ``seq``.

    Raises
    ------
    ValueError
        If the event store does not exist.
    """
    path = Path(db_path)
    if not path.exists():
        msg = f"missing event store: {path}"
        raise ValueError(msg)
    proof = run_proof(path, seq, key_file=_event_store_key_file.get())
    if proof is None:
        return {
            "present": False,
            "seq": seq,
            "note": "no event at that sequence in the committed log",
        }
    return {"present": True, **proof_to_json(proof)}


def _text_or_none(value: object) -> str | None:
    """Return a non-empty string as given, anything else as ``None``."""
    return value if isinstance(value, str) and value else None


def _finding_row(event: StoredEvent) -> dict[str, object]:
    """Return the served fields of one journalled finding.

    The three honesty axes, the lifecycle and the producer's re-check claim are
    served as recorded. ``verified_at_source.by`` and ``at`` are the identity
    and time the hub attested on receipt, set on every finding; only
    ``checked_this_session`` (and the ``freshness`` derived from it) says that
    the producer re-checked the reference at its source.
    """
    payload = event.payload
    provenance = payload.get("provenance")
    origin = provenance if isinstance(provenance, Mapping) else {}
    source_check = payload.get("verified_at_source")
    check = source_check if isinstance(source_check, Mapping) else {}
    return {
        "seq": event.seq,
        "ts": event.ts,
        "statement": str(payload.get("statement") or ""),
        "subkind": str(payload.get("subkind") or ""),
        **{axis: _text_or_none(payload.get(axis)) for axis in _FINDING_AXES},
        "evidence_ref": _text_or_none(payload.get("evidence_ref")),
        "provenance": {key: origin.get(key) for key in _FINDING_PROVENANCE},
        "verified_at_source": {
            "checked_this_session": check.get("checked_this_session") is True,
            "source_ref": str(check.get("source_ref") or ""),
            "by": check.get("by"),
            "at": check.get("at"),
        },
    }


def _newest_findings(store: EventLogReader, ceiling: int, wanted: int) -> list[StoredEvent]:
    """Read at most ``wanted`` findings at or below ``ceiling``, newest first.

    The log is walked backwards in :data:`FINDINGS_SCAN_SPAN` sequence windows,
    so only findings are decoded and the walk stops once the page is full.
    """
    found: list[StoredEvent] = []
    high = ceiling
    while high >= 1 and len(found) < wanted:
        low = max(1, high - FINDINGS_SCAN_SPAN + 1)
        window = store.read_window(min_seq=low, max_seq=high, kinds=(EventKind.FINDING,))
        found.extend(reversed(window))
        high = low - 1
    return found[:wanted]


def build_findings_feed(
    db_path: str | Path, *, before: int | None = None, limit: int = DEFAULT_FINDINGS_LIMIT
) -> dict[str, object]:
    """Return the findings the hub recorded, newest first, below an optional cursor.

    A finding is a journalled ``finding`` event (``record_finding``); each row
    keeps its sequence and time, the statement and subkind, the three honesty
    axes (``evidence_kind``, ``claim_status``, ``freshness``), the lifecycle,
    the evidence reference, the provenance (project, actor, session, source
    event, time) and the re-check record (:func:`_finding_row`).

    Parameters
    ----------
    db_path : str | Path
        The hub event store.
    before : int | None, default=None
        Exclusive sequence cursor; ``None`` starts at the newest finding.
    limit : int, default=DEFAULT_FINDINGS_LIMIT
        Page size, clamped to ``1..MAX_FINDINGS_LIMIT``.

    Returns
    -------
    dict[str, object]
        ``findings`` (newest first), ``total`` (every finding the log holds,
        counted without decoding payloads) and ``next_before`` (the cursor for
        the next older page, or ``None`` when no older finding remains).

    Raises
    ------
    ValueError
        If the event store does not exist.
    """
    path = Path(db_path)
    if not path.exists():
        msg = f"missing event store: {path}"
        raise ValueError(msg)
    bounded = max(1, min(int(limit), MAX_FINDINGS_LIMIT))
    store = _open_event_store(path)
    try:
        by_kind = cast("dict[str, int]", store.event_metrics({})["events_by_kind"])
        log_end = store.max_seq()
        ceiling = log_end if before is None else min(before - 1, log_end)
        page = _newest_findings(store, ceiling, bounded + 1)
    finally:
        store.close()
    more = len(page) > bounded
    page = page[:bounded]
    return {
        "findings": [_finding_row(event) for event in page],
        "total": int(by_kind.get(EventKind.FINDING, 0)),
        "next_before": page[-1].seq if more else None,
    }


def build_sessions_feed(db_path: str | Path) -> dict[str, object]:
    """Report opt-in session telemetry the fleet left in the durable log.

    Aggregates the ``session_metric`` progress notes participants emit (turns,
    token counts, cost, latency, error and abstention rates) into the same JSON
    the ``synapse participants costs`` report renders, so a cockpit can join a
    session's cost to its causal cone: every per-session record carries the
    ``seq`` of the snapshot it was read from, which indexes straight back into
    the event log the causality feed walks.

    Store-derived and deterministic like every store feed — the latest snapshot
    per ``(agent, session)`` wins because each snapshot is cumulative, and the
    report answers with the hub down. Honest scope: this is opt-in operational
    telemetry, never hub-core collected and never an enforcement gate; a log
    with no ``session_metric`` notes yields empty ``sessions`` and zeroed
    ``totals`` rather than a fabricated cost.

    Parameters
    ----------
    db_path : str | Path
        Durable event store to read.

    Returns
    -------
    dict[str, object]
        The sessions report in the ``synapse participants costs`` JSON shape, each
        record carrying the ``seq`` of its snapshot.

    Raises
    ------
    ValueError
        If the event store does not exist.
    """
    return session_metric_report_to_json(
        run_session_metric_report(db_path, key_file=_event_store_key_file.get())
    )


def build_health_anomalies_feed(
    db_path: str | Path, *, stale_after: float = DEFAULT_STALE_AFTER
) -> dict[str, object]:
    """Flag coordination anomalies the causality graph makes visible.

    Assesses the durable log for the three anomaly shapes ``synapse causality
    --health`` reports — orphaned claims (a claim is its task's final recorded
    event), dangling dependencies (a declared dependency that never completed),
    and stale claims (unreleased and silent past ``stale_after``) — and returns
    them in the same JSON shape that CLI emits, plus an ``anomaly_count`` a
    cockpit's alerts badge can show.

    This is the honest hub-side "alert" surface: fired alerts live collector
    side (the hub's ``/metrics`` feeds Prometheus/Alertmanager), but the
    coordination anomalies the log can *prove* belong here. The nested local
    fleet report adds log-relative lease expiry and content-minimized counts for
    contention and dead-letter evidence. It is computed on demand from the
    retained local store and available with the hub down like every store feed.

    Parameters
    ----------
    db_path : str | Path
        Durable event store to assess.
    stale_after : float, default=DEFAULT_STALE_AFTER
        Seconds of silence after which an unreleased claim counts as stale.

    Returns
    -------
    dict[str, object]
        The anomaly report in the ``synapse causality --health`` JSON shape, with
        ``anomaly_count`` and the nested local fleet report.

    Raises
    ------
    ValueError
        If the event store does not exist or exceeds the graph node ceiling.
    """
    key_file = _event_store_key_file.get()
    report = run_causal_health(db_path, stale_after=stale_after, key_file=key_file)
    fleet_health = run_local_fleet_health(db_path, key_file=key_file)
    return {
        "present": True,
        **health_to_json(report),
        "fleet_health": local_fleet_health_to_json(fleet_health),
    }


def latest_cursor(db_path: str | Path) -> int:
    """Return the log's highest sequence — the ``since=latest`` tail shortcut.

    A client that only wants "now onwards" on a large log starts here
    instead of walking the whole history to catch up.

    Parameters
    ----------
    db_path : str | Path
        Durable event store to read.

    Returns
    -------
    int
        The highest recorded sequence.

    Raises
    ------
    ValueError
        If the store does not exist.
    """
    path = Path(db_path)
    if not path.exists():
        msg = f"missing event store: {path}"
        raise ValueError(msg)
    store = _open_event_store(path)
    try:
        return store.max_seq()
    finally:
        store.close()


def _seq_exists(db_path: str | Path, seq: int) -> bool:
    """Return whether the log records an event at exactly ``seq``."""
    store = _open_event_store(Path(db_path))
    try:
        batch = store.read_since(max(0, seq - 1), limit=1)
    finally:
        store.close()
    return bool(batch) and batch[0].seq == seq


def resolve_task_last_seq(db_path: str | Path, task_id: str) -> int | None:
    """Return the sequence of a task's most recent recorded event, or ``None``.

    One forward walk of the log keeping the last match — the resolver a
    cockpit uses to hop from a task name to its causal cone. A task the log
    never recorded resolves to ``None`` rather than an invented sequence.

    Parameters
    ----------
    db_path : str | Path
        Durable event store to walk.
    task_id : str
        Task whose last recorded event is wanted.

    Returns
    -------
    int | None
        The sequence of that task's most recent event, or ``None`` when the log never
        recorded it.

    Raises
    ------
    ValueError
        If the store does not exist.
    """
    path = Path(db_path)
    if not path.exists():
        msg = f"missing event store: {path}"
        raise ValueError(msg)
    last: int | None = None
    store = _open_event_store(path)
    try:
        for event in store.read_since(0):
            if event.payload.get("task_id") == task_id:
                last = event.seq
    finally:
        store.close()
    return last


def build_causality_feed(
    db_path: str | Path,
    *,
    direction: str,
    seq: int | None = None,
    task: str | None = None,
    max_nodes: int = DEFAULT_MAX_GRAPH_NODES,
) -> dict[str, object]:
    """Answer one causality query in the CLI's exact JSON shape.

    Exactly one of ``seq`` and ``task`` selects the anchor event; ``task``
    resolves to the task's most recent recorded event first, so a client can
    hop from a log row without knowing sequences.

    Parameters
    ----------
    db_path : str | Path
        Durable event store to query.
    direction : str
        Either ``"causes"`` or ``"effects"`` of the anchor event.
    seq : int | None, default=None
        Anchor event sequence; give exactly one of ``seq`` and ``task``.
    task : str | None, default=None
        Task whose most recent recorded event is the anchor.
    max_nodes : int, default=DEFAULT_MAX_GRAPH_NODES
        Upper bound on the causal graph nodes walked.

    Returns
    -------
    dict[str, object]
        The causality answer in the CLI's JSON shape, with a ``note`` when the anchor is
        outside the causal graph or absent.

    Raises
    ------
    DashboardCausalityInputError
        On an unknown direction or both or neither anchor given.
    DashboardCausalityTaskNotFoundError
        If the log does not record the requested task.
    ValueError
        If the store does not exist. All refusals remain ``ValueError``
        subclasses for existing builder callers.
    """
    if direction not in CAUSALITY_FEED_DIRECTIONS:
        msg = f"unknown causality direction '{direction}'; expected one of "
        msg += "/".join(CAUSALITY_FEED_DIRECTIONS)
        raise DashboardCausalityInputError(msg)
    if (seq is None) == (task is None):
        msg = "exactly one of seq and task selects the anchor event"
        raise DashboardCausalityInputError(msg)
    if task is not None:
        resolved = resolve_task_last_seq(db_path, task)
        if resolved is None:
            msg = f"no recorded event for task '{task}'"
            raise DashboardCausalityTaskNotFoundError(msg)
        anchor = resolved
    else:
        # the exclusive-anchor guard leaves seq non-None on this branch
        anchor = int(cast("int", seq))
    query = run_causality(db_path, direction, anchor, max_nodes=max_nodes)
    document = causality_to_json(query)
    if document.get("present") is False:
        # `present` means "in the coordination causal graph", not "in the
        # log" — a chat frame is recorded but carries no causal edges. Say
        # which of the two the client is looking at instead of letting
        # `false` read as "nothing there".
        document["note"] = (
            "event recorded but outside the coordination causal graph "
            "(chatter and taskless events carry no causal edges)"
            if _seq_exists(db_path, anchor)
            else "no event recorded at this sequence"
        )
    return document


def build_federation_feed(store_path: str | Path, *, clock: Clock = time.time) -> dict[str, object]:
    """Return the imported peerings with provenance and bundle fingerprints.

    Each peering carries the state the durable store proves — ``revoked``
    beats ``expired`` beats ``active`` — its confirmed provenance, and the
    whole-bundle fingerprint operators compared in the exchange ceremony.
    Namespace outcomes are hub-runtime state no durable store carries, so
    ``namespaces`` ships empty and the note says why.

    Parameters
    ----------
    store_path : str | Path
        Durable federation store of imported peerings.
    clock : Clock, default=time.time
        Wall-clock source used to classify each peering's lifecycle.

    Returns
    -------
    dict[str, object]
        The federation document: each peering's state, rotation state, provenance and
        bundle fingerprint, with empty ``namespaces`` and a note.

    Raises
    ------
    FederationStoreError
        If the store exists but cannot be parsed.
    """
    records = load_store(Path(store_path))
    now = clock()
    peerings = []
    for domain_id in sorted(records):
        record = records[domain_id]
        peer = record.peer
        lifecycle = classify_federation_lifecycle(record, now=now)
        peerings.append(
            {
                "domain": domain_id,
                "state": lifecycle.state,
                "rotation_state": lifecycle.rotation_state,
                "imported_at": record.provenance.imported_at,
                "imported_age_days": lifecycle.imported_age_days,
                "confirmed_by": record.provenance.confirmed_by,
                "source": record.provenance.source,
                "fingerprint": bundle_fingerprint(peer),
                "expires_at": peer.expires_at,
                "expires_in_days": lifecycle.expires_in_days,
                "expiry_note": lifecycle.expiry_note,
            }
        )
    return {
        "peerings": peerings,
        "namespaces": [],
        "note": (
            "peerings from the durable federation store; namespace outcomes "
            "are hub-runtime state and are not served here"
        ),
    }
