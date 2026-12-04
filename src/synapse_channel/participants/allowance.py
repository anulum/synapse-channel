# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — read-only provider allowance observations
"""Normalised quota observations without vendor account identifiers."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

Reader = Literal["codex", "claude-statusline", "claude-stream", "agy", "grok"]
ALLOWANCE_SCHEMA = "synapse.allowance-snapshot.v1"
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


def amount(value: object, *, maximum: float) -> float | None:
    """Return a finite usage number in the specified range, excluding booleans."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if 0 <= value <= maximum:
        return float(value)
    return None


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


def epoch_reset(value: object) -> datetime | None:
    """Read a positive UNIX reset timestamp without guessing absent data."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value:
        return None
    try:
        return datetime.fromtimestamp(value, UTC)
    except (ValueError, OverflowError, OSError):
        return None


def utc_text(value: datetime) -> str:
    """Render the UTC instant with a machine-readable UTC suffix."""
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class AllowanceWindow:
    """One provider-reported quota bucket with an optional reset anchor."""

    bucket: str
    used_percent: float
    window_minutes: int | None = None
    resets_at: datetime | None = None
    window_started: bool | None = None
    plan: str | None = None

    def to_payload(self) -> dict[str, object]:
        """Return only the documented public window fields."""
        return {
            "bucket": self.bucket,
            "used_percent": self.used_percent,
            "window_minutes": self.window_minutes,
            "resets_at": utc_text(self.resets_at) if self.resets_at is not None else None,
            "window_started": self.window_started,
            "plan": self.plan,
            "reserved_percent": None,
        }


@dataclass(frozen=True)
class AllowanceIdentity:
    """Operator-supplied labels and UTC time for a provider observation."""

    account: str
    seat: str
    host: str
    observed_at: datetime

    def __post_init__(self) -> None:
        """Require local labels and an explicitly UTC observation instant."""
        if _ACCOUNT.fullmatch(self.account) is None:
            raise ValueError("account must be a local label without an e-mail address")
        if label(self.seat) is None or label(self.host) is None:
            raise ValueError("seat and host must be nonempty identifiers")
        if self.observed_at.utcoffset() != timedelta(0):
            raise ValueError("allowance observation time must be UTC")


def snapshot(
    reader: Reader,
    identity: AllowanceIdentity,
    version: str | None,
    windows: tuple[AllowanceWindow, ...],
    *,
    reason: str = "no_quota_data",
) -> dict[str, object]:
    """Build a dated read-only snapshot without pretending absent data is zero."""
    return {
        "schema": ALLOWANCE_SCHEMA,
        "vendor": VENDORS[reader],
        "account": identity.account,
        "seat": identity.seat,
        "host": identity.host,
        "observed_at": utc_text(identity.observed_at),
        "source_command": SOURCE_COMMANDS[reader],
        "cli_version": version,
        "status": "known" if windows else "unknown",
        "reason": None if windows else reason,
        "windows": [window.to_payload() for window in windows],
    }
