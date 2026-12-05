# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — effective history boundaries from real journal imports
"""Exercise retained history without changing the routing fold's conservative limits."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from _allowance_fixtures import create_allowance_account, record_allowance
from synapse_channel.core.allowance_account import parse_allowance_account
from synapse_channel.core.allowance_history import fold_allowance_history
from synapse_channel.core.allowance_ledger import allowance_account_observations, allowance_report


@pytest.mark.parametrize("naive_end", [False, True])
def test_retained_history_requires_both_offset_aware_boundaries(naive_end: bool) -> None:
    """An invalid public time boundary is refused even when there are no readings."""
    aware = datetime.now(UTC)
    naive = datetime(2026, 1, 1)
    with pytest.raises(ValueError, match="UTC offset"):
        fold_allowance_history(
            (),
            as_of=naive if naive_end else aware,
            account=parse_allowance_account({"vendor": "anthropic", "label": "disposable"}),
            history_since=aware if naive_end else naive,
        )


def test_effective_history_ignores_dormant_older_and_equal_time_looser_readings(
    tmp_path: Path,
) -> None:
    """Only observations that change the actual conservative fold become plot points."""
    now = datetime.now(UTC)
    path = tmp_path / "private" / "ledger.sqlite3"
    create_allowance_account(path, "account-a", now - timedelta(days=40))
    at = now - timedelta(hours=1)
    reset = now + timedelta(hours=2)
    record_allowance(path, "account-a", at, now, used=70, resets_at=reset)
    record_allowance(
        path, "account-a", at, now, used=50, resets_at=reset, seat="ALLOWANCE-TEST/looser"
    )
    record_allowance(
        path, "account-a", at, now, used=80, resets_at=reset, seat="ALLOWANCE-TEST/tighter"
    )
    record_allowance(path, "account-a", at - timedelta(minutes=1), now, used=95, resets_at=reset)
    record_allowance(path, "account-a", at + timedelta(minutes=1), now, used=0, started=False)
    record_allowance(path, "account-a", now - timedelta(seconds=30), now, used=85, resets_at=reset)
    observations = allowance_account_observations(path, as_of=now, history_since=at)
    projection = observations["account-a"].projection
    assert [point.remaining_percent for point in projection.history] == [
        Decimal("30"),
        Decimal("20"),
        Decimal("15"),
    ]
    assert all(
        point.observed_at >= at and point.reset_reason is None for point in projection.history
    )
    assert projection.buckets["five_hour"].remaining_percent == Decimal("15")
    without_history = allowance_account_observations(path, as_of=now, history_since=now)
    assert without_history["account-a"].projection.history == ()
    assert without_history["account-a"].projection.buckets == projection.buckets
    report = allowance_report(path, as_of=now)
    assert report["accounts"]["account-a"]["buckets"]["five_hour"]["headroom_percent"] == "15"
