# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — a hung test must name itself, and apt setup must fail fast

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import cast

import pytest

ROOT = Path(__file__).resolve().parents[1]
# The probe really sleeps longer than pytest's faulthandler timeout. The outer
# bound is that sleep, the faulthandler timeout, and room for a slow macOS
# runner to start pytest. A child that never exits still fails and is reaped.
_FAULT_TIMEOUT_SECONDS = 0.4
_HANG_SLEEP_SECONDS = 2.0
_OUTER_BOUND_SECONDS = _HANG_SLEEP_SECONDS + _FAULT_TIMEOUT_SECONDS + 45.0


def test_faulthandler_timeout_prints_the_running_node_id(tmp_path: Path) -> None:
    """A real hang gets a complete dump, then its node id, then the child exits.

    On macOS the watcher used to report at the faulthandler deadline itself.
    Its line landed inside the dump, the dump stopped there, and the child
    never exited; the watcher running during the dump is the likely cause,
    not yet proven on macOS. The dump must now finish, naming the hung test's
    frame, before the watcher writes its line. The outer bound keeps room for a slow
    runner to start pytest; the hosted cross-os run is the macOS proof.
    """
    test_file = tmp_path / "test_hang_identity_probe.py"
    test_file.write_text(
        "import time\n\n"
        "def test_fast():\n"
        "    assert True\n\n"
        "def test_hangs():\n"
        f"    time.sleep({_HANG_SLEEP_SECONDS!r})\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    command = [
        sys.executable,
        "-m",
        "pytest",
        str(test_file),
        "--noconftest",
        "-p",
        "tools.pytest_hang_identity",
        "-p",
        "no:cacheprovider",
        "-o",
        f"faulthandler_timeout={_FAULT_TIMEOUT_SECONDS}",
        "-q",
    ]
    process = subprocess.Popen(
        command,
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=_OUTER_BOUND_SECONDS)
    except subprocess.TimeoutExpired as expired:
        process.kill()
        stdout, stderr = process.communicate()
        output = (stdout or "") + (stderr or "")
        raise AssertionError(
            "inner pytest did not exit after the hang sleep\n" + output[-2500:]
        ) from expired
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
    output = stdout + stderr
    hang_lines = [line for line in output.splitlines() if "TIMEOUT nodeid=" in line]
    assert hang_lines, output[-2500:]
    assert any(line.endswith("::test_hangs") or "::test_hangs" in line for line in hang_lines)
    assert all(not line.endswith("::test_fast") for line in hang_lines)
    assert process.returncode == 0
    lines = stderr.splitlines()
    # The node id is relative to pytest's rootdir, which depends on where tmp_path lives.
    report = next(
        index
        for index, line in enumerate(lines)
        if line.startswith("TIMEOUT nodeid=") and line.endswith("::test_hangs")
    )
    dump = next(index for index, line in enumerate(lines) if line.startswith("Timeout ("))
    frame = next(index for index, line in enumerate(lines) if line.endswith("in test_hangs"))
    assert dump < frame < report, stderr[-2500:]


