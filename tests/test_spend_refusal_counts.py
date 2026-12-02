# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the spend requests refused without a record are counted and logged sparingly
"""The in-memory counter of spend refusals that write nothing.

- exactly four fixed reasons, and nothing else is accepted;
- exact totals;
- at most one warning line per reason per interval, carrying the count since the last line;
- a caller that cannot forge a log line.
"""

from __future__ import annotations

import logging

import pytest

from synapse_channel.core.spend_refusal_counts import UNRECORDED_REASONS, UnrecordedRefusals

LINE = "spend requests refused without a record"


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if LINE in record.getMessage()]


def test_the_totals_have_exactly_the_four_fixed_reasons() -> None:
    """A fresh counter holds the four reasons at zero, and no other reason is accepted."""
    counts = UnrecordedRefusals()
    assert UNRECORDED_REASONS == (
        "unknown_pool",
        "caller_not_granted",
        "foreign_reservation",
        "not_owner",
    )
    assert counts.totals() == dict.fromkeys(UNRECORDED_REASONS, 0)
    with pytest.raises(ValueError, match="unknown unrecorded refusal reason"):
        counts.record("pool-z", "hub-peer")
    for interval in (0.0, -1.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="positive number"):
            UnrecordedRefusals(interval=interval)


def test_one_line_per_reason_per_interval_carries_the_count_since_the_last_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """N refusals inside one interval log one line per reason; the totals stay exact."""
    clock = _Clock()
    counts = UnrecordedRefusals(interval=60.0, clock=clock)
    caplog.set_level(logging.WARNING, logger="synapse.hub")
    for _ in range(50):
        counts.record("unknown_pool", "hub-a")
        counts.record("caller_not_granted", "hub-b")
    clock.now += 59.0
    counts.record("unknown_pool", "hub-a")
    assert counts.totals() == {
        "unknown_pool": 51,
        "caller_not_granted": 50,
        "foreign_reservation": 0,
        "not_owner": 0,
    }
    assert _lines(caplog) == [
        "spend requests refused without a record: 1 for unknown_pool since the last report, "
        "the latest from 'hub-a'",
        "spend requests refused without a record: 1 for caller_not_granted since the last report, "
        "the latest from 'hub-b'",
    ]

    clock.now += 1.0  # exactly one interval after the first unknown_pool line
    counts.record("unknown_pool", "hub-c")
    assert _lines(caplog)[-1] == (
        "spend requests refused without a record: 51 for unknown_pool since the last report, "
        "the latest from 'hub-c'"
    )
    assert len(_lines(caplog)) == 3
    assert counts.totals()["unknown_pool"] == 52


def test_a_crafted_caller_cannot_forge_a_log_line(caplog: pytest.LogCaptureFixture) -> None:
    """The caller is formatted with %r, so a newline arrives escaped."""
    caplog.set_level(logging.WARNING, logger="synapse.hub")
    UnrecordedRefusals().record("foreign_reservation", "hub-x\nCRITICAL forged line")
    (line,) = _lines(caplog)
    assert "\n" not in line
    assert line.endswith("the latest from 'hub-x\\nCRITICAL forged line'")
