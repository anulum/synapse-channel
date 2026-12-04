# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — first-use allowance clock eligibility
"""Read an explicitly enabled first-use window from the owner allowance report."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from synapse_channel.core.allowance_account import AllowanceClockSeat, parse_clock_seat
from synapse_channel.core.allowance_ledger import allowance_report
from synapse_channel.core.entitlements import parse_time

ALLOWANCE_CLOCK_OPERATION = "account.limits.start"


class AllowanceClockRefused(ValueError):
    """The owner report does not support applying a first-use start."""


@dataclass(frozen=True)
class AllowanceClockRequest:
    """One recovery episode evidenced for the account's explicitly bound seat."""

    account: str
    vendor: str
    binding: AllowanceClockSeat
    episode_id: str
    reading_id: str

    @property
    def operation_id(self) -> str:
        """Keep retries and repeated dormant observations on the same durable ID."""
        return self._attempt_id((self.account, self.vendor, self.binding.bucket, self.episode_id))

    @property
    def legacy_operation_id(self) -> str:
        """Return the pre-bucket attempt ID for owner journals from the first implementation."""
        return self._attempt_id((self.account, self.vendor, self.episode_id))

    @staticmethod
    def _attempt_id(identity: tuple[str, ...]) -> str:
        return "allowance-clock-" + hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    def arguments(self) -> dict[str, str]:
        """Build the closed argument set for the qualified seat adapter."""
        return {
            "account": self.account,
            "seat": self.binding.seat,
            "bucket": self.binding.bucket,
            "operation_id": self.operation_id,
        }


def _window(row: Mapping[str, Any], bucket: str) -> Mapping[str, Any] | None:
    return next((item for item in row["windows"] if item["bucket"] == bucket), None)


def _restored(window: Mapping[str, Any] | None) -> bool:
    return (
        window is not None
        and window["window_started"] is False
        and window["resets_at"] is None
        and Decimal(window["used_percent"]) == 0
        and Decimal(window["reserved_percent"] or 0) < 100
    )


def _running(window: Mapping[str, Any] | None, at: datetime) -> bool:
    return (
        window is not None
        and window["window_started"] is not False
        and window["resets_at"] is not None
        and at < parse_time(window["resets_at"], "allowance resets_at")
    )


@dataclass(frozen=True)
class _Observation:
    row: Mapping[str, Any]
    at: datetime
    episode_id: str | None
    ambiguous: bool = False


def _observed_account(
    account: Mapping[str, Any], binding: AllowanceClockSeat, now: datetime
) -> _Observation | None:
    latest = None
    episode = None
    for row in account["history"]:
        if (row["vendor"], row["account_label"]) != (account["vendor"], account["label"]):
            continue
        at = parse_time(row["observed_at"], "allowance observed_at")
        if at > now or parse_time(row["recorded_at"], "allowance recorded_at") > now:
            continue
        if latest is not None and at <= latest.at:
            if at == latest.at:
                latest = _Observation(latest.row, at, episode, ambiguous=True)
            continue
        window = _window(row, binding.bucket)
        if _running(window, at):
            episode = None
        elif _restored(window) and episode is None:
            episode = row["reading_id"]
        latest = _Observation(row, at, episode)
    return latest


def _bound_to_seat(account: Mapping[str, Any], host_seat: tuple[str, str]) -> bool:
    if not account["account_usable"] or "clock_start" not in account:
        return False
    binding = parse_clock_seat(account["clock_start"])
    return (binding.host, binding.seat) == host_seat


def _observed_on_seat(
    history: list[dict[str, Any]], host_seat: tuple[str, str], *, since: datetime, now: datetime
) -> bool:
    return any(
        (row["host"], row["seat"]) == host_seat
        and since <= parse_time(row["observed_at"], "allowance observed_at") <= now
        and parse_time(row["recorded_at"], "allowance recorded_at") <= now
        for row in history
    )


def _require_exclusive_seat(
    accounts: Mapping[str, Any],
    account_id: str,
    binding: AllowanceClockSeat,
    *,
    since: datetime,
    now: datetime,
) -> None:
    host_seat = (binding.host, binding.seat)
    for other_id, other in accounts.items():
        if other_id == account_id:
            continue
        if _bound_to_seat(other, host_seat):
            raise AllowanceClockRefused("the bound seat is enabled for another allowance account")
        if _observed_on_seat(other["history"], host_seat, since=since, now=now):
            raise AllowanceClockRefused(
                "the bound seat has a current observation on another account"
            )


def allowance_clock_request(
    store: Path, account_id: str, *, now: datetime
) -> AllowanceClockRequest:
    """Require an unambiguous explicitly dormant bucket observed by the bound seat."""
    report = allowance_report(store, as_of=now)
    accounts = report["accounts"]
    account = accounts.get(account_id)
    if account is None or not account["account_usable"]:
        raise AllowanceClockRefused("the allowance account is unavailable")
    if account["renewal_rule"] != "on_first_request" or "clock_start" not in account:
        raise AllowanceClockRefused("the account is not enabled for first-use allowance starts")
    binding = parse_clock_seat(account["clock_start"])
    observation = _observed_account(account, binding, now)
    if observation is None or observation.ambiguous or observation.episode_id is None:
        raise AllowanceClockRefused("no unambiguous restored allowance window was observed")
    row = observation.row
    if (row["host"], row["seat"]) != (binding.host, binding.seat):
        raise AllowanceClockRefused("the latest allowance observation is not from the bound seat")
    if not _restored(_window(row, binding.bucket)):
        raise AllowanceClockRefused("the bound seat has not reported a restored dormant window")
    _require_exclusive_seat(accounts, account_id, binding, since=observation.at, now=now)
    return AllowanceClockRequest(
        account_id, account["vendor"], binding, observation.episode_id, row["reading_id"]
    )
