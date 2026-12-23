# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the messaging CLI commands (send/wait/listen)

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from pathlib import Path

import pytest
from websockets.asyncio.server import ServerConnection, serve

from _platform_caps import requires_proc
from cli_e2e_helpers import run_cli
from hang_guard import HANG_GUARD_SECONDS
from home_redirect import redirect_home
from hub_e2e_helpers import AgentHandle, close_agents, connect_agent, free_port, running_hub
from synapse_channel import cli_messaging, cli_messaging_wait
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.wake_capability import WAKE_PANE_BRIDGE, WAKE_PASSIVE
from synapse_channel.mailbox_cursor import load_cursor
from synapse_channel.owner_lease import load_lease


async def _wait_for_presence(observer: AgentHandle, name: str) -> None:
    await observer.recorder.wait_for(
        lambda message: message.get("type") == "presence_update" and message.get("agent") == name
    )


async def _send_chat(
    uri: str, sender: str, target: str, payload: str, *, priority: bool = False
) -> None:
    handle = await connect_agent(sender, uri)
    try:
        await handle.agent.chat(payload, target=target, priority=priority)
    finally:
        await close_agents(handle)


async def test_wait_returns_on_addressed_message(capsys: pytest.CaptureFixture[str]) -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        wait_task = asyncio.create_task(
            cli_messaging._wait(uri=uri, name="B-rx", for_name="B", timeout=HANG_GUARD_SECONDS)
        )
        try:
            await _wait_for_presence(observer, "B-rx")
            await _send_chat(uri, "A", "B", "wake up")
            code = await wait_task
        finally:
            await close_agents(observer)

    assert code == 0
    assert "A: wake up" in capsys.readouterr().out


async def test_wait_neutralises_terminal_controls(capsys: pytest.CaptureFixture[str]) -> None:
    payload = "wake\x1b]52;c;YQ==\x07\nspoof"
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        wait_task = asyncio.create_task(
            cli_messaging._wait(uri=uri, name="B-rx", for_name="B", timeout=HANG_GUARD_SECONDS)
        )
        try:
            await _wait_for_presence(observer, "B-rx")
            await _send_chat(uri, "A", "B", payload)
            code = await wait_task
        finally:
            await close_agents(observer)

    out = capsys.readouterr().out
    assert code == 0
    assert r"A: wake\x1b]52;c;YQ==\x07\nspoof" in out
    assert "\x1b" not in out
    assert "\x07" not in out


async def test_wait_reports_unreachable_hub(capsys: pytest.CaptureFixture[str]) -> None:
    code = await cli_messaging._wait(
        uri=f"ws://127.0.0.1:{free_port()}",
        name="B",
        for_name="B",
        timeout=HANG_GUARD_SECONDS,
        ready_timeout=0.1,
    )
    assert code == 1
    assert "Could not reach hub" in capsys.readouterr().out


async def test_wait_times_out_with_nothing() -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        code = await cli_messaging._wait(
            uri=uri,
            name="B-rx",
            for_name="B",
            timeout=0.05,
            poll_interval=0.01,
        )
    assert code == 2


def test_cmd_wait_dispatches_with_for_default(capsys: pytest.CaptureFixture[str]) -> None:
    ns = argparse.Namespace(
        uri=f"ws://127.0.0.1:{free_port()}",
        name="X",
        for_name=None,
        timeout=0.0,
        directed_only=False,
        wake_jitter=0.0,
        token=None,
        ready_timeout=0.1,
    )
    assert cli_messaging._cmd_wait(ns) == 1
    assert "[X-rx] Could not reach hub" in capsys.readouterr().out


