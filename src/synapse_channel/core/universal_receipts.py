# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — universal receipt projections from durable events
"""Project receipt-bearing durable events into one read-side receipt shape.

SYNAPSE emits receipts through several independent mechanisms: release evidence
as blackboard assessment notes, delivery-receipt audit events, sandbox run
attestations, approval notes, governed operator relays, and cross-hub audit
events. This module keeps those write paths stable and gives dashboards,
event-query, and cockpit clients one JSON shape to consume.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from synapse_channel.core.approvals import (
    APPROVAL_NOTE_KIND,
    parse_approval_addressing,
    parse_approval_note,
)
from synapse_channel.core.coordination_settlement import FAIL_CLOSED_REASONS
from synapse_channel.core.delivery_receipts import (
    DELIVERY_RECEIPT_EVENT_KINDS,
    receipt_event_to_json,
)
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import StoredEvent
from synapse_channel.core.receipts import RELEASE_RECEIPT_PREFIX
from synapse_channel.core.refusal_receipt_fields import (
    UNCLASSIFIED,
    allow_reason,
    claim_set_receipt_fields,
    refusal_identifier_digest,
)

RECEIPT_PROGRESS_KINDS = frozenset(
    {
        "a2a-validation",
        "a2a_validation",
        APPROVAL_NOTE_KIND,
        "policy",
        "postmortem",
        "verification",
    }
)
"""Structured progress-note kinds that project as universal receipts."""

UNIVERSAL_RECEIPT_EVENT_KINDS = DELIVERY_RECEIPT_EVENT_KINDS | {
    EventKind.CLAIM_DENIAL,
    EventKind.CLAIM_SET_DENIED,
    EventKind.CELL_FEDERATION_REFUSED,
    EventKind.OPERATION_FAIL_CLOSED,
    EventKind.DEAD_LETTER_FORWARDING,
    EventKind.DEAD_LETTER_ESCALATION,
    EventKind.GUARD_DENIAL,
    EventKind.RELEASE_RECEIPT_BINDING,
    EventKind.IDENTITY_PIN_RECLAIM,
    EventKind.IDENTITY_ENROLLMENT,
    EventKind.ENTITLEMENT_ADVERT,
    EventKind.LEDGER_PROGRESS,
    EventKind.OPERATOR_RELAY,
    EventKind.SANDBOX_RUN,
    EventKind.MULTIHUB_PARTITION,
    EventKind.MULTIHUB_HEAL,
    EventKind.MULTIHUB_EQUIVOCATION,
    EventKind.MULTIHUB_EQUIVOCATION_RECOVERY,
    EventKind.VERDICT_STALE,
    EventKind.VERDICT_RECORD_REFUSED,
    EventKind.VERDICT_GATE_BYPASS,
}
"""Event kinds worth loading when building the universal receipt view."""

NON_RECEIPT_EVENT_KINDS = frozenset(
    {
        EventKind.CLAIM,
        EventKind.RELEASE,
        EventKind.TASK_UPDATE,
        EventKind.CHECKPOINT,
        EventKind.HANDOFF,
        EventKind.RESOURCE,
        EventKind.CHAT,
        EventKind.LEDGER_TASK,
        EventKind.RECALL,
        EventKind.FINDING,
        EventKind.IDEMPOTENCY,
        EventKind.MAILBOX_WATERMARK,
        EventKind.MAILBOX_HANDOVER,
        EventKind.FEED_ACK,
        EventKind.FEED_BIND,
        EventKind.COMPACTION_FLOOR,
        EventKind.ROLE_BINDING,
        EventKind.OPERATION_DECLARED,
        EventKind.OPERATION_OUTCOME,
        EventKind.OPERATION_VERIFIED,
        EventKind.OPERATION_ATTEMPT_ANSWERED,
        EventKind.OPERATION_SEALED,
        EventKind.OPERATION_STOPPED,
        EventKind.OPERATION_RESUMED,
        EventKind.OPERATION_STOP_ANSWERED,
        EventKind.OPERATION_STOP_READBACK,
        EventKind.OPERATION_STOP_STATE,
        EventKind.OPERATION_LEVEL,
        EventKind.OPERATION_LEVEL_ANSWERED,
        EventKind.APPROVAL_KIND,
        EventKind.APPROVAL_LOAD_POLICY,
        EventKind.APPROVAL_LOAD_ADMITTED,
        EventKind.LEVEL_CRITERIA,
        EventKind.LEVEL_JUDGEMENT,
        EventKind.OPERATION_TRIGGER,
        EventKind.DELIVERY_INTENT_ACCEPTED,
        EventKind.DELIVERY_INTENT_QUEUED,
        EventKind.DELIVERY_INTENT_TRANSITION,
        EventKind.DELIVERY_CANCEL_REQUESTED,
        EventKind.DELIVERY_RECEIVING_HUB_BOUND,
        EventKind.NATIVE_MESSAGE,
        EventKind.SEAT_MODEL_APPLY_INTENT,
        EventKind.SEAT_MODEL_APPLIED,
        EventKind.SEAT_MODEL_APPLY_REFUSED,
        EventKind.SEAT_MODEL_APPLY_UNKNOWN,
        EventKind.SEAT_MODEL_APPLY_RESOLVED,
        EventKind.GUARDRAIL_VERDICT,
        EventKind.CORRUPT,
        EventKind.CONNECT_TOKEN_ADMITTED,
        EventKind.CONNECT_TOKEN_REFUSED,
        EventKind.CONNECT_TOKEN_SET_APPLIED,
        EventKind.CONNECT_TOKEN_SET_REJECTED,
        EventKind.CONNECT_TOKEN_SESSION_ENDED,
        EventKind.CONNECT_TOKEN_AUDIT_OVERFLOW,
        EventKind.METRICS_TOKEN_SET_APPLIED,
        EventKind.METRICS_TOKEN_SET_REJECTED,
        EventKind.METRICS_TOKEN_EXPIRED,
        EventKind.METRICS_TOKEN_RETIRING_ADMISSION,
        EventKind.METRICS_TOKEN_AUDIT_OVERFLOW,
        EventKind.MESSAGE_AUTH_KEY_SET_APPLIED,
        EventKind.MESSAGE_AUTH_KEY_SET_REJECTED,
        EventKind.MESSAGE_AUTH_KEY_EXPIRED,
        EventKind.MESSAGE_AUTH_KEY_RETIRING_ADMISSION,
        EventKind.MESSAGE_AUTH_KEY_AUDIT_OVERFLOW,
        EventKind.ROW_MAC_ROTATED,
        EventKind.DARK_SEAT,
        EventKind.OPERATION_ADMISSION,
        EventKind.OPERATION_CUSTODY,
        EventKind.CLAIM_SET_GRANTED,
        EventKind.CLAIM_STALLED,
        EventKind.CLAIM_PROGRESS_RESUMED,
        EventKind.BUNDLE_DISCLOSED,
        EventKind.HUB_RESTARTED,
        EventKind.WITNESS_UNREACHABLE,
    }
)
"""Event kinds outside the universal receipt projection.