def test_watch_branches_are_deterministic() -> None:
    """Halt, idle, wait, report, wait length and waking are direct decisions.

    Only arming wakes the watcher; finishing a test leaves it blocked.

    Stop and join the live session watcher before changing its arm. Clearing
    the thread pointer and joining None leaves that thread alive, and it can
    mark the due arm reported before this assertion reads it.
    """
    import tools.pytest_hang_identity as hang

    previous_stop = hang._session_stop.is_set()
    previous_arm = hang._arm
    previous_fd = hang._stderr_fd
    live = hang._session_thread
    was_alive = live is not None and live.is_alive()
    hang._stop_session_watcher()
    watcher_stopped = live is None or not live.is_alive()
    read_fd = -1
    write_fd = -1
    due: hang._Arm | None = None
    try:
        # _stop clears the global before join returns. A join timeout leaves
        # the watcher alive, so fail here before any shared-state change.
        assert watcher_stopped, "session watcher did not stop"
        hang._session_stop.set()
        assert hang._take_action(time.monotonic()) == ("halt", "")
        hang._session_stop.clear()
        hang._arm = None
        assert hang._take_action(time.monotonic()) == ("idle", "")
        stopped = hang._Arm("node::stopped", time.monotonic() + 5, stopped=True)
        hang._arm = stopped
        assert hang._take_action(time.monotonic()) == ("idle", "")
        reported = hang._Arm("node::reported", time.monotonic() - 1, reported=True)
        hang._arm = reported
        assert hang._take_action(time.monotonic()) == ("idle", "")
        waiting = hang._Arm("node::wait", time.monotonic() + 5)
        hang._arm = waiting
        assert hang._take_action(time.monotonic()) == ("wait", "")
        read_fd, write_fd = os.pipe()
        hang._stderr_fd = write_fd
        due = hang._Arm("node::due", time.monotonic() - 1)
        hang._arm = due
        assert hang._take_action(time.monotonic()) == ("report", "node::due")
        action, nodeid = hang._take_action(time.monotonic())
        assert (action, nodeid) == ("idle", "")
        hang._write_timeout("node::due")
        text = os.read(read_fd, 4096).decode()
        assert text == "TIMEOUT nodeid=node::due\n"
        assert due.reported is True
        now = time.monotonic()
        hang._arm = None
        assert hang._wait_seconds(now) is None
        hang._arm = hang._Arm("node::done", now + 5, stopped=True)
        assert hang._wait_seconds(now) is None
        hang._arm = hang._Arm("node::told", now - 1, reported=True)
        assert hang._wait_seconds(now) is None
        hang._arm = hang._Arm("node::late", now - 1)
        assert hang._wait_seconds(now) == 0.0
        hang._pause.clear()
        upcoming = hang._Arm("node::next", now + 5)
        hang._set_arm(upcoming)
        assert hang._pause.is_set()
        assert hang._wait_seconds(now) == upcoming.deadline - now
        hang._pause.clear()
        hang.pytest_runtest_logfinish("node::next", ("f", 1, "t"))
        assert upcoming.stopped is True
        assert not hang._pause.is_set()
    finally:
        if write_fd >= 0:
            os.close(write_fd)
        if read_fd >= 0:
            os.close(read_fd)
        if not watcher_stopped:
            # The join timed out. Keep the live thread recorded and leave
            # stop set so a later test cannot start a second watcher.
            hang._session_thread = live
        else:
            hang._arm = previous_arm
            hang._stderr_fd = previous_fd
            if previous_stop:
                hang._session_stop.set()
            else:
                hang._session_stop.clear()
                if was_alive:
                    hang._ensure_session_watcher()


def test_session_watcher_ignores_patched_time(monkeypatch: pytest.MonkeyPatch) -> None:
    """A scripted clock must not be consumed or spun by the session watcher."""
    import tools.pytest_hang_identity as hang

    hang._ensure_session_watcher()
    assert hang._session_thread is not None
    assert hang._session_thread.is_alive()
    monotonic_calls = 0
    sleep_calls = 0

    def fake_monotonic() -> float:
        nonlocal monotonic_calls
        monotonic_calls += 1
        return 0.0

    def fake_sleep(seconds: float) -> None:
        nonlocal sleep_calls
        del seconds
        sleep_calls += 1

    monkeypatch.setattr(time, "monotonic", fake_monotonic)
    monkeypatch.setattr(time, "sleep", fake_sleep)
    threading.Event().wait(0.2)
    assert monotonic_calls == 0
    assert sleep_calls == 0


