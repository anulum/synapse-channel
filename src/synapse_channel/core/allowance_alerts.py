# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — advisory subscription allowance notices
"""Plan directed reset and lapse notices from effective allowance evidence."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from synapse_channel.core.agent_liveness import waiter_owner
from synapse_channel.core.allowance_snapshot import label
from synapse_channel.core.entitlements import parse_time
from synapse_channel.core.errors import SynapseError

NoticeKind = Literal["allowance_reset", "allowance_lapse"]
_WORK = frozenset({"implementation", "review", "research"})
_IDENTITY_PART = r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}"
_IDENTITY = re.compile(rf"{_IDENTITY_PART}/{_IDENTITY_PART}")
_CONFIG_REQUIRED = frozenset({"sender", "recipients", "accounts"})
_CONFIG_OPTIONAL = frozenset({"reset_lookback_minutes", "lapse_lead_minutes"})


class AllowanceAlertError(SynapseError, ValueError):
    """Report invalid alert configuration or an unavailable delivery boundary."""

    code = "allowance_alert"


@dataclass(frozen=True)
class SurplusTask:
    """One owner-configured item to propose when allowance is available."""

    task_id: str
    work: str


@dataclass(frozen=True)
class AllowanceAlertConfig:
    """An explicit sender, recipient list and work plan for local accounts."""

    sender: str
    recipients: tuple[str, ...]
    accounts: Mapping[str, tuple[SurplusTask, ...]]
    reset_lookback: timedelta
    lapse_lead: timedelta


def _identity(value: object) -> str:
    """Accept a single logical seat with no routing selector or receiver alias."""
    if (
        not isinstance(value, str)
        or _IDENTITY.fullmatch(value) is None
        or waiter_owner(value) != value
    ):
        raise AllowanceAlertError("alert identities must be exact PROJECT/seat names")
    return value


def _minutes(value: object, field: str) -> timedelta:
    if type(value) is not int or not 1 <= value <= 10080:
        raise AllowanceAlertError(f"{field} must be an integer from 1 to 10080")
    return timedelta(minutes=value)


def _work_plan(value: object) -> tuple[SurplusTask, ...]:
    if not isinstance(value, list) or not 1 <= len(value) <= 8:
        raise AllowanceAlertError("each alert account needs 1 to 8 surplus tasks")
    tasks = []
    seen = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {"task_id", "work"}:
            raise AllowanceAlertError("surplus tasks need task_id and work")
        task = label(item["task_id"])
        work = item["work"]
        if task is None or task in seen or not isinstance(work, str) or work not in _WORK:
            raise AllowanceAlertError("surplus tasks need unique ids and supported work")
        seen.add(task)
        tasks.append(SurplusTask(task, work))
    return tuple(tasks)


def _accounts(value: object) -> dict[str, tuple[SurplusTask, ...]]:
    if not isinstance(value, dict) or not 1 <= len(value) <= 128:
        raise AllowanceAlertError("alerts must name 1 to 128 local accounts")
    accounts = {}
    for key, plan in value.items():
        account_id = label(key)
        if account_id is None:
            raise AllowanceAlertError("invalid allowance account id")
        accounts[account_id] = _work_plan(plan)
    return accounts


def parse_allowance_alert_config(value: object) -> AllowanceAlertConfig:
    """Read an exact owner-supplied configuration, including the proposed work."""
    if not isinstance(value, dict) or not _CONFIG_REQUIRED <= set(value) <= (
        _CONFIG_REQUIRED | _CONFIG_OPTIONAL
    ):
        raise AllowanceAlertError("invalid allowance alert configuration fields")
    sender = _identity(value["sender"])
    targets = value["recipients"]
    if not isinstance(targets, list) or not 1 <= len(targets) <= 16:
        raise AllowanceAlertError("alerts need 1 to 16 configured recipients")
    recipients = tuple(_identity(target) for target in targets)
    if sender in recipients or len(set(recipients)) != len(recipients):
        raise AllowanceAlertError("alert recipients must be distinct and different from the sender")
    return AllowanceAlertConfig(
        sender,
        recipients,
        _accounts(value["accounts"]),
        _minutes(value.get("reset_lookback_minutes", 60), "reset lookback"),
        _minutes(value.get("lapse_lead_minutes", 60), "lapse lead"),
    )


@dataclass(frozen=True)
class AllowanceNotice:
    """One logical alert with a stable identity across repeated scans."""

    kind: NoticeKind
    account_id: str
    vendor: str
    bucket: str
    window_id: str
    observed_at: str
    resets_at: str | None
    remaining_percent: str
    work: tuple[SurplusTask, ...]
    reason: str | None = None

    def message_id(self, recipient: str) -> str:
        """Key delivery by logical window/event and exact recipient."""
        identity = (self.kind, self.account_id, self.vendor, self.bucket, self.window_id, recipient)
        return "allowance-" + hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    def document(self) -> dict[str, object]:
        """Render private advisory evidence and the proposed work items."""
        return {
            "kind": self.kind,
            "account_id": self.account_id,
            "vendor": self.vendor,
            "bucket": self.bucket,
            "observed_at": self.observed_at,
            "resets_at": self.resets_at,
            "remaining_percent": self.remaining_percent,
            "reason": self.reason,
            "surplus_plan": [{"task_id": row.task_id, "work": row.work} for row in self.work],
            "advice": "Confirm current headroom and select approved work before the window ends.",
        }


@dataclass(frozen=True)
class _Reset:
    reading_id: str
    observed_at: str
    recorded_at: str
    reason: str
    early_window: Mapping[str, Any] | None


def _latest_resets(account: Mapping[str, Any]) -> dict[str, _Reset]:
    """Select the latest effective reset for each bucket from the ledger report."""
    result = {}
    for reading in account["history"]:
        early_windows = reading.get("early_reset_windows", {})
        for bucket, reason in reading["resets"].items():
            result[bucket] = _Reset(
                reading["reading_id"],
                reading["observed_at"],
                reading["recorded_at"],
                reason,
                early_windows.get(bucket),
            )
    return result


def _reset_notice(
    reset: _Reset | None,
    account_id: str,
    vendor: str,
    bucket: str,
    work: tuple[SurplusTask, ...],
    *,
    cutoff: datetime,
    now: datetime,
) -> AllowanceNotice | None:
    if reset is None or reset.early_window is None:
        return None
    window = reset.early_window
    expiry = window["resets_at"]
    if (
        not cutoff <= parse_time(reset.observed_at, "reset observed_at") <= now
        or not cutoff <= parse_time(reset.recorded_at, "reset recorded_at") <= now
        or (expiry is not None and now >= parse_time(expiry, "reset window expiry"))
    ):
        return None
    return AllowanceNotice(
        "allowance_reset",
        account_id,
        vendor,
        bucket,
        reset.reading_id,
        reset.observed_at,
        expiry,
        window["headroom_percent"],
        work,
        reset.reason,
    )


def _bucket_notices(
    account_id: str,
    account: Mapping[str, Any],
    bucket: str,
    reset: _Reset | None,
    config: AllowanceAlertConfig,
    now: datetime,
) -> list[AllowanceNotice]:
    vendor = account["vendor"]
    current = account["buckets"][bucket]
    plan = config.accounts[account_id]
    expiry = current["resets_at"]
    available = current["headroom_percent"]
    if Decimal(available) <= 0 or (expiry is not None and now >= parse_time(expiry, "resets_at")):
        return []
    notice = _reset_notice(
        reset, account_id, vendor, bucket, plan, cutoff=now - config.reset_lookback, now=now
    )
    notices = [notice] if notice is not None else []
    if expiry is not None and parse_time(expiry, "resets_at") <= now + config.lapse_lead:
        period = reset.reading_id if reset is not None else f"initial:{account['label']}"
        notices.append(
            AllowanceNotice(
                "allowance_lapse",
                account_id,
                vendor,
                bucket,
                period,
                current["observed_at"],
                expiry,
                available,
                plan,
            )
        )
    return notices


def plan_allowance_notices(
    report: Mapping[str, Any], config: AllowanceAlertConfig, *, now: datetime
) -> tuple[AllowanceNotice, ...]:
    """Plan recent out-of-band resets and warnings for remaining quota about to expire."""
    accounts = report["accounts"]
    notices = []
    for account_id in config.accounts:
        account = accounts.get(account_id)
        if account is None:
            raise AllowanceAlertError("a configured alert account has no allowance binding")
        if not account["account_usable"]:
            continue
        resets = _latest_resets(account)
        for bucket in account["buckets"]:
            notices.extend(
                _bucket_notices(
                    account_id,
                    account,
                    bucket,
                    resets.get(bucket),
                    config,
                    now,
                )
            )
    return tuple(notices)
