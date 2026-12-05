# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — real allowance ledger fixtures
"""Create disposable accounts and import observations through the production APIs."""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from synapse_channel.core.allowance_fingerprint import account_fingerprint
from synapse_channel.core.allowance_ledger import import_allowance
from synapse_channel.core.entitlement_store import append_event


def create_allowance_account(
    path: Path,
    account_id: str,
    at: datetime,
    *,
    vendor: str = "anthropic",
    fingerprint: str | None = None,
    expires_at: datetime | None = None,
    status: str = "active",
) -> None:
    """Append one bound account to a real disposable owner-local ledger.

    Parameters
    ----------
    path : pathlib.Path
        Ledger created by the production event appender.
    account_id : str
        Opaque ledger account identifier.
    at : datetime.datetime
        Recorded account event time.
    vendor : str, optional
        Collector vendor.
    fingerprint : str or None, optional
        Disposable keyed fingerprint required by this account when supplied.
    expires_at : datetime.datetime or None, optional
        Account lapse deadline.
    status : str, optional
        Recorded account status.
    """
    allowance: dict[str, object] = {"vendor": vendor, "label": "PRIVATE-COLLECTOR-" + account_id}
    if fingerprint is not None:
        allowance.update(fingerprints=[fingerprint], require_fingerprint=True)
    event: dict[str, object] = {
        "event_id": "created-" + account_id,
        "kind": "account",
        "recorded_at": at.isoformat(),
        "source": "operator",
        "confidence": "operator",
        "account_id": account_id,
        "label": "PRIVATE-OWNER-" + account_id,
        "status": status,
        "credential_ref": "ref:PRIVATE-CREDENTIAL-" + account_id,
        "allowance": allowance,
    }
    if expires_at is not None:
        event["expires_at"] = expires_at.isoformat()
    assert append_event(path, event)


def record_allowance(
    path: Path,
    account_id: str,
    observed_at: datetime,
    now: datetime,
    *,
    used: float | None = 40,
    reserved: float | None = None,
    resets_at: datetime | None = None,
    started: bool | None = None,
    fingerprint: str | None = None,
    vendor: str = "anthropic",
    bucket: str = "five_hour",
    seat: str = "ALLOWANCE-TEST/one",
    host: str = "local-test",
) -> dict[str, object]:
    """Import a real quota snapshot and return its durable import receipt.

    Parameters
    ----------
    path : pathlib.Path
        Existing disposable account ledger.
    account_id : str
        Exact bound account.
    observed_at, now : datetime.datetime
        Observation and import times accepted by the public import contract.
    used, reserved : float or None, optional
        Reported percentages. Used=None represents an unknown reading.
    resets_at : datetime.datetime or None, optional
        Reported next reset.
    started : bool or None, optional
        Collector window-start evidence.
    fingerprint : str or None, optional
        Disposable verified account fingerprint.
    vendor, bucket, seat, host : str, optional
        Collector provenance and quota bucket.

    Returns
    -------
    dict
        The production import result.
    """
    document: dict[str, object] = {
        "schema": "synapse.allowance-snapshot.v2"
        if fingerprint
        else "synapse.allowance-snapshot.v1",
        "vendor": vendor,
        "account": "PRIVATE-COLLECTOR-" + account_id,
        "seat": seat,
        "host": host,
        "source_command": {
            "anthropic": "claude status line",
            "openai": "codex app-server account/rateLimits/read",
            "google": "agy usage --json",
        }[vendor],
        "observed_at": observed_at.isoformat(),
        "cli_version": "1.2.3",
        "status": "unknown" if used is None else "known",
        "reason": "no_quota_data" if used is None else None,
        "windows": []
        if used is None
        else [
            {
                "bucket": bucket,
                "used_percent": used,
                "reserved_percent": reserved,
                "resets_at": None if resets_at is None else resets_at.isoformat(),
                "window_started": started,
                "window_minutes": 10080 if bucket == "seven_day" else 300,
                "plan": None,
            }
        ],
    }
    if fingerprint is not None:
        document.update(account_fingerprint=fingerprint, fingerprint_reason=None)
    return import_allowance(path, account_id, json.dumps(document).encode(), now=now)


