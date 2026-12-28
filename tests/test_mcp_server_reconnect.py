# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — native MCP stdio backend recovery
"""Preserve a real MCP protocol session across private hub restarts."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import NoReturn

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from mcp_reconnect_helpers import stop_hub, wait_for_identity
from synapse_channel import cli as cli_module
from synapse_channel.core.hub import SynapseHub
from synapse_channel.mcp import stdio as stdio_module


async def test_stdio_recovers_twice_without_replaying_offline_sends(tmp_path: Path) -> None:
    """The same native stdio session reconnects; rejected sends stay rejected."""
    identity = "MCP-RECONNECT/stdio"
    hub = SynapseHub(hub_id="syn-reconnect-fixture")
    task = asyncio.create_task(hub.serve("127.0.0.1", 0))
    try:
        host, port = await hub.wait_until_serving(HANG_GUARD_SECONDS)
        home = tmp_path / "home"
        home.mkdir()
        environment = {
            key: value for key, value in os.environ.items() if key in {"PATH", "LANG", "LC_ALL"}
        }
        environment.update(
            HOME=str(home),
            XDG_CONFIG_HOME=str(home / "config"),
            XDG_DATA_HOME=str(home / "data"),
            XDG_STATE_HOME=str(home / "state"),
            XDG_CACHE_HOME=str(home / "cache"),
            SYNAPSE_AUTO_CONNECT="0",
            PYTHONPATH=str(Path(cli_module.__file__).resolve().parent.parent),
        )
        parameters = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "synapse_channel.cli",
                "mcp",
                "--uri",
                f"ws://{host}:{port}",
                "--name",
                identity,
                "--request-timeout",
                "0.2",
            ],
            env=environment,
            cwd=str(tmp_path),
        )
        with (tmp_path / "stdio.stderr").open("w") as errors:
            async with stdio_client(parameters, errlog=errors) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    await wait_for_identity(session, hub, identity)
                    await asyncio.sleep(1.1)
                    for incarnation in range(2):
                        await stop_hub(task)
                        # The MCP process remains alive while its backend is absent.
                        assert (await session.list_tools()).tools
                        await session.call_tool("synapse_status", {})
                        rejected = await session.call_tool(
                            "synapse_send",
                            {"target": "MCP-RECONNECT/receiver", "message": "must-not-replay"},
                        )
                        assert rejected.is_error
                        await asyncio.sleep(0.7)
                        hub = SynapseHub(hub_id="syn-reconnect-fixture")
                        task = asyncio.create_task(hub.serve(host, port))
                        await hub.wait_until_serving(HANG_GUARD_SECONDS)
                        sink = await connect_agent("MCP-RECONNECT/receiver", f"ws://{host}:{port}")
                        try:
                            await wait_for_identity(session, hub, identity)
                            message = f"after-reconnect-{incarnation}"
                            sent = await session.call_tool(
                                "synapse_send",
                                {"target": "MCP-RECONNECT/receiver", "message": message},
                            )
                            assert not sent.is_error

                            def matches_message(
                                event: dict[str, object], expected: str = message
                            ) -> bool:
                                return (
                                    event.get("type") == "chat" and event.get("payload") == expected
                                )

                            await sink.recorder.wait_for(matches_message)
                            payloads = [
                                event.get("payload")
                                for event in sink.recorder.messages
                                if event.get("type") == "chat"
                            ]
                            assert payloads == [message]
                        finally:
                            await close_agents(sink)
    finally:
        await stop_hub(task)


async def test_stdio_exits_when_its_configured_name_is_already_held(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    identity = "TEAM/mcp-held"
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    async with running_hub(SynapseHub()) as (_hub, uri):
        holder = await connect_agent(identity, uri)
        try:
            env = {
                "PATH": os.environ.get("PATH", ""),
                "PYTHONPATH": str(Path(cli_module.__file__).resolve().parent.parent),
                "XDG_CONFIG_HOME": str(tmp_path / "config"),
                "XDG_DATA_HOME": str(tmp_path / "data"),
                "XDG_STATE_HOME": str(tmp_path / "state"),
                "XDG_CACHE_HOME": str(tmp_path / "cache"),
                "SYNAPSE_AUTO_CONNECT": "0",
            }
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "synapse_channel.cli",
                "mcp",
                "--uri",
                uri,
                "--name",
                identity,
                "--ready-timeout",
                "1.0",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                cwd=tmp_path,
                env=env,
            )
            try:
                assert process.stderr is not None
                code = await asyncio.wait_for(process.wait(), timeout=HANG_GUARD_SECONDS)
                error = (await process.stderr.read()).decode()
                assert code == 78
                assert "name already online" in error
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
        finally:
            await close_agents(holder)


class _ExitRequested(Exception):
    """Raised by a fake process exit so a test can observe the requested status."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