def test_cmd_wait_reconnects_an_unbounded_wait_after_a_drop(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("SYN_TMUX_PROVIDER", raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    outcomes = iter((3, 1, 0))
    attempts: list[str] = []
    sleeps: list[float] = []

    async def wait_once(**kwargs: object) -> int:
        attempts.append(str(kwargs["name"]))
        return next(outcomes)

    async def sleep_once(delay: float) -> None:
        sleeps.append(delay)

    ns = argparse.Namespace(
        uri="ws://h",
        name="X",
        for_name=None,
        timeout=0.0,
        directed_only=True,
        wake_jitter=0.0,
        token=None,
        ready_timeout=0.1,
    )

    assert (
        cli_messaging._cmd_wait(
            ns,
            wait_runner=wait_once,
            sleep_runner=sleep_once,
            async_runner=lambda coro: asyncio.run(coro),
        )
        == 0
    )
    assert attempts == ["X-rx", "X-rx", "X-rx"]
    assert sleeps == [1.0, 1.0]


def test_cmd_wait_does_not_extend_a_finite_wait_after_a_drop(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("SYN_TMUX_PROVIDER", raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    attempts = 0

    async def dropped_once(**_kwargs: object) -> int:
        nonlocal attempts
        attempts += 1
        return 3

    async def unexpected_sleep(_delay: float) -> None:
        raise AssertionError("a finite wait must not reconnect")

    ns = argparse.Namespace(
        uri="ws://h",
        name="X",
        for_name=None,
        timeout=30.0,
        directed_only=True,
        wake_jitter=0.0,
        token=None,
        ready_timeout=0.1,
    )

    assert (
        cli_messaging._cmd_wait(
            ns,
            wait_runner=dropped_once,
            sleep_runner=unexpected_sleep,
            async_runner=lambda coro: asyncio.run(coro),
        )
        == 3
    )
    assert attempts == 1


def test_cmd_wait_defaults_to_passive_wake_capability(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # Isolation: an outer provider pane sets SYN_TMUX_PROVIDER=1; without
    # clearing it this test would early-yield and never call wait_runner.
    monkeypatch.delenv("SYN_TMUX_PROVIDER", raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    captured: dict[str, object] = {}

    async def wait_once(**kwargs: object) -> int:
        captured.update(kwargs)
        return 0

    ns = argparse.Namespace(
        uri="ws://h",
        name="X",
        for_name=None,
        timeout=0.0,
        directed_only=False,
        wake_jitter=0.0,
        token=None,
        ready_timeout=0.1,
    )

    assert (
        cli_messaging._cmd_wait(
            ns, wait_runner=wait_once, async_runner=lambda coro: asyncio.run(coro)
        )
        == 0
    )
    assert captured["wake_capability"] == WAKE_PASSIVE


def test_cmd_wait_pane_bridge_does_not_yield_to_own_provider_pidfile(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The agent-tmux wait child must not yield to its own provider pidfile.

    worker-session writes synapse-provider-tmux/<identity>.pid for agent-tmux,
    then agent-tmux runs ``synapse wait --wake-capability pane_bridge``. Yielding
    on that pidfile is a self-yield that returns rc=0 and drives a false-wake
    inject loop.
    """
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.delenv("SYN_TMUX_PROVIDER", raising=False)
    provider_dir = runtime / "synapse-provider-tmux"
    provider_dir.mkdir()
    (provider_dir / "user_terminal-1791396.pid").write_text(f"{os.getpid()}\n", encoding="utf-8")

    captured: dict[str, object] = {}

    async def wait_once(**kwargs: object) -> int:
        captured.update(kwargs)
        return 7

    ns = argparse.Namespace(
        uri="ws://h",
        name="user/terminal-1791396-rx",
        for_name="user/terminal-1791396",
        timeout=0.0,
        directed_only=True,
        wake_jitter=0.0,
        token=None,
        ready_timeout=0.1,
        wake_capability=WAKE_PANE_BRIDGE,
    )

    assert (
        cli_messaging._cmd_wait(
            ns, wait_runner=wait_once, async_runner=lambda coro: asyncio.run(coro)
        )
        == 7
    )
    assert captured["wake_capability"] == WAKE_PANE_BRIDGE
    assert "Yielding plain passive" not in capsys.readouterr().out


@requires_proc
def test_cmd_wait_passive_still_yields_when_provider_is_live(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Plain passive waiters still yield to a live pane-bridge provider."""
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.delenv("SYN_TMUX_PROVIDER", raising=False)
    provider_dir = runtime / "synapse-provider-tmux"
    provider_dir.mkdir()
    (provider_dir / "user_terminal-1791396.pid").write_text(f"{os.getpid()}\n", encoding="utf-8")

    calls: list[object] = []

    async def wait_once(**kwargs: object) -> int:
        calls.append(kwargs)
        return 1

    ns = argparse.Namespace(
        uri="ws://h",
        name="user/terminal-1791396-rx",
        for_name="user/terminal-1791396",
        timeout=0.0,
        directed_only=True,
        wake_jitter=0.0,
        token=None,
        ready_timeout=0.1,
        wake_capability=WAKE_PASSIVE,
    )

    assert (
        cli_messaging._cmd_wait(
            ns, wait_runner=wait_once, async_runner=lambda coro: asyncio.run(coro)
        )
        == 0
    )
    assert not calls
    assert "Yielding plain passive" in capsys.readouterr().out


def test_cmd_wait_refuses_legacy_project_scoped_terminal_waiter_before_provider_probe(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A legacy ``--for user`` terminal sidecar refuses before checking providers."""
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    provider_dir = runtime / "synapse-provider-tmux"
    provider_dir.mkdir()
    (provider_dir / "user_terminal-38253.pid").write_text(f"{os.getpid()}\n", encoding="utf-8")

    calls: list[object] = []

    async def wait_once(**kwargs: object) -> int:
        calls.append(kwargs)
        return 1

    ns = argparse.Namespace(
        uri="ws://h",
        name="user/terminal-38253-rx",
        for_name="user",
        timeout=0.0,
        directed_only=True,
        wake_jitter=0.0,
        token=None,
        ready_timeout=0.1,
    )

    assert (
        cli_messaging._cmd_wait(
            ns, wait_runner=wait_once, async_runner=lambda coro: asyncio.run(coro)
        )
        == 0
    )
    assert not calls
    out = capsys.readouterr().out
    assert "legacy broad project wait for user" in out
    assert "user/terminal-38253" in out


def test_cmd_wait_refuses_legacy_project_scoped_terminal_sidecar(
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Old shell functions cannot recreate a broad project wake loop."""
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    calls: list[object] = []

    async def wait_once(**kwargs: object) -> int:
        calls.append(kwargs)
        return 1

    ns = argparse.Namespace(
        uri="ws://h",
        name="user/terminal-15627-rx",
        for_name="user",
        timeout=0.0,
        directed_only=True,
        wake_jitter=0.0,
        token=None,
        ready_timeout=0.1,
    )

    assert (
        cli_messaging._cmd_wait(
            ns, wait_runner=wait_once, async_runner=lambda coro: asyncio.run(coro)
        )
        == 0
    )
    assert not calls
    out = capsys.readouterr().out
    assert "legacy broad project wait for user" in out
    assert "user/terminal-15627" in out


async def test_wait_wakes_on_a_held_role(capsys: pytest.CaptureFixture[str]) -> None:
    # A directed-only waiter armed for its instance name plus a role wakes on a
    # message addressed to the role — the fix for a role-addressed message being
    # silently dropped when it matched no instance name.
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        wait_task = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="proj-claude-rx",
                for_name="proj/claude",
                timeout=HANG_GUARD_SECONDS,
                directed_only=True,
                roles=("proj/coordinator",),
            )
        )
        try:
            await _wait_for_presence(observer, "proj-claude-rx")
            await _send_chat(uri, "peer", "proj/coordinator", "role ping")
            code = await wait_task
        finally:
            await close_agents(observer)

    assert code == 0
    assert "peer: role ping" in capsys.readouterr().out


async def test_wait_directed_only_ignores_a_role_it_does_not_hold() -> None:
    # A message to a role this waiter does NOT hold must not wake it (no wake storm).
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        wait_task = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="proj-claude-rx",
                for_name="proj/claude",
                timeout=0.2,
                poll_interval=0.01,
                directed_only=True,
                roles=("proj/git",),
            )
        )
        try:
            await _wait_for_presence(observer, "proj-claude-rx")
            await _send_chat(uri, "peer", "proj/coordinator", "not yours")
            code = await wait_task
        finally:
            await close_agents(observer)

    assert code == 2


def test_cmd_wait_dispatches_with_roles(capsys: pytest.CaptureFixture[str]) -> None:
    # Role flags are normalised (blanks dropped) and threaded through; an
    # unreachable hub still returns 1 but exercises the role-parsing path.
    ns = argparse.Namespace(
        uri=f"ws://127.0.0.1:{free_port()}",
        name="X",
        for_name=None,
        timeout=0.0,
        directed_only=True,
        role=["proj/coordinator", "  ", "proj/git"],
        wake_jitter=0.0,
        token=None,
        ready_timeout=0.1,
    )
    assert cli_messaging._cmd_wait(ns) == 1
    assert "Could not reach hub" in capsys.readouterr().out


async def test_wait_ignores_own_messages() -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        wait_task = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="B-rx",
                for_name="B",
                timeout=0.05,
                poll_interval=0.01,
            )
        )
        try:
            await _wait_for_presence(observer, "B-rx")
            await _send_chat(uri, "B", "all", "x")
            code = await wait_task
        finally:
            await close_agents(observer)

    assert code == 2


async def test_wait_directed_only_ignores_broadcast() -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        wait_task = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="B-rx",
                for_name="B",
                timeout=0.05,
                directed_only=True,
                poll_interval=0.01,
            )
        )
        try:
            await _wait_for_presence(observer, "B-rx")
            await _send_chat(uri, "A", "all", "broadcast")
            code = await wait_task
        finally:
            await close_agents(observer)

    assert code == 2  # a broadcast does not wake in directed-only mode


