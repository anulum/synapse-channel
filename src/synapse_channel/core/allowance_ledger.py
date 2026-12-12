# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — owner-local subscription allowance journal
"""Import and inspect allowance evidence using the private entitlement database."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from synapse_channel.core.allowance_account import AllowanceAccount, parse_allowance_account
from synapse_channel.core.allowance_history import (
    AllowanceHeadroom,
    AllowanceProjection,
    AllowanceReading,
    detect_allowance_resets,
    fold_allowance_history,
)
from synapse_channel.core.allowance_snapshot import (
    AllowanceSnapshotError,
    ReportedAllowance,
    ReportedAllowanceWindow,
    label,
    parse_reported_allowance,
)
from synapse_channel.core.entitlement_store import EntitlementStoreError, open_entitlement_store
from synapse_channel.core.entitlements import EntitlementError, active_events, parse_time
from synapse_channel.core.protocol import loads_document

_READINGS = """CREATE TABLE IF NOT EXISTS allowance_readings (
    reading_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    snapshot TEXT NOT NULL,
    bucket_models TEXT NOT NULL
)"""
_RESETS = """CREATE TABLE IF NOT EXISTS allowance_resets (
    reading_id TEXT NOT NULL REFERENCES allowance_readings(reading_id),
    bucket TEXT NOT NULL,
    reason TEXT NOT NULL CHECK(reason IN (
        'used_percent_dropped', 'window_renewed', 'reset_moved_outside_anchor'
    )),
    PRIMARY KEY (reading_id, bucket)
)"""
_RESET_REASONS = frozenset({"used_percent_dropped", "window_renewed", "reset_moved_outside_anchor"})


class AllowanceAccountMismatchError(EntitlementStoreError):
    """A reading does not belong to the account it was offered to, or to any account."""

    code = "allowance_account_mismatch"


def _active_accounts(connection: sqlite3.Connection) -> dict[str, dict[str, object]]:
    rows = connection.execute("SELECT payload FROM events ORDER BY rowid")
    entries = active_events([loads_document(row[0]) for row in rows])
    return {str(entry["account_id"]): entry for entry in entries if entry["kind"] == "account"}


def _bound_accounts(connection: sqlite3.Connection) -> dict[str, dict[str, object]]:
    return {
        key: entry for key, entry in _active_accounts(connection).items() if "allowance" in entry
    }


def bound_allowance_accounts(
    path: Path, *, include_unbound: bool = False
) -> dict[str, dict[str, object]]:
    """Read active owner account rows under one read-only ledger snapshot."""
    if not path.exists():
        return {}
    try:
        with closing(open_entitlement_store(path, read_only=True)) as connection, connection:
            connection.execute("BEGIN")
            return _active_accounts(connection) if include_unbound else _bound_accounts(connection)
    except (sqlite3.DatabaseError, ValueError) as error:
        raise EntitlementStoreError("cannot read current allowance bindings") from error


def _journal_exists(connection: sqlite3.Connection) -> bool:
    names = {
        name
        for (name,) in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name IN ('allowance_readings', 'allowance_resets')"
        )
    }
    if len(names) == 1:
        raise EntitlementStoreError("incomplete allowance journal")
    return bool(names)


def _checked_mapping(raw: str) -> dict[str, tuple[str, ...]]:
    value = loads_document(raw)
    if not isinstance(value, dict):
        raise AllowanceSnapshotError("invalid recorded allowance model bindings")
    result = {}
    for bucket, models in value.items():
        if label(bucket) is None or not isinstance(models, list):
            raise AllowanceSnapshotError("invalid recorded allowance model binding")
        if any(label(model) is None for model in models):
            raise AllowanceSnapshotError("invalid recorded allowance model")
        result[bucket] = tuple(models)
    return result


def _readings(connection: sqlite3.Connection, account: str) -> tuple[AllowanceReading, ...]:
    if not _journal_exists(connection):
        return ()
    resets: dict[str, dict[str, str]] = {}
    for ident, bucket, reason in connection.execute(
        "SELECT a.reading_id, a.bucket, a.reason FROM allowance_resets a "
        "JOIN allowance_readings r ON a.reading_id = r.reading_id WHERE r.account_id = ?",
        (account,),
    ):
        if label(bucket) is None or reason not in _RESET_REASONS:
            raise AllowanceSnapshotError("invalid recorded allowance reset")
        resets.setdefault(ident, {})[bucket] = reason
    rows = connection.execute(
        "SELECT reading_id, recorded_at, snapshot, bucket_models "
        "FROM allowance_readings WHERE account_id = ? ORDER BY rowid",
        (account,),
    )
    return tuple(
        AllowanceReading(
            ident,
            parse_reported_allowance(raw.encode("utf-8")),
            _checked_mapping(models),
            parse_time(recorded, "allowance recorded_at"),
            resets.get(ident, {}),
        )
        for ident, recorded, raw, models in rows
    )


def _reading_id(account_id: str, snapshot: ReportedAllowance) -> str:
    identity = (
        account_id,
        snapshot.vendor,
        snapshot.account,
        snapshot.seat,
        snapshot.host,
        snapshot.source_command,
        snapshot.observed_at.isoformat(),
    )
    return hashlib.sha256(json.dumps(identity).encode("utf-8")).hexdigest()


def _mismatch(settings: AllowanceAccount, reading: ReportedAllowance) -> str:
    """Say why a reading does not belong to an account, without naming either side."""
    if reading.vendor == settings.vendor and settings.fingerprints:
        if reading.account_fingerprint is not None:
            return "the reading was signed in to another vendor account"
        if settings.require_fingerprint:
            return "the account accepts only readings with a sign-in fingerprint"
    return "snapshot does not match the account's vendor and label"


def _settings(
    accounts: Mapping[str, dict[str, object]], account_id: str, reading: ReportedAllowance
) -> AllowanceAccount:
    account = accounts.get(account_id)
    if account is None:
        raise EntitlementStoreError("account has no allowance binding")
    settings = parse_allowance_account(account["allowance"])
    if not settings.owns(reading):
        raise AllowanceAccountMismatchError(_mismatch(settings, reading))
    return settings


def _resolve(
    accounts: Mapping[str, dict[str, object]], account_id: str | None, reading: ReportedAllowance
) -> tuple[str, AllowanceAccount]:
    """Use the named account, or the one account whose binding accepts the fingerprint."""
    if account_id is not None:
        return account_id, _settings(accounts, account_id, reading)
    if reading.account_fingerprint is None:
        raise AllowanceAccountMismatchError("automatic import needs a fingerprinted reading")
    matches = [
        (key, settings)
        for key, entry in accounts.items()
        if (settings := parse_allowance_account(entry["allowance"])).fingerprints
        and settings.owns(reading)
    ]
    if len(matches) != 1:
        problem = "no account accepts" if not matches else "several accounts accept"
        raise AllowanceAccountMismatchError(f"{problem} the reading's sign-in fingerprint")
    return matches[0]


def import_allowance(
    path: Path, account_id: str | None, raw: bytes, *, now: datetime
) -> dict[str, object]:
    """Read one collector snapshot and append its reading and resets atomically.

    With ``account_id`` of ``None`` the account is chosen by the reading's
    sign-in fingerprint, and exactly one bound account must accept it.
    """
    snapshot = parse_reported_allowance(raw)
    if snapshot.observed_at > now:
        raise AllowanceSnapshotError("allowance observation is in the future")
    if not path.exists():
        raise EntitlementStoreError("create and bind a local entitlement account before import")
    try:
        with closing(open_entitlement_store(path)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            account_id, settings = _resolve(_bound_accounts(connection), account_id, snapshot)
            ident = _reading_id(account_id, snapshot)
            prior = _matching_readings(_readings(connection, account_id), settings)
            projection = fold_allowance_history(prior, as_of=now, account=settings)
            for reading in prior:
                if reading.reading_id == ident:
                    if reading.snapshot != snapshot:
                        raise EntitlementStoreError("conflicting allowance observation identity")
                    return {
                        "account_id": account_id,
                        "reading_id": ident,
                        "inserted": False,
                        "resets": projection.resets_by_reading.get(ident, {}),
                    }
            resets = detect_allowance_resets(snapshot, projection.buckets, settings)
            connection.execute(_READINGS)
            connection.execute(_RESETS)
            connection.execute(
                "INSERT INTO allowance_readings VALUES (?, ?, ?, ?, ?)",
                (
                    ident,
                    account_id,
                    now.isoformat(),
                    raw.decode("utf-8-sig"),
                    json.dumps(settings.bucket_models),
                ),
            )
            connection.executemany(
                "INSERT INTO allowance_resets VALUES (?, ?, ?)",
                ((ident, bucket, reason) for bucket, reason in resets.items()),
            )
    except (
        EntitlementError,
        sqlite3.DatabaseError,
        json.JSONDecodeError,
        UnicodeDecodeError,
    ) as exc:
        raise EntitlementStoreError("cannot record allowance evidence") from exc
    return {"account_id": account_id, "reading_id": ident, "inserted": True, "resets": resets}


def _matching_readings(
    readings: Sequence[AllowanceReading], settings: AllowanceAccount
) -> tuple[AllowanceReading, ...]:
    return tuple(reading for reading in readings if settings.owns(reading.snapshot))


def _verified(settings: AllowanceAccount, reading: AllowanceReading) -> bool:
    """Whether a reading proves its seat was signed in to this account."""
    fingerprint = reading.snapshot.account_fingerprint
    return (
        fingerprint is not None
        and fingerprint in settings.fingerprints
        and settings.owns(reading.snapshot)
    )


def _sign_ins(
    settings: AllowanceAccount, readings: Sequence[AllowanceReading], *, as_of: datetime
) -> list[dict[str, str]]:
    """Return the latest verified sign-in per host and seat, without the fingerprint."""
    latest: dict[tuple[str, str], datetime] = {}
    for reading in readings:
        if (
            _verified(settings, reading)
            and reading.snapshot.observed_at <= as_of
            and reading.recorded_at <= as_of
        ):
            place = (reading.snapshot.host, reading.snapshot.seat)
            latest[place] = max(
                latest.get(place, reading.snapshot.observed_at), reading.snapshot.observed_at
            )
    return [
        {"host": host, "seat": seat, "seen_at": seen.isoformat()}
        for (host, seat), seen in sorted(latest.items())
    ]


def _read_report(connection: sqlite3.Connection, as_of: datetime) -> dict[str, Any]:
    current = _bound_accounts(connection)
    result = {}
    for account_id, account in current.items():
        settings = parse_allowance_account(account["allowance"])
        readings = _readings(connection, account_id)
        projection = fold_allowance_history(
            _matching_readings(readings, settings), as_of=as_of, account=settings
        )
        result[account_id] = {
            **settings.metadata(),
            "account_usable": _account_usable(account, as_of),
            "hosts": sorted({reading.snapshot.host for reading in readings}),
            "seats": sorted({reading.snapshot.seat for reading in readings}),
            "buckets": _buckets(projection.buckets),
            "history": [
                _history_entry(
                    reading,
                    projection.resets_by_reading.get(reading.reading_id, {}),
                    projection.prior_reset_times.get(reading.reading_id, {}),
                    projection.early_reset_windows.get(reading.reading_id, {}),
                    counted=settings.owns(reading.snapshot),
                )
                for reading in readings
            ],
        }
        if settings.fingerprints:
            result[account_id]["sign_ins"] = _sign_ins(settings, readings, as_of=as_of)
    return {"schema": "synapse.allowance-ledger.v1", "as_of": as_of.isoformat(), "accounts": result}


def _buckets(buckets: Mapping[str, AllowanceHeadroom]) -> dict[str, dict[str, object]]:
    return {
        name: {
            "used_percent": str(state.observation.used_percent),
            "headroom_percent": str(state.remaining_percent),
            "observed_at": state.observed_at.isoformat(),
            "resets_at": _time_text(state.observation.resets_at),
            "models": list(state.models),
            "seat": state.seat,
        }
        for name, state in sorted(buckets.items())
    }


def _time_text(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _history_entry(
    reading: AllowanceReading,
    effective_resets: Mapping[str, str],
    prior_resets: Mapping[str, datetime | None],
    early_windows: Mapping[str, ReportedAllowanceWindow],
    *,
    counted: bool,
) -> dict[str, object]:
    snapshot = reading.snapshot
    entry: dict[str, object] = {
        "reading_id": reading.reading_id,
        "counted": counted,
        "recorded_at": reading.recorded_at.isoformat(),
        "observed_at": snapshot.observed_at.isoformat(),
        "vendor": snapshot.vendor,
        "account_label": snapshot.account,
        "seat": snapshot.seat,
        "host": snapshot.host,
        "source_command": snapshot.source_command,
        "cli_version": snapshot.cli_version,
        "reason": snapshot.reason,
        "resets": effective_resets,
        "windows": [
            {
                "bucket": window.bucket,
                "used_percent": str(window.used_percent),
                "reserved_percent": (
                    str(window.reserved_percent) if window.reserved_percent is not None else None
                ),
                "window_minutes": window.window_minutes,
                "window_started": window.window_started,
                "resets_at": _time_text(window.resets_at),
                "plan": window.plan,
                "models": list(reading.bucket_models.get(window.bucket, ())),
            }
            for window in snapshot.windows
        ],
    }
    if prior_resets:
        entry["prior_resets_at"] = {bucket: _time_text(at) for bucket, at in prior_resets.items()}
    if early_windows:
        entry["early_reset_windows"] = {
            bucket: {
                "resets_at": _time_text(window.resets_at),
                "headroom_percent": str(window.remaining_percent),
            }
            for bucket, window in early_windows.items()
        }
    if reading.resets != effective_resets:
        entry["recorded_resets"] = reading.resets
    return entry


def allowance_report(path: Path, *, as_of: datetime) -> dict[str, Any]:
    """Read private allowance state, including history for an owner's full report."""
    if not path.exists():
        return {"schema": "synapse.allowance-ledger.v1", "as_of": as_of.isoformat(), "accounts": {}}
    try:
        with closing(open_entitlement_store(path, read_only=True)) as connection, connection:
            connection.execute("BEGIN")
            return _read_report(connection, as_of)
    except (AllowanceSnapshotError, EntitlementError, sqlite3.DatabaseError, ValueError) as exc:
        if isinstance(exc, EntitlementStoreError):
            raise
        raise EntitlementStoreError("cannot read allowance evidence") from exc


