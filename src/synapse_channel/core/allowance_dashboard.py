# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — allowance observations for the owner-local dashboard
"""Project effective quota history without exporting collector identity material."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from pathlib import Path

from synapse_channel.core.allowance_history import AllowanceHeadroom, AllowanceHistoryPoint
from synapse_channel.core.allowance_ledger import (
    AllowanceAccountObservation,
    allowance_account_observations,
)
from synapse_channel.core.entitlements import parse_time

FRESHNESS_SECONDS = 600
"""Maximum observation age for current quota and verified sign-in presence."""


def _time(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _bucket(
    name: str,
    current: AllowanceHeadroom,
    history: list[AllowanceHistoryPoint],
    as_of: datetime,
) -> dict[str, object]:
    age = (as_of - current.observed_at).total_seconds()
    expired = current.observation.resets_at is not None and current.observation.resets_at <= as_of
    state = "unknown" if expired else "stale" if age > FRESHNESS_SECONDS else "fresh"
    return {
        "bucket": name,
        "state": state,
        "remaining_percent": str(current.remaining_percent) if state == "fresh" else None,
        "observed_at": current.observed_at.isoformat(),
        "age_seconds": age,
        "resets_at": _time(current.observation.resets_at),
        "history": [
            {
                "observed_at": point.observed_at.isoformat(),
                "remaining_percent": str(point.remaining_percent),
                "resets_at": None if point.resets_at is None else point.resets_at.isoformat(),
                "reset_reason": point.reset_reason,
            }
            for point in history
        ],
    }


def _sign_ins(
    accounts: Mapping[str, AllowanceAccountObservation], as_of: datetime
) -> list[dict[str, object]]:
    latest: dict[tuple[str, str, str], tuple[datetime, set[str]]] = {}
    for account_id, account in accounts.items():
        for row in account.sign_ins:
            place = (row["host"], row["seat"], account.vendor)
            seen = parse_time(row["seen_at"], "sign-in seen_at")
            prior = latest.get(place)
            if prior is None or seen > prior[0]:
                latest[place] = (seen, {account_id})
            elif seen == prior[0]:
                prior[1].add(account_id)
    result: list[dict[str, object]] = []
    for (host, seat, vendor), (seen, matches) in sorted(latest.items()):
        age = (as_of - seen).total_seconds()
        matched_account = next(iter(matches)) if len(matches) == 1 else None
        state = (
            "unknown"
            if matched_account is None
            else "stale"
            if age > FRESHNESS_SECONDS
            else "fresh"
        )
        result.append(
            {
                "host": host,
                "seat": seat,
                "vendor": vendor,
                "account_id": matched_account if state == "fresh" else None,
                "last_account_id": matched_account,
                "state": state,
                "seen_at": seen.isoformat(),
                "age_seconds": age,
            }
        )
    return result


def allowance_dashboard_report(path: Path, *, as_of: datetime, days: int = 30) -> dict[str, object]:
    """Read the dashboard's label-free account, quota and sign-in observations.

    Parameters
    ----------
    path : pathlib.Path
        Owner-local entitlement ledger, opened read-only.
    as_of : datetime.datetime
        Offset-aware observation time.
    days : int, optional
        Requested history window, exactly 7 or 30 days.

    Returns
    -------
    dict
        Versioned accounts and effective quota points. Missing, expired or
        stale quota observations have no current numeric remaining value.
        Sign-in identity is emitted only for one fresh verified account.

    Raises
    ------
    ValueError
        When the requested history window or time boundary is invalid.
    EntitlementStoreError
        When the owner ledger cannot be read safely.
    """
    if type(days) is not int or days not in {7, 30}:
        raise ValueError("allowance history must be 7 or 30 days")
    observed = allowance_account_observations(
        path, as_of=as_of, history_since=as_of - timedelta(days=days)
    )
    accounts: list[dict[str, object]] = []
    for account_id, account in sorted(observed.items()):
        # Index once per account, preserving the ledger order within each series.
        series: dict[str, list[AllowanceHistoryPoint]] = {}
        for point in account.projection.history:
            series.setdefault(point.bucket, []).append(point)
        buckets = [
            _bucket(name, value, series.get(name, []), as_of)
            for name, value in sorted(account.projection.buckets.items())
        ]
        accounts.append(
            {
                "account_id": account_id,
                "kind": "reported_allowance",
                "vendor": account.vendor,
                "status": account.status,
                "usable": account.usable,
                "lapses_at": _time(account.expires_at),
                "buckets": buckets,
            }
        )
    return {
        "schema": "synapse.allowances.dashboard.v1",
        "as_of": as_of.isoformat(),
        "history_days": days,
        "freshness_seconds": FRESHNESS_SECONDS,
        "accounts": accounts,
        "sign_ins": _sign_ins(observed, as_of),
    }