def test_an_armed_watcher_runs_nothing_until_its_report_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After the arm wakes it once, the watcher stays blocked until the report time.

    faulthandler reads every thread's frames during its dump. A watcher that
    polled through that moment stopped the dump on macOS, so no watcher step
    may run between the arm and the report time.
    """
    import tools.pytest_hang_identity as hang

    hang._ensure_session_watcher()
    steps = 0
    decide = hang._take_action

    def counted(now: float) -> tuple[str, str]:
        nonlocal steps
        steps += 1
        return decide(now)

    monkeypatch.setattr(hang, "_take_action", counted)
    previous = hang._arm
    armed = hang._Arm("node::armed", time.monotonic() + 30)
    try:
        hang._set_arm(armed)
        deadline = time.monotonic() + 5
        while steps == 0:
            assert time.monotonic() < deadline, "arming did not wake the watcher"
            threading.Event().wait(0.01)
        woken = steps
        threading.Event().wait(0.5)
        assert steps == woken
        assert armed.reported is False
    finally:
        armed.stopped = True
        with hang._arm_lock:
            hang._arm = previous


def test_idle_hooks_and_a_bad_timeout_do_not_report(monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing config, a bad ini value, and a closed stderr do not name a test."""
    import tools.pytest_hang_identity as hang

    previous_config = hang._config
    previous_fd = hang._stderr_fd
    try:
        hang._config = None
        hang._stderr_fd = -1
        assert hang._limit() == 0.0
        hang._write_timeout("node::silent")
        hang.pytest_runtest_logstart("node::idle", ("f", 1, "t"))
        assert hang._arm is None or hang._arm.nodeid != "node::idle"
        hang.pytest_runtest_logfinish("node::absent", ("f", 1, "t"))

        class _BadIni:
            def getini(self, name: str) -> str:
                del name
                return "nope"

        hang._config = cast(pytest.Config, _BadIni())
        assert hang._limit() == 0.0

        class _EmptyIni:
            def getini(self, name: str) -> str:
                del name
                return ""

        hang._config = cast(pytest.Config, _EmptyIni())
        assert hang._limit() == 0.0

        monkeypatch.setattr(sys, "__stderr__", None)
        hang.pytest_configure(cast(pytest.Config, _EmptyIni()))
        assert hang._stderr_fd == -1

        def _boom(fd: int) -> int:
            del fd
            raise OSError("dup failed")

        monkeypatch.setattr(os, "dup", _boom)
        monkeypatch.setattr(sys, "__stderr__", sys.stderr)
        hang.pytest_configure(cast(pytest.Config, _EmptyIni()))
        assert hang._stderr_fd == -1
        hang.pytest_unconfigure(cast(pytest.Config, _EmptyIni()))
        assert hang._stderr_fd == -1

        class _NumericIni:
            def getini(self, name: str) -> str:
                del name
                return "0.4"

        monkeypatch.undo()
        hang._config = cast(pytest.Config, _NumericIni())
        hang._stderr_fd = -1
        hang.pytest_runtest_logstart("node::live", ("f", 1, "t"))
        assert hang._arm is not None and hang._arm.nodeid == "node::live"
        time.sleep(0.05)
        before = threading.active_count()
        for number in range(5):
            hang.pytest_runtest_logstart(f"node::live-{number}", ("f", 1, "t"))
            hang.pytest_runtest_logfinish(f"node::live-{number}", ("f", 1, "t"))
        time.sleep(0.05)
        assert threading.active_count() == before
        report_read, report_write = os.pipe()
        hang._stderr_fd = report_write
        hang._set_arm(hang._Arm("node::overdue", time.monotonic() - 1))
        # Block until the watcher reports instead of sleeping a fixed 0.15 s, which a
        # loaded macOS runner can outlast. A 10 s guard closes the write end, so a
        # watcher that never reports fails this assertion rather than hanging.
        guard = threading.Timer(10.0, os.close, (report_write,))
        guard.start()
        try:
            reported = os.read(report_read, 4096).decode()
        finally:
            guard.cancel()
        assert reported == "TIMEOUT nodeid=node::overdue\n"
        os.close(report_write)
        os.close(report_read)
        hang.pytest_runtest_logfinish("node::overdue", ("f", 1, "t"))
        assert hang._arm is not None and hang._arm.stopped is True
        hang.pytest_configure(cast(pytest.Config, _NumericIni()))
        assert hang._stderr_fd >= 0
        hang.pytest_unconfigure(cast(pytest.Config, _NumericIni()))
        assert hang._stderr_fd == -1
        assert hang._session_thread is None or not hang._session_thread.is_alive()
    finally:
        hang._config = previous_config
        hang._stderr_fd = previous_fd
        if previous_config is not None and (
            hang._session_thread is None or not hang._session_thread.is_alive()
        ):
            hang._session_stop.clear()
            hang._ensure_session_watcher()


