# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — lease-coordination handlers (claim/release/handoff/wait)
"""Lease-coordination handlers — the channel's mutual-exclusion core.

Each function applies one authoritative mutation to the hub's
:class:`~synapse_channel.core.state.SynapseState`: a scoped claim, its release, a
handoff to a present agent, a durable resume checkpoint, an owner's status
update, or an advisory wait. On success the change is journalled (when a durable
log is attached) and broadcast as a grant; on failure the sender is privately
denied. The hub is passed in so a handler reaches the shared state, journal, and
transport without the routing core knowing any verb's specifics. The git context
on a claim stays opaque here exactly as it is on the hub: stored and echoed,
never acted upon.
"""

from __future__ import annotations

import time
from abc import abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, Protocol, TypeVar

from synapse_channel.core.acl import CLAIM
from synapse_channel.core.atomic_operations import AtomicExecution, OperationDraft
from synapse_channel.core.claim_holder_presence import release_abandoned_claims
from synapse_channel.core.deadlock import prune_waits, would_create_cycle
from synapse_channel.core.handlers.leasing_drafts import (
    prepare_checkpoint,
    prepare_claim,
    prepare_handoff,
    prepare_release,
    prepare_task_update,
)
from synapse_channel.core.handlers.leasing_mutations import (
    handoff_task,
    release_task,
    save_checkpoint,
    update_task,
)
from synapse_channel.core.journal import (
    EventKind,
    record_checkpoint,
    record_claim,
    record_claim_denial,
    record_handoff,
    record_ledger_progress,
    record_release,
    record_task_update,
)
from synapse_channel.core.lease_lapse import journal_due_leases
from synapse_channel.core.ledger import ProgressNote
from synapse_channel.core.numeric_coercion import optional_int_field, safe_float
from synapse_channel.core.path_identity import (
    ClaimScopeIdentity,
    PathIdentityError,
    parse_optional_claim_scope_identity,
)
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.receipts import (
    RELEASE_RECEIPT_NOTE_KIND,
    ReleaseReceipt,
    format_release_receipt_note,
    release_receipt_has_evidence,
)
from synapse_channel.core.release_confirmation import log_release_refusal, release_reply_binding
from synapse_channel.core.release_sidecar import (
    acting_release,
    claim_release_mode,
    sidecar_trigger_refusal,
)
from synapse_channel.core.scoping import normalize_paths
from synapse_channel.core.state import GitContext, SynapseState
from synapse_channel.core.state_transaction import durable_state_transaction
from synapse_channel.core.verb_access import (
    claim_access,
    field_access,
    handoff_access,
    release_access,
    task_update_access,
)
from synapse_channel.core.verb_registry import VerbSpec

_Result = TypeVar("_Result")
"""The result type a state mutation passes to its persist step."""

if TYPE_CHECKING:
    from synapse_channel.core.lease_contexts import LeasingContext as LeasingContext
    from synapse_channel.core.state_models import TaskClaim


class _ClaimMutationHub(Protocol):
    """Minimal state/journal surface shared by live and candidate claims."""

    waits: dict[str, set[str]]

    @property
    @abstractmethod
    def state(self) -> SynapseState:
        """Return the lease state the claim is applied to."""

    @property
    @abstractmethod
    def journal(self) -> EventStore | None:
        """Return the journal that makes the claim durable, or ``None``."""


@dataclass
class _CandidateClaimHub:
    """Private claim context used by the async copy-on-write actor."""

    state: SynapseState
    waits: dict[str, set[str]]
    journal: EventStore | None = None


@dataclass(frozen=True)
class ClaimApplication:
    """The outcome of applying a claim to the hub's authoritative lease state.

    Attributes
    ----------
    ok : bool
        Whether the lease was acquired or renewed.
    message : str
        The human-readable grant or denial message from the state mutation.
    task_id : str
        The claimed task id as parsed from the request body (stripped); always present so
        a denial can still address the right task.
    claim : TaskClaim | None
        The granted lease on success, or ``None`` when the claim was refused.
    reason_code : str, default=""
        Stable machine-readable denial category, empty on success.
    renewal_id : str, default=""
        Id correlating a renewal with its reply; empty when none.
    claim_request_id : str, default=""
        Id correlating the claim request with its reply; empty when none.
    """

    ok: bool
    message: str
    task_id: str
    claim: TaskClaim | None
    reason_code: str = ""
    renewal_id: str = ""
    claim_request_id: str = ""


FENCING_EPOCH_REQUIRED = (
    "Fencing epoch required: this hub runs with --require-fencing-epoch, so a lease "
    "mutation must carry the 'epoch' from your claim_granted frame."
)
"""Refusal for a covered lease mutation that carries no fencing epoch."""


