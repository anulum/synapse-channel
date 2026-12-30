# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — typed journal reconstruction by event family
"""Apply retained journal facts without re-running live admission algorithms."""

from __future__ import annotations

from collections import OrderedDict, deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from synapse_channel.core.channels import is_channel_chat
from synapse_channel.core.event_row_recovery import CorruptEventRow
from synapse_channel.core.ledger import Blackboard, LedgerTask, ProgressNote
from synapse_channel.core.notification_events import event_activity
from synapse_channel.core.operator_relay_approval import RelayApprovalLedger
from synapse_channel.core.persistence import StoredEvent
from synapse_channel.core.state import ResourceOffer, SynapseState, TaskClaim

if TYPE_CHECKING:
    from synapse_channel.core.journal import EventKind, UnsupportedProtectedWriteHistoryError


@dataclass
class ReplayContext:
    """Mutable projections accumulated in journal sequence order.

    Attributes
    ----------
    state : SynapseState
        Coordination projection, with its caller-selected bounds.
    blackboard : Blackboard
        Plan projection, with its caller-selected bounds.
    chat_history : deque[dict[str, Any]]
        Retained chat facts, ordered by their most recent event; its bound is the caller's.
    idempotency : OrderedDict[str, dict[str, Any]]
        Latest responses by key, ordered by their most recent event.
    finding_counts_by_actor : dict[str, int]
        Retained finding counts by actor.
    relay_approvals : RelayApprovalLedger
        Validated relay approval transitions.
    corrupt_rows : list[CorruptEventRow]
        Safe markers that keep incomplete reconstruction observable.
    message_seq : int, default=0
        Greatest retained chat message identifier.
    epoch_seq : int, default=0
        Greatest retained claim epoch identifier.
    max_responses : int | None, default=None
        Most responses kept; the oldest key leaves first. ``None`` keeps every key.
    """

    state: SynapseState
    blackboard: Blackboard
    chat_history: deque[dict[str, Any]]
    idempotency: OrderedDict[str, dict[str, Any]]
    finding_counts_by_actor: dict[str, int]
    relay_approvals: RelayApprovalLedger
    corrupt_rows: list[CorruptEventRow]
    message_seq: int = 0
    epoch_seq: int = 0
    max_responses: int | None = None


@dataclass(frozen=True, kw_only=True)
class ReplayPorts:
    """Deferred decoders and custody checks retained by the journal owner.

    Attributes
    ----------
    claim : Callable[[dict[str, Any]], TaskClaim]
        Decodes a persisted claim snapshot.
    ledger_task : Callable[[dict[str, Any]], LedgerTask]
        Decodes a persisted plan task snapshot.
    progress : Callable[[dict[str, Any]], ProgressNote]
        Decodes a persisted progress note snapshot.
    protected_task_held : Callable[[str], bool]
        Whether a task is in protected custody.
    protected_scope_held : Callable[[TaskClaim], bool]
        Whether a claim's complete scope is in protected custody.
    scope_checked_kinds : frozenset[str]
        Claim mutations that must also check protected scopes.
    protected_restorers : Mapping[str, Callable[[StoredEvent], None]]
        Explicitly supported protected-history reconstruction callbacks.
    unsupported : Callable[[str], UnsupportedProtectedWriteHistoryError]
        Existing typed refusal constructor for unsupported or conflicting custody.
    """

    claim: Callable[[dict[str, Any]], TaskClaim]
    ledger_task: Callable[[dict[str, Any]], LedgerTask]
    progress: Callable[[dict[str, Any]], ProgressNote]
    protected_task_held: Callable[[str], bool]
    protected_scope_held: Callable[[TaskClaim], bool]
    scope_checked_kinds: frozenset[str]
    protected_restorers: Mapping[str, Callable[[StoredEvent], None]]
    unsupported: Callable[[str], UnsupportedProtectedWriteHistoryError]


ReplayApplier = Callable[[ReplayContext, ReplayPorts, StoredEvent], None]
"""Apply one known event to its owning projections."""


def _claim(context: ReplayContext, ports: ReplayPorts, event: StoredEvent) -> None:
    claim = ports.claim(event.payload)
    if ports.protected_task_held(claim.task_id) or (
        event.kind in ports.scope_checked_kinds and ports.protected_scope_held(claim)
    ):
        raise ports.unsupported(
            f"legacy claim mutation conflicts with protected custody at sequence {event.seq}"
        )
    context.state.restore_claim(
        claim,
        legacy_handoff=(
            event.kind == "handoff"
            and event_activity(event.kind, event.payload, claim.owner) is None
        ),
    )
    context.state.last_seen[claim.owner] = claim.claimed_at
    context.epoch_seq = max(context.epoch_seq, claim.epoch)


def _claim_set_granted(context: ReplayContext, ports: ReplayPorts, event: StoredEvent) -> None:
    """Restore every member of one granted set after all of them decode."""
    raw_members = event.payload.get("members")
    members = raw_members if isinstance(raw_members, list) else []
    claims = [ports.claim(dict(member)) for member in members if isinstance(member, dict)]
    if len(claims) != len(members):
        return
    for claim in claims:
        if ports.protected_task_held(claim.task_id):
            raise ports.unsupported(
                f"claim set conflicts with protected custody at sequence {event.seq}"
            )
        context.state.restore_claim(claim)
        context.state.last_seen[claim.owner] = claim.claimed_at
        context.epoch_seq = max(context.epoch_seq, claim.epoch)


