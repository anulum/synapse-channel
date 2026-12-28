# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — shared real process observations
"""Test cache identity, disclosure and process lifetime using public snapshots."""

import contextlib
import json
import os
import select
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import cast

import pytest

from _platform_caps import PROC_AVAILABLE, requires_proc
from _portable_exec import install_posix_script
from hang_guard import HANG_GUARD_SECONDS, OUTLASTS_THE_GUARD_SECONDS, read_until
from invalid_arguments import invalid_arguments
from synapse_channel.host_sessions import (
    MAXIMUM_BUDGET_SECONDS,
    HostObservation,
    HostSessionMonitor,
)
from synapse_channel.host_sessions_proc import kernel_clock, observe_process

requires_tmux = pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux is not installed")


def test_snapshot_reports_native_process_availability(tmp_path: Path) -> None:
    observation = HostSessionMonitor(
        pids=(os.getpid(),),
        tmux_socket=str(tmp_path / "absent"),
        budget_seconds=MAXIMUM_BUDGET_SECONDS,
    ).snapshot()
    if PROC_AVAILABLE:
        assert observation.process_status == "complete"
        assert len(observation.rows) == 1
        assert observation.rows[0].pid == os.getpid()
        assert observation.rows[0].started_at_status == "observed"
    elif sys.platform == "win32":
        assert observation.process_status == "complete"
        row = observation.rows[0]
        assert row.pid == os.getpid()
        assert row.started_at is None and row.started_at_status == "unavailable"
        assert row.cwd_status == "not_requested"
    else:
        assert observation.process_status == "unavailable"
        assert observation.rows == ()


@requires_proc
def test_rows_carry_kernel_start_time_distinct_from_observation_time(tmp_path: Path) -> None:
    before = time.time()
    with subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE
    ) as child:
        try:
            observation = HostSessionMonitor(
                pids=(os.getpid(), child.pid),
                tmux_socket=str(tmp_path / "absent"),
                budget_seconds=MAXIMUM_BUDGET_SECONDS,
            ).snapshot()
        finally:
            assert child.stdin is not None
            child.stdin.close()
            child.wait(timeout=HANG_GUARD_SECONDS)
    rows = {row.pid: row for row in observation.rows}
    fresh, own = rows[child.pid], rows[os.getpid()]
    assert fresh.started_at is not None and own.started_at is not None
    assert fresh.started_at_status == own.started_at_status == "observed"
    assert before - 2.0 <= fresh.started_at <= observation.observed_at
    assert own.started_at <= fresh.started_at
    clock = kernel_clock()
    assert fresh.started_at == clock.started_at(fresh.start_ticks)
    document = json.loads(observation.to_json())
    encoded = {row["pid"]: row for row in document["rows"]}
    assert encoded[child.pid]["started_at"] == fresh.started_at
    assert encoded[child.pid]["started_at_status"] == "observed"
    assert document["observed_at"] >= encoded[child.pid]["started_at"]


@requires_proc
def test_zero_budget_withholds_every_row_as_partial(tmp_path: Path) -> None:
    observation = HostSessionMonitor(
        pids=(os.getpid(),), tmux_socket=str(tmp_path / "absent"), budget_seconds=0
    ).snapshot()
    assert observation.rows == ()
    assert observation.process_status == "partial"


@pytest.mark.parametrize("budget", [-0.001, 5.001, float("nan"), float("inf"), True, "0.25"])
def test_invalid_budget_is_refused(budget: object, pytestconfig: pytest.Config) -> None:
    errors = ("budget_seconds",) if isinstance(budget, str) else ()
    with (
        invalid_arguments(pytestconfig, "host_sessions", *errors),
        pytest.raises(ValueError, match="budget"),
    ):
        HostSessionMonitor(pids=(os.getpid(),), budget_seconds=cast(float, budget))


