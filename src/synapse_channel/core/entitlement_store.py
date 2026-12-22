# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — owner-local entitlement event storage
"""Persist private entitlement facts outside the shared hub event stream.

The store keeps immutable, uniquely identified records. A correction is another
record that names the earlier record; callers project only the latest valid
revision. No record is sent to a hub or replicated by this module.
"""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from typing import Final, cast

from synapse_channel.core.entitlements import EntitlementError, active_events, validate_event
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.protocol import loads_document
from synapse_channel.core.secure_path import (
    SecurePathError,
    apply_owner_only_dir,
    apply_owner_only_file,
    assert_owner_only_dir_path,
    assert_owner_only_file_path,
)

SCHEMA_VERSION: Final = 1
"""SQLite schema version accepted by this implementation."""


def default_entitlement_store() -> Path:
    """Return an owner-local ledger path outside the shared coordination home."""
    state = os.environ.get("XDG_STATE_HOME", "")
    root = Path(state) if state and Path(state).is_absolute() else Path.home() / ".local" / "state"
    return root / "synapse-channel" / "entitlements" / "ledger.sqlite3"


_CREATE_EVENTS = """CREATE TABLE events (
    event_id TEXT PRIMARY KEY,
    recorded_at TEXT NOT NULL,
    payload TEXT NOT NULL
)"""


class EntitlementStoreError(SynapseError, ValueError):
    """Raised when private ledger storage is invalid or unavailable."""

    code = "entitlement_store"


def _prepare_directory(path: Path) -> None:
    """Create or validate the private directory holding one ledger file."""
    parent = path.parent
    if not parent.exists():
        try:
            parent.mkdir(mode=0o700, parents=True)
        except OSError as exc:
            raise EntitlementStoreError("cannot create private entitlement home") from exc
    try:
        assert_owner_only_dir_path(parent, purpose="entitlement home")
    except SecurePathError as exc:
        raise EntitlementStoreError(str(exc)) from exc
    if path.is_symlink():
        raise EntitlementStoreError("entitlement directory must not be a symlink")
    if not path.exists():
        try:
            path.mkdir(mode=0o700)
            apply_owner_only_dir(path)
        except OSError as exc:
            raise EntitlementStoreError("cannot create private entitlement directory") from exc
    try:
        assert_owner_only_dir_path(path, purpose="entitlement directory")
    except SecurePathError as exc:
        raise EntitlementStoreError(str(exc)) from exc


def _validate_open_path(path: Path, *, read_only: bool) -> bool:
    """Check ownership while permitting directory creation only on the write path."""
    if read_only:
        try:
            assert_owner_only_dir_path(path.parent.parent, purpose="entitlement home")
            assert_owner_only_dir_path(path.parent, purpose="entitlement directory")
        except SecurePathError as exc:
            raise EntitlementStoreError(str(exc)) from exc
    else:
        _prepare_directory(path.parent)
    if path.is_symlink():
        raise EntitlementStoreError("entitlement store must not be a symlink")
    existed = path.exists()
    if existed or read_only:
        try:
            assert_owner_only_file_path(path, purpose="entitlement store")
        except SecurePathError as exc:
            raise EntitlementStoreError(str(exc)) from exc
    return existed


def open_entitlement_store(path: Path, *, read_only: bool = False) -> sqlite3.Connection:
    """Open a version-checked SQLite file inside an owner-only directory."""
    existed = _validate_open_path(path, read_only=read_only)
    connection: sqlite3.Connection | None = None
    try:
        database = path.absolute().as_uri() + "?mode=ro" if read_only else path
        connection = sqlite3.connect(database, timeout=5.0, uri=read_only)
        if not existed:
            apply_owner_only_file(path)
        connection.execute("PRAGMA foreign_keys=ON")
        version = int(connection.execute("PRAGMA user_version").fetchone()[0])
        if version == 0:
            tables = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
            if existed or tables:
                raise EntitlementStoreError("unversioned entitlement store refused")
            connection.execute(_CREATE_EVENTS)
            connection.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
            connection.commit()
        elif version != SCHEMA_VERSION:
            raise EntitlementStoreError(
                f"unsupported entitlement store version {version}; expected {SCHEMA_VERSION}"
            )
        if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise EntitlementStoreError("entitlement store integrity check failed")
        return connection
    except (sqlite3.DatabaseError, OSError, EntitlementStoreError) as exc:
        if connection is not None:
            connection.close()
        if isinstance(exc, EntitlementStoreError):
            raise
        raise EntitlementStoreError("cannot open entitlement store") from exc


