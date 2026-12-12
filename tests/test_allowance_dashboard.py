# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — real ledger dashboard allowance projections
"""Verify effective history, stale quota and verified account presence from SQLite."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from _allowance_fixtures import create_allowance_account, record_allowance
from synapse_channel.core.allowance_dashboard import allowance_dashboard_report
from synapse_channel.core.allowance_fingerprint import account_fingerprint
from synapse_channel.core.allowance_ledger import allowance_account_observations
from synapse_channel.core.entitlement_store import EntitlementStoreError


def test_missing_ledger_is_empty_and_is_not_created(tmp_path: Path) -> None:
    """An owner with no ledger receives absence without a new database."""
    path = tmp_path / "private" / "absent.sqlite3"
    report = allowance_dashboard_report(path, as_of=datetime.now(UTC), days=7)
    assert report["schema"] == "synapse.allowances.dashboard.v1"
    assert report["history_days"] == 7
    assert report["accounts"] == [] and report["sign_ins"] == []
    assert not path.exists() and not path.parent.exists()


def test_interleaved_series_stay_with_their_account_and_bucket(tmp_path: Path) -> None:
    """Each series keeps its own time order, even when the same bucket occurs in both accounts."""
    path = tmp_path / "private" / "ledger.sqlite3"
    now = datetime.now(UTC)
    for account_id in ("account-a", "account-b"):
        create_allowance_account(path, account_id, now - timedelta(days=10))
    for offset, (account_id, bucket, used) in enumerate(
        (
            ("account-a", "seven_day", 11),
            ("account-b", "seven_day", 21),
            ("account-a", "five_hour", 31),
            ("account-a", "seven_day", 41),
            ("account-b", "seven_day", 51),
        )
    ):
        observed = now - timedelta(minutes=6 - offset)
        record_allowance(path, account_id, observed, now, bucket=bucket, used=used)
    report = allowance_dashboard_report(path, as_of=now, days=7)
    accounts = report["accounts"]
    assert isinstance(accounts, list)
    assert [
        (
            account["account_id"],
            bucket["bucket"],
            [p["remaining_percent"] for p in bucket["history"]],
        )
        for account in accounts
        for bucket in account["buckets"]
    ] == [
        ("account-a", "five_hour", ["69"]),
        ("account-a", "seven_day", ["89", "59"]),
        ("account-b", "seven_day", ["79", "49"]),
    ]


def test_effective_history_keeps_the_prior_cap_and_verified_resets(tmp_path: Path) -> None:
    """A quota before the plot window constrains later points until a real reset."""
    now = datetime.now(UTC)
    store = tmp_path / "private" / "ledger.sqlite3"
    create_allowance_account(
        store, "account-a", now - timedelta(days=20), expires_at=now + timedelta(days=3)
    )
    before_reset = now - timedelta(seconds=5)
    record_allowance(
        store,
        "account-a",
        now - timedelta(days=7, seconds=30),
        now,
        used=70,
        reserved=10,
        bucket="seven_day",
        resets_at=before_reset,
    )
    record_allowance(
        store,
        "account-a",
        now - timedelta(days=6),
        now,
        used=70,
        bucket="seven_day",
        resets_at=before_reset,
    )
    record_allowance(
        store,
        "account-a",
        now - timedelta(days=5),
        now,
        used=75,
        reserved=5,
        bucket="seven_day",
        resets_at=before_reset,
    )
    record_allowance(
        store,
        "account-a",
        now - timedelta(days=4),
        now,
        used=75,
        reserved=2,
        bucket="seven_day",
        resets_at=before_reset,
    )
    reset = record_allowance(
        store,
        "account-a",
        now - timedelta(days=3),
        now,
        used=10,
        bucket="seven_day",
        resets_at=now + timedelta(days=3),
    )
    assert reset["resets"] == {"seven_day": "used_percent_dropped"}
    record_allowance(
        store,
        "account-a",
        now - timedelta(seconds=30),
        now,
        used=45,
        bucket="seven_day",
        resets_at=now + timedelta(days=3),
    )
    report = allowance_dashboard_report(store, as_of=now, days=7)
    accounts = report["accounts"]
    assert isinstance(accounts, list)
    (account,) = accounts
    (bucket,) = account["buckets"]
    assert bucket["remaining_percent"] == "55" and bucket["state"] == "fresh"
    assert [point["remaining_percent"] for point in bucket["history"]] == [
        "20",
        "20",
        "20",
        "90",
        "55",
    ]
    assert [point["reset_reason"] for point in bucket["history"]] == [
        None,
        None,
        None,
        "used_percent_dropped",
        None,
    ]
    assert account["lapses_at"] == (now + timedelta(days=3)).isoformat()
    assert account["usable"] is True
    encoded = json.dumps(report)
    assert "PRIVATE-" not in encoded and "source_command" not in encoded
    assert "reading_id" not in encoded and "account_fingerprint" not in encoded
    full = allowance_dashboard_report(store, as_of=now, days=30)
    full_accounts = full["accounts"]
    assert isinstance(full_accounts, list)
    assert len(full_accounts[0]["buckets"][0]["history"]) == 6


@pytest.mark.parametrize("age,reset_age,state", [(601, 3600, "stale"), (30, -5, "unknown")])
def test_stale_and_expired_windows_have_no_numeric_current_quota(
    tmp_path: Path, age: int, reset_age: int, state: str
) -> None:
    """Historic observations stay on the graph but never turn absence into zero."""
    now = datetime.now(UTC)
    store = tmp_path / "private" / "ledger.sqlite3"
    create_allowance_account(store, "account-a", now - timedelta(days=1))
    record_allowance(
        store,
        "account-a",
        now - timedelta(seconds=age),
        now,
        used=80,
        resets_at=now + timedelta(seconds=reset_age),
    )
    report = allowance_dashboard_report(store, as_of=now)
    accounts = report["accounts"]
    assert isinstance(accounts, list)
    (bucket,) = accounts[0]["buckets"]
    assert bucket["state"] == state and bucket["remaining_percent"] is None
    assert bucket["history"][0]["remaining_percent"] == "20"


def test_latest_verified_sign_in_wins_across_accounts_and_stale_is_not_current(
    tmp_path: Path,
) -> None:
    """One host/seat/vendor selects only its newest verified account."""
    now = datetime.now(UTC)
    store = tmp_path / "private" / "ledger.sqlite3"
    key = os.urandom(32)
    first = account_fingerprint(key, "anthropic", ("disposable-account-one",))
    second = account_fingerprint(key, "anthropic", ("disposable-account-two",))
    create_allowance_account(store, "account-a", now - timedelta(days=1), fingerprint=first)
    create_allowance_account(store, "account-b", now - timedelta(days=1), fingerprint=second)
    record_allowance(store, "account-a", now - timedelta(seconds=20), now, fingerprint=first)
    record_allowance(store, "account-b", now - timedelta(seconds=10), now, fingerprint=second)
    record_allowance(
        store,
        "account-a",
        now - timedelta(seconds=5),
        now,
        fingerprint=first,
        seat="ALLOWANCE-TEST/two",
        used=None,
    )
    record_allowance(
        store,
        "account-b",
        now - timedelta(minutes=11),
        now,
        fingerprint=second,
        host="other-test-host",
    )
    for account, fingerprint, age in [("account-a", first, 15), ("account-b", second, 25)]:
        record_allowance(
            store,
            account,
            now - timedelta(seconds=age),
            now,
            fingerprint=fingerprint,
            host="descending-test-host",
        )
    report = allowance_dashboard_report(store, as_of=now)
    sign_ins = report["sign_ins"]
    assert isinstance(sign_ins, list)
    rows = {(row["host"], row["seat"]): row for row in sign_ins}
    assert rows[("local-test", "ALLOWANCE-TEST/one")]["account_id"] == "account-b"
    assert rows[("local-test", "ALLOWANCE-TEST/two")]["account_id"] == "account-a"
    assert rows[("descending-test-host", "ALLOWANCE-TEST/one")]["account_id"] == "account-a"
    stale = rows[("other-test-host", "ALLOWANCE-TEST/one")]
    assert stale["state"] == "stale" and stale["account_id"] is None
    assert stale["last_account_id"] == "account-b"
    encoded = json.dumps(report)
    assert first not in encoded and second not in encoded and "PRIVATE-" not in encoded


def test_tied_verified_accounts_are_explicitly_unknown(tmp_path: Path) -> None:
    """Contradictory equal-time evidence does not pick an account by list order."""
    now = datetime.now(UTC)
    store = tmp_path / "private" / "ledger.sqlite3"
    key = os.urandom(32)
    for account in ["account-a", "account-b"]:
        fingerprint = account_fingerprint(key, "anthropic", ("disposable-" + account,))
        create_allowance_account(store, account, now - timedelta(days=1), fingerprint=fingerprint)
        record_allowance(store, account, now - timedelta(seconds=30), now, fingerprint=fingerprint)
    report = allowance_dashboard_report(store, as_of=now)
    rows = report["sign_ins"]
    assert isinstance(rows, list)
    (row,) = rows
    assert row["state"] == "unknown"
    assert row["account_id"] is None and row["last_account_id"] is None


def test_unverified_readings_and_future_imports_do_not_claim_sign_in(tmp_path: Path) -> None:
    """A v1 quota reading is not identity evidence; later imports stay out of as-of reads."""
    now = datetime.now(UTC)
    store = tmp_path / "private" / "ledger.sqlite3"
    create_allowance_account(store, "account-a", now - timedelta(days=1))
    record_allowance(store, "account-a", now - timedelta(seconds=30), now)
    assert allowance_dashboard_report(store, as_of=now)["sign_ins"] == []
    future = now + timedelta(minutes=1)
    record_allowance(store, "account-a", future, future, used=60)
    report = allowance_dashboard_report(store, as_of=now)
    accounts = report["accounts"]
    assert isinstance(accounts, list)
    (bucket,) = accounts[0]["buckets"]
    assert len(bucket["history"]) == 1 and bucket["remaining_percent"] == "60"


@pytest.mark.parametrize("days", [0, 1, 31, True])
def test_only_declared_history_windows_are_supported(tmp_path: Path, days: int) -> None:
    """The public projection refuses undeclared windows before creating a store."""
    with pytest.raises(ValueError, match="7 or 30"):
        allowance_dashboard_report(tmp_path / "missing", as_of=datetime.now(UTC), days=days)


def test_naive_times_and_foreign_databases_are_refused(tmp_path: Path) -> None:
    """Offset-free boundaries and unversioned files cannot become dashboard evidence."""
    path = tmp_path / "foreign.sqlite3"
    path.write_bytes(b"not an entitlement database")
    path.chmod(0o600)
    with pytest.raises(ValueError, match="UTC offset"):
        allowance_dashboard_report(path, as_of=datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="UTC offset"):
        allowance_account_observations(
            path, as_of=datetime.now(UTC), history_since=datetime(2026, 1, 1)
        )
    with pytest.raises(EntitlementStoreError):
        allowance_dashboard_report(path, as_of=datetime.now(UTC))


@pytest.mark.parametrize("target_exists", [False, True])
def test_configured_symlink_is_unavailable_even_when_its_target_is_missing(
    tmp_path: Path, target_exists: bool
) -> None:
    """An unsafe configured ledger is not silently represented as an empty account set."""
    target = tmp_path / "target.sqlite3"
    if target_exists:
        target.write_bytes(b"private unrelated contents")
        target.chmod(0o600)
    link = tmp_path / "ledger.sqlite3"
    link.symlink_to(target)
    with pytest.raises(EntitlementStoreError, match="symlink"):
        allowance_dashboard_report(link, as_of=datetime.now(UTC))
    assert link.is_symlink()
    assert (
        target.read_bytes() == b"private unrelated contents"
        if target_exists
        else not target.exists()
    )


def test_semantically_corrupt_bound_account_is_refused_without_rewriting_the_store(
    tmp_path: Path,
) -> None:
    """Real SQLite content corruption becomes a stable domain refusal on the read path."""
    path = tmp_path / "private" / "ledger.sqlite3"
    now = datetime.now(UTC)
    create_allowance_account(path, "account-a", now - timedelta(days=1))
    with closing(sqlite3.connect(path)) as connection, connection:
        (encoded,) = connection.execute(
            "SELECT payload FROM events WHERE event_id=?", ("created-account-a",)
        ).fetchone()
        event: dict[str, object] = json.loads(encoded)
        binding = event["allowance"]
        assert isinstance(binding, dict)
        binding["vendor"] = "unsupported-provider"
        connection.execute(
            "UPDATE events SET payload=? WHERE event_id=?",
            (json.dumps(event), "created-account-a"),
        )
    before = path.read_bytes()
    with pytest.raises(EntitlementStoreError, match="cannot read allowance observations"):
        allowance_dashboard_report(path, as_of=now)
    assert path.read_bytes() == before
