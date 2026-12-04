# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — owner's allowance account binding
"""Validate the account binding for locally collected subscription evidence."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Final

from synapse_channel.core.allowance_fingerprint import parse_fingerprint
from synapse_channel.core.allowance_snapshot import (
    AllowanceSnapshotError,
    ReportedAllowance,
    account_label,
    label,
)

_RENEWAL: Final = {
    "openai": "on_first_request",
    "anthropic": "fixed_weekly",
    "google": "continuous",
    "xai": "fixed_weekly",
}
_REQUIRED = frozenset({"vendor", "label"})
_OPTIONAL = frozenset(
    {
        "plan",
        "price",
        "billing_cycle",
        "weekly_anchor_utc",
        "reserve_accounts",
        "bucket_models",
        "clock_start",
        "fingerprints",
        "require_fingerprint",
    }
)
_MAX_FINGERPRINTS = 8
_CURRENCY = re.compile(r"[A-Z]{3}")
_CYCLES = frozenset({"weekly", "monthly", "quarterly", "annual"})
_WEEK = timedelta(days=7)
_SEAT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}/[A-Za-z0-9][A-Za-z0-9._-]{0,79}")
ALLOWANCE_CLOCK_JITTER: Final = timedelta(seconds=120)
"""Clock skew allowed around a previously observed reset or a weekly anchor."""


@dataclass(frozen=True)
class WeeklyAnchor:
    """The owner's weekday and minute for the account's weekly reset in UTC."""

    weekday: int
    hour: int
    minute: int

    def matches(self, when: datetime) -> bool:
        """Check whether the reset falls within tolerance of a scheduled UTC occurrence."""
        utc = when.astimezone(UTC)
        offset = (
            timedelta(
                days=utc.weekday() - self.weekday,
                hours=utc.hour - self.hour,
                minutes=utc.minute - self.minute,
                seconds=utc.second,
                microseconds=utc.microsecond,
            )
            % _WEEK
        )
        return min(offset, _WEEK - offset) <= ALLOWANCE_CLOCK_JITTER


@dataclass(frozen=True)
class AllowanceClockSeat:
    """The one host, seat and bucket explicitly enabled for first-use starts."""

    host: str
    seat: str
    bucket: str
    seat_ref: str | None = None


SEAT_MODEL_REF = re.compile(r"[a-z0-9][a-z0-9-]{2,62}")


def parse_clock_seat(value: object) -> AllowanceClockSeat:
    """Read a closed owner binding for a single exact seat."""
    fields = {"host", "seat", "bucket"}
    if not isinstance(value, dict) or not fields <= value.keys() <= fields | {"seat_ref"}:
        raise AllowanceSnapshotError("clock_start needs host, seat and bucket")
    host, seat, bucket = account_label(value["host"]), value["seat"], label(value["bucket"])
    if (
        host is None
        or not isinstance(seat, str)
        or _SEAT.fullmatch(seat) is None
        or seat.endswith("-rx")
        or bucket is None
    ):
        raise AllowanceSnapshotError("clock_start needs exact host, seat and bucket labels")
    ref = value.get("seat_ref")
    if "seat_ref" in value and (not isinstance(ref, str) or SEAT_MODEL_REF.fullmatch(ref) is None):
        raise AllowanceSnapshotError("clock_start seat_ref needs an opaque reference")
    return AllowanceClockSeat(host, seat, bucket, ref)


@dataclass(frozen=True)
class AllowanceAccount:
    """An explicit binding between a private ledger account and one collector label."""

    vendor: str
    label: str
    renewal_rule: str
    weekly_anchor: WeeklyAnchor | None
    bucket_models: dict[str, tuple[str, ...]]
    plan: str | None
    price: dict[str, str] | None
    billing_cycle: str | None
    reserve_accounts: tuple[str, ...]
    clock_start: AllowanceClockSeat | None = None
    fingerprints: tuple[str, ...] = ()
    require_fingerprint: bool = False

    def owns(self, reading: ReportedAllowance) -> bool:
        """Decide whether a reading belongs to this account.

        A fingerprint listed in the binding decides on its own, so a reading
        taken under another machine's label still lands on its real account.
        Without a fingerprint on either side, the vendor and label must match.
        """
        if reading.vendor != self.vendor:
            return False
        if self.fingerprints and reading.account_fingerprint is not None:
            return reading.account_fingerprint in self.fingerprints
        if self.require_fingerprint:
            return False
        return reading.account == self.label

    def metadata(self) -> dict[str, object]:
        """Report only the allow-listed configuration fields."""
        anchor = self.weekly_anchor
        result: dict[str, object] = {
            "vendor": self.vendor,
            "label": self.label,
            "renewal_rule": self.renewal_rule,
            "weekly_anchor_utc": None
            if anchor is None
            else {"weekday": anchor.weekday, "hour": anchor.hour, "minute": anchor.minute},
            "plan": self.plan,
            "price": self.price,
            "billing_cycle": self.billing_cycle,
            "reserve_accounts": list(self.reserve_accounts),
        }
        if self.fingerprints:
            result["accepted_fingerprints"] = len(self.fingerprints)
            result["require_fingerprint"] = self.require_fingerprint
        if self.clock_start is not None:
            clock_start = {
                "host": self.clock_start.host,
                "seat": self.clock_start.seat,
                "bucket": self.clock_start.bucket,
            }
            if self.clock_start.seat_ref is not None:
                clock_start["seat_ref"] = self.clock_start.seat_ref
            result["clock_start"] = clock_start
        return result


def _weekly_anchor(value: object) -> WeeklyAnchor | None:
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"weekday", "hour", "minute"}:
        raise AllowanceSnapshotError("weekly_anchor_utc requires weekday, hour and minute")
    weekday, hour, minute = value["weekday"], value["hour"], value["minute"]
    if not (
        type(weekday) is int
        and 0 <= weekday <= 6
        and type(hour) is int
        and 0 <= hour <= 23
        and type(minute) is int
        and 0 <= minute <= 59
    ):
        raise AllowanceSnapshotError("weekly_anchor_utc must describe a valid minute")
    return WeeklyAnchor(weekday, hour, minute)


def _labels(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or len(value) > 32:
        raise AllowanceSnapshotError(f"{field} must be a list of at most 32 labels")
    result: list[str] = []
    for item in value:
        checked = label(item)
        if checked is None or checked in result:
            raise AllowanceSnapshotError(f"{field} must contain distinct bounded labels")
        result.append(checked)
    return tuple(result)


def _models(value: object) -> dict[str, tuple[str, ...]]:
    if not isinstance(value, dict) or len(value) > 128:
        raise AllowanceSnapshotError("bucket_models must be a mapping of up to 128 buckets")
    result = {}
    for bucket, models in value.items():
        checked = label(bucket)
        if checked is None:
            raise AllowanceSnapshotError("bucket_models must use exact bucket labels")
        result[checked] = _labels(models, "bucket model")
        if not result[checked]:
            raise AllowanceSnapshotError("a mapped allowance bucket needs at least one model")
    return result


def _price(value: object) -> dict[str, str] | None:
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"amount", "currency"}:
        raise AllowanceSnapshotError("allowance price needs an amount and currency")
    amount, currency = value["amount"], value["currency"]
    if (
        not isinstance(amount, str)
        or re.fullmatch(r"[0-9]{1,12}(?:\.[0-9]{1,8})?", amount) is None
        or not isinstance(currency, str)
        or _CURRENCY.fullmatch(currency) is None
    ):
        raise AllowanceSnapshotError("invalid allowance price or currency")
    return {"amount": str(Decimal(amount)), "currency": currency}


def _account_clock_seat(
    settings: dict[str, object], renewal_rule: str
) -> AllowanceClockSeat | None:
    if "clock_start" not in settings:
        return None
    if renewal_rule != "on_first_request":
        raise AllowanceSnapshotError("clock_start requires first-request renewal")
    return parse_clock_seat(settings["clock_start"])


def _fingerprints(settings: dict[str, object]) -> tuple[tuple[str, ...], bool]:
    """Read the accepted sign-in fingerprints and whether one is required."""
    raw, required = settings.get("fingerprints", []), settings.get("require_fingerprint", False)
    if not isinstance(raw, list) or len(raw) > _MAX_FINGERPRINTS:
        raise AllowanceSnapshotError("fingerprints must be a list of at most 8 fingerprints")
    result: list[str] = []
    for item in raw:
        fingerprint = parse_fingerprint(item)
        if fingerprint is None or fingerprint in result:
            raise AllowanceSnapshotError("fingerprints must be distinct hmac-sha256 fingerprints")
        result.append(fingerprint)
    if not isinstance(required, bool):
        raise AllowanceSnapshotError("require_fingerprint must be true or false")
    if required and not result:
        raise AllowanceSnapshotError("require_fingerprint needs at least one fingerprint")
    return tuple(result), required


def parse_allowance_account(value: object) -> AllowanceAccount:
    """Parse optional operator metadata without inventing missing subscription terms."""
    if not isinstance(value, dict) or not _REQUIRED <= set(value) <= _REQUIRED | _OPTIONAL:
        raise AllowanceSnapshotError("invalid allowance account settings")
    vendor, name = value["vendor"], account_label(value["label"])
    if not isinstance(vendor, str) or vendor not in _RENEWAL or name is None:
        raise AllowanceSnapshotError("allowance account needs a supported vendor and local label")
    plan, cycle = value.get("plan"), value.get("billing_cycle")
    if plan is not None and (not isinstance(plan, str) or label(plan) is None):
        raise AllowanceSnapshotError("invalid allowance account plan")
    if cycle is not None and (not isinstance(cycle, str) or cycle not in _CYCLES):
        raise AllowanceSnapshotError("invalid allowance billing cycle")
    anchor = _weekly_anchor(value.get("weekly_anchor_utc"))
    if anchor is not None and _RENEWAL[vendor] != "fixed_weekly":
        raise AllowanceSnapshotError("a weekly anchor requires a fixed weekly renewal")
    return AllowanceAccount(
        vendor,
        name,
        _RENEWAL[vendor],
        anchor,
        _models(value.get("bucket_models", {})),
        plan,
        _price(value.get("price")),
        cycle,
        _labels(value.get("reserve_accounts", []), "reserve accounts"),
        _account_clock_seat(value, _RENEWAL[vendor]),
        *_fingerprints(value),
    )
