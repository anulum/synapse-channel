# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests that SQLite opens private databases without opening them to others
"""A database and its side files are closed to other accounts, whatever the opening ends in.

Each test uses a folder whose new files other accounts may read, on Windows through the
access list that its files take over. A store of an earlier release may be open to them
as well, and SQLite gives its side files the same access.
"""

from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest

from _platform_caps import create_link_or_skip, requires_windows
from file_watch_support import watched
from native_access_support import expose, no_new_files, shared_folder
from synapse_channel.core.aead_envelope_counter import SqliteAeadUsageCounter
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.persistence_receipt_view import read_delivery_receipt
from synapse_channel.core.persistence_sqlcipher import (
    SqlCipherKeyError,
    connect_event_store,
    connect_sqlcipher,
)
from synapse_channel.core.persistence_store_format import STORE_FORMAT, StoreFormatRefused
from synapse_channel.core.private_database import (
    closing_new_side_files,
    database_uri,
    private_database_uri,
)
from synapse_channel.core.record_keeping_source import iter_record_source
from synapse_channel.core.secure_path import (
    SecurePathNotClosedError,
    assert_owner_only_file_path,
)


@pytest.fixture
def shared(tmp_path: Path) -> Path:
    """Return a folder whose content other accounts may read."""
    return shared_folder(tmp_path / "shared")


def _open_to_others(database: Path) -> Path:
    """Give others access to a closed store, as an earlier release left it."""
    expose(database, 0o644)
    return database


def _store(folder: Path) -> Path:
    """Return a store with one event that others may read, without side files."""
    with EventStore(folder / "hub.db") as store:
        store.append("chat", {"payload": "private"})
    return _open_to_others(folder / "hub.db")


def _newer(folder: Path) -> Path:
    """Return such a store that needs a release of the future."""
    database = _store(folder)
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            f"UPDATE store_format SET floor = {STORE_FORMAT + 1}, floor_release = '9.0.0'"
        )
        connection.execute(f"PRAGMA user_version = {STORE_FORMAT + 1}")
        connection.commit()
    return database


def _side_files(database: Path) -> list[Path]:
    """Return the side files that are there, each of them closed to others."""
    found = [file for file in database.parent.iterdir() if file != database]
    for file in found:
        assert_owner_only_file_path(file, purpose=file.name)
    return found


@pytest.mark.parametrize("name", ["plain.db", "a b#c?d%41&e=ü.db", "mode=ro.db"])
def test_the_address_names_exactly_the_file(shared: Path, name: str) -> None:
    """Characters that mean something in an address stay part of the name."""
    if os.name == "nt":
        name = name.replace("?", "_")
    with closing(sqlite3.connect(private_database_uri(shared / name), uri=True)) as connection:
        connection.execute("CREATE TABLE kept (value TEXT)")
        connection.commit()

    assert [file.name for file in shared.iterdir()] == [name]
    assert_owner_only_file_path(shared / name, purpose="a new database")
    with closing(sqlite3.connect(database_uri(shared / name, mode="ro"), uri=True)) as reader:
        assert reader.execute("SELECT count(*) FROM kept").fetchone() == (0,)
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            reader.execute("DROP TABLE kept")


def test_sqlite_makes_no_database_itself(shared: Path) -> None:
    """A file that disappears before the opening is reported, not made open to others."""
    address = private_database_uri(shared / "gone.db")
    (shared / "gone.db").unlink()

    with pytest.raises(sqlite3.OperationalError, match="unable to open database file"):
        sqlite3.connect(address, uri=True)
    with pytest.raises(sqlite3.OperationalError, match="unable to open database file"):
        connect_event_store(shared / "absent" / "hub.db")

    assert list(shared.iterdir()) == []


def test_a_link_to_an_absent_database_gets_a_closed_one(shared: Path) -> None:
    """The file is made where the link points, before SQLite follows it."""
    link = shared / "hub.db"
    create_link_or_skip(link, shared / "real.db")
    with EventStore(link) as store:
        store.append("chat", {"payload": "private"})
        for file in (path for path in shared.iterdir() if path != link):
            assert_owner_only_file_path(file, purpose=file.name)

    assert sorted(file.name for file in shared.iterdir()) == ["hub.db", "real.db"]


@pytest.mark.parametrize("read_only", [False, True])
def test_a_refused_format_leaves_no_open_side_file(shared: Path, read_only: bool) -> None:
    """The refusal comes after the first reading, which has made the side files."""
    database = _newer(shared)

    with pytest.raises(StoreFormatRefused):
        connect_event_store(database, read_only=read_only)

    _side_files(database)


