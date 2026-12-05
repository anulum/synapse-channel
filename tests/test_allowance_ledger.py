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
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from _allowance_fixtures import create_allowance_account, record_allowance
from synapse_channel.core.allowance_fingerprint import account_fingerprint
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
_SHORT_RESET = _AT + timedelta(hours=5)
_WEEKLY_NOON = _RESET + timedelta(hours=12)
_NOON_ANCHOR = {"weekday": 1, "hour": 12, "minute": 0}
_SOURCE = {
    "anthropic": "claude status line",
    "openai": "codex app-server account/rateLimits/read",
    "google": "agy usage --json",
}


def test_sign_in_presence_respects_the_report_evaluation_time(tmp_path: Path) -> None:
    """A later observation/import is not sign-in evidence in an earlier ledger view."""
    now = datetime.now(UTC)
    store = tmp_path / "private" / "ledger.sqlite3"
    fingerprint = account_fingerprint(os.urandom(32), "anthropic", ("disposable-account",))
    create_allowance_account(store, "account-a", now - timedelta(days=1), fingerprint=fingerprint)
    record_allowance(store, "account-a", now - timedelta(seconds=30), now, fingerprint=fingerprint)
    record_allowance(
        store,
        "account-a",
        now - timedelta(minutes=2),
        now,
        fingerprint=fingerprint,
        seat="ALLOWANCE-TEST/recorded-late",
    )
    earlier = allowance_report(store, as_of=now - timedelta(minutes=1))
    assert earlier["accounts"]["account-a"]["sign_ins"] == []
    current = allowance_report(store, as_of=now)
    assert len(current["accounts"]["account-a"]["sign_ins"]) == 2
    assert current["accounts"]["account-a"]["sign_ins"][0]["seat"] == "ALLOWANCE-TEST/one"


