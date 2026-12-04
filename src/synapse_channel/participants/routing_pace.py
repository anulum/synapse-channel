# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — Decimal allowance pacing
"""Calculate allowance pacing from the exact buckets that affect a model."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Context, Decimal, localcontext
from enum import StrEnum

from synapse_channel.core.allowance_history import AllowanceHeadroom
from synapse_channel.core.allowance_ledger import RoutingAllowance

_ZERO = Decimal(0)
_ONE = Decimal(1)
_HUNDRED = Decimal(100)
_SURPLUS = Decimal("1.5")
_EPSILON = Decimal("0.01")
LAPSE_HORIZON = timedelta(hours=24)


class PaceBand(StrEnum):
    """How fast the usable quota can be spent relative to the reset."""

    UNKNOWN = "unknown"
    TIGHT = "tight"
    NORMAL = "normal"
    SURPLUS = "surplus"


@dataclass(frozen=True)
class AccountPace:
    """The most restrictive applicable pace and known eligibility limits."""

    pace: Decimal | None
    band: PaceBand
    below_minimum: bool


@dataclass(frozen=True)
class _BucketPace:
    pace: Decimal
    until_reset: timedelta
    remaining: Decimal


def _seconds(duration: timedelta) -> Decimal:
    return Decimal(duration.days * 86400 + duration.seconds) + Decimal(
        duration.microseconds
    ).scaleb(-6)


def _bucket_pace(bucket: AllowanceHeadroom, now: datetime) -> _BucketPace | None:
    evidence = bucket.observation
    window = evidence.window_minutes
    expiry = evidence.resets_at
    remaining = bucket.remaining_percent
    if (
        window is None
        or window <= 0
        or expiry is None
        or expiry <= now
        or not remaining.is_finite()
        or not _ZERO <= remaining <= _HUNDRED
    ):
        return None
    delta = expiry - now
    total = Decimal(window * 60)
    time_left = min(total, _seconds(delta))
    pace = remaining * total / (_HUNDRED * max(time_left, total * _EPSILON))
    return _BucketPace(pace, delta, remaining)


def account_pace(
    allowance: RoutingAllowance,
    model: str,
    minimum: Decimal,
    *,
    now: datetime,
    lapse_horizon: timedelta = LAPSE_HORIZON,
) -> AccountPace:
    """Apply the tightest known bucket; classify missing or expired evidence as unknown."""
    with localcontext(Context(prec=36)):
        applicable = [
            _bucket_pace(bucket, now)
            for bucket in allowance.buckets
            if not bucket.models or model in bucket.models
        ]
        known = [bucket for bucket in applicable if bucket is not None]
        low = any(bucket.remaining < minimum for bucket in known)
        if not known or len(known) != len(applicable):
            return AccountPace(None, PaceBand.UNKNOWN, low)
        pace = min(bucket.pace for bucket in known)
        if low or pace < _ONE:
            return AccountPace(pace, PaceBand.TIGHT, low)
        if pace > _SURPLUS and all(bucket.until_reset <= lapse_horizon for bucket in known):
            return AccountPace(pace, PaceBand.SURPLUS, False)
        return AccountPace(pace, PaceBand.NORMAL, False)