def _codex_sleeper(path: Path) -> Path:
    """Install a script named like a provider that waits and exits on SIGTERM.

    Its comm is the script name. A copied coreutils sleep cannot stand in: a
    multicall coreutils (uutils on Ubuntu 26.04) refuses to run under an unknown
    file name.
    """
    install_posix_script(
        path,
        ': > "$0.ready"\n'
        "trap 'kill \"$child\" 2>/dev/null; exit 0' TERM INT\n"
        'sleep "$1" &\n'
        "child=$!\n"
        'wait "$child"\n',
    )
    return path


def _chain_argv(tmp_path: Path, depth: int) -> list[str]:
    """Return argv for ``depth`` nested shells whose leaf execs a sleeper named ``codex``."""
    leaf_binary = _codex_sleeper(tmp_path / "codex")
    script = tmp_path / "chain.sh"
    script.write_text(
        '#!/bin/sh\nif [ "$1" -gt 0 ]; then "$0" $(($1 - 1)) "$2"; '
        f'else exec "$2" {OUTLASTS_THE_GUARD_SECONDS}; fi\n'
    )
    script.chmod(0o700)
    return [str(script), str(depth), str(leaf_binary)]


def _descend_to_leaf(top: int, ready: Path) -> tuple[int, ...]:
    """Follow the constructed chain after its leaf announces readiness."""
    chain = [top]
    deadline = time.monotonic() + HANG_GUARD_SECONDS
    while not ready.exists():
        assert time.monotonic() < deadline, "process chain did not announce readiness"
        time.sleep(0.005)
    while observe_process(chain[-1]).command_name != "codex":
        children = [
            int(pid)
            for task in Path(f"/proc/{chain[-1]}/task").iterdir()
            for pid in (task / "children").read_text().split()
        ]
        if children:
            chain.append(children[0])
        else:
            assert time.monotonic() < deadline, "process chain did not finish starting"
            time.sleep(0.005)
    return tuple(chain)


def _whole_scan(chain: tuple[int, ...], tmux_socket: str) -> HostObservation:
    """Observe the chain anew until one scan reached all of it.

    The scan of the processes has a quarter of a second. A busy host can use that up
    before the end of a long chain, and the monitor then says that it saw only a part.
    """
    return read_until(
        lambda: HostSessionMonitor(
            pids=chain, tmux_socket=tmux_socket, budget_seconds=MAXIMUM_BUDGET_SECONDS
        ).snapshot(),
        lambda seen: seen.process_status == "complete",
    )


def _terminate_chain(chain: tuple[int, ...], *, reap: Callable[[], object] | None = None) -> None:
    for pid in reversed(chain):
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    if reap is not None:
        reap()
    deadline = time.monotonic() + HANG_GUARD_SECONDS
    while any(Path(f"/proc/{pid}").exists() for pid in chain):
        assert time.monotonic() < deadline, "process chain was not reaped"
        time.sleep(0.01)


@requires_proc
def test_sixty_four_ancestors_without_a_pane_root_keep_the_provider_row(tmp_path: Path) -> None:
    top = subprocess.Popen(_chain_argv(tmp_path, depth=70), stdin=subprocess.DEVNULL)
    chain: tuple[int, ...] = ()
    try:
        chain = _descend_to_leaf(top.pid, tmp_path / "codex.ready")
        assert len(chain) == 71
        observation = _whole_scan(chain, str(tmp_path / "absent"))
        rows = {row.pid: row for row in observation.rows}
        assert set(rows) == set(chain)
        leaf = rows[chain[-1]]
        assert leaf.provider == "codex"
        assert leaf.identity is None and leaf.identity_source == "unknown"
        assert leaf.pane is None and leaf.started_at_status == "observed"
        assert observation.process_status == "complete"
    finally:
        _terminate_chain(chain or (top.pid,), reap=lambda: top.wait(timeout=HANG_GUARD_SECONDS))


