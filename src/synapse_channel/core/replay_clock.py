# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — a replay floor that wall-clock steps cannot lower
"""Keep an evicted replay timestamp inadmissible whatever the wall clock does.

A replay authority evicts a nonce once its timestamp leaves the window. If
eviction followed the raw wall clock, a forward step would evict live nonces,
and a step back would bring their timestamps inside the window again, so a
captured frame could be replayed.

:class:`ReplayClock` keeps a monotone high-water mark ``H``. Entries are
evicted only below ``H - window``, and a timestamp below ``H - window`` is
refused, so an evicted timestamp stays below the floor for good. ``H``
advances by a clock anchored to :func:`time.monotonic`: it follows the wall
clock down at once, follows it up while the wall clock is at most
:data:`REPLAY_CLOCK_TOLERANCE_SECONDS` ahead, and accepts a larger forward
difference only after it has held for :func:`replay_clock_hold_down`
seconds. A forward glitch that is stepped back within that time therefore
neither evicts live nonces nor refuses honest frames afterwards. A glitch
that lasts longer costs a refusal window of about its size, never a replay.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable

REPLAY_CLOCK_TOLERANCE_SECONDS = 1.0
"""Forward wall-clock difference the anchor follows at once (slew and drift)."""


def replay_clock_hold_down(window_seconds: float) -> float:
    """Return how long a larger forward difference must hold before it counts.

    The formula is ``max(60 s, 6 × window)``. A forward step that is reverted
    sooner never moves the floor. One that holds longer is taken as a real
    correction; if it is reverted later, frames stamped with the true time are
    refused until the wall clock passes the floor again, and nothing evicted
    can be admitted.
    """
    return max(60.0, 6.0 * float(window_seconds))


def _monotonic() -> float:
    """Read the process monotonic clock (a seam for tests)."""
    return time.monotonic()


class ReplayClock:
    """Monotonic-anchored eviction clock with a monotone replay floor.

    The constructor starts without an anchor; the first reading anchors the
    clock.

    Parameters
    ----------
    window_seconds : float
        Replay window; the floor is ``high_water - window_seconds``.
    high_water : float | None, default=None
        A high-water mark carried over from a durable store.
    monotonic : Callable[[], float] | None, default=None
        Monotonic time source; the process monotonic clock by default.
    """

    def __init__(
        self,
        *,
        window_seconds: float,
        high_water: float | None = None,
        monotonic: Callable[[], float] | None = None,
    ) -> None:
        self.window_seconds = float(window_seconds)
        self.hold_down = replay_clock_hold_down(self.window_seconds)
        self.high_water = high_water
        self._monotonic = monotonic
        self._anchor: tuple[float, float] | None = None
        self._ahead_since: float | None = None

    @property
    def floor(self) -> float | None:
        """Return the oldest admissible timestamp, or ``None`` before any reading."""
        if self.high_water is None:
            return None
        return self.high_water - self.window_seconds

    def raise_high_water(self, mark: float | None) -> None:
        """Raise the mark to ``mark`` when that reading is higher.

        ``None`` leaves the clock unchanged. A non-finite mark is refused so a
        corrupt row cannot move the floor.
        """
        if mark is None:
            return
        if not math.isfinite(mark):
            raise ValueError("replay high-water mark must be finite")
        if self.high_water is None or mark > self.high_water:
            self.high_water = mark

    def advance(self, wall_now: float) -> float:
        """Advance the high-water mark with one wall-clock reading and return the floor."""
        mono = self._monotonic() if self._monotonic is not None else _monotonic()
        if self._anchor is None:
            self._anchor = (wall_now, mono)
        anchor_wall, anchor_mono = self._anchor
        trusted = anchor_wall + (mono - anchor_mono)
        ahead = wall_now - trusted
        if ahead <= REPLAY_CLOCK_TOLERANCE_SECONDS:
            # Behind or barely ahead: follow the wall clock. The floor never falls,
            # because the high-water mark below only grows.
            self._anchor = (wall_now, mono)
            self._ahead_since = None
            evict_now = wall_now
        elif self._ahead_since is not None and mono - self._ahead_since >= self.hold_down:
            self._anchor = (wall_now, mono)
            self._ahead_since = None
            evict_now = wall_now
        else:
            if self._ahead_since is None:
                self._ahead_since = mono
            evict_now = trusted
        if self.high_water is None or evict_now > self.high_water:
            self.high_water = evict_now
        return self.high_water - self.window_seconds
