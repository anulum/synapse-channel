# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the seat agent's fence, run in its own process before it becomes the agent
"""Fence a seat's agent in its own short process, then become the agent by ``exec``.

The seat holder starts this file by path with the interpreter in isolated mode
(``-I -S``), so it loads only the standard library and nothing from the
holder's environment. The holder starts it without ``preexec_fn``: the holder's
process is then forked without running any fork handler a library registered
in it, so a library such as gRPC cannot act between the fork and this file.

The fence takes the terminal's foreground when there is one, asks the kernel
for ``SIGTERM`` when its parent dies, and checks that its parent is still the
holder. Only then does it replace itself with the agent, keeping its process
id, its process group and the parent-death signal. It tells the holder the
outcome through a pipe whose write end closes on ``exec``:

* :data:`STARTED` alone, then end of file: the agent is running;
* :data:`REFUSED` and a reason, possibly after :data:`STARTED`: the agent was
  not executed, and this process exits with :data:`REFUSED_EXIT_CODE` or
  :data:`EXEC_FAILED_EXIT_CODE`;
* nothing: the fence ended before it could report, which the holder treats as
  a refusal.

Usage: ``python -I -S seat_fence.py HOLDER_PID STATUS_FD -- AGENT [ARG ...]``.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import signal
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from types import FrameType
from typing import Any

PR_SET_PDEATHSIG = 1
"""The Linux ``prctl`` option that delivers a signal to a process when its parent dies."""

STARTED = b"R"
"""Written right before ``exec``; the pipe then closes when ``exec`` succeeds."""

REFUSED = b"E"
"""Written before a reason when the agent is not executed."""

REFUSED_EXIT_CODE = 70
"""Exit code when the fence refused to run the agent (``EX_SOFTWARE``)."""

EXEC_FAILED_EXIT_CODE = 127
"""Exit code when the agent's command could not be executed."""

USAGE_EXIT_CODE = 64
"""Exit code for a malformed command line (``EX_USAGE``); nothing is reported."""

SignalHandler = Callable[[int, FrameType | None], object] | int | signal.Handlers | None
"""A signal disposition as :func:`signal.signal` accepts and returns it."""


class FenceRefused(Exception):
    """A fence step failed; the agent must not be executed."""


@dataclass(frozen=True, slots=True)
class FenceOps:
    """The process operations the fence uses; a parameter so each step is checked in-process."""

    isatty: Callable[[int], bool]
    getpgrp: Callable[[], int]
    tcsetpgrp: Callable[[int, int], None]
    set_sigttou: Callable[[SignalHandler], SignalHandler]
    set_death_signal: Callable[[int], int]
    getppid: Callable[[], int]
    set_inheritable: Callable[[int, bool], None]
    write: Callable[[int, bytes], int]
    execvp: Callable[[str, list[str]], object]


def resolve_death_signal(loader: Callable[..., Any] | None = None) -> Callable[[int], int]:
    """Load the C library's ``prctl`` and return a setter for the parent-death signal."""
    prctl = (loader or ctypes.CDLL)(None, use_errno=True).prctl

    def set_death_signal(signum: int) -> int:
        """Ask the kernel to send ``signum`` to this process when its parent dies."""
        return int(prctl(PR_SET_PDEATHSIG, signum, 0, 0, 0))

    return set_death_signal


def set_sigttou(handler: SignalHandler) -> SignalHandler:
    """Set the ``SIGTTOU`` disposition and return the previous one."""
    return signal.signal(signal.SIGTTOU, handler)


def real_ops(loader: Callable[..., Any] | None = None) -> FenceOps:
    """Return the real process operations."""
    return FenceOps(
        isatty=os.isatty,
        getpgrp=os.getpgrp,
        tcsetpgrp=os.tcsetpgrp,
        set_sigttou=set_sigttou,
        set_death_signal=resolve_death_signal(loader),
        getppid=os.getppid,
        set_inheritable=os.set_inheritable,
        write=os.write,
        execvp=os.execvp,
    )


def take_terminal(ops: FenceOps) -> None:
    """Make this process group the terminal's foreground, when standard input is a terminal."""
    if not ops.isatty(0):
        return
    previous = ops.set_sigttou(signal.SIG_IGN)
    with contextlib.suppress(OSError):
        ops.tcsetpgrp(0, ops.getpgrp())
    ops.set_sigttou(previous)


def fence(holder_pid: int, ops: FenceOps) -> None:
    """Run the fence steps; raise :class:`FenceRefused` when the agent must not run.

    The process group is already this process's own: the holder asked for it at
    the start. The parent-death signal is set first and the parent is checked
    right after, so a holder that ends after the check still ends the agent;
    the terminal is taken only once the fence holds.
    """
    if ops.set_death_signal(signal.SIGTERM) != 0:
        raise FenceRefused("the kernel refused the parent-death signal")
    if ops.getppid() != holder_pid:
        raise FenceRefused("the holder ended before the agent could be fenced")
    take_terminal(ops)


def _parse(argv: Sequence[str]) -> tuple[int, int, list[str]] | None:
    """Return the holder's process id, the status descriptor and the agent, or ``None``."""
    if len(argv) < 4 or argv[2] != "--":
        return None
    try:
        holder_pid, status_fd = int(argv[0]), int(argv[1])
    except ValueError:
        return None
    if holder_pid <= 0 or status_fd < 0:
        return None
    return holder_pid, status_fd, list(argv[3:])


def main(argv: Sequence[str] | None = None, ops: FenceOps | None = None) -> int:
    """Fence the agent and execute it; return an exit code only when it was not executed."""
    parsed = _parse(sys.argv[1:] if argv is None else argv)
    if parsed is None:
        return USAGE_EXIT_CODE
    holder_pid, status_fd, agent = parsed
    real = ops or real_ops()
    try:
        fence(holder_pid, real)
    except FenceRefused as refusal:
        real.write(status_fd, REFUSED + str(refusal).encode())
        return REFUSED_EXIT_CODE
    real.set_inheritable(status_fd, False)
    real.write(status_fd, STARTED)
    try:
        real.execvp(agent[0], agent)
    except OSError as exc:
        reason = f"cannot execute {agent[0]}: {exc.strerror or exc}"
        real.write(status_fd, REFUSED + reason.encode())
    return EXEC_FAILED_EXIT_CODE


if __name__ == "__main__":
    sys.exit(main())
