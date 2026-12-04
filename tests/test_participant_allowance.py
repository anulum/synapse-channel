# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — allowance snapshot provenance
"""Validate the UTC observation identity used to construct allowance snapshots."""

from datetime import datetime, timedelta, timezone

import pytest

from synapse_channel.participants.allowance import AllowanceIdentity, snapshot, utc_instant


def test_snapshot_normalises_an_explicit_timestamp_and_rejects_ambiguous_identity() -> None:
    """Preserve the recorded instant while requiring an explicit UTC identity."""
    timestamp = utc_instant("2026-01-02T04:04:05+01:00")
    assert timestamp is not None
    identity = AllowanceIdentity("primary", "CORE/worker", "workstation", timestamp)
    assert snapshot("codex", identity, "1.2.3", ())["observed_at"] == "2026-01-02T03:04:05Z"
    non_utc = datetime(2026, 1, 2, tzinfo=timezone(timedelta(hours=1)))
    with pytest.raises(ValueError, match="observation time must be UTC"):
        AllowanceIdentity("primary", "CORE/worker", "workstation", non_utc)
