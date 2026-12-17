# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — attention evidence from durable coordination and private quota facts
"""Project actionable attention evidence without granting approval or spending authority."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Final

from synapse_channel.core.approval_load_flags import ApprovalLoadFlag, ApprovalLoadFlags
from synapse_channel.core.approvals import (
    APPROVAL_NOTE_KIND,
    STATE_REQUESTED,
    ApprovalReport,
    parse_approval_note,
)
from synapse_channel.core.attention_acks import (
    DEFAULT_ACK_ESCALATE_SECONDS,
    DEFAULT_ACK_SECONDS,
    UNACKED_KIND,
    AckTracker,
)
from synapse_channel.core.entitlement_view import entitlement_view
from synapse_channel.core.entitlements import parse_time
from synapse_channel.core.journal import EventKind
from synapse_channel.core.operation_attempt_ledger import AttemptLedger
from synapse_channel.core.persistence import StoredEvent
from synapse_channel.core.review_feedback import (
    AuthorBinding,
    ReviewFinding,
    independent_decision,
    review_subject,
)


@dataclass(frozen=True)
class AttentionEvidence:
    """One source-backed alert candidate or source-backed resolution.

    Attributes
    ----------
    key : str
        Stable reason and subject identifier used for deduplication.
    kind : str
        Approval, delivery, recovery, stale quota or reset category.
    subject : str
        Opaque task, message or window identifier; never content or account label.
    severity : str
        ``critical``, ``warning`` or ``info``.
    state : str
        ``open``, ``expired`` or ``resolved``. Expiry is not approval.
    action : str
        Next operator action, expressed without private content.
    source_revision : str
        Durable event sequence or private-ledger revision.
    observed_at : float
        Source timestamp in Unix seconds.
    expires_at : float | None
        Alert review deadline, if one applies.
    """

    key: str
    kind: str
    subject: str
    severity: str
    state: str
    action: str
    source_revision: str
    observed_at: float
    expires_at: float | None


MAX_ATTENTION_FIELD_LENGTH: Final = 256
"""Maximum length of bounded attention projection text fields."""

STORED_ATTENTION_KINDS: Final[tuple[str, ...]] = (
    "operation_contradiction",
    "failed_delivery",
    UNACKED_KIND,
    "approval",
    "review_feedback",
    "approval_fast_decision",
    "approval_batch_oversized",
    "recovery",
    "stale_data",
    "quota_reset",
)
"""Canonical stored alert kinds shared across Python storage and the cockpit feed."""

STORED_KIND_RANK: Final[Mapping[str, int]] = MappingProxyType(
    {kind: rank for rank, kind in enumerate(STORED_ATTENTION_KINDS)}
)
"""Explicit categorical rank of each stored attention kind."""

SEVERITY_RANK: Final[Mapping[str, int]] = MappingProxyType({"critical": 0, "warning": 1, "info": 2})
"""Explicit categorical rank of each attention severity level."""


def bound_attention_text(text: str, *, limit: int = MAX_ATTENTION_FIELD_LENGTH) -> str:
    """Bound an attention text field to at most ``limit`` code points."""
    if len(text) <= limit:
        return text
    return f"{text[: limit - 1]}\u2026"


ATTENTION_EVENT_KINDS = frozenset(
    {
        EventKind.LEDGER_PROGRESS,
        EventKind.CHAT,
        EventKind.DELIVERY_RECEIPT_IMMEDIATE,
        EventKind.DELIVERY_RECEIPT_DEFERRED,
        EventKind.DELIVERY_RECEIPT_EXPIRED,
        EventKind.DEAD_LETTER_ESCALATION,
        EventKind.OPERATION_DECLARED,
        EventKind.OPERATION_ATTEMPT_ANSWERED,
        EventKind.OPERATION_OUTCOME,
        EventKind.OPERATION_VERIFIED,
        EventKind.OPERATION_SEALED,
        EventKind.OPERATION_STOPPED,
        EventKind.OPERATION_STOP_READBACK,
        EventKind.APPROVAL_LOAD_ADMITTED,
    }
)
"""Hub event kinds needed for an attention projection."""


def _bounded_subject_key(kind: str, subject: str) -> str:
    """Keep one hostile long identifier from invalidating the entire observer batch."""
    key = f"{kind}:{subject}"
    if len(key) <= 256 and not subject.startswith("sha256:"):
        return key
    return f"{kind}:sha256:{hashlib.sha256(subject.encode()).hexdigest()}"


def _valid_utf8_subject(subject: str) -> bool:
    """Refuse malformed Unicode per item before SQLite sees the identifier."""
    try:
        subject.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def project_review_attention(
    rows: Sequence[tuple[ReviewFinding, AuthorBinding | None, float, int, bool]],
    approvals: ApprovalReport,
    *,
    reviewer_seat: str,
) -> tuple[AttentionEvidence, ...]:
    """Project private findings into generic, source-backed routing alerts.

    Parameters
    ----------
    rows : Sequence[tuple[ReviewFinding, AuthorBinding | None, float, int, bool]]
        Immutable finding, exact binding, observation time, decision sequence and route receipt.
    approvals : ApprovalReport
        Current hub decisions on exact finding subjects.
    reviewer_seat : str
        Exact independent review identity configured by the owner.

    Returns
    -------
    tuple[AttentionEvidence, ...]
        Review alerts without free-text or native-session disclosure.
    """
    evidence: list[AttentionEvidence] = []
    for finding, binding, observed_at, decision_seq, routed in rows:
        decision = independent_decision(finding, binding, approvals, reviewer_seat=reviewer_seat)
        if binding is None:
            severity, action = "critical", "Bind the exact author task and session"
        elif decision in {"awaiting_independent_decision", "not_independent"}:
            severity, action = "warning", "Request an independent decision on the exact review"
        else:
            severity, action = "warning", "Check current diff and route decided feedback"
        key = "review:" + hashlib.sha256(finding.key.encode()).hexdigest()
        revision = hashlib.sha256(
            f"{finding.source_sha256}:{decision}:{decision_seq}:{routed}".encode()
        ).hexdigest()
        evidence.append(
            AttentionEvidence(
                key=key,
                kind="review_feedback",
                subject=review_subject(finding, binding) if binding is not None else finding.key,
                severity="info" if routed else severity,
                state="resolved" if routed else "open",
                action="Inspect the routed review receipt" if routed else action,
                source_revision=revision,
                observed_at=observed_at,
                expires_at=None,
            )
        )
    return tuple(evidence)


def _approval_evidence(
    event: StoredEvent, now: float, ttl_seconds: float
) -> AttentionEvidence | None:
    if event.payload.get("kind") != APPROVAL_NOTE_KIND:
        return None
    fields = parse_approval_note(str(event.payload.get("text", "")))
    if fields is None:
        return None
    subject = fields["subject"]
    if not _valid_utf8_subject(subject):
        return None
    pending = fields["state"] == STATE_REQUESTED
    deadline = event.ts + ttl_seconds if pending else None
    state = "expired" if pending and deadline is not None and now >= deadline else "open"
    if not pending:
        state = "resolved"
    return AttentionEvidence(
        key=_bounded_subject_key("approval", subject),
        kind="approval",
        subject=subject,
        severity="critical" if state == "expired" else "warning",
        state=state,
        action=(
            "Review the pending approval; request a fresh decision if overdue"
            if pending
            else "Inspect the recorded approval decision"
        ),
        source_revision=str(event.seq),
        observed_at=event.ts,
        expires_at=deadline,
    )


def _delivery_evidence(event: StoredEvent) -> AttentionEvidence | None:
    sequence = event.payload.get("message_seq")
    if type(sequence) is not int or sequence < 1:
        return None
    key = f"delivery:{sequence}"
    if event.kind == EventKind.DELIVERY_RECEIPT_DEFERRED or (
        event.kind == EventKind.DELIVERY_RECEIPT_IMMEDIATE
        and event.payload.get("delivered") is True
    ):
        state, severity, kind, action = (
            "resolved",
            "info",
            "recovery",
            "Inspect the delivery acknowledgement",
        )
    elif event.kind == EventKind.DELIVERY_RECEIPT_EXPIRED or (
        event.kind == EventKind.DELIVERY_RECEIPT_IMMEDIATE
        and event.payload.get("delivered") is False
    ):
        state, severity, kind, action = (
            "open",
            "critical",
            "failed_delivery",
            "Inspect the delivery receipt and retry or reroute explicitly",
        )
    else:
        return None
    return AttentionEvidence(
        key=key,
        kind=kind,
        subject=str(sequence),
        severity=severity,
        state=state,
        action=action,
        source_revision=str(event.seq),
        observed_at=event.ts,
        expires_at=None,
    )


def _operation_contradiction_evidence(
    ledger: AttemptLedger, event: StoredEvent
) -> AttentionEvidence | None:
    ledger.apply_event(event)
    operation_id = event.payload.get("operation_id")
    if (
        not isinstance(operation_id, str)
        or not operation_id
        or not _valid_utf8_subject(operation_id)
        or ledger.contradicted_at(operation_id) != event.seq
    ):
        return None
    return AttentionEvidence(
        key=_bounded_subject_key("operation-contradiction", operation_id),
        kind="operation_contradiction",
        subject=operation_id,
        severity="critical",
        state="open",
        action=(
            "Inspect the operation chain: recorded outcomes, markers or verifications disagree"
        ),
        source_revision=str(event.seq),
        observed_at=event.ts,
        expires_at=None,
    )


def _dead_letter_evidence(event: StoredEvent) -> AttentionEvidence | None:
    target = event.payload.get("target")
    if not isinstance(target, str) or not target or not _valid_utf8_subject(target):
        return None
    return AttentionEvidence(
        key=_bounded_subject_key("dead-letter", target),
        kind="failed_delivery",
        subject=target,
        severity="critical",
        state="open",
        action="Inspect the dead-letter queue and recover the target",
        source_revision=str(event.seq),
        observed_at=event.ts,
        expires_at=None,
    )


def project_hub_attention(
    events: Iterable[StoredEvent],
    *,
    now: float,
    approval_ttl_seconds: float = 86400.0,
    ack_seconds: float = DEFAULT_ACK_SECONDS,
    ack_escalate_seconds: float = DEFAULT_ACK_ESCALATE_SECONDS,
) -> tuple[AttentionEvidence, ...]:
    """Fold durable approval, delivery and operation events into attention evidence.

    Approval requests admitted under an approval-load policy also yield the
    read-side audit flags of :mod:`synapse_channel.core.approval_load_flags`.

    Parameters
    ----------
    events : Iterable[StoredEvent]
        Hub events in ascending durable sequence order.
    now : float
        Wall time used only to label overdue requests; never to decide them.
    approval_ttl_seconds : float, default=86400.0
        Time after which an undecided request is marked overdue.
    ack_seconds : float, default=DEFAULT_ACK_SECONDS
        Reply window of :mod:`synapse_channel.core.attention_acks`, in seconds.
    ack_escalate_seconds : float, default=DEFAULT_ACK_ESCALATE_SECONDS
        Window after which an unanswered request escalates, in seconds.

    Returns
    -------
    tuple[AttentionEvidence, ...]
        Latest evidence per reason and subject, sorted by key.

    Raises
    ------
    ValueError
        If the review deadline or a reply window is not positive.
    """
    if approval_ttl_seconds <= 0:
        raise ValueError("approval review deadline must be positive")
    latest: dict[str, AttentionEvidence] = {}
    ledger = AttemptLedger(None)
    load_flags = ApprovalLoadFlags()
    acks = AckTracker()
    for event in events:
        load_flags.observe(event)
        acks.observe(event)
        candidate: AttentionEvidence | None = None
        if event.kind in {EventKind.APPROVAL_LOAD_ADMITTED, EventKind.CHAT}:
            continue
        if event.kind == EventKind.LEDGER_PROGRESS:
            candidate = _approval_evidence(event, now, approval_ttl_seconds)
        elif event.kind in {
            EventKind.DELIVERY_RECEIPT_IMMEDIATE,
            EventKind.DELIVERY_RECEIPT_DEFERRED,
            EventKind.DELIVERY_RECEIPT_EXPIRED,
        }:
            candidate = _delivery_evidence(event)
        elif event.kind == EventKind.DEAD_LETTER_ESCALATION:
            candidate = _dead_letter_evidence(event)
        else:
            candidate = _operation_contradiction_evidence(ledger, event)
        if candidate is not None:
            latest[candidate.key] = candidate
    for flag in load_flags.flags():
        if _valid_utf8_subject(flag.subject):
            evidence = _approval_load_evidence(flag)
            latest[evidence.key] = evidence
    for found in acks.findings(
        now=now, ack_seconds=ack_seconds, escalate_seconds=ack_escalate_seconds
    ):
        latest[found.key] = AttentionEvidence(kind=UNACKED_KIND, expires_at=None, **asdict(found))
    return tuple(latest[key] for key in sorted(latest))


def _approval_load_evidence(flag: ApprovalLoadFlag) -> AttentionEvidence:
    """Turn one approval-load audit flag into an open warning that decides nothing."""
    return AttentionEvidence(
        key=_bounded_subject_key(flag.kind.replace("_", "-"), flag.subject),
        kind=flag.kind,
        subject=flag.subject,
        severity="warning",
        state="open",
        action=bound_attention_text(f"Select for audit; this flag decides nothing ({flag.detail})"),
        source_revision=str(flag.seq),
        observed_at=flag.ts,
        expires_at=None,
    )


def project_quota_attention(
    events: Sequence[Mapping[str, object]], *, at: datetime, stale_after_seconds: float = 86400.0
) -> tuple[AttentionEvidence, ...]:
    """Project owner-local quota freshness and renewal without account labels.

    Parameters
    ----------
    events : Sequence[Mapping[str, object]]
        Validated private entitlement-ledger records.
    at : datetime
        Offset-aware evaluation time.
    stale_after_seconds : float, default=86400.0
        Maximum accepted observation age.

    Returns
    -------
    tuple[AttentionEvidence, ...]
        Stale observation and renewal evidence for current windows.

    Raises
    ------
    ValueError
        If the age bound is not positive.
    """
    if stale_after_seconds <= 0:
        raise ValueError("stale age bound must be positive")
    report = entitlement_view(events, as_of=at, private=True)
    evidence: list[AttentionEvidence] = []
    for pool in report["pools"]:
        for window in pool["windows"]:
            if not window["current"]:
                continue
            window_id = str(window["window_id"])
            age = window["observation_age_seconds"]
            source_time = window["observation_time"]
            if age is None or float(age) > stale_after_seconds:
                observed = (
                    parse_time(source_time, "observation_time").timestamp()
                    if source_time is not None
                    else parse_time(window["recorded_at"], "recorded_at").timestamp()
                )
                evidence.append(
                    AttentionEvidence(
                        key=f"quota-stale:{window_id}",
                        kind="stale_data",
                        subject=window_id,
                        severity="warning",
                        state="open",
                        action="Refresh the allowance observation from its source",
                        source_revision=f"{window['revision']}:{source_time or 'unobserved'}",
                        observed_at=observed,
                        expires_at=None,
                    )
                )
            renewal = window["renewal_at"]
            if renewal is not None and window["remaining"] == "0":
                evidence.append(
                    AttentionEvidence(
                        key=f"quota-reset:{window_id}",
                        kind="quota_reset",
                        subject=window_id,
                        severity="warning",
                        state="open",
                        action="Wait for the recorded renewal, then verify the new balance",
                        source_revision=f"{window['revision']}:{source_time}",
                        observed_at=parse_time(renewal, "renewal_at").timestamp(),
                        expires_at=None,
                    )
                )
    return tuple(sorted(evidence, key=lambda item: item.key))
