# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — replay queue capacity on a live WebSocket
"""Exercise cancellation and admission through the outbound sender on TCP."""

from __future__ import annotations

import asyncio
import gc
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

import pytest
from websockets.asyncio.client import ClientConnection, connect
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosedError

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core.outbound_send import OutboundSender


@asynccontextmanager
async def _connection() -> AsyncIterator[ClientConnection]:
    """Echo delivered frames so a trailing marker bounds the read."""

    async def echo(peer: ServerConnection) -> None:
        """Return application frames until either side closes."""
        with suppress(ConnectionClosedError):
            async for message in peer:
                await peer.send(message)

    async with serve(echo, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with connect(f"ws://127.0.0.1:{port}", proxy=None) as socket:
            yield socket


@pytest.mark.parametrize("kind", ["direct", "fanout", "backlog"])
async def test_replacement_preserves_live_order(kind: str) -> None:
    """Reclaim a withdrawn slot while retaining the next live frame in order."""
    sender = OutboundSender(held_frame_cap=2)
    history = ["one", "two", "three"]
    async with (
        asyncio.timeout(HANG_GUARD_SECONDS),
        _connection() as socket,
        asyncio.TaskGroup() as tasks,
    ):
        tasks.create_task(sender.send_backlog(socket, history))
        withdrawn = tasks.create_task(
            sender.send_backlog(socket, ["drop"])
            if kind == "backlog"
            else sender.send(socket, "drop", fanout=kind == "fanout")
        )
        tasks.create_task(sender.send(socket, "keep"))
        # Give each sender a turn before the first backlog write finishes.
        await asyncio.sleep(0)
        withdrawn.cancel()
        with pytest.raises(asyncio.CancelledError):
            await withdrawn
        if kind == "direct":
            await sender.send_backlog(socket, ["replacement"])
        else:
            await sender.send(socket, "replacement", fanout=True)
        await sender.send(socket, "end")
        expected = [*history, "keep", "replacement", "end"]
        assert [await socket.recv() for _ in expected] == expected


async def test_cancel_at_overflow_consumes_failed_waiter(caplog: pytest.LogCaptureFixture) -> None:
    """Concurrent cancellation must leave no unobserved failure after a real overflow."""
    sender = OutboundSender(held_frame_cap=1)
    async with asyncio.timeout(HANG_GUARD_SECONDS), _connection() as socket:
        backlog = asyncio.create_task(sender.send_backlog(socket, ["one"]))
        # Start the replay write before the close handshake can begin.
        await asyncio.sleep(0)
        waiter = asyncio.create_task(sender.send(socket, "pending", fanout=True))
        overflow = asyncio.create_task(sender.send(socket, "overflow"))
        # Overflow fails the queued frame before its waiter resumes.
        asyncio.get_running_loop().call_soon(waiter.cancel)
        with pytest.raises(asyncio.CancelledError):
            await waiter
        with pytest.raises(TimeoutError, match="queue is full"):
            await overflow
        await backlog
        assert socket.close_code == 1013
        del waiter
        gc.collect()
        assert "Future exception was never retrieved" not in caplog.text


async def test_oversized_second_backlog_collects_partial_batch(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A batch exceeding the remaining cap must account for each admitted frame."""
    sender = OutboundSender(held_frame_cap=1)
    async with asyncio.timeout(HANG_GUARD_SECONDS), _connection() as socket:
        backlog = asyncio.create_task(sender.send_backlog(socket, ["one"]))
        # Start the replay write before the close handshake can begin.
        await asyncio.sleep(0)
        batch = asyncio.create_task(sender.send_backlog(socket, ["first", "excess"]))
        with pytest.raises(TimeoutError, match="queue is full"):
            await batch
        await backlog
        assert socket.close_code == 1013
        del batch
        await asyncio.sleep(0)
        gc.collect()
        assert "Future exception was never retrieved" not in caplog.text
