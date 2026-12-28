# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the hub's own words for every stored event
"""Who acted, and one terse line, for every kind of event the journal stores.

The dashboard's events feed adds these words to each event, so the cockpit's
signal log shows the hub's words for every kind instead of keeping its own
table. :data:`EVENT_WORDS` has one entry per :class:`EventKind`; a test holds the
two to the same set, so a new kind cannot be journalled without its words.

Every actor is the field the event's writer records (``core/journal.py`` and
the writers it is handed to), never a guess. A kind whose writer records no
actor has an empty one. The kinds the cockpit already worded keep its words.
Receipt-bearing kinds take the actor and the line the universal receipt
projection (:mod:`synapse_channel.core.universal_receipts`) already gives them.
The archive report keeps its own report wording.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, NamedTuple

from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import StoredEvent
from synapse_channel.core.universal_receipts import universal_receipt_from_event

LINE_LIMIT = 160
"""How much of a free-text field (a chat, a note, a finding) a line keeps."""


class EventWords(NamedTuple):
    """The actor an event names, and its one-line summary."""

    actor: str
    summary: str


Describer = Callable[[Mapping[str, Any]], EventWords]


def _text(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    return value if isinstance(value, str) else ""


def _nested(payload: Mapping[str, Any], outer: str, key: str) -> str:
    inner = payload.get(outer)
    return _text(inner, key) if isinstance(inner, Mapping) else ""


def _trimmed(text: str) -> str:
    return f"{text[:LINE_LIMIT]}…" if len(text) > LINE_LIMIT else text


def _status(payload: Mapping[str, Any]) -> str:
    status = _text(payload, "status")
    return f" ({status})" if status else ""


def _count(payload: Mapping[str, Any], key: str, words: str) -> str:
    value = payload.get(key)
    return f" · {value} {words}" if isinstance(value, int) and not isinstance(value, bool) else ""


def _relay_status(payload: Mapping[str, Any]) -> str:
    """Return the relay status as the operator-actions feed reads it: recorded, else from flags."""
    recorded = _text(payload, "status")
    if recorded:
        return recorded
    if payload.get("applied") is True:
        return "applied"
    return "pending" if payload.get("pending") is True else "refused"


# The cockpit's words, moved here as they were (``eventProjection.ts``).


def _claim_set(noun: str) -> Callable[[Mapping[str, Any]], EventWords]:
    """Return the words for a granted or denied claim set."""

    def line(payload: Mapping[str, Any]) -> EventWords:
        found = payload.get("members")
        count = len(found) if isinstance(found, list) else 0
        return EventWords(_text(payload, "claimant"), f"claim set {noun} ({count})")

    return line


def _claim(p: Mapping[str, Any]) -> EventWords:
    return EventWords(_text(p, "owner"), f"claimed {_text(p, 'task_id')}")


def _task_update(p: Mapping[str, Any]) -> EventWords:
    return EventWords(_text(p, "owner"), f"updated {_text(p, 'task_id')}{_status(p)}")


def _finding(p: Mapping[str, Any]) -> EventWords:
    return EventWords(_nested(p, "provenance", "actor"), _trimmed(_text(p, "statement")))


def _operator_relay(p: Mapping[str, Any]) -> EventWords:
    line = f"operator {_text(p, 'action')} {_text(p, 'task_id')} ({_relay_status(p)})"
    return EventWords(_text(p, "operator"), line)


def _release(p: Mapping[str, Any]) -> EventWords:
    # An owner release still holds only the task id. A sidecar release names
    # the owner and the connection in ``via``; older rows have neither field.
    task = _text(p, "task_id")
    via = _text(p, "via")
    if not via:
        return EventWords("", f"released {task}")
    return EventWords(_text(p, "owner"), f"released {task} via {via}")


def _ledger_progress(p: Mapping[str, Any]) -> EventWords:
    task, text = _text(p, "task_id"), _trimmed(_text(p, "text"))
    return EventWords(_text(p, "author"), f"{task}: {text}" if task else text)


def _ledger_task(p: Mapping[str, Any]) -> EventWords:
    return EventWords(_text(p, "created_by"), f"task {_text(p, 'task_id')}{_status(p)}")


def _chat(p: Mapping[str, Any]) -> EventWords:
    return EventWords(_text(p, "sender"), _trimmed(_text(p, "payload")))


def _dead_letter_escalation(p: Mapping[str, Any]) -> EventWords:
    target = _text(p, "target")
    return EventWords(
        target, f"dead-letter escalation: {target}{_count(p, 'count', 'undelivered')}"
    )


def _dead_letter_forwarding(p: Mapping[str, Any]) -> EventWords:
    target, direction = _text(p, "target"), _text(p, "direction")
    origin, owner = _text(p, "origin_hub_id"), _text(p, "owner_hub_id")
    hubs = f" · {origin} → {owner}" if origin and owner else ""
    heading = f"dead-letter forward ({direction})" if direction else "dead-letter forward"
    return EventWords(target, f"{heading}: {target}{_count(p, 'count', 'undelivered')}{hubs}")


# New words, in the same terse style, from each writer's own fields.


def _checkpoint(p: Mapping[str, Any]) -> EventWords:
    return EventWords(_text(p, "owner"), f"checkpoint {_text(p, 'task_id')}")


def _handoff(p: Mapping[str, Any]) -> EventWords:
    # The record is the recipient's claim; the prior owner is not a field of it.
    return EventWords("", f"handed {_text(p, 'task_id')} to {_text(p, 'owner')}")


def _guardrail(p: Mapping[str, Any]) -> EventWords:
    outcome = _nested(p, "verdict", "outcome")
    status = outcome if outcome in {"pass", "fail", "error"} else "unknown"
    return EventWords(_text(p, "sender"), f"guardrail {status}")


def _resource(p: Mapping[str, Any]) -> EventWords:
    return EventWords(_text(p, "agent"), f"offered {_text(p, 'kind')} {_text(p, 'name')}")


def _recall(p: Mapping[str, Any]) -> EventWords:
    return EventWords(_text(p, "by"), f"recall: {_trimmed(_text(p, 'query_text'))}")


def _mailbox_watermark(p: Mapping[str, Any]) -> EventWords:
    through = p.get("through_seq")
    line = f"mailbox read through {through}" if isinstance(through, int) else "mailbox read"
    return EventWords(_text(p, "identity"), line)


def _feed_ack(p: Mapping[str, Any]) -> EventWords:
    acked = p.get("acked_seq")
    line = f"feed acknowledged through {acked}" if isinstance(acked, int) else "feed acknowledged"
    return EventWords(_text(p, "consumer"), line)


def _feed_bind(p: Mapping[str, Any]) -> EventWords:
    after = p.get("after_seq")
    line = f"feed bound after {after}" if isinstance(after, int) else "feed bound"
    return EventWords(_text(p, "consumer"), line)


def _compaction_floor(p: Mapping[str, Any]) -> EventWords:
    applied = p.get("applied_floor")
    line = f"compacted below {applied}" if isinstance(applied, int) else "compacted"
    return EventWords("", line)


def _mailbox_handover(p: Mapping[str, Any]) -> EventWords:
    line = f"mailbox {_text(p, 'action')}: {_text(p, 'from')} → {_text(p, 'to')}"
    return EventWords(_text(p, "actor"), line)


def _role_binding(p: Mapping[str, Any]) -> EventWords:
    roles = p.get("roles")
    names = ", ".join(str(role) for role in roles) if isinstance(roles, list) else ""
    return EventWords(_text(p, "identity"), f"roles: {names}" if names else "roles cleared")


def _operation(step: str) -> Describer:
    def describe(p: Mapping[str, Any]) -> EventWords:
        return EventWords(_text(p, "sender"), f"operation {_text(p, 'operation_id')} {step}")

    return describe


def _attempt_answered(p: Mapping[str, Any]) -> EventWords:
    line = f"attempt {_text(p, 'attempt_id')} answered: {_text(p, 'answer')}"
    return EventWords("", line)


def _marker_readback(p: Mapping[str, Any]) -> EventWords:
    asked_by = "stop" if "stop_seq" in p else "marker"
    line = f"{asked_by} read-back of {_text(p, 'operation_id')}: {_text(p, 'result')}"
    return EventWords(_text(p, "sender"), line)


def _entitlement_advert(p: Mapping[str, Any]) -> EventWords:
    return EventWords(_text(p, "advertiser"), "entitlement advert")


def _agent_line(text: Callable[[Mapping[str, Any]], str]) -> Describer:
    def describe(p: Mapping[str, Any]) -> EventWords:
        return EventWords(_text(p, "agent"), text(p))

    return describe


def _fixed(line: Callable[[Mapping[str, Any]], str]) -> Describer:
    def describe(p: Mapping[str, Any]) -> EventWords:
        return EventWords("", line(p))

    return describe


def _receipt(kind: str) -> Describer:
    """Words from the universal receipt projection, which already reads this kind's actor."""

    def describe(p: Mapping[str, Any]) -> EventWords:
        receipt = universal_receipt_from_event(StoredEvent(0, 0.0, kind, dict(p)))
        if receipt is None:
            return EventWords("", kind.replace("_", " "))
        return EventWords(receipt.actor, receipt.summary)

    return describe


