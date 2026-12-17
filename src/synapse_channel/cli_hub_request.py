# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — one request to the hub, one reply, nothing printed
"""Send one request to the hub as one identity and return its first answer.

``synapse operation declare``, ``synapse operation attempt`` and the hub path of
``synapse ops run`` each connect, send one frame and wait for the hub's answer
or error. This module does that once, and prints nothing: each command renders
the reply in its own way.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from synapse_channel.cli_messaging_types import AgentFactory
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.connect_failures import (
    closed_after_ready,
    describe_connect_failure,
    is_name_conflict_close,
)
from synapse_channel.core.protocol import MessageType


@dataclass(frozen=True, slots=True)
class HubReply:
    """The outcome of one request.

    Attributes
    ----------
    reply : dict[str, Any] | None
        The hub's answer frame or error frame; ``None`` when none came in time or
        the connection failed.
    failure : str, default=""
        Why the connection failed; empty when it was made.
    """

    reply: dict[str, Any] | None
    failure: str = ""


async def _first(replies: list[dict[str, Any]], *, timeout: float) -> dict[str, Any] | None:
    """Return the first collected frame before ``timeout`` seconds, or ``None``."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(float(timeout), 0.0)
    while loop.time() <= deadline:
        if replies:
            return replies[0]
        await asyncio.sleep(0.01)
    return None


def _updated_failure(previous: str, actor: str, uri: str, agent: Any) -> str:
    """Return ``agent``'s connection failure when recorded, otherwise ``previous``."""
    if agent.last_close_code is not None or agent.last_close_reason:
        return describe_connect_failure(
            actor, uri, close_code=agent.last_close_code, close_reason=agent.last_close_reason
        )
    return previous


async def _stop(agent: Any, connection: asyncio.Task[Any]) -> None:
    """Stop ``agent`` and join its background ``connection`` task."""
    agent.running = False
    connection.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await connection


async def ask_hub(
    *,
    uri: str,
    actor: str,
    message_type: str,
    fields: dict[str, Any],
    answers: Callable[[dict[str, Any]], bool],
    token: str | None,
    ready_timeout: float,
    result_timeout: float,
    agent_factory: AgentFactory = SynapseAgent,
) -> HubReply:
    """Connect as ``actor``, send one ``message_type`` frame and return the first answer.

    Parameters
    ----------
    uri : str
        Hub endpoint to connect to.
    actor : str
        Identity to connect as.
    message_type : str
        Message type of the single request frame.
    fields : dict[str, Any]
        The request's fields.
    answers : Callable[[dict[str, Any]], bool]
        Whether an incoming frame is this request's answer; a hub error always is.
    token : str | None
        Shared-secret token for a secured hub.
    ready_timeout : float
        Seconds to wait for the hub to become ready.
    result_timeout : float
        Seconds to wait for the first answer.
    agent_factory : AgentFactory, default=SynapseAgent
        Client factory; injectable for testing.

    Returns
    -------
    HubReply
        The first answer, or no answer and why the connection failed.
    """
    replies: list[dict[str, Any]] = []

    async def collect(data: dict[str, Any]) -> None:
        if data.get("type") == MessageType.ERROR or answers(data):
            replies.append(data)

    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(float(ready_timeout), 0.0)
    failure = describe_connect_failure(actor, uri)
    while True:
        replies.clear()
        agent = agent_factory(actor, collect, uri=uri, verbose=False, token=token)
        connection = asyncio.create_task(agent.connect())
        try:
            welcomed = await agent.wait_until_ready(timeout=max(deadline - loop.time(), 0.0))
            if welcomed and not await closed_after_ready(
                agent, timeout=max(deadline - loop.time(), 0.0)
            ):
                await agent.send_message(message_type, target="System", **fields)
                return HubReply(await _first(replies, timeout=result_timeout))
            close_code, close_reason = agent.last_close_code, agent.last_close_reason
            failure = _updated_failure(failure, actor, uri, agent)
        finally:
            await _stop(agent, connection)
        pause = min(0.05, deadline - loop.time())
        if not is_name_conflict_close(close_code, close_reason) or pause <= 0.0:
            return HubReply(None, failure)
        await asyncio.sleep(pause)
