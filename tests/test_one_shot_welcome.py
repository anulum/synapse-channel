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
import os
import select
import socket
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from typing import Any

import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import ServerConnection, serve

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import read_until_type, running_hub, send_json, until
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.owner_registration import register_owner
from synapse_channel.connect_failures import describe_attempt_failure, welcomed
from synapse_channel.core.hub import SynapseHub

LIMIT = HANG_GUARD_SECONDS + 60
OPENING_LIMIT_OF_THE_LIBRARY = 10
UNANSWERED = "did not answer the opening of the connection"


@pytest.fixture
def absent_hub() -> str:
    """Return the closed address of the whole run, which refuses on every system.

    A port that a test only holds refuses on Linux and Windows; macOS leaves the attempt
    without an answer.
    """
    return os.environ["SYNAPSE_URI"]


@contextlib.contextmanager
def _silent_hub() -> Iterator[tuple[str, socket.socket]]:
    """Yield a listener that its machine accepts connections for and that nobody serves."""
    with socket.create_server(("127.0.0.1", 0)) as listener:
        yield f"ws://127.0.0.1:{listener.getsockname()[1]}", listener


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
        (("wait", "--name", "P/one-shot"), "[P/one-shot-rx] Could not reach hub at {hub}.\n"),
        (
            ("listen", "--name", "P/one-shot"),
            "[P/one-shot] Error: could not connect. Is the hub running?\n"
            "[P/one-shot] Could not reach hub at {hub}.\n",
        ),
    ],
    ids=["health", "send", "lock", "wait", "listen"],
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


async def _command(*words: str) -> asyncio.subprocess.Process:
    """Start a real command and keep what it prints."""
    return await asyncio.create_subprocess_exec(
        sys.executable, "-m", "synapse_channel.cli", *words, stdout=asyncio.subprocess.PIPE
    )


async def _served_after_a_standstill(words: tuple[str, ...], registered: str) -> bytes:
    """Return what a command prints whose hub opens no connection for eleven seconds."""
    hub = SynapseHub(hub_id="goes-on")
    with _silent_hub() as (uri, listener):
        waiting = await _command(*words, "--uri", uri, "--ready-timeout", str(LIMIT))
        await until(lambda: bool(select.select([listener], [], [], 0)[0]))
        await asyncio.sleep(OPENING_LIMIT_OF_THE_LIBRARY + 1)
        async with serve(hub.handler, sock=listener), connect(uri) as sender:
            await until(
                lambda: registered in hub.clients.agent_sockets or waiting.returncode is not None
            )
            await send_json(sender, sender="P/two", type="heartbeat")
            await read_until_type(sender, "welcome")
            await send_json(sender, sender="P/two", type="chat", target="P/one", payload="go on")
            shown, _ = await waiting.communicate()
    assert waiting.returncode == 0
    return shown


async def test_the_waiting_commands_outlast_a_hub_that_opens_no_connection() -> None:
    """They wait in the queue of the listener for longer than the library would by itself.

    Then the hub goes on, takes them out of the queue and serves them as usual.
    """
    listen = ("listen", "--name", "P/one", "--for", "P/one", "--max-messages", "1")
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        both = await asyncio.gather(
            _served_after_a_standstill(("wait", "--name", "P/one"), "P/one-rx"),
            _served_after_a_standstill(listen, "P/one"),
        )
    assert [b"go on" in shown for shown in both] == [True, True]


async def test_an_unanswered_opening_is_named(capsys: pytest.CaptureFixture[str]) -> None:
    """The attempt ends by its own limit; a hub that is not there refuses at once instead."""
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        with _silent_hub() as (uri, _):
            agent = SynapseAgent("P/one-shot", uri=uri, machine_identity=False)
            await agent.connect(open_timeout=0.2)
    assert capsys.readouterr().out == (
        "[P/one-shot] Error: the hub did not answer the opening of the connection in time.\n"
    )
    assert describe_attempt_failure("P/one-shot", uri, agent, ready_timeout=0.2) == (
        f"[P/one-shot] The hub at {uri} {UNANSWERED} within 0.2s."
    )


async def test_a_cancelled_attempt_keeps_that_nothing_answered(absent_hub: str) -> None:
    """A registration ends its attempt before the command says why it failed."""
    said = []
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        with _silent_hub() as (silent, _):
            for uri, limit in ((silent, 0.2), (absent_hub, LIMIT)):
                agent = SynapseAgent("P/x", uri=uri, verbose=False, machine_identity=False)
                assert await register_owner(agent, limit) is None
                said.append(describe_attempt_failure("P/x", uri, agent, ready_timeout=limit))
    assert said == [
        f"[P/x] The hub at {silent} {UNANSWERED} within 0.2s.",
        f"[P/x] Could not reach hub at {absent_hub}.",
    ]


async def test_a_command_with_little_time_names_the_opening_that_goes_on() -> None:
    words = ("--name", "P/one-shot", "--target", "P/x", "--ready-timeout", "0.2", "hello")
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        with _silent_hub() as (uri, _):
            sending = await _command("send", "--uri", uri, *words)
            shown, _ = await sending.communicate()
    assert sending.returncode == 1
    assert shown.decode() == f"[P/one-shot] The hub at {uri} {UNANSWERED} within 0.2s.\n"


async def test_a_time_limit_of_the_callback_is_no_unanswered_opening(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def slow(_data: dict[str, Any]) -> None:
        raise TimeoutError("the callback took too long")

    async with asyncio.timeout(HANG_GUARD_SECONDS), running_hub() as (_, uri):
        agent = SynapseAgent("P/one-shot", slow, uri=uri, machine_identity=False)
        await agent.connect()
    assert "[P/one-shot] Connection lost: the callback took too long\n" in capsys.readouterr().out
    assert not agent.transport.opening_unanswered
