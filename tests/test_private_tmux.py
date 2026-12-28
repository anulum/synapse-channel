# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a killed test run leaves no tmux server for long
"""Prove that a later run ends the server of a killed one, and no other."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from _platform_caps import requires_linux_tmux, requires_posix_process_launch
from hang_guard import HANG_GUARD_SECONDS, read_until
from private_tmux import HELD, PREFIX, end_servers_of_dead_runs, private_tmux_directory

pytestmark = requires_posix_process_launch

RUN = """
import os, subprocess, sys
from pathlib import Path
from private_tmux import private_tmux_directory
with private_tmux_directory(Path(sys.argv[1])) as directory:
    if sys.argv[2]:
        for server in ("default", "named"):
            subprocess.run(
                [sys.argv[2], "-L", server, "new-session", "-d", "-s", "left", "sleep 600"],
                check=True, env={**os.environ, "TMUX_TMPDIR": str(directory)})
    print(directory, flush=True)
    sys.stdin.read()
"""


@pytest.fixture
def parent() -> Iterator[Path]:
    """A directory short enough for a socket path, separate from the one real runs use."""
    with tempfile.TemporaryDirectory(prefix="syn-swp-", dir="/tmp") as name:
        yield Path(name)


def _run(parent: Path, tmux: str | None) -> tuple[subprocess.Popen[str], Path]:
    """Start a process that holds a private directory, and wait until it does."""
    process = subprocess.Popen(
        [sys.executable, "-c", RUN, str(parent), tmux or ""],
        cwd=Path(__file__).parent,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    return process, Path(process.stdout.readline().strip())


def _asked(tmux: str, directory: Path, server: str, *question: str) -> str:
    """Return the answer of one server of ``directory``, empty when it does not run."""
    socket = directory / f"tmux-{os.getuid()}" / server
    return subprocess.run(
        [tmux, "-S", str(socket), *question],
        capture_output=True,
        text=True,
        check=False,
        timeout=HANG_GUARD_SECONDS,
    ).stdout


def _answers(tmux: str, directory: Path) -> bool:
    """Whether a server of ``directory`` still lists its sessions."""
    return any(_asked(tmux, directory, name, "list-sessions") for name in ("default", "named"))


def _runs(pid: int) -> bool:
    """Whether the process still exists."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _servers(tmux: str | None, directory: Path) -> list[int]:
    """Return the process of each server of ``directory``; its socket may go before it does."""
    if tmux is None:
        return []
    return [
        int(_asked(tmux, directory, name, "display-message", "-p", "#{pid}"))
        for name in ("default", "named")
    ]


def _all_ended(servers: list[int]) -> bool:
    """Wait until no process of ``servers`` is left."""
    return not read_until(lambda: [pid for pid in servers if _runs(pid)], lambda left: not left)


def test_the_server_of_a_killed_run_is_ended_by_the_next_one(parent: Path) -> None:
    """The servers live while their run lives, outlive the kill, and then end."""
    tmux = shutil.which("tmux")
    process, directory = _run(parent, tmux)
    try:
        assert directory.parent == parent
        assert end_servers_of_dead_runs(parent) == []
        assert (directory / HELD).is_file()
        assert tmux is None or _answers(tmux, directory)
    finally:
        process.kill()
        process.communicate(timeout=HANG_GUARD_SECONDS)
    servers = _servers(tmux, directory)

    assert end_servers_of_dead_runs(parent) == [directory]
    assert not directory.exists()
    assert _all_ended(servers)


@requires_linux_tmux
def test_a_server_that_does_not_answer_is_left_for_the_run_after_the_next(parent: Path) -> None:
    """Its directory stays, because the socket is the only way to it; no run fails for it."""
    tmux = shutil.which("tmux")
    process, directory = _run(parent, tmux)
    process.kill()
    process.communicate(timeout=HANG_GUARD_SECONDS)
    servers = _servers(tmux, directory)
    os.kill(servers[0], signal.SIGSTOP)
    try:
        assert end_servers_of_dead_runs(parent, answer_within=0.5) == []
        assert directory.exists()
    finally:
        os.kill(servers[0], signal.SIGCONT)
    assert end_servers_of_dead_runs(parent) == [directory]
    assert _all_ended(servers)


def test_a_run_that_ends_by_itself_leaves_nothing(parent: Path) -> None:
    """The normal end stops the server and removes the directory without a later run."""
    tmux = shutil.which("tmux")
    process, directory = _run(parent, tmux)
    servers = _servers(tmux, directory)
    process.communicate("", timeout=HANG_GUARD_SECONDS)
    assert process.returncode == 0
    assert list(parent.iterdir()) == []
    assert _all_ended(servers)


def test_a_directory_of_unknown_origin_stays(parent: Path) -> None:
    """Neither an unlocked directory without the lock file nor a link is touched."""
    unknown = parent / f"{PREFIX}unknown"
    unknown.mkdir()
    (unknown / f"{HELD}.new").touch()
    elsewhere = parent / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / HELD).touch()
    (parent / f"{PREFIX}link").symlink_to(elsewhere)
    (parent / f"{PREFIX}file").touch()
    before = sorted(parent.rglob("*"))
    assert end_servers_of_dead_runs(parent) == []
    assert sorted(parent.rglob("*")) == before


def test_the_directory_is_private_and_held(parent: Path) -> None:
    """Only the owner may enter it, and a second look finds the lock taken."""
    with private_tmux_directory(parent) as directory:
        assert directory.stat().st_mode & 0o777 == 0o700
        assert [entry.name for entry in directory.iterdir()] == [HELD]
        assert end_servers_of_dead_runs(parent) == []
    assert not directory.exists()