def _dark_seat_words(payload: Mapping[str, Any]) -> EventWords:
    """Describe one dark-seat audit row from the fields its writer stored."""
    missing = payload.get("missing_for_seconds")
    missing_text = str(missing) if isinstance(missing, (int, float)) else ""
    return EventWords(_text(payload, "identity"), f"dark seat for {missing_text}s")


def _set_line(noun: str, ids: str) -> Callable[[Mapping[str, Any]], str]:
    def line(p: Mapping[str, Any]) -> str:
        found = p.get(ids)
        return f"{noun} applied ({len(found) if isinstance(found, list) else 0})"

    return line


EVENT_WORDS: Mapping[str, Describer] = {
    EventKind.CLAIM: _claim,
    EventKind.CLAIM_SET_GRANTED: _claim_set("granted"),
    EventKind.CLAIM_SET_DENIED: _claim_set("denied"),
    EventKind.TASK_UPDATE: _task_update,
    EventKind.FINDING: _finding,
    EventKind.OPERATOR_RELAY: _operator_relay,
    EventKind.RELEASE: _release,
    EventKind.LEDGER_PROGRESS: _ledger_progress,
    EventKind.LEDGER_TASK: _ledger_task,
    EventKind.CHAT: _chat,
    EventKind.DEAD_LETTER_ESCALATION: _dead_letter_escalation,
    EventKind.DEAD_LETTER_FORWARDING: _dead_letter_forwarding,
    EventKind.CHECKPOINT: _checkpoint,
    EventKind.HANDOFF: _handoff,
    EventKind.RESOURCE: _resource,
    EventKind.RECALL: _recall,
    EventKind.IDEMPOTENCY: _fixed(lambda _p: "idempotency record"),
    EventKind.GUARDRAIL_VERDICT: _guardrail,
    EventKind.NATIVE_MESSAGE: _fixed(lambda _p: "native message"),
    EventKind.CORRUPT: _fixed(lambda _p: "unreadable event"),
    EventKind.MAILBOX_WATERMARK: _mailbox_watermark,
    EventKind.MAILBOX_HANDOVER: _mailbox_handover,
    EventKind.FEED_ACK: _feed_ack,
    EventKind.FEED_BIND: _feed_bind,
    EventKind.COMPACTION_FLOOR: _compaction_floor,
    EventKind.ROLE_BINDING: _role_binding,
    EventKind.OPERATION_DECLARED: _operation("declared"),
    EventKind.SEAT_MODEL_APPLY_INTENT: _fixed(lambda _p: "seat model change intent"),
    EventKind.SEAT_MODEL_APPLIED: _fixed(lambda _p: "seat model change result"),
    EventKind.SEAT_MODEL_APPLY_REFUSED: _fixed(lambda _p: "seat model change refused"),
    EventKind.SEAT_MODEL_APPLY_UNKNOWN: _fixed(lambda _p: "seat model change outcome unknown"),
    EventKind.SEAT_MODEL_APPLY_RESOLVED: _fixed(lambda _p: "seat model change reviewed"),
    EventKind.OPERATION_OUTCOME: _operation("outcome"),
    EventKind.OPERATION_VERIFIED: _operation("verified"),
    EventKind.OPERATION_ADMISSION: lambda p: EventWords(
        _text(p, "sender"),
        f"operation {_text(p, 'operation_id')} admission: {_text(p, 'verdict')}",
    ),
    EventKind.OPERATION_CUSTODY: lambda p: EventWords(
        _text(p, "sender"),
        f"operation {_text(p, 'operation_id')} custody: {_text(p, 'disposition')}",
    ),
    EventKind.OPERATION_FAIL_CLOSED: lambda p: EventWords(
        _text(p, "sender"),
        f"operation {_text(p, 'operation_id')} fail-closed: {_text(p, 'reason')}",
    ),
    EventKind.OPERATION_SEALED: _operation("sealed"),
    EventKind.OPERATION_ATTEMPT_ANSWERED: _attempt_answered,
    EventKind.OPERATION_STOPPED: lambda p: EventWords(
        _text(p, "stopper"), f"scope {_text(p, 'scope')} stopped"
    ),
    EventKind.OPERATION_RESUMED: lambda p: EventWords(
        _text(p, "resumer"), f"scope {_text(p, 'scope')} resumed"
    ),
    EventKind.OPERATION_STOP_ANSWERED: lambda p: EventWords(
        _text(p, "sender"), f"{_text(p, 'request')} of {_text(p, 'scope')}: {_text(p, 'answer')}"
    ),
    EventKind.OPERATION_STOP_READBACK: _marker_readback,
    EventKind.OPERATION_STOP_STATE: lambda p: EventWords(
        "", f"stop of {_text(p, 'scope')}: {_text(p, 'state')} ({_text(p, 'profile')})"
    ),
    EventKind.OPERATION_LEVEL: lambda p: EventWords(
        _text(p, "granted_by"),
        f"scope {_text(p, 'scope')} at {_text(p, 'level')} (from {_text(p, 'from')})",
    ),
    EventKind.OPERATION_LEVEL_ANSWERED: lambda p: EventWords(
        _text(p, "sender"), f"level of {_text(p, 'scope')}: {_text(p, 'answer')}"
    ),
    EventKind.APPROVAL_KIND: lambda p: EventWords(
        _text(p, "author"), f"approval by a {_text(p, 'kind')} approver"
    ),
    EventKind.APPROVAL_LOAD_POLICY: lambda p: EventWords(
        "", f"approval-load policy {_text(p, 'policy_sha256')[:12]} in force"
    ),
    EventKind.APPROVAL_LOAD_ADMITTED: lambda p: EventWords(
        _text(p, "author"), f"approval request {_text(p, 'subject')} counted under its limits"
    ),
    EventKind.LEVEL_CRITERIA: lambda p: EventWords(
        _text(p, "declared_by"), f"criteria for {_text(p, 'scope')} at {_text(p, 'target')}"
    ),
    EventKind.LEVEL_JUDGEMENT: lambda p: EventWords(
        _text(p, "judge"), f"criteria judged {_text(p, 'verdict')}"
    ),
    EventKind.OPERATION_TRIGGER: lambda p: EventWords(
        _text(p, "by"),
        f"trigger {_text(p, 'cause')} in {_text(p, 'scope')}, to {_text(p, 'target')}",
    ),
    EventKind.ENTITLEMENT_ADVERT: _entitlement_advert,
    EventKind.DELIVERY_INTENT_ACCEPTED: _fixed(lambda _p: "delivery accepted"),
    EventKind.DELIVERY_INTENT_QUEUED: _fixed(lambda _p: "delivery queued"),
    EventKind.DELIVERY_INTENT_TRANSITION: _fixed(lambda p: f"delivery {_text(p, 'stage')}"),
    EventKind.DELIVERY_CANCEL_REQUESTED: _fixed(lambda _p: "delivery cancel requested"),
    EventKind.DELIVERY_RECEIVING_HUB_BOUND: _fixed(lambda _p: "delivery bound to its hub"),
    EventKind.CONNECT_TOKEN_ADMITTED: _agent_line(
        lambda p: f"admitted by token {_text(p, 'token_id')}"
    ),
    EventKind.CONNECT_TOKEN_REFUSED: _agent_line(
        lambda p: f"token refused: {_text(p, 'reason')}{_count(p, 'count', 'times')}"
    ),
    EventKind.CONNECT_TOKEN_SESSION_ENDED: _agent_line(
        lambda p: f"session ended: token {_text(p, 'reason')}"
    ),
    EventKind.CONNECT_TOKEN_SET_APPLIED: _fixed(_set_line("token set", "token_ids")),
    EventKind.CONNECT_TOKEN_SET_REJECTED: _fixed(
        lambda p: f"token set rejected: {_text(p, 'reason')}"
    ),
    EventKind.METRICS_TOKEN_SET_APPLIED: _fixed(_set_line("metrics token set", "token_ids")),
    EventKind.METRICS_TOKEN_SET_REJECTED: _fixed(
        lambda p: f"metrics token set rejected: {_text(p, 'reason')}"
    ),
    EventKind.METRICS_TOKEN_EXPIRED: _fixed(
        lambda p: f"metrics token {_text(p, 'token_id')} expired"
    ),
    EventKind.METRICS_TOKEN_RETIRING_ADMISSION: _fixed(
        lambda p: f"metrics admitted by retiring token {_text(p, 'token_id')}"
    ),
    EventKind.MESSAGE_AUTH_KEY_SET_APPLIED: _fixed(_set_line("message key set", "key_ids")),
    EventKind.MESSAGE_AUTH_KEY_SET_REJECTED: _fixed(
        lambda p: f"message key set rejected: {_text(p, 'reason')}"
    ),
    EventKind.MESSAGE_AUTH_KEY_EXPIRED: _fixed(
        lambda p: f"message key {_text(p, 'key_id')} expired"
    ),
    EventKind.MESSAGE_AUTH_KEY_RETIRING_ADMISSION: lambda p: EventWords(
        _text(p, "sender"), f"message signed with retiring key {_text(p, 'key_id')}"
    ),
    EventKind.DARK_SEAT: _dark_seat_words,
    EventKind.BUNDLE_DISCLOSED: lambda p: EventWords(
        _text(p, "operator"),
        f"forensic bundle disclosed ({_text(p, 'level')}) for {_text(p, 'scope')}",
    ),
    EventKind.HUB_RESTARTED: _fixed(
        lambda p: f"hub restarted (previous result: {_text(p, 'previous_result') or 'unknown'})"
    ),
    EventKind.MESSAGE_AUTH_KEY_AUDIT_OVERFLOW: _fixed(
        lambda p: f"message key audit queue overflowed{_count(p, 'dropped', 'rows not kept')}"
    ),
    EventKind.ROW_MAC_ROTATED: _fixed(
        lambda p: f"row MAC key rotated ({_text(p, 'old_kid')} -> {_text(p, 'new_kid')})"
    ),
    EventKind.CONNECT_TOKEN_AUDIT_OVERFLOW: _fixed(
        lambda p: f"connect token audit queue overflowed{_count(p, 'dropped', 'rows not kept')}"
    ),
    EventKind.METRICS_TOKEN_AUDIT_OVERFLOW: _fixed(
        lambda p: f"metrics token audit queue overflowed{_count(p, 'dropped', 'rows not kept')}"
    ),
    EventKind.WITNESS_UNREACHABLE: _fixed(
        lambda p: "witness unreachable" + (f" {_text(p, 'witness')}" if _text(p, "witness") else "")
    ),
    EventKind.CELL_FEDERATION_REFUSED: _fixed(
        lambda p: (
            "cell federation refused"
            + (f" {_text(p, 'peer_cell')}" if _text(p, "peer_cell") else "")
        )
    ),
    EventKind.CLAIM_STALLED: _fixed(lambda p: f"claim stalled {_text(p, 'task_id')}".rstrip()),
    EventKind.CLAIM_PROGRESS_RESUMED: _fixed(
        lambda p: f"claim progress resumed {_text(p, 'task_id')}".rstrip()
    ),
    **{
        kind: _receipt(kind)
        for kind in (
            EventKind.CLAIM_DENIAL,
            EventKind.GUARD_DENIAL,
            EventKind.RELEASE_RECEIPT_BINDING,
            EventKind.SANDBOX_RUN,
            EventKind.DELIVERY_RECEIPT_REQUESTED,
            EventKind.DELIVERY_RECEIPT_IMMEDIATE,
            EventKind.DELIVERY_RECEIPT_DEFERRED,
            EventKind.DELIVERY_RECEIPT_EXPIRED,
            EventKind.IDENTITY_PIN_RECLAIM,
            EventKind.IDENTITY_ENROLLMENT,
            EventKind.VERDICT_STALE,
            EventKind.VERDICT_RECORD_REFUSED,
            EventKind.VERDICT_GATE_BYPASS,
            EventKind.MULTIHUB_PARTITION,
            EventKind.MULTIHUB_HEAL,
            EventKind.MULTIHUB_EQUIVOCATION,
            EventKind.MULTIHUB_EQUIVOCATION_RECOVERY,
        )
    },
}
"""One describer per :class:`EventKind`, keyed by the stored kind."""


def describe_event(kind: str, payload: Mapping[str, Any]) -> EventWords | None:
    """Return the hub's words for one stored event, or ``None`` for a kind it does not know.

    Parameters
    ----------
    kind : str
        The stored event's kind.
    payload : Mapping[str, Any]
        The stored event's payload, as its writer recorded it.

    Returns
    -------
    EventWords | None
        The actor (empty when the writer records none) and a one-line summary;
        ``None`` for a kind outside :class:`EventKind`, such as one a newer hub
        wrote, which a reader then shows under its raw kind.
    """
    describer = EVENT_WORDS.get(kind)
    return None if describer is None else describer(payload)
