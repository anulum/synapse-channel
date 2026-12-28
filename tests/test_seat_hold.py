# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the seat holder: one live holder per seat
"""The seat holder, on a real in-process hub and real child processes.

A seat must never run twice. These tests show that the holder registers its
dedicated name without a takeover, starts the agent only after the hub accepted
it, never displaces a live holder, ends the agent when it dies itself, and
survives a hub restart unless another holder took the name.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import dataclasses
import importlib
import io
import itertools
import logging
import os
import re
import signal
import stat
import sys
import threading
import time
from collections.abc import AsyncIterator, Coroutine, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS, HUB_ANSWER_SECONDS, OUTLASTS_THE_GUARD_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, free_port, running_hub
from slow_link_helpers import SlowLink
from synapse_channel import cli_seat_hold, seat_fence, seat_hold, seat_waiter, session_ledger
from synapse_channel.client.agent_dispatch import MessageCallback
from synapse_channel.core.hub import SynapseHub
from synapse_channel.seat_fence import FenceOps, SignalHandler
from synapse_channel.seat_hold import (
    AGENT_START_FAILED_EXIT_CODE,
    HUB_UNAVAILABLE_EXIT_CODE,
    RESTORE_GRACE_SECONDS,
    SEAT_LIVE_EXIT_CODE,
    UNSUPPORTED_PLATFORM_EXIT_CODE,
    ChildSetupError,
    HoldTiming,
    SeatHolder,
    default_marker_dir,
    discard_own_token_file,
    hold_seat,
    marker_path,
    own_token_path,
    seat_name,
    spawn_agent,
    supervise,
    unsupported_platform,
    write_marker,
)
from synapse_channel.seat_waiter import WakeTarget

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="the seat holder's guarantee is Linux-only"
)

FAST = HoldTiming(
    ready_timeout=HANG_GUARD_SECONDS / 20,
    reconnect_base=0.05,
    reconnect_max=0.2,
    ghost_window=1.0,
    stop_grace=3.0,
    ghost_refusals=4,
)
"""Short waits, so a reconnect and a ghost window fit in a test."""

NONCE = "nonce-0001"


def _marker(directory: Path, identity: str = "T/seat") -> str:
    return marker_path(directory, identity, NONCE).read_text(encoding="utf-8").strip()


def _python(code: str) -> list[str]:
    return [sys.executable, "-c", code]


@contextlib.asynccontextmanager
async def _hub_on(port: int) -> AsyncIterator[str]:
    """Serve a fresh hub on a fixed port, so a test can restart it on the same address."""
    hub = SynapseHub(hub_id="syn-test")
    task = asyncio.create_task(hub.serve("127.0.0.1", port))
    try:
        host, bound = await hub.wait_until_serving(HANG_GUARD_SECONDS)
        yield f"ws://{host}:{bound}"
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def test_names_markers_and_their_directory(tmp_path: Path) -> None:
    assert seat_name("P/claude-1") == "P/claude-1-seat"
    assert marker_path(tmp_path, "P/claude-1", NONCE) == tmp_path / f"P_claude-1.{NONCE}"
    assert default_marker_dir({"XDG_RUNTIME_DIR": "/run/user/7"}) == Path(
        "/run/user/7/synapse-seat-hold"
    )
    assert default_marker_dir({"HOME": str(tmp_path)}).name == "synapse-seat-hold"

    target = tmp_path / "markers" / "one"
    write_marker(target, "ready X-seat n")
    write_marker(target, "refused X-seat n")
    assert target.read_text(encoding="utf-8") == "refused X-seat n\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert stat.S_IMODE(target.parent.stat().st_mode) == 0o700
    assert [p.name for p in target.parent.iterdir()] == ["one"]


def test_a_looser_marker_directory_is_tightened(tmp_path: Path) -> None:
    directory = tmp_path / "markers"
    directory.mkdir()
    os.chmod(directory, 0o755)
    assert stat.S_IMODE(directory.stat().st_mode) == 0o755
    write_marker(directory / "one", "ready X-seat n")
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert (directory / "one").read_text(encoding="utf-8") == "ready X-seat n\n"


def test_a_platform_without_a_parent_death_signal_is_refused_by_name(tmp_path: Path) -> None:
    assert unsupported_platform("linux") is None
    refusal = unsupported_platform("darwin")
    assert refusal is not None and "darwin" in refusal and "parent-death" in refusal

    async def never(*_args: object) -> Any:
        raise AssertionError("no agent may start")

    code = asyncio.run(
        hold_seat(
            "T/seat",
            NONCE,
            ["true"],
            uri="ws://unused",
            marker_dir=tmp_path,
            factory=_factory(),
            spawner=never,
            platform="darwin",
        )
    )
    assert code == UNSUPPORTED_PLATFORM_EXIT_CODE == 78
    assert _marker(tmp_path) == f"unsupported T/seat-seat {NONCE}"


def test_a_bad_nonce_is_refused_before_anything_happens(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="nonce"):
        asyncio.run(hold_seat("T/seat", "x/y", ["true"], uri="ws://unused", marker_dir=tmp_path))


class _Ops:
    """Records the fence's calls; each step can be made to fail."""

    def __init__(
        self,
        *,
        tty: bool,
        death: int = 0,
        parent: int = 41,
        tc_error: bool = False,
        exec_error: OSError | None = None,
    ):
        self.calls: list[str] = []
        self.written: list[bytes] = []
        self._tty, self._death, self._parent, self._tc_error = tty, death, parent, tc_error
        self._exec_error = exec_error
        self.ops = FenceOps(
            isatty=self._isatty,
            getpgrp=self._getpgrp,
            tcsetpgrp=self._tcsetpgrp,
            set_sigttou=self._sigttou,
            set_death_signal=self._death_signal,
            getppid=self._getppid,
            set_inheritable=self._set_inheritable,
            write=self._write,
            execvp=self._execvp,
        )

    def _set_inheritable(self, fd: int, inheritable: bool) -> None:
        self.calls.append(f"inheritable {fd} {inheritable}")

    def _write(self, fd: int, data: bytes) -> int:
        self.calls.append(f"write {fd}")
        self.written.append(data)
        return len(data)

    def _execvp(self, file: str, args: list[str]) -> object:
        self.calls.append(f"exec {file} {' '.join(args)}")
        if self._exec_error is not None:
            raise self._exec_error
        return None

    def _isatty(self, fd: int) -> bool:
        return self._tty

    def _getpgrp(self) -> int:
        return 99

    def _tcsetpgrp(self, fd: int, pgrp: int) -> None:
        self.calls.append(f"tcsetpgrp {fd} {pgrp}")
        if self._tc_error:
            raise OSError("not a controlling terminal")

    def _sigttou(self, handler: SignalHandler) -> SignalHandler:
        self.calls.append(f"sigttou {handler}")
        return signal.SIG_DFL

    def _death_signal(self, signum: int) -> int:
        self.calls.append(f"death {signum}")
        return self._death

    def _getppid(self) -> int:
        return self._parent


