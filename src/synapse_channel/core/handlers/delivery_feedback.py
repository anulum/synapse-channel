# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — sender-visible liveness warnings and delivery receipts
"""Build private sender feedback for one chat-delivery verdict.

The messaging handler owns routing and durability. This module owns the two
private responses that explain its result to the sender: an advisory liveness
warning for matched-but-questionable recipients and the authoritative delivery
receipt. Keeping those renderings here prevents the hot chat handler from also
becoming a receipt, audit-projection, and wake-capability module.
"""

from __future__ import annotations

import time
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Literal

from synapse_channel.core.agent_liveness import waiter_sidecar_names
from synapse_channel.core.delivery_receipts import (
    deferred_receipt_payload,
    expired_receipt_payload,
    immediate_receipt_payload,
    requested_receipt_payload,
)
from synapse_channel.core.directed_delivery_liveness import (
    NO_LIVE_RECIPIENT,
    RECIPIENT_TRANSPORT_UNAVAILABLE,
    DeliveryLiveness,
)
from synapse_channel.core.journal import (
    EventKind,
    record_delivery_receipt_expired,
    record_delivery_receipt_immediate,
    record_delivery_receipt_requested,
)
from synapse_channel.core.pending_receipts import ReceiptEntry
from synapse_channel.core.persistence import DeliveryReceiptTransition
from synapse_channel.core.persistence_receipt_outbox import RETIRED_REASON_EPHEMERAL_SENDER
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.receipt_receiver_evidence import TRANSPORT_RESULTS, logical_capabilities
from synapse_channel.core.waiter_identity import (
    DEFAULT_UNDELIVERED_RECEIPT_TTL_SECONDS,
    SEND_SIDECAR_SUFFIX,
    is_ephemeral_send_name,
    is_send_sidecar_name,
    is_waiter,
    seat_owner,
)
from synapse_channel.core.wake_capability import (
    WAKE_PASSIVE,
    WAKE_UNKNOWN,
    wake_capability_label,
)

if TYPE_CHECKING:
    from synapse_channel.core.handlers.messaging_contexts import (
        DeliveryFeedbackContext as DeliveryFeedbackContext,
    )


def _recipient_wake_capability(hub: DeliveryFeedbackContext, recipient: str) -> str:
    """Return the best declared wake capability for one logical recipient."""
    direct = hub.wake_capability_of(recipient)
    if direct != WAKE_UNKNOWN:
        return direct
    mailbox, pane = waiter_sidecar_names(recipient)
    pane_capability = hub.wake_capability_of(pane)
    if pane_capability != WAKE_UNKNOWN:
        return pane_capability
    return hub.wake_capability_of(mailbox)


def _recipient_wake_capabilities(
    hub: DeliveryFeedbackContext, recipients: Iterable[str]
) -> dict[str, str]:
    """Return normalized wake capabilities keyed by logical recipient name."""
    return {recipient: _recipient_wake_capability(hub, recipient) for recipient in recipients}


def _render_recipient_with_capability(recipient: str, capability: str) -> str:
    """Render one receipt recipient with its declared wake-capability label."""
    if capability == WAKE_UNKNOWN:
        return recipient
    return f"{recipient} ({wake_capability_label(capability)})"


def _failure_payload(target: str, decision: DeliveryLiveness) -> str:
    """Return the human delivery-failure line for a negative verdict."""
    if decision.reason == NO_LIVE_RECIPIENT:
        stale = ", ".join(decision.stale_recipients)
        return f"delivery failed: no live recipient matched {target}; stale sockets: {stale}"
    if decision.reason == RECIPIENT_TRANSPORT_UNAVAILABLE:
        return f"delivery failed: no recipient transport completed a write for {target}"
    return f"delivery failed: no online recipient matched {target}"


