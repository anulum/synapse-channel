# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — liveness probe never treats a non-positive pid as a process
"""Check provider liveness through real process transitions and the passive arm CLI."""

from __future__ import annotations

import os
import platform
import select
import subprocess
import sys
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.cli_arm import NO_RESTART_EXIT_CODE
from synapse_channel.ergonomics import Identity
from synapse_channel.reap import discover_waiters
from synapse_channel.shell_integration import has_active_tmux_provider, pid_is_live_process


# Stable ids: a PID in the test id would differ per process and break sharded collection.
@pytest.mark.parametrize(
    "pid", [0, -1, -os.getpid()], ids=["zero", "broadcast", "own-process-group"]
)
def test_a_non_positive_pid_is_never_a_live_process(pid: int) -> None:
    """A group or broadcast pid is never mistaken for one live process."""
    assert pid_is_live_process(pid) is False


def test_invalid_pidfile_does_not_break_provider_detection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An invalid or absent record must not suppress a different seat's passive arm."""
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    assert not pid_is_live_process(True)
    assert not pid_is_live_process(2**31)
    monkeypatch.setenv("SYN_TMUX_PROVIDER", "1")
    monkeypatch.setenv("SYN_IDENTITY", "local/owner")
    assert has_active_tmux_provider("local/owner")
    assert not has_active_tmux_provider("local/worker")
    root = tmp_path / "synapse-provider-tmux"
    root.mkdir()
    record = root / "local_worker.pid"
    worker = Identity("local", "local/worker", "env", True)
    for invalid in (b"", b"unknown", b"\xff", b"0", b"9" * 80, b"1_2", b"123\n456", b"2147483648"):
        record.write_bytes(invalid)
        assert not has_active_tmux_provider("local/worker")
        assert discover_waiters(worker, runtime=root) == []
        assert record.read_bytes() == invalid


@pytest.mark.skipif(platform.system() != "Linux", reason="Requires Linux /proc process identity")
def test_this_process_is_live(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Check our live process and the arm decision for a live, defunct then reaped child."""
    assert pid_is_live_process(os.getpid()) is True
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.delenv("SYN_TMUX_PROVIDER", raising=False)
    root = tmp_path / "synapse-provider-tmux"
    root.mkdir()
    record = root / "local_worker.pid"
    # The first 15 bytes of this filename end in the middle of the last character.
    executable = tmp_path / "editor (notes)π"
    # A renamed multicall binary can dispatch on its filename even with an
    # explicit argv[0]. Run this interpreter without site or startup hooks.
    executable.symlink_to(sys.executable)
    command = [
        str(executable),
        "-I",
        "-S",
        "-u",
        "-c",
        "import sys; sys.stdout.write('R'); sys.stdin.read()",
    ]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        assert child.stdin is not None and child.stdout is not None
        assert select.select([child.stdout], [], [], 5)[0]
        assert os.read(child.stdout.fileno(), 1) == b"R"
        assert Path(f"/proc/{child.pid}/comm").read_bytes() == executable.name.encode()[:15] + b"\n"
        record.write_bytes(f"{child.pid}\r\n".encode("ascii"))
        assert has_active_tmux_provider("local/worker")
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "synapse_channel.cli",
                "arm",
                "--name",
                "local/worker",
                "--uri",
                "ws://127.0.0.1:1",
                "--directed-only",
            ],
            env={**os.environ, "SYN_PROJECT": "local", "SYN_IDENTITY": "local/worker"},
            capture_output=True,
            text=True,
            timeout=HANG_GUARD_SECONDS,
            check=False,
        )
        assert result.returncode == NO_RESTART_EXIT_CODE
        assert "active tmux provider detected for local/worker" in result.stdout
        child.stdin.close()
        os.waitid(os.P_PID, child.pid, os.WEXITED | os.WNOWAIT)
        assert not has_active_tmux_provider("local/worker")
    assert child.returncode == 0
    assert not has_active_tmux_provider("local/worker")
