# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — one long bridge wait, stopped as soon as its target is lost
"""Drive real child processes through the probed bridge wait."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.pane_bridge_wait import (
    DEFAULT_BRIDGE_WAIT_TIMEOUT,
    WaitProcess,
    run_probed_wait,
    stop_wait,
)

_SLEEPER = [sys.executable, "-c", "import time; time.sleep(60)"]


class _Recorder:
    """Real :class:`subprocess.Popen` spawner that keeps the started child for checks."""

    def __init__(self) -> None:
        self.children: list[subprocess.Popen[str]] = []

    def __call__(
        self,
        args: Sequence[str],
        *,
        stdout: int,
        stderr: int,
        text: bool,
        env: Mapping[str, str],
    ) -> WaitProcess:
        child = subprocess.Popen(list(args), stdout=stdout, stderr=stderr, text=text, env=dict(env))
        self.children.append(child)
        return child


def test_a_wait_that_ends_returns_its_output_without_probing() -> None:
    """A delivered wake comes back as the child's exit code and output."""
    probes: list[int] = []

    def probe() -> int:
        probes.append(1)
        return 0

    command = [sys.executable, "-c", "print('woke')"]
    finished, refusal = run_probed_wait(command, env=os.environ, interval=30.0, probe=probe)
    assert (finished.returncode, finished.stdout, refusal) == (0, "woke\n", 0)
    assert finished.args == command
    assert probes == []
    assert DEFAULT_BRIDGE_WAIT_TIMEOUT >= 60


def test_a_refused_probe_stops_the_wait_and_reports_the_refusal() -> None:
    """The child keeps running while the probe passes and is stopped when it refuses."""
    answers = iter([0, 0, 7])
    heartbeats: list[int] = []
    spawner = _Recorder()
    finished, refusal = run_probed_wait(
        _SLEEPER,
        env=os.environ,
        interval=0.1,
        probe=lambda: next(answers),
        heartbeat=lambda: heartbeats.append(1),
        spawner=spawner,
    )
    assert (finished.returncode, finished.stdout, finished.stderr, refusal) == (2, "", "", 7)
    assert len(heartbeats) == 3
    (child,) = spawner.children
    assert child.poll() is not None


def test_a_failing_probe_still_stops_the_wait() -> None:
    """An error inside the probe never leaves the child connected."""
    spawner = _Recorder()

    def probe() -> int:
        raise RuntimeError("probe broke")

    with pytest.raises(RuntimeError, match="probe broke"):
        run_probed_wait(_SLEEPER, env=os.environ, interval=0.1, probe=probe, spawner=spawner)
    (child,) = spawner.children
    assert child.poll() is not None


def test_stopping_kills_a_child_that_ignores_sigterm_and_reaps_a_finished_one() -> None:
    """``SIGTERM`` first, ``SIGKILL`` after the grace period; an exited child is only reaped."""
    # The context managers close each child's pipes once it is stopped.
    with subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "print('ready', flush=True)\n"
            "time.sleep(60)\n",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as stubborn:
        assert stubborn.stdout is not None
        assert stubborn.stdout.readline() == "ready\n"
        assert stop_wait(stubborn, grace=0.2) == -9
    with subprocess.Popen(
        [sys.executable, "-c", "raise SystemExit(5)"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    ) as finished:
        finished.wait(timeout=HANG_GUARD_SECONDS)
        assert stop_wait(finished) == 5


@pytest.mark.parametrize("outcome", ["accepted", "refused", "probe_error", "heartbeat_error"])
def test_child_exiting_during_a_callback_closes_both_pipes(tmp_path: Path, outcome: str) -> None:
    """A wait may exit between its communicate timeout and the callback returning."""
    ready = tmp_path / "finish"
    command = [
        sys.executable,
        "-c",
        "import pathlib, sys, time\n"
        "finish = pathlib.Path(sys.argv[1])\n"
        "end = time.monotonic() + 20\n"
        "while not finish.exists() and time.monotonic() < end: time.sleep(0.01)\n"
        "print('wake')\n"
        "print('notice', file=sys.stderr)\n",
        str(ready),
    ]
    spawner = _Recorder()

    def heartbeat() -> None:
        """Let the real child write and exit while the callback owns the thread."""
        ready.touch()
        (child,) = spawner.children
        assert child.wait(timeout=HANG_GUARD_SECONDS) == 0
        if outcome == "heartbeat_error":
            raise RuntimeError("heartbeat_error")

    def probe() -> int:
        """Report the target state only after the wait has exited."""
        if outcome == "probe_error":
            raise RuntimeError("probe_error")
        return 7 if outcome == "refused" else 0

    def run() -> tuple[subprocess.CompletedProcess[str], int]:
        """Run the bridge against its real, synchronised waiter."""
        return run_probed_wait(
            command, env=os.environ, interval=0.1, probe=probe, heartbeat=heartbeat, spawner=spawner
        )

    if outcome.endswith("_error"):
        with pytest.raises(RuntimeError, match=outcome):
            run()
    else:
        result, refusal = run()
        if outcome == "refused":
            assert (result.returncode, result.stdout, result.stderr, refusal) == (2, "", "", 7)
        else:
            assert (result.returncode, result.stdout, result.stderr, refusal) == (
                0,
                "wake\n",
                "notice\n",
                0,
            )
    (child,) = spawner.children
    assert child.returncode == 0
    assert child.stdout is not None and child.stdout.closed
    assert child.stderr is not None and child.stderr.closed