@dataclass(frozen=True)
class RoutingAllowance:
    """Advisory limits on one explicitly bound account, keyed by affected bucket."""

    vendor: str
    usable: bool
    buckets: tuple[AllowanceHeadroom, ...]

    def remaining(self, model: str) -> Decimal | None:
        """Return the strictest account-wide or exact-model allowance cap."""
        return min(
            (
                row.remaining_percent
                for row in self.buckets
                if not row.models or model in row.models
            ),
            default=None,
        )


def routing_allowances(
    path: Path, accounts: frozenset[str], *, as_of: datetime
) -> dict[str, RoutingAllowance]:
    """Read only the private evidence needed for candidate filtering and ranking."""
    if not accounts or not path.exists():
        return {}
    try:
        with closing(open_entitlement_store(path, read_only=True)) as connection, connection:
            connection.execute("BEGIN")
            current = _bound_accounts(connection)
            return {
                account_id: _routing_account(connection, account_id, current[account_id], as_of)
                for account_id in accounts & current.keys()
            }
    except (AllowanceSnapshotError, EntitlementError, sqlite3.DatabaseError, ValueError) as exc:
        if isinstance(exc, EntitlementStoreError):
            raise
        raise EntitlementStoreError("cannot read routing allowance evidence") from exc


def _routing_account(
    connection: sqlite3.Connection,
    account_id: str,
    account: Mapping[str, object],
    as_of: datetime,
) -> RoutingAllowance:
    settings = parse_allowance_account(account["allowance"])
    projection = fold_allowance_history(
        _matching_readings(_readings(connection, account_id), settings),
        as_of=as_of,
        account=settings,
    )
    return RoutingAllowance(
        settings.vendor, _account_usable(account, as_of), tuple(projection.buckets.values())
    )