@pytest.mark.parametrize("tc_error", [False, True])
def test_the_fence_takes_the_terminal_and_a_parent_death_signal_then_becomes_the_agent(
    tc_error: bool,
) -> None:
    recorder = _Ops(tty=True, tc_error=tc_error)
    assert seat_fence.main(["41", "7", "--", "agent", "--flag"], recorder.ops) == 127
    assert recorder.calls == [
        f"death {int(signal.SIGTERM)}",
        f"sigttou {signal.SIG_IGN}",
        "tcsetpgrp 0 99",
        f"sigttou {signal.SIG_DFL}",
        "inheritable 7 False",
        "write 7",
        "exec agent agent --flag",
    ]
    assert recorder.written == [seat_fence.STARTED]  # the double returned instead of executing


@pytest.mark.parametrize(
    ("death", "parent", "reason"), [(-1, 41, "parent-death"), (0, 1, "holder ended")]
)
def test_a_fence_whose_holder_is_gone_or_unsignalled_never_runs_the_agent(
    death: int, parent: int, reason: str
) -> None:
    recorder = _Ops(tty=False, death=death, parent=parent)
    refused = seat_fence.main(["41", "7", "--", "agent"], recorder.ops)
    assert refused == seat_fence.REFUSED_EXIT_CODE
    assert len(recorder.written) == 1 and recorder.written[0].startswith(seat_fence.REFUSED)
    assert reason in recorder.written[0].decode()
    assert not any(call.startswith(("tcsetpgrp", "exec", "inheritable")) for call in recorder.calls)


def test_an_agent_that_cannot_be_executed_is_reported_after_the_start_mark() -> None:
    recorder = _Ops(tty=False, exec_error=FileNotFoundError(2, "No such file or directory"))
    assert seat_fence.main(["41", "7", "--", "missing"], recorder.ops) == 127
    assert recorder.written == [
        seat_fence.STARTED,
        seat_fence.REFUSED + b"cannot execute missing: No such file or directory",
    ]


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["41", "7", "agent"],
        ["41", "7", "--"],
        ["x", "7", "--", "a"],
        ["0", "7", "--", "a"],
        ["41", "-1", "--", "a"],
    ],
)
def test_a_malformed_fence_command_line_reports_nothing_and_runs_nothing(
    argv: list[str],
) -> None:
    recorder = _Ops(tty=False)
    assert seat_fence.main(argv, recorder.ops) == seat_fence.USAGE_EXIT_CODE
    assert recorder.calls == [] and recorder.written == []


def test_the_fence_reads_its_command_line_and_real_operations_when_given_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A holder that is not this process's parent: the real fence refuses and execs nothing."""
    read_end, write_end = os.pipe()
    monkeypatch.setattr(
        sys, "argv", ["seat_fence.py", str(2**22 + 1), str(write_end), "--", "true"]
    )
    try:
        assert seat_fence.main() == seat_fence.REFUSED_EXIT_CODE
        os.close(write_end)
        assert os.read(read_end, 4096) == (
            seat_fence.REFUSED + b"the holder ended before the agent could be fenced"
        )
    finally:
        # 0 clears the parent-death signal the real fence set on this process.
        seat_fence.real_ops().set_death_signal(0)
        os.close(read_end)


async def test_a_real_child_of_another_holder_is_never_executed() -> None:
    with pytest.raises(ChildSetupError, match="holder ended"):
        await spawn_agent(["true"], 1)  # pid 1 is not this test's process: the check refuses


async def test_a_real_agent_that_cannot_be_executed_is_a_failed_start(tmp_path: Path) -> None:
    with pytest.raises(ChildSetupError, match="cannot execute"):
        await spawn_agent([str(tmp_path / "no-such-agent")], os.getpid())


async def test_a_started_agent_leads_its_own_process_group() -> None:
    child = await spawn_agent(["sleep", "600"], os.getpid())
    try:
        assert os.getpgid(child.pid) == child.pid
        # The start read while the fence ran is the agent's own start: exec keeps it.
        assert isinstance(child, seat_hold._FencedChild)
        assert child.starttime is not None
        assert child.starttime == session_ledger.pid_starttime(child.pid)
    finally:
        await seat_hold.stop_agent(child, grace=1.0)


async def test_a_fence_that_ends_without_a_report_is_a_failed_start(tmp_path: Path) -> None:
    with pytest.raises(ChildSetupError, match="without a report"):
        await spawn_agent(["true"], os.getpid(), interpreter="/bin/true")
    garbage = tmp_path / "garbage_fence.py"
    garbage.write_text("import os, sys\nos.write(int(sys.argv[2]), b'?')\n", encoding="utf-8")
    with pytest.raises(ChildSetupError, match="without a report"):
        await spawn_agent(["true"], os.getpid(), fence_path=str(garbage))


async def test_a_long_refusal_is_read_only_up_to_the_report_limit(tmp_path: Path) -> None:
    loud = tmp_path / "loud_fence.py"
    loud.write_text(
        "import os, sys\nos.write(int(sys.argv[2]), b'E' + b'x' * 6000)\n", encoding="utf-8"
    )
    with pytest.raises(ChildSetupError) as refusal:
        await spawn_agent(["true"], os.getpid(), fence_path=str(loud))
    assert str(refusal.value) == "x" * (seat_hold._REPORT_LIMIT - 1)


def _gone(pid: int) -> bool:
    """Whether ``pid`` was ended and reaped: a zombie still counts as left behind."""
    return not Path(f"/proc/{pid}").exists()


async def test_a_fence_that_reports_garbage_and_stays_is_killed_after_the_grace(
    tmp_path: Path,
) -> None:
    pid_file = tmp_path / "fence.pid"
    stuck = tmp_path / "stuck_fence.py"
    stuck.write_text(
        "import os, pathlib, sys, time\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        "fd = int(sys.argv[2])\nos.write(fd, b'?')\nos.close(fd)\ntime.sleep(300)\n",
        encoding="utf-8",
    )
    started = time.monotonic()
    with pytest.raises(ChildSetupError, match="without a report"):
        await spawn_agent(["true"], os.getpid(), fence_path=str(stuck), exit_grace=0.3)
    assert time.monotonic() - started < OUTLASTS_THE_GUARD_SECONDS
    assert _gone(int(pid_file.read_text()))