@requires_proc
@requires_tmux
def test_budget_exhausted_during_ancestor_validation_withholds_the_row(tmp_path: Path) -> None:
    socket = str(tmp_path / "tmux.sock")
    argv = ["tmux", "-S", socket]
    subprocess.run(
        argv
        + [
            "new-session",
            "-d",
            "-s",
            "fixture",
            "-e",
            "SYN_PROJECT=MONITOR-TEST",
            "-e",
            "SYN_IDENTITY=MONITOR-TEST/deep",
            shlex.join(_chain_argv(tmp_path, depth=40)),
        ],
        check=True,
        timeout=HANG_GUARD_SECONDS,
    )
    try:
        root = int(
            subprocess.check_output(
                argv + ["display-message", "-p", "-t", "fixture", "#{pane_pid}"],
                text=True,
                timeout=HANG_GUARD_SECONDS,
            )
        )
        chain = _descend_to_leaf(root, tmp_path / "codex.ready")
        assert 41 <= len(chain) <= 42
        joined = _whole_scan(chain, socket)
        leaf = {row.pid: row for row in joined.rows}[chain[-1]]
        assert leaf.identity == "MONITOR-TEST/deep" and leaf.provider == "codex"
        assert leaf.pane is not None and joined.process_status == "complete"
        starved = HostSessionMonitor(
            pids=(chain[-1],) + chain[:-1], tmux_socket=socket, budget_seconds=0.0002
        ).snapshot()
        assert starved.process_status == "partial"
        assert all(row.pid != chain[-1] for row in starved.rows)
        _terminate_chain(chain)
    finally:
        subprocess.run(argv + ["kill-server"], check=False, timeout=HANG_GUARD_SECONDS)


@requires_proc
def test_candidate_capacity_is_partial_and_bounded(
    tmp_path: Path, record_property: Callable[[str, object], None]
) -> None:
    candidate = _codex_sleeper(tmp_path / "codex")
    children: list[subprocess.Popen[bytes]] = []
    try:
        for _ in range(257):
            children.append(subprocess.Popen([str(candidate), "300"], stdin=subprocess.DEVNULL))
        identities = {child.pid: observe_process(child.pid) for child in children}
        assert all(item.command_name == "codex" for item in identities.values())
        started = time.monotonic()
        observation = HostSessionMonitor(
            tmux_socket=str(tmp_path / "absent"), budget_seconds=5.0
        ).snapshot()
        elapsed = time.monotonic() - started
        own_rows = [row for row in observation.rows if row.pid in identities]
        record_property("collection_seconds_non_isolated", elapsed)
        record_property("returned_rows", len(observation.rows))
        record_property("owned_rows", len(own_rows))
        assert observation.process_status == "partial"
        assert 0 < len(observation.rows) <= 256
        assert len(own_rows) <= len(observation.rows)
        assert all(row.start_ticks == identities[row.pid].start_ticks for row in own_rows)
        assert all(row.provider == "codex" and row.identity is None for row in own_rows)
        assert all(row.cwd is None and row.context_id is None for row in observation.rows)
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            child.wait(timeout=HANG_GUARD_SECONDS)
    assert all(child.poll() is not None for child in children)


@requires_proc
def test_cold_snapshot_has_bounded_contention_and_recovers(tmp_path: Path) -> None:
    entered = threading.Event()
    release = threading.Event()

    def coordination() -> tuple[tuple[str, ...], tuple[tuple[str, str], ...]]:
        entered.set()
        assert release.wait(timeout=HANG_GUARD_SECONDS)
        return (), ()

    monitor = HostSessionMonitor(
        pids=(os.getpid(),),
        tmux_socket=str(tmp_path / "absent"),
        coordination=coordination,
        budget_seconds=MAXIMUM_BUDGET_SECONDS,
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(monitor.snapshot)
        try:
            assert entered.wait(timeout=HANG_GUARD_SECONDS)
            with pytest.raises(TimeoutError, match="already in progress"):
                monitor.snapshot()
        finally:
            release.set()
        assert pending.result(timeout=HANG_GUARD_SECONDS).rows[0].pid == os.getpid()
    assert monitor.snapshot().rows[0].pid == os.getpid()


@requires_proc
def test_coordination_connection_refusal_preserves_process_observation(tmp_path: Path) -> None:
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))

        def coordination() -> tuple[tuple[str, ...], tuple[tuple[str, str], ...]]:
            with socket.create_connection(reserved.getsockname(), timeout=0.1):
                return (), ()

        observation = HostSessionMonitor(
            pids=(os.getpid(),),
            tmux_socket=str(tmp_path / "absent"),
            coordination=coordination,
            budget_seconds=MAXIMUM_BUDGET_SECONDS,
        ).snapshot()
    assert observation.coordination_status == "unavailable"
    assert observation.coordination_observed_at is None
    assert observation.rows[0].presence is None
    assert observation.rows[0].pid == os.getpid()