async def _refuse_unfenced(
    hub: LeasingContext,
    sender: str,
    data: dict[str, Any],
    websocket: Any,
    *,
    task_id: str,
    msg_type: str,
) -> bool:
    """Refuse a lease mutation without an epoch when the hub requires fencing.

    With ``require_fencing_epoch`` off the epoch stays optional, as before.
    With it on, a task update, release, handoff or checkpoint must name the
    lease epoch it acts under, so a writer holding a superseded lease is
    refused by the state's epoch check instead of acting unchecked. A refused
    keyed release names its operation and request digest, as every other
    release verdict does, so its sender sees a refusal, not an unanswered request.

    Parameters
    ----------
    hub : LeasingContext
        Hub context holding the fencing requirement.
    sender : str
        Name of the requesting connection.
    data : dict[str, Any]
        Lease mutation frame, checked for an ``epoch``.
    websocket : Any
        Connection the refusal is sent on.
    task_id : str
        Task the mutation names.
    msg_type : str
        Message type of the refusal reply.

    Returns
    -------
    bool
        ``True`` when the frame was refused and the caller must stop.
    """
    if not hub.require_fencing_epoch or optional_int_field(data, "epoch") is not None:
        return False
    binding = release_reply_binding(data) if msg_type == MessageType.RELEASE_DENIED else {}
    log_release_refusal(data, sender, FENCING_EPOCH_REQUIRED)
    await hub.send_json(
        websocket,
        hub.system(
            FENCING_EPOCH_REQUIRED, msg_type=msg_type, target=sender, task_id=task_id, **binding
        ),
    )
    return True


def _journal_bound(
    journal: EventStore | None, step: Callable[[EventStore, _Result], None]
) -> Callable[[_Result], None] | None:
    """Bind a persist ``step`` to the hub's journal, or return ``None`` without one.

    A mutation is persisted only when the hub has a journal, so the step never
    has to handle a missing one.
    """
    return None if journal is None else partial(step, journal)


def _journal_actor_leases(hub: LeasingContext, state: SynapseState) -> None:
    """Append the leases that a claim mutation ended, before the claim's own row is written."""
    journal_due_leases(state, hub.journal, time.time())


def _claim_denial_reason(message: str) -> str:
    """Map the closed set of state refusal messages to stable evidence codes."""
    if message == "Task ID is required.":
        return "TASK_ID_REQUIRED"
    if "path identity" in message:
        return "PATH_IDENTITY_INVALID"
    if "is already claimed by" in message:
        return "LEASE_LIVE"
    if "file scope conflicts with" in message:
        return "SCOPE_CONFLICT"
    if "principal claim quota" in message:
        return "QUOTA_EXCEEDED"
    return "CLAIM_DENIED"


def _record_denial(
    hub: _ClaimMutationHub,
    *,
    claimant: str,
    task_id: str,
    reason_code: str,
    worktree: str,
    paths: list[str],
) -> None:
    """Persist one claim refusal when the hub has a durable journal."""
    if hub.journal is None:
        return
    normalized_paths = list(normalize_paths(paths, hub.state.max_paths_per_claim))
    record_claim_denial(
        hub.journal,
        claimant=claimant,
        task_id=task_id,
        reason_code=reason_code,
        worktree=worktree,
        paths=normalized_paths,
    )


def _clear_satisfied_wait(
    waits: dict[str, set[str]],
    claimant: str,
    task_id: str,
) -> None:
    """Clear only ``claimant``'s wait on the task it just acquired."""
    waited = waits.get(claimant)
    if waited is None:
        return
    waited.discard(task_id)
    if not waited:
        waits.pop(claimant, None)


def _apply_renewal(
    hub: _ClaimMutationHub,
    claimant: str,
    task_id: str,
    body: Mapping[str, Any],
) -> ClaimApplication:
    """Persist an epoch-guarded renewal without applying acquisition fields."""
    epoch = body["renew_epoch"]
    renewal_id = str(body.get("renewal_id") or "")
    with durable_state_transaction(hub.state, task_id, enabled=hub.journal is not None):
        if type(epoch) is not int or epoch <= 0 or not renewal_id:
            ok, message = False, "Renewal requires a positive epoch and renewal_id."
        else:
            raw_paths = body.get("paths")
            paths = [str(path) for path in raw_paths] if isinstance(raw_paths, list) else []
            ok, message = hub.state.renew_claim(
                claimant,
                task_id,
                epoch=epoch,
                paths=normalize_paths(paths, hub.state.max_paths_per_claim),
            )
        claim = hub.state.claims.get(task_id) if ok else None
        if claim is not None and hub.journal is not None:
            record_claim(hub.journal, claim)
        elif not ok:
            _record_denial(
                hub,
                claimant=claimant,
                task_id=task_id,
                reason_code="RENEWAL_REFUSED",
                worktree="",
                paths=[],
            )
    return ClaimApplication(
        ok, message, task_id, claim, "" if ok else "RENEWAL_REFUSED", renewal_id
    )


