# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a one-shot command waits no longer than its one connection attempt
"""A command that connects once ends when that attempt ends, not when its time runs out.

Every wait here gets a minute more than the guard as its limit and has to end within the
guard, so a command that sat out its limit could not pass. The guard is four minutes at
most, and no command accepts more than five.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator

import pytest
from websockets.asyncio.server import ServerConnection, serve

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import running_hub
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.owner_registration import register_owner
from synapse_channel.connect_failures import welcomed
from synapse_channel.core.hub import SynapseHub

LIMIT = HANG_GUARD_SECONDS + 60


@pytest.fixture
def absent_hub() -> Iterator[str]:
    """Return the address of a port that is taken and refuses every connection."""
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        yield f"ws://127.0.0.1:{taken.getsockname()[1]}"


@contextlib.asynccontextmanager
async def _server(answer: Callable[[ServerConnection], Awaitable[None]]) -> AsyncIterator[str]:
    """Serve ``answer`` to every connection and yield the address."""
    async with serve(answer, "127.0.0.1", 0) as server:
        yield f"ws://127.0.0.1:{next(iter(server.sockets)).getsockname()[1]}"


@contextlib.asynccontextmanager
async def _connecting(uri: str) -> AsyncIterator[tuple[SynapseAgent, asyncio.Task[None]]]:
    """Yield a real client and its one connection attempt, and end both afterwards."""
    agent = SynapseAgent("P/one-shot", uri=uri, verbose=False, machine_identity=False)
    connection = asyncio.create_task(agent.connect())
    try:
        yield agent, connection
    finally:
        connection.cancel()
        await asyncio.gather(connection, return_exceptions=True)


async def test_a_refused_connection_ends_the_wait(absent_hub: str) -> None:
    async with asyncio.timeout(HANG_GUARD_SECONDS), _connecting(absent_hub) as (agent, connection):
        assert not await welcomed(agent, connection, timeout=LIMIT)
        assert connection.done()


async def test_a_close_before_the_welcome_ends_the_wait_and_keeps_its_reason() -> None:
    async def full(socket: ServerConnection) -> None:
        await socket.close(4013, "hub at capacity")

    async with (
        asyncio.timeout(HANG_GUARD_SECONDS),
        _server(full) as uri,
        _connecting(uri) as (agent, connection),
    ):
        assert not await welcomed(agent, connection, timeout=LIMIT)
        assert (agent.last_close_code, agent.last_close_reason) == (4013, "hub at capacity")


async def test_a_silent_server_gets_the_whole_time_and_the_attempt_goes_on() -> None:
    async with (
        asyncio.timeout(HANG_GUARD_SECONDS),
        _server(ServerConnection.wait_closed) as uri,
        _connecting(uri) as (agent, connection),
    ):
        assert not await welcomed(agent, connection, timeout=0.1)
        assert not connection.done()


async def test_a_registration_ends_with_its_refused_connection(absent_hub: str) -> None:
    agent = SynapseAgent("P/one-shot", uri=absent_hub, verbose=False, machine_identity=False)
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        assert await register_owner(agent, LIMIT) is None
    assert not agent.running


async def test_a_welcome_leaves_the_connection_open() -> None:
    async with (
        asyncio.timeout(HANG_GUARD_SECONDS),
        running_hub(SynapseHub(hub_id="welcomes")) as (_, uri),
        _connecting(uri) as (agent, connection),
    ):
        assert await welcomed(agent, connection, timeout=LIMIT)
        assert agent.running
        assert not connection.done()


@pytest.mark.parametrize(
    ("words", "says"),
    [
        (("health",), ""),
        (
            ("send", "--name", "P/one-shot", "--target", "P/other", "hello"),
            "[P/one-shot] Could not reach hub at {hub}.\n",
        ),
        (
            ("lock", "--name", "P/one-shot", "TASK", "--", sys.executable, "-c", "print('ran')"),
            "[P/one-shot] Could not reach hub at {hub}.\n",
        ),
    ],
    ids=["health", "send", "lock"],
)
def test_the_command_ends_at_once_when_no_hub_is_there(
    absent_hub: str, words: tuple[str, ...], says: str
) -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "synapse_channel.cli",
            words[0],
            "--uri",
            absent_hub,
            "--ready-timeout",
            str(LIMIT),
            *words[1:],
        ],
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    assert result.returncode == 1, result.stderr
    assert result.stdout == says.format(hub=absent_hub)
    assert result.stderr == ""
