# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — MCP stdio lifecycle
"""Stdio lifecycle for the Synapse MCP adapter."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable, Iterable
from os import _exit
from pathlib import Path
from typing import Any, NoReturn

from synapse_channel.client.agent import DEFAULT_HUB_URI, SynapseAgent
from synapse_channel.connect_failures import (
    describe_attempt_failure,
    registration_failure_exit_code,
)
from synapse_channel.mcp.bridge import (
    DEFAULT_BRIDGE_NAME,
    DEFAULT_REQUEST_TIMEOUT,
    AgentFactory,
    SynapseHubBridge,
)
from synapse_channel.mcp.connection import maintain_connection
from synapse_channel.mcp.registration import build_mcp_server

TRANSPORT_STOP_SECONDS = 1.0
"""Seconds a refused bridge waits for the stdio transport to stop before ending the process."""


def exit_now(code: int) -> NoReturn:
    """Flush the diagnostic and end the process at once with ``code``.

    The MCP SDK reads stdin in a worker thread that cancellation cannot interrupt and
    interpreter shutdown joins, so while the MCP client keeps stdin open only an
    immediate exit ends a bridge whose registration was refused for good.

    Parameters
    ----------
    code : int
        The process exit status.
    """
    sys.stderr.flush()
    _exit(code)


async def serve_stdio(
    *,
    uri: str = DEFAULT_HUB_URI,
    name: str = DEFAULT_BRIDGE_NAME,
    token: str | None = None,
    request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
    ready_timeout: float = 5.0,
    roles: Iterable[str] = (),
    inbox_feed: str | Path | None = None,
    inbox_cursor: str | Path | None = None,
    agent_factory: AgentFactory = SynapseAgent,
    server_builder: Callable[[SynapseHubBridge], Any] = build_mcp_server,
    transport_stop_timeout: float = TRANSPORT_STOP_SECONDS,
    exit_process: Callable[[int], NoReturn] = exit_now,
) -> int:
    """Connect to the hub and run the MCP server over stdio until the client closes.

    Parameters
    ----------
    uri : str, default=DEFAULT_HUB_URI
        Hub WebSocket URI.
    name : str, default=DEFAULT_BRIDGE_NAME
        Identity to register on the hub.
    token : str | None, default=None
        Shared-secret token for a secured hub.
    request_timeout : float, default=DEFAULT_REQUEST_TIMEOUT
        Seconds to await a hub reply before reporting no response. Defaults to
        :data:`DEFAULT_REQUEST_TIMEOUT`.
    ready_timeout : float, default=5.0
        Seconds to wait for the bridge agent handshake before reporting the hub
        unreachable. Defaults to ``5.0``.
    roles : Iterable[str], default=()
        Full role identities the bridge answers to.
    inbox_feed : str | Path | None, default=None
        Local durable relay feed for ``synapse_inbox``; ``None`` uses the
        default.
    inbox_cursor : str | Path | None, default=None
        Byte cursor file of that feed; ``None`` uses the default.
    agent_factory : AgentFactory, default=SynapseAgent
        Factory for the hub client; injectable for testing.
    server_builder : Callable[[SynapseHubBridge], Any], default=build_mcp_server
        Builds the MCP server from the bridge; injectable for testing.
    transport_stop_timeout : float, default=TRANSPORT_STOP_SECONDS
        Seconds to wait for the stdio transport to stop after the hub refuses the
        registration for good. Defaults to :data:`TRANSPORT_STOP_SECONDS`.
    exit_process : Callable[[int], NoReturn], default=exit_now
        Ends the process with the refusal status when the transport does not stop
        in time; injectable for testing. Defaults to :func:`exit_now`.

    Returns
    -------
    int
        ``0`` once the MCP client disconnects, ``1`` when readiness fails, and
        ``78`` when registration requires a change. An open hub welcomes a socket
        before the name binds, so a refused name usually ends a running session:
        the bridge then reports the refusal and stops the transport, and when the
        SDK's stdin reader holds it, ``exit_process`` ends the process instead.
    """
    bridge = SynapseHubBridge(
        uri=uri,
        name=name,
        token=token,
        request_timeout=request_timeout,
        agent_factory=agent_factory,
        roles=roles,
        inbox_feed=inbox_feed,
        inbox_cursor=inbox_cursor,
    )
    agent = bridge.agent

    def report_connection_failure() -> int:
        print(
            describe_attempt_failure(name, uri, agent, ready_timeout=ready_timeout), file=sys.stderr
        )
        return registration_failure_exit_code(agent.last_close_code, agent.last_close_reason)

    conn_task = asyncio.create_task(maintain_connection(agent))
    tasks = {conn_task}
    try:
        if not await agent.wait_until_ready(timeout=ready_timeout):
            return report_connection_failure()
        server = server_builder(bridge)
        stdio_task: asyncio.Task[None] = asyncio.create_task(server.run_stdio_async())
        tasks.add(stdio_task)
        finished, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if conn_task in finished:
            conn_task.result()
            code = report_connection_failure()
            stdio_task.cancel()
            stopped, _ = await asyncio.wait({stdio_task}, timeout=transport_stop_timeout)
            if not stopped:
                exit_process(code)
            return code
        stdio_task.result()
        return 0
    finally:
        agent.running = False
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
