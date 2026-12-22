# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — dashboard operator write relay
"""Relay operator actions from the dashboard into the hub.

The dashboard is a read-only observer by default. When it is armed with operator
mode it may relay a small, explicit set of write actions — sending a directed or
broadcast chat message, declaring a board task, updating a task's status or
appending a progress note, recording an approval decision on an intent's
digest, and stopping one scope of operations.

This module holds the relay itself, deliberately thin: it opens a short-lived,
authenticated client under an explicit operator identity, sends one frame, and
reports the hub's outcome. It reimplements neither authorisation nor auditing —
the hub already ACL-checks incoming frames (:func:`authorise_frame`) and records
every accepted frame in the durable event log, so an operator send is authorised
by the hub and audited by the log, appearing in replay, ``/state-at``, and the
signal stream like any other frame. The operator never impersonates an agent: the
sender identity is a distinct operator name.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from websockets.exceptions import ConnectionClosed

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.owner_registration import close_owner, register_owner
from synapse_channel.core.approvals import APPROVAL_NOTE_KIND, format_approval_note
from synapse_channel.core.numeric_coercion import safe_float, safe_int
from synapse_channel.core.operation_stops import ALREADY_STOPPED, STOP_RECORDED
from synapse_channel.core.protocol import MessageType


class WriteRateLimiter:
    """A thread-safe sliding-window limiter for operator write actions.

    The dashboard server is threaded, so the limiter guards a shared timestamp
    window under a lock. It allows at most ``max_calls`` actions within any
    ``window_seconds`` interval; a refused action does not consume a slot.

    Parameters
    ----------
    max_calls : int
        Maximum actions permitted within the window.
    window_seconds : float
        Length of the sliding window in seconds.
    """

    def __init__(self, *, max_calls: int, window_seconds: float) -> None:
        self._max_calls = safe_int(max_calls, default=1, min_value=1)
        self._window_seconds = max(
            0.0,
            safe_float(window_seconds, default=DEFAULT_WRITE_RATE_WINDOW_SECONDS),
        )
        self._calls: deque[float] = deque()
        self._lock = threading.Lock()

    def allow(self, now: float | None = None) -> bool:
        """Return whether an action is permitted now, consuming a slot if so.

        Parameters
        ----------
        now : float | None, default=None
            Monotonic timestamp to judge against; the current monotonic time when
            omitted. Injectable so tests are deterministic.

        Returns
        -------
        bool
            ``True`` when the action is within the window's budget (a slot is then
            consumed), ``False`` when the budget is exhausted (no slot consumed).
        """
        moment = time.monotonic() if now is None else now
        with self._lock:
            horizon = moment - self._window_seconds
            while self._calls and self._calls[0] <= horizon:
                self._calls.popleft()
            if len(self._calls) >= self._max_calls:
                return False
            self._calls.append(moment)
            return True


#: A relayed frame reached a live recipient.
DELIVERED = "delivered"
#: The hub accepted the frame but no live recipient matched; it is recorded in the
#: dead-letter ledger. This is fleet state, not a relay failure.
UNDELIVERED = "undelivered"
#: The hub applied a board mutation (task declared or updated) and confirmed it.
ACCEPTED = "accepted"
#: The hub journalled an approval decision. It judges the decision only when an
#: attempt is asked, so a recorded decision says nothing yet about any attempt.
RECORDED = "recorded"
#: The hub's ACL refused the frame; it was not routed.
DENIED = "denied"
#: The hub's blackboard refused the write on its own terms (unknown id, invalid
#: title, dependency cycle, unknown status). Authorised, but not applied.
REJECTED = "rejected"
#: The hub could not be reached or refused the operator, so nothing was sent.
UNREACHABLE = "unreachable"
#: No outcome came in time, or the connection closed during the write. The hub may
#: have applied and journalled the frame, so this never says that nothing was recorded.
UNCONFIRMED = "unconfirmed"

MAY_BE_RECORDED = "the hub may have recorded it"
"""What every unconfirmed outcome tells the operator."""

AgentFactory = Callable[..., SynapseAgent]

#: A sync resolver polled after sending: it returns a settled outcome, or ``None``
#: to keep waiting until the response bound expires.
OutcomeResolver = Callable[[], "RelayOutcome | None"]


DEFAULT_WRITE_RATE_WINDOW_SECONDS = 60.0
"""Fallback sliding-window length for malformed dashboard write limiter configuration."""


def _task_confirms(message: dict[str, Any], task_id: str) -> bool:
    """Return whether a broadcast carries the confirmed board task ``task_id``."""
    task = message.get("task")
    return isinstance(task, dict) and task.get("task_id") == task_id


def _note_confirms(message: dict[str, Any], task_id: str, author: str) -> bool:
    """Return whether a broadcast carries this operator's progress note for the task."""
    note = message.get("note")
    return (
        isinstance(note, dict) and note.get("task_id") == task_id and note.get("author") == author
    )