async def test_wait_directed_only_wakes_on_named(capsys: pytest.CaptureFixture[str]) -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        wait_task = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="B-rx",
                for_name="B",
                timeout=HANG_GUARD_SECONDS,
                directed_only=True,
            )
        )
        try:
            await _wait_for_presence(observer, "B-rx")
            await _send_chat(uri, "A", "B", "p")
            code = await wait_task
        finally:
            await close_agents(observer)

    assert code == 0
    assert "A: p" in capsys.readouterr().out


def test_cmd_wait_derives_rx_name_for_bare_identity(
    capsys: pytest.CaptureFixture[str],
) -> None:
    ns = argparse.Namespace(
        uri=f"ws://127.0.0.1:{free_port()}",
        name="CEO",
        for_name=None,
        timeout=0.0,
        directed_only=False,
        wake_jitter=0.0,
        token=None,
        ready_timeout=0.1,
    )
    assert cli_messaging._cmd_wait(ns) == 1
    assert "[CEO-rx] Could not reach hub" in capsys.readouterr().out


def test_cmd_wait_keeps_distinct_connect_name(capsys: pytest.CaptureFixture[str]) -> None:
    ns = argparse.Namespace(
        uri=f"ws://127.0.0.1:{free_port()}",
        name="CEO-rx",
        for_name="CEO",
        timeout=0.0,
        directed_only=False,
        wake_jitter=0.0,
        token=None,
        ready_timeout=0.1,
    )
    assert cli_messaging._cmd_wait(ns) == 1
    assert "[CEO-rx] Could not reach hub" in capsys.readouterr().out


