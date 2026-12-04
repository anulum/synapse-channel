# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — subscription allowance journal integration
"""Verify private account binding, recorded resets and route-only limits."""

from __future__ import annotations

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from synapse_channel.core.allowance_ledger import (
    allowance_report,
    import_allowance,
    routing_allowances,
)
from synapse_channel.core.allowance_snapshot import AllowanceSnapshotError
from synapse_channel.core.entitlement_store import EntitlementStoreError, append_event, read_events

_AT = datetime(2026, 1, 1, tzinfo=UTC)
_NOW = _AT + timedelta(days=2)
_RESET = _AT + timedelta(days=5)


def _account(account: str = "primary", **metadata: object) -> dict[str, object]:
    """Set up a real owner-local account with an exact collector binding."""
    return {
        "event_id": f"account-{account}",
        "kind": "account",
        "recorded_at": _AT.isoformat(),
        "source": "operator",
        "confidence": "operator",
        "account_id": account,
        "label": "Private subscription",
        "status": "active",
        "allowance": {"vendor": "anthropic", "label": account, **metadata},
    }


def _reading(
    offset: int,
    used: float | None,
    *,
    account: str = "primary",
    seat: str = "P/first",
    reset: datetime | None = _RESET,
    started: bool | None = None,
    reserved: float | None = None,
) -> bytes:
    """Serialize the actual R-2 wire format with deterministic provenance."""
    windows = (
        []
        if used is None
        else [
            {
                "bucket": "seven_day",
                "used_percent": used,
                "reserved_percent": reserved,
                "plan": None,
                "window_minutes": 10080,
                "resets_at": reset.isoformat() if reset else None,
                "window_started": started,
            }
        ]
    )
    return json.dumps(
        {
            "schema": "synapse.allowance-snapshot.v1",
            "vendor": "anthropic",
            "account": account,
            "seat": seat,
            "host": "workstation",
            "source_command": "claude status line",
            "observed_at": (_AT + timedelta(hours=offset)).isoformat(),
            "cli_version": "1.2.3",
            "status": "known" if windows else "unknown",
            "reason": None if windows else "no_quota_data",
            "windows": windows,
        }
    ).encode()


def _view(store: Path, account: str = "primary") -> dict[str, Any]:
    """Read the actual private view through a fresh database connection."""
    row: dict[str, Any] = allowance_report(store, as_of=_NOW)["accounts"][account]
    return row


@pytest.fixture
def ledger(tmp_path: Path) -> Path:
    """Create an owner-only entitlement ledger with an existing account event."""
    path = tmp_path / "private" / "entitlements.db"
    assert append_event(
        path,
        _account(
            billing_cycle="monthly",
            plan="max",
            price={"amount": "12.50", "currency": "USD"},
            weekly_anchor_utc={"weekday": 1, "hour": 0, "minute": 0},
            reserve_accounts=["secondary"],
            bucket_models={"seven_day": ["affected-model"]},
        ),
    )
    return path


def test_import_caps_exact_account_and_model_across_seats(ledger: Path) -> None:
    """Record history per seat while keeping stronger evidence from another seat."""
    first = _reading(1, 60, reserved=25)
    original = read_events(ledger)
    assert import_allowance(ledger, "primary", first, now=_NOW)["inserted"] is True
    assert import_allowance(ledger, "primary", b" " + first, now=_NOW)["inserted"] is False
    second = import_allowance(ledger, "primary", _reading(2, 61, seat="P/second"), now=_NOW)
    assert second["resets"] == {}
    report = _view(ledger)
    assert report["seats"] == ["P/first", "P/second"]
    assert report["hosts"] == ["workstation"]
    assert report["price"] == {"amount": "12.50", "currency": "USD"}
    assert report["reserve_accounts"] == ["secondary"]
    assert [event["seat"] for event in report["history"]] == report["seats"]
    assert report["history"][0]["windows"][0]["models"] == ["affected-model"]
    assert report["buckets"]["seven_day"]["headroom_percent"] == "15"
    cap = routing_allowances(ledger, frozenset({"primary", "absent"}), as_of=_NOW)["primary"]
    assert cap.remaining("other-model") is None
    assert cap.remaining("affected-model") == Decimal(15)
    assert read_events(ledger) == original


def test_only_recorded_reset_changes_headroom(ledger: Path) -> None:
    """Journal out-of-band drops and anchor shifts before relaxing a bound."""
    import_allowance(ledger, "primary", _reading(1, 90), now=_NOW)
    import_allowance(ledger, "primary", _reading(2, 95, reserved=5), now=_NOW)
    assert _view(ledger)["buckets"]["seven_day"]["headroom_percent"] == "0"
    drop = import_allowance(ledger, "primary", _reading(3, 50), now=_NOW)
    assert drop["resets"] == {"seven_day": "used_percent_dropped"}
    assert _view(ledger)["buckets"]["seven_day"]["headroom_percent"] == "50"
    expected = _RESET + timedelta(days=7)
    weekly = import_allowance(ledger, "primary", _reading(4, 50, reset=expected), now=_NOW)
    assert weekly["resets"] == {}
    shifted = import_allowance(
        ledger, "primary", _reading(5, 50, reset=expected + timedelta(hours=1)), now=_NOW
    )
    assert shifted["resets"] == {"seven_day": "reset_moved_outside_anchor"}
    with sqlite3.connect(ledger) as connection:
        stored = connection.execute(
            "SELECT reading_id, reason FROM allowance_resets ORDER BY rowid"
        ).fetchall()
    assert stored == [
        (drop["reading_id"], "used_percent_dropped"),
        (shifted["reading_id"], "reset_moved_outside_anchor"),
    ]


