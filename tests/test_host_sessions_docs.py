# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — host monitor rendered Python reference
"""Exercise the normal documentation renderer for the public monitor surface."""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import TextIO

import pytest

from hang_guard import HANG_GUARD_SECONDS

_DOCS_BUDGET_S = 60.0


def _await_building_marker(
    event_start: list[float],
    process: subprocess.Popen[str],
    spawned: float,
    notice: threading.Thread,
    *,
    budget: float,
) -> float:
    """Return the Building marker, failing if it never arrives inside ``budget``.

    The wait is measured from ``spawned``. A process that exits without the
    marker is a failure; the clock is not moved to the moment the wait noticed
    that exit.
    """
    deadline = spawned + budget
    while not event_start and process.poll() is None:
        if time.monotonic() >= deadline:
            break
        time.sleep(0.05)
    if process.poll() is not None:
        notice.join(HANG_GUARD_SECONDS)
    if event_start:
        return event_start[0]
    if process.poll() is None:
        process.kill()
        process.wait()
    raise AssertionError("mkdocs did not report Building within the start budget")


def _await_build_from_marker(
    process: subprocess.Popen[str], started: float, *, budget: float
) -> None:
    """Wait out the build, allowing only the remainder of ``budget`` after the marker."""
    remaining = budget - (time.monotonic() - started)
    if remaining <= 0:
        process.kill()
        process.wait()
        raise AssertionError("mkdocs build exceeded 60s from Building")
    try:
        process.wait(timeout=remaining)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise
    if time.monotonic() - started >= budget:
        process.kill()
        raise AssertionError("mkdocs build exceeded 60s from Building")


@pytest.mark.docs_contract
def test_host_monitor_reference_renders_source_docstrings(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    site = tmp_path / "site"
    process = subprocess.Popen(  # fixed interpreter and mkdocs module
        [sys.executable, "-u", "-m", "mkdocs", "build", "--strict", "--site-dir", str(site)],
        cwd=repository,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env={**os.environ, "PYTHONUNBUFFERED": "1"},
    )
    spawned = time.monotonic()
    assert process.stdout is not None and process.stderr is not None
    stdout_lines: list[str] = []
    stderr_lines: list[str] = []
    event_start: list[float] = []

    def _drain(pipe: TextIO, into: list[str], *, notice: bool) -> None:
        for line in pipe:
            into.append(line)
            if notice and not event_start and "Building" in line:
                event_start.append(time.monotonic())

    # The 60s build budget starts at "Building documentation", which mkdocs
    # writes on stderr. The wait for that line is bounded from spawn. A missed
    # line fails. Both pipes are drained so neither can stall the child.
    threads = (
        threading.Thread(
            target=_drain, args=(process.stdout, stdout_lines), kwargs={"notice": False}
        ),
        threading.Thread(
            target=_drain, args=(process.stderr, stderr_lines), kwargs={"notice": True}
        ),
    )
    for thread in threads:
        thread.start()
    try:
        started = _await_building_marker(
            event_start, process, spawned, threads[1], budget=_DOCS_BUDGET_S
        )
        _await_build_from_marker(process, started, budget=_DOCS_BUDGET_S)
        for thread in threads:
            thread.join(HANG_GUARD_SECONDS)
        output = "".join(stdout_lines) + "".join(stderr_lines)
        assert process.returncode == 0, output
        assert time.monotonic() - started < _DOCS_BUDGET_S
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        for thread in threads:
            thread.join(HANG_GUARD_SECONDS)
        if process.stdout is not None:
            process.stdout.close()
        if process.stderr is not None:
            process.stderr.close()
    rendered = (site / "api" / "index.html").read_text(encoding="utf-8")
    for module, symbols in {
        "host_sessions": ("HostSession", "HostObservation", "HostSessionMonitor"),
        "host_sessions_proc": (
            "ProcessIdentity",
            "ProcessMetadata",
            "KernelClock",
            "observe_process",
            "discover_processes",
            "process_metadata",
            "kernel_clock",
        ),
        "host_sessions_accounting": ("account_process", "discover_windows_processes"),
        "host_sessions_tmux": ("PaneMetadata", "observe_tmux"),
        "dashboard_host_sessions": ("load_host_grants", "host_session_response"),
        "cli_pid_monitor": ("render_host_observation", "format_runtime"),
    }.items():
        for symbol in symbols:
            assert f'id="synapse_channel.{module}.{symbol}"' in rendered
    assert 'id="synapse_channel.host_sessions.HostSessionMonitor.snapshot"' in rendered
    assert 'id="synapse_channel.host_sessions.HostObservation.to_json"' in rendered
    assert "Return an observation cached for one second per disclosure profile." in rendered
    assert "Authorise before observation and recheck grants before serialisation." in rendered


def _quiet_process(script: str) -> subprocess.Popen[str]:
    """Start a Python child whose stdout is drained the way the docs build is."""
    return subprocess.Popen(
        [sys.executable, "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def test_a_process_that_exits_without_building_fails() -> None:
    """A finished child with no Building line is not timed as a zero-length build."""
    process = _quiet_process("print('done', flush=True)")
    assert process.stdout is not None
    event_start: list[float] = []

    def _drain() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            if "Building" in line:
                event_start.append(time.monotonic())

    notice = threading.Thread(target=_drain)
    notice.start()
    try:
        with pytest.raises(AssertionError, match="Building"):
            _await_building_marker(event_start, process, time.monotonic(), notice, budget=5)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        notice.join(HANG_GUARD_SECONDS)
        if process.stdout is not None:
            process.stdout.close()
        if process.stderr is not None:
            process.stderr.close()


def test_a_build_past_the_marker_fails_without_waiting_again() -> None:
    """A marker older than the budget kills the child instead of granting another 60s."""
    process = _quiet_process("import time; time.sleep(30)")
    try:
        with pytest.raises(AssertionError, match="60s from Building"):
            _await_build_from_marker(process, time.monotonic() - 61, budget=_DOCS_BUDGET_S)
        assert process.poll() is not None
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        if process.stdout is not None:
            process.stdout.close()
        if process.stderr is not None:
            process.stderr.close()


def test_the_building_marker_wait_is_bounded() -> None:
    """A silent child cannot hold the marker wait open past the budget."""
    process = _quiet_process("import time; time.sleep(30)")
    event_start: list[float] = []
    notice = threading.Thread(target=lambda: None)
    notice.start()
    started = time.monotonic()
    try:
        with pytest.raises(AssertionError, match="Building"):
            _await_building_marker(event_start, process, started, notice, budget=0.2)
        assert time.monotonic() - started < 2
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        notice.join(HANG_GUARD_SECONDS)
        if process.stdout is not None:
            process.stdout.close()
        if process.stderr is not None:
            process.stderr.close()
