# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — vendor quota response adapters
"""Extract only established quota fields from vendor output."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import cast

from synapse_channel.participants.allowance import (
    AllowanceWindow,
    Reader,
    amount,
    epoch_reset,
    label,
    minutes,
    utc_instant,
)

_CODEX_PLANS = frozenset(
    {
        "free",
        "go",
        "plus",
        "pro",
        "prolite",
        "promax",
        "team",
        "self_serve_business_prolite",
        "self_serve_business_usage_based",
        "business",
        "ent26",
        "enterprise_cbp_automation",
        "enterprise_cbp_usage_based",
        "enterprise",
        "edu",
        "edu_plus",
        "edu_pro",
        "sci",
        "sci_plus",
    }
)
_CLAUDE_WINDOWS = {"five_hour": 300, "seven_day": 10080}
_AGY_WINDOWS = {"5h": 300, "weekly": 10080}
_UNSTARTED = datetime(1970, 1, 1, tzinfo=UTC)


def object_data(value: object) -> dict[str, object]:
    """Expose a decoded object or an empty object for an unavailable block."""
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _array(value: object) -> list[object]:
    """Expose a decoded array or an empty list for an unavailable block."""
    return cast(list[object], value) if isinstance(value, list) else []


def decode_allowance_json(data: bytes) -> object:
    """Decode vendor JSON without exposing invalid contents in an error."""
    try:
        value: object = json.loads(data)
    except (ValueError, RecursionError):
        return None
    return value


def _window(
    bucket: str, used: object, duration: object, reset: object, *, plan: str | None = None
) -> AllowanceWindow | None:
    """Normalise a vendor window expressed as percent, minutes and epoch."""
    percentage = amount(used, maximum=100)
    if percentage is None:
        return None
    return AllowanceWindow(bucket, percentage, minutes(duration), epoch_reset(reset), plan=plan)


def _codex_windows(payload: object) -> tuple[AllowanceWindow, ...]:
    """Use the multi-bucket Codex view when present, otherwise the legacy view."""
    doc = object_data(payload)
    if "result" in doc:
        doc = object_data(doc["result"])
    buckets = doc.get("rateLimitsByLimitId")
    if buckets is None:
        legacy = object_data(doc.get("rateLimits"))
        buckets = {label(legacy.get("limitId")) or "default": legacy}
    windows: list[AllowanceWindow] = []
    for key, value in object_data(buckets).items():
        bucket = label(key)
        if bucket is None:
            continue
        bucket_data = object_data(value)
        plan = bucket_data.get("planType")
        for name in ("primary", "secondary"):
            quota = object_data(bucket_data.get(name))
            row = _window(
                f"{bucket}:{name}",
                quota.get("usedPercent"),
                quota.get("windowDurationMins"),
                quota.get("resetsAt"),
                plan=plan if isinstance(plan, str) and plan in _CODEX_PLANS else None,
            )
            if row is not None:
                windows.append(row)
    return tuple(windows)


def _claude_status(payload: object) -> tuple[AllowanceWindow, ...]:
    """Read only documented Claude status-line windows."""
    rate_limits = object_data(object_data(payload).get("rate_limits"))
    windows: list[AllowanceWindow] = []
    for name, duration in _CLAUDE_WINDOWS.items():
        quota = object_data(rate_limits.get(name))
        row = _window(name, quota.get("used_percentage"), duration, quota.get("resets_at"))
        if row is not None:
            windows.append(row)
    return tuple(windows)


def _claude_stream(data: bytes) -> tuple[AllowanceWindow, ...]:
    """Use the latest streamed rate-limit event without inferring a window length."""
    quota: dict[str, object] = {}
    for line in data.splitlines():
        event = object_data(decode_allowance_json(line))
        if event.get("type") == "rate_limit_event":
            quota = object_data(event.get("rate_limit_info"))
    fraction = amount(quota.get("utilization"), maximum=1)
    if fraction is None:
        return ()
    return (
        AllowanceWindow("reported", fraction * 100, resets_at=epoch_reset(quota.get("resetsAt"))),
    )


def _agy_window(payload: object) -> AllowanceWindow | None:
    """Read only the verified quota bucket fields from Agy usage."""
    bucket = object_data(payload)
    key = label(bucket.get("id"))
    window = bucket.get("window")
    fraction = amount(bucket.get("remaining_fraction"), maximum=1)
    if key is None or not isinstance(window, str) or window not in _AGY_WINDOWS or fraction is None:
        return None
    reset = utc_instant(bucket.get("reset_time"))
    return AllowanceWindow(
        key,
        round((1 - fraction) * 100, 10),
        _AGY_WINDOWS[window],
        reset if reset != _UNSTARTED else None,
        reset != _UNSTARTED if reset is not None else None,
    )


def _agy_windows(payload: object) -> tuple[AllowanceWindow, ...]:
    """Normalise named Agy buckets without preserving unrecognised fields."""
    command = object_data(object_data(payload).get("command"))
    groups = _array(object_data(command.get("data")).get("groups"))
    unique: dict[str, AllowanceWindow] = {}
    conflicts: set[str] = set()
    for group in groups:
        for raw in _array(object_data(group).get("buckets")):
            row = _agy_window(raw)
            if row is not None:
                if row.bucket in unique and unique[row.bucket] != row:
                    conflicts.add(row.bucket)
                unique[row.bucket] = row
    return tuple(row for key, row in unique.items() if key not in conflicts)


def allowance_windows(reader: Reader, data: bytes) -> tuple[AllowanceWindow, ...]:
    """Read a captured response in the selected format without making a provider call."""
    if reader == "claude-stream":
        return _claude_stream(data)
    payload = decode_allowance_json(data)
    if reader == "codex":
        return _codex_windows(payload)
    if reader == "claude-statusline":
        return _claude_status(payload)
    if reader == "agy":
        return _agy_windows(payload)
    # A Grok plan response format still needs verification with an existing leader.
    return ()