def _approval_confirms(message: dict[str, Any], subject: str, author: str, text: str) -> bool:
    """Return whether a broadcast carries this operator's own approval note on ``subject``."""
    note = message.get("note")
    return (
        _note_confirms(message, subject, author)
        and isinstance(note, dict)
        and note.get("kind") == APPROVAL_NOTE_KIND
        and note.get("text") == text
    )


@dataclass(frozen=True)
class RelayOutcome:
    """The outcome of relaying one operator action to the hub.

    Attributes
    ----------
    status : str
        One of :data:`DELIVERED`, :data:`UNDELIVERED`, :data:`ACCEPTED`,
        :data:`RECORDED`, :data:`DENIED`, :data:`REJECTED`, :data:`UNREACHABLE`, or
        :data:`UNCONFIRMED`.
    detail : str
        A short human-readable explanation, safe to surface to the operator.
    confirm : dict[str, Any], default=field(default_factory=dict)
        The hub message that decided the outcome (delivery receipt, board
        confirmation, or error), empty when none arrived.
    """

    status: str
    detail: str
    confirm: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        """Return whether the hub took the frame: delivered, dead-lettered, applied or recorded."""
        return self.status in (DELIVERED, UNDELIVERED, ACCEPTED, RECORDED)


class OperatorRelay:
    """Relay operator write actions to the hub over a short-lived client.

    One relay corresponds to one dashboard. Each action opens a fresh client under
    the operator identity, sends a single frame, awaits the hub's decision within
    the response bound, and tears the client down. Nothing is held open between
    actions, so the relay adds no persistent socket to the roster.

    Parameters
    ----------
    uri : str
        Hub URI to relay through.
    operator_name : str
        Sender identity for relayed frames. Distinct from any agent so operator
        actions are attributed, never spoofed.
    token : str | None, default=None
        Shared-secret token for a secured hub.
    ready_timeout : float, default=5.0
        Seconds to await hub connection readiness.
    response_timeout : float, default=2.0
        Seconds to await the hub's outcome (delivery receipt or ACL error) after
        sending.
    agent_factory : AgentFactory, default=SynapseAgent
        Factory for the client agent; injectable so tests need no live hub.
    """

    def __init__(
        self,
        *,
        uri: str,
        operator_name: str,
        token: str | None = None,
        ready_timeout: float = 5.0,
        response_timeout: float = 2.0,
        agent_factory: AgentFactory = SynapseAgent,
    ) -> None:
        self.uri = uri
        self.operator_name = operator_name
        self.token = token
        self.ready_timeout = ready_timeout
        self.response_timeout = response_timeout
        self.agent_factory = agent_factory

    async def relay_message(self, to: str, text: str) -> RelayOutcome:
        """Relay one chat message to ``to`` and report the hub's outcome.

        Parameters
        ----------
        to : str
            Recipient identity, group, or ``all`` for a broadcast.
        text : str
            Message body.

        Returns
        -------
        RelayOutcome
            :data:`DELIVERED` when a live recipient received it, :data:`UNDELIVERED`
            when the hub accepted it but no recipient was online (dead-lettered),
            :data:`DENIED` when the ACL refused it, :data:`UNREACHABLE` when the hub
            could not be reached, or :data:`UNCONFIRMED` when it gave no outcome in
            time.
        """
        errors: list[dict[str, Any]] = []
        receipts: list[dict[str, Any]] = []

        async def collect(data: dict[str, Any]) -> None:
            message_type = data.get("type")
            if message_type == MessageType.ERROR and (
                data.get("acl_reason") or data.get("acl_decision")
            ):
                errors.append(data)
            elif message_type == MessageType.DELIVERY_RECEIPT and (
                data.get("target") == self.operator_name
            ):
                receipts.append(data)

        async def send(agent: SynapseAgent) -> None:
            await agent.send_message(
                MessageType.CHAT,
                target=to,
                payload=text,
                receipt_requested=True,
            )

        def resolve() -> RelayOutcome | None:
            if errors:
                return self._denial(errors[0])
            if receipts:
                receipt = receipts[0]
                if bool(receipt.get("delivered")):
                    return RelayOutcome(DELIVERED, "delivered to a live recipient", receipt)
                return RelayOutcome(
                    UNDELIVERED, "accepted; no live recipient (dead-lettered)", receipt
                )
            return None

        return await self._run(
            collect, send, resolve, timeout_detail="hub returned no delivery outcome in time"
        )

    async def relay_message_response(
        self,
        message_seq: int,
        to: str,
        status: str,
        *,
        note: str = "",
    ) -> RelayOutcome:
        """Relay one semantic response tied to an exact durable chat sequence."""
        errors: list[dict[str, Any]] = []
        receipts: list[dict[str, Any]] = []

        async def collect(data: dict[str, Any]) -> None:
            message_type = data.get("type")
            if message_type == MessageType.ERROR and data.get("target") == self.operator_name:
                errors.append(data)
            elif message_type == MessageType.DELIVERY_RECEIPT and (
                data.get("target") == self.operator_name
            ):
                receipts.append(data)

        async def send(agent: SynapseAgent) -> None:
            payload = note or f"{status.replace('_', ' ')} message #{message_seq}."
            await agent.send_message(
                MessageType.CHAT,
                target=to,
                payload=payload,
                receipt_requested=True,
                response_to_seq=message_seq,
                response_status=status,
                response_evidence_scope="operator_commentary",
            )

        def resolve() -> RelayOutcome | None:
            if errors:
                return self._denial(errors[0])
            if receipts:
                receipt = receipts[0]
                if bool(receipt.get("delivered")):
                    return RelayOutcome(
                        DELIVERED,
                        "semantic response recorded and delivered to a live recipient",
                        receipt,
                    )
                return RelayOutcome(
                    UNDELIVERED,
                    "semantic response recorded; no live recipient (dead-lettered)",
                    receipt,
                )
            return None

        return await self._run(
            collect,
            send,
            resolve,
            timeout_detail="hub returned no semantic-response delivery outcome in time",
        )

    async def relay_task(
        self, task_id: str, title: str, *, depends_on: tuple[str, ...] | list[str] = ()
    ) -> RelayOutcome:
        """Declare a board task on behalf of the operator and report the outcome.

        Parameters
        ----------
        task_id : str
            Identifier of the task to declare or re-declare.
        title : str
            Human title for the task.
        depends_on : tuple[str, ...] | list[str], default=()
            Task ids this task depends on; the hub rejects a dependency cycle.

        Returns
        -------
        RelayOutcome
            :data:`ACCEPTED` when the hub declared the task and broadcast the
            confirmation, :data:`DENIED` when the ACL refused it, :data:`REJECTED`
            when the blackboard refused it (unknown id, empty title, cycle), or
            :data:`UNREACHABLE` when the hub could not be reached, or
            :data:`UNCONFIRMED` when it gave no outcome in time.
        """
        task = task_id.strip()
        posted: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []

        async def collect(data: dict[str, Any]) -> None:
            message_type = data.get("type")
            if message_type == MessageType.LEDGER_TASK_POSTED and _task_confirms(data, task):
                posted.append(data)
            elif message_type == MessageType.ERROR and data.get("target") == self.operator_name:
                errors.append(data)

        async def send(agent: SynapseAgent) -> None:
            await agent.post_task(task, title, depends_on=tuple(depends_on))

        def resolve() -> RelayOutcome | None:
            if errors:
                return self._denial(errors[0])
            if posted:
                return RelayOutcome(ACCEPTED, f"task '{task}' declared on the board", posted[0])
            return None

        return await self._run(
            collect, send, resolve, timeout_detail="hub confirmed no task declaration in time"
        )

    async def relay_task_update(
        self, task_id: str, *, status: str | None = None, note: str | None = None
    ) -> RelayOutcome:
        """Update a board task's status and/or append a progress note.

        At least one of ``status`` or ``note`` must be supplied; both are sent when
        both are present, and the outcome settles only once every requested change
        is confirmed by the hub.

        Parameters
        ----------
        task_id : str
            Identifier of the task to update.
        status : str | None, default=None
            New planning status (for example ``done`` or ``blocked``).
        note : str | None, default=None
            Progress note text appended to the task's ledger.

        Returns
        -------
        RelayOutcome
            :data:`ACCEPTED` once every requested change is confirmed,
            :data:`DENIED` on ACL refusal, :data:`REJECTED` when the blackboard
            refuses the change (unknown id or status), :data:`UNREACHABLE` when the
            hub could not be reached, or :data:`UNCONFIRMED` when it gave no outcome
            in time.
        """
        task = task_id.strip()
        want_status = status is not None
        want_note = note is not None
        updated: list[dict[str, Any]] = []
        progressed: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []

        async def collect(data: dict[str, Any]) -> None:
            message_type = data.get("type")
            if message_type == MessageType.LEDGER_TASK_UPDATED and _task_confirms(data, task):
                updated.append(data)
            elif message_type == MessageType.LEDGER_PROGRESS_POSTED and _note_confirms(
                data, task, self.operator_name
            ):
                progressed.append(data)
            elif message_type == MessageType.ERROR and data.get("target") == self.operator_name:
                errors.append(data)

        async def send(agent: SynapseAgent) -> None:
            if want_status:
                await agent.update_ledger_task(task, status=status)
            if want_note:
                await agent.post_progress(task, note or "")

        def resolve() -> RelayOutcome | None:
            if errors:
                return self._denial(errors[0])
            if (not want_status or updated) and (not want_note or progressed):
                confirm = updated[0] if updated else progressed[0]
                return RelayOutcome(ACCEPTED, f"task '{task}' update applied on the board", confirm)
            return None

        return await self._run(
            collect, send, resolve, timeout_detail="hub confirmed no task update in time"
        )

    async def relay_approval_decision(self, digest: str, state: str, reason: str) -> RelayOutcome:
        """Record an approval decision on ``sha256:<digest>`` under the operator identity.

        The note is the one ``synapse approvals decide`` posts: a progress note of
        kind ``approval`` whose body is :func:`format_approval_note`. The hub's
        verdict gate may refuse an ``approved`` note when it is posted; otherwise
        the hub journals it and judges it only when an attempt is asked.

        Parameters
        ----------
        digest : str
            The intent's SHA-256, 64 lowercase hex characters.
        state : str
            ``approved`` or ``rejected``.
        reason : str
            The person's own words; may be empty.

        Returns
        -------
        RelayOutcome
            :data:`RECORDED` once the hub broadcast this operator's note,
            :data:`DENIED` on ACL refusal, :data:`REJECTED` when the hub refused the
            note (its verdict gate among them), :data:`UNREACHABLE` when the hub
            could not be reached, or :data:`UNCONFIRMED` when it gave no outcome in
            time.
        """
        subject = f"sha256:{digest}"
        text = format_approval_note(subject=subject, state=state, reason=reason)
        posted: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []

        async def collect(data: dict[str, Any]) -> None:
            message_type = data.get("type")
            if message_type == MessageType.LEDGER_PROGRESS_POSTED and _approval_confirms(
                data, subject, self.operator_name, text
            ):
                posted.append(data)
            elif message_type == MessageType.ERROR and data.get("target") == self.operator_name:
                errors.append(data)

        async def send(agent: SynapseAgent) -> None:
            await agent.post_progress(subject, text, kind=APPROVAL_NOTE_KIND)

        def resolve() -> RelayOutcome | None:
            if errors:
                return self._denial(errors[0])
            if posted:
                detail = f"{state} recorded for {subject}; the hub judges it when asked"
                return RelayOutcome(RECORDED, f"{detail} for an attempt", posted[0])
            return None

        return await self._run(
            collect, send, resolve, timeout_detail="hub confirmed no approval note in time"
        )

    async def relay_operation_stop(self, scope: str, reason: str, idem_key: str) -> RelayOutcome:
        """Relay one ``operation_stop`` frame, the same fields the socket sends.

        Parameters
        ----------
        scope : str
            The scope to stop.
        reason : str
            The reason the handler journals.
        idem_key : str
            The request key the handler journals.

        Returns
        -------
        RelayOutcome
            :data:`RECORDED` when the hub journals ``stop_recorded`` or
            ``already_stopped``, :data:`DENIED` when the access gate refuses the
            grant, :data:`REJECTED` for any other answer, :data:`UNREACHABLE` when
            the hub could not be reached, or :data:`UNCONFIRMED` when no answer
            arrives.
        """
        results: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []

        async def collect(data: dict[str, Any]) -> None:
            message_type = data.get("type")
            if (
                message_type == MessageType.OPERATION_STOP_RESULT
                and data.get("request_key") == idem_key
            ):
                results.append(data)
            elif message_type == MessageType.ERROR and data.get("target") == self.operator_name:
                errors.append(data)

        async def send(agent: SynapseAgent) -> None:
            await agent.send_message(
                MessageType.OPERATION_STOP,
                target="System",
                payload="",
                scope=scope,
                reason=reason,
                idem_key=idem_key,
            )

        def resolve() -> RelayOutcome | None:
            if errors:
                return self._denial(errors[0])
            if not results:
                return None
            frame = results[0]
            detail = str(frame.get("payload") or frame.get("answer") or "")
            if frame.get("answer") in (STOP_RECORDED, ALREADY_STOPPED):
                return RelayOutcome(RECORDED, detail, frame)
            return RelayOutcome(REJECTED, detail, frame)

        return await self._run(
            collect, send, resolve, timeout_detail="hub confirmed no operation stop in time"
        )

    @staticmethod
    def _denial(error: dict[str, Any]) -> RelayOutcome:
        """Classify a hub error as an ACL denial or a blackboard rejection."""
        if error.get("acl_reason") or error.get("acl_decision"):
            reason = str(error.get("acl_reason") or error.get("payload") or "access denied")
            return RelayOutcome(DENIED, reason, error)
        reason = str(error.get("payload") or error.get("text") or "the hub refused the write")
        return RelayOutcome(REJECTED, reason, error)

    async def _run(
        self,
        collect: Callable[[dict[str, Any]], Awaitable[None]],
        send: Callable[[SynapseAgent], Awaitable[None]],
        resolve: OutcomeResolver,
        *,
        timeout_detail: str,
    ) -> RelayOutcome:
        """Open the operator client, send one frame, and resolve the outcome.

        Every relay connects under the operator's name, so the hub can still hold
        the previous relay's socket when the next one arrives: an operator who
        repeats a write at once would otherwise be refused with a name conflict.
        Registration therefore retries that exact conflict within the readiness
        bound, as every one-shot owner connection does, and fails on any other
        refusal. The client is always torn down, even when the send or the wait
        raises, so a relay never leaks a socket into the roster.
        """
        agent = self.agent_factory(
            self.operator_name, collect, uri=self.uri, verbose=False, token=self.token
        )
        listener = await register_owner(agent, self.ready_timeout)
        if listener is None:
            reason = agent.last_close_reason or f"could not reach hub at {self.uri}"
            return RelayOutcome(UNREACHABLE, str(reason))
        try:
            await send(agent)
            return await self._await_outcome(resolve, timeout_detail)
        except ConnectionClosed as closed:
            # The library raises this before a write and also after one, so it proves nothing.
            detail = f"the connection closed during the write: {closed}; {MAY_BE_RECORDED}"
            return RelayOutcome(UNCONFIRMED, detail)
        finally:
            await close_owner(agent, listener)

    async def _await_outcome(self, resolve: OutcomeResolver, timeout_detail: str) -> RelayOutcome:
        """Poll the resolver for a settled outcome within the response bound."""
        deadline = time.monotonic() + max(0.0, self.response_timeout)
        while time.monotonic() < deadline:
            outcome = resolve()
            if outcome is not None:
                return outcome
            await asyncio.sleep(0.02)
        return RelayOutcome(UNCONFIRMED, f"{timeout_detail}; {MAY_BE_RECORDED}")