A ``dark_seat`` row is audit of one missing-waiter episode. Replay does not
broadcast it again.

Delivery intent lifecycle events have their own correlated status and durable
notification view; projecting them as legacy transport receipts would conflate
queue admission, boundary acknowledgement, and task execution. Connect-token and
metrics-token audit rows, mailbox handovers and role bindings stay plain journal
rows until a receipt mapping for them is defined. A feed acknowledgement is a
consumer's own progress statement, like a mailbox watermark, and a feed binding
is the audit of a migration act, as a compaction floor is of a retention run;
none is a receipt.

The settlement ledger's admission, custody and fail-closed rows, a claim set's
grant and denial, a claim's stall and resumed progress, a forensic bundle's
disclosure, a hub restart, an unreachable witness and a refused cell
federation are each read back by their own view. They stay plain journal rows
until a receipt mapping for them is defined. Seat model lifecycle events
belong to the seat model ledger. A guardrail verdict is a content-free local
audit event with its own acknowledgement on the recording request.
"""


@dataclass(frozen=True, slots=True)
class UniversalReceipt:
    """One receipt-like fact in the durable coordination log.

    Attributes
    ----------
    seq : int
        Event-log sequence that anchors the receipt.
    ts : float
        Event timestamp.
    receipt_id : str
        Stable local identifier derived from the event sequence and receipt kind.
    kind : str
        Receipt family, such as ``claim``, ``delivery``, ``sandbox-run``,
        ``policy``, ``approval``, ``operator-relay``, ``cross-hub``,
        ``a2a-validation``, or ``postmortem``.
    subject : str
        Task, target, tool, or namespace the receipt concerns.
    actor : str
        Best available actor for the receipt.
    status : str
        Family-specific status normalized to a short token.
    summary : str
        Human-readable one-line summary.
    source_event_kind : str
        Original event kind that produced the projection.
    payload : Mapping[str, object]
        Receipt-specific fields, preserved without message bodies.
    """

    seq: int
    ts: float
    receipt_id: str
    kind: str
    subject: str
    actor: str
    status: str
    summary: str
    source_event_kind: str
    payload: Mapping[str, object]

    def to_dict(self) -> dict[str, object]:
        """Return a stable JSON-compatible receipt mapping."""
        return {
            "seq": self.seq,
            "ts": self.ts,
            "receipt_id": self.receipt_id,
            "kind": self.kind,
            "subject": self.subject,
            "actor": self.actor,
            "status": self.status,
            "summary": self.summary,
            "source_event_kind": self.source_event_kind,
            "payload": dict(self.payload),
        }


def universal_receipt_from_event(event: StoredEvent) -> UniversalReceipt | None:
    """Project one stored event to a universal receipt when it carries one.

    Parameters
    ----------
    event : StoredEvent
        Durable event read from the hub event store.

    Returns
    -------
    UniversalReceipt or None
        Receipt projection, or ``None`` when the event is not receipt-bearing.
    """
    if event.kind in DELIVERY_RECEIPT_EVENT_KINDS:
        return _delivery_receipt(event)
    if event.kind in {EventKind.CLAIM_DENIAL, EventKind.GUARD_DENIAL}:
        return _denial_receipt(event)
    if event.kind in _REFUSAL_KINDS:
        return _refusal_receipt(event)
    if event.kind == EventKind.RELEASE_RECEIPT_BINDING:
        return _release_receipt_binding_receipt(event)
    if event.kind == EventKind.SANDBOX_RUN:
        return _sandbox_receipt(event)
    if event.kind == EventKind.OPERATOR_RELAY:
        return _operator_relay_receipt(event)
    if event.kind == EventKind.DEAD_LETTER_FORWARDING:
        return _cross_hub_receipt(event)
    if event.kind == EventKind.DEAD_LETTER_ESCALATION:
        return _dead_letter_escalation_receipt(event)
    if event.kind in {EventKind.IDENTITY_PIN_RECLAIM, EventKind.IDENTITY_ENROLLMENT}:
        return _identity_receipt(event)
    if event.kind in {EventKind.MULTIHUB_PARTITION, EventKind.MULTIHUB_HEAL}:
        return _multihub_ownership_receipt(event)
    if event.kind in {
        EventKind.MULTIHUB_EQUIVOCATION,
        EventKind.MULTIHUB_EQUIVOCATION_RECOVERY,
    }:
        return _multihub_equivocation_receipt(event)
    if event.kind in _VERDICT_RECEIPTS:
        return _verdict_receipt(event)
    if event.kind == EventKind.LEDGER_PROGRESS:
        return _progress_receipt(event)
    return None


_VERDICT_RECEIPTS = {
    EventKind.VERDICT_STALE: ("verdict-stale", "subject_sha256", "reviewer", "stale"),
    EventKind.VERDICT_RECORD_REFUSED: ("verdict-record-refused", "task_id", "author", "refused"),
    EventKind.VERDICT_GATE_BYPASS: ("verdict-gate-bypass", "subject", "author", "bypassed"),
}
"""Receipt kind, subject field, actor field and status for each verdict audit row."""


def _verdict_receipt(event: StoredEvent) -> UniversalReceipt:
    """Project a verdict audit row: a stale verdict, a refused record or a gate bypass."""
    kind, subject_field, actor_field, status = _VERDICT_RECEIPTS[event.kind]
    payload = _object_payload(event.payload)
    subject = _text(payload, subject_field)
    return _receipt(
        event,
        kind=kind,
        subject=subject,
        actor=_text(payload, actor_field),
        status=status,
        summary=f"{kind.replace('-', ' ')} {subject or '<unknown>'}",
        payload=payload,
    )


def _release_receipt_binding_receipt(event: StoredEvent) -> UniversalReceipt:
    """Project a journaled release-receipt content digest binding row."""
    payload = _object_payload(event.payload)
    task_id = _text(payload, "task_id")
    owner = _text(payload, "owner")
    digest = _text(payload, "receipt_digest")
    short = digest[:12] if digest else "<unknown>"
    return _receipt(
        event,
        kind="release-receipt-binding",
        subject=task_id,
        actor=owner,
        status="recorded",
        summary=f"release receipt binding for {task_id or '<unknown>'} ({short})",
        payload=payload,
    )


def universal_receipts_from_events(events: Iterable[StoredEvent]) -> tuple[UniversalReceipt, ...]:
    """Return universal receipts projected from ``events`` in event order."""
    receipts: list[UniversalReceipt] = []
    for event in events:
        receipt = universal_receipt_from_event(event)
        if receipt is not None:
            receipts.append(receipt)
    return tuple(receipts)


def universal_receipt_to_json(receipt: UniversalReceipt) -> dict[str, object]:
    """Return ``receipt`` as a JSON-compatible mapping."""
    return receipt.to_dict()


def format_universal_receipt(receipt: UniversalReceipt) -> str:
    """Render one universal receipt as a compact operator line."""
    bits = [
        f"seq={receipt.seq}",
        f"kind={receipt.kind}",
        f"status={receipt.status}",
    ]
    if receipt.subject:
        bits.append(f"subject={receipt.subject}")
    if receipt.actor:
        bits.append(f"actor={receipt.actor}")
    if receipt.summary:
        bits.append(f"summary={receipt.summary}")
    return " ".join(bits)


def universal_receipt_matches(receipt: UniversalReceipt, selector: str) -> bool:
    """Return whether ``receipt`` belongs to ``selector``.

    ``all`` and an empty selector match every receipt. Other selectors match the
    receipt subject, actor, status, kind, or any string value in its payload.
    """
    name = selector.strip()
    if not name or name == "all":
        return True
    if name in {receipt.subject, receipt.actor, receipt.status, receipt.kind}:
        return True
    return _payload_contains(receipt.payload, name)


def _delivery_receipt(event: StoredEvent) -> UniversalReceipt:
    """Project one delivery-receipt audit event."""
    payload = receipt_event_to_json(event)
    phase = _text(payload, "phase")
    status = _delivery_status(payload, phase)
    subject = _text(payload, "target")
    sender = _text(payload, "sender")
    message_seq = payload.get("message_seq")
    summary = f"{sender} -> {subject} {status}"
    if message_seq is not None:
        summary += f" at message_seq={message_seq}"
    return _receipt(
        event,
        kind="delivery",
        subject=subject,
        actor=sender,
        status=status,
        summary=summary,
        payload=payload,
    )


def _sandbox_receipt(event: StoredEvent) -> UniversalReceipt:
    """Project one sandbox run attestation."""
    payload = _object_payload(event.payload)
    tool_id = _text(payload, "tool_id")
    exit_status = _text(payload, "exit") or "unknown"
    reason = _text(payload, "reason")
    summary = f"{tool_id or 'sandbox tool'} exited {exit_status}"
    if reason:
        summary += f": {reason}"
    return _receipt(
        event,
        kind="sandbox-run",
        subject=tool_id,
        actor="",
        status=exit_status,
        summary=summary,
        payload=payload,
    )


def _denial_receipt(event: StoredEvent) -> UniversalReceipt:
    """Project one content-minimized claim or guard denial audit."""
    payload = _object_payload(event.payload)
    if event.kind == EventKind.CLAIM_DENIAL:
        kind = "claim-denial"
        subject = _text(payload, "task_id_sha256")
        actor = _text(payload, "claimant")
    else:
        kind = "guard-denial"
        subject = _text(payload, "call_sha256")
        actor = _text(payload, "provider")
    reason = _text(payload, "reason_code")
    summary = f"{kind.replace('-', ' ')}: {reason or 'denied'}"
    return _receipt(
        event,
        kind=kind,
        subject=subject,
        actor=actor,
        status="denied",
        summary=summary,
        payload=payload,
    )


_REFUSAL_KINDS = {
    EventKind.CLAIM_SET_DENIED: "claim-set-denial",
    EventKind.CELL_FEDERATION_REFUSED: "cell-federation-refusal",
    EventKind.OPERATION_FAIL_CLOSED: "operation-fail-closed",
}


def _refusal_receipt(event: StoredEvent) -> UniversalReceipt:
    """Project a refusal using only closed reasons and kind-specific digests."""
    kind = _REFUSAL_KINDS[event.kind]
    source = event.payload
    actor = ""
    if event.kind == EventKind.CLAIM_SET_DENIED:
        fields = claim_set_receipt_fields(source)
        subject = _text(fields, "scope_sha256")
    elif event.kind == EventKind.CELL_FEDERATION_REFUSED:
        actor = refusal_identifier_digest(source.get("local_cell"))
        subject = refusal_identifier_digest(source.get("peer_cell"))
        reason = UNCLASSIFIED
        if actor and subject:
            # The writer always checks the declared cell before the peer service.
            reason = "service_mismatch" if actor == subject else "cell_mismatch"
        fields = {"reason_code": reason}
    else:
        subject = refusal_identifier_digest(source.get("operation_id"))
        fields = {"reason_code": allow_reason(source.get("reason"), FAIL_CLOSED_REASONS)}
    return _receipt(
        event,
        kind=kind,
        subject=subject,
        actor=actor,
        status="denied",
        summary=f"{kind.replace('-', ' ')}: {_text(fields, 'reason_code')}",
        payload=fields,
    )


def _operator_relay_receipt(event: StoredEvent) -> UniversalReceipt:
    """Project one governed operator relay audit event."""
    payload = _object_payload(event.payload)
    status = _operator_status(payload)
    action = _text(payload, "action")
    task_id = _text(payload, "task_id")
    namespace = _text(payload, "namespace")
    subject = task_id or namespace
    actor = _first_text(payload, ("operator", "requester", "agent", "approver"))
    summary = " ".join(part for part in (action, subject, status) if part)
    return _receipt(
        event,
        kind="operator-relay",
        subject=subject,
        actor=actor,
        status=status,
        summary=summary,
        payload=payload,
    )


def _cross_hub_receipt(event: StoredEvent) -> UniversalReceipt:
    """Project one cross-hub audit pointer as a receipt."""
    payload = _object_payload(event.payload)
    delivered = bool(payload.get("delivered", False))
    status = "delivered" if delivered else "recorded"
    target = _text(payload, "target")
    owner_hub = _text(payload, "owner_hub_id")
    origin_hub = _text(payload, "origin_hub_id")
    summary = f"{origin_hub or 'hub'} -> {owner_hub or 'hub'} {status}".strip()
    return _receipt(
        event,
        kind="cross-hub",
        subject=target,
        actor=origin_hub,
        status=status,
        summary=summary,
        payload=payload,
    )


def _dead_letter_escalation_receipt(event: StoredEvent) -> UniversalReceipt:
    """Project one durable dead-letter threshold escalation."""
    payload = _object_payload(event.payload)
    target = _text(payload, "target")
    count = _text(payload, "count")
    summary = f"dead-letter target {target or '<unknown>'} escalated"
    if count:
        summary += f" at count {count}"
    return _receipt(
        event,
        kind="dead-letter-escalation",
        subject=target,
        actor=_text(payload, "last_sender"),
        status="escalated",
        summary=summary,
        payload=payload,
    )


def _identity_receipt(event: StoredEvent) -> UniversalReceipt:
    """Project a governed identity change without conflating approval and application."""
    kind, field, noun = {
        EventKind.IDENTITY_PIN_RECLAIM: ("identity-pin-reclaim", "pin_name", "pin"),
        EventKind.IDENTITY_ENROLLMENT: ("identity-enrollment", "name", "key"),
    }[event.kind]
    payload = _object_payload(event.payload)
    status = _text(payload, "status")
    if not status:
        status = "applied" if bool(payload.get("applied", False)) else "recorded"
    name = _text(payload, field)
    summary = f"identity {noun} {name or '<unknown>'} {status}"
    return _receipt(
        event,
        kind=kind,
        subject=name,
        actor=_text(payload, "operator"),
        status=status,
        summary=summary,
        payload=payload,
    )


def _multihub_ownership_receipt(event: StoredEvent) -> UniversalReceipt:
    """Project a durable namespace partition/heal transition."""
    payload = _object_payload(event.payload)
    namespace = _text(payload, "namespace")
    local_hub = _text(payload, "local_hub_id")
    healed = event.kind == EventKind.MULTIHUB_HEAL
    status = "healed" if healed else "partitioned"
    summary = f"namespace {namespace or '<unknown>'} {status} on {local_hub or 'hub'}"
    return _receipt(
        event,
        kind="federation",
        subject=namespace,
        actor=local_hub,
        status=status,
        summary=summary,
        payload=payload,
    )


def _multihub_equivocation_receipt(event: StoredEvent) -> UniversalReceipt:
    """Project a durable peer quarantine or explicit recovery."""
    payload = _object_payload(event.payload)
    peer_id = _text(payload, "peer_id")
    observer_id = _text(payload, "observer_id")
    recovered = event.kind == EventKind.MULTIHUB_EQUIVOCATION_RECOVERY
    status = "recovered" if recovered else "quarantined"
    sequence = payload.get("seq")
    suffix = "" if recovered else f" at sequence {sequence}"
    summary = f"peer {peer_id or '<unknown>'} {status}{suffix}"
    return _receipt(
        event,
        kind="federation",
        subject=peer_id,
        actor=observer_id or _text(payload, "recovered_by"),
        status=status,
        summary=summary,
        payload=payload,
    )


def _progress_receipt(event: StoredEvent) -> UniversalReceipt | None:
    """Project structured progress notes that carry receipt semantics."""
    payload = _object_payload(event.payload)
    note_kind = _normalize_kind(_text(payload, "kind"))
    text = _text(payload, "text")
    if note_kind == APPROVAL_NOTE_KIND:
        return _approval_receipt(event, payload, text)
    if text.lower().startswith(RELEASE_RECEIPT_PREFIX):
        return _release_receipt(event, payload, text)
    if note_kind in {_normalize_kind(kind) for kind in RECEIPT_PROGRESS_KINDS}:
        return _generic_progress_receipt(event, payload, note_kind, text)
    return None


def _approval_receipt(
    event: StoredEvent, payload: Mapping[str, object], text: str
) -> UniversalReceipt | None:
    """Project one approval progress note."""
    fields = parse_approval_note(text)
    if fields is None:
        return None
    reason = fields["reason"]
    status = fields["state"]
    subject = fields["subject"]
    summary = f"{subject} {status}"
    if reason:
        summary += f": {reason}"
    return _receipt(
        event,
        kind="approval",
        subject=subject,
        actor=_text(payload, "author"),
        status=status,
        summary=summary,
        payload={"text": text, **fields, **parse_approval_addressing(text).present()},
    )


def _release_receipt(
    event: StoredEvent, payload: Mapping[str, object], text: str
) -> UniversalReceipt:
    """Project one release-receipt assessment note."""
    details = _parse_release_note(text)
    status = _text(details, "epistemic_status") or "recorded"
    return _receipt(
        event,
        kind="claim",
        subject=_text(payload, "task_id"),
        actor=_text(payload, "author"),
        status=status,
        summary=text.removeprefix(RELEASE_RECEIPT_PREFIX).strip(),
        payload={"text": text, **details},
    )


def _generic_progress_receipt(
    event: StoredEvent, payload: Mapping[str, object], note_kind: str, text: str
) -> UniversalReceipt:
    """Project policy, verification, A2A-validation, and postmortem notes."""
    status = _first_text(payload, ("status", "state", "verdict")) or "recorded"
    subject = _text(payload, "task_id") or _text(payload, "subject")
    return _receipt(
        event,
        kind=note_kind,
        subject=subject,
        actor=_text(payload, "author"),
        status=status,
        summary=text,
        payload=payload,
    )


def _receipt(
    event: StoredEvent,
    *,
    kind: str,
    subject: str,
    actor: str,
    status: str,
    summary: str,
    payload: Mapping[str, object],
) -> UniversalReceipt:
    """Build one receipt projection with a stable event-derived id."""
    clean_kind = _normalize_kind(kind)
    return UniversalReceipt(
        seq=event.seq,
        ts=event.ts,
        receipt_id=f"{clean_kind}:{event.seq}",
        kind=clean_kind,
        subject=subject,
        actor=actor,
        status=status or "recorded",
        summary=summary,
        source_event_kind=event.kind,
        payload=payload,
    )


def _delivery_status(payload: Mapping[str, object], phase: str) -> str:
    """Return a short status token for a delivery receipt event."""
    if phase == "requested":
        return "requested"
    if bool(payload.get("expired", False)):
        return "expired"
    delivered = payload.get("delivered")
    if delivered is True:
        return "delivered"
    if delivered is False:
        return "undelivered"
    return phase or "recorded"


def _operator_status(payload: Mapping[str, object]) -> str:
    """Return a short status token for an operator relay receipt."""
    status = _text(payload, "status")
    if status:
        return status
    if bool(payload.get("applied", False)):
        return "applied"
    if bool(payload.get("pending", False)):
        return "pending"
    return "refused"


def _parse_release_note(text: str) -> dict[str, object]:
    """Parse the key/value tail of a release-receipt progress note."""
    tail = text.removeprefix(RELEASE_RECEIPT_PREFIX).strip()
    details: dict[str, object] = {}
    for part in tail.split(";"):
        key, separator, value = part.strip().partition("=")
        if separator and key:
            details[key] = value.strip()
    return details


def _normalize_kind(value: str) -> str:
    """Normalize receipt-family names for the public read model."""
    return value.strip().lower().replace("_", "-")


def _object_payload(payload: Mapping[str, object]) -> dict[str, object]:
    """Return a plain object mapping from an event payload."""
    return dict(payload)


def _text(payload: Mapping[str, object], key: str) -> str:
    """Return one payload field as text, or an empty string."""
    value = payload.get(key)
    if value is None:
        return ""
    return value if isinstance(value, str) else str(value)


def _first_text(payload: Mapping[str, object], keys: Iterable[str]) -> str:
    """Return the first non-empty text field among ``keys``."""
    for key in keys:
        value = _text(payload, key)
        if value:
            return value
    return ""


def _payload_contains(payload: Mapping[str, object], needle: str) -> bool:
    """Return whether a selector matches any string nested in ``payload``."""
    for value in payload.values():
        if isinstance(value, str) and value == needle:
            return True
        if isinstance(value, list) and needle in {str(item) for item in value}:
            return True
    return False