def _delivery_receipt_frame(
    hub: DeliveryFeedbackContext,
    *,
    sender: str,
    target: str,
    msg_id: int,
    decision: DeliveryLiveness,
    message_seq: int | None = None,
    dead_lettered: bool = False,
    client_msg_id: str = "",
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the exact wire frame and durable payload for an immediate verdict."""
    capabilities = (
        logical_capabilities(
            decision.matched_recipients, dict(decision.transport_wake_capabilities)
        )
        if decision.transport_wake_capabilities is not None
        else _recipient_wake_capabilities(hub, decision.matched_recipients)
    )
    capability_source = (
        TRANSPORT_RESULTS if decision.transport_wake_capabilities is not None else ""
    )
    if decision.delivered:
        rendered = (
            _render_recipient_with_capability(recipient, capabilities[recipient])
            for recipient in decision.live_recipients
        )
        text = f"delivered to {', '.join(rendered)}"
        if decision.unreached_targets:
            text += f"; not reached: {', '.join(decision.unreached_targets)}"
    else:
        text = _failure_payload(target, decision)
    recorded_dead_letter = bool(dead_lettered and not decision.delivered)
    audit = immediate_receipt_payload(
        sender=sender,
        target=target,
        message_id=msg_id,
        message_seq=message_seq or 0,
        delivered=decision.delivered,
        recipients=decision.live_recipients,
        matched_recipients=decision.matched_recipients,
        stale_recipients=decision.stale_recipients,
        reason=decision.reason,
        dead_lettered=recorded_dead_letter,
        recipient_wake_capabilities=capabilities,
        recipient_wake_capabilities_source=capability_source,
        client_msg_id=client_msg_id,
        unreached_targets=decision.unreached_targets,
    )
    correlation = {"client_msg_id": client_msg_id} if client_msg_id else {}
    frame = hub.system(
        text,
        msg_type=MessageType.DELIVERY_RECEIPT,
        target=sender,
        message_target=target,
        message_id=msg_id,
        **({"message_seq": message_seq} if message_seq is not None else {}),
        delivered=decision.delivered,
        deferred=False,
        recipients=list(decision.live_recipients),
        matched_recipients=list(decision.matched_recipients),
        stale_recipients=list(decision.stale_recipients),
        reason=decision.reason,
        dead_lettered=recorded_dead_letter,
        recipient_wake_capabilities=capabilities,
        recipient_wake_capabilities_source=capability_source,
        unreached_targets=list(decision.unreached_targets),
        **correlation,
    )
    return frame, audit


async def warn_stale_recipients(
    hub: DeliveryFeedbackContext,
    websocket: Any,
    *,
    sender: str,
    target: str,
    msg_id: int,
    decision: DeliveryLiveness,
) -> None:
    """Privately explain stale or passive matches to the directed sender.

    Parameters
    ----------
    hub : DeliveryFeedbackContext
        Hub transport and wake-capability view.
    websocket : Any
        Sender socket receiving the private warning.
    sender : str
        Identity of the directed sender, who receives the warning.
    target : str
        Original target of the message.
    msg_id : int
        Hub-local chat identifier tied to the warning.
    decision : DeliveryLiveness
        Consume-liveness partition computed before routing.
    """
    capabilities = _recipient_wake_capabilities(hub, decision.matched_recipients)
    passive = tuple(
        recipient for recipient, capability in capabilities.items() if capability == WAKE_PASSIVE
    )
    if not decision.stale_recipients and not passive:
        return
    clauses: list[str] = []
    if decision.stale_recipients:
        clauses.append(
            f"{', '.join(decision.stale_recipients)} present but not proven live — no armed "
            "waiter and no recent reaction"
        )
    if passive:
        clauses.append(
            f"{', '.join(passive)} reached only a passive receiver — socket delivery does "
            "not prove an agent pane was woken"
        )
    if not decision.delivered:
        clauses.append("delivery classified no_live_recipient and dead-lettered")
    await hub.send_json(
        websocket,
        hub.system(
            "; ".join(clauses) + "; a directed message may sit unread",
            msg_type=MessageType.RECIPIENT_LIVENESS_WARNING,
            target=sender,
            message_target=target,
            message_id=msg_id,
            delivered=decision.delivered,
            dead_lettered=not decision.delivered,
            reason=decision.reason,
            matched_recipients=list(decision.matched_recipients),
            stale_recipients=list(decision.stale_recipients),
            passive_recipients=list(passive),
            recipient_wake_capabilities=capabilities,
        ),
    )


async def send_delivery_receipt(
    hub: DeliveryFeedbackContext,
    websocket: Any,
    *,
    sender: str,
    target: str,
    msg_id: int,
    decision: DeliveryLiveness,
    message_seq: int | None = None,
    dead_lettered: bool = False,
    client_msg_id: str = "",
) -> None:
    """Send and, when possible, journal one authoritative delivery receipt.

    Parameters
    ----------
    hub : DeliveryFeedbackContext
        Hub transport and optional durable journal.
    websocket : Any
        Sender socket receiving the private receipt.
    sender : str
        Identity of the original sender, who receives the receipt.
    target : str
        Original target of the message.
    msg_id : int
        Hub-local chat identifier tied to the receipt.
    decision : DeliveryLiveness
        Consume-liveness partition computed before routing.
    message_seq : int | None, default=None
        Durable chat sequence, when the hub has a journal.
    dead_lettered : bool, default=False
        Whether the directed message was recorded in the blackhole ledger.
    client_msg_id : str, default=""
        Sender-chosen identity echoed so retries can be correlated downstream.
    """
    frame, audit = _delivery_receipt_frame(
        hub,
        sender=sender,
        target=target,
        msg_id=msg_id,
        message_seq=message_seq,
        decision=decision,
        dead_lettered=dead_lettered,
        client_msg_id=client_msg_id,
    )
    if hub.journal is not None and message_seq is not None:
        record_delivery_receipt_immediate(hub.journal, audit)
    await hub.send_json(websocket, frame)


def commit_delivery_receipt_request(
    hub: DeliveryFeedbackContext,
    *,
    chat: dict[str, Any],
    sender: str,
    target: str,
    msg_id: int,
    client_msg_id: str = "",
) -> int:
    """Atomically journal a directed chat and its receipt-requested aggregate."""
    if hub.journal is None:
        raise RuntimeError("durable receipt request requires a journal")
    return hub.journal.commit_delivery_receipt_request(
        chat=chat,
        requested=requested_receipt_payload(
            sender=sender,
            target=target,
            message_id=msg_id,
            message_seq=None,
            client_msg_id=client_msg_id,
        ),
    )


async def commit_delivery_receipt_verdict(
    hub: DeliveryFeedbackContext,
    websocket: Any,
    *,
    sender: str,
    target: str,
    msg_id: int,
    message_seq: int,
    decision: DeliveryLiveness,
    directed: bool,
    client_msg_id: str = "",
) -> None:
    """Commit an immediate verdict with its outbox, then attempt sender delivery."""
    if hub.journal is None:
        raise RuntimeError("durable receipt verdict requires a journal")
    frame, audit = _delivery_receipt_frame(
        hub,
        sender=sender,
        target=target,
        msg_id=msg_id,
        message_seq=message_seq,
        decision=decision,
        dead_lettered=directed and not decision.delivered,
        client_msg_id=client_msg_id,
    )
    state: Literal["immediate_delivered", "pending"] = (
        "immediate_delivered" if decision.delivered else "pending"
    )
    evicted = (
        hub.pending_receipts.eviction_for(message_seq)
        if not decision.delivered and directed
        else None
    )
    companion = None
    if evicted is not None:
        evicted_seq, evicted_entry = evicted
        expired_audit, expired_frame = _expired_receipt_transition(hub, evicted_seq, evicted_entry)
        companion = DeliveryReceiptTransition(
            EventKind.DELIVERY_RECEIPT_EXPIRED,
            expired_audit,
            expired_frame,
            "expired",
        )
    hub.journal.commit_delivery_receipt_transition(
        kind=EventKind.DELIVERY_RECEIPT_IMMEDIATE,
        payload=audit,
        notification=frame,
        state=state,
        companion=companion,
    )
    if not decision.delivered and directed:
        remembered_eviction = hub.pending_receipts.remember(
            message_seq,
            sender=sender,
            target=target,
            message_id=msg_id,
            client_msg_id=client_msg_id,
        )
        if remembered_eviction != evicted:
            raise RuntimeError("pending receipt eviction changed during its durable commit")
    await _deliver_verdict_notifications(hub, sender=sender, websocket=websocket, evicted=evicted)


async def _deliver_verdict_notifications(
    hub: DeliveryFeedbackContext,
    *,
    sender: str,
    websocket: Any,
    evicted: tuple[int, ReceiptEntry] | None,
) -> None:
    """Deliver the sender's verdict and attempt delivery for any evicted sender."""
    await deliver_pending_receipt_notifications(hub, sender=sender, websocket=websocket)
    if evicted is not None and evicted[1].sender != sender:
        await deliver_pending_receipt_notifications(hub, sender=evicted[1].sender)


def _expired_receipt_transition(
    hub: DeliveryFeedbackContext, message_seq: int, entry: ReceiptEntry
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build a bounded-window expiry event and deduplicable sender notification."""
    audit = expired_receipt_payload(
        entry=entry, message_seq=message_seq, reason="pending_window_evicted"
    )
    frame = hub.system(
        "delivery receipt expired before acknowledgement",
        msg_type=MessageType.DELIVERY_RECEIPT,
        target=entry.sender,
        message_target=entry.target,
        message_id=entry.message_id,
        message_seq=message_seq,
        delivered=False,
        deferred=True,
        expired=True,
        reason="pending_window_evicted",
        recipients=[],
        **({"client_msg_id": entry.client_msg_id} if entry.client_msg_id else {}),
    )
    return audit, frame


async def settle_delivery_receipt(
    hub: DeliveryFeedbackContext,
    *,
    message_seq: int,
    entry: ReceiptEntry,
    recipient: str,
    acknowledged_by: str = "",
) -> None:
    """Atomically settle a pending receipt and enqueue its deferred notification."""
    if hub.journal is None:
        hub.pending_receipts.claim(message_seq)
        return
    audit = deferred_receipt_payload(
        entry=entry,
        message_seq=message_seq,
        recipient=recipient,
        acknowledged_by=acknowledged_by,
        receiver_wake_capability=hub.wake_capability_of(acknowledged_by),
    )
    frame = hub.system(
        f"delivered to {recipient} on reconnect",
        msg_type=MessageType.DELIVERY_RECEIPT,
        target=entry.sender,
        message_target=entry.target,
        message_id=entry.message_id,
        message_seq=message_seq,
        delivered=True,
        deferred=True,
        recipients=[recipient],
        ack_receiver=audit["ack_receiver"],
        recipient_wake_capabilities=audit["recipient_wake_capabilities"],
        **({"client_msg_id": entry.client_msg_id} if entry.client_msg_id else {}),
    )
    hub.journal.commit_delivery_receipt_transition(
        kind=EventKind.DELIVERY_RECEIPT_DEFERRED,
        payload=audit,
        notification=frame,
        state="deferred",
    )
    hub.pending_receipts.claim(message_seq)
    await deliver_pending_receipt_notifications(hub, sender=entry.sender)


async def deliver_pending_receipt_notifications(
    hub: DeliveryFeedbackContext,
    *,
    sender: str,
    websocket: Any | None = None,
    min_created_at: float | None = None,
    limit: int = 100,
) -> None:
    """Attempt waiting outbox frames for ``sender`` and retire dead ephemeral notices."""
    if hub.journal is None:
        return
    effective_min_created = min_created_at
    effective_limit = limit
    if websocket is None and is_send_sidecar_name(sender):
        if effective_min_created is None:
            effective_min_created = time.time() - DEFAULT_UNDELIVERED_RECEIPT_TTL_SECONDS
        effective_limit = min(effective_limit, 100)
    pending_rows = hub.journal.pending_delivery_notifications(
        sender=sender, limit=effective_limit, min_created_at=effective_min_created
    )
    for pending in pending_rows:
        delivered = await _send_receipt_frame(
            hub, sender=sender, websocket=websocket, frame=pending.frame
        )
        hub.journal.mark_delivery_notification_attempt(pending.notification_id, delivered=delivered)
        if not delivered and is_ephemeral_send_name(pending.sender):
            hub.journal.retire_delivery_notification(
                pending.notification_id, reason=RETIRED_REASON_EPHEMERAL_SENDER
            )


async def _send_receipt_frame(
    hub: DeliveryFeedbackContext,
    *,
    sender: str,
    websocket: Any | None,
    frame: dict[str, Any],
) -> bool:
    """Deliver one receipt frame on ``websocket`` or to ``sender`` (with ``-tx`` seat fallback)."""
    if websocket is not None:
        try:
            await hub.send_json(websocket, frame)
            return True
        except Exception:
            return False
    delivered = await hub.send_to_agent(sender, frame)
    if not delivered and is_send_sidecar_name(sender):
        return await hub.send_to_agent(seat_owner(sender), frame)
    return delivered


async def deliver_registration_receipt_notifications(
    hub: DeliveryFeedbackContext,
    *,
    sender: str,
    websocket: Any,
    live_agents: Iterable[str] = (),
) -> None:
    """Replay waiting receipt notices on connect, plus bounded recent ``-tx`` notices for a seat."""
    if is_ephemeral_send_name(sender):
        if hub.journal is not None:
            hub.journal.retire_sender_delivery_notifications(
                (sender,), reason=RETIRED_REASON_EPHEMERAL_SENDER
            )
        return
    await deliver_pending_receipt_notifications(hub, sender=sender, websocket=websocket)
    if is_waiter(sender) or is_send_sidecar_name(sender):
        return
    tx_sender = f"{sender}{SEND_SIDECAR_SUFFIX}"
    if tx_sender in set(live_agents):
        return
    await deliver_pending_receipt_notifications(
        hub,
        sender=tx_sender,
        websocket=websocket,
        min_created_at=time.time() - DEFAULT_UNDELIVERED_RECEIPT_TTL_SECONDS,
        limit=100,
    )


async def send_and_track_delivery_receipt(
    hub: DeliveryFeedbackContext,
    websocket: Any,
    *,
    sender: str,
    target: str,
    msg_id: int,
    message_seq: int | None,
    decision: DeliveryLiveness,
    directed: bool,
    client_msg_id: str = "",
) -> None:
    """Audit, send, and retain the deferred path for one requested receipt.

    Parameters
    ----------
    hub : DeliveryFeedbackContext
        Hub receipt journal and bounded pending-receipt store.
    websocket : Any
        Sender socket receiving the immediate verdict.
    sender : str
        Identity of the original sender, who receives the receipt.
    target : str
        Original target of the message.
    msg_id : int
        Hub-local chat identifier tied to the receipt.
    message_seq : int | None
        Durable chat sequence, when the hub has a journal.
    decision : DeliveryLiveness
        Consume-liveness partition computed before routing.
    directed : bool
        Whether this target is eligible for dead-letter and deferred-replay handling.
    client_msg_id : str, default=""
        Sender-chosen identity echoed by immediate and deferred receipts.

    Notes
    -----
    A caller may invoke this before stale-socket fan-out. That ordering guarantees
    the pending entry exists before a mailbox client can ACK the live frame; offline
    and positive paths may invoke it after fan-out to preserve their historical
    sender-visible ordering.
    """
    if hub.journal is not None and message_seq is not None:
        record_delivery_receipt_requested(
            hub.journal,
            requested_receipt_payload(
                sender=sender,
                target=target,
                message_id=msg_id,
                message_seq=message_seq,
                client_msg_id=client_msg_id,
            ),
        )
    await send_delivery_receipt(
        hub,
        websocket,
        sender=sender,
        target=target,
        msg_id=msg_id,
        message_seq=message_seq,
        decision=decision,
        dead_lettered=directed and not decision.delivered,
        client_msg_id=client_msg_id,
    )
    if decision.delivered or not directed or message_seq is None:
        return
    evicted = hub.pending_receipts.remember(
        message_seq,
        sender=sender,
        target=target,
        message_id=msg_id,
        client_msg_id=client_msg_id,
    )
    if evicted is not None and hub.journal is not None:
        evicted_seq, evicted_entry = evicted
        record_delivery_receipt_expired(
            hub.journal,
            expired_receipt_payload(
                entry=evicted_entry,
                message_seq=evicted_seq,
                reason="pending_window_evicted",
            ),
        )
