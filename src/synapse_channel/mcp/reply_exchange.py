# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — MCP correlated reply exchange
"""Bounded correlated transport shared by the MCP bridge facade."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from typing import Any

from synapse_channel.core.errors import SynapseError

Matcher = Callable[[dict[str, Any]], bool]
"""Predicate that selects the hub reply a pending request is waiting for."""

Sender = Callable[[], Awaitable[None]]
"""Zero-argument coroutine that issues one request on the hub client."""

ReplyAwaiter = Callable[[Matcher, Sender], Awaitable[dict[str, Any] | None]]
"""Correlator that returns the matching reply, or ``None`` when none arrived in time."""

DEFAULT_REQUEST_TIMEOUT = 5.0
"""Seconds a tool waits for the hub's reply before reporting no response."""

DEFAULT_OPERATION_TIMEOUT = 15.0
"""Seconds one HTTP operation may take, its wait for the hub included."""


class NoHubReplyError(SynapseError, RuntimeError):
    """The hub did not answer a read in time, so the tool has nothing to return."""

    code = "mcp_no_hub_reply"


async def required_reply(
    await_reply: ReplyAwaiter, kind: str, send: Sender, missing: str
) -> dict[str, Any]:
    """Return the hub's answer to one read, or refuse to answer the tool call.

    A tool that returned a sentence instead would look successful to the client.

    Parameters
    ----------
    await_reply : ReplyAwaiter
        Correlator owned by the bridge transport layer.
    kind : str
        Message type of the answer.
    send : Sender
        Coroutine that issues the request on the hub client.
    missing : str
        What the client reads when no answer arrives.

    Returns
    -------
    dict[str, Any]
        The matching reply.

    Raises
    ------
    NoHubReplyError
        When no answer arrives in time.
    """
    reply = await await_reply(lambda data: data.get("type") == kind, send)
    if reply is None:
        raise NoHubReplyError(missing)
    return reply


class McpReplyExchange:
    """Own waiter registration, reply correlation and bounded send/reply cleanup.

    The constructor initialises the existing bridge deadline and its ordered
    waiter list.
    """

    def __init__(self, request_timeout: float) -> None:
        self.request_timeout = request_timeout
        self._waiters: list[tuple[Matcher, asyncio.Future[dict[str, Any]]]] = []

    async def on_message(self, data: dict[str, Any]) -> None:
        """Resolve the first pending request whose matcher accepts ``data``.

        Registered as the hub client's callback, so it sees every inbound message
        and hands each to at most one waiting request.

        Parameters
        ----------
        data : dict[str, Any]
            One decoded inbound message from the hub.
        """
        for waiter in list(self._waiters):
            match, future = waiter
            if not future.done() and match(data):
                future.set_result(data)
                with contextlib.suppress(ValueError):
                    self._waiters.remove(waiter)
                return

    async def _await_reply(self, match: Matcher, send: Sender) -> dict[str, Any] | None:
        """Use the existing bridge deadline for ordinary queries and actions."""
        return await self._await_reply_with_timeout(match, send, self.request_timeout)

    async def _await_reply_with_timeout(
        self, match: Matcher, send: Sender, timeout: float
    ) -> dict[str, Any] | None:
        """Register a matcher, issue ``send``, and return the correlated reply.

        Parameters
        ----------
        match : Matcher
            Predicate selecting the hub reply this request waits for.
        send : Sender
            Coroutine that issues the request on the hub client.
        timeout : float
            Finite deadline covering both the send and correlated reply.

        Returns
        -------
        dict[str, Any] | None
            The matched reply, or ``None`` if none arrived within
            :attr:`request_timeout`.
        """

        async def exchange() -> dict[str, Any]:
            """Include sending in the same finite reply deadline."""
            await send()
            return await future

        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        waiter = (match, future)
        self._waiters.append(waiter)
        try:
            return await asyncio.wait_for(exchange(), timeout)
        except TimeoutError:
            return None
        finally:
            with contextlib.suppress(ValueError):
                self._waiters.remove(waiter)