def test_softhsm_setup_names_itself_and_times_out() -> None:
    """The PKCS#11 package install cannot consume the whole shard job timeout."""
    workflow = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "name: Install SoftHSM and the software TPM" in workflow
    assert "timeout 1200 bash -c" in workflow
    inner = workflow.split("timeout 1200 bash -c '", 1)[1].split("'", 1)[0]
    assert inner.lstrip().startswith("set -euo pipefail")
    assert (
        '--lanes linux-3.12 linux-3.11 linux-3.13 linux-3.14 linux-3.15 --count "$SHARD_COUNT"'
        in workflow
    )
    count = "${{ needs.test-timings.outputs.count }}"
    assert f"--python 3.11 3.12 3.13 3.14 3.15 --count {count}" in workflow
    assert "3.10" not in workflow
    assert "Python 3.10 journeys" not in workflow
    conftest = (ROOT / "tests/conftest.py").read_text(encoding="utf-8")
    assert 'pytest_plugins = ["tools.pytest_hang_identity"]' not in conftest
    assert '"pytest_hang_identity.py"' in conftest
    assert "pluginmanager.register" in conftest


def test_bare_pytest_loads_hang_identity_without_pythonpath() -> None:
    """The console-script pytest used by the OpenCode workflows can collect.

    Those jobs invoke ``pytest`` with no ``PYTHONPATH``. The repository root is
    then absent from ``sys.path``, and a ``tools.*`` plugin import fails before
    collection. One file from each of those command lines is enough to prove
    the shared conftest loads the watcher.
    """
    pytest_bin = Path(sys.executable).with_name("pytest")
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    commands = (
        [str(pytest_bin), "tests/test_opencode_compatibility_contract.py"],
        [str(pytest_bin), "tests/test_opencode_plugin.py"],
        [str(pytest_bin), "tests/test_opencode_editor_workflow_contract.py"],
    )
    for command in commands:
        completed = subprocess.run(
            command,
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )
        output = completed.stdout + completed.stderr
        assert "No module named tools" not in output, output[-2000:]
        assert completed.returncode == 0, output[-2000:]


def test_a_hung_event_loop_lists_the_coroutine_it_waits_in(tmp_path: Path) -> None:
    """A test blocked on a reply names the awaiting coroutines after its node id.

    The thread dump of such a hang shows only the loop idle in its selector.
    The probe awaits an event that is never set, inside a named helper, and
    gives up after the faulthandler timeout so the child exits.
    """
    test_file = tmp_path / "test_loop_hang_probe.py"
    test_file.write_text(
        "import asyncio\n\n"
        "async def wait_for_reply(event):\n"
        "    await event.wait()\n\n"
        "async def exchange():\n"
        "    event = asyncio.Event()\n"
        "    await wait_for_reply(event)\n\n"
        "def test_loop_hangs():\n"
        "    async def bounded():\n"
        "        try:\n"
        f"            await asyncio.wait_for(exchange(), {_HANG_SLEEP_SECONDS!r})\n"
        "        except asyncio.TimeoutError:\n"
        "            pass\n"
        "    asyncio.run(bounded())\n",
        encoding="utf-8",
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            str(test_file),
            "--noconftest",
            "-p",
            "tools.pytest_hang_identity",
            "-p",
            "no:cacheprovider",
            "-o",
            f"faulthandler_timeout={_FAULT_TIMEOUT_SECONDS}",
            "-q",
        ],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=_OUTER_BOUND_SECONDS,
    )
    lines = result.stderr.splitlines()
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    report = next(index for index, line in enumerate(lines) if line.startswith("TIMEOUT nodeid="))
    listing = lines[report + 1 :]
    assert any(line.startswith("PENDING TASK ") for line in listing), result.stderr[-2500:]
    waiting = [index for index, line in enumerate(listing) if line.endswith("in wait_for_reply")]
    calling = [index for index, line in enumerate(listing) if line.endswith("in exchange")]
    assert waiting and calling, result.stderr[-2500:]
    assert calling[0] < waiting[0]
    assert any(line == "  awaiting Future" for line in listing[waiting[0] :])