def test_rebinding_a_vendor_cannot_relabel_an_older_verified_sign_in(tmp_path: Path) -> None:
    """A fingerprint match alone cannot turn another vendor's old row into presence."""
    now = datetime.now(UTC)
    store = tmp_path / "private" / "ledger.sqlite3"
    fingerprint = account_fingerprint(os.urandom(32), "anthropic", ("disposable-account",))
    create_allowance_account(store, "account-a", now - timedelta(days=1), fingerprint=fingerprint)
    record_allowance(store, "account-a", now - timedelta(seconds=30), now, fingerprint=fingerprint)
    assert append_event(
        store,
        {
            "event_id": "corrected-account-a",
            "kind": "account",
            "recorded_at": now.isoformat(),
            "source": "operator",
            "confidence": "operator",
            "supersedes": "created-account-a",
            "account_id": "account-a",
            "label": "PRIVATE-OWNER-account-a",
            "status": "active",
            "allowance": {
                "vendor": "openai",
                "label": "PRIVATE-COLLECTOR-account-a",
                "fingerprints": [fingerprint],
                "require_fingerprint": True,
            },
        },
    )
    report = allowance_report(store, as_of=now)
    assert report["accounts"]["account-a"]["vendor"] == "openai"
    assert report["accounts"]["account-a"]["sign_ins"] == []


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
    vendor: str = "anthropic",
    bucket: str = "seven_day",
    duration: int = 10080,
) -> bytes:
    """Serialize the actual R-2 wire format with deterministic provenance."""
    windows = (
        []
        if used is None
        else [
            {
                "bucket": bucket,
                "used_percent": used,
                "reserved_percent": reserved,
                "plan": None,
                "window_minutes": duration,
                "resets_at": reset.isoformat() if reset else None,
                "window_started": started,
            }
        ]
    )
    return json.dumps(
        {
            "schema": "synapse.allowance-snapshot.v1",
            "vendor": vendor,
            "account": account,
            "seat": seat,
            "host": "workstation",
            "source_command": _SOURCE[vendor],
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
    with closing(sqlite3.connect(ledger)) as connection, connection:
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
    with closing(sqlite3.connect(ledger)) as connection, connection:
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
    with closing(sqlite3.connect(ledger)) as connection, connection:
        connection.execute("UPDATE allowance_readings SET bucket_models = ?", (damaged,))
    with pytest.raises(EntitlementStoreError, match="cannot read allowance evidence"):
        allowance_report(ledger, as_of=_NOW)
    with pytest.raises(EntitlementStoreError, match="cannot read routing allowance evidence"):
        routing_allowances(ledger, frozenset({"primary"}), as_of=_NOW)


def test_invalid_archived_reset_refuses_to_project_account(ledger: Path) -> None:
    """Keep a damaged reset from authorising a new allowance window."""
    assert import_allowance(ledger, "primary", _reading(1, 90), now=_NOW)["inserted"]
    reset = import_allowance(ledger, "primary", _reading(2, 10), now=_NOW)
    assert reset["resets"] == {"seven_day": "used_percent_dropped"}
    with closing(sqlite3.connect(ledger)) as connection, connection:
        connection.execute("UPDATE allowance_resets SET bucket = ''")
    original = ledger.read_bytes()

    with pytest.raises(EntitlementStoreError, match="cannot read allowance evidence") as failure:
        allowance_report(ledger, as_of=_NOW)
    assert str(failure.value.__cause__) == "invalid recorded allowance reset"
    assert ledger.read_bytes() == original


def test_reset_write_failure_rolls_back_the_reading_and_allows_retry(ledger: Path) -> None:
    """Keep the reading and paired reset atomic when the archive rejects a write."""
    assert import_allowance(ledger, "primary", _reading(1, 90), now=_NOW)["inserted"]
    with closing(sqlite3.connect(ledger)) as connection, connection:
        connection.execute(
            "CREATE TRIGGER archive_read_only BEFORE INSERT ON allowance_resets "
            "BEGIN SELECT RAISE(ABORT, 'archive is read only'); END"
        )

    with pytest.raises(EntitlementStoreError, match="cannot record allowance evidence") as failure:
        import_allowance(ledger, "primary", _reading(2, 10), now=_NOW)
    assert isinstance(failure.value.__cause__, sqlite3.IntegrityError)
    assert len(_view(ledger)["history"]) == 1

    with closing(sqlite3.connect(ledger)) as connection, connection:
        connection.execute("DROP TRIGGER archive_read_only")
    retried = import_allowance(ledger, "primary", _reading(2, 10), now=_NOW)
    assert retried["inserted"] is True
    assert retried["resets"] == {"seven_day": "used_percent_dropped"}
    assert len(_view(ledger)["history"]) == 2


def test_first_failed_import_does_not_create_partial_tables(ledger: Path) -> None:
    """Refuse an invalid capture encoding before opening a write transaction."""
    raw = _reading(1, 50).decode("utf-8").encode("utf-16")
    with pytest.raises(AllowanceSnapshotError, match="snapshot JSON"):
        import_allowance(ledger, "primary", raw, now=_NOW)
    with closing(sqlite3.connect(ledger)) as connection, connection:
        assert (
            connection.execute(
                "SELECT name FROM sqlite_master WHERE name LIKE 'allowance_%'"
            ).fetchall()
            == []
        )
    assert not _view(ledger)["history"]


@pytest.mark.parametrize(
    (
        "vendor",
        "bucket",
        "duration",
        "anchor",
        "before",
        "shift",
        "second_hour",
        "first_used",
        "first_reserved",
        "second_used",
        "expected",
    ),
    [
        ("openai", "codex:primary", 300, None, _SHORT_RESET, 1, 2, 50, 40, 50, 10),
        ("google", "gemini-pro:5h", 300, None, _SHORT_RESET, -1, 2, 20, None, 95, 5),
        ("anthropic", "five_hour", 300, _NOON_ANCHOR, _SHORT_RESET, 1, 2, 80, 20, 80, 0),
        ("anthropic", "seven_day", 10080, _NOON_ANCHOR, _WEEKLY_NOON, -1, 2, 50, None, 55, 45),
        ("google", "gemini-pro:5h", 300, None, _SHORT_RESET, 7200, 2, 50, 40, 50, 10),
        ("openai", "codex:primary", 300, None, _SHORT_RESET, 120, 5, 50, 40, 50, 10),
    ],
)
def test_clock_drift_is_not_a_reset(
    tmp_path: Path,
    vendor: str,
    bucket: str,
    duration: int,
    anchor: dict[str, int] | None,
    before: datetime,
    shift: int,
    second_hour: int,
    first_used: int,
    first_reserved: int | None,
    second_used: int,
    expected: int,
) -> None:
    """Hold the current ceiling across clock jitter and unanchored early shifts."""
    path = tmp_path / "private" / "entitlements.db"
    assert append_event(path, _account(vendor=vendor, weekly_anchor_utc=anchor))
    first = _reading(
        1,
        first_used,
        reset=before,
        reserved=first_reserved,
        vendor=vendor,
        bucket=bucket,
        duration=duration,
    )
    second = _reading(
        second_hour,
        second_used,
        reset=before + timedelta(seconds=shift),
        vendor=vendor,
        bucket=bucket,
        duration=duration,
    )
    assert import_allowance(path, "primary", first, now=_NOW)["resets"] == {}
    assert import_allowance(path, "primary", second, now=_NOW)["resets"] == {}
    assert Decimal(_view(path)["buckets"][bucket]["headroom_percent"]) == expected
    limits = routing_allowances(path, frozenset({"primary"}), as_of=_NOW)
    assert limits["primary"].remaining("candidate") == Decimal(expected)
    with closing(sqlite3.connect(path)) as connection, connection:
        assert connection.execute("SELECT COUNT(*) FROM allowance_resets").fetchone() == (0,)


def test_weekly_anchor_allows_clock_skew_when_prior_reset_is_farther_away(ledger: Path) -> None:
    """Protect the configured anchor independently of the last clock reading."""
    next_week = _RESET + timedelta(days=7)
    import_allowance(ledger, "primary", _reading(1, 50, reset=_RESET, reserved=40), now=_NOW)
    imported = import_allowance(
        ledger, "primary", _reading(2, 50, reset=next_week - timedelta(seconds=120)), now=_NOW
    )
    assert imported["resets"] == {}
    assert _view(ledger)["buckets"]["seven_day"]["headroom_percent"] == "10"


def test_same_instant_preserves_the_binding_observation(ledger: Path) -> None:
    """Keep the stricter seat and reset basis visible while preserving both reads."""
    original = _reading(1, 60, reserved=30)
    weaker = _reading(1, 20, seat="P/other", reset=None)
    import_allowance(ledger, "primary", original, now=_NOW)
    import_allowance(ledger, "primary", weaker, now=_NOW)
    report = _view(ledger)
    binding = report["buckets"]["seven_day"]
    assert binding["headroom_percent"] == "10"
    assert binding["used_percent"] == "60"
    assert binding["resets_at"] == _RESET.isoformat()
    assert binding["seat"] == "P/first"
    assert [entry["seat"] for entry in report["history"]] == ["P/first", "P/other"]


def test_legacy_jitter_reset_is_retained_for_audit_but_ignored(ledger: Path) -> None:
    """Revalidate saved resets before raising a cap or exposing an effective reset."""
    import_allowance(ledger, "primary", _reading(1, 50, reserved=40), now=_NOW)
    jitter = _reading(2, 50, reset=_RESET - timedelta(seconds=1))
    receipt = import_allowance(ledger, "primary", jitter, now=_NOW)
    legacy = "reset_moved_outside_anchor"
    row = (receipt["reading_id"], "seven_day", legacy)
    with closing(sqlite3.connect(ledger)) as connection, connection:
        connection.execute("INSERT OR REPLACE INTO allowance_resets VALUES (?, ?, ?)", row)
    report = _view(ledger)
    assert report["buckets"]["seven_day"]["headroom_percent"] == "10"
    assert report["history"][1]["resets"] == {}
    assert report["history"][1]["recorded_resets"] == {"seven_day": legacy}
    assert import_allowance(ledger, "primary", jitter, now=_NOW)["resets"] == {}
    with closing(sqlite3.connect(ledger)) as connection, connection:
        assert connection.execute(
            "SELECT reading_id, bucket, reason FROM allowance_resets"
        ).fetchall() == [row]


def test_two_readings_at_opposite_edges_of_one_weekly_anchor_hold_the_cap(ledger: Path) -> None:
    """Treat both tolerated clocks as one occurrence when the earlier edge has passed."""
    after_reset = _RESET + timedelta(hours=1)
    first = _reading(118, 50, reset=_RESET - timedelta(seconds=120), reserved=40)
    second = _reading(120, 50, reset=_RESET + timedelta(seconds=120))
    assert import_allowance(ledger, "primary", first, now=after_reset)["resets"] == {}
    assert import_allowance(ledger, "primary", second, now=after_reset)["resets"] == {}
    report = allowance_report(ledger, as_of=after_reset)["accounts"]["primary"]
    assert Decimal(report["buckets"]["seven_day"]["headroom_percent"]) == 10


def test_unanchored_five_hour_renews_after_its_previous_reset(tmp_path: Path) -> None:
    """Permit a distinct rollover for a bucket without a weekly schedule."""
    path = tmp_path / "private" / "entitlements.db"
    assert append_event(path, _account(vendor="openai"))
    first = _reading(
        1,
        50,
        reset=_SHORT_RESET,
        reserved=40,
        vendor="openai",
        bucket="codex:primary",
        duration=300,
    )
    second = _reading(
        5,
        50,
        reset=_SHORT_RESET + timedelta(hours=5),
        vendor="openai",
        bucket="codex:primary",
        duration=300,
    )
    import_allowance(path, "primary", first, now=_NOW)
    assert import_allowance(path, "primary", second, now=_NOW)["resets"] == {
        "codex:primary": "window_renewed"
    }
    assert _view(path)["buckets"]["codex:primary"]["headroom_percent"] == "50"


@pytest.mark.parametrize(("first_reset", "second_reset"), [(_RESET, None), (None, _RESET)])
def test_missing_reset_timestamp_does_not_relax_the_cap(
    ledger: Path, first_reset: datetime | None, second_reset: datetime | None
) -> None:
    """Hold the earlier cap unless both observed clocks can establish a change."""
    import_allowance(ledger, "primary", _reading(1, 50, reset=first_reset, reserved=40), now=_NOW)
    result = import_allowance(ledger, "primary", _reading(2, 50, reset=second_reset), now=_NOW)
    assert result["resets"] == {}
    assert _view(ledger)["buckets"]["seven_day"]["headroom_percent"] == "10"