async def test_wait_directed_only_wakes_on_ceo() -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        wait_task = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="B-rx",
                for_name="B",
                timeout=HANG_GUARD_SECONDS,
                directed_only=True,
            )
        )
        try:
            await _wait_for_presence(observer, "B-rx")
            await _send_chat(uri, "CEO", "all", "directive")
            code = await wait_task
        finally:
            await close_agents(observer)

    assert code == 0  # a CEO broadcast wakes even a directed-only waiter


async def test_wait_directed_only_wakes_on_priority_broadcast() -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        wait_task = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="B-rx",
                for_name="B",
                timeout=HANG_GUARD_SECONDS,
                directed_only=True,
            )
        )
        try:
            await _wait_for_presence(observer, "B-rx")
            await _send_chat(uri, "A", "all", "!", priority=True)
            code = await wait_task
        finally:
            await close_agents(observer)

    assert code == 0  # a priority broadcast wakes even a directed-only waiter


async def test_pane_bridge_ignores_global_priority_wakes_then_accepts_exact_target(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A live pane bridge spends a provider turn only for directed traffic."""
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        wait_task = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="B-pane-rx",
                for_name="B",
                timeout=HANG_GUARD_SECONDS,
                directed_only=True,
                poll_interval=0.01,
                wake_capability=WAKE_PANE_BRIDGE,
            )
        )
        try:
            await _wait_for_presence(observer, "B-pane-rx")
            await _send_chat(uri, "A", "all", "global priority", priority=True)
            await _send_chat(uri, "CEO", "all", "global directive")
            await asyncio.sleep(0.1)
            assert not wait_task.done(), "a global broadcast woke an interactive pane"
            await _send_chat(uri, "A", "B", "exact wake")
            code = await wait_task
        finally:
            await close_agents(observer)

    out = capsys.readouterr().out
    assert code == 0
    assert "A: exact wake" in out
    assert "global priority" not in out
    assert "global directive" not in out


async def test_pane_bridge_ignores_a_cross_project_glob_then_accepts_its_project_glob(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A glob that spans projects is an audience, so it never spends a pane's provider turn."""
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        wait_task = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="P/seat-rx",
                for_name="P/seat",
                timeout=HANG_GUARD_SECONDS,
                directed_only=True,
                poll_interval=0.01,
                wake_capability=WAKE_PANE_BRIDGE,
            )
        )
        try:
            await _wait_for_presence(observer, "P/seat-rx")
            await _send_chat(uri, "A", "*", "every pane", priority=True)
            await _send_chat(uri, "A", "*/*", "every seat")
            await asyncio.sleep(0.1)
            assert not wait_task.done(), "a cross-project glob woke an interactive pane"
            await _send_chat(uri, "A", "P/*", "project glob")
            code = await wait_task
        finally:
            await close_agents(observer)

    out = capsys.readouterr().out
    assert code == 0
    assert "A: project glob" in out
    assert "every pane" not in out
    assert "every seat" not in out


async def test_wait_exits_when_connection_drops() -> None:
    manager: AbstractAsyncContextManager[tuple[SynapseHub, str]] = running_hub(SynapseHub())
    _hub, uri = await manager.__aenter__()
    observer = await connect_agent("OBSERVER", uri)
    wait_task = asyncio.create_task(
        cli_messaging._wait(
            uri=uri,
            name="X-rx",
            for_name="X",
            timeout=0.0,
            poll_interval=0.01,
        )
    )
    await _wait_for_presence(observer, "X-rx")
    await close_agents(observer)
    await manager.__aexit__(None, None, None)
    code = await wait_task
    assert code == 3


async def test_wait_jitters_on_broadcast() -> None:
    calls: list[tuple[float, float]] = []

    def _rec(a: float, b: float) -> float:
        calls.append((a, b))
        return 0.0

    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        wait_task = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="B-rx",
                for_name="B",
                timeout=HANG_GUARD_SECONDS,
                directed_only=True,
                wake_jitter=5.0,
                jitter_func=_rec,
            )
        )
        try:
            await _wait_for_presence(observer, "B-rx")
            await _send_chat(uri, "CEO", "all", "go")
            code = await wait_task
        finally:
            await close_agents(observer)

    assert code == 0
    assert calls == [(0.0, 5.0)]  # jitter applied for the broadcast


async def test_wait_no_jitter_on_directed_wake() -> None:
    calls: list[tuple[float, float]] = []

    def _rec(a: float, b: float) -> float:
        calls.append((a, b))
        return 0.0

    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        wait_task = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="B-rx",
                for_name="B",
                timeout=HANG_GUARD_SECONDS,
                wake_jitter=5.0,
                jitter_func=_rec,
            )
        )
        try:
            await _wait_for_presence(observer, "B-rx")
            await _send_chat(uri, "A", "B", "hi")
            code = await wait_task
        finally:
            await close_agents(observer)

    assert code == 0
    assert calls == []  # no jitter for a directed message