def test_the_task_listing_is_bounded_and_survives_a_failed_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Many tasks are counted, a deep chain is cut, and a failed scan lists nothing."""
    import asyncio

    import tools.pytest_hang_identity as hang

    async def nested(depth: int, event: asyncio.Event) -> None:
        if depth:
            await nested(depth - 1, event)
        else:
            await event.wait()

    async def scenario() -> tuple[list[str], list[str]]:
        event = asyncio.Event()
        tasks = [asyncio.create_task(nested(3, event), name=f"probe-{i}") for i in range(3)]
        await asyncio.sleep(0)
        monkeypatch.setattr(hang, "_TASK_LIMIT", 2)
        monkeypatch.setattr(hang, "_AWAIT_DEPTH", 2)
        bounded = hang._pending_task_lines()
        monkeypatch.undo()
        unbounded = hang._pending_task_lines()
        event.set()
        await asyncio.gather(*tasks)
        return bounded, unbounded

    bounded, unbounded = asyncio.run(scenario())
    headers = [line for line in bounded if line.startswith("PENDING TASK ")]
    assert len(headers) == 2
    assert any(line.startswith("PENDING TASKS not listed: ") for line in bounded)
    assert "  awaiting: deeper chain omitted" in bounded
    assert sum(line.endswith("in nested") for line in unbounded) >= 3 * 4

    def failing_scan() -> list[object]:
        raise RuntimeError("objects changed during the scan")

    import gc

    monkeypatch.setattr(gc, "get_objects", failing_scan)
    listing = hang._pending_task_lines()
    monkeypatch.undo()
    assert listing == []
    assert hang._await_chain(None) == ["  awaiting NoneType"]


def test_the_task_listing_skips_a_dead_weak_proxy() -> None:
    """A full suite holds dead weakref proxies; listing tasks must not touch them.

    ``isinstance`` dereferences a proxy and raises ``ReferenceError`` once its
    referent is gone, which broke the listing on every hosted runner.
    """
    import asyncio
    import gc
    import weakref

    import tools.pytest_hang_identity as hang

    class Referent:
        pass

    referent = Referent()
    proxies = [weakref.proxy(referent)]
    del referent
    gc.collect()
    assert any(type(item) is weakref.ProxyType for item in gc.get_objects())

    async def waiting(event: asyncio.Event) -> None:
        await event.wait()

    async def scenario() -> list[str]:
        event = asyncio.Event()
        task = asyncio.create_task(waiting(event), name="beside-a-dead-proxy")
        await asyncio.sleep(0)
        listing = hang._pending_task_lines()
        event.set()
        await task
        return listing

    listing = asyncio.run(scenario())
    assert (
        "PENDING TASK beside-a-dead-proxy "
        "coro=test_the_task_listing_skips_a_dead_weak_proxy.<locals>.waiting" in listing
    )
    assert len(proxies) == 1


def test_a_timeout_report_in_process_lists_the_pending_task() -> None:
    """The in-process report writes the node id and then each pending task's chain."""
    import asyncio

    import tools.pytest_hang_identity as hang

    async def parked_for_the_report() -> None:
        await asyncio.Event().wait()

    loop = asyncio.new_event_loop()
    task = loop.create_task(parked_for_the_report())
    read_fd, write_fd = os.pipe()
    previous_fd = hang._stderr_fd
    try:
        hang._stderr_fd = write_fd
        hang._write_timeout("node::pending")
        text = os.read(read_fd, 65536).decode()
    finally:
        hang._stderr_fd = previous_fd
        os.close(write_fd)
        os.close(read_fd)
        task.cancel()
        loop.run_until_complete(asyncio.gather(task, return_exceptions=True))
        loop.close()
    assert text.startswith("TIMEOUT nodeid=node::pending\n")
    assert "PENDING TASK" in text and "parked_for_the_report" in text
