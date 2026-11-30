# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the migration path refuses an unsafe event counter
"""The declared-migration entry refuses a counter reset and a counterless event table."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from synapse_channel.core.migration_guard import (
    UnsafeMigration,
    migration_violation,
    require_safe_migration,
)
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.sqlite_schema import schema_digest
from synapse_channel.core.store_migration import (
    DeclaredMigration,
    MigrationRefused,
    apply_declared_migration,
)

_RESET = "UPDATE sqlite_sequence SET seq = 0 WHERE name = 'events'"
_EVENTS_WITHOUT = (
    "CREATE TABLE IF NOT EXISTS events ("
    "seq INTEGER PRIMARY KEY, ts REAL NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL)"
)
_EVENTS_WITH = (
    "CREATE TABLE events ("
    "seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
    "kind TEXT NOT NULL, payload TEXT NOT NULL)"
)


def _migration(identity: str, base: str, produced: str, statement: str) -> DeclaredMigration:
    return DeclaredMigration(
        identity=identity,
        base_schema_sha256=base,
        statements=(statement,),
        schema_sha256=produced,
        user_version=1,
    )


def _apply_known(connection: sqlite3.Connection, identity: str, statement: str) -> None:
    """Apply ``statement`` once the produced digest is the one the opener computes."""
    base = schema_digest(connection)
    refused = _migration(identity, base, "0" * 64, statement)
    with pytest.raises(MigrationRefused) as caught:
        apply_declared_migration(connection, refused, attempt=f"{identity}-probe")
    assert caught.value.reason == "produced_schema_differs"
    accepted = _migration(identity, base, caught.value.observed_schema_sha256, statement)
    assert apply_declared_migration(connection, accepted, attempt=f"{identity}-probe") == "applied"


def test_a_sequence_reset_is_refused_on_the_real_hub(tmp_path: Path) -> None:
    """Editing the live hub counter is refused and the counter stays put."""
    store = EventStore(tmp_path / "hub.db")
    try:
        connection = store.storage.connection
        before = connection.execute("SELECT seq FROM sqlite_sequence").fetchall()
        digest_before = schema_digest(connection)
        migration = _migration("reset-counter", digest_before, "0" * 64, _RESET)
        with pytest.raises(UnsafeMigration) as caught:
            apply_declared_migration(connection, migration, attempt="reset-1")
        assert caught.value.reason == "sqlite_sequence"
        assert caught.value.statement == _RESET
        assert connection.execute("SELECT seq FROM sqlite_sequence").fetchall() == before
        assert schema_digest(connection) == digest_before
    finally:
        store.close()


def test_recreating_events_without_the_counter_is_refused(tmp_path: Path) -> None:
    """A declared recreation of the event table without the counter does not run."""
    path = tmp_path / "fresh.db"
    with closing(sqlite3.connect(path)) as connection:
        digest_before = schema_digest(connection)
        migration = _migration("recreate-events", digest_before, "0" * 64, _EVENTS_WITHOUT)
        with pytest.raises(UnsafeMigration) as caught:
            apply_declared_migration(connection, migration, attempt="recreate-1")
        assert caught.value.reason == "events_autoincrement"
        names = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert "events" not in names
        assert schema_digest(connection) == digest_before


def test_a_safe_statement_and_a_counted_event_table_still_apply(tmp_path: Path) -> None:
    """An ordinary table and an event table that keeps the counter both migrate."""
    path = tmp_path / "safe.db"
    with closing(sqlite3.connect(path)) as connection:
        _apply_known(connection, "add-extra", "CREATE TABLE extra_pin (id INTEGER PRIMARY KEY)")
        _apply_known(connection, "add-events", _EVENTS_WITH)
        created = connection.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'events'"
        ).fetchone()
        assert created is not None
        assert "AUTOINCREMENT" in str(created[0]).upper()
        assert migration_violation("SELECT 1") is None
        require_safe_migration(("SELECT 1",))
        require_safe_migration(())