def _shared_by_six_readers(monitor: HostSessionMonitor) -> HostObservation:
    """Read until six more readers got the observation of the first one.

    An observation serves every reader for one second. A slow machine can need longer for all
    of them, and then a later one rightly gets a new observation or is told to come back.
    """

    def read() -> list[HostObservation]:
        first = monitor.snapshot()
        with ThreadPoolExecutor(max_workers=3) as pool, contextlib.suppress(TimeoutError):
            return [first, *pool.map(lambda _: monitor.snapshot(), range(6))]
        return []

    seen = read_until(read, lambda seen: bool(seen) and all(one is seen[0] for one in seen))
    return seen[0]


@requires_proc
def test_shared_snapshot_and_field_consent(tmp_path: Path) -> None:
    monitor = HostSessionMonitor(
        pids=(os.getpid(),),
        tmux_socket=str(tmp_path / "absent"),
        budget_seconds=MAXIMUM_BUDGET_SECONDS,
    )
    first = _shared_by_six_readers(monitor)
    assert first.rows[0].pid == os.getpid()
    assert first.rows[0].cwd is None and first.rows[0].presence is None
    assert first.coordination_status == "unavailable"
    assert first.process_status == "complete"
    assert first.tmux_status == "unavailable"
    private = monitor.snapshot(paths=True)
    assert private.rows[0].cwd == os.getcwd()
    assert monitor.snapshot().rows[0].cwd is None
    assert json.loads(first.to_json())["version"] == 1
    another = HostSessionMonitor(
        pids=(os.getpid(),),
        tmux_socket=str(tmp_path / "absent"),
        budget_seconds=MAXIMUM_BUDGET_SECONDS,
    )
    assert another.snapshot().rows[0].reference == first.rows[0].reference
    assert another.snapshot().observer_instance_id != first.observer_instance_id


@pytest.mark.parametrize("pids", [(0,), (-1,), (True,), tuple(range(1, 258))])
def test_invalid_explicit_scope(pids: tuple[int, ...]) -> None:
    with pytest.raises(ValueError):
        HostSessionMonitor(pids=pids)


@pytest.mark.parametrize("value", [0, 1, "yes", None])
def test_disclosure_flags_cannot_create_unbounded_cache_profiles(
    value: object, pytestconfig: pytest.Config
) -> None:
    monitor = HostSessionMonitor(pids=(os.getpid(),))
    with (
        invalid_arguments(pytestconfig, "host_sessions", "paths"),
        pytest.raises(TypeError, match="booleans"),
    ):
        monitor.snapshot(paths=cast(bool, value))
    with (
        invalid_arguments(pytestconfig, "host_sessions", "context"),
        pytest.raises(TypeError, match="booleans"),
    ):
        monitor.snapshot(context=cast(bool, value))


@requires_proc
def test_exit_does_not_reappear_after_cache_expiry(tmp_path: Path) -> None:
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]) as child:
        monitor = HostSessionMonitor(
            pids=(child.pid,),
            tmux_socket=str(tmp_path / "absent"),
            budget_seconds=MAXIMUM_BUDGET_SECONDS,
        )
        alive = monitor.snapshot()
        assert alive.rows[0].pid == child.pid
        child.terminate()
        child.wait(timeout=HANG_GUARD_SECONDS)
    time.sleep(1.05)
    after = monitor.snapshot()
    assert after.observation_id != alive.observation_id
    assert after.rows == () and after.process_status == "partial"


