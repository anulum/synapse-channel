# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — fold subscription readings and their durable resets
"""Compute advisory headroom from immutable owner-local observation records."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from synapse_channel.core.allowance_account import ALLOWANCE_CLOCK_JITTER, AllowanceAccount
from synapse_channel.core.allowance_snapshot import ReportedAllowance, ReportedAllowanceWindow


@dataclass(frozen=True)
class AllowanceReading:
    """A captured observation and the account's model bindings at import time."""

    reading_id: str
    snapshot: ReportedAllowance
    bucket_models: Mapping[str, tuple[str, ...]]
    recorded_at: datetime
    resets: Mapping[str, str]


@dataclass(frozen=True)
class AllowanceHeadroom:
    """The tightest reported remaining percentage since the last journalled reset."""

    seat: str
    observed_at: datetime
    observation: ReportedAllowanceWindow
    remaining_percent: Decimal
    models: tuple[str, ...]


def _usable(window: ReportedAllowanceWindow, at: datetime, prior: AllowanceHeadroom | None) -> bool:
    return (
        window.window_started is not False
        and (window.resets_at is None or at < window.resets_at)
        and (prior is None or prior.observed_at <= at)
    )


def _reset_reason(
    reading: ReportedAllowanceWindow,
    prior: AllowanceHeadroom,
    at: datetime,
    account: AllowanceAccount,
) -> str | None:
    if reading.used_percent < prior.observation.used_percent:
        return "used_percent_dropped"
    before, after = prior.observation.resets_at, reading.resets_at
    if before is None or after is None:
        return None
    delta = abs(after - before)
    if delta <= ALLOWANCE_CLOCK_JITTER:
        return None
    anchor = account.weekly_anchor if reading.window_minutes == 10080 else None
    if (
        anchor is not None
        and delta <= 2 * ALLOWANCE_CLOCK_JITTER
        and anchor.matches(before)
        and anchor.matches(after)
    ):
        return None
    if before <= at:
        return "window_renewed"
    if anchor is not None and not anchor.matches(after):
        return "reset_moved_outside_anchor"
    return None


def _is_early_reset(
    reason: str, prior: AllowanceHeadroom, at: datetime, account: AllowanceAccount
) -> bool:
    """Classify a verified reset using the previous window's clock and schedule."""
    if reason == "window_renewed":
        return False
    before = prior.observation.resets_at
    if before is None:
        return True
    if at + ALLOWANCE_CLOCK_JITTER >= before:
        return False
    anchor = account.weekly_anchor if prior.observation.window_minutes == 10080 else None
    return not (
        anchor is not None
        and before - at <= 2 * ALLOWANCE_CLOCK_JITTER
        and anchor.matches(before)
        and anchor.matches(at)
    )


def detect_allowance_resets(
    snapshot: ReportedAllowance,
    prior: Mapping[str, AllowanceHeadroom],
    account: AllowanceAccount,
) -> dict[str, str]:
    """Identify reset events from newer active evidence only."""
    resets = {}
    for window in snapshot.windows:
        before = prior.get(window.bucket)
        at = snapshot.observed_at
        if before is not None and before.observed_at < at and _usable(window, at, before):
            reason = _reset_reason(window, before, at, account)
            if reason is not None:
                resets[window.bucket] = reason
    return resets


@dataclass(frozen=True)
class AllowanceHistoryPoint:
    """One effective bucket observation after applying the journal's reset rules.

    Attributes
    ----------
    reading_id : str
        Immutable source observation identifier.
    bucket : str
        Account-local quota bucket.
    observed_at : datetime.datetime
        Source observation time.
    remaining_percent : decimal.Decimal
        Conservative headroom after this observation.
    resets_at : datetime.datetime or None
        Reported next reset, when known.
    reset_reason : str or None
        Verified journalled reset applied to this observation.
    """

    reading_id: str
    bucket: str
    observed_at: datetime
    remaining_percent: Decimal
    resets_at: datetime | None
    reset_reason: str | None


@dataclass(frozen=True)
class AllowanceProjection:
    """Advisory limits and journalled resets supported by the observed evidence."""

    buckets: dict[str, AllowanceHeadroom]
    resets_by_reading: dict[str, dict[str, str]]
    prior_reset_times: dict[str, dict[str, datetime | None]]
    early_reset_windows: dict[str, dict[str, ReportedAllowanceWindow]]
    history: tuple[AllowanceHistoryPoint, ...] = ()


def _validate_history_boundary(as_of: datetime, history_since: datetime | None) -> None:
    """Require offset-aware boundaries whenever effective timeline points are requested."""
    if history_since is not None and (
        history_since.utcoffset() is None or as_of.utcoffset() is None
    ):
        raise ValueError("allowance history times must include a UTC offset")


def fold_allowance_history(
    readings: Sequence[AllowanceReading],
    *,
    as_of: datetime,
    account: AllowanceAccount,
    history_since: datetime | None = None,
) -> AllowanceProjection:
    """Fold evidence and optionally retain effective observations for a timeline.

    Parameters
    ----------
    readings : Sequence[AllowanceReading]
        Immutable journal observations in insertion order.
    as_of : datetime.datetime
        Offset-aware evaluation time.
    account : AllowanceAccount
        Current account binding and reset schedule.
    history_since : datetime.datetime or None, optional
        Offset-aware lower bound for retained effective points. None retains
        no points, preserving the ordinary routing projection's memory cost.
        Earlier observations still participate in the conservative fold.

    Returns
    -------
    AllowanceProjection
        Current buckets, verified resets and any requested timeline points.

    Raises
    ------
    ValueError
        When a requested timeline has an offset-naive time boundary.
    """
    _validate_history_boundary(as_of, history_since)
    result: dict[str, AllowanceHeadroom] = {}
    accepted: dict[str, dict[str, str]] = {}
    prior_reset_times: dict[str, dict[str, datetime | None]] = {}
    early_windows: dict[str, dict[str, ReportedAllowanceWindow]] = {}
    history: list[AllowanceHistoryPoint] = []
    for reading in readings:
        snapshot = reading.snapshot
        at = snapshot.observed_at
        if at > as_of or reading.recorded_at > as_of:
            continue
        for window in snapshot.windows:
            bucket = window.bucket
            prior = result.get(bucket)
            if not _usable(window, at, prior):
                continue
            cap = window.remaining_percent
            if prior is not None:
                if at == prior.observed_at and cap >= prior.remaining_percent:
                    continue
                reason = reading.resets.get(bucket)
                if (
                    reason
                    and at > prior.observed_at
                    and reason == _reset_reason(window, prior, at, account)
                ):
                    accepted.setdefault(reading.reading_id, {})[bucket] = reason
                    prior_reset_times.setdefault(reading.reading_id, {})[bucket] = (
                        prior.observation.resets_at
                    )
                    if _is_early_reset(reason, prior, at, account):
                        early_windows.setdefault(reading.reading_id, {})[bucket] = window
                else:
                    cap = min(prior.remaining_percent, cap)
            result[bucket] = AllowanceHeadroom(
                snapshot.seat, at, window, cap, reading.bucket_models.get(bucket, ())
            )
            if history_since is not None and at >= history_since:
                history.append(
                    AllowanceHistoryPoint(
                        reading.reading_id,
                        bucket,
                        at,
                        cap,
                        window.resets_at,
                        accepted.get(reading.reading_id, {}).get(bucket),
                    )
                )
    return AllowanceProjection(result, accepted, prior_reset_times, early_windows, tuple(history))
