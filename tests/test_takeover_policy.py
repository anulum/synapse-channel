# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests of the takeover rule and of the look ahead at it

from __future__ import annotations

from collections.abc import Sequence

import pytest

from synapse_channel.core.hub_counters import HubCounters
from synapse_channel.core.takeover_policy import TakeoverPolicy


def _policy(cooldown: float, window: float, threshold: int, quarantine: float) -> TakeoverPolicy:
    return TakeoverPolicy(
        cooldown=cooldown,
        window=window,
        threshold=threshold,
        quarantine=quarantine,
        counters=HubCounters(),
        clock=lambda: 0.0,
    )


@pytest.mark.parametrize(
    ("limits", "times", "verdicts"),
    [
        ((5.0, 30.0, 5, 60.0), (0.0, 4.9, 5.0, 9.9), ("accept", "cooldown", "accept", "cooldown")),
        (
            (0.0, 30.0, 3, 60.0),
            (0.0, 1.0, 2.0, 61.9, 62.0),
            ("accept", "accept", "quarantine_enter", "quarantine_active", "accept"),
        ),
        ((0.0, 10.0, 3, 60.0), (0.0, 1.0, 11.5), ("accept", "accept", "accept")),
    ],
)
def test_the_look_ahead_agrees_with_every_verdict(
    limits: tuple[float, float, int, float], times: Sequence[float], verdicts: Sequence[str]
) -> None:
    """Asking first gives the answer that the attempt gets, and changes nothing."""
    policy = _policy(*limits)
    for now, verdict in zip(times, verdicts, strict=True):
        before = policy.stamp_count("PROJ/seat")
        assert policy.refuses("PROJ/seat", now) is (verdict != "accept")
        assert policy.stamp_count("PROJ/seat") == before
        assert policy.classify("PROJ/seat", now) == verdict


def test_the_look_ahead_is_kept_per_name() -> None:
    policy = _policy(5.0, 30.0, 5, 60.0)
    assert policy.classify("PROJ/one", 0.0) == "accept"
    assert policy.refuses("PROJ/one", 1.0) is True
    assert policy.refuses("PROJ/two", 1.0) is False