@pytest.mark.parametrize("change", ["exit", "rename"])
@requires_proc
@requires_tmux
def test_process_change_during_tmux_query_withholds_discovered_process(
    tmp_path: Path, change: str
) -> None:
    argv = ["tmux", "-S", str(tmp_path / "tmux.sock")]
    subprocess.run(
        argv + ["new-session", "-d", "-s", "fixture", "sleep 600"],
        check=True,
        timeout=HANG_GUARD_SECONDS,
    )
    server = int(
        subprocess.check_output(
            argv + ["display-message", "-p", "-t", "fixture", "#{pid}"],
            text=True,
            timeout=HANG_GUARD_SECONDS,
        )
    )
    try:
        program = (
            'import ctypes,sys; print("ready",flush=True); sys.stdin.readline(); '
            'assert ctypes.CDLL(None).prctl(15,b"renamed",0,0,0)==0; '
            'print("renamed",flush=True); sys.stdin.read()'
        )
        with subprocess.Popen(
            [sys.executable, "-c", program],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        ) as child:
            try:
                assert child.stdout is not None and child.stdout.readline() == "ready\n"
                monitor = HostSessionMonitor(
                    pids=(child.pid,), tmux_socket=argv[2], budget_seconds=MAXIMUM_BUDGET_SECONDS
                )
                existing_children = {
                    int(pid)
                    for task in Path("/proc/self/task").iterdir()
                    for pid in (task / "children").read_text().split()
                }
                os.kill(server, signal.SIGSTOP)
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pending = pool.submit(monitor.snapshot)
                    deadline = time.monotonic() + 0.4
                    while True:
                        direct_children = {
                            int(pid)
                            for task in Path("/proc/self/task").iterdir()
                            for pid in (task / "children").read_text().split()
                        }
                        if direct_children - existing_children:
                            break
                        assert time.monotonic() < deadline, "tmux query did not start"
                        time.sleep(0.001)
                    if change == "exit":
                        child.terminate()
                        child.wait(timeout=HANG_GUARD_SECONDS)
                    else:
                        assert child.stdin is not None
                        child.stdin.write("rename\n")
                        child.stdin.flush()
                        assert child.stdout.readline() == "renamed\n"
                    observation = pending.result(timeout=2)
                assert observation.rows == ()
                assert observation.process_status == "partial"
                assert observation.tmux_status == "partial"
            finally:
                if child.poll() is None:
                    child.terminate()
                child.wait(timeout=HANG_GUARD_SECONDS)
    finally:
        os.kill(server, signal.SIGCONT)
        subprocess.run(argv + ["kill-server"], check=False, timeout=HANG_GUARD_SECONDS)


def _with_answer_of_tmux(monitor: HostSessionMonitor) -> HostObservation:
    """Observe until a row carries a word of tmux, which has half a second to answer.

    Without its answer no row has an identity, nor a conflict between two of them.
    """
    return read_until(
        monitor.snapshot,
        lambda seen: any(row.identity_source != "unknown" for row in seen.rows),
    )


