# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — attention for directed requests that asked for a reply and got none
"""Track directed messages sent with ``ack_requested`` until a recipient replies.

``synapse send --expect-ack`` marks a directed message as a request that needs a
reply. This tracker reads the hub journal in order:

* the request's chat event opens it;
* its positive delivery receipt names the live recipients;
* the first later directed chat from one of those recipients back to the sender
  answers it.

Names are compared by the seat they speak for, so ``<seat>-tx`` and waiter
sidecars count as the seat. A request still unanswered after the ack window
becomes an ``unacked_request`` alert: a warning, then critical after the
escalation window. A late answer resolves it. A request that was never delivered
raises nothing here, because its failed delivery is already an alert. The
tracker is advisory: it sends, retries and escalates nothing itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from synapse_channel.core.dead_letters import is_directed_target
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import StoredEvent
from synapse_channel.core.waiter_identity import seat_owner

UNACKED_KIND: Final = "unacked_request"
DEFAULT_ACK_SECONDS: Final = 1800.0
DEFAULT_ACK_ESCALATE_SECONDS: Final = 7200.0
_RECEIPT_KINDS: Final = frozenset(
    {EventKind.DELIVERY_RECEIPT_IMMEDIATE, EventKind.DELIVERY_RECEIPT_DEFERRED}
)


@dataclass(frozen=True)
class AckFinding:
    """One ``unacked_request`` alert or resolution, in the attention evidence fields."""

    key: str
    subject: str
    severity: str
    state: str
    action: str
    source_revision: str
    observed_at: float


@dataclass
class _Request:
    """One directed message that asked for a reply."""

    sender: str
    asked_at: float
    recipients: frozenset[str] = frozenset()
    answered_at: float | None = None
    answer_revision: int | None = None


class AckTracker:
    """Fold chats and delivery receipts into open and answered reply requests.

    The constructor starts with no tracked request.
    """

    def __init__(self) -> None:
        self._requests: dict[int, _Request] = {}

    def observe(self, event: StoredEvent) -> None:
        """Read one journal event; events of other kinds are ignored."""
        if event.kind == EventKind.CHAT:
            self._chat(event)
        elif event.kind in _RECEIPT_KINDS:
            self._receipt(event)

    def _chat(self, event: StoredEvent) -> None:
        payload = event.payload
        sender = seat_owner(str(payload.get("sender") or ""))
        target = str(payload.get("target") or "")
        if not sender or payload.get("channel") or not is_directed_target(target):
            return
        if payload.get("ack_requested") is True:
            self._requests[event.seq] = _Request(sender=sender, asked_at=event.ts)
            return
        target_owner = seat_owner(target)
        for request in self._requests.values():
            if (
                request.answered_at is None
                and request.sender == target_owner
                and sender in request.recipients
            ):
                request.answered_at = event.ts
                request.answer_revision = event.seq

    def _receipt(self, event: StoredEvent) -> None:
        sequence = event.payload.get("message_seq")
        request = self._requests.get(sequence) if type(sequence) is int else None
        recipients = event.payload.get("recipients")
        if request is None or event.payload.get("delivered") is not True:
            return
        if isinstance(recipients, list):
            request.recipients = frozenset(seat_owner(str(name)) for name in recipients)

    def findings(
        self, *, now: float, ack_seconds: float, escalate_seconds: float
    ) -> list[AckFinding]:
        """Return an alert per overdue unanswered request, and a resolution per late answer.

        Parameters
        ----------
        now : float
            Wall time used to age unanswered requests.
        ack_seconds : float
            Seconds a recipient has to reply before the request is overdue.
        escalate_seconds : float
            Age at which an overdue request turns critical.

        Returns
        -------
        list[AckFinding]
            Findings keyed ``unacked:<message sequence>``.

        Raises
        ------
        ValueError
            If the windows are not positive or the escalation precedes the ack window.
        """
        if not 0 < ack_seconds <= escalate_seconds:
            raise ValueError("the ack window must be positive and not after the escalation")
        found: list[AckFinding] = []
        for sequence, request in sorted(self._requests.items()):
            if not request.recipients:
                continue
            if request.answered_at is not None and request.answer_revision is not None:
                if request.answered_at - request.asked_at >= ack_seconds:
                    found.append(
                        AckFinding(
                            key=f"unacked:{sequence}",
                            subject=str(sequence),
                            severity="info",
                            state="resolved",
                            action="A recipient replied after the ack window",
                            source_revision=str(request.answer_revision),
                            observed_at=request.answered_at,
                        )
                    )
                continue
            age = now - request.asked_at
            if age < ack_seconds:
                continue
            critical = age >= escalate_seconds
            found.append(
                AckFinding(
                    key=f"unacked:{sequence}",
                    subject=str(sequence),
                    severity="critical" if critical else "warning",
                    state="open",
                    action=(
                        "No reply after the escalation window: escalate to the CEO"
                        if critical
                        else "No reply yet: escalate to the recipient's group manager"
                    ),
                    source_revision=str(sequence),
                    observed_at=request.asked_at,
                )
            )
        return found