class _UntilCancelledServer:
    """A stdio transport that stops on cancellation, like a client-closed MCP session."""

    async def run_stdio_async(self) -> None:
        await asyncio.Event().wait()


# How long the stuck-transport test waits for the bridge to end the process. The stuck
# transport ignores cancellation, so a timeout alone cannot end a run in which the bridge
# never does; the test also releases the transport after this bound.
_STUCK_TRANSPORT_BOUND = 10.0


class _StuckServer:
    """A stdio transport that ignores cancellation, like the SDK's blocked stdin reader."""

    def __init__(self) -> None:
        self.release = asyncio.Event()
        self.cancellations = 0

    async def run_stdio_async(self) -> None:
        while not self.release.is_set():
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                self.cancellations += 1


async def test_a_refused_name_stops_a_running_transport_and_returns_78(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An open hub welcomes before the name binds, so the refusal ends a started session."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    exits: list[int] = []

    def no_exit(code: int) -> NoReturn:
        exits.append(code)
        raise _ExitRequested(code)

    async with running_hub(SynapseHub()) as (_hub, uri):
        holder = await connect_agent("TEAM/held", uri)
        try:
            code = await asyncio.wait_for(
                stdio_module.serve_stdio(
                    uri=uri,
                    name="TEAM/held",
                    ready_timeout=2.0,
                    server_builder=lambda _bridge: _UntilCancelledServer(),
                    exit_process=no_exit,
                ),
                timeout=10.0,
            )
        finally:
            await close_agents(holder)

    assert code == 78
    assert exits == []
    assert "name already online" in capsys.readouterr().err


async def test_a_transport_that_ignores_cancellation_ends_the_process_with_78(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stdin reader that cannot be cancelled must not keep a refused bridge alive."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    server = _StuckServer()

    def end_process(code: int) -> NoReturn:
        server.release.set()
        raise _ExitRequested(code)

    # asyncio.wait_for waits for its cancelled task to finish, and this transport never
    # finishes on cancellation. Without the release after the bound, a bridge that fails
    # to end the process would hang the event loop instead of failing this test.
    watchdog = asyncio.get_running_loop().call_later(_STUCK_TRANSPORT_BOUND, server.release.set)
    try:
        async with running_hub(SynapseHub()) as (_hub, uri):
            holder = await connect_agent("TEAM/held", uri)
            try:
                with pytest.raises(_ExitRequested) as requested:
                    await asyncio.wait_for(
                        stdio_module.serve_stdio(
                            uri=uri,
                            name="TEAM/held",
                            ready_timeout=2.0,
                            server_builder=lambda _bridge: server,
                            transport_stop_timeout=0.05,
                            exit_process=end_process,
                        ),
                        timeout=_STUCK_TRANSPORT_BOUND,
                    )
            finally:
                await close_agents(holder)
    finally:
        watchdog.cancel()
        server.release.set()

    assert requested.value.code == 78
    assert server.cancellations >= 1
    assert "name already online" in capsys.readouterr().err


def test_exit_now_flushes_the_diagnostic_and_exits_with_the_status(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The default process exit flushes stderr first, then ends with the given status."""

    def fake_exit(code: int) -> NoReturn:
        raise _ExitRequested(code)

    monkeypatch.setattr(stdio_module, "_exit", fake_exit)
    print("[TEAM/held] refused", file=sys.stderr)
    with pytest.raises(_ExitRequested) as requested:
        stdio_module.exit_now(78)

    assert requested.value.code == 78
    assert "[TEAM/held] refused" in capsys.readouterr().err
