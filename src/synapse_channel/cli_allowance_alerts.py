# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — plan and deliver owner-local allowance alerts
"""Expose the one-shot allowance notification command."""

from __future__ import annotations

import argparse
import asyncio
import json
import sqlite3
import sys
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from websockets.exceptions import InvalidURI
from websockets.uri import parse_uri

from synapse_channel.allowance_alert_delivery import (
    DirectedAllowanceAlert,
    deliver_allowance_alerts,
)
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.client.agent import default_hub_uri
from synapse_channel.core.allowance_alert_receipts import (
    default_alert_receipts,
    open_alert_receipts,
)
from synapse_channel.core.allowance_alerts import (
    AllowanceAlertConfig,
    AllowanceAlertError,
    parse_allowance_alert_config,
    plan_allowance_notices,
)
from synapse_channel.core.allowance_ledger import allowance_report
from synapse_channel.core.entitlement_store import EntitlementStoreError, default_entitlement_store
from synapse_channel.core.protocol import loads_document
from synapse_channel.core.secure_path import SecurePathError, read_owner_only_file_bytes


def _unique_keys(items: list[tuple[str, object]]) -> dict[str, object]:
    config = dict(items)
    if len(config) != len(items):
        raise AllowanceAlertError("allowance alert configuration contains a repeated key")
    return config


def _config(path: str) -> AllowanceAlertConfig:
    raw = read_owner_only_file_bytes(path, purpose="allowance alert config", max_bytes=65_536)
    try:
        value = loads_document(raw.decode("utf-8-sig"), object_pairs_hook=_unique_keys)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise AllowanceAlertError("allowance alert config must be a UTF-8 JSON object") from exc
    return parse_allowance_alert_config(value)


def _notify(args: argparse.Namespace) -> int:
    """Preview or dispatch current alerts through the private ledger boundary."""
    try:
        config = _config(args.file)
        store = Path(args.store).expanduser() if args.store else default_entitlement_store()
        now = datetime.now(UTC)
        notices = plan_allowance_notices(allowance_report(store, as_of=now), config, now=now)
        alerts = tuple(
            DirectedAllowanceAlert(recipient, notice)
            for notice in notices
            for recipient in config.recipients
        )
        records, code = _dispatch(args, store, config, alerts)
    except (AllowanceAlertError, EntitlementStoreError, SecurePathError) as exc:
        print(f"entitlements: {exc}", file=sys.stderr)
        return 2
    except (OSError, sqlite3.DatabaseError):
        print("entitlements: cannot complete allowance alert delivery", file=sys.stderr)
        return 2
    print(json.dumps({"schema": "synapse.allowance-alerts.v1", "alerts": records}, indent=2))
    return code


def _dispatch(
    args: argparse.Namespace,
    store: Path,
    config: AllowanceAlertConfig,
    alerts: tuple[DirectedAllowanceAlert, ...],
) -> tuple[list[dict[str, object]], int]:
    if not args.send or not alerts:
        return [alert.document() for alert in alerts], 0
    try:
        parse_uri(args.uri)
    except (InvalidURI, ValueError) as exc:
        raise AllowanceAlertError("invalid Synapse hub URI") from exc
    path = Path(args.receipts).expanduser() if args.receipts else default_alert_receipts()
    with closing(open_alert_receipts(path, allowance_store=store)) as connection:
        outcomes = asyncio.run(
            deliver_allowance_alerts(connection, alerts, config, uri=args.uri, token=args.token)
        )
    records = []
    for alert in alerts:
        receipt = outcomes.get(alert.message_id)
        record = alert.document(receipt)
        if receipt is None:
            record["status"] = "not_sent"
        records.append(record)
    return records, 0 if all(row["status"] in {"delivered", "queued"} for row in records) else 3


def add_allowance_alert_command(
    commands: _SubParsers,
) -> None:
    """Register preview and exact-directed delivery with the entitlement CLI."""
    command = commands.add_parser(
        "notify-allowances", help="Preview or send private allowance reset and lapse alerts."
    )
    command.add_argument("--file", required=True, help="Owner-only JSON alert configuration.")
    command.add_argument("--store", help="Owner-local SQLite allowance ledger.")
    command.add_argument("--receipts", help="Separate owner-local SQLite alert receipts.")
    command.add_argument("--uri", default=default_hub_uri(), help="Synapse hub URI.")
    command.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    command.add_argument(
        "--token-file", default=None, help="Read the hub token from this owner-only file."
    )
    command.add_argument(
        "--send", action="store_true", help="Send to the configured exact recipients."
    )
    command.set_defaults(func=_notify)
