# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — SQLite event store open diagnostics
"""Exercise the shared event store opener with actual SQLite results."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from synapse_channel.core.errors import error_code
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.persistence_sqlcipher import EventStoreBusyError, connect_event_store


@pytest.mark.parametrize("read_only", [False, True])
def test_competing_transaction_has_a_stable_code_and_can_be_retried(
    tmp_path: Path, read_only: bool
) -> None:
    """Readers and writers identify contention and recover the original journal."""
    db = tmp_path / "store.db"
    with EventStore(db) as store:
        store.append("chat", {"text": "kept"})
    with closing(sqlite3.connect(db)) as owner:
        assert owner.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
        owner.execute("BEGIN EXCLUSIVE")
        with pytest.raises(EventStoreBusyError) as failure:
            connect_event_store(db, read_only=read_only)
        assert error_code(failure.value) == "event_store_busy"
        cause = failure.value.__cause__
        assert isinstance(cause, sqlite3.OperationalError)
        assert cause.sqlite_errorcode == sqlite3.SQLITE_BUSY
        owner.rollback()

    connection, encrypted = connect_event_store(db, read_only=read_only)
    with closing(connection):
        assert not encrypted
        assert connection.execute("SELECT count(*) FROM events").fetchone() == (1,)


def test_missing_parent_preserves_the_sqlite_open_error(tmp_path: Path) -> None:
    """A path SQLite cannot open retains its native exception and result code."""
    db = tmp_path / "missing" / "store.db"
    with pytest.raises(sqlite3.OperationalError) as failure:
        connect_event_store(db)
    assert failure.value.sqlite_errorcode == sqlite3.SQLITE_CANTOPEN
    assert not db.exists()


def test_shared_cache_schema_lock_keeps_its_extended_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SQLite's shared-cache lock maps to the same retry code as a file lock."""
    db = tmp_path / "shared.db"
    EventStore(db).close()
    connect = sqlite3.connect
    with closing(connect(f"{db.as_uri()}?cache=shared", uri=True)) as owner:
        owner.execute("BEGIN EXCLUSIVE")

        def open_shared_reader(
            target: str, *, uri: bool, check_same_thread: bool
        ) -> sqlite3.Connection:
            """Select SQLite's shared cache on the ordinary read-only URI."""
            assert uri and "mode=ro" in target
            return connect(f"{target}&cache=shared", uri=True, check_same_thread=check_same_thread)

        monkeypatch.setattr(sqlite3, "connect", open_shared_reader)
        with pytest.raises(EventStoreBusyError) as failure:
            connect_event_store(db, read_only=True)
        cause = failure.value.__cause__
        assert isinstance(cause, sqlite3.OperationalError)
        assert cause.sqlite_errorcode == sqlite3.SQLITE_LOCKED_SHAREDCACHE
        assert error_code(failure.value) == "event_store_busy"