@requires_proc
@requires_tmux
def test_exact_tmux_join_and_conflicting_assertion(tmp_path: Path) -> None:
    socket = str(tmp_path / "tmux.sock")
    argv = ["tmux", "-S", socket]
    # bash execs a simple -c command, so the pane pid becomes sleep. The login
    # shell does not, and the assertion would then watch the shell forever.
    config = tmp_path / "tmux.conf"
    config.write_text("set -g default-shell /bin/bash\n", encoding="utf-8")
    subprocess.run(
        ["tmux", "-S", socket, "-f", str(config)]
        + [
            "new-session",
            "-d",
            "-s",
            "fixture",
            "-e",
            "SYN_PROJECT=MONITOR-TEST",
            "-e",
            "SYN_IDENTITY=MONITOR-TEST/fixture",
            "sleep 600",
        ],
        check=True,
        timeout=HANG_GUARD_SECONDS,
    )
    try:
        pid = int(
            subprocess.check_output(
                argv + ["display-message", "-p", "-t", "fixture", "#{pane_pid}"],
                text=True,
                timeout=HANG_GUARD_SECONDS,
            )
        )
        # The pane shell execs sleep; observe it only after that exec, or the
        # monitor correctly drops a process whose name changed during the read.
        deadline = time.monotonic() + HANG_GUARD_SECONDS
        while observe_process(pid).command_name != "sleep":
            assert time.monotonic() < deadline, "tmux pane did not start sleep"
            time.sleep(0.01)
        monitor = HostSessionMonitor(
            pids=(pid,), tmux_socket=socket, budget_seconds=MAXIMUM_BUDGET_SECONDS
        )
        row = _with_answer_of_tmux(monitor).rows[0]
        assert row.identity == "MONITOR-TEST/fixture"
        assert row.identity_source == "tmux-session-assertion"
        assert row.attached is False and row.pane is not None
        subprocess.run(
            argv + ["set-environment", "-t", "fixture", "SYN_PROJECT", "OTHER"],
            check=True,
            timeout=HANG_GUARD_SECONDS,
        )
        conflict = _with_answer_of_tmux(
            HostSessionMonitor(
                pids=(pid,), tmux_socket=socket, budget_seconds=MAXIMUM_BUDGET_SECONDS
            )
        ).rows[0]
        assert (
            conflict.identity is None and conflict.identity_source == "conflicting-tmux-assertion"
        )
        assert conflict.reference == row.reference
        subprocess.run(
            argv + ["set-environment", "-t", "fixture", "SYN_PROJECT", "MONITOR-TEST"],
            check=True,
            timeout=HANG_GUARD_SECONDS,
        )
        subprocess.run(
            argv
            + [
                "new-session",
                "-d",
                "-t",
                "fixture",
                "-s",
                "linked",
                "-e",
                "SYN_PROJECT=MONITOR-TEST",
                "-e",
                "SYN_IDENTITY=MONITOR-TEST/other",
            ],
            check=True,
            timeout=HANG_GUARD_SECONDS,
        )
        ambiguous = _with_answer_of_tmux(
            HostSessionMonitor(
                pids=(pid,), tmux_socket=socket, budget_seconds=MAXIMUM_BUDGET_SECONDS
            )
        )
        assert ambiguous.tmux_status == "partial"
        assert len(ambiguous.rows) == 1
        assert ambiguous.rows[0].identity is None
        assert ambiguous.rows[0].identity_source == "conflicting-tmux-assertion"
        assert ambiguous.rows[0].reference == row.reference
        assert ambiguous.rows[0].session is None and ambiguous.rows[0].pane is None
        subprocess.run(
            argv + ["kill-session", "-t", "linked"], check=True, timeout=HANG_GUARD_SECONDS
        )
        recovered = _with_answer_of_tmux(
            HostSessionMonitor(
                pids=(pid,), tmux_socket=socket, budget_seconds=MAXIMUM_BUDGET_SECONDS
            )
        )
        assert recovered.tmux_status == "complete"
        assert recovered.rows[0].identity == row.identity
    finally:
        subprocess.run(argv + ["kill-server"], check=False, timeout=HANG_GUARD_SECONDS)


@requires_proc
@pytest.mark.skipif(shutil.which("bwrap") is None, reason="bubblewrap is not installed")
def test_unscoped_discovery_stops_after_256_provider_rows(tmp_path: Path) -> None:
    """A namespace small enough to scan still withholds the 257th provider row.

    A busy host can end one scan before it has read every process, so the scan is
    repeated until it reaches the limit of its rows.
    """
    from _sandbox_coverage import coverage_data_bind

    sleeper = _codex_sleeper(tmp_path / "codex")
    program = (
        "import subprocess, sys, time\n"
        "from synapse_channel.host_sessions import HostSessionMonitor\n"
        "deadline = time.monotonic() + float(sys.argv[2])\n"
        "children = [subprocess.Popen([sys.argv[1], sys.argv[2]]) for _ in range(257)]\n"
        "try:\n"
        "    monitor = HostSessionMonitor(tmux_socket='/no-tmux', budget_seconds=5)\n"
        "    observation = monitor.snapshot()\n"
        "    while len(observation.rows) < 256 and time.monotonic() < deadline:\n"
        "        observation = monitor.snapshot()\n"
        "    print(len(observation.rows), observation.process_status)\n"
        "finally:\n"
        "    for child in children:\n"
        "        child.kill()\n"
        "    for child in children:\n"
        "        child.wait()\n"
    )
    result = subprocess.run(
        [
            "bwrap",
            "--unshare-pid",
            "--die-with-parent",
            "--ro-bind",
            "/",
            "/",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            *coverage_data_bind(),
            "--",
            sys.executable,
            "-c",
            program,
            str(sleeper),
            str(HANG_GUARD_SECONDS),
        ],
        capture_output=True,
        text=True,
        timeout=2 * HANG_GUARD_SECONDS,
        check=False,
        env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src")},
    )
    assert result.returncode == 0, result.stderr
    count_text, status = result.stdout.split()
    assert count_text == "256"
    assert status == "partial"