def apply_claim(
    hub: _ClaimMutationHub,
    claimant: str,
    body: Mapping[str, Any],
    *,
    quota_principal: str | None = None,
    via_peer: str = "",
) -> ClaimApplication:
    """Apply a scoped claim to the hub's state on a claimant's behalf, journalling a grant.

    This is the authoritative grant core, shared by a direct claim and a claim forwarded
    from another hub. It reads the claim parameters from ``body`` exactly as a direct
    request does, applies the lease through
    :meth:`~synapse_channel.core.state.SynapseState.claim`, and on success clears the
    claimant's wait and journals the claim. It deliberately does **not** broadcast or relay
    the outcome: the caller decides whether a grant is announced locally
    (:func:`handle_claim`) or returned to a forwarding peer
    (:func:`synapse_channel.core.handlers.multihub_claim.handle_multihub_claim_request`), so
    the one place a claim is granted stays the one place its lease is mutated.

    Parameters
    ----------
    hub : _ClaimMutationHub
        The hub whose state and journal the claim is applied to.
    claimant : str
        The agent the lease is granted under — the direct sender, or the original claimant
        on whose behalf another hub forwards the request.
    body : Mapping[str, Any]
        The claim body: ``task_id`` (or ``payload``), and the optional ``note``,
        ``ttl_seconds``, ``worktree``, ``paths``, additive ``path_identity``, and
        ``git`` scope.
    quota_principal : str | None, default=None
        Stable server-derived bucket charged for the claim. ``None`` preserves
        compatibility for direct internal callers by falling back to ``claimant``.
    via_peer : str, default=""
        The peer hub that forwarded the claim, recorded on the lease and journalled with
        it so the claim's liveness here follows that peer's connection; empty for a
        direct claim.

    Returns
    -------
    ClaimApplication
        The outcome; :attr:`ClaimApplication.claim` is set only when the lease was granted.
    """
    task_id = str(body.get("task_id") or body.get("payload") or "").strip()
    if "renew_epoch" in body:
        return _apply_renewal(hub, claimant, task_id, body)
    claim_request_id = str(body.get("idem_key") or "")
    note = str(body.get("note") or "")
    ttl_seconds = body.get("ttl_seconds")
    worktree = str(body.get("worktree") or "")
    raw_paths = body.get("paths")
    paths = [str(p) for p in raw_paths] if isinstance(raw_paths, list) else []
    try:
        path_identity = parse_optional_claim_scope_identity(body)
    except PathIdentityError:
        reason_code = "PATH_IDENTITY_INVALID"
        _record_denial(
            hub,
            claimant=claimant,
            task_id=task_id,
            reason_code=reason_code,
            worktree=worktree,
            paths=paths,
        )
        return ClaimApplication(
            ok=False,
            message=f"Task '{task_id}' carries an invalid path identity.",
            task_id=task_id,
            claim=None,
            reason_code=reason_code,
            claim_request_id=claim_request_id,
        )
    # The git context is opaque to the hub: deserialise it for storage and
    # display, but never act on it (the hub runs no git, reads no filesystem).
    raw_git = body.get("git")
    git = GitContext.from_dict(raw_git) if isinstance(raw_git, dict) else None

    # A non-numeric, non-finite, boolean, or double-overflowing ttl falls back to
    # the hub's default lease duration (``None``) rather than raising out of the
    # frame handler or planting an ``inf``/``nan`` lease expiry.
    ttl_val = safe_float(ttl_seconds, default=None, allow_bool=False)

    return _apply_parsed_claim(
        hub,
        claimant,
        task_id,
        note=note,
        ttl_val=ttl_val,
        quota_principal=quota_principal,
        worktree=worktree,
        paths=paths,
        path_identity=path_identity,
        git=git,
        require_unclaimed=bool(body.get("local_renewal")),
        claim_request_id=claim_request_id,
        via_peer=via_peer,
    )


def _apply_parsed_claim(
    hub: _ClaimMutationHub,
    claimant: str,
    task_id: str,
    *,
    note: str,
    ttl_val: float | None,
    quota_principal: str | None,
    worktree: str,
    paths: list[str],
    path_identity: ClaimScopeIdentity | None,
    git: GitContext | None,
    require_unclaimed: bool,
    claim_request_id: str,
    via_peer: str = "",
) -> ClaimApplication:
    """Commit a parsed lease before clearing only its satisfied wait."""
    reason_code = "CLAIM_DENIED"
    with durable_state_transaction(hub.state, task_id, enabled=hub.journal is not None):
        ok, message = hub.state.claim(
            claimant,
            task_id,
            note=note,
            ttl_seconds=ttl_val,
            quota_principal=quota_principal,
            worktree=worktree,
            paths=paths,
            path_identity=path_identity,
            git=git,
            require_unclaimed=require_unclaimed,
            via_peer=via_peer,
        )
        claim = hub.state.claims.get(task_id) if ok else None
        if claim is not None and hub.journal is not None:
            record_claim(hub.journal, claim)
        elif not ok:
            reason_code = _claim_denial_reason(message)
            _record_denial(
                hub,
                claimant=claimant,
                task_id=task_id,
                reason_code=reason_code,
                worktree=worktree,
                paths=paths,
            )
    if claim is not None:
        # Only the SATISFIED wait is cleared: a claim or renewal for task U must
        # never erase the claimant's still-open wait on an unrelated task T.
        _clear_satisfied_wait(hub.waits, claimant, task_id)
        return ClaimApplication(
            ok=True,
            message=message,
            task_id=task_id,
            claim=claim,
            claim_request_id=claim_request_id,
        )
    return ClaimApplication(
        ok=False,
        message=message,
        task_id=task_id,
        claim=None,
        reason_code=reason_code,
        claim_request_id=claim_request_id,
    )


