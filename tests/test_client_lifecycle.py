# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — real-hub tests for the async client lifecycle

from __future__ import annotations

import asyncio
import contextlib
import errno
import json
import signal
import subprocess
import sys
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlsplit

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosedError, InvalidStatus
from websockets.frames import Close

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, free_port, running_hub
from synapse_channel.client.agent import (
    DEFAULT_HUB_URI,
    HUB_URI_ENV_VAR,
    MINIMUM_HEARTBEAT_INTERVAL,
    SynapseAgent,
    default_hub_uri,
)
from synapse_channel.client.agent_lifecycle import _received_close


@contextlib.asynccontextmanager
async def _forward_hub(uri: str) -> AsyncIterator[str]:
    """Forward bytes to a real hub while preserving the tunnel's Host authority."""
    port = urlsplit(uri).port
    assert port is not None
    connections: list[asyncio.Task[None]] = []

    async def copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while block := await reader.read(65536):
            writer.write(block)
            await writer.drain()
        writer.write_eof()

    async def relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        upstream_reader, upstream_writer = await asyncio.open_connection("localhost", port)
        try:
            await asyncio.gather(copy(reader, upstream_writer), copy(upstream_reader, writer))
        finally:
            upstream_writer.close()
            writer.close()
            await asyncio.gather(upstream_writer.wait_closed(), writer.wait_closed())

    def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        connections.append(asyncio.create_task(relay(reader, writer)))

    server = await asyncio.start_server(accept, "127.0.0.1", 0)
    try:
        yield f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
    finally:
        server.close()
        await server.wait_closed()
        await asyncio.wait_for(asyncio.gather(*connections), timeout=HANG_GUARD_SECONDS)


@pytest.mark.parametrize("verbose", [False, True])
async def test_rejected_tunnel_handshake_cleans_up_and_allows_retry(
    verbose: bool, capsys: pytest.CaptureFixture[str]
) -> None:
    async with running_hub() as (_, uri), _forward_hub(uri) as tunnel_uri:
        with pytest.raises(InvalidStatus) as refusal:
            async with connect(tunnel_uri):
                pytest.fail("the hub admitted an untrusted tunnel authority")
        assert refusal.value.response.status_code == 403
        agent = SynapseAgent("handshake-retry", uri=tunnel_uri, verbose=verbose)
        await asyncio.wait_for(agent.connect(), timeout=HANG_GUARD_SECONDS)
        assert agent.connection is None
        assert not agent.running
        assert not agent.ready_event.is_set()
        assert not agent.delivery_ready_event.is_set()
        assert agent.delivery_incarnation == ""
        output = capsys.readouterr()
        assert output.err == ""
        assert ("WebSocket handshake failed" in output.out) is verbose
        assert "origin/host not allowed" not in output.out

        agent.transport.uri = uri
        task = asyncio.create_task(agent.connect())
        try:
            assert await agent.wait_until_ready(timeout=HANG_GUARD_SECONDS)
            peer = await connect_agent("handshake-peer", uri, wait_presence=False)
            try:
                await agent.chat("after refused upgrade", target="handshake-peer")
                message = await peer.recorder.wait_for(
                    lambda message: message.get("payload") == "after refused upgrade"
                )
                assert message["sender"] == "handshake-retry"
            finally:
                await close_agents(peer)
        finally:
            agent.running = False
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


@pytest.mark.parametrize("command", ["health", "who"])
async def test_public_cli_rejected_tunnel_exits_one_without_traceback(command: str) -> None:
    async with running_hub() as (_, uri), _forward_hub(uri) as tunnel_uri:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            "from synapse_channel.cli import main; raise SystemExit(main())",
            command,
            "--uri",
            tunnel_uri,
            "--name",
            "handshake-cli",
            "--ready-timeout",
            "0.1",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=HANG_GUARD_SECONDS
            )
            assert process.returncode == 1
            assert stderr == b""
            assert b"Traceback" not in stdout
            if command == "health":
                assert stdout == b""
            else:
                assert b"Could not reach hub" in stdout
        finally:
            if process.returncode is None:
                process.kill()
                await process.communicate()