def _account_usable(account: Mapping[str, object], as_of: datetime) -> bool:
    return account["status"] == "active" and (
        "expires_at" not in account or as_of < parse_time(account["expires_at"], "expires_at")
    )


@dataclass(frozen=True)
class AllowanceAccountObservation:
    """Account observations without collector labels or fingerprint material.

    Attributes
    ----------
    vendor : str
        Bound allowance provider.
    status : str
        Owner-recorded account state.
    expires_at : datetime.datetime or None
        Recorded account lapse deadline.
    usable : bool
        Whether the account is active at the evaluation time.
    projection : AllowanceProjection
        Effective headroom and requested timeline from the production fold.
    sign_ins : tuple of dict
        Verified host, seat and observation time, without fingerprints.
    """

    vendor: str
    status: str
    expires_at: datetime | None
    usable: bool
    projection: AllowanceProjection
    sign_ins: tuple[dict[str, str], ...]


def allowance_account_observations(
    path: Path, *, as_of: datetime, history_since: datetime
) -> dict[str, AllowanceAccountObservation]:
    """Read account state and effective quota history under one ledger snapshot.

    Parameters
    ----------
    path : pathlib.Path
        Owner-only entitlement ledger.
    as_of : datetime.datetime
        Offset-aware evaluation time; later recorded or observed evidence is
        excluded from both the quota projection and sign-in presence.
    history_since : datetime.datetime
        Offset-aware lower bound for retained effective timeline points.

    Returns
    -------
    dict of str to AllowanceAccountObservation
        Bound account IDs and their typed observations. A missing ledger has
        no observations and is never created by this read.

    Raises
    ------
    EntitlementStoreError
        When the ledger, bindings or recorded observations cannot be read.
    ValueError
        When either time boundary lacks a UTC offset.
    """
    if as_of.utcoffset() is None or history_since.utcoffset() is None:
        raise ValueError("allowance observation times must include a UTC offset")
    if not path.exists() and not path.is_symlink():
        return {}
    try:
        with closing(open_entitlement_store(path, read_only=True)) as connection, connection:
            connection.execute("BEGIN")
            result = {}
            for account_id, account in _bound_accounts(connection).items():
                settings = parse_allowance_account(account["allowance"])
                readings = tuple(
                    reading
                    for reading in _matching_readings(_readings(connection, account_id), settings)
                    if reading.snapshot.observed_at <= as_of and reading.recorded_at <= as_of
                )
                expiry = account.get("expires_at")
                result[account_id] = AllowanceAccountObservation(
                    settings.vendor,
                    str(account["status"]),
                    None if expiry is None else parse_time(expiry, "expires_at"),
                    _account_usable(account, as_of),
                    fold_allowance_history(
                        readings, as_of=as_of, account=settings, history_since=history_since
                    ),
                    tuple(_sign_ins(settings, readings, as_of=as_of)),
                )
            return result
    except (AllowanceSnapshotError, EntitlementError, sqlite3.DatabaseError, ValueError) as exc:
        if isinstance(exc, EntitlementStoreError):
            raise
        raise EntitlementStoreError("cannot read allowance observations") from exc