@requires_proc
@requires_tmux
def test_tmux_descendants_keep_distinct_lifetimes_for_duplicate_seat(tmp_path: Path) -> None:
    program = tmp_path / "process_tree.py"
    ready = tmp_path / "ready"
    program.write_text("""
import ctypes, os, signal, subprocess, sys, time
from pathlib import Path
if len(sys.argv) == 2:
    assert ctypes.CDLL(None).prctl(15, b"codex", 0, 0, 0) == 0
    Path(sys.argv[1]).write_text(str(os.getpid()))
    time.sleep(600)
else:
    signal.signal(signal.SIGHUP, lambda *_: sys.exit(0))
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    children = [subprocess.Popen([sys.executable, __file__, sys.argv[1] + str(i)])
                for i in range(2)]
    try:
        for child in children:
            child.wait()
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
            child.wait()
""")
    socket = str(tmp_path / "tmux.sock")
    argv = ["tmux", "-S", socket]
    subprocess.run(
        argv
        + [
            "new-session",
            "-d",
            "-s",
            "fixture",
            "-e",
            "SYN_PROJECT=MONITOR-TEST",
            "-e",
            "SYN_IDENTITY=MONITOR-TEST/fixture",
            shlex.join([sys.executable, str(program), str(ready), "parent"]),
        ],
        check=True,
        timeout=HANG_GUARD_SECONDS,
    )
    try:
        deadline = time.monotonic() + HANG_GUARD_SECONDS
        files = [Path(str(ready) + str(i)) for i in range(2)]
        while not all(path.exists() and path.stat().st_size for path in files):
            assert time.monotonic() < deadline, "disposable children failed to start"
            time.sleep(0.01)
        children = tuple(int(path.read_text()) for path in files)
        root = int(
            subprocess.check_output(
                argv + ["display-message", "-p", "-t", "fixture", "#{pane_pid}"],
                text=True,
                timeout=HANG_GUARD_SECONDS,
            )
        )
        scope = set(children)
        for pid in children:
            for _ in range(8):
                if pid == root:
                    break
                pid = observe_process(pid).parent_pid
                scope.add(pid)
            assert pid == root
        observation = _with_answer_of_tmux(
            HostSessionMonitor(
                pids=tuple(scope), tmux_socket=socket, budget_seconds=MAXIMUM_BUDGET_SECONDS
            )
        )
        selected = [row for row in observation.rows if row.pid in children]
        assert len(selected) == 2
        assert all(row.identity == "MONITOR-TEST/fixture" for row in selected)
        assert all(row.provider == "codex" and row.duplicate_identity for row in selected)
        assert len({row.reference for row in selected}) == 2
        assert all(row.start_ticks == observe_process(row.pid).start_ticks for row in selected)
        assert all(
            not row.duplicate_identity for row in observation.rows if row.pid not in children
        )
        # The search of the whole host has a quarter of a second and finds the newest process last.
        discovered = read_until(
            HostSessionMonitor(tmux_socket=socket, budget_seconds=MAXIMUM_BUDGET_SECONDS).snapshot,
            lambda seen: (
                sum(row.pid in children and row.identity_source != "unknown" for row in seen.rows)
                == 2
            ),
        )
        automatic = [row for row in discovered.rows if row.pid in children]
        assert len(automatic) == 2
        assert {row.reference for row in automatic} == {row.reference for row in selected}
        assert all(row.identity == "MONITOR-TEST/fixture" for row in automatic)
        assert all(row.duplicate_identity for row in automatic)
        assert all(row.cwd is None and row.context_id is None for row in discovered.rows)
        assert all(row.pid != os.getpid() for row in discovered.rows)
        for pid in children:
            os.kill(pid, 15)
        deadline = time.monotonic() + HANG_GUARD_SECONDS
        while any(Path(f"/proc/{pid}").exists() for pid in children):
            assert time.monotonic() < deadline, "disposable children were not reaped"
            time.sleep(0.01)
    finally:
        subprocess.run(argv + ["kill-server"], check=False, timeout=HANG_GUARD_SECONDS)