def entitlement_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate JSON names at every level of a ledger or task document.

    Parameters
    ----------
    pairs : list[tuple[str, object]]
        Decoded JSON names and values in input order.

    Returns
    -------
    dict[str, object]
        One object with its original fields.

    Raises
    ------
    EntitlementError
        If two names decode to the same string.
    """
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise EntitlementError("duplicate JSON field in entitlement input")
    return fields


def read_event_rows(connection: sqlite3.Connection) -> tuple[dict[str, object], ...]:
    """Read the caller's snapshot and check identity before any projection.

    Parameters
    ----------
    connection : sqlite3.Connection
        Existing private ledger connection, possibly inside a write transaction.

    Returns
    -------
    tuple[dict[str, object], ...]
        Events in insertion order. Domain and correction checks remain with the caller.

    Raises
    ------
    EntitlementStoreError
        If a row is ambiguous or disagrees with its stored event.
    sqlite3.DatabaseError
        If SQLite cannot read the rows.
    """
    events: list[dict[str, object]] = []
    rows = connection.execute("SELECT event_id, recorded_at, payload FROM events ORDER BY rowid")
    for event_id, recorded_at, payload in rows:
        if not isinstance(payload, str):
            raise EntitlementStoreError("entitlement record must be JSON text")
        try:
            event = loads_document(payload, object_pairs_hook=entitlement_object)
        except ValueError as exc:
            raise EntitlementStoreError("entitlement records are corrupt") from exc
        if not isinstance(event, dict):
            raise EntitlementStoreError("entitlement record must be a JSON object")
        if (
            not isinstance(event_id, str)
            or event.get("event_id") != event_id
            or event.get("recorded_at") != recorded_at
        ):
            raise EntitlementStoreError(
                "stored entitlement event is invalid: row metadata mismatch"
            )
        events.append(cast("dict[str, object]", event))
    return tuple(events)


def append_event(path: Path, event: Mapping[str, object]) -> bool:
    """Append one immutable record, returning false for an exact replay.

    Parameters
    ----------
    path : Path
        Owner-local SQLite ledger path under its private directory.
    event : Mapping[str, object]
        Validated domain event with ``event_id`` and ``recorded_at`` fields.

    Returns
    -------
    bool
        True when inserted; false for a byte-equivalent duplicate id.

    Raises
    ------
    EntitlementStoreError
        When the store fails validation or an id is reused for different data.
    """
    try:
        validated = validate_event(event)
    except EntitlementError as exc:
        raise EntitlementStoreError(str(exc)) from exc
    try:
        payload = json.dumps(validated, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise EntitlementStoreError("event is not finite JSON") from exc
    # Use the exact JSON values for both indexing and replay. A string
    # enum can display a name different from its serialized value.
    snapshot: dict[str, object] = loads_document(payload)
    event_id = snapshot["event_id"]
    recorded_at = snapshot["recorded_at"]
    with closing(open_entitlement_store(path)) as connection, connection:
        try:
            connection.execute("BEGIN IMMEDIATE")
            prior = read_event_rows(connection)
            try:
                active_events(prior)
            except (EntitlementError, TypeError, AttributeError, KeyError) as exc:
                raise EntitlementStoreError(f"stored entitlement event is invalid: {exc}") from exc
            existing = connection.execute(
                "SELECT payload FROM events WHERE event_id=?", (event_id,)
            ).fetchone()
            if existing is not None:
                if existing[0] == payload:
                    return False
                raise EntitlementStoreError("event id already exists with different content")
            try:
                active_events([*prior, snapshot])
            except (EntitlementError, TypeError, AttributeError, KeyError) as exc:
                raise EntitlementStoreError(f"event conflicts with ledger: {exc}") from exc
            connection.execute(
                "INSERT INTO events (event_id, recorded_at, payload) VALUES (?, ?, ?)",
                (event_id, recorded_at, payload),
            )
            connection.commit()
        except sqlite3.DatabaseError as exc:
            raise EntitlementStoreError("cannot append entitlement event") from exc
    return True


def read_events(path: Path) -> tuple[dict[str, object], ...]:
    """Return immutable records in insertion order after integrity checks.

    The read-only connection checks each JSON event against its row ID
    and original timestamp. Validate each domain event before projecting it. Private
    fields must never be returned to an unauthorised MCP caller.
    """
    if path.is_symlink():
        raise EntitlementStoreError("entitlement store must not be a symlink")
    if not path.exists():
        return ()
    with closing(open_entitlement_store(path, read_only=True)) as connection:
        try:
            return read_event_rows(connection)
        except sqlite3.DatabaseError as exc:
            raise EntitlementStoreError("entitlement records are corrupt") from exc
