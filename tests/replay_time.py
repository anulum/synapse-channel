# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — elapsed time for replay-window tests
"""Let the replay clock's monotonic time follow a test's simulated wall clock.

A replay authority advances its eviction floor only with elapsed monotonic
time, so a wall-clock jump alone reads as a clock step. A test that means
"the window has passed" moves both clocks through :meth:`SimulatedTime.at`.
"""

from __future__ import annotations

import pytest

from synapse_channel.core import replay_clock


class SimulatedTime:
    """One simulated clock that both the wall-clock argument and monotonic time follow."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, start: float) -> None:
        """Pin the replay clock's monotonic source to this simulated time."""
        self.now = float(start)
        monkeypatch.setattr(replay_clock, "_monotonic", lambda: self.now)

    def at(self, now: float) -> float:
        """Move simulated time to ``now`` and return it for a ``now=`` argument."""
        self.now = float(now)
        return self.now