@requires_proc
def test_an_antigravity_agy_process_is_reported_as_a_provider_session(tmp_path: Path) -> None:
    """A process whose command name is ``agy`` is a provider row, as ``codex`` is."""
    sleeper = _codex_sleeper(tmp_path / "agy")
    child = subprocess.Popen([str(sleeper), "30"], stdin=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + HANG_GUARD_SECONDS
        while observe_process(child.pid).command_name != "agy":
            assert time.monotonic() < deadline, "the agy stand-in did not start"
            time.sleep(0.005)
        observation = HostSessionMonitor(
            pids=(child.pid,),
            tmux_socket=str(tmp_path / "absent"),
            budget_seconds=MAXIMUM_BUDGET_SECONDS,
        ).snapshot()
    finally:
        child.terminate()
        child.wait(timeout=HANG_GUARD_SECONDS)
    (row,) = [row for row in observation.rows if row.pid == child.pid]
    assert row.provider == "agy"


@requires_proc
def test_provider_readiness_waits_for_the_real_leaf_exec(tmp_path: Path) -> None:
    """A real FIFO holds the chain before exec; readiness must describe the provider."""
    arguments = _chain_argv(tmp_path, depth=0)
    script = Path(arguments[0])
    script.write_text(
        script.read_text().replace(
            'exec "$2"',
            'printf before-exec > "$2.before-exec"; read -r release < "$2.exec-gate"; exec "$2"',
        )
    )
    gate = tmp_path / "codex.exec-gate"
    os.mkfifo(gate, mode=0o600)
    descriptor = os.open(gate, os.O_RDWR | os.O_NONBLOCK)
    before_exec = tmp_path / "codex.before-exec"
    os.mkfifo(before_exec, mode=0o600)
    arrival = os.open(before_exec, os.O_RDONLY | os.O_NONBLOCK)
    top = subprocess.Popen(arguments, stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        readable, _writable, _errors = select.select([arrival], [], [], HANG_GUARD_SECONDS)
        assert readable, "chain did not reach the exec gate"
        assert os.read(arrival, 64) == b"before-exec"
        monitor = HostSessionMonitor(
            pids=(top.pid,),
            tmux_socket=str(tmp_path / "absent"),
            budget_seconds=MAXIMUM_BUDGET_SECONDS,
        )
        assert monitor.snapshot().rows[0].provider is None
        assert not (tmp_path / "codex.ready").exists(), "readiness preceded provider exec"
        os.write(descriptor, b"continue\n")
        chain = _descend_to_leaf(top.pid, tmp_path / "codex.ready")
        row = (
            HostSessionMonitor(
                pids=chain,
                tmux_socket=str(tmp_path / "absent"),
                budget_seconds=MAXIMUM_BUDGET_SECONDS,
            )
            .snapshot()
            .rows[0]
        )
        assert chain == (top.pid,)
        assert row.command_name == row.provider == "codex"
    finally:
        os.killpg(top.pid, signal.SIGTERM)
        top.wait(timeout=HANG_GUARD_SECONDS)
        os.close(descriptor)
        os.close(arrival)
