# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — read-only provider allowance observations
"""Normalised quota observations that name vendor accounts only by keyed fingerprint."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from synapse_channel.core.allowance_snapshot import (
    ALLOWANCE_SCHEMA,
    SOURCE_COMMANDS,
    VENDORS,
    account_label,
    label,
)
from synapse_channel.core.allowance_snapshot import READERS as READERS
from synapse_channel.core.allowance_snapshot import Reader as Reader
from synapse_channel.core.allowance_snapshot import cli_version as cli_version
from synapse_channel.core.allowance_snapshot import minutes as minutes
from synapse_channel.core.allowance_snapshot import utc_instant as utc_instant
from synapse_channel.core.finite_numbers import finite_number


def amount(value: object, *, maximum: float) -> float | None:
    """Return a finite usage number in the specified range, excluding booleans."""
    number = finite_number(value)
    return float(number) + 0.0 if number is not None and 0 <= number <= maximum else None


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
        if account_label(self.account) is None:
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
    fingerprint: str | None = None,
    fingerprint_reason: str = "no_fingerprint_key",
) -> dict[str, object]:
    """Build a dated read-only snapshot without pretending absent data is zero.

    ``fingerprint`` names the signed-in vendor account under the owner key;
    without one, ``fingerprint_reason`` says why the reading has none.
    """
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
        "account_fingerprint": fingerprint,
        "fingerprint_reason": None if fingerprint is not None else fingerprint_reason,
    }
