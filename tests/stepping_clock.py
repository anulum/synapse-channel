# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a hub clock that a test advances by hand
"""A clock for a hub whose time windows a test has to pass, or must not pass.

A hub takes its clock as a constructor argument. With this one a lease window runs out when
the test says so. A slow machine can then neither end a window early nor leave it open.
"""

from __future__ import annotations


class SteppingClock:
    """A monotonic hub clock that stands still until the test advances it."""

    def __init__(self) -> None:
        self.now = 5_000.0

    def __call__(self) -> float:
        """Return the current time of the test, in seconds."""
        return self.now

    def advance(self, seconds: float) -> None:
        """Let ``seconds`` pass on this clock."""
        self.now += seconds