async def test_superseded_wait_yields_instead_of_rearming(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A waiter displaced by a takeover exits with the yield verdict (4).

    This pins the waiter-fight defect: the displaced side used to report a
    generic drop (3), and its arm loop reconnected with a takeover of its own —
    two waiters for one identity then stole the name from each other until the
    hub quarantined it, while the loser burned reconnect attempts for days.
    """
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        first_wait = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="X-rx",
                for_name="X",
                timeout=0.0,
                poll_interval=0.01,
            )
        )
        try:
            await _wait_for_presence(observer, "X-rx")
            # a second waiter claims the same identity: hub evicts the first
            second_wait = asyncio.create_task(
                cli_messaging._wait(
                    uri=uri,
                    name="X-rx",
                    for_name="X",
                    timeout=0.0,
                    poll_interval=0.01,
                )
            )
            code = await asyncio.wait_for(first_wait, timeout=5.0)
            assert code == 4
            assert "superseded by a newer waiter; yielding" in capsys.readouterr().out
            # the new holder is still armed and still wakes
            await _send_chat(uri, "A", "X", "wake")
            assert await asyncio.wait_for(second_wait, timeout=HANG_GUARD_SECONDS) == 0
        finally:
            await close_agents(observer)


async def test_arm_disarms_after_a_takeover_displacement(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The arm loop ends on the yield verdict instead of fighting for the name."""
    from synapse_channel import cli_arm

    async def yield_now(**_kwargs: object) -> int:
        return 4

    code = await asyncio.wait_for(
        cli_arm._arm(
            uri="ws://unused",
            name="X-rx",
            for_name="X",
            reconnect_delay=0.0,
            wait_runner=yield_now,
        ),
        timeout=5.0,
    )
    assert code == cli_arm.NO_RESTART_EXIT_CODE
    assert code == 78
    assert "another connection holds this name; disarming" in capsys.readouterr().out


async def test_arm_stops_cleanly_when_identity_recovery_is_required(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A stale pin stops a permanent arm instead of feeding systemd restarts."""
    from synapse_channel import cli_arm

    async def identity_refused(**_kwargs: object) -> int:
        return 5

    code = await cli_arm._arm(
        uri="ws://unused",
        name="X-rx",
        for_name="X",
        reconnect_delay=0.0,
        wait_runner=identity_refused,
    )

    assert code == cli_arm.NO_RESTART_EXIT_CODE
    assert code == cli_arm.IDENTITY_RECOVERY_EXIT_CODE
    assert code == 78
    assert "identity recovery required; disarming without restart" in capsys.readouterr().out


@pytest.mark.parametrize("wait_seconds", ["5", "0"], ids=["finite", "unbounded"])
async def test_takeover_refused_at_handshake_yields(tmp_path: Path, wait_seconds: str) -> None:
    """A real wait exits on cooldown while the current holder still receives mail."""
    hub = SynapseHub(takeover_cooldown=60.0, identity_pin_path=tmp_path / "pins.json")
    subject = "X"
    name = f"{subject}-rx"
    async with running_hub(hub) as (_, uri), AsyncExitStack() as clients:
        first = await connect_agent(name, uri, wake_capability=WAKE_PASSIVE)
        clients.push_async_callback(close_agents, first)
        initial_socket = first.agent.connection
        assert initial_socket is not None

        current = await connect_agent(
            name, uri, takeover=True, wait_presence=False, wake_capability=WAKE_PASSIVE
        )
        clients.push_async_callback(close_agents, current)
        await asyncio.wait_for(initial_socket.wait_closed(), timeout=HANG_GUARD_SECONDS)
        assert initial_socket.close_code == 4010

        result = await asyncio.to_thread(
            run_cli,
            "wait",
            "--name",
            name,
            "--for",
            subject,
            "--timeout",
            wait_seconds,
            uri=uri,
            env=redirect_home({"SYNAPSE_TOKEN": ""}, tmp_path / "waiter-profile"),
        )
        assert result.returncode == 4, result.output
        assert "takeover refused during the cooldown window" in result.stdout
        assert "code 4014" in result.stdout
        assert cli_messaging_wait.REGISTERED_PREFIX not in result.stderr

        await _send_chat(uri, "SENDER", subject, "still held")
        await current.recorder.wait_for(
            lambda message: (
                message.get("type") == "chat"
                and message.get("target") == subject
                and message.get("payload") == "still held"
            )
        )


async def test_wait_mailbox_replays_a_gap_message_and_persists_the_cursor(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # A directed message to BOB lands while no BOB waiter is connected (the reconnect gap).
    # An explicit resume at zero replays it, wakes on it, and writes the advanced cursor.
    # A missing cursor file does not: it anchors at the tip and prints how to ask.
    store = EventStore(tmp_path / "events.db")
    cursor = tmp_path / "cursor"
    async with running_hub(SynapseHub(journal=store)) as (_hub, uri):
        await _send_chat(uri, "SENDER", "BOB", "gap-message")
        code = await cli_messaging._wait(
            uri=uri,
            name="BOB-rx",
            for_name="BOB",
            timeout=HANG_GUARD_SECONDS,
            directed_only=True,
            mailbox=True,
            mailbox_cursor_path=cursor,
            mailbox_since=0,
        )
    store.close()
    assert code == 0
    assert "gap-message" in capsys.readouterr().out
    assert load_cursor(cursor) > 0


async def test_wait_mailbox_resumes_from_the_persisted_cursor(tmp_path: Path) -> None:
    # After a first mailbox waiter consumes the gap from an explicit resume at zero and
    # persists its cursor, a second waiter seeded from that file is not replayed the same
    # message again. It times out with nothing new, which stops a re-arm wake storm.
    store = EventStore(tmp_path / "events.db")
    cursor = tmp_path / "cursor"
    async with running_hub(SynapseHub(journal=store)) as (_hub, uri):
        await _send_chat(uri, "SENDER", "BOB", "old-gap")
        first = await cli_messaging._wait(
            uri=uri,
            name="BOB-rx",
            for_name="BOB",
            timeout=HANG_GUARD_SECONDS,
            directed_only=True,
            mailbox=True,
            mailbox_cursor_path=cursor,
            mailbox_since=0,
        )
        assert first == 0
        assert load_cursor(cursor) > 0
        second = await cli_messaging._wait(
            uri=uri,
            name="BOB-rx",
            for_name="BOB",
            timeout=0.5,
            directed_only=True,
            mailbox=True,
            mailbox_cursor_path=cursor,
        )
    store.close()
    assert second == 2


async def test_wait_marks_an_era_old_replayed_directed_message_as_stale(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Required regression for the 2026-07-16 stale-mailbox incident:
    # a replayed era-old directed message must be withheld or unambiguously
    # marked stale — it must never present itself in the shape of a live wake.
    # A directive sent 90 days ago, read with an explicit resume at zero,
    # surfaces with the age marker.
    store = EventStore(tmp_path / "events.db")
    sent_at = time.time() - 90 * 86400
    store.append(
        EventKind.CHAT,
        {
            "type": "chat",
            "sender": "SENDER",
            "target": "BOB",
            "payload": "upgrade synapse to 0.27.0",
            "timestamp": sent_at,
        },
        ts=sent_at,
    )
    async with running_hub(SynapseHub(journal=store)) as (_hub, uri):
        code = await cli_messaging._wait(
            uri=uri,
            name="BOB-rx",
            for_name="BOB",
            timeout=HANG_GUARD_SECONDS,
            directed_only=True,
            mailbox=True,
            mailbox_cursor_path=tmp_path / "cursor",
            mailbox_since=0,
        )
    store.close()
    assert code == 0
    out = capsys.readouterr().out
    assert "[replayed 90d ago] SENDER: upgrade synapse to 0.27.0" in out


async def test_wait_surfaces_a_fresh_directed_message_without_a_marker(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The counterpart guarantee: a genuinely live wake is not decorated, so
    # the marker stays an unambiguous staleness signal.
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        wait_task = asyncio.create_task(
            cli_messaging._wait(uri=uri, name="BOB-rx", for_name="BOB", timeout=HANG_GUARD_SECONDS)
        )
        try:
            await _wait_for_presence(observer, "BOB-rx")
            await _send_chat(uri, "A", "BOB", "fresh directive")
            code = await wait_task
        finally:
            await close_agents(observer)
    assert code == 0
    out = capsys.readouterr().out
    assert "A: fresh directive" in out
    assert "[replayed" not in out


async def test_wait_persists_the_granted_lease_and_the_owner_re_arms_with_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The production waiter path opts into the hub ownership lease: the first
    # arm persists the granted token, a squatter without it is refused with the
    # yield verdict, and the owner's next arm re-takes the name from the file.
    lease_file = tmp_path / "waiter-lease"
    async with running_hub(SynapseHub(takeover_cooldown=0.0)) as (hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        first = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="B-rx",
                for_name="B",
                timeout=HANG_GUARD_SECONDS,
                poll_interval=0.01,
                owner_lease_path=lease_file,
            )
        )
        try:
            await _wait_for_presence(observer, "B-rx")
            loop = asyncio.get_event_loop()
            deadline = loop.time() + HANG_GUARD_SECONDS
            while loop.time() < deadline and not lease_file.exists():
                await asyncio.sleep(0.01)
            token = load_lease(lease_file)
            assert token, "the waiter did not persist the granted lease"
            await _send_chat(uri, "A", "B", "first-wake")
            assert await first == 0
        finally:
            await close_agents(observer)

        # A squatter with no token file yields with the ownership guidance —
        # even with the waiter's usual takeover flag.
        squatter = await cli_messaging._wait(
            uri=uri,
            name="B-rx",
            for_name="B",
            timeout=HANG_GUARD_SECONDS,
            poll_interval=0.01,
            owner_lease_path=tmp_path / "someone-else",
        )
        assert squatter == 4
        out = capsys.readouterr().out
        assert "ownership lease" in out

        # The owner's next process re-takes the name from the persisted token.
        observer = await connect_agent("OBSERVER", uri)
        second = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="B-rx",
                for_name="B",
                timeout=HANG_GUARD_SECONDS,
                poll_interval=0.01,
                owner_lease_path=lease_file,
            )
        )
        try:
            await _wait_for_presence(observer, "B-rx")
            await _send_chat(uri, "A", "B", "second-wake")
            assert await second == 0
        finally:
            await close_agents(observer)
        assert load_lease(lease_file) == token


async def test_wait_zero_config_machine_identity_pins_and_protects_the_waiter(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # The pip-install acceptance at the CLI level: the production waiter signs
    # with an auto-provisioned machine key, the hub pins the waiter name on
    # first use, a waiter from another machine yields with the identity
    # guidance, and the owner machine re-arms untouched.
    from synapse_channel.core.hub import SynapseHub as Hub
    from synapse_channel.machine_identity import machine_identity_agent_kwargs

    machine_a = machine_identity_agent_kwargs(base=tmp_path / "machine-a")
    machine_b = machine_identity_agent_kwargs(base=tmp_path / "machine-b")
    hub = Hub(identity_pin_path=tmp_path / "pins.json")
    async with running_hub(hub) as (_, uri):
        observer = await connect_agent("OBSERVER", uri)
        first = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="B-rx",
                for_name="B",
                timeout=HANG_GUARD_SECONDS,
                poll_interval=0.01,
                identity_key_path=machine_a.get("identity_key_path"),
                identity_key_id=str(machine_a.get("identity_key_id", "")),
            )
        )
        try:
            await _wait_for_presence(observer, "B-rx")
            assert hub.identity_pins.pinned("B-rx") is not None
            await _send_chat(uri, "A", "B", "first-wake")
            assert await first == 0
        finally:
            await close_agents(observer)

        squatter = await cli_messaging._wait(
            uri=uri,
            name="B-rx",
            for_name="B",
            timeout=HANG_GUARD_SECONDS,
            poll_interval=0.01,
            identity_key_path=machine_b.get("identity_key_path"),
            identity_key_id=str(machine_b.get("identity_key_id", "")),
        )
        assert squatter == 5
        assert "identity" in capsys.readouterr().out

        observer = await connect_agent("OBSERVER", uri)
        second = asyncio.create_task(
            cli_messaging._wait(
                uri=uri,
                name="B-rx",
                for_name="B",
                timeout=HANG_GUARD_SECONDS,
                poll_interval=0.01,
                identity_key_path=machine_a.get("identity_key_path"),
                identity_key_id=str(machine_a.get("identity_key_id", "")),
            )
        )
        try:
            await _wait_for_presence(observer, "B-rx")
            await _send_chat(uri, "A", "B", "second-wake")
            assert await second == 0
        finally:
            await close_agents(observer)


@asynccontextmanager
async def _refusing_peer(
    reason: str, *, after_welcome: bool = False
) -> AsyncIterator[tuple[str, list[bool]]]:
    """Record real waiter heartbeats and refuse registration at the requested phase."""
    takeovers: list[bool] = []

    async def refuse(socket: ServerConnection) -> None:
        """Close either on registration or on the first roster request."""
        registration = json.loads(await socket.recv())
        assert registration["type"] == MessageType.HEARTBEAT
        takeovers.append(registration.get("takeover", False))
        if after_welcome:
            await socket.send(json.dumps({"type": MessageType.WELCOME, "sender": "Hub"}))
            assert json.loads(await socket.recv())["type"] == MessageType.WHO_REQUEST
        await socket.close(4009, reason)

    async with serve(refuse, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        yield f"ws://127.0.0.1:{port}", takeovers


async def test_wait_without_takeover_never_displaces_a_live_holder(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A wait without takeover meets a live holder: it exits 6 and the holder stays armed.

    This is the restore fence's primitive. With the default takeover the second
    wait would evict the first, which would then yield with 4.
    """
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        holder = asyncio.create_task(
            cli_messaging._wait(uri=uri, name="X-rx", for_name="X", timeout=0.0, poll_interval=0.01)
        )
        try:
            await _wait_for_presence(observer, "X-rx")
            code = await asyncio.wait_for(
                cli_messaging._wait(
                    uri=uri,
                    name="X-rx",
                    for_name="X",
                    timeout=HANG_GUARD_SECONDS,
                    poll_interval=0.01,
                    takeover=False,
                ),
                timeout=10.0,
            )
            assert code == cli_messaging_wait.WAIT_NAME_LIVE_EXIT_CODE == 6
            assert not holder.done()
            await _send_chat(uri, "A", "X", "wake")
            assert await asyncio.wait_for(holder, timeout=HANG_GUARD_SECONDS) == 0
        finally:
            if not holder.done():
                holder.cancel()
            await asyncio.gather(holder, return_exceptions=True)
            await close_agents(observer)


async def test_wait_without_takeover_reports_a_conflict_before_readiness_as_live() -> None:
    """A conflict refused at the handshake is "live" (6) without takeover, "stop" (5) with it.

    The hub answers a takeover by superseding the holder or with close 4014, so a
    name conflict despite takeover means this hub will not hand the name over: the
    waiter stops instead of re-arming into the same refusal, as after the welcome.
    """
    async with _refusing_peer("name conflict") as (uri, takeovers):
        without = await cli_messaging._wait(
            uri=uri,
            name="X-rx",
            for_name="X",
            timeout=0.0,
            ready_timeout=HANG_GUARD_SECONDS / 30,
            takeover=False,
        )
        with_takeover = await cli_messaging._wait(
            uri=uri, name="X-rx", for_name="X", timeout=0.0, ready_timeout=HANG_GUARD_SECONDS / 30
        )
    assert without == 6
    assert with_takeover == 5
    assert takeovers == [False, True]


async def test_wait_without_takeover_never_reads_a_reserved_name_as_live() -> None:
    """A reserved name can never register, so it is not a live holder."""
    async with _refusing_peer("reserved identity") as (uri, _):
        code = await cli_messaging._wait(
            uri=uri,
            name="X-rx",
            for_name="X",
            timeout=0.0,
            ready_timeout=HANG_GUARD_SECONDS / 30,
            takeover=False,
        )
    assert code == 5


def test_a_conflict_after_the_welcome_is_live_only_without_takeover(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The hub judges a sender after its welcome; that conflict is "live" only without takeover."""
    agent = SynapseAgent("X-rx")
    agent.ready_event.set()
    agent.transport.record_close(4009, "name conflict")
    assert (
        cli_messaging_wait._closed_connection_code(agent, name="X-rx", uri="ws://h", takeover=False)
        == cli_messaging_wait.WAIT_NAME_LIVE_EXIT_CODE
    )
    assert cli_messaging_wait._closed_connection_code(agent, name="X-rx", uri="ws://h") == 5
    assert "X-rx" in capsys.readouterr().out


def test_cmd_wait_passes_no_takeover_only_when_asked(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``--no-takeover`` reaches the runner; without it the runner sees no ``takeover`` key."""
    monkeypatch.delenv("SYN_TMUX_PROVIDER", raising=False)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    seen: list[dict[str, object]] = []

    async def wait_once(**kwargs: object) -> int:
        seen.append(kwargs)
        return 0

    for no_takeover in (True, False):
        ns = argparse.Namespace(
            uri="ws://h",
            name="X",
            for_name=None,
            timeout=0.0,
            directed_only=False,
            wake_jitter=0.0,
            token=None,
            ready_timeout=0.1,
            no_takeover=no_takeover,
        )
        assert (
            cli_messaging._cmd_wait(
                ns, wait_runner=wait_once, async_runner=lambda coro: asyncio.run(coro)
            )
            == 0
        )
    assert seen[0]["takeover"] is False
    assert "takeover" not in seen[1]


async def test_a_wait_without_takeover_says_once_that_its_name_is_held(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The hub has accepted the name: one exact line on standard error, flushed."""
    async with running_hub(SynapseHub()) as (_hub, uri):
        code = await cli_messaging._wait(
            uri=uri, name="X-rx", for_name="X", timeout=0.3, poll_interval=0.01, takeover=False
        )
    captured = capsys.readouterr()
    assert code == 2  # it held the name, then timed out
    assert captured.err.splitlines().count(cli_messaging_wait.registered_line("X-rx")) == 1
    assert "registered" not in captured.out
    assert cli_messaging_wait.registered_line("X-rx") == "synapse-wait: registered X-rx"


async def test_a_wait_with_takeover_or_a_refused_name_writes_no_registered_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        assert (
            await cli_messaging._wait(
                uri=uri, name="Y-rx", for_name="Y", timeout=0.3, poll_interval=0.01
            )
            == 2
        )
        holder = await connect_agent("Z-rx", uri)
        try:
            code = await cli_messaging._wait(
                uri=uri,
                name="Z-rx",
                for_name="Z",
                timeout=HANG_GUARD_SECONDS,
                poll_interval=0.01,
                takeover=False,
            )
        finally:
            await close_agents(holder)
    assert code == cli_messaging_wait.WAIT_NAME_LIVE_EXIT_CODE
    assert cli_messaging_wait.REGISTERED_PREFIX not in capsys.readouterr().err


async def test_a_name_refused_after_the_welcome_is_never_reported_held(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Wait for the roster verdict before reporting a name as held."""
    async with _refusing_peer("name conflict", after_welcome=True) as (uri, takeovers):
        code = await cli_messaging._wait(
            uri=uri, name="X-rx", for_name="X", timeout=0.0, takeover=False
        )
    assert takeovers == [False]
    assert code == cli_messaging_wait.WAIT_NAME_LIVE_EXIT_CODE
    assert cli_messaging_wait.REGISTERED_PREFIX not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("code", "reason", "takeover", "exit_code"),
    [
        (4014, "takeover cooldown", True, 4),  # the hub protects a live holder: yield
        (4016, "name owned by another identity", True, 4),  # a lease refuses the name: yield
        (4013, "identity proof refused", True, 5),  # the key is refused: stop
        (4009, "name in use", False, 6),  # without takeover, a live holder: the name is live
        (4009, "name in use", True, 1),  # with takeover a conflict is no verdict on liveness
        (4009, "reserved identity", False, 5),
        (4009, "invalid identity", True, 5),
        (None, "", False, 1),  # no close at all: the hub cannot be reached
    ],
)
def test_each_refusal_before_readiness_has_its_own_exit_code(
    code: int | None, reason: str, takeover: bool, exit_code: int
) -> None:
    """Classify each close recorded on a real agent before it receives a welcome."""
    agent = SynapseAgent("X-rx", takeover=takeover)
    agent.transport.record_close(code, reason)
    assert cli_messaging_wait._handshake_refusal_code(agent, takeover=takeover) == exit_code