@pytest.mark.parametrize("read_only", [False, True])
def test_a_refused_key_leaves_no_open_side_file(shared: Path, read_only: bool) -> None:
    """Neither a wrong key nor a missing one leaves anything that others may read."""
    pytest.importorskip("sqlcipher3")
    key, database = os.urandom(32), shared / "hub.db"
    with EventStore(database, key=key) as store:
        store.append("chat", {"payload": "private"})
    _open_to_others(database)

    with pytest.raises(SqlCipherKeyError):
        connect_event_store(database, key=os.urandom(32), read_only=read_only)
    with pytest.raises(SqlCipherKeyError):
        connect_event_store(database, read_only=read_only)

    _side_files(database)
    with closing(connect_sqlcipher(database, key, read_only=read_only)) as connection:
        assert connection.execute("SELECT count(*) FROM events").fetchone() == (1,)
        assert len(_side_files(database)) == 2


def _receipt(database: Path) -> None:
    assert read_delivery_receipt(database, 1) is None


def _records(database: Path) -> None:
    assert len(list(iter_record_source(database))) == 1


@pytest.mark.parametrize("read", [_receipt, _records])
def test_a_reader_leaves_no_open_side_file(shared: Path, read: Callable[[Path], None]) -> None:
    """A command that only reads makes the side files as well."""
    database = _store(shared)

    read(database)

    _side_files(database)


def test_side_files_are_closed_while_they_are_used(shared: Path) -> None:
    """They are closed inside the block already where the store itself is closed."""
    with EventStore(shared / "hub.db") as store:
        store.append("chat", {"payload": "private"})
    with closing_new_side_files(shared / "hub.db"):
        connection = sqlite3.connect(database_uri(shared / "hub.db", mode="ro"), uri=True)
        with closing(connection):
            assert connection.execute("SELECT count(*) FROM events").fetchone() == (1,)
            assert len(_side_files(shared / "hub.db")) == 2


def test_a_store_without_a_write_ahead_log_gets_no_side_file(shared: Path) -> None:
    """What the block did not use does not stay behind, also after an error."""
    database = _store(shared)
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)

    with closing(connect_event_store(database, read_only=True)[0]):
        assert _side_files(database) == []
    with pytest.raises(ZeroDivisionError), closing_new_side_files(database, keep=True):
        raise ZeroDivisionError

    assert _side_files(database) == []


def test_a_folder_that_takes_no_new_file_still_shows_its_store(shared: Path) -> None:
    """A store without a write-ahead log needs no side file to be read."""
    database = _store(shared)
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)

    with no_new_files(shared):
        with pytest.raises(PermissionError):
            (shared / "new").touch()
        _records(database)

    assert _side_files(database) == []


def _open_store(database: Path) -> None:
    connect_event_store(database, read_only=True)[0].close()


def _open_counter(database: Path) -> None:
    SqliteAeadUsageCounter(database).close()


@requires_windows
@pytest.mark.parametrize("kind", ["wal", "shm"])
@pytest.mark.parametrize("open_again", [_open_store, _open_counter])
def test_a_side_file_that_somebody_named_twice_ends_the_opening(
    shared: Path, open_again: Callable[[Path], None], kind: str
) -> None:
    """Windows gives a side file no access of its own, so Synapse makes it before SQLite.

    A refusal of the second one takes the first one away too, and closes the connection:
    Windows removes no database that is open.
    """
    database, second = _store(shared), shared / "second"
    _open_counter(database)
    side = shared / f"hub.db-{kind}"

    def link(_event: str, _args: tuple[object, ...]) -> None:
        if side.exists() and not second.exists():
            os.link(side, second)

    with watched(link), pytest.raises(SecurePathNotClosedError) as refused:
        open_again(database)

    assert not refused.value.unsupported
    assert sorted(file.name for file in shared.iterdir()) == ["hub.db", "second"]
    assert second.read_bytes() == b""
    database.unlink()


@requires_windows
def test_a_volume_says_whether_it_keeps_access_lists(shared: Path) -> None:
    """The disk of the tests keeps them; the volume of the pipes, like FAT, does not."""
    from synapse_channel.core.secure_path_windows import windows_volume_keeps_access_lists

    reader, writer = os.pipe()
    try:
        assert not windows_volume_keeps_access_lists(writer)
    finally:
        os.close(reader)
        os.close(writer)
    with (shared / "file").open("wb") as file:
        assert windows_volume_keeps_access_lists(file.fileno())


def test_the_side_files_of_a_running_hub_are_left_to_it(shared: Path) -> None:
    """Their content and access stay as the hub that has them open left them.

    Setting even the same mode again moves the time of the last change of a file on POSIX.
    """
    with EventStore(shared / "hub.db") as store:
        store.append("chat", {"payload": "private"})
        wal = shared / "hub.db-wal"
        before = (wal.read_bytes(), wal.stat().st_ino, wal.stat().st_ctime_ns)
        assert before[0]

        _records(shared / "hub.db")

        assert (wal.read_bytes(), wal.stat().st_ino, wal.stat().st_ctime_ns) == before
        assert len(_side_files(shared / "hub.db")) == 2