def seed_dashboard_allowances(path: Path, *, now: datetime) -> None:
    """Seed private accounts and real observations used by browser integration gates.

    Parameters
    ----------
    path : pathlib.Path
        New disposable owner-only ledger.
    now : datetime.datetime
        Current offset-aware seed time. The data includes prior observations,
        verified resets, a stale account and a genuinely unknown quota.
    """
    key = os.urandom(32)
    first = account_fingerprint(key, "anthropic", ("disposable-browser-account-a",))
    second = account_fingerprint(key, "openai", ("disposable-browser-account-b",))
    stale = account_fingerprint(key, "anthropic", ("disposable-browser-stale",))
    created = now - timedelta(days=40)
    create_allowance_account(
        path, "account-a", created, fingerprint=first, expires_at=now + timedelta(days=2)
    )
    create_allowance_account(
        path,
        "account-b",
        created,
        vendor="openai",
        fingerprint=second,
        expires_at=now + timedelta(days=1),
    )
    create_allowance_account(path, "account-stale", created, fingerprint=stale)
    create_allowance_account(path, "account-unknown", created, vendor="google")
    create_allowance_account(
        path, "account-inactive", created, status="suspended", expires_at=now - timedelta(days=1)
    )
    create_allowance_account(
        path, "account-expired", created, status="expired", expires_at=now - timedelta(days=2)
    )
    record_allowance(
        path,
        "account-a",
        now - timedelta(days=9),
        now,
        used=70,
        bucket="seven_day",
        resets_at=now - timedelta(days=3),
        fingerprint=first,
    )
    record_allowance(
        path,
        "account-a",
        now - timedelta(days=2),
        now,
        used=50,
        bucket="seven_day",
        resets_at=now + timedelta(days=5),
        fingerprint=first,
    )
    record_allowance(
        path,
        "account-a",
        now - timedelta(hours=1),
        now,
        used=40,
        resets_at=now - timedelta(seconds=5),
        fingerprint=first,
    )
    record_allowance(
        path,
        "account-a",
        now - timedelta(seconds=30),
        now,
        used=60,
        resets_at=now - timedelta(seconds=5),
        fingerprint=first,
    )
    record_allowance(
        path,
        "account-a",
        now - timedelta(seconds=20),
        now,
        used=20,
        reserved=5,
        bucket="seven_day",
        resets_at=now + timedelta(days=5),
        fingerprint=first,
    )
    record_allowance(
        path,
        "account-b",
        now - timedelta(hours=2),
        now,
        used=80,
        vendor="openai",
        resets_at=now + timedelta(hours=3),
        fingerprint=second,
        seat="ALLOWANCE-TEST/two",
    )
    record_allowance(
        path,
        "account-b",
        now - timedelta(seconds=10),
        now,
        used=10,
        vendor="openai",
        resets_at=now + timedelta(hours=3),
        fingerprint=second,
        seat="ALLOWANCE-TEST/two",
    )
    record_allowance(
        path,
        "account-b",
        now - timedelta(seconds=5),
        now,
        used=100,
        vendor="openai",
        bucket="seven_day",
        resets_at=now + timedelta(days=6),
        fingerprint=second,
        seat="ALLOWANCE-TEST/two",
    )
    record_allowance(
        path,
        "account-stale",
        now - timedelta(minutes=11),
        now,
        used=40,
        resets_at=now + timedelta(hours=2),
        fingerprint=stale,
        host="other-test-host",
        seat="ALLOWANCE-TEST/three",
    )
    record_allowance(
        path,
        "account-unknown",
        now - timedelta(seconds=5),
        now,
        used=None,
        vendor="google",
        seat="ALLOWANCE-TEST/unknown",
    )
    record_allowance(
        path,
        "account-inactive",
        now - timedelta(seconds=15),
        now,
        used=50,
        resets_at=now + timedelta(hours=2),
        seat="ALLOWANCE-TEST/inactive",
    )
    for account_id, fingerprint in [("account-a", first), ("account-stale", stale)]:
        record_allowance(
            path,
            account_id,
            now - timedelta(seconds=40),
            now,
            used=None,
            fingerprint=fingerprint,
            host="ambiguous-test-host",
            seat="ALLOWANCE-TEST/uncertain",
        )
