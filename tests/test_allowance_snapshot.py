# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — allowance snapshot wire validation
"""Exercise R-2 producer output and strict decoding for accounting."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest

from synapse_channel.core.allowance_snapshot import (
    ALLOWANCE_SNAPSHOT_MAX_BYTES,
    AllowanceSnapshotError,
    parse_reported_allowance,
)
from synapse_channel.participants.allowance import (
    AllowanceIdentity,
    AllowanceWindow,
    amount,
    snapshot,
)

_NOW = datetime(2026, 1, 1, tzinfo=UTC)
_IDENTITY = AllowanceIdentity("primary", "P/worker", "test", _NOW)


def _payload() -> dict[str, Any]:
    return snapshot("codex", _IDENTITY, "1.2.3", (AllowanceWindow("codex:primary", 37.5),))


def test_decodes_real_output_without_inventing_unknown_reservation() -> None:
    data = parse_reported_allowance(json.dumps(_payload()).encode())
    row = data.windows[0]
    assert row.remaining_percent == Decimal("62.5") and row.reserved_percent is None
    assert row.resets_at is None and row.window_started is None
    assert data.observed_at == _NOW and data.seat == "P/worker"


@pytest.mark.parametrize(
    "raw",
    [
        b'{"schema":0,"schema":1}',
        b"[" * 50_000,
        b"\xff",
        b"x" * (ALLOWANCE_SNAPSHOT_MAX_BYTES + 1),
    ],
)
def test_invalid_json_and_overlong_files_are_refused(raw: bytes) -> None:
    with pytest.raises(AllowanceSnapshotError):
        parse_reported_allowance(raw)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("schema", False),
        ("vendor", "xai"),
        ("source_command", "unknown command"),
        ("account", "private@example.invalid"),
        ("seat", None),
        ("host", []),
        ("observed_at", "2026-01-01"),
        ("cli_version", "private capture 1.2.3"),
        ("windows", {}),
        ("windows", []),
        ("status", "unknown"),
        ("reason", "missing"),
    ],
)
def test_closes_outer_schema(key: str, value: object) -> None:
    payload = _payload()
    payload[key] = value
    with pytest.raises(AllowanceSnapshotError):
        parse_reported_allowance(json.dumps(payload).encode())


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("bucket", "private@example.invalid"),
        ("used_percent", 100.01),
        ("used_percent", float("nan")),
        ("used_percent", True),
        ("used_percent", 1e-20),
        ("reserved_percent", "25"),
        ("window_minutes", -5),
        ("resets_at", "yesterday"),
        ("resets_at", 1_800_000_000),
        ("resets_at", False),
        ("window_started", True),
        ("window_started", 1),
        ("plan", "custom-private-plan"),
        ("extra", True),
    ],
)
def test_bad_bucket_fields_cannot_supply_budget(key: str, value: object) -> None:
    payload = _payload()
    payload["windows"][0][key] = value
    with pytest.raises(AllowanceSnapshotError):
        parse_reported_allowance(json.dumps(payload).encode())


def test_preserves_dormant_unknown_and_negative_zero() -> None:
    dormant = snapshot(
        "agy", _IDENTITY, "1.5.23", (AllowanceWindow("3p-weekly", -0.0, window_started=False),)
    )
    data = parse_reported_allowance(json.dumps(dormant).encode())
    assert str(data.windows[0].used_percent) == "0"
    assert data.windows[0].window_started is False
    unknown = snapshot("grok", _IDENTITY, None, (), reason="unavailable")
    data = parse_reported_allowance(json.dumps(unknown).encode())
    assert data.reason == "unavailable" and data.windows == ()


def test_duplicates_and_dark_grok_plan_data_do_not_enter_accounting() -> None:
    payload = _payload()
    payload["windows"].append(payload["windows"][0])
    with pytest.raises(AllowanceSnapshotError, match="duplicate"):
        parse_reported_allowance(json.dumps(payload).encode())
    payload["windows"].pop()
    payload.update(vendor="xai", source_command="grok usage --json")
    with pytest.raises(AllowanceSnapshotError, match="known allowance"):
        parse_reported_allowance(json.dumps(payload).encode())


@pytest.mark.parametrize(
    ("value", "expected"),
    [(2**53, 2.0**53), (2**53 + 1, None), (10**400, None), (float("nan"), None), (-0.0, 0.0)],
    ids=["at-the-limit", "one-above", "beyond-a-float", "nan", "negative-zero"],
)
def test_an_amount_is_compared_as_it_was_written(value: float, expected: float | None) -> None:
    """A number above the limit stays above it, although its float would equal the limit."""
    assert str(amount(value, maximum=2.0**53)) == str(expected)
