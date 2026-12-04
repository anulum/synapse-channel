# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — private subscription account binding
"""Validate allowance account metadata before storing a private entitlement event."""

from __future__ import annotations

from pathlib import Path

import pytest

from synapse_channel.core.entitlement_store import EntitlementStoreError, append_event

_REQUIRED = {"vendor": "anthropic", "label": "private-one"}


@pytest.mark.parametrize(
    "allowance",
    [
        {},
        {"vendor": "unknown", "label": "local"},
        {"vendor": "openai", "label": "private@example.invalid"},
        {**_REQUIRED, "plan": "private@example.invalid"},
        {**_REQUIRED, "billing_cycle": "guess"},
        {**_REQUIRED, "weekly_anchor_utc": {"weekday": 0, "hour": 0}},
        {**_REQUIRED, "weekly_anchor_utc": {"weekday": 7, "hour": 0, "minute": 0}},
        {
            "vendor": "openai",
            "label": "one",
            "weekly_anchor_utc": {"weekday": 0, "hour": 0, "minute": 0},
        },
        {**_REQUIRED, "bucket_models": []},
        {**_REQUIRED, "bucket_models": {"unsafe@example.invalid": ["model"]}},
        {**_REQUIRED, "bucket_models": {"five_hour": []}},
        {**_REQUIRED, "bucket_models": {"five_hour": "model"}},
        {**_REQUIRED, "bucket_models": {"five_hour": ["model", "model"]}},
        {**_REQUIRED, "reserve_accounts": ["wrong/id"]},
        {**_REQUIRED, "price": {"currency": "USD"}},
        {**_REQUIRED, "price": {"currency": "USD", "amount": "Infinity"}},
        {**_REQUIRED, "price": {"currency": "mixed-currency", "amount": "10"}},
    ],
)
def test_malformed_allowance_binding_never_creates_an_account_event(
    tmp_path: Path, allowance: dict[str, object]
) -> None:
    """Require closed owner metadata around the collector account binding."""
    path = tmp_path / "ledger.db"
    with pytest.raises(EntitlementStoreError):
        append_event(
            path,
            {
                "event_id": "account-1",
                "kind": "account",
                "recorded_at": "2026-01-01T00:00:00Z",
                "source": "operator",
                "confidence": "operator",
                "account_id": "private",
                "label": "Private subscription",
                "status": "active",
                "allowance": allowance,
            },
        )
    assert not path.exists()