async def apply_claim_async(
    hub: LeasingContext,
    claimant: str,
    body: Mapping[str, Any],
    *,
    quota_principal: str | None = None,
    via_peer: str = "",
) -> ClaimApplication:
    """Apply and persist a claim through the serialized off-loop actor."""
    journal = hub.journal

    def mutate(state: SynapseState) -> ClaimApplication:
        candidate_context = _CandidateClaimHub(
            state=state,
            waits={waiter: set(tasks) for waiter, tasks in hub.waits.items()},
        )
        application = apply_claim(
            candidate_context,
            claimant,
            body,
            quota_principal=quota_principal,
            via_peer=via_peer,
        )
        _journal_actor_leases(hub, state)
        return application

    def persist(store: EventStore, application: ClaimApplication) -> None:
        if application.claim is not None:
            record_claim(store, application.claim)
            return
        raw_paths = body.get("paths")
        paths = [str(path) for path in raw_paths] if isinstance(raw_paths, list) else []
        _record_denial(
            hub,
            claimant=claimant,
            task_id=application.task_id,
            reason_code=application.reason_code,
            worktree=str(body.get("worktree") or ""),
            paths=paths,
        )

    def publish(application: ClaimApplication) -> None:
        if application.claim is not None:
            _clear_satisfied_wait(hub.waits, claimant, application.task_id)

    application = await hub.state_mutations.run(
        hub.state,
        mutate,
        persist=_journal_bound(journal, persist),
        publish=publish,
    )
    return application


def claim_grant_fields(claim: TaskClaim) -> dict[str, Any]:
    """Return the ``CLAIM_GRANTED`` message fields for a granted claim.

    Shared by every path that announces a grant — a direct claim broadcast and a forwarded
    claim relayed back to its originating hub — so the grant a client sees is identical
    however the claim was routed.

    Parameters
    ----------
    claim : TaskClaim
        The granted lease.

    Returns
    -------
    dict[str, Any]
        The grant fields: task id, owner, note, lease expiry, status, worktree, paths,
        additive path identity, epoch, version, checkpoint, and the opaque git
        context (``None`` when unset).
    """
    fields: dict[str, Any] = {
        "task_id": claim.task_id,
        "owner": claim.owner,
        "note": claim.note,
        "lease_expires_at": claim.lease_expires_at,
        "lease_duration_seconds": claim.lease_expires_at - claim.claimed_at,
        "status": claim.status,
        "worktree": claim.worktree,
        "paths": list(claim.paths),
        "epoch": claim.epoch,
        "ownership_epoch": claim.ownership_epoch or claim.epoch,
        "version": claim.version,
        "checkpoint": claim.checkpoint,
        "git": claim.git.as_dict() if claim.git is not None else None,
    }
    if claim.path_identity is not None:
        fields["path_identity"] = claim.path_identity.as_dict()
    return fields


def _claim_mutator(
    hub: LeasingContext,
    sender: str,
    data: Mapping[str, Any],
    quota_principal: str | None,
) -> Callable[[SynapseState], ClaimApplication]:
    """Build a claim mutation whose candidate sees the current wait graph."""

    def mutate(state: SynapseState) -> ClaimApplication:
        application = apply_claim(
            _CandidateClaimHub(
                state=state,
                waits={waiter: set(tasks) for waiter, tasks in hub.waits.items()},
            ),
            sender,
            data,
            quota_principal=quota_principal,
        )
        _journal_actor_leases(hub, state)
        return application

    return mutate


def _persist_claim_denial(
    application: ClaimApplication,
    *,
    hub: LeasingContext,
    sender: str,
    data: dict[str, Any],
) -> None:
    """Persist a refused claim through the facade's late-bound journal recorder.

    The atomic operation runs this only for a mutation without a durable draft,
    and :func:`~synapse_channel.core.handlers.leasing_drafts.prepare_claim`
    gives no draft exactly when the claim was refused. The atomic operation
    itself runs only with a journal.
    """
    raw_paths = data.get("paths")
    _record_denial(
        hub,
        claimant=sender,
        task_id=application.task_id,
        reason_code=application.reason_code,
        worktree=str(data.get("worktree") or ""),
        paths=[str(path) for path in raw_paths] if isinstance(raw_paths, list) else [],
    )


