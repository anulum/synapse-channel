# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — journeys: a held seat that wakes its own pane, in one process
"""Real tmux, a real hub and a real ``synapse seat-hold --wake-session`` in the pane.

The agent is a small stand-in with Claude's idle prompt, so the waiter can
recognise an idle pane and deliver a wake into it. Two journeys run while the holder can
write no file, its log included, as on a full disk.
"""

from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator
from functools import partial
from pathlib import Path

import pytest

import synapse_channel
from _platform_caps import requires_linux
from full_disk import RefusedWrites, no_room_for_files
from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel.agent_tmux import start_session
from synapse_channel.agent_tmux_types import AgentTmuxConfig
from synapse_channel.seat_hold import marker_path
from synapse_channel.seat_restore import wait_for_marker
from synapse_channel.session_ledger_collect import children, descendants, read_procs
from synapse_channel.waiter_identity import pane_waiter_name

IDENTITY = "T/hold"
SESSION = "synapse-T_hold"
NONCE = "journey-0001"

_AGENT = """#!{python}
import pathlib, sys
received = pathlib.Path({received!r})
print("AGENT-OUTPUT")
print("Claude Code")
print()
print("\\u276f ", end="", flush=True)
for line in sys.stdin:
    with received.open("a", encoding="utf-8") as out:
        out.write(line)
    if line.strip() == "quit":
        raise SystemExit(5)
    print("\\u276f ", end="", flush=True)
"""


@pytest.fixture
def private_tmux(tmp_path: Path) -> Iterator[str]:
    """A tmux wrapper on a private socket with no user configuration."""
    if not sys.platform.startswith("linux") or shutil.which("tmux") is None:
        pytest.skip("the seat holder needs Linux and tmux")
    socket = f"synapse-test-{uuid.uuid4().hex[:10]}"
    wrapper = tmp_path / "tmux-private"
    wrapper.write_text(f'#!/bin/sh\nexec tmux -L {socket} -f /dev/null "$@"\n', encoding="utf-8")
    wrapper.chmod(0o755)
    try:
        yield str(wrapper)
    finally:
        subprocess.run(["tmux", "-L", socket, "kill-server"], capture_output=True, check=False)
        socket_dir = Path(os.environ.get("TMUX_TMPDIR", "/tmp")) / f"tmux-{os.getuid()}"
        (socket_dir / socket).unlink(missing_ok=True)