def test_defaults_and_heartbeat_clamp() -> None:
    agent = SynapseAgent("A")
    assert agent.uri == DEFAULT_HUB_URI
    assert agent.heartbeat_interval == 20.0
    agent_fast = SynapseAgent("B", heartbeat_interval=1.0)
    assert agent_fast.heartbeat_interval == MINIMUM_HEARTBEAT_INTERVAL


def test_default_hub_uri_falls_back_to_loopback_without_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # With SYNAPSE_URI unset the default resolves to the literal loopback constant.
    monkeypatch.delenv(HUB_URI_ENV_VAR, raising=False)
    assert default_hub_uri() == DEFAULT_HUB_URI


def test_default_hub_uri_honours_the_environment_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A set SYNAPSE_URI redirects the whole CLI to a non-default hub.
    monkeypatch.setenv(HUB_URI_ENV_VAR, "ws://coordinator.internal:9931")
    assert default_hub_uri() == "ws://coordinator.internal:9931"


def test_default_hub_uri_trims_and_ignores_a_blank_override(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Whitespace-only is treated as unset, so a stray blank never yields "".
    monkeypatch.setenv(HUB_URI_ENV_VAR, "   ")
    assert default_hub_uri() == DEFAULT_HUB_URI
    monkeypatch.setenv(HUB_URI_ENV_VAR, "  ws://trimmed:8000  ")
    assert default_hub_uri() == "ws://trimmed:8000"


def test_default_hub_uri_leaves_the_literal_constant_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The override is a client-connection default only; the bind-port constant
    # stays the fixed loopback literal so it can still describe where a hub binds.
    monkeypatch.setenv(HUB_URI_ENV_VAR, "ws://elsewhere:1")
    assert DEFAULT_HUB_URI == "ws://localhost:8876"


def test_agent_starts_with_no_recorded_close() -> None:
    agent = SynapseAgent("A")
    assert agent.last_close_code is None
    assert agent.last_close_reason == ""


def test_received_close_reads_the_hub_close_frame() -> None:
    exc = ConnectionClosedError(Close(4013, "hub at capacity"), None)

    assert _received_close(exc) == (4013, "hub at capacity")


def test_received_close_is_empty_when_this_side_closed() -> None:
    # No received Close frame (rcvd is None) means there is no hub-supplied code.
    exc = ConnectionClosedError(None, Close(1000, "bye"))

    assert _received_close(exc) == (None, "")


def test_ping_keepalive_defaults() -> None:
    agent = SynapseAgent("A")
    assert agent.ping_interval == 20.0
    assert agent.ping_timeout == 20.0


async def test_connect_accepts_custom_ping_keepalive_on_real_hub() -> None:
    async with running_hub() as (_, uri):
        handle = await connect_agent(
            "A",
            uri,
            wait_presence=False,
            takeover=False,
        )
        try:
            agent = SynapseAgent(
                "B",
                uri=uri,
                ping_interval=7.0,
                ping_timeout=9.0,
                verbose=False,
            )
            task = asyncio.create_task(agent.connect())
            try:
                assert await agent.wait_until_ready(timeout=HANG_GUARD_SECONDS) is True
                assert agent.ping_interval == 7.0
                assert agent.ping_timeout == 9.0
            finally:
                agent.running = False
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        finally:
            await close_agents(handle)


async def test_connect_registers_dispatches_and_filters_echo() -> None:
    received: list[dict[str, Any]] = []

    async def callback(data: dict[str, Any]) -> None:
        received.append(data)

    async with running_hub() as (_, uri):
        agent_a = SynapseAgent("A", callback, uri=uri, heartbeat_interval=60.0, verbose=True)
        task_a = asyncio.create_task(agent_a.connect())
        try:
            assert await agent_a.wait_until_ready(timeout=HANG_GUARD_SECONDS) is True
            handle_b = await connect_agent("B", uri, wait_presence=False)
            try:
                await agent_a.chat("mine", target="all")
                await handle_b.agent.chat("hi", target="A")
                for _ in range(50):
                    chat_payloads = [
                        message.get("payload")
                        for message in received
                        if message.get("type") == "chat"
                    ]
                    if "hi" in chat_payloads:
                        break
                    await asyncio.sleep(0.01)
                assert agent_a.hub_id != "unknown"
                assert agent_a.ready_event.is_set()
                assert "hi" in chat_payloads
                assert "mine" not in chat_payloads
            finally:
                await close_agents(handle_b)
        finally:
            agent_a.running = False
            task_a.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task_a


async def test_dispatch_rejects_malformed_json_without_callback(
    capsys: pytest.CaptureFixture[str],
) -> None:
    received: list[dict[str, Any]] = []

    async def callback(data: dict[str, Any]) -> None:
        received.append(data)

    agent = SynapseAgent("A", callback, verbose=True)
    await agent._dispatch("this-is-not-json")

    assert received == []
    assert "malformed JSON" in capsys.readouterr().out


async def test_connect_without_callback_still_processes_welcome() -> None:
    async with running_hub() as (_, uri):
        agent = SynapseAgent("A", None, uri=uri, heartbeat_interval=60.0, verbose=False)
        task = asyncio.create_task(agent.connect())
        try:
            assert await agent.wait_until_ready(timeout=HANG_GUARD_SECONDS) is True
            assert agent.hub_id != "unknown"
        finally:
            agent.running = False
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task


async def test_quiet_dispatch_skips_lifecycle_prints(capsys: pytest.CaptureFixture[str]) -> None:
    agent = SynapseAgent("A", verbose=False)
    await agent._dispatch(json.dumps({"type": "welcome", "hub_id": "h"}))
    await agent._dispatch("not-json")

    out = capsys.readouterr().out
    assert "connected to Synapse" not in out
    assert "malformed JSON" not in out
    assert agent.hub_id == "h"


async def test_welcome_captures_the_hub_protocol_version() -> None:
    agent = SynapseAgent("A", verbose=False)
    assert agent.hub_protocol_version is None  # unset before any welcome

    await agent._dispatch(json.dumps({"type": "welcome", "hub_id": "h", "protocol_version": 1}))

    assert agent.hub_protocol_version == 1


async def test_welcome_without_a_protocol_version_leaves_it_none() -> None:
    # An older hub omits the field; the client records None, never a spurious version.
    agent = SynapseAgent("A", verbose=False)

    await agent._dispatch(json.dumps({"type": "welcome", "hub_id": "h"}))

    assert agent.hub_protocol_version is None


async def test_connect_stops_when_running_cleared_by_callback() -> None:
    seen: list[dict[str, Any]] = []

    async def callback(data: dict[str, Any]) -> None:
        seen.append(data)
        if data.get("type") == "chat":
            agent.running = False

    async with running_hub() as (_, uri):
        agent = SynapseAgent("A", callback, uri=uri, heartbeat_interval=60.0, verbose=False)
        task = asyncio.create_task(agent.connect())
        try:
            assert await agent.wait_until_ready(timeout=HANG_GUARD_SECONDS) is True
            handle_b = await connect_agent("B", uri, wait_presence=False)
            try:
                await handle_b.agent.chat("1", target="A")
                await handle_b.agent.chat("2", target="A")
                for _ in range(50):
                    if not agent.running:
                        break
                    await asyncio.sleep(0.01)
            finally:
                await close_agents(handle_b)
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    assert any(message.get("payload") == "1" for message in seen)


async def test_connect_handles_connection_refused(capsys: pytest.CaptureFixture[str]) -> None:
    agent = SynapseAgent("A", uri=f"ws://localhost:{free_port()}", verbose=True)
    await agent.connect()
    assert "could not connect" in capsys.readouterr().out


async def test_connect_refused_quiet(capsys: pytest.CaptureFixture[str]) -> None:
    agent = SynapseAgent("A", uri=f"ws://localhost:{free_port()}", verbose=False)
    await agent.connect()
    assert capsys.readouterr().out == ""


async def test_connect_names_a_bare_oserror_refusal(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # asyncio surfaces a refusal as a bare OSError (its "Multiple exceptions"
    # wrapper) whose message — not its type — carries the ECONNREFUSED errno, so
    # it skips the ConnectionRefusedError clause. The `(errno, strerror)` form is
    # avoided on purpose: Python auto-promotes it to ConnectionRefusedError, which
    # would test the wrong branch. The verbose path must still name this one.
    from synapse_channel.client import agent_lifecycle

    def refuse(*_args: object, **_kwargs: object) -> object:
        raise OSError(
            f"Multiple exceptions: Connect call failed [Errno {errno.ECONNREFUSED}] 127.0.0.1:1"
        )

    monkeypatch.setattr(agent_lifecycle, "connect", refuse)
    agent = SynapseAgent("A", uri="ws://localhost:1", verbose=True)
    await agent.connect()
    assert "could not connect" in capsys.readouterr().out


# --- refused-connection classification and verbose failure paths ---------------


def test_is_connection_refused_matches_each_refusal_shape() -> None:
    from synapse_channel.client.agent_lifecycle import _is_connection_refused

    assert _is_connection_refused(ConnectionRefusedError()) is True
    assert _is_connection_refused(OSError(errno.ECONNREFUSED, "refused")) is True
    multi = OSError(
        f"Multiple exceptions: Connect call failed [Errno {errno.ECONNREFUSED}] 127.0.0.1"
    )
    assert _is_connection_refused(multi) is True
    assert _is_connection_refused(OSError(errno.EHOSTUNREACH, "unreachable")) is False
    assert _is_connection_refused(OSError("Connect call failed, plain text")) is False


async def test_verbose_agent_reports_a_refused_connection(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A verbose agent prints the is-the-hub-running hint on a dead port."""
    agent = SynapseAgent("LONELY", _noop_handler, uri=f"ws://127.0.0.1:{free_port()}", verbose=True)
    await agent.connect()
    out = capsys.readouterr().out
    assert "could not connect. Is the hub running?" in out


async def test_verbose_agent_reports_a_non_refusal_os_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An OSError that is not a refusal prints the connection-lost line."""

    def unreachable(*_args: object, **_kwargs: object) -> object:
        raise OSError(errno.EHOSTUNREACH, "No route to host")

    monkeypatch.setattr("synapse_channel.client.agent_lifecycle.connect", unreachable)
    agent = SynapseAgent("LONELY", _noop_handler, uri="ws://10.255.255.1:9", verbose=True)
    await agent.connect()
    assert "Connection lost:" in capsys.readouterr().out


async def test_verbose_agent_reports_a_closed_connection(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A ConnectionClosedError records the close code and prints the loss."""

    def closed(*_args: object, **_kwargs: object) -> object:
        raise ConnectionClosedError(Close(4008, "policy"), None)

    monkeypatch.setattr("synapse_channel.client.agent_lifecycle.connect", closed)
    agent = SynapseAgent("LONELY", _noop_handler, uri="ws://unused", verbose=True)
    await agent.connect()
    assert agent.last_close_code == 4008
    assert agent.last_close_reason == "policy"
    assert "Connection lost:" in capsys.readouterr().out


async def _interrupt_registered_client(*, verbose: bool) -> str:
    """Interrupt a separate SDK script once the real hub announces its registration."""
    async with running_hub() as (_, uri):
        result = await asyncio.to_thread(
            subprocess.run,
            [sys.executable, __file__, uri, "verbose" if verbose else "quiet"],
            capture_output=True,
            text=True,
            timeout=HANG_GUARD_SECONDS,
            check=True,
        )
    assert result.stderr.splitlines().count("registered") == 1
    return result.stdout


async def test_start_reports_a_keyboard_interrupt() -> None:
    """A registered SDK script reports Ctrl-C and exits successfully."""
    assert "[SCRIPT] Shutting down." in await _interrupt_registered_client(verbose=True)


async def _noop_handler(_data: object) -> None:
    return None


def test_is_connection_refused_reads_a_manually_set_errno() -> None:
    """A bare OSError with the refusal errno set after construction still counts.

    Constructing ``OSError(ECONNREFUSED, …)`` promotes to ConnectionRefusedError,
    so the errno attribute branch is reachable only through an instance whose
    errno was assigned separately (as wrapped transport errors do).
    """
    from synapse_channel.client.agent_lifecycle import _is_connection_refused

    exc = OSError("wrapped transport failure")
    exc.errno = errno.ECONNREFUSED
    assert _is_connection_refused(exc) is True


async def test_quiet_agent_swallows_a_non_refusal_os_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """verbose=False silences the connection-lost line for a non-refusal OSError."""

    def unreachable(*_args: object, **_kwargs: object) -> object:
        raise OSError(errno.EHOSTUNREACH, "No route to host")

    monkeypatch.setattr("synapse_channel.client.agent_lifecycle.connect", unreachable)
    agent = SynapseAgent("LONELY", _noop_handler, uri="ws://10.255.255.1:9", verbose=False)
    await agent.connect()
    assert capsys.readouterr().out == ""


async def test_quiet_agent_swallows_a_refusal_shaped_os_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """verbose=False silences the is-the-hub-running hint for a refusal-shaped OSError.

    The refusal arrives as a bare OSError whose message (not its type) carries
    ECONNREFUSED — asyncio's "Multiple exceptions" wrapper — so it is classified as
    a refusal inside the ``OSError`` clause rather than the ``ConnectionRefusedError``
    one. A quiet agent must still print nothing on that classified-refusal path.
    """
    from synapse_channel.client import agent_lifecycle

    def refuse(*_args: object, **_kwargs: object) -> object:
        raise OSError(
            f"Multiple exceptions: Connect call failed [Errno {errno.ECONNREFUSED}] 127.0.0.1:1"
        )

    monkeypatch.setattr(agent_lifecycle, "connect", refuse)
    agent = SynapseAgent("LONELY", _noop_handler, uri="ws://localhost:1", verbose=False)
    await agent.connect()
    assert capsys.readouterr().out == ""


async def test_start_quiet_keyboard_interrupt() -> None:
    """A quiet SDK script handles Ctrl-C without printing to stdout."""
    assert await _interrupt_registered_client(verbose=False) == ""


async def _connect_until_ready(agent: SynapseAgent) -> asyncio.Task[None]:
    session = asyncio.create_task(agent.connect())
    assert await agent.wait_until_ready(HANG_GUARD_SECONDS), (
        "the hub did not welcome the agent in time"
    )
    return session


async def _close_and_join(agent: SynapseAgent, session: asyncio.Task[None]) -> None:
    if agent.connection is not None:
        await agent.connection.close()
    await asyncio.wait_for(session, HANG_GUARD_SECONDS)


async def test_reconnecting_the_same_agent_clears_readiness_and_rearms_the_loop() -> None:
    """Disconnected is not ready; a later connect() on the same agent is a fresh session."""
    async with running_hub() as (_, uri):
        agent = SynapseAgent("lifecycle/reconnect", uri=uri, verbose=False, machine_identity=False)
        first = await _connect_until_ready(agent)
        assert agent.running is True and agent.connection is not None
        first_heartbeat = agent.transport._heartbeat_task
        assert first_heartbeat is not None and not first_heartbeat.done()

        await _close_and_join(agent, first)
        assert agent.connection is None and agent.running is False
        assert await agent.wait_until_ready(0.1) is False, (
            "a disconnected agent must not read ready"
        )
        assert first_heartbeat.done(), (
            "the attempt's heartbeat task is awaited before connect() returns"
        )

        second = await _connect_until_ready(agent)
        assert agent.running is True and agent.connection is not None
        assert agent.hub_id == "syn-test"
        second_heartbeat = agent.transport._heartbeat_task
        assert second_heartbeat is not None and second_heartbeat is not first_heartbeat
        assert not second_heartbeat.done()
        await _close_and_join(agent, second)
        assert second_heartbeat.done() and agent.running is False
        assert await agent.wait_until_ready(0.1) is False


async def test_overlapping_connect_is_refused_while_a_session_is_live() -> None:
    async with running_hub() as (_, uri):
        agent = SynapseAgent("lifecycle/overlap", uri=uri, verbose=False, machine_identity=False)
        session = await _connect_until_ready(agent)
        try:
            with pytest.raises(RuntimeError, match="already active"):
                await agent.connect()
            assert agent.running is True and agent.connection is not None
            assert await agent.wait_until_ready(0.1) is True, (
                "the refusal must not disturb the session"
            )
        finally:
            await _close_and_join(agent, session)


async def test_a_refused_attempt_leaves_the_agent_reusable_for_a_live_hub() -> None:
    port = free_port()
    agent = SynapseAgent(
        "lifecycle/retry", uri=f"ws://127.0.0.1:{port}", verbose=False, machine_identity=False
    )
    await asyncio.wait_for(agent.connect(), HANG_GUARD_SECONDS)
    assert agent.running is False and agent.connection is None
    assert await agent.wait_until_ready(0.1) is False
    async with running_hub() as (_, uri):
        agent.transport.uri = uri
        session = await _connect_until_ready(agent)
        assert agent.running is True
        await _close_and_join(agent, session)


async def test_each_attempt_resets_the_previous_close_diagnostics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent = SynapseAgent("lifecycle/diagnostics", verbose=False, machine_identity=False)
    original = agent.connect

    def closed(*_args: object, **_kwargs: object) -> object:
        raise ConnectionClosedError(Close(4008, "policy"), None)

    monkeypatch.setattr("synapse_channel.client.agent_lifecycle.connect", closed)
    await original()
    assert (agent.last_close_code, agent.last_close_reason) == (4008, "policy")
    monkeypatch.undo()
    async with running_hub() as (_, uri):
        agent.transport.uri = uri
        session = await _connect_until_ready(agent)
        assert (agent.last_close_code, agent.last_close_reason) == (None, "")
        await _close_and_join(agent, session)
    assert (agent.last_close_code, agent.last_close_reason) == (None, "")


async def test_mailbox_cursor_and_owner_lease_survive_a_reconnect() -> None:
    async with running_hub() as (_, uri):
        agent = SynapseAgent(
            "lifecycle/cursor",
            uri=uri,
            verbose=False,
            machine_identity=False,
            mailbox=True,
            mailbox_since_seq=7,
            owner_lease="persisted-lease-token",
        )
        first = await _connect_until_ready(agent)
        await _close_and_join(agent, first)
        second = await _connect_until_ready(agent)
        assert agent.mailbox_cursor == 7
        assert agent.owner_lease == "persisted-lease-token"
        await _close_and_join(agent, second)


async def _interrupt_when_registered(message: dict[str, object]) -> None:
    """Deliver Ctrl-C to the child once it receives its own presence from the hub."""
    if message.get("type") == "presence_update" and message.get("agent") == "SCRIPT":
        print("registered", file=sys.stderr, flush=True)
        signal.raise_signal(signal.SIGINT)


if __name__ == "__main__":
    SynapseAgent(
        "SCRIPT", _interrupt_when_registered, uri=sys.argv[1], verbose=sys.argv[2] == "verbose"
    ).start()
