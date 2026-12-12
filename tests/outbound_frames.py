# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — client WebSocket test support
"""Observe outbound frames without substituting a client transport."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from websockets.asyncio.client import connect
from websockets.asyncio.server import ServerConnection, serve

from synapse_channel.client.agent import SynapseAgent


@asynccontextmanager
async def outbound_frames(agent: SynapseAgent) -> AsyncIterator[list[str | bytes]]:
    """Capture every application frame sent through the agent's real WebSocket."""
    frames: list[str | bytes] = []

    async def receive(peer: ServerConnection) -> None:
        """Drain the peer until the client closes, including unexpected frames."""
        async for frame in peer:
            frames.append(frame)

    async with serve(receive, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with connect(f"ws://127.0.0.1:{port}") as connection:
            agent.transport.connection = connection
            try:
                yield frames
            finally:
                agent.transport.connection = None
