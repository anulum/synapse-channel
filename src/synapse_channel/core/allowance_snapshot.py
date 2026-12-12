# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — allowance snapshot wire contract
"""Validate the read-only allowance snapshot shared by collectors and accounting."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Context, Decimal, localcontext
from typing import Literal

from synapse_channel.core.allowance_fingerprint import FINGERPRINT_REASONS, parse_fingerprint
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.protocol import loads_document

Reader = Literal["codex", "claude-statusline", "claude-stream", "agy", "grok"]
ALLOWANCE_SCHEMA = "synapse.allowance-snapshot.v2"
ALLOWANCE_SCHEMA_V1 = "synapse.allowance-snapshot.v1"
ALLOWANCE_SNAPSHOT_MAX_BYTES = 65_536
READERS: tuple[Reader, ...] = ("codex", "claude-statusline", "claude-stream", "agy", "grok")
VENDORS: dict[Reader, str] = {
    "codex": "openai",
    "claude-statusline": "anthropic",
    "claude-stream": "anthropic",
    "agy": "google",
    "grok": "xai",
}
SOURCE_COMMANDS: dict[Reader, str] = {
    "codex": "codex app-server account/rateLimits/read",
    "claude-statusline": "claude status line",
    "claude-stream": "claude stream-json rate_limit_event",
    "agy": "agy usage --json",
    "grok": "grok usage --json",
}
_VERSION = re.compile(r"\b[0-9]+(?:\.[0-9]+){1,3}(?:[-+][0-9A-Za-z.-]+)?\b")
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}")
_ACCOUNT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")


def label(value: object) -> str | None:
    """Return a short non-email identifier or no label."""
    return value if isinstance(value, str) and _LABEL.fullmatch(value) else None


def cli_version(value: str) -> str | None:
    """Extract only the version token from a CLI version banner."""
    match = _VERSION.search(value)
    return match[0] if match is not None else None


def minutes(value: object) -> int | None:
    """Normalise the positive integer duration reported by a provider."""
    return value if type(value) is int and value > 0 else None


def utc_instant(value: object) -> datetime | None:
    """Read a timestamp with an explicit offset and express it in UTC."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(UTC) if parsed.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


