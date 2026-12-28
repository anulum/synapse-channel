# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — how long a test waits for something that must happen
"""One guard against a hang for every test, taken from the host that runs it.

A wait for a process or an event ends as soon as it happens, so a long guard
costs time only when something really hangs. A short one fails sound code on a
busy host: a loaded disk alone has kept an interpreter from starting for more
than eight seconds.

A test that proves that something does *not* happen states its own limit and does not use
this guard. A test that proves that the program does not wait for something lets that thing
last :data:`OUTLASTS_THE_GUARD_SECONDS` and compares with it: a loaded host cannot turn such
a test red, and a program that waits is still found.
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import TypeVar

Answer = TypeVar("Answer")
_IDLE_HOST_SECONDS = 60.0
_LONGEST_SECONDS = 240.0
"""The commands of the package refuse a time limit above five minutes.

A test hands this guard to them as such a limit, so the guard stays below that. The bound
belongs to the program, not to the host.
"""


def hang_guard_seconds(load: float, processors: int) -> float:
    """Return the guard for a host with ``load`` runnable tasks on ``processors``.

    Parameters
    ----------
    load : float
        The host's load average.
    processors : int
        The number of processors that share the load.

    Returns
    -------
    float
        Sixty seconds, times the tasks per processor when there is more than one,
        up to four minutes.
    """
    guard = _IDLE_HOST_SECONDS * max(1.0, load / max(1, processors))
    return min(guard, _LONGEST_SECONDS)


def _load() -> float:
    """Return the load of the last minute; zero where the system does not report one."""
    return os.getloadavg()[0] if hasattr(os, "getloadavg") else 0.0


HANG_GUARD_SECONDS = hang_guard_seconds(_load(), os.cpu_count() or 1)
"""The guard for this host at the start of the test run."""
OUTLASTS_THE_GUARD_SECONDS = 300
"""How long a process lives, or a period lasts, that the program under test must not wait out."""
HUB_ANSWER_SECONDS = HANG_GUARD_SECONDS / 30
"""The time in which a live hub answers one request on this host.

A test that also waits for a reply that never comes spends this time, not the whole guard.
"""


def read_until(read: Callable[[], Answer], holds: Callable[[Answer], bool]) -> Answer:
    """Read again until the answer ``holds``, up to the guard, and return that answer.

    For an answer that the product owes within a short fixed time and in which it says what it
    left out. On a loaded host such an answer can be right and incomplete.

    Parameters
    ----------
    read : Callable
        Asks once.
    holds : Callable
        Says whether an answer has what the test needs.

    Returns
    -------
    Answer
        The first answer that holds.
    """
    deadline = time.monotonic() + HANG_GUARD_SECONDS
    while not holds(answer := read()):
        assert time.monotonic() < deadline, answer
        time.sleep(0.05)
    return answer