def _synapse(tmp_path: Path) -> str:
    """``synapse`` for the pane: the tested package, the tests' own data, state and runtime.

    A new tmux server keeps neither ``PYTHONPATH`` nor ``XDG_STATE_HOME`` of its caller.
    Without them the pane would run whichever copy is installed and write into the
    person's own session ledger.
    """
    wrapper = tmp_path / "synapse"
    data_home, state_home = (
        shlex.quote(os.environ[name]) for name in ("XDG_DATA_HOME", "XDG_STATE_HOME")
    )
    runtime = shlex.quote(str(tmp_path / "runtime"))
    package = shlex.quote(str(Path(synapse_channel.__file__).resolve().parent.parent))
    (tmp_path / "runtime").mkdir(mode=0o700, exist_ok=True)
    wrapper.write_text(
        f"#!/bin/sh\nexport XDG_DATA_HOME={data_home} XDG_RUNTIME_DIR={runtime}\n"
        f"export XDG_STATE_HOME={state_home} PYTHONPATH={package}\nexec {sys.executable} -c "
        "'from synapse_channel.cli import main; raise SystemExit(main())' \"$@\"\n",
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    return str(wrapper)


def _agent(tmp_path: Path) -> Path:
    path = tmp_path / "bin" / "claude"
    path.parent.mkdir()
    path.write_text(
        _AGENT.format(python=sys.executable, received=str(tmp_path / "received.txt")),
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


PANE = f"={SESSION}:"
"""The session's pane: an exact session name needs the trailing ``:`` in a pane target."""


def _capture(tmux: str) -> str:
    shown = subprocess.run([tmux, "capture-pane", "-p", "-t", PANE], capture_output=True, text=True)
    assert shown.returncode == 0, shown.stderr
    return shown.stdout


def _seat_processes(tmux: str) -> list[tuple[str, ...]]:
    """The argument vectors of every process under the private tmux server, and no other.

    Other tests on the host may run seat holders of their own; only this
    server's tree is this seat's.
    """
    server = int(
        subprocess.run(
            [tmux, "display", "-p", "#{pid}"], capture_output=True, text=True, check=True
        ).stdout
    )
    procs = read_procs()
    return [procs[pid].argv for pid in descendants(server, children(procs))]


WAITER_WORDS = ("synapse-wait", "seat-hold", "registered", "waiter", "connected", "traceback")
"""What the holder or its waiter would print. The wake prompt itself is typed into the
pane by design, so the word "Synapse" alone proves nothing."""


async def _until(check: Callable[[], bool], within: float = HANG_GUARD_SECONDS) -> None:
    deadline = time.monotonic() + within
    while not check():
        assert time.monotonic() < deadline, "the condition did not hold in time"
        await asyncio.sleep(0.1)


async def _start(tmp_path: Path, tmux: str, uri: str) -> None:
    synapse = _synapse(tmp_path)
    pane = [
        synapse,
        "seat-hold",
        "--identity",
        IDENTITY,
        "--nonce",
        NONCE,
        "--marker-dir",
        str(tmp_path / "markers"),
        "--uri",
        uri,
        "--wake-session",
        SESSION,
        "--tmux-bin",
        tmux,
        "--pane-probe-interval",
        "0.5",
        "--",
        str(_agent(tmp_path)),
    ]
    config = AgentTmuxConfig(
        identity=IDENTITY,
        session=SESSION,
        cwd=tmp_path,
        agent_command=tuple(pane),
        tmux_bin=tmux,
        synapse_bin=synapse,
        uri=uri,
        registry_dir=tmp_path / "starter",  # never the registry of the person's own seats
    )
    started = await asyncio.to_thread(start_session, config)
    assert started.started, started.detail
    marker = marker_path(tmp_path / "markers", IDENTITY, NONCE)
    assert await asyncio.to_thread(wait_for_marker, marker) == "ready"


async def test_a_held_seat_wakes_its_own_pane_in_one_process_and_keeps_it_quiet(
    private_tmux: str, tmp_path: Path
) -> None:
    received = tmp_path / "received.txt"
    async with running_hub() as (hub, uri):
        await _start(tmp_path, private_tmux, uri)
        try:
            await _until(lambda: pane_waiter_name(IDENTITY) in hub.online_agents())
            assert f"{IDENTITY}-seat" in hub.online_agents()
            # One Synapse process for the seat: no `agent-tmux wait`, no `synapse wait` child.
            # A shell tmux keeps between itself and the holder (fish does) names the holder
            # inside one word; the holder has "seat-hold" as an argument of its own.
            processes = _seat_processes(private_tmux)
            assert len([argv for argv in processes if "seat-hold" in argv]) == 1, processes
            assert not [argv for argv in processes if "wait" in argv], processes
            sender = await connect_agent("SENDER", uri)
            try:
                await sender.agent.chat("please wake", target=IDENTITY)
                await _until(
                    lambda: received.exists() and received.read_text(encoding="utf-8") != ""
                )
            finally:
                await close_agents(sender)
            screen = _capture(private_tmux)
            assert "AGENT-OUTPUT" in screen  # the agent's own output still reaches the pane
            assert not [word for word in WAITER_WORDS if word in screen.lower()], screen
            subprocess.run([private_tmux, "send-keys", "-t", PANE, "quit", "Enter"], check=True)
            await _until(
                lambda: (
                    subprocess.run(
                        [private_tmux, "has-session", "-t", f"={SESSION}"], capture_output=True
                    ).returncode
                    != 0
                )
            )
            await _until(
                lambda: (
                    not {f"{IDENTITY}-seat", pane_waiter_name(IDENTITY)} & set(hub.online_agents())
                )
            )
        finally:
            subprocess.run([private_tmux, "kill-session", "-t", f"={SESSION}"], capture_output=True)


async def test_a_waiter_that_stops_leaves_the_seat_running_and_says_why_off_screen(
    private_tmux: str, tmp_path: Path
) -> None:
    async with running_hub() as (hub, uri):
        await _start(tmp_path, private_tmux, uri)
        try:
            await _until(lambda: pane_waiter_name(IDENTITY) in hub.online_agents())
            # A binding that no longer matches is a lasting refusal: the loop returns.
            subprocess.run(
                [private_tmux, "set-environment", "-t", f"={SESSION}", "SYN_IDENTITY", "T/other"],
                check=True,
            )
            await _until(lambda: pane_waiter_name(IDENTITY) not in hub.online_agents())
            registry = tmp_path / "runtime" / "synapse-agent-tmux"
            await _until(
                lambda: any(
                    "waiter_stopped" in json.loads(path.read_text(encoding="utf-8"))
                    for path in registry.glob("*.json")
                )
            )
            log = (tmp_path / "markers" / "T_hold-holder.log").read_text(encoding="utf-8")
            assert "the pane waiter of T/hold stopped" in log
            assert f"{IDENTITY}-seat" in hub.online_agents()  # the seat is still held
            assert (
                subprocess.run(
                    [private_tmux, "has-session", "-t", f"={SESSION}"], capture_output=True
                ).returncode
                == 0
            )  # and its agent still runs
            assert "waiter" not in _capture(private_tmux).lower()
        finally:
            subprocess.run([private_tmux, "kill-session", "-t", f"={SESSION}"], capture_output=True)


# --- a holder that can write no file --------------------------------------------------


def _holder_pid(tmux: str) -> int:
    """Return the process that holds the seat under the private tmux server."""
    shown = subprocess.run(
        [tmux, "display", "-p", "#{pid}"], capture_output=True, text=True, check=True
    )
    procs = read_procs()
    (holder,) = [
        pid
        for pid in descendants(int(shown.stdout), children(procs))
        if "seat-hold" in procs[pid].argv
    ]
    return holder


def _registry_entry(tmp_path: Path) -> dict[str, object] | None:
    """Return the seat's registry entry on disk, or ``None`` before the first one."""
    path = tmp_path / "runtime" / "synapse-agent-tmux" / "T_hold.json"
    return dict(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else None


def _log_lines(tmp_path: Path) -> list[str]:
    """Return the lines of the holder's log that speak of the waiter or its registry."""
    log = (tmp_path / "markers" / "T_hold-holder.log").read_text(encoding="utf-8")
    return [line for line in log.splitlines() if "registry" in line or "waiter" in line]


KEPT = (
    "agent-tmux T/hold: the registry entry cannot be written for now "
    "and is kept in memory: [Errno 27] File too large"
)
WRITTEN = "agent-tmux T/hold: the registry entry is written again"


@requires_linux
async def test_a_full_disk_neither_ends_the_waiter_nor_loses_a_wake(
    private_tmux: str, tmp_path: Path
) -> None:
    """Both wakes are typed, and with room again the entry and two log lines appear."""
    received = tmp_path / "received.txt"

    def typed(wakes: int) -> bool:
        text = received.read_text(encoding="utf-8") if received.exists() else ""
        return len(text.splitlines()) == wakes

    async with running_hub() as (hub, uri):
        await _start(tmp_path, private_tmux, uri)
        try:
            await _until(lambda: pane_waiter_name(IDENTITY) in hub.online_agents())
            sender = await connect_agent("SENDER", uri)
            try:
                with no_room_for_files(_holder_pid(private_tmux)):
                    for expected in (1, 2):
                        await sender.agent.chat("please wake", target=IDENTITY)
                        await _until(partial(typed, expected))
                        await _until(lambda: pane_waiter_name(IDENTITY) in hub.online_agents())
                    assert _registry_entry(tmp_path) is None
                    assert _log_lines(tmp_path) == []  # the log lies on the same full disk
                await _until(lambda: _registry_entry(tmp_path) is not None)
            finally:
                await close_agents(sender)
            entry = _registry_entry(tmp_path)
            assert entry is not None and entry["last_wake_outcome"] == "consumed", entry
            assert entry["pending_wake"] is False and "waiter_stopped" not in entry
            await _until(lambda: _log_lines(tmp_path) == [KEPT, WRITTEN])
            assert not [word for word in WAITER_WORDS if word in _capture(private_tmux).lower()]
        finally:
            subprocess.run([private_tmux, "kill-session", "-t", f"={SESSION}"], capture_output=True)


@requires_linux
async def test_the_stop_of_a_waiter_is_recorded_once_the_disk_has_room(
    private_tmux: str, tmp_path: Path
) -> None:
    """A lasting refusal ends the waiter during the outage; its reason is written after it."""
    async with running_hub() as (hub, uri):
        await _start(tmp_path, private_tmux, uri)
        try:
            await _until(lambda: pane_waiter_name(IDENTITY) in hub.online_agents())
            with no_room_for_files(_holder_pid(private_tmux)):
                subprocess.run(
                    [private_tmux, "set-environment", "-t", f"={SESSION}"]
                    + ["SYN_IDENTITY", "T/other"],
                    check=True,
                )
                await _until(lambda: pane_waiter_name(IDENTITY) not in hub.online_agents())
                # The waiter leaves the hub before it writes down why.
                await _until(RefusedWrites(tmp_path / "runtime" / "synapse-agent-tmux").seen)
                assert _registry_entry(tmp_path) is None
            await _until(lambda: _registry_entry(tmp_path) is not None)
            entry = _registry_entry(tmp_path)
            assert entry is not None
            stopped = entry["waiter_stopped"]
            assert isinstance(stopped, dict) and stopped["reason"] == "the wait loop ended with 4"
            await _until(lambda: _log_lines(tmp_path)[-1:] == [WRITTEN])
            first, *rest = _log_lines(tmp_path)
            assert first.startswith("synapse seat-hold: the pane waiter of T/hold stopped: ")
            assert rest == [KEPT, WRITTEN]
            assert f"{IDENTITY}-seat" in hub.online_agents()
        finally:
            subprocess.run([private_tmux, "kill-session", "-t", f"={SESSION}"], capture_output=True)
