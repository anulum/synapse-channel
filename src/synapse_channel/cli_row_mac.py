# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — offline row-MAC key-ring management CLI
"""Manage hub event-row MAC key rings: ``synapse row-mac rotate`` and ``status``.

Offline rotation is allowed only when no hub writer holds ``<db>.writer.lock``.
Before touching ``<db>.rowmac.key`` or SQLite, ``rotate`` acquires the hub's
non-blocking exclusive writer lock and verifies an immediate SQLite exclusive
reservation so an idle serving WAL hub can never split-brain against an offline
CLI rotation.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.core.event_row_mac import (
    LEGACY_V1_KID,
    RowMacError,
    RowMacRing,
    load_or_create_row_mac_key,
    load_row_mac_key,
    row_mac_key_path,
)
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.persistence_sqlcipher import connect_event_store
from synapse_channel.core.persistence_store_format import (
    StoreFormatRefused,
    stored_store_format,
)
from synapse_channel.hub_writer_lock import HubWriterLockError, hold_hub_writer_lock


def _resolve_key_path(db_path: Path, explicit: str | None) -> Path:
    return Path(explicit) if explicit else row_mac_key_path(db_path)


def _check_offline_store_format(
    db_path: Path, *, db_key_file: str | None, force_hub_stopped: bool
) -> None:
    """Refuse offline rotation on pre-lock legacy stores unless explicitly overridden."""
    connection, _encrypted = connect_event_store(
        db_path,
        key_file=db_key_file,
        read_only=True,
    )
    try:
        floor = stored_store_format(connection)
    finally:
        connection.close()
    if floor == 0 and not force_hub_stopped:
        raise RowMacError(
            "legacy_store_requires_force_hub_stopped: store predates the hub writer lock; "
            "confirm no hub is running and re-run with --force-hub-stopped"
        )


def _verify_sqlite_exclusive(store: EventStore) -> None:
    """Confirm no external SQLite writer holds the journal before mutating keys."""
    conn = store.storage.connection
    conn.execute("PRAGMA busy_timeout=0")
    try:
        conn.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError as exc:
        raise HubWriterLockError(
            f"SQLite journal {store.path} is busy; stop the hub or use live rotation"
        ) from exc
    conn.execute("ROLLBACK")


def _rotate_locked_store(
    db_path: Path,
    key_path: Path,
    *,
    db_key_file: str | None,
    kid: str | None,
    force_hub_stopped: bool,
) -> dict[str, object]:
    """Perform offline rotation while ``<db>.writer.lock`` is exclusively held."""
    _check_offline_store_format(
        db_path, db_key_file=db_key_file, force_hub_stopped=force_hub_stopped
    )
    store = EventStore(db_path, key_file=db_key_file)
    try:
        _verify_sqlite_exclusive(store)
        current = load_or_create_row_mac_key(
            key_path,
            current_max_seq=store.max_seq(),
            log_has_macs=store.has_row_macs(),
        )
        quarantined = store.enable_row_mac(current)
        if quarantined:
            raise RowMacError(
                f"journal_has_quarantined_rows: {len(quarantined)} event row(s) failed "
                "row authentication; resolve quarantine before rotating"
            )
        result = store.rotate_row_mac(key_path, new_kid=kid)
    finally:
        store.close()
    return {
        "schema": "synapse-row-mac-rotate.v1",
        "db": str(db_path),
        "key_file": str(key_path),
        "old_kid": result.old_kid,
        "new_kid": result.new_kid,
        "cutoff_seq": result.cutoff_seq,
        "audit_seq": result.audit_seq,
        "key_count": len(result.ring.keys),
    }


def _cmd_rotate(args: argparse.Namespace) -> int:
    """Rotate ``<db>.rowmac.key`` offline while holding ``<db>.writer.lock``."""
    db_path = Path(args.db)
    if not db_path.is_file():
        print(f"synapse row-mac rotate: event store not found: {db_path}", file=sys.stderr)
        return 1
    key_path = _resolve_key_path(db_path, args.row_mac_key_file)
    try:
        with hold_hub_writer_lock(db_path, purpose="offline row-MAC rotation"):
            report = _rotate_locked_store(
                db_path,
                key_path,
                db_key_file=args.db_key_file,
                kid=args.kid,
                force_hub_stopped=bool(args.force_hub_stopped),
            )
    except HubWriterLockError as exc:
        print(
            f"synapse row-mac rotate: store_in_use_use_live_rotate: {exc}",
            file=sys.stderr,
        )
        return 1
    except (RowMacError, StoreFormatRefused, ValueError, RuntimeError) as exc:
        print(f"synapse row-mac rotate: {exc}", file=sys.stderr)
        return 1
    if args.as_json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(
            f"rotated row-MAC key {key_path}: {report['old_kid']} -> {report['new_kid']} "
            f"(cutoff_seq={report['cutoff_seq']}, audit_seq={report['audit_seq']})"
        )
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    """Inspect a row-MAC key or ring file without printing secret material."""
    key_path = _resolve_key_path(Path(args.db), args.row_mac_key_file)
    try:
        loaded = load_row_mac_key(key_path)
    except RowMacError as exc:
        print(f"synapse row-mac status: {exc}", file=sys.stderr)
        return 1
    if isinstance(loaded, RowMacRing):
        summary = loaded.summary()
        summary["key_file"] = str(key_path)
    else:
        summary = {
            "schema": "synapse-row-mac-v1",
            "key_file": str(key_path),
            "current_kid": LEGACY_V1_KID,
            "since_seq": loaded.since_seq,
            "key_count": 1,
            "keys": [
                {
                    "kid": LEGACY_V1_KID,
                    "format": "v1",
                    "since_seq": loaded.since_seq,
                    "until_seq": None,
                    "state": "active",
                }
            ],
        }
    if args.as_json:
        print(json.dumps(summary, indent=2, sort_keys=True))
    else:
        print(
            f"row-MAC {summary['schema']} ({key_path}): current_kid={summary['current_kid']}, "
            f"since_seq={summary['since_seq']}, keys={summary['key_count']}"
        )
    return 0


def add_parsers(subparsers: _SubParsers) -> None:
    """Register the ``row-mac`` governance subparser group."""
    group = subparsers.add_parser(
        "row-mac",
        help="Rotate or inspect hub event-row MAC key rings (offline-safe).",
    )
    nested = group.add_subparsers(dest="row_mac_command", required=True)

    rotate = nested.add_parser(
        "rotate",
        help="Atomically rotate <db>.rowmac.key offline when no hub is running.",
    )
    rotate.add_argument("--db", required=True, help="Path to the hub SQLite event store.")
    rotate.add_argument(
        "--row-mac-key-file",
        default=None,
        help="Optional explicit row-MAC key file path (defaults to <db>.rowmac.key).",
    )
    rotate.add_argument(
        "--db-key-file",
        default=None,
        help="Optional SQLCipher at-rest key file for an encrypted event store.",
    )
    rotate.add_argument(
        "--kid",
        default=None,
        help="Optional explicit key identifier (^[A-Za-z0-9._-]{1,64}$).",
    )
    rotate.add_argument(
        "--force-hub-stopped",
        action="store_true",
        help="Allow offline rotation on a legacy store predating hub writer-lock metadata.",
    )
    rotate.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    rotate.set_defaults(func=_cmd_rotate)

    status = nested.add_parser(
        "status",
        help="Inspect non-secret metadata for a row-MAC key or key-ring file.",
    )
    status.add_argument("--db", required=True, help="Path to the hub SQLite event store.")
    status.add_argument(
        "--row-mac-key-file",
        default=None,
        help="Optional explicit row-MAC key file path (defaults to <db>.rowmac.key).",
    )
    status.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    status.set_defaults(func=_cmd_status)