CODEX_PLANS = frozenset(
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

_SOURCE_VENDOR = {SOURCE_COMMANDS[reader]: VENDORS[reader] for reader in READERS}
_REASONS = frozenset(
    {"capture_required", "timeout", "unavailable", "invalid_response", "no_quota_data"}
)
_FIELDS = frozenset(
    {
        "schema",
        "vendor",
        "account",
        "seat",
        "host",
        "observed_at",
        "source_command",
        "cli_version",
        "status",
        "reason",
        "windows",
    }
)
_FIELDS_V2 = _FIELDS | {"account_fingerprint", "fingerprint_reason"}
_SCHEMA_FIELDS = {ALLOWANCE_SCHEMA_V1: _FIELDS, ALLOWANCE_SCHEMA: _FIELDS_V2}
_WINDOW_FIELDS = frozenset(
    {
        "bucket",
        "used_percent",
        "window_minutes",
        "resets_at",
        "window_started",
        "plan",
        "reserved_percent",
    }
)


class AllowanceSnapshotError(SynapseError, ValueError):
    """Report a validation error without reproducing a private snapshot."""

    code = "allowance_snapshot"


def account_label(value: object) -> str | None:
    """Return a bounded account label or no label."""
    return value if isinstance(value, str) and _ACCOUNT.fullmatch(value) else None


@dataclass(frozen=True)
class ReportedAllowanceWindow:
    """One observed vendor bucket with exact percentage quantities."""

    bucket: str
    used_percent: Decimal
    reserved_percent: Decimal | None
    window_minutes: int | None
    resets_at: datetime | None
    window_started: bool | None
    plan: str | None

    @property
    def remaining_percent(self) -> Decimal:
        """Subtract reported consumption and any reported provider reservation."""
        with localcontext(Context(prec=24)):
            return max(Decimal(0), Decimal(100) - self.used_percent - (self.reserved_percent or 0))


@dataclass(frozen=True)
class ReportedAllowance:
    """A validated collector observation and its source identity."""

    vendor: str
    account: str
    seat: str
    host: str
    observed_at: datetime
    source_command: str
    cli_version: str | None
    reason: str | None
    windows: tuple[ReportedAllowanceWindow, ...]
    account_fingerprint: str | None = None
    fingerprint_reason: str | None = "schema_v1"


def _unique_object(items: list[tuple[str, object]]) -> dict[str, object]:
    """Reject repeated JSON field names instead of silently resolving them."""
    result = dict(items)
    if len(result) != len(items):
        raise AllowanceSnapshotError("snapshot contains a repeated field")
    return result


def _percent(value: object) -> Decimal:
    """Require an exact bounded quota quantity that is safe to subtract."""
    if isinstance(value, bool) or not isinstance(value, (Decimal, int)):
        raise AllowanceSnapshotError("window percentage must be a JSON number")
    percent = Decimal(value)
    if not percent.is_finite() or not 0 <= percent <= 100:
        raise AllowanceSnapshotError("window percentage must be finite and between 0 and 100")
    if percent.is_zero():
        return Decimal(0)
    exponent = percent.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -18:
        raise AllowanceSnapshotError("window percentage exceeds 18 decimal places")
    return percent


def _window_timing(
    raw_minutes: object,
    raw_reset: object,
    started: object,
) -> tuple[int | None, datetime | None, bool | None]:
    """Validate reported reset metadata without assigning an inferred clock."""
    duration = None if raw_minutes is None else minutes(raw_minutes)
    reset = None if raw_reset is None else utc_instant(raw_reset)
    if (
        (raw_minutes is not None and duration is None)
        or (raw_reset is not None and reset is None)
        or (started is not None and not isinstance(started, bool))
        or (started is False and reset is not None)
        or (started is True and reset is None)
    ):
        raise AllowanceSnapshotError("invalid allowance window timing")
    return duration, reset, started


def _reported_window(value: object, vendor: str) -> ReportedAllowanceWindow:
    """Validate the closed schema of a vendor bucket."""
    if not isinstance(value, dict) or set(value) != _WINDOW_FIELDS:
        raise AllowanceSnapshotError("invalid allowance window fields")
    bucket = label(value["bucket"])
    if bucket is None:
        raise AllowanceSnapshotError("invalid allowance bucket")
    reserve = value["reserved_percent"]
    duration, reset, started = _window_timing(
        value["window_minutes"], value["resets_at"], value["window_started"]
    )
    plan = value["plan"]
    if plan is not None and (
        vendor != "openai" or not isinstance(plan, str) or plan not in CODEX_PLANS
    ):
        raise AllowanceSnapshotError("invalid allowance plan")
    return ReportedAllowanceWindow(
        bucket=bucket,
        used_percent=_percent(value["used_percent"]),
        reserved_percent=None if reserve is None else _percent(reserve),
        window_minutes=duration,
        resets_at=reset,
        window_started=started,
        plan=plan,
    )


def _snapshot_identity(
    payload: dict[str, object],
) -> tuple[str, str, str, str, str, datetime]:
    """Check vendor, collector source, and local identity fields."""
    vendor, source = payload["vendor"], payload["source_command"]
    account = account_label(payload["account"])
    seat, host = label(payload["seat"]), label(payload["host"])
    observed = utc_instant(payload["observed_at"])
    if (
        not isinstance(vendor, str)
        or not isinstance(source, str)
        or _SOURCE_VENDOR.get(source) != vendor
        or account is None
        or seat is None
        or host is None
        or observed is None
    ):
        raise AllowanceSnapshotError("invalid allowance source or identity")
    return vendor, source, account, seat, host, observed


def _snapshot_windows(
    payload: dict[str, object], vendor: str
) -> tuple[str | None, tuple[ReportedAllowanceWindow, ...]]:
    """Reject conflicting status, unknown payloads and duplicate buckets."""
    raw_windows = payload["windows"]
    if not isinstance(raw_windows, list) or len(raw_windows) > 128:
        raise AllowanceSnapshotError("invalid allowance windows")
    reason = payload["reason"]
    status = payload["status"]
    if status == "unknown":
        if raw_windows or not isinstance(reason, str) or reason not in _REASONS:
            raise AllowanceSnapshotError("inconsistent unknown allowance")
    elif status != "known" or not raw_windows or reason is not None or vendor == "xai":
        raise AllowanceSnapshotError("inconsistent known allowance")
    windows = tuple(_reported_window(value, vendor) for value in raw_windows)
    if len({window.bucket for window in windows}) != len(windows):
        raise AllowanceSnapshotError("allowance contains duplicate buckets")
    return reason, windows


def _snapshot_fingerprint(payload: dict[str, object]) -> tuple[str | None, str | None]:
    """Return the sign-in fingerprint, or the stable reason a reading has none."""
    if payload["schema"] == ALLOWANCE_SCHEMA_V1:
        return None, "schema_v1"
    raw, reason = payload["account_fingerprint"], payload["fingerprint_reason"]
    fingerprint = parse_fingerprint(raw)
    if raw is not None and fingerprint is None:
        raise AllowanceSnapshotError("invalid account fingerprint")
    if (fingerprint is None) == (reason is None):
        raise AllowanceSnapshotError("a reading needs a fingerprint or a reason for its absence")
    if reason is not None and reason not in FINGERPRINT_REASONS:
        raise AllowanceSnapshotError("invalid account fingerprint reason")
    return fingerprint, None if reason is None else str(reason)


def parse_reported_allowance(raw: bytes) -> ReportedAllowance:
    """Validate one captured snapshot and keep all amounts in percent units."""
    if len(raw) > ALLOWANCE_SNAPSHOT_MAX_BYTES:
        raise AllowanceSnapshotError("allowance snapshot exceeds 64 KiB")
    try:
        payload = loads_document(
            raw.decode("utf-8-sig"), parse_float=Decimal, object_pairs_hook=_unique_object
        )
    except (ValueError, ArithmeticError, RecursionError) as exc:
        raise AllowanceSnapshotError("invalid allowance snapshot JSON") from exc
    schema = payload.get("schema") if isinstance(payload, dict) else None
    expected = _SCHEMA_FIELDS.get(schema) if isinstance(schema, str) else None
    if not isinstance(payload, dict) or expected is None or set(payload) != expected:
        raise AllowanceSnapshotError("unknown allowance snapshot schema or fields")
    vendor, source, account, seat, host, observed = _snapshot_identity(payload)
    version = payload["cli_version"]
    if version is not None and (
        not isinstance(version, str) or _VERSION.fullmatch(version) is None
    ):
        raise AllowanceSnapshotError("invalid allowance CLI version")
    reason, windows = _snapshot_windows(payload, vendor)
    fingerprint, fingerprint_reason = _snapshot_fingerprint(payload)
    return ReportedAllowance(
        vendor,
        account,
        seat,
        host,
        observed,
        source,
        version,
        reason,
        windows,
        fingerprint,
        fingerprint_reason,
    )
