# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — bounded service command processes
"""Bound service-command waits without claiming that systemd jobs were cancelled."""

from __future__ import annotations

import contextlib
import os
import signal
from collections.abc import Sequence

from synapse_channel.core import process_launch
from synapse_channel.core.finite_numbers import finite_float

DEFAULT_COMMAND_TIMEOUT = 30.0
"""Maximum seconds spent waiting for one service command, excluding process creation."""


def command_timeout(value: float) -> float:
    """Validate a positive finite command wait in seconds.

    Parameters
    ----------
    value : float
        Wait to check, in seconds.

    Returns
    -------
    float
        The wait, in seconds.

    Raises
    ------
    ValueError
        The bound is boolean, non-finite or non-positive.
    """
    seconds = finite_float(value)
    if seconds is None or seconds <= 0:
        raise ValueError("command timeout must be positive and finite")
    return seconds


def run_waker_command(
    args: Sequence[str],
    *,
    capture_output: bool = False,
    text: bool = False,
    check: bool = False,
    timeout: float = DEFAULT_COMMAND_TIMEOUT,
) -> process_launch.CompletedProcess[str]:
    """Run a captured text command, terminating its group and reaping its direct child.

    Parameters
    ----------
    args : Sequence[str]
        Fixed command arguments, executed without a shell.
    capture_output : bool, default=False
        Capture the output; it must be true.
    text : bool, default=False
        Exchange text; it must be true.
    check : bool, default=False
        Raise CalledProcessError on a non-zero exit when true.
    timeout : float, default=DEFAULT_COMMAND_TIMEOUT
        Positive finite wait in seconds; process creation is outside this bound.

    Returns
    -------
    process_launch.CompletedProcess[str]
        Captured text and the process exit code.

    Raises
    ------
    process_launch.TimeoutExpired
        The wait expired. The local process group is killed and its leader reaped; a job
        already accepted by systemd may still run.
    ValueError
        Capture mode or timeout is invalid.
    OSError
        Process creation or termination failed.
    """
    limit = command_timeout(timeout)
    if not capture_output or not text:
        raise ValueError("waker commands require captured text output")
    returncode, stdout, stderr = _run_captured_waker(args, limit)
    result = process_launch.CompletedProcess(args, returncode, stdout, stderr)
    if check:
        result.check_returncode()
    return result


def _run_captured_waker(args: Sequence[str], limit: float) -> tuple[int, str, str]:
    """Run one command and reap its group when the wait is interrupted."""
    with process_launch.spawn(
        args,
        text=True,
        stdout=process_launch.PIPE,
        stderr=process_launch.PIPE,
        start_new_session=True,
    ) as process:
        try:
            stdout, stderr = process.communicate(timeout=limit)
        except BaseException:
            # The group is ours even if its leader has exited with pipes held by a child.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            process.wait()
            raise
        return process.returncode, stdout, stderr