def _release(context: ReplayContext, ports: ReplayPorts, event: StoredEvent) -> None:
    task = str(event.payload["task_id"])
    if ports.protected_task_held(task):
        raise ports.unsupported(
            f"legacy release conflicts with protected custody at sequence {event.seq}"
        )
    claim = context.state.claims.get(task)
    if event.payload.get("cause") == "lease_lapsed" and claim is not None:
        if event.payload.get("epoch", claim.epoch) != claim.epoch:
            return  # the end of an earlier lease takes nothing from the claim after it
        if claim.checkpoint:
            context.state.expired_checkpoints[task] = claim.checkpoint
    context.state.restore_release(task)


def _resource(context: ReplayContext, _ports: ReplayPorts, event: StoredEvent) -> None:
    payload = event.payload
    offer = ResourceOffer(
        agent=str(payload["agent"]),
        kind=str(payload["kind"]),
        name=str(payload["name"]),
        capacity=int(payload.get("capacity", 1)),
        meta=dict(payload.get("meta", {})),
        offered_at=float(payload["offered_at"]),
    )
    context.state.resources[f"{offer.agent}:{offer.kind}:{offer.name}"] = offer


def _ledger_task(context: ReplayContext, ports: ReplayPorts, event: StoredEvent) -> None:
    task = ports.ledger_task(event.payload)
    context.blackboard.restore_task(
        task,
        notification_recorded=event_activity(event.kind, event.payload, task.suggested_owner)
        is not None,
    )


def _progress(context: ReplayContext, ports: ReplayPorts, event: StoredEvent) -> None:
    context.blackboard.restore_progress(ports.progress(event.payload))


def _chat(context: ReplayContext, _ports: ReplayPorts, event: StoredEvent) -> None:
    if not is_channel_chat(event.payload):
        context.chat_history.append(event.payload)
    context.message_seq = max(context.message_seq, int(event.payload.get("msg_id", 0)))


def _idempotency(context: ReplayContext, _ports: ReplayPorts, event: StoredEvent) -> None:
    key = str(event.payload.get("key", ""))
    if key:
        context.idempotency[key] = dict(event.payload.get("response", {}))
        context.idempotency.move_to_end(key)
        if context.max_responses is not None and len(context.idempotency) > context.max_responses:
            context.idempotency.popitem(last=False)


def _finding(context: ReplayContext, _ports: ReplayPorts, event: StoredEvent) -> None:
    provenance = event.payload.get("provenance")
    if isinstance(provenance, dict):
        actor = str(provenance.get("actor") or "").strip()
        if actor:
            counts = context.finding_counts_by_actor
            counts[actor] = counts.get(actor, 0) + 1


def _relay(context: ReplayContext, _ports: ReplayPorts, event: StoredEvent) -> None:
    context.relay_approvals.restore_audit(event.payload)


def _corrupt(context: ReplayContext, _ports: ReplayPorts, event: StoredEvent) -> None:
    context.corrupt_rows.append(CorruptEventRow.from_payload(event.seq, event.payload))


def event_appliers(kinds: type[EventKind]) -> dict[str, ReplayApplier]:
    """Bind reconstruction families to the journal's existing event vocabulary.

    Parameters
    ----------
    kinds : type[EventKind]
        The owner's canonical tags, including claim snapshot aliases.

    Returns
    -------
    dict[str, ReplayApplier]
        Ordinary supported event appliers. Unknown ordinary kinds are omitted;
        protected kinds use explicitly enrolled restorers before this registry.
    """
    # Checkpoint and handoff persist full post-mutation claim snapshots: the
    # same decoder restores their checkpoint fields and new owner exactly.
    # Recall is telemetry for downstream memory, without coordination authority.
    # Findings restore provenance counts only; their bodies remain memory facts.
    return {
        kinds.CLAIM: _claim,
        kinds.CLAIM_SET_GRANTED: _claim_set_granted,
        kinds.TASK_UPDATE: _claim,
        kinds.CHECKPOINT: _claim,
        kinds.HANDOFF: _claim,
        kinds.RELEASE: _release,
        kinds.RESOURCE: _resource,
        kinds.LEDGER_TASK: _ledger_task,
        kinds.LEDGER_PROGRESS: _progress,
        kinds.CHAT: _chat,
        kinds.IDEMPOTENCY: _idempotency,
        kinds.FINDING: _finding,
        kinds.OPERATOR_RELAY: _relay,
        kinds.CORRUPT: _corrupt,
    }


def apply_event(
    context: ReplayContext,
    ports: ReplayPorts,
    appliers: Mapping[str, ReplayApplier],
    event: StoredEvent,
) -> None:
    """Restore one event, refusing unknown protected custody before ordinary dispatch.

    Parameters
    ----------
    context : ReplayContext
        Accumulated replay state.
    ports : ReplayPorts
        Reconstruction authority, including the protected restorers.
    appliers : Mapping[str, ReplayApplier]
        Ordinary event-family registry.
    event : StoredEvent
        Next retained fact, supplied in journal sequence order.

    Raises
    ------
    UnsupportedProtectedWriteHistoryError
        If protected custody has no enrolled restorer. Unknown ordinary kinds
        remain audit-only and do not acquire coordination authority.
    """
    protected = ports.protected_restorers.get(event.kind)
    if protected is not None:
        protected(event)
        return
    if event.kind == "protected_write" or event.kind.startswith("protected_write_"):
        raise ports.unsupported(
            f"unsupported protected-write history at sequence {event.seq}; "
            "custody reconciliation is required before authority can resume"
        )
    applier = appliers.get(event.kind)
    if applier is not None:
        applier(context, ports, event)
