# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — peer-side responder that answers bus-mediated turn requests
"""Answer turn requests that arrive over the bus with typed results.

A bus-mediated channel (PTY or MCP) publishes a
:class:`~synapse_channel.participants.envelope.TurnRequest` to a long-lived peer and awaits
the reply over the bus. This module is the *other side* of that exchange: the component a peer
runs so it answers those requests with a **typed**
:class:`~synapse_channel.participants.envelope.TurnResult` — option A of the relay's hybrid
correlation. Without a responder the relay still salvages a plain free-text reply (the degraded
fallback in :mod:`~synapse_channel.participants.turn_relay`); with one, a peer returns the full
structured envelope a moderator can read without re-parsing prose.

:class:`TurnResponder` wraps an inner :class:`~synapse_channel.participants.participant.Participant`
(the local provider session this peer drives) and connects one bus identity. On each inbound
:data:`~synapse_channel.participants.envelope.REQUEST_KIND` payload it runs the inner participant
and publishes the result back to the requester, **re-stamped** with the responder's own identity
and channel so the envelope records who answered on the bus rather than the inner driver. Foreign
payloads — anything that is not a turn request, or that lacks a usable sender — are ignored, so an
unrelated chat message on the bus never triggers a turn. A frame whose target is not this
responder, a sender outside an optional list, and a turn past the rolling budget are ignored too.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from synapse_channel.cli_messaging_types import AgentFactory
from synapse_channel.client.agent import DEFAULT_HUB_URI, SynapseAgent
from synapse_channel.core.protocol import MessageType
from synapse_channel.participants.envelope import (
    turn_request_from_payload,
    turn_result_to_payload,
)
from synapse_channel.participants.participant import ParticipantChannel

if TYPE_CHECKING:
    from synapse_channel.participants.participant import Participant

logger = logging.getLogger(__name__)

DEFAULT_MAX_TURNS = 8
DEFAULT_WINDOW_SECONDS = 60.0


@dataclass(frozen=True)
class ResponderSettings:
    """Connection knobs for a peer-side responder.

    Attributes
    ----------
    uri : str, default=DEFAULT_HUB_URI
        Hub WebSocket URI.
    token : str | None, default=None
        Shared-secret token for a secured hub; ``None`` for an open hub.
    ready_timeout : float, default=10.0
        Seconds to wait for the hub connection to become ready before giving up.
    max_turns : int, default=DEFAULT_MAX_TURNS
        Accepted turns allowed in one rolling window. The default is 8. Zero,
        a negative value and a boolean are refused.
    window_seconds : float, default=DEFAULT_WINDOW_SECONDS
        Length of that rolling window. The default is 60 seconds. A non-positive
        or non-finite value is refused.
    allowed_senders : tuple[str, ...] | None, default=None
        Exact senders that may take a turn. ``None``, the default, accepts any
        sender of a frame already addressed to this responder.
    clock : Callable[[], float], default=time.monotonic
        Monotonic clock used for the window. Tests inject one so they need not wait.
    """

    uri: str = DEFAULT_HUB_URI
    token: str | None = None
    ready_timeout: float = 10.0
    max_turns: int = DEFAULT_MAX_TURNS
    window_seconds: float = DEFAULT_WINDOW_SECONDS
    allowed_senders: tuple[str, ...] | None = None
    clock: Callable[[], float] = time.monotonic

    def __post_init__(self) -> None:
        """Refuse a budget that cannot count turns."""
        if type(self.max_turns) is not int or self.max_turns <= 0:
            raise ValueError("max_turns must be a positive integer")
        window = self.window_seconds
        if type(window) not in (int, float) or not math.isfinite(window) or window <= 0:
            raise ValueError("window_seconds must be a positive finite number")
        allowed = self.allowed_senders
        if allowed is None:
            return
        if isinstance(allowed, (str, bytes)) or any(
            not isinstance(item, str) or not item for item in allowed
        ):
            raise ValueError("allowed_senders must be a sequence of non-empty strings")


class TurnResponder:
    """Serve typed turn results for requests that arrive over the bus.

    The responder connects one bus identity and, for each turn request whose frame target is
    exactly this identity, runs an inner participant and publishes the result back to the
    requester. ``all``, another name and a missing target do not take a turn. Turns are handled
    one at a time: the bus client awaits each message callback before delivering the next, so a
    peer answers serially without overlapping its single provider session. That serial callback
    is not a budget. The budget is the rolling window on :class:`ResponderSettings`.

    Parameters
    ----------
    inner : Participant
        The local provider session this peer drives to answer a turn.
    identity : str
        Bus identity the responder connects under. A relay addresses its request to this exact
        identity and matches the reply by it, so it must equal the ``target`` the relay uses.
    channel : ParticipantChannel, default=ParticipantChannel.MCP
        Channel stamped on the published result; defaults to
        :attr:`~synapse_channel.participants.participant.ParticipantChannel.MCP`, the channel a
        responder most naturally serves.
    settings : ResponderSettings | None, default=None
        Connection knobs; defaults to :class:`ResponderSettings`.
    agent_factory : AgentFactory, default=SynapseAgent
        Factory for the bus client; injectable so tests drive the responder without a hub.
    """

    def __init__(
        self,
        inner: Participant,
        *,
        identity: str,
        channel: ParticipantChannel = ParticipantChannel.MCP,
        settings: ResponderSettings | None = None,
        agent_factory: AgentFactory = SynapseAgent,
    ) -> None:
        self._inner = inner
        self._identity = identity
        self._channel = channel
        self._settings = settings or ResponderSettings()
        self._agent_factory = agent_factory
        self._agent: SynapseAgent | None = None
        self._accepted: deque[float] = deque()
        self._budget_warning_at: float | None = None

    @property
    def identity(self) -> str:
        """Return the bus identity the responder answers under."""
        return self._identity

    def _frame_may_take_turn(self, msg: dict[str, Any], sender: str) -> bool:
        """Return whether this frame may consume one turn of the rolling budget."""
        if msg.get("target") != self._identity:
            return False
        allowed = self._settings.allowed_senders
        if allowed is not None and sender not in allowed:
            return False
        return self._take_budget()

    def _take_budget(self) -> bool:
        """Record one accepted turn, or refuse it once the rolling window is full."""
        now = self._settings.clock()
        window = float(self._settings.window_seconds)
        accepted = self._accepted
        while accepted and now - accepted[0] >= window:
            accepted.popleft()
        if len(accepted) >= self._settings.max_turns:
            self._warn_budget_once(accepted[0], len(accepted))
            return False
        accepted.append(now)
        return True

    def _warn_budget_once(self, window_start: float, count: int) -> None:
        """Log one warning for the window that began at ``window_start``."""
        if self._budget_warning_at == window_start:
            return
        self._budget_warning_at = window_start
        logger.warning("turn budget: %s accepted %s turns", self._identity, count)

    async def _on_message(self, msg: dict[str, Any]) -> None:
        """Run the inner participant for a turn request and publish the result back.

        Non-request payloads, payloads that are not a string, and messages without a usable
        sender are ignored. A frame not aimed at this identity, a sender outside the optional
        list, and a turn past the rolling budget return before ``take_turn`` and send no reply.
        """
        payload = msg.get("payload")
        if not isinstance(payload, str):
            return
        request = turn_request_from_payload(payload)
        if request is None:
            return
        sender = msg.get("sender")
        if not isinstance(sender, str) or not sender:
            return
        if not self._frame_may_take_turn(msg, sender):
            return
        # Never let an untrusted remote bus frame steer the local participant's model.
        sanitised = replace(request, model="") if request.model else request
        result = await self._inner.take_turn(sanitised)
        # Re-stamp so the envelope records the peer that answered on the bus, not the inner
        # driver, while preserving the answer, rationale, session token, cost, and topic id.
        stamped = result.copy()
        stamped["participant"] = self._identity
        stamped["channel"] = self._channel.value
        agent = self._agent
        assert agent is not None  # set before connect, so a delivered message always has it
        await agent.send_message(
            MessageType.CHAT,
            target=sender,
            payload=turn_result_to_payload(stamped),
            topic=result["topic_id"],
        )

    async def serve(self, *, stop: asyncio.Event) -> bool:
        """Connect, answer turn requests until ``stop`` is set, then disconnect.

        Parameters
        ----------
        stop : asyncio.Event
            Serving runs until this event is set; setting it from another task ends the loop and
            tears the connection down.

        Returns
        -------
        bool
            ``True`` once the responder served and shut down cleanly; ``False`` when the hub
            never became ready within :attr:`ResponderSettings.ready_timeout`.
        """
        agent = self._agent_factory(
            self._identity,
            self._on_message,
            uri=self._settings.uri,
            verbose=False,
            token=self._settings.token,
        )
        self._agent = agent
        conn_task = asyncio.create_task(agent.connect())
        try:
            if not await agent.wait_until_ready(timeout=self._settings.ready_timeout):
                return False
            await stop.wait()
            return True
        finally:
            agent.running = False
            conn_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await conn_task