def test_next_vendor_window_is_journalled_even_when_usage_does_not_drop(ledger: Path) -> None:
    """Observe a genuine renewal beyond the previous reset."""
    import_allowance(ledger, "primary", _reading(1, 60, reset=_AT + timedelta(hours=4)), now=_NOW)
    next_window = import_allowance(ledger, "primary", _reading(6, 60), now=_NOW)
    assert next_window["resets"] == {"seven_day": "window_renewed"}


def test_partial_out_of_order_and_dormant_observations_do_not_clear_limits(ledger: Path) -> None:
    """Retain every observation without treating absent evidence as recovered headroom."""
    import_allowance(ledger, "primary", _reading(3, 100), now=_NOW)
    for raw in (
        _reading(1, 25),
        _reading(4, None),
        _reading(5, 0, reset=None, started=False),
        _reading(6, 0, reset=_AT),
        _reading(3, 0, seat="P/other"),
    ):
        assert import_allowance(ledger, "primary", raw, now=_NOW)["resets"] == {}
    report = _view(ledger)
    assert report["buckets"]["seven_day"]["headroom_percent"] == "0"
    assert len(report["history"]) == 6
    assert report["history"][2]["reason"] == "no_quota_data"
    assert report["history"][3]["windows"][0]["window_started"] is False


def test_wrong_account_future_and_conflicting_replay_are_refused(
    ledger: Path, tmp_path: Path
) -> None:
    """Prevent provenance mistakes from changing private accounting history."""
    with pytest.raises(EntitlementStoreError, match="bind"):
        import_allowance(tmp_path / "new.db", "primary", _reading(1, 50), now=_NOW)
    with pytest.raises(EntitlementStoreError, match="no allowance binding"):
        import_allowance(ledger, "other", _reading(1, 50), now=_NOW)
    with pytest.raises(EntitlementStoreError, match="vendor and label"):
        import_allowance(ledger, "primary", _reading(1, 50, account="other"), now=_NOW)
    with pytest.raises(AllowanceSnapshotError, match="future"):
        import_allowance(ledger, "primary", _reading(49, 50), now=_NOW)
    import_allowance(ledger, "primary", _reading(1, 50), now=_NOW)
    with pytest.raises(EntitlementStoreError, match="conflicting"):
        import_allowance(ledger, "primary", _reading(1, 51), now=_NOW)
    assert len(_view(ledger)["history"]) == 1


def test_concurrent_imports_commit_one_reading(ledger: Path) -> None:
    """Serialize independent owners' retries through the existing SQLite lock."""
    payload = _reading(1, 70)

    def record() -> object:
        return import_allowance(ledger, "primary", payload, now=_NOW)["inserted"]

    with ThreadPoolExecutor(2) as executor:
        work = [executor.submit(record) for _ in range(2)]
        assert sorted(result.result() is True for result in work) == [False, True]
    assert len(_view(ledger)["history"]) == 1


def test_missing_and_corrupt_journal_do_not_modify_existing_data(
    ledger: Path, tmp_path: Path
) -> None:
    """Leave untouched both a normal legacy store and a partial allowance schema."""
    missing = tmp_path / "unknown.db"
    assert allowance_report(missing, as_of=_NOW)["accounts"] == {}
    assert routing_allowances(missing, frozenset({"primary"}), as_of=_NOW) == {}
    assert _view(ledger)["history"] == []
    assert routing_allowances(ledger, frozenset(), as_of=_NOW) == {}
    with sqlite3.connect(ledger) as connection:
        connection.execute("CREATE TABLE allowance_readings (reading_id TEXT)")
    with pytest.raises(EntitlementStoreError, match="incomplete"):
        allowance_report(ledger, as_of=_NOW)
    with pytest.raises(EntitlementStoreError, match="incomplete"):
        routing_allowances(ledger, frozenset({"primary"}), as_of=_NOW)


def test_historical_route_excludes_readings_not_yet_imported(ledger: Path) -> None:
    """Hold the prior bound in a report dated before a later reset was recorded."""
    original = _NOW - timedelta(hours=1)
    assert import_allowance(ledger, "primary", _reading(1, 90), now=original)["inserted"]
    assert import_allowance(ledger, "primary", _reading(2, 60), now=_NOW)["resets"]
    cap = routing_allowances(ledger, frozenset({"primary"}), as_of=original)["primary"]
    assert cap.remaining("affected-model") == Decimal(10)


@pytest.mark.parametrize(
    "damaged", ["[]", '{"seven_day":42}', '{"seven_day":["bad@example.invalid"]}']
)
def test_corrupt_recorded_model_bindings_refuse_to_project_allowance(
    ledger: Path, damaged: str
) -> None:
    """Refuse corrupt on-disk model associations rather than unbinding a cap."""
    import_allowance(ledger, "primary", _reading(1, 100), now=_NOW)
    with sqlite3.connect(ledger) as connection:
        connection.execute("UPDATE allowance_readings SET bucket_models = ?", (damaged,))
    with pytest.raises(EntitlementStoreError, match="cannot read allowance evidence"):
        allowance_report(ledger, as_of=_NOW)
    with pytest.raises(EntitlementStoreError, match="cannot read routing allowance evidence"):
        routing_allowances(ledger, frozenset({"primary"}), as_of=_NOW)


def test_first_failed_import_does_not_create_partial_tables(ledger: Path) -> None:
    """Refuse an invalid capture encoding before opening a write transaction."""
    raw = _reading(1, 50).decode("utf-8").encode("utf-16")
    with pytest.raises(AllowanceSnapshotError, match="snapshot JSON"):
        import_allowance(ledger, "primary", raw, now=_NOW)
    with sqlite3.connect(ledger) as connection:
        assert (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE name LIKE 'allowance_%'"
            ).fetchall()
            == []
        )
    assert not _view(ledger)["history"]