async def test_a_cancelled_holder_kills_and_reaps_the_fence(tmp_path: Path) -> None:
    pid_file = tmp_path / "fence.pid"
    silent = tmp_path / "silent_fence.py"
    silent.write_text(
        f"import os, pathlib, time\npathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    spawn = asyncio.ensure_future(spawn_agent(["true"], os.getpid(), fence_path=str(silent)))
    await _until(lambda: pid_file.exists() and bool(pid_file.read_text().strip()))
    spawn.cancel()
    with pytest.raises(asyncio.CancelledError):
        await spawn
    assert _gone(int(pid_file.read_text()))


async def test_a_holder_cancelled_during_the_exit_grace_kills_and_reaps_the_fence(
    tmp_path: Path,
) -> None:
    pid_file = tmp_path / "fence.pid"
    stuck = tmp_path / "stuck_fence.py"
    stuck.write_text(
        "import os, pathlib, sys, time\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        "fd = int(sys.argv[2])\nos.write(fd, b'?')\nos.close(fd)\ntime.sleep(300)\n",
        encoding="utf-8",
    )
    spawn = asyncio.ensure_future(
        spawn_agent(["true"], os.getpid(), fence_path=str(stuck), exit_grace=30.0)
    )
    await _until(lambda: pid_file.exists() and bool(pid_file.read_text().strip()))
    await asyncio.sleep(0.3)  # the report has closed; the holder is in the exit grace
    spawn.cancel()
    with pytest.raises(asyncio.CancelledError):
        await spawn
    assert _gone(int(pid_file.read_text()))


async def test_a_report_pipe_the_loop_refuses_is_closed_and_the_fence_killed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop = asyncio.get_running_loop()

    async def refuse(*_args: object) -> object:
        raise OSError("pipe refused")

    before = sorted(os.listdir("/proc/self/fd"))
    monkeypatch.setattr(loop, "connect_read_pipe", refuse)
    with pytest.raises(OSError, match="pipe refused"):
        await spawn_agent(["sleep", "600"], os.getpid())
    monkeypatch.undo()
    assert sorted(os.listdir("/proc/self/fd")) == before


async def test_a_fence_that_never_reports_is_killed_and_is_a_failed_start(tmp_path: Path) -> None:
    silent = tmp_path / "silent_fence.py"
    silent.write_text("import time\ntime.sleep(300)\n", encoding="utf-8")
    started = time.monotonic()
    with pytest.raises(ChildSetupError, match="did not report in time"):
        await spawn_agent(["true"], os.getpid(), fence_path=str(silent), report_timeout=0.5)
    assert time.monotonic() - started < OUTLASTS_THE_GUARD_SECONDS


async def test_an_interpreter_that_cannot_start_leaks_no_descriptor(tmp_path: Path) -> None:
    before = sorted(os.listdir("/proc/self/fd"))
    with pytest.raises(FileNotFoundError):
        await spawn_agent(["true"], os.getpid(), interpreter=str(tmp_path / "no-python"))
    assert sorted(os.listdir("/proc/self/fd")) == before


async def test_no_interpreter_path_is_a_failed_start() -> None:
    with pytest.raises(ChildSetupError, match="no interpreter path"):
        await spawn_agent(["true"], os.getpid(), interpreter="")


_AT_FORK_TRAP: list[Path] = []
_AT_FORK_REGISTERED: list[bool] = []


def _at_fork_trap() -> None:
    """Runs in a forked child only if the parent's fork handlers reach it."""
    if _AT_FORK_TRAP:
        _AT_FORK_TRAP[0].write_text("reached", encoding="utf-8")


async def test_no_fork_handler_of_the_holder_runs_in_the_agent_child(tmp_path: Path) -> None:
    """A library's fork handler (gRPC registers some) must never act between fork and exec."""
    if not _AT_FORK_REGISTERED:  # a fork handler cannot be removed: register it once
        os.register_at_fork(after_in_child=_at_fork_trap)
        _AT_FORK_REGISTERED.append(True)
    marker = tmp_path / "trap.txt"
    _AT_FORK_TRAP.append(marker)
    try:
        child = await spawn_agent(["true"], os.getpid())
        assert await child.wait() == 0
    finally:
        _AT_FORK_TRAP.clear()
    assert not marker.exists()


async def test_a_busy_grpc_client_in_the_holder_never_reaches_the_agent_child(
    capfd: pytest.CaptureFixture[str],
) -> None:
    """gRPC's fork handlers ran in the agent's child and could abort it; they must never run."""
    grpc: Any = importlib.import_module("grpc")  # the optional gRPC extra ships no type stubs

    def echo(request: bytes, context: object) -> bytes:
        return request

    server = grpc.server(ThreadPoolExecutor(max_workers=4))
    server.add_generic_rpc_handlers(
        (
            grpc.method_handlers_generic_handler(
                "t.Echo", {"Echo": grpc.unary_unary_rpc_method_handler(echo)}
            ),
        )
    )
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    stop = threading.Event()

    def call_repeatedly() -> None:
        with grpc.insecure_channel(f"127.0.0.1:{port}") as channel:
            echo_call = channel.unary_unary("/t.Echo/Echo")
            while not stop.is_set():
                echo_call(b"x", timeout=HANG_GUARD_SECONDS)

    callers = [threading.Thread(target=call_repeatedly, daemon=True) for _ in range(3)]
    for caller in callers:
        caller.start()
    try:
        await asyncio.sleep(0.3)
        codes = []
        for _ in range(10):
            child = await spawn_agent(["true"], os.getpid())
            codes.append(await child.wait())
    finally:
        stop.set()
        for caller in callers:
            caller.join(HANG_GUARD_SECONDS)
        server.stop(grace=0).wait(HANG_GUARD_SECONDS)
    assert codes == [0] * 10
    assert "fork" not in capfd.readouterr().err.casefold()


async def test_an_agent_that_cannot_start_ends_the_seat_with_a_failed_marker(
    tmp_path: Path,
) -> None:
    async with running_hub() as (_hub, uri):
        code = await hold_seat(
            "T/seat",
            NONCE,
            [str(tmp_path / "no-such-agent")],
            uri=uri,
            marker_dir=tmp_path,
            timing=FAST,
        )
    assert code == AGENT_START_FAILED_EXIT_CODE == 70
    assert _marker(tmp_path) == f"failed T/seat-seat {NONCE}"


async def test_the_agent_starts_only_after_the_seat_is_held(tmp_path: Path) -> None:
    at_spawn: list[str] = []

    async def spawn_after_reading(argv: Sequence[str], holder_pid: int) -> Any:
        at_spawn.append(_marker(tmp_path))
        return await spawn_agent(argv, holder_pid)

    async with running_hub() as (_hub, uri):
        marker = marker_path(tmp_path, "T/seat", NONCE)
        seen = tmp_path / "seen.txt"
        code = await hold_seat(
            "T/seat",
            NONCE,
            _python(
                f"import pathlib,sys; pathlib.Path({str(seen)!r}).write_text("
                f"pathlib.Path({str(marker)!r}).read_text()); sys.exit(3)"
            ),
            uri=uri,
            marker_dir=tmp_path,
            spawner=spawn_after_reading,
            timing=FAST,
        )
    assert code == 3
    # The hold is on record before the agent is started ...
    assert at_spawn == [f"held T/seat-seat {NONCE}"]
    # ... the agent finds a marker for this start (``ready`` may already be written) ...
    assert seen.read_text(encoding="utf-8").split()[1:] == ["T/seat-seat", NONCE]
    # ... and the final word says it started.
    assert _marker(tmp_path) == f"ready T/seat-seat {NONCE}"


async def test_a_live_holder_is_never_displaced_and_nothing_starts(tmp_path: Path) -> None:
    started: list[Sequence[str]] = []

    async def record(argv: Sequence[str], _pid: int) -> Any:
        started.append(argv)
        raise AssertionError("no agent may start")

    async with running_hub() as (_hub, uri):
        live = await connect_agent("T/seat-seat", uri)
        try:
            code = await hold_seat(
                "T/seat", NONCE, ["true"], uri=uri, marker_dir=tmp_path, spawner=record, timing=FAST
            )
            assert live.agent.running  # the live holder kept its name
        finally:
            await close_agents(live)
    assert code == SEAT_LIVE_EXIT_CODE == 75
    assert started == []
    assert _marker(tmp_path) == f"refused T/seat-seat {NONCE}"


async def test_an_unreachable_hub_starts_nothing(tmp_path: Path) -> None:
    code = await hold_seat(
        "T/seat",
        NONCE,
        ["true"],
        uri=f"ws://127.0.0.1:{free_port()}",
        marker_dir=tmp_path,
        timing=FAST,
    )
    assert code == HUB_UNAVAILABLE_EXIT_CODE == 69
    assert _marker(tmp_path) == f"unavailable T/seat-seat {NONCE}"


async def test_a_stop_ends_the_agents_whole_process_group(tmp_path: Path) -> None:
    pids = tmp_path / "pids.txt"
    code = (
        "import os, subprocess, time, pathlib\n"
        "grand = subprocess.Popen(['sleep', '60'])\n"
        f"pathlib.Path({str(pids)!r}).write_text(f'{{os.getpid()}} {{grand.pid}}')\n"
        "time.sleep(60)\n"
    )
    async with running_hub() as (_hub, uri):
        holder = SeatHolder("T/seat", uri=uri, token=None, factory=_factory())
        assert await holder.acquire(timeout=FAST.ready_timeout) == "held"
        child = await spawn_agent(_python(code), os.getpid())
        stop = asyncio.Event()
        try:
            await _until(lambda: pids.exists() and len(pids.read_text().split()) == 2)
            agent_pid, grandchild_pid = (int(p) for p in pids.read_text().split())
            asyncio.get_running_loop().call_later(0.1, stop.set)
            status = await supervise(holder, child, stop=stop, timing=FAST)
        finally:
            await holder.release()
            if child.returncode is None:
                await seat_hold.stop_agent(child, grace=1.0)
    assert status == 128 + signal.SIGTERM
    await _until(lambda: not _alive(grandchild_pid))
    assert not _alive(agent_pid)


async def test_the_agents_own_exit_ends_its_leftover_group(tmp_path: Path) -> None:
    pids = tmp_path / "pids.txt"
    code = (
        "import os, subprocess, pathlib\n"
        "grand = subprocess.Popen(['sleep', '60'])\n"
        f"pathlib.Path({str(pids)!r}).write_text(str(grand.pid))\n"
    )
    async with running_hub() as (_hub, uri):
        holder = SeatHolder("T/seat", uri=uri, token=None, factory=_factory())
        assert await holder.acquire(timeout=FAST.ready_timeout) == "held"
        child = await spawn_agent(_python(code), os.getpid())
        try:
            status = await supervise(holder, child, stop=asyncio.Event(), timing=FAST)
        finally:
            await holder.release()
    assert status == 0
    grandchild = int(pids.read_text())
    await _until(lambda: not _alive(grandchild))


async def test_a_hub_restart_keeps_the_seat_and_registers_again_without_takeover(
    tmp_path: Path,
) -> None:
    port = free_port()
    async with _hub_on(port) as uri:
        holder = SeatHolder("T/seat", uri=uri, token=None, factory=_factory())
        assert await holder.acquire(timeout=FAST.ready_timeout) == "held"
    child = await spawn_agent(["sleep", "600"], os.getpid())
    stop = asyncio.Event()
    async with _hub_on(port) as uri:
        run = asyncio.create_task(supervise(holder, child, stop=stop, timing=FAST))
        observer = await connect_agent("OBSERVER", uri)
        try:
            await _until(lambda: not holder.lost)
            assert child.returncode is None  # the agent never noticed
        finally:
            stop.set()
            await run
            await holder.release()
            await close_agents(observer)


async def test_a_name_still_held_after_the_ghost_window_ends_the_seat(tmp_path: Path) -> None:
    port = free_port()
    async with _hub_on(port) as uri:
        holder = SeatHolder("T/seat", uri=uri, token=None, factory=_factory())
        assert await holder.acquire(timeout=FAST.ready_timeout) == "held"
    child = await spawn_agent(["sleep", "600"], os.getpid())
    async with _hub_on(port) as uri:
        # Another live holder took the name while this one was away.
        other = await connect_agent("T/seat-seat", uri)
        try:
            status = await asyncio.wait_for(
                supervise(holder, child, stop=asyncio.Event(), timing=FAST), timeout=20.0
            )
        finally:
            if child.returncode is None:
                await seat_hold.stop_agent(child, grace=1.0)
            await holder.release()
            await close_agents(other)
    assert status == SEAT_LIVE_EXIT_CODE
    assert child.returncode is not None


async def test_a_silent_hub_and_a_few_refusals_leave_the_agent_running(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Only refusals prove another holder; the time without an answer proves nothing."""
    caplog.set_level(logging.INFO, logger="synapse.hub")
    port = free_port()
    async with _hub_on(port) as uri:
        holder = SeatHolder("T/seat", uri=uri, token=None, factory=_factory())
        assert await holder.acquire(timeout=FAST.ready_timeout) == "held"
    child = await spawn_agent(["sleep", "600"], os.getpid(), report_timeout=HANG_GUARD_SECONDS)
    now, readings = 0.0, 0

    def clock() -> float:
        nonlocal readings
        readings += 1
        return now

    def refusals() -> int:
        return caplog.text.count("name conflict sender=T/seat-seat ")

    stop = asyncio.Event()
    # An attempt without an answer lasts this long; one that is cut short only repeats itself.
    timing = dataclasses.replace(FAST, ready_timeout=HUB_ANSWER_SECONDS / 4)
    run = asyncio.create_task(supervise(holder, child, stop=stop, timing=timing, clock=clock))
    try:
        async with _hub_on(free_port()) as uri:
            ghost = await connect_agent("T/seat-seat", uri)
            link = SlowLink(int(uri.rpartition(":")[2]))
            for _ in range(2):
                # Nobody answers on the port: the attempts fail while an hour passes.
                before = readings
                await _until(lambda seen=before: run.done() or readings >= seen + 2)
                now += 3600.0
                refused = refusals()
                async with await asyncio.start_server(link.handle, "127.0.0.1", port):
                    await _until(
                        lambda seen=refused: run.done() or refusals() >= seen + FAST.ghost_refusals
                    )
                    link.cut()
                assert not run.done()
            await close_agents(ghost)
            async with await asyncio.start_server(link.handle, "127.0.0.1", port):
                await _until(lambda: run.done() or not holder.lost)
                assert not run.done()
                assert child.returncode is None  # the agent never noticed
                stop.set()
                await run
                await holder.release()
    finally:
        stop.set()
        await asyncio.gather(run, return_exceptions=True)


async def test_a_host_that_stood_still_ends_no_seat_on_its_first_refusal(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The window alone is not enough: an hour passes here between any two refusals."""
    caplog.set_level(logging.INFO, logger="synapse.hub")
    port = free_port()
    async with _hub_on(port) as uri:
        holder = SeatHolder("T/seat", uri=uri, token=None, factory=_factory())
        assert await holder.acquire(timeout=FAST.ready_timeout) == "held"
    child = await spawn_agent(["sleep", "600"], os.getpid(), report_timeout=HANG_GUARD_SECONDS)
    async with _hub_on(port) as uri:
        other = await connect_agent("T/seat-seat", uri)
        hours = itertools.count(0.0, 3600.0)
        status = await supervise(
            holder, child, stop=asyncio.Event(), timing=FAST, clock=lambda: next(hours)
        )
        await close_agents(other)
    assert status == SEAT_LIVE_EXIT_CODE
    assert caplog.text.count("name conflict sender=T/seat-seat ") == FAST.ghost_refusals


async def test_an_attempt_that_the_hub_accepted_too_late_starts_the_series_again(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The hub takes one attempt between the refusals, but its answer does not come through.

    So it was when a hub had stood still for 38 seconds: refused, accepted without an
    answer, refused again because of that very connection.
    """
    caplog.set_level(logging.INFO, logger="synapse.hub")
    port, many = free_port(), 10
    async with _hub_on(port) as uri:
        holder = SeatHolder("T/seat", uri=uri, token=None, factory=_factory())
        assert await holder.acquire(timeout=FAST.ready_timeout) == "held"
    child = await spawn_agent(["sleep", "600"], os.getpid(), report_timeout=HANG_GUARD_SECONDS)
    hours = itertools.count(0.0, 3600.0)
    timing = dataclasses.replace(FAST, ghost_refusals=many, ready_timeout=HUB_ANSWER_SECONDS / 4)
    stop = asyncio.Event()

    def refusals() -> int:
        return caplog.text.count("name conflict sender=T/seat-seat ")

    async with _hub_on(free_port()) as uri:
        link = SlowLink(int(uri.rpartition(":")[2]), b"who_snapshot")
        async with await asyncio.start_server(link.handle, "127.0.0.1", port):
            ghost = await connect_agent("T/seat-seat", uri)
            run = asyncio.create_task(
                supervise(holder, child, stop=stop, timing=timing, clock=lambda: next(hours))
            )
            try:
                await _until(lambda: run.done() or refusals() >= many * 6 // 10)
                link.open.clear()
                await close_agents(ghost)
                await _until(lambda: run.done() or link.reached.is_set())
                ghost = await connect_agent("T/seat-seat", uri, takeover=True, wait_presence=False)
                seen = refusals()
                await _until(lambda: run.done() or refusals() >= seen + many * 6 // 10)
                assert refusals() >= many
                assert not run.done()
                await close_agents(ghost)
                link.open.set()
                await _until(lambda: run.done() or not holder.lost)
                assert not run.done()
                assert child.returncode is None
            finally:
                stop.set()
                link.open.set()
                await asyncio.gather(run, return_exceptions=True)
                await holder.release()


async def test_the_refusals_from_before_the_name_was_held_again_do_not_count(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Another holder came, went and came again; each time the seat has its full patience.

    The hub answers every attempt here, so nothing but the held name parts the two series.
    """
    caplog.set_level(logging.INFO, logger="synapse.hub")
    many = 10
    hours = itertools.count(0.0, 3600.0)
    stop = asyncio.Event()
    timing = dataclasses.replace(FAST, ghost_refusals=many, ready_timeout=HANG_GUARD_SECONDS)

    def refusals() -> int:
        return caplog.text.count("name conflict sender=T/seat-seat ")

    async with running_hub(SynapseHub(hub_id="syn-test", takeover_cooldown=0.0)) as (_, uri):
        holder = SeatHolder("T/seat", uri=uri, token=None, factory=_factory())
        assert await holder.acquire(timeout=timing.ready_timeout) == "held"
        child = await spawn_agent(["sleep", "600"], os.getpid(), report_timeout=HANG_GUARD_SECONDS)
        other = await connect_agent("T/seat-seat", uri, takeover=True, wait_presence=False)
        run = asyncio.create_task(
            supervise(holder, child, stop=stop, timing=timing, clock=lambda: next(hours))
        )
        try:
            await _until(lambda: run.done() or refusals() >= many * 6 // 10)
            await close_agents(other)
            await _until(lambda: run.done() or not holder.lost)
            assert not run.done()
            seen = refusals()
            other = await connect_agent("T/seat-seat", uri, takeover=True, wait_presence=False)
            assert await run == SEAT_LIVE_EXIT_CODE
            assert refusals() - seen == many
            await close_agents(other)
        finally:
            stop.set()
            await asyncio.gather(run, return_exceptions=True)


@pytest.mark.parametrize(
    ("seconds_apart", "refusals"), [(59.0, 12), (100.0, 10)], ids=["ten minutes", "ten refusals"]
)
async def test_the_seat_ends_after_ten_minutes_and_ten_refusals(
    caplog: pytest.LogCaptureFixture, seconds_apart: float, refusals: int
) -> None:
    """The waits a holder really uses; only its clock runs faster here."""
    caplog.set_level(logging.INFO, logger="synapse.hub")
    port = free_port()
    async with _hub_on(port) as uri:
        holder = SeatHolder("T/seat", uri=uri, token=None, factory=_factory())
        assert await holder.acquire(timeout=FAST.ready_timeout) == "held"
    child = await spawn_agent(["sleep", "600"], os.getpid(), report_timeout=HANG_GUARD_SECONDS)
    timing = dataclasses.replace(
        seat_hold.DEFAULT_TIMING,
        ready_timeout=HANG_GUARD_SECONDS,
        reconnect_base=FAST.reconnect_base,
        reconnect_max=FAST.reconnect_max,
    )
    times = itertools.count(0.0, seconds_apart)
    async with _hub_on(port) as uri:
        other = await connect_agent("T/seat-seat", uri)
        status = await supervise(
            holder, child, stop=asyncio.Event(), timing=timing, clock=lambda: next(times)
        )
        await close_agents(other)
    assert status == SEAT_LIVE_EXIT_CODE
    assert caplog.text.count("name conflict sender=T/seat-seat ") == refusals


def test_a_holder_killed_outright_takes_its_agent_with_it(tmp_path: Path) -> None:
    """The fence's last guard: no agent outlives its holder, even after SIGKILL."""
    pid_file = tmp_path / "agent.pid"

    async def scenario() -> None:
        async with running_hub() as (_hub, uri):
            holder = await asyncio.create_subprocess_exec(
                *_synapse(),
                "seat-hold",
                "--identity",
                "T/seat",
                "--nonce",
                NONCE,
                "--marker-dir",
                str(tmp_path),
                "--uri",
                uri,
                "--",
                *_python(
                    f"import os,pathlib,time; pathlib.Path({str(pid_file)!r})"
                    ".write_text(str(os.getpid())); time.sleep(60)"
                ),
            )
            try:
                await _until(pid_file.exists)
                agent = int(pid_file.read_text())
                holder.kill()
                await holder.wait()
                await _until(lambda: not _alive(agent))
            finally:
                if holder.returncode is None:
                    holder.kill()
                    await holder.wait()

    asyncio.run(scenario())


async def test_seat_hold_passes_the_controlling_terminal_to_the_agent(tmp_path: Path) -> None:
    """The fenced agent reads inherited input from its own foreground process group."""
    attach_terminal = _python(
        "import fcntl, os, sys, termios; "
        "fcntl.ioctl(0, termios.TIOCSCTTY, 0); "
        "os.execv(sys.argv[1], sys.argv[1:])"
    )
    agent = _python(
        "import os, sys; "
        "assert all(os.isatty(fd) for fd in (0, 1, 2)); "
        "assert os.tcgetpgrp(0) == os.getpgrp() == os.getpid(); "
        "assert sys.stdin.readline() == 'seat input\\n'; "
        "raise SystemExit(23)"
    )
    async with running_hub() as (_hub, uri):
        master, slave = os.openpty()
        holder = None
        try:
            holder = await asyncio.create_subprocess_exec(
                *attach_terminal,
                *_synapse(),
                "seat-hold",
                "--identity",
                "T/seat",
                "--nonce",
                NONCE,
                "--marker-dir",
                str(tmp_path),
                "--uri",
                uri,
                "--",
                *agent,
                stdin=slave,
                stdout=slave,
                stderr=slave,
                start_new_session=True,
            )
            os.write(master, b"seat input\n")
            assert await asyncio.wait_for(holder.wait(), timeout=HANG_GUARD_SECONDS) == 23
            assert _marker(tmp_path) == f"ready T/seat-seat {NONCE}"
        finally:
            if holder is not None and holder.returncode is None:
                holder.kill()
                await holder.wait()
            os.close(slave)
            os.close(master)


def test_the_command_needs_an_agent_and_reads_its_token_from_a_file(tmp_path: Path) -> None:
    captured: list[Coroutine[Any, Any, int]] = []

    def runner(coroutine: Coroutine[Any, Any, int]) -> int:
        captured.append(coroutine)
        coroutine.close()
        return 0

    base = {"identity": "T/seat", "nonce": NONCE, "marker_dir": None, "uri": "ws://h"}
    empty = argparse.Namespace(**base, token_file=None, command=["--"])
    assert cli_seat_hold._cmd_seat_hold(empty, runner=runner) == cli_seat_hold.USAGE_EXIT_CODE
    token = tmp_path / "token"
    token.write_text("secret\n", encoding="utf-8")
    full = argparse.Namespace(
        **{**base, "marker_dir": str(tmp_path)}, token_file=str(token), command=["--", "true"]
    )
    assert cli_seat_hold._cmd_seat_hold(full, runner=runner) == 0
    assert len(captured) == 1


def test_the_restore_grace_covers_a_holders_reconnect() -> None:
    assert RESTORE_GRACE_SECONDS == seat_hold.RECONNECT_MAX_SECONDS + seat_hold.GHOST_WINDOW_SECONDS


# --- helpers ----------------------------------------------------------------------


def _factory() -> Any:
    from synapse_channel.client.agent import SynapseAgent

    return SynapseAgent


def _synapse() -> list[str]:
    return [sys.executable, "-c", "from synapse_channel.cli import main; raise SystemExit(main())"]


def _alive(pid: int) -> bool:
    try:
        stat_line = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat_line.rsplit(")", 1)[1].split()[0] != "Z"


async def _until(predicate: Any, timeout: float = HANG_GUARD_SECONDS) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError("condition not reached in time")
        await asyncio.sleep(0.05)


def test_the_real_fence_operations_work_in_this_process() -> None:
    assert seat_fence.real_ops().set_death_signal(0) == 0  # 0 clears the parent-death signal
    previous = seat_fence.set_sigttou(signal.SIG_DFL)
    seat_fence.set_sigttou(previous)


@pytest.mark.parametrize("tty", [True, False])
def test_the_terminal_returns_to_the_holder_only_on_a_terminal(tty: bool) -> None:
    recorder = _Ops(tty=tty)
    seat_hold.reclaim_terminal(recorder.ops)
    expected = [f"sigttou {signal.SIG_IGN}", "tcsetpgrp 0 99", f"sigttou {signal.SIG_DFL}"]
    assert recorder.calls == (expected if tty else [])


async def test_releasing_a_holder_that_holds_nothing_is_harmless() -> None:
    holder = SeatHolder("T/seat", uri="ws://unused", token=None, factory=_factory())
    await holder.release()
    assert holder.lost


async def test_an_agent_that_ignores_sigterm_is_killed_after_the_grace(tmp_path: Path) -> None:
    ignoring = tmp_path / "ignoring"
    child = await spawn_agent(
        _python(
            "import pathlib,signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
            f"pathlib.Path({str(ignoring)!r}).touch(); time.sleep({2 * HANG_GUARD_SECONDS})"
        ),
        os.getpid(),
    )
    await _until(ignoring.exists)
    await seat_hold.stop_agent(child, grace=0.3)
    assert child.returncode == -signal.SIGKILL


def test_the_parser_takes_the_agent_command_after_the_options() -> None:
    parser = argparse.ArgumentParser()
    cli_seat_hold.add_parsers(parser.add_subparsers())
    args = parser.parse_args(
        ["seat-hold", "--identity", "T/seat", "--nonce", NONCE, "--", "codex", "resume", "x"]
    )
    assert args.func is cli_seat_hold._cmd_seat_hold
    assert args.command[-3:] == ["codex", "resume", "x"]
    captured: list[Coroutine[Any, Any, int]] = []

    def runner(coroutine: Coroutine[Any, Any, int]) -> int:
        captured.append(coroutine)
        coroutine.close()
        return 0

    bare = argparse.Namespace(
        identity="T/seat",
        nonce=NONCE,
        marker_dir=None,
        uri="ws://h",
        token_file=None,
        command=["true"],
    )
    assert cli_seat_hold._cmd_seat_hold(bare, runner=runner) == 0 and len(captured) == 1


class _Libc:
    """A loaded C library double: records each ``prctl`` call."""

    def __init__(self, calls: list[tuple[int, ...]]) -> None:
        self.calls = calls

    def prctl(self, *args: int) -> int:
        self.calls.append(args)
        return 0


def test_the_fence_loads_the_c_library_once_and_asks_for_the_parent_death_signal() -> None:
    loads: list[object] = []
    calls: list[tuple[int, ...]] = []

    def loader(name: object, use_errno: bool = False) -> _Libc:
        loads.append(name)
        return _Libc(calls)

    recorder = _Ops(tty=False)
    ops = dataclasses.replace(
        recorder.ops, set_death_signal=seat_fence.real_ops(loader).set_death_signal
    )
    assert loads == [None]
    seat_fence.fence(41, ops)
    assert loads == [None]
    assert calls == [(seat_fence.PR_SET_PDEATHSIG, int(signal.SIGTERM), 0, 0, 0)]


def test_an_unreadable_token_file_is_a_named_refusal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "absent-token"
    args = argparse.Namespace(
        identity="T/seat",
        nonce=NONCE,
        marker_dir=None,
        uri="ws://h",
        token_file=str(missing),
        command=["--", "true"],
    )

    def never(coroutine: Coroutine[Any, Any, int]) -> int:
        coroutine.close()
        raise AssertionError("nothing may run")

    assert cli_seat_hold._cmd_seat_hold(args, runner=never) == cli_seat_hold.USAGE_EXIT_CODE == 2
    out = capsys.readouterr().out.strip()
    assert (
        out == f"synapse seat-hold: cannot read the token file {missing}: No such file or directory"
    )


async def test_a_failed_start_replaces_held_with_failed(tmp_path: Path) -> None:
    """``held`` is not final: a spawn that fails turns it into ``failed``."""
    seen: list[str] = []

    async def failing(argv: Sequence[str], _pid: int) -> Any:
        seen.append(_marker(tmp_path))
        raise OSError("exec format error")

    async with running_hub() as (_hub, uri):
        code = await hold_seat(
            "T/seat", NONCE, ["agent"], uri=uri, marker_dir=tmp_path, spawner=failing, timing=FAST
        )
    assert seen == [f"held T/seat-seat {NONCE}"]
    assert code == AGENT_START_FAILED_EXIT_CODE
    assert _marker(tmp_path) == f"failed T/seat-seat {NONCE}"


class _HangingAgent:
    """A client whose hub never answers; it records whether its attempt was closed."""

    closed: list[str] = []

    def __init__(self, name: str, *_args: object, **_kwargs: object) -> None:
        self.name = name
        self.running = True
        self.last_close_code: int | None = None
        self.last_close_reason = ""
        self.callback: MessageCallback | None = None

    async def connect(self) -> None:
        try:
            await asyncio.sleep(3600)
        finally:
            _HangingAgent.closed.append(self.name)

    async def wait_until_ready(self, timeout: float = 5.0) -> bool:
        await asyncio.sleep(timeout)
        return False

    async def request_who(self, hub: str | None = None) -> None:
        return None


async def test_a_stop_during_a_reconnect_does_not_wait_for_the_registration() -> None:
    _HangingAgent.closed.clear()
    holder = SeatHolder("T/seat", uri="ws://unused", token=None, factory=_HangingAgent)
    child = await spawn_agent(["sleep", str(OUTLASTS_THE_GUARD_SECONDS)], os.getpid())
    stop = asyncio.Event()
    slow = dataclasses.replace(FAST, ready_timeout=OUTLASTS_THE_GUARD_SECONDS)
    asyncio.get_running_loop().call_later(0.3, stop.set)
    status = await asyncio.wait_for(
        supervise(holder, child, stop=stop, timing=slow), timeout=HANG_GUARD_SECONDS
    )
    assert status == 128 + signal.SIGTERM
    assert _HangingAgent.closed == ["T/seat-seat"]


# --- the holder's own pane waiter --------------------------------------------------


async def test_a_holder_with_a_wake_target_runs_its_waiter_while_the_agent_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[tuple[str, object]] = []
    online: list[list[str]] = []
    hub_ref: list[SynapseHub] = []

    class _Seat:
        def close(self) -> None:
            online.append(sorted(hub_ref[0].online_agents()))

    routed: list[object] = []

    def fake_open(target: WakeTarget, **options: Any) -> _Seat:
        events.append(("open", (target, options["agent_argv"], options["log_path"])))
        routed.extend([options["router"], options["errors"]])
        return _Seat()

    monkeypatch.setattr(sys, "stdout", io.StringIO())
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    monkeypatch.setattr(seat_waiter, "open_seat_waiter", fake_open)
    target = WakeTarget("synapse-T_seat")
    agent = _python("raise SystemExit(4)")
    async with running_hub() as (hub, uri):
        hub_ref.append(hub)
        code = await hold_seat(
            "T/seat", NONCE, agent, uri=uri, marker_dir=tmp_path, timing=FAST, wake=target
        )
    assert code == 4
    assert events == [("open", (target, agent, tmp_path / "T_seat-holder.log"))]
    # The waiter closed while the seat was still held, before the holder let go.
    assert len(online) == 1 and "T/seat-seat" in online[0]
    # Both routers are installed at the holder's start.
    assert isinstance(sys.stdout, seat_waiter.OutputRouter)
    assert isinstance(sys.stderr, seat_waiter.OutputRouter)
    assert routed == [sys.stdout, sys.stderr]


async def test_a_holder_without_a_wake_target_runs_no_waiter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def never(*_args: Any, **_options: Any) -> object:
        raise AssertionError("no waiter without a wake target")

    plain = io.StringIO()
    monkeypatch.setattr(sys, "stdout", plain)
    monkeypatch.setattr(seat_waiter, "open_seat_waiter", never)
    async with running_hub() as (_hub, uri):
        code = await hold_seat(
            "T/seat", NONCE, _python("pass"), uri=uri, marker_dir=tmp_path, timing=FAST
        )
    assert code == 0 and sys.stdout is plain


async def test_a_start_without_a_nonce_makes_a_fresh_one_each_time(tmp_path: Path) -> None:
    async with running_hub() as (_hub, uri):
        for _ in range(2):
            code = await hold_seat(
                "T/seat", None, _python("pass"), uri=uri, marker_dir=tmp_path, timing=FAST
            )
            assert code == 0
    names = sorted(path.name for path in tmp_path.glob("T_seat.*"))
    assert len(names) == 2 and all(re.fullmatch(r"T_seat\.[0-9a-f]{16}", name) for name in names)


def test_the_command_line_passes_the_wake_target_and_an_optional_nonce(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[dict[str, Any]] = []

    async def fake_hold(identity: str, nonce: str | None, argv: list[str], **options: Any) -> int:
        seen.append({"nonce": nonce, **options})
        return 0

    monkeypatch.setattr(cli_seat_hold, "hold_seat", fake_hold)
    parser = argparse.ArgumentParser()
    cli_seat_hold.add_parsers(parser.add_subparsers())
    woken = parser.parse_args(
        [
            "seat-hold",
            "--identity",
            "T/seat",
            "--wake-session",
            "synapse-T_seat",
            "--tmux-bin",
            "/x/tmux",
            "--pane-probe-interval",
            "2.5",
            "--",
            "claude",
        ]
    )
    plain = parser.parse_args(["seat-hold", "--identity", "T/seat", "--", "claude"])
    assert cli_seat_hold._cmd_seat_hold(woken, runner=asyncio.run) == 0
    assert cli_seat_hold._cmd_seat_hold(plain, runner=asyncio.run) == 0
    assert seen[0]["nonce"] is None
    assert seen[0]["wake"] == WakeTarget("synapse-T_seat", "/x/tmux", 2.5)
    assert seen[1]["wake"] is None


def test_unlink_refuses_another_users_regular_token_file(tmp_path: Path) -> None:
    path = tmp_path / f"T_seat.{NONCE}.token"
    path.write_text("secret\n", encoding="utf-8")
    with pytest.raises(OSError):
        seat_hold._unlink_own_regular(path, os.geteuid() + 1)
    assert path.read_text(encoding="utf-8") == "secret\n"


def test_the_cli_passes_the_token_file_to_the_holder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[dict[str, Any]] = []

    async def fake_hold(identity: str, nonce: str | None, argv: list[str], **options: Any) -> int:
        seen.append(options)
        return 0

    monkeypatch.setattr(cli_seat_hold, "hold_seat", fake_hold)
    token = tmp_path / "seat.token"
    token.write_text("secret\n", encoding="utf-8")
    parser = argparse.ArgumentParser()
    cli_seat_hold.add_parsers(parser.add_subparsers())
    args = parser.parse_args(
        ["seat-hold", "--identity", "T/seat", "--token-file", str(token), "--", "true"]
    )
    assert cli_seat_hold._cmd_seat_hold(args, runner=asyncio.run) == 0
    assert seen[0]["token_file"] == token
    assert seen[0]["token"] == "secret"


async def test_a_held_seat_writes_its_ledger_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from synapse_channel import session_ledger

    ledger = tmp_path / "ledger"

    def record(launcher: str) -> session_ledger.LauncherRecord:
        return session_ledger.LauncherRecord(launcher, directory=ledger)

    monkeypatch.setattr(seat_hold, "LauncherRecord", record)
    async with running_hub() as (_hub, uri):
        code = await hold_seat(
            "T/seat",
            NONCE,
            _python("raise SystemExit(4)"),
            uri=uri,
            marker_dir=tmp_path,
            timing=FAST,
        )
    assert code == 4
    start, end = list(session_ledger.read_events(ledger))
    assert (start["event"], start["launcher"], start["holder"]) == (
        "start",
        "seat-hold",
        "T/seat-seat",
    )
    assert start["tmux"] is None and start["identity"] == "T/seat"
    assert (end["event"], end["row_id"], end["exit_status"]) == ("end", start["row_id"], 4)


def test_discard_removes_only_this_starts_own_token_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = own_token_path(tmp_path, "T/seat", NONCE)
    assert own == tmp_path / f"T_seat.{NONCE}.token"
    own.write_text("secret\n", encoding="utf-8")
    other = tmp_path / "other.token"
    other.write_text("keep\n", encoding="utf-8")
    discard_own_token_file(tmp_path, "T/seat", NONCE, None)
    assert own.is_file()
    discard_own_token_file(tmp_path, "T/seat", NONCE, other)
    assert own.read_text(encoding="utf-8") == "secret\n"
    assert other.read_text(encoding="utf-8") == "keep\n"

    def unresolvable(self: Path, strict: bool = False) -> Path:
        raise OSError("unresolvable")

    monkeypatch.setattr(Path, "resolve", unresolvable)
    discard_own_token_file(tmp_path, "T/seat", NONCE, own)
    assert own.is_file()


def test_an_unsupported_platform_removes_its_own_token_file(tmp_path: Path) -> None:
    own = own_token_path(tmp_path, "T/seat", NONCE)
    own.write_text("secret\n", encoding="utf-8")
    other = tmp_path / "other.token"
    other.write_text("keep\n", encoding="utf-8")

    async def never(*_args: object) -> Any:
        raise AssertionError("no agent may start")

    code = asyncio.run(
        hold_seat(
            "T/seat",
            NONCE,
            ["true"],
            uri="ws://unused",
            marker_dir=tmp_path,
            factory=_factory(),
            spawner=never,
            platform="darwin",
            token_file=own,
        )
    )
    assert code == UNSUPPORTED_PLATFORM_EXIT_CODE
    assert not own.exists()
    assert other.is_file()


async def test_an_unheld_start_removes_its_own_token_file(tmp_path: Path) -> None:
    own = own_token_path(tmp_path, "T/seat", NONCE)
    own.write_text("secret\n", encoding="utf-8")
    other = tmp_path / "other.token"
    other.write_text("keep\n", encoding="utf-8")
    code = await hold_seat(
        "T/seat",
        NONCE,
        ["true"],
        uri=f"ws://127.0.0.1:{free_port()}",
        marker_dir=tmp_path,
        timing=FAST,
        token_file=own,
    )
    assert code == HUB_UNAVAILABLE_EXIT_CODE
    assert not own.exists()
    assert other.is_file()


async def test_the_holder_removes_only_its_own_token_file_when_the_seat_ends(
    tmp_path: Path,
) -> None:
    own = own_token_path(tmp_path, "T/seat", NONCE)
    own.write_text("secret\n", encoding="utf-8")
    other = tmp_path / "other.token"
    other.write_text("keep\n", encoding="utf-8")
    caller = tmp_path / "caller.token"
    caller.write_text("caller\n", encoding="utf-8")
    async with running_hub() as (_hub, uri):
        ended = await hold_seat(
            "T/seat",
            NONCE,
            _python("raise SystemExit(0)"),
            uri=uri,
            marker_dir=tmp_path,
            timing=FAST,
            token_file=own,
        )
        kept = await hold_seat(
            "T/seat",
            NONCE,
            _python("raise SystemExit(0)"),
            uri=uri,
            marker_dir=tmp_path,
            timing=FAST,
            token_file=caller,
        )
    assert ended == 0 and kept == 0
    assert not own.exists()
    assert other.read_text(encoding="utf-8") == "keep\n"
    assert caller.read_text(encoding="utf-8") == "caller\n"


async def test_a_hub_restart_leaves_the_token_file_until_the_holder_ends(tmp_path: Path) -> None:
    port = free_port()
    own = own_token_path(tmp_path, "T/seat", NONCE)
    own.write_text("secret\n", encoding="utf-8")
    other = tmp_path / "other.token"
    other.write_text("keep\n", encoding="utf-8")
    pid_file = tmp_path / "agent.pid"
    agent = _python(
        "import os, pathlib, time\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(60)\n"
    )
    task = None
    async with _hub_on(port) as uri:
        task = asyncio.create_task(
            hold_seat(
                "T/seat",
                NONCE,
                agent,
                uri=uri,
                marker_dir=tmp_path,
                timing=FAST,
                token_file=own,
            )
        )
        try:
            await _until(pid_file.exists)
            assert own.is_file()
            assert not task.done()
        except BaseException:
            task.cancel()
            raise
    assert task is not None and own.is_file() and not task.done()
    try:
        async with _hub_on(port):
            await asyncio.sleep(1.0)
            assert own.is_file()
            assert not task.done()
            os.kill(int(pid_file.read_text(encoding="utf-8")), signal.SIGTERM)
            code = await asyncio.wait_for(task, timeout=HANG_GUARD_SECONDS)
    finally:
        if not task.done():
            if pid_file.is_file():
                with contextlib.suppress(ProcessLookupError, ValueError):
                    os.kill(int(pid_file.read_text(encoding="utf-8")), signal.SIGKILL)
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    assert code == 128 + signal.SIGTERM
    assert not own.exists()
    assert other.is_file()