async def handle_claim(
    hub: LeasingContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Apply a scoped claim request and broadcast the grant, or deny the sender.

    Claims of holders that have stayed offline past the lease window are released first
    (:func:`~synapse_channel.core.claim_holder_presence.release_abandoned_claims`), so an
    abandoned lock never outlives that window; a holder still inside it keeps its claims.
    """
    await release_abandoned_claims(hub)
    quota_principal = hub.clients.quota_principal(websocket, fallback_agent=sender)

    mutate = _claim_mutator(hub, sender, data, quota_principal)

    prepare = partial(prepare_claim, hub=hub)

    persist_denial = partial(_persist_claim_denial, hub=hub, sender=sender, data=data)

    execution = await hub.run_atomic_operation(
        data,
        mutate,
        prepare,
        persist_uncommitted=persist_denial,
        publish=lambda application: (
            _clear_satisfied_wait(hub.waits, sender, application.task_id)
            if application.claim is not None
            else None
        ),
    )
    if execution is not None and execution.outcome in {"replayed", "conflict"}:
        assert execution.response is not None
        await hub.send_json(websocket, execution.response)
        return
    application = (
        execution.mutation
        if execution is not None
        else await apply_claim_async(
            hub,
            sender,
            data,
            quota_principal=quota_principal,
        )
    )
    await _announce_claim(
        hub,
        sender,
        data,
        websocket,
        application,
        execution,
    )


async def handle_task_update(
    hub: LeasingContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Apply an owner's status/note/data-ref update and broadcast it."""
    task_id = str(data.get("task_id") or data.get("id") or "").strip()
    if await _refuse_unfenced(
        hub, sender, data, websocket, task_id=task_id, msg_type=MessageType.ERROR
    ):
        return
    status = data.get("status")
    note = data.get("note")
    data_ref = data.get("data_ref")
    journal = hub.journal

    mutate = partial(
        update_task,
        sender=sender,
        task_id=task_id,
        status=status,
        note=note,
        data_ref=data_ref,
        data=data,
    )

    def persist(store: EventStore, result: tuple[bool, str, TaskClaim | None]) -> None:
        claim = result[2]
        if claim is not None:
            record_task_update(store, claim)

    prepare = partial(prepare_task_update, hub=hub, sender=sender, task_id=task_id)

    execution = await hub.run_atomic_operation(data, mutate, prepare)
    if execution is not None and execution.outcome in {"replayed", "conflict"}:
        assert execution.response is not None
        await hub.send_json(websocket, execution.response)
        return
    ok, message, claim = (
        execution.mutation
        if execution is not None
        else await hub.state_mutations.run(
            hub.state,
            mutate,
            persist=_journal_bound(journal, persist),
        )
    )
    await _announce_task_update(
        hub,
        sender,
        data,
        websocket,
        task_id,
        message,
        claim,
        execution,
    )


def _write_release(
    store: EventStore,
    result: tuple[bool, str],
    *,
    task_id: str,
    actor: str,
    via: str | None,
) -> None:
    """Persist an owner release unchanged, or a sidecar release with ``via``."""
    if not result[0]:
        return
    if via is None:
        record_release(store, task_id)
        return
    record_release(store, task_id, owner=actor, via=via)


def _release_checked(
    state: SynapseState,
    *,
    sender: str,
    task_id: str,
    data: dict[str, Any],
    via: str | None,
    narrowed: bool,
) -> tuple[bool, str]:
    """Release under the state lock after the sidecar trigger check.

    The claim's ``auto_release_on`` is read here, inside the mutation the
    state actor holds its lock around, and the release sees that same claim.
    A missing or foreign claim is left to the ordinary release.
    """
    if via is not None and narrowed:
        claim = state.claims.get(task_id)
        if claim is not None and claim.owner == sender:
            reason = sidecar_trigger_refusal(
                task_id, claim_release_mode(claim.git), str(data.get("trigger") or "")
            )
            if reason is not None:
                return False, reason
    return release_task(state, sender=sender, task_id=task_id, data=data)


async def _deny_release(
    hub: LeasingContext, websocket: Any, sender: str, task_id: str, message: str
) -> None:
    """Tell the sender its release was refused."""
    await hub.send_json(
        websocket,
        hub.system(
            message,
            msg_type=MessageType.RELEASE_DENIED,
            target=sender,
            task_id=task_id,
        ),
    )


async def handle_release(
    hub: LeasingContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Release a task and broadcast it, or deny the sender."""
    task_id = str(data.get("task_id") or data.get("payload") or "").strip()
    subject = acting_release(sender)
    if subject is None:
        await _deny_release(hub, websocket, sender, task_id, "release sidecar name is not a seat")
        return
    actor, via = subject
    if await _refuse_unfenced(
        hub, sender, data, websocket, task_id=task_id, msg_type=MessageType.RELEASE_DENIED
    ):
        return
    journal = hub.journal
    narrowed = via is not None and hub.release_sidecar_is_narrowed(websocket)
    mutate = partial(
        _release_checked, sender=actor, task_id=task_id, data=data, via=via, narrowed=narrowed
    )

    def persist(store: EventStore, result: tuple[bool, str]) -> None:
        _write_release(store, result, task_id=task_id, actor=actor, via=via)

    prepared_progress: list[ProgressNote] = []

    publish = partial(_publish_release, hub=hub, prepared_progress=prepared_progress)

    prepare = partial(
        prepare_release,
        hub=hub,
        sender=actor,
        task_id=task_id,
        data=data,
        prepared_progress=prepared_progress,
        via=via,
    )

    execution = await hub.run_atomic_operation(data, mutate, prepare, publish=publish)
    if execution is not None and execution.outcome in {"replayed", "conflict"}:
        assert execution.response is not None
        await hub.send_json(websocket, execution.response)
        return
    ok, message = (
        execution.mutation
        if execution is not None
        else await hub.state_mutations.run(
            hub.state,
            mutate,
            persist=_journal_bound(journal, persist),
            publish=publish,
        )
    )
    await _announce_release(
        hub,
        sender,
        data,
        websocket,
        task_id,
        ok,
        message,
        execution,
        prepared_progress,
        prepare,
    )


async def _record_release_receipt_progress(hub: LeasingContext, receipt: ReleaseReceipt) -> None:
    """Record a release receipt as a blackboard assessment note."""
    ok, result = hub.blackboard.post_progress(
        task_id=str(receipt["task_id"]),
        author=str(receipt["owner"]),
        kind=RELEASE_RECEIPT_NOTE_KIND,
        text=format_release_receipt_note(receipt),
    )
    if not ok or isinstance(result, str):
        return
    note = result
    if hub.journal is not None:
        record_ledger_progress(hub.journal, note)
    await hub.broadcast(
        hub.system(
            f"Release receipt from {receipt['owner']}",
            msg_type=MessageType.LEDGER_PROGRESS_POSTED,
            note=note.as_dict(),
        )
    )


async def _broadcast_progress(hub: LeasingContext, note: ProgressNote, message: str) -> None:
    """Broadcast a progress note already committed with an atomic operation."""
    await hub.broadcast(
        hub.system(
            message,
            msg_type=MessageType.LEDGER_PROGRESS_POSTED,
            note=note.as_dict(),
        )
    )


async def handle_handoff(
    hub: LeasingContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Transfer an owned task to an online agent and broadcast it, or deny.

    The recipient must be currently online so the work actually moves to a
    present agent. On success the move is also recorded as a progress note on
    the shared blackboard, so the supervisor sees who handed what to whom.
    """
    task_id = str(data.get("task_id") or "").strip()
    if await _refuse_unfenced(
        hub, sender, data, websocket, task_id=task_id, msg_type=MessageType.HANDOFF_DENIED
    ):
        return
    to_agent = str(data.get("to_agent") or data.get("target") or "").strip()
    note = data.get("note")
    journal = hub.journal

    if to_agent and to_agent not in hub.agent_sockets:
        await hub.send_json(
            websocket,
            hub.system(
                f"Handoff target '{to_agent}' is not online.",
                msg_type=MessageType.HANDOFF_DENIED,
                target=sender,
                task_id=task_id,
            ),
        )
        return

    await _apply_handoff_request(hub, sender, data, websocket, task_id, to_agent, note, journal)


async def _record_handoff_progress(
    hub: LeasingContext, task_id: str, from_agent: str, to_agent: str, context: str
) -> None:
    """Log a handoff as a progress note and broadcast it to observers."""
    text = f"handed off to {to_agent}: {context}" if context else f"handed off to {to_agent}"
    note = hub.blackboard.note(task_id=task_id, author=from_agent, text=text)
    if hub.journal is not None:
        record_ledger_progress(hub.journal, note)
    await hub.broadcast(
        hub.system(
            f"Progress from {from_agent}",
            msg_type=MessageType.LEDGER_PROGRESS_POSTED,
            note=note.as_dict(),
        )
    )


async def handle_checkpoint(
    hub: LeasingContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Save a resume checkpoint on an owned task, acking the owner, or deny.

    The checkpoint is durable and survives lease expiry, so a later claimant
    of the same task resumes from it. The ack is private to the owner.
    """
    task_id = str(data.get("task_id") or "").strip()
    if await _refuse_unfenced(
        hub, sender, data, websocket, task_id=task_id, msg_type=MessageType.CHECKPOINT_DENIED
    ):
        return
    checkpoint = str(data.get("checkpoint") or data.get("payload") or "")
    journal = hub.journal

    mutate = partial(
        save_checkpoint, sender=sender, task_id=task_id, checkpoint=checkpoint, data=data
    )

    def persist(store: EventStore, result: tuple[bool, str, TaskClaim | None]) -> None:
        claim = result[2]
        if claim is not None:
            record_checkpoint(store, claim)

    prepare = partial(prepare_checkpoint, hub=hub, sender=sender, task_id=task_id)

    execution = await hub.run_atomic_operation(data, mutate, prepare)
    if execution is not None and execution.outcome in {"replayed", "conflict"}:
        assert execution.response is not None
        await hub.send_json(websocket, execution.response)
        return
    ok, message, claim = (
        execution.mutation
        if execution is not None
        else await hub.state_mutations.run(
            hub.state,
            mutate,
            persist=_journal_bound(journal, persist),
        )
    )
    if claim is not None:
        if execution is not None:
            saved = execution.response
        else:
            draft = prepare((ok, message, claim))
            assert draft is not None
            saved = draft.response
        assert saved is not None
        if execution is None:
            hub.remember(data, saved)
        await hub.send_json(websocket, saved)
        if execution is not None:
            await hub.settle_atomic_operation(data)
        return
    await hub.send_json(
        websocket,
        hub.system(
            message,
            msg_type=MessageType.CHECKPOINT_DENIED,
            target=sender,
            task_id=task_id,
        ),
    )


async def _announce_claim(
    hub: LeasingContext,
    sender: str,
    data: dict[str, Any],
    websocket: Any,
    application: ClaimApplication,
    execution: AtomicExecution | None,
) -> None:
    """Announce the authoritative claim outcome in its original order."""
    if application.claim is not None:
        hub.counters.claims_granted += 1
        grant = (
            execution.response
            if execution is not None
            else hub.system(
                application.message,
                msg_type=MessageType.CLAIM_GRANTED,
                **claim_grant_fields(application.claim),
                renewal_id=application.renewal_id,
                claim_request_id=application.claim_request_id,
            )
        )
        assert grant is not None
        if execution is None:
            hub.remember(data, grant)
        await hub.broadcast(grant)
        if execution is not None:
            await hub.settle_atomic_operation(data)
        return
    hub.counters.claims_denied += 1
    await hub.send_json(
        websocket,
        hub.system(
            application.message,
            msg_type=MessageType.CLAIM_DENIED,
            target=sender,
            task_id=application.task_id,
            reason_code=application.reason_code,
            renewal_id=application.renewal_id,
            claim_request_id=application.claim_request_id,
        ),
    )


async def _announce_task_update(
    hub: LeasingContext,
    sender: str,
    data: dict[str, Any],
    websocket: Any,
    task_id: str,
    message: str,
    claim: TaskClaim | None,
    execution: AtomicExecution | None,
) -> None:
    """Announce the authoritative task update outcome in its original order."""
    if claim is not None:
        updated = (
            execution.response
            if execution is not None
            else hub.system(
                message,
                msg_type=MessageType.TASK_UPDATED,
                task_id=task_id,
                owner=sender,
                status=claim.status,
                data_ref=claim.data_ref,
                version=claim.version,
            )
        )
        assert updated is not None
        if execution is None:
            hub.remember(data, updated)
        await hub.broadcast(updated)
        if execution is not None:
            await hub.settle_atomic_operation(data)
    else:
        await hub.send_json(
            websocket, hub.system(message, msg_type=MessageType.ERROR, target=sender)
        )


async def _announce_release(
    hub: LeasingContext,
    sender: str,
    data: dict[str, Any],
    websocket: Any,
    task_id: str,
    ok: bool,
    message: str,
    execution: AtomicExecution | None,
    prepared_progress: list[ProgressNote],
    prepare: Callable[[tuple[bool, str]], OperationDraft | None],
) -> None:
    """Announce the authoritative release outcome in its original order."""
    if ok:
        hub.counters.releases_granted += 1
        if execution is not None:
            granted = execution.response
        else:
            draft = prepare((ok, message))
            assert draft is not None
            granted = draft.response
        assert granted is not None
        receipt = granted["receipt"]
        if execution is None:
            hub.remember(data, granted)
        await hub.broadcast(granted)
        if execution is not None and prepared_progress:
            note = prepared_progress[0]
            await _broadcast_progress(hub, note, f"Release receipt from {sender}")
        elif release_receipt_has_evidence(receipt):
            await _record_release_receipt_progress(hub, receipt)
        if execution is not None:
            await hub.settle_atomic_operation(data)
        return
    log_release_refusal(data, sender, message)
    await hub.send_json(
        websocket,
        hub.system(
            message,
            msg_type=MessageType.RELEASE_DENIED,
            target=sender,
            task_id=task_id,
            **release_reply_binding(data),
        ),
    )


async def _announce_handoff(
    hub: LeasingContext,
    sender: str,
    data: dict[str, Any],
    websocket: Any,
    task_id: str,
    to_agent: str,
    ok: bool,
    message: str,
    claim: TaskClaim | None,
    execution: AtomicExecution | None,
    prepared_progress: list[ProgressNote],
    prepare: Callable[[tuple[bool, str, TaskClaim | None]], OperationDraft | None],
) -> None:
    """Announce the authoritative handoff outcome in its original order."""
    if claim is None:
        await hub.send_json(
            websocket,
            hub.system(
                message,
                msg_type=MessageType.HANDOFF_DENIED,
                target=sender,
                task_id=task_id,
            ),
        )
        return

    # Receiving task X clears only the recipient's wait on X, never a wait on
    # an unrelated task the recipient is still blocked on.
    if execution is not None and prepared_progress:
        note = prepared_progress[0]
        await _broadcast_progress(hub, note, f"Progress from {sender}")
    else:
        await _record_handoff_progress(hub, task_id, sender, to_agent, claim.note)
    if execution is not None:
        granted = execution.response
    else:
        draft = prepare((ok, message, claim))
        assert draft is not None
        granted = draft.response
    assert granted is not None
    if execution is None:
        hub.remember(data, granted)
    await hub.broadcast(granted)
    if execution is not None:
        await hub.settle_atomic_operation(data)


def _publish_release(
    result: tuple[bool, str],
    *,
    hub: LeasingContext,
    prepared_progress: list[ProgressNote],
) -> None:
    """Prune released wait edges and restore only committed progress."""
    if result[0]:
        # A released task has no holder: prune its wait edges so they
        # cannot refuse a later legitimate wait as a false positive.
        hub.waits = prune_waits(hub.waits, hub.state.claims)
        if prepared_progress:
            hub.blackboard.restore_progress(prepared_progress[0])


async def _apply_handoff_request(
    hub: LeasingContext,
    sender: str,
    data: dict[str, Any],
    websocket: Any,
    task_id: str,
    to_agent: str,
    note: Any,
    journal: EventStore | None,
) -> None:
    """Commit an admitted handoff before announcing its progress and grant."""
    mutate = partial(
        handoff_task, sender=sender, task_id=task_id, to_agent=to_agent, note=note, data=data
    )

    def persist(store: EventStore, result: tuple[bool, str, TaskClaim | None]) -> None:
        claim = result[2]
        if claim is not None:
            record_handoff(store, claim, actor=sender)

    prepared_progress: list[ProgressNote] = []

    def publish(result: tuple[bool, str, TaskClaim | None]) -> None:
        if result[2] is not None:
            _clear_satisfied_wait(hub.waits, to_agent, task_id)
            if prepared_progress:
                hub.blackboard.restore_progress(prepared_progress[0])

    prepare = partial(
        prepare_handoff,
        hub=hub,
        sender=sender,
        task_id=task_id,
        to_agent=to_agent,
        prepared_progress=prepared_progress,
    )

    execution = await hub.run_atomic_operation(data, mutate, prepare, publish=publish)
    if execution is not None and execution.outcome in {"replayed", "conflict"}:
        assert execution.response is not None
        await hub.send_json(websocket, execution.response)
        return
    ok, message, claim = (
        execution.mutation
        if execution is not None
        else await hub.state_mutations.run(
            hub.state,
            mutate,
            persist=_journal_bound(journal, persist),
            publish=publish,
        )
    )
    await _announce_handoff(
        hub,
        sender,
        data,
        websocket,
        task_id,
        to_agent,
        ok,
        message,
        claim,
        execution,
        prepared_progress,
        prepare,
    )


async def handle_wait_request(
    hub: LeasingContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Register an advisory wait for a held task, refusing deadlock.

    The wait is advisory: the hub records that ``sender`` waits for whoever
    holds ``task_id`` and refuses the request if registering it would close a
    wait-for cycle (a hold-and-wait deadlock). The waiter is expected to retry
    its claim when the holder releases; the wait clears on its next successful
    claim or on disconnect.

    Parameters
    ----------
    hub : LeasingContext
        The hub whose wait graph and transport the handler uses.
    sender : str
        The agent requesting to wait.
    data : dict[str, Any]
        The request; ``task_id`` is the task to wait for.
    websocket : Any
        The requesting socket.
    """
    task_id = str(data.get("task_id") or data.get("payload") or "").strip()
    claim = hub.state.claims.get(task_id)
    if claim is None:
        await hub.send_json(
            websocket,
            hub.system(
                f"Task '{task_id}' is not claimed; nothing to wait for.",
                msg_type=MessageType.WAIT_DENIED,
                target=sender,
                task_id=task_id,
            ),
        )
        return
    holder = claim.owner
    if holder == sender:
        await hub.send_json(
            websocket,
            hub.system(
                f"You already hold '{task_id}'.",
                msg_type=MessageType.WAIT_DENIED,
                target=sender,
                task_id=task_id,
            ),
        )
        return
    if would_create_cycle(hub.waits, hub.state.claims, sender, holder):
        await hub.send_json(
            websocket,
            hub.system(
                f"Waiting for '{task_id}' held by {holder} would deadlock.",
                msg_type=MessageType.WAIT_DENIED,
                target=sender,
                task_id=task_id,
                holder=holder,
            ),
        )
        return
    # The edge keys the waited TASK, not the incumbent holder: ownership is
    # resolved live at cycle-check time, so a later handoff or release can
    # never leave a stale agent edge behind.
    hub.waits.setdefault(sender, set()).add(task_id)
    await hub.send_json(
        websocket,
        hub.system(
            f"Waiting for '{task_id}' held by {holder}.",
            msg_type=MessageType.WAIT_GRANTED,
            target=sender,
            task_id=task_id,
            holder=holder,
        ),
    )


VERB_SPECS = (
    VerbSpec(
        request_types=(MessageType.CLAIM,),
        handler=handle_claim,
        reply_types=(
            MessageType.CLAIM_GRANTED,
            MessageType.CLAIM_DENIED,
            MessageType.RELEASE_GRANTED,
        ),
        mutates=True,
        replay_protected=True,
        mutation_guarded=True,
        accesses=claim_access,
        event_kinds=(
            EventKind.CLAIM,
            EventKind.CLAIM_DENIAL,
            EventKind.RELEASE,
        ),
        minimum_wire_version=1,
        commands=(
            "git-claim",
            "lock",
        ),
    ),
    VerbSpec(
        request_types=(MessageType.RELEASE,),
        handler=handle_release,
        reply_types=(
            MessageType.RELEASE_GRANTED,
            MessageType.RELEASE_DENIED,
            MessageType.LEDGER_PROGRESS_POSTED,
        ),
        mutates=True,
        replay_protected=True,
        mutation_guarded=True,
        accesses=release_access,
        event_kinds=(
            EventKind.RELEASE,
            EventKind.LEDGER_PROGRESS,
        ),
        minimum_wire_version=1,
        commands=(
            "release",
            "git-release",
        ),
    ),
    VerbSpec(
        request_types=(MessageType.WAIT_REQUEST,),
        handler=handle_wait_request,
        reply_types=(
            MessageType.WAIT_GRANTED,
            MessageType.WAIT_DENIED,
        ),
        mutates=True,
        replay_protected=False,
        mutation_guarded=False,
        accesses=None,
        event_kinds=(),
        minimum_wire_version=1,
        commands=(),
    ),
    VerbSpec(
        request_types=(MessageType.TASK_UPDATE,),
        handler=handle_task_update,
        reply_types=(MessageType.TASK_UPDATED,),
        mutates=True,
        replay_protected=True,
        mutation_guarded=True,
        accesses=task_update_access,
        event_kinds=(EventKind.TASK_UPDATE,),
        minimum_wire_version=1,
        commands=(),
    ),
    VerbSpec(
        request_types=(MessageType.HANDOFF,),
        handler=handle_handoff,
        reply_types=(
            MessageType.HANDOFF_GRANTED,
            MessageType.HANDOFF_DENIED,
            MessageType.LEDGER_PROGRESS_POSTED,
        ),
        mutates=True,
        replay_protected=True,
        mutation_guarded=True,
        accesses=handoff_access,
        event_kinds=(
            EventKind.HANDOFF,
            EventKind.LEDGER_PROGRESS,
        ),
        minimum_wire_version=1,
        commands=(),
    ),
    VerbSpec(
        request_types=(MessageType.CHECKPOINT,),
        handler=handle_checkpoint,
        reply_types=(
            MessageType.CHECKPOINT_SAVED,
            MessageType.CHECKPOINT_DENIED,
        ),
        mutates=True,
        replay_protected=True,
        mutation_guarded=True,
        accesses=field_access(CLAIM, "claim", "task_id", strip=True),
        event_kinds=(EventKind.CHECKPOINT,),
        minimum_wire_version=1,
        commands=(),
    ),
)
