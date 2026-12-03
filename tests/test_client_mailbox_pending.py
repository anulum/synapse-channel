# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — client mailbox watermark ACK tests

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from websockets.asyncio.client import connect
from websockets.asyncio.server import ServerConnection, serve

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.protocol import MessageType


async def _ignore(_data: dict[str, Any]) -> None:
    """Discard callback-visible frames in dispatch tests."""


@asynccontextmanager
async def _outbound_frames(agent: SynapseAgent) -> AsyncIterator[list[str | bytes]]:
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


async def test_accepted_live_mailbox_frame_acks_the_logical_identity() -> None:
    """A sidecar acknowledges the logical mailbox once and advances its cursor."""
    agent = SynapseAgent(
        "PROJ/A-rx",
        _ignore,
        mailbox=True,
        mailbox_for="PROJ/A",
        mailbox_advance=lambda _data: True,
    )
    agent.session.hub_protocol_version = 2
    async with _outbound_frames(agent) as frames:
        await agent._dispatch(
            json.dumps(
                {
                    "type": "chat",
                    "sender": "PEER",
                    "target": "PROJ/A",
                    "payload": "work",
                    "seq": 7,
                }
            )
        )

    assert agent.mailbox_cursor == 7
    (raw,) = frames
    ack = json.loads(raw)
    assert ack["type"] == MessageType.ACK
    assert (ack["sender"], ack["seq"], ack["mailbox_for"]) == ("PROJ/A-rx", 7, "PROJ/A")


async def test_refused_mailbox_frame_neither_advances_nor_acks() -> None:
    """A refused frame leaves the previous watermark intact and sends nothing."""
    agent = SynapseAgent(
        "PROJ/A-rx",
        _ignore,
        mailbox=True,
        mailbox_since_seq=3,
        mailbox_for="PROJ/A",
        mailbox_advance=lambda _data: False,
    )
    agent.session.hub_protocol_version = 2
    async with _outbound_frames(agent) as frames:
        await agent._dispatch(
            json.dumps(
                {
                    "type": "chat",
                    "sender": "PEER",
                    "target": "all",
                    "payload": "routine",
                    "seq": 8,
                }
            )
        )

    assert agent.mailbox_cursor == 3
    assert frames == []


async def test_old_hub_withholds_additive_ack_but_keeps_local_cursor() -> None:
    """An older protocol advances the local cursor without sending an unsupported ACK."""
    agent = SynapseAgent("PROJ/A", _ignore, mailbox=True)
    agent.session.hub_protocol_version = 1
    async with _outbound_frames(agent) as frames:
        await agent._dispatch(
            json.dumps(
                {
                    "type": "chat",
                    "sender": "PEER",
                    "target": "PROJ/A",
                    "payload": "work",
                    "seq": 4,
                }
            )
        )

    assert agent.mailbox_cursor == 4
    assert frames == []


async def test_direct_ack_omits_blank_mailbox_identity() -> None:
    """A directly connected client acknowledges without a sidecar mailbox field."""
    agent = SynapseAgent("PROJ/A", _ignore)
    agent.session.hub_protocol_version = 2
    async with _outbound_frames(agent) as frames:
        assert await agent.ack(9) is True

    (raw,) = frames
    ack = json.loads(raw)
    assert ack["type"] == MessageType.ACK and ack["seq"] == 9
    assert "mailbox_for" not in ack
