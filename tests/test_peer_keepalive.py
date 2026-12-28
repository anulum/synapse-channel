# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a hub that stood still does not cut its clients for it

"""The hub closes a peer that falls silent, and never takes its own pause for silence.

The client runs in the event loop of the hub here. When this loop is held, the client can
answer no earlier than the hub can listen, so no speed of the machine decides the result.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosedError

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import until
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.hub_server import HubServer
from synapse_channel.core.hub_service_lifetime import HubServiceHooks, HubServiceLifetime
from synapse_channel.core.name_departure import has_ended
from synapse_channel.core.peer_keepalive import watched_peer

PING_INTERVAL = 0.01
PING_TIMEOUT = 0.3


def _no_services() -> HubServiceLifetime:
    """Return the background services of a hub that needs none."""
    return HubServiceLifetime(
        SynapseHub(),
        HubServiceHooks(
            monitoring=contextlib.nullcontext,
            token_watcher=lambda: None,
            trigger_watcher=lambda: None,
            key_rechecker=lambda: asyncio.sleep(HANG_GUARD_SECONDS),
            current_checkpoint=lambda: None,
            anchor_checkpoint=lambda _checkpoint: asyncio.sleep(0),
            flush_audit=lambda: None,
            close_checkpoint=lambda: None,
        ),
    )


@contextlib.asynccontextmanager
async def _echo_server() -> AsyncIterator[tuple[str, list[ServerConnection], list[Any]]]:
    """Serve an echo behind the hub's own listener.

    Yields its address, its connections and what it was given to handle.
    """
    connections: list[ServerConnection] = []
    handled: list[Any] = []

    async def echo(websocket: ServerConnection) -> None:
        connections.append(websocket)
        async for message in websocket:
            handled.append(message)
            await websocket.send(message)

    def admit(*_request: Any) -> None:
        """Let every handshake pass."""

    server = HubServer(max_queue=2, ping_interval=PING_INTERVAL, ping_timeout=PING_TIMEOUT)
    stop = asyncio.Event()
    serving = asyncio.create_task(
        server.serve(
            "127.0.0.1",
            0,
            None,
            stop=stop,
            services=_no_services(),
            handler=echo,
            process_request=admit,
            max_size=1024,
            close_timeout=HANG_GUARD_SECONDS,
        )
    )
    host, port = await server.wait_until_serving(HANG_GUARD_SECONDS)
    try:
        yield f"ws://{host}:{port}", connections, handled
    finally:
        stop.set()
        await serving


async def _soon(holds: Callable[[], object]) -> None:
    """Wait until ``holds`` is true, and return in the same turn of the event loop."""
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        while not holds():
            await asyncio.sleep(0)


async def test_a_hub_that_stood_still_keeps_a_client_that_answers() -> None:
    """Each time the loop stops longer than the time limit while a ping is on its way."""
    async with (
        _echo_server() as (uri, connections, handled),
        connect(uri, ping_interval=None) as client,
    ):
        await _soon(lambda: connections)
        served = connections[0]
        for _standstill in range(3):
            await _soon(lambda: served.pending_pings or has_ended(served))
            assert not has_ended(served)
            time.sleep(2 * PING_TIMEOUT)
            await _soon(lambda: not served.pending_pings)
        await client.send("still here")
        assert await client.recv() == "still here"
        assert handled == ["still here"]


async def test_a_client_that_leaves_a_ping_unanswered_is_closed() -> None:
    """What it sends afterwards, before it has read of its end, is not handled any more."""
    async with (
        _echo_server() as (uri, connections, handled),
        connect(uri, ping_interval=None) as client,
    ):
        await _soon(lambda: connections)
        client.transport.pause_reading()
        await until(lambda: has_ended(connections[0]))
        await client.send("a claim that comes too late")
        client.transport.resume_reading()
        with pytest.raises(ConnectionClosedError) as closed:
            await client.recv()
        assert closed.value.rcvd is not None
        assert (closed.value.rcvd.code, closed.value.rcvd.reason) == (
            1011,
            "keepalive ping timeout",
        )
        await connections[0].wait_closed()
        assert handled == []


async def test_a_handler_may_outlast_the_connection_that_is_watched() -> None:
    """The watch has ended with the connection by then; leaving it raises nothing."""
    left: list[ServerConnection] = []

    async def linger(websocket: ServerConnection) -> None:
        async with watched_peer(websocket, interval=PING_INTERVAL, timeout=PING_TIMEOUT):
            await websocket.wait_closed()
            await asyncio.sleep(2 * PING_INTERVAL)
        left.append(websocket)

    async with serve(linger, "127.0.0.1", 0, ping_interval=None) as server:
        port = server.sockets[0].getsockname()[1]
        async with connect(f"ws://127.0.0.1:{port}", ping_interval=None):
            pass
        await until(lambda: bool(left))
    assert has_ended(left[0])
