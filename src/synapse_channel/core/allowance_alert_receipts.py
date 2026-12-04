# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — private alert attempt receipts
"""Record alert attempts separately from the read-only allowance ledger."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, cast

from synapse_channel.core.allowance_alerts import AllowanceAlertError
from synapse_channel.core.secure_path import (
    SecurePathError,
    assert_owner_only_dir_path,
    assert_owner_only_file_path,
    create_owner_only_file,
)

AlertStatus = Literal["attempting", "delivered", "queued", "unconfirmed"]
_END_STATES = frozenset({"delivered", "queued", "unconfirmed"})
_TABLE = """CREATE TABLE allowance_alert_receipts (
    message_id TEXT PRIMARY KEY,
    status TEXT NOT NULL CHECK(status IN ('attempting', 'delivered', 'queued', 'unconfirmed')),
    message_seq INTEGER
)"""


@dataclass(frozen=True)
class AlertReceipt:
    """One local attempt and the hub sequence when available."""

    status: AlertStatus
    message_seq: int | None = None


def default_alert_receipts() -> Path:
    """Resolve the separate user-local state used to suppress duplicate sends."""
    state = os.environ.get("XDG_STATE_HOME", "")
    root = Path(state) if state and Path(state).is_absolute() else Path.home() / ".local" / "state"
    return root / "synapse-channel" / "allowance-alerts" / "receipts.sqlite3"


def _initialize(connection: sqlite3.Connection) -> None:
    """Create the receipt layout or recognise its existing version and table."""
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            name
            for (name,) in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        if version == 0 and not tables:
            connection.execute(_TABLE)
            connection.execute("PRAGMA user_version=1")
        elif version != 1 or tables != {"allowance_alert_receipts"}:
            raise AllowanceAlertError("path does not contain an allowance alert receipt store")


def open_alert_receipts(path: Path, *, allowance_store: Path) -> sqlite3.Connection:
    """Open an owner-only receipt database distinct from the allowance archive."""
    if path.resolve() == allowance_store.resolve():
        raise AllowanceAlertError(
            "alert receipts require a separate file from the allowance ledger"
        )
    connection = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        assert_owner_only_dir_path(path.parent, purpose="allowance alert receipts")
        create_owner_only_file(path)
        assert_owner_only_file_path(
            path, purpose="allowance alert receipts", require_single_link=True
        )
        connection = sqlite3.connect(path.absolute().as_uri() + "?mode=rw", timeout=5.0, uri=True)
        _initialize(connection)
        return connection
    except (sqlite3.DatabaseError, OSError, SecurePathError, AllowanceAlertError) as exc:
        if connection is not None:
            connection.close()
        if isinstance(exc, AllowanceAlertError):
            raise
        raise AllowanceAlertError("cannot open private allowance alert receipts") from exc


def previous_alert_receipt(connection: sqlite3.Connection, message_id: str) -> AlertReceipt | None:
    """Read the last outcome of an exact recipient's logical notice."""
    row = connection.execute(
        "SELECT status, message_seq FROM allowance_alert_receipts WHERE message_id = ?",
        (message_id,),
    ).fetchone()
    if row is None:
        return None
    if row[0] not in _END_STATES | {"attempting"}:
        raise AllowanceAlertError("invalid recorded allowance alert status")
    return AlertReceipt(cast(AlertStatus, row[0]), row[1])


def begin_alert_attempt(connection: sqlite3.Connection, message_id: str) -> bool:
    """Persist an attempt before any send, atomically excluding concurrent duplicates."""
    with connection:
        return (
            connection.execute(
                "INSERT OR IGNORE INTO allowance_alert_receipts (message_id, status) VALUES (?, ?)",
                (message_id, "attempting"),
            ).rowcount
            == 1
        )


def finish_alert_attempt(
    connection: sqlite3.Connection, message_id: str, receipt: AlertReceipt
) -> None:
    """Set an attempted delivery's explicit outcome."""
    if receipt.status not in _END_STATES:
        raise AllowanceAlertError("invalid allowance alert outcome")
    with connection:
        result = connection.execute(
            "UPDATE allowance_alert_receipts SET status = ?, message_seq = ? "
            "WHERE message_id = ? AND status = 'attempting'",
            (receipt.status, receipt.message_seq, message_id),
        )
        if result.rowcount != 1:
            raise AllowanceAlertError("allowance alert attempt is missing")
