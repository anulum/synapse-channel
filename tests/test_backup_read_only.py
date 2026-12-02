# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — a backup never writes the log it copies
"""A backup reads its source only, so an older release can still open it."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path

import pytest

from synapse_channel.cli import main
from synapse_channel.core import backup_manifest
from synapse_channel.core.backup_manifest import create_backup, verify_backup
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.persistence_sqlcipher import ReadOnlyOpenRefused
from synapse_channel.core.persistence_store_format import STORE_FORMAT, StoreFormatRefused


def _floor_one_store(database: Path) -> None:
    """Leave a store as a floor-1 release wrote it: format 1, no instance, older writer."""
    EventStore(database).close()
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            "UPDATE store_format SET floor = 1, floor_release = '0.99.69', "
            "last_writer_release = '0.99.69', journal_instance = NULL WHERE id = 1"
        )
        connection.execute("PRAGMA user_version = 1")
        connection.commit()
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def _state(database: Path) -> tuple[str, int, tuple[object, ...]]:
    """Return the source file's digest, its format floor and its format record."""
    digest = hashlib.sha256(database.read_bytes()).hexdigest()
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as connection:
        floor = int(connection.execute("PRAGMA user_version").fetchone()[0])
        record = connection.execute(
            "SELECT floor, last_writer_release, journal_instance FROM store_format"
        ).fetchone()
    return digest, floor, tuple(record)


def test_a_floor_one_source_keeps_every_byte_and_its_copy_stays_floor_one(tmp_path: Path) -> None:
    """The copy is of the store as it was; the source is not raised to the current floor."""
    database = tmp_path / "hub.db"
    _floor_one_store(database)
    before = _state(database)
    destination = tmp_path / "backup"

    assert main(["backup", "create", "--db", str(database), "--dest", str(destination)]) == 0

    assert _state(database) == before
    assert before[1:] == (1, (1, "0.99.69", None))
    _digest, copied_floor, copied_record = _state(destination / "hub.sqlite3")
    assert (copied_floor, copied_record) == (1, (1, "0.99.69", None))
    document = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    assert (document["head_seq"], document["journal_instance"]) == (0, "")
    verify_backup(destination / "manifest.json")


def test_the_manifest_head_and_instance_are_read_from_the_copy(tmp_path: Path) -> None:
    """The recorded head sequence and journal instance describe the copied bytes."""
    database = tmp_path / "hub.db"
    store = EventStore(database)
    try:
        instance = store.journal_instance()
    finally:
        store.close()
    assert instance is not None

    manifest = create_backup(database, tmp_path / "backup")

    document = json.loads(manifest.read_text(encoding="utf-8"))
    assert document["journal_instance"] == instance.instance
    with closing(sqlite3.connect(tmp_path / "backup" / "hub.sqlite3")) as copy:
        head = int(copy.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()[0])
    assert document["head_seq"] == head


def test_a_missing_source_is_refused_and_not_created(tmp_path: Path) -> None:
    """Backing up a path with no store fails without creating an empty one there."""
    database = tmp_path / "absent.db"
    destination = tmp_path / "backup"

    with pytest.raises(ReadOnlyOpenRefused):
        create_backup(database, destination)
    assert main(["backup", "create", "--db", str(database), "--dest", str(destination)]) == 1

    assert not database.exists()
    assert not destination.exists()


def test_a_database_that_is_not_an_event_store_is_refused_unchanged(tmp_path: Path) -> None:
    """A foreign SQLite file is neither copied nor altered."""
    database = tmp_path / "other.db"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("CREATE TABLE notes (body TEXT)")
        connection.commit()
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    destination = tmp_path / "backup"

    with pytest.raises(sqlite3.OperationalError, match="events"):
        create_backup(database, destination)

    assert hashlib.sha256(database.read_bytes()).hexdigest() == before
    assert not destination.exists()


def _backed_up(tmp_path: Path) -> tuple[Path, bytes]:
    """Write one good backup of a real store and return its directory and copied bytes."""
    database = tmp_path / "hub.db"
    store = EventStore(database)
    try:
        store.append(EventKind.CLAIM, {"task_id": "t1", "owner": "alice"}, ts=1.0)
    finally:
        store.close()
    destination = tmp_path / "backup"
    create_backup(database, destination)
    return destination, (destination / "hub.sqlite3").read_bytes()


def _listing(directory: Path) -> list[str]:
    """Return the names in ``directory``."""
    return sorted(entry.name for entry in directory.iterdir())


def test_a_backup_leaves_only_the_copy_and_its_manifest(tmp_path: Path) -> None:
    """Reading the copy's head leaves no ``-wal`` or ``-shm`` file beside the copy."""
    destination, _copied = _backed_up(tmp_path)

    assert _listing(destination) == ["hub.sqlite3", "manifest.json"]
    verify_backup(destination / "manifest.json")


def test_the_copy_and_its_manifest_are_owner_only_under_a_permissive_umask(
    tmp_path: Path,
) -> None:
    """The copy is owner-only even where new files would otherwise be world-readable.

    The expected mode is what ``chmod 0o600`` gives on this platform, read from a
    reference file, so the comparison means the same on every platform.
    """
    previous = os.umask(0o022)
    try:
        destination, _copied = _backed_up(tmp_path)
        reference = tmp_path / "reference"
        reference.write_bytes(b"")
        os.chmod(reference, 0o600)
    finally:
        os.umask(previous)

    owner_only = stat.S_IMODE(reference.stat().st_mode)
    modes = {entry.name: stat.S_IMODE(entry.stat().st_mode) for entry in destination.iterdir()}
    assert modes == {"hub.sqlite3": owner_only, "manifest.json": owner_only}


def test_a_foreign_events_table_keeps_the_earlier_backup(tmp_path: Path) -> None:
    """A database whose ``events`` table lacks ``seq`` is refused before the old copy is touched."""
    destination, copied = _backed_up(tmp_path)
    foreign = tmp_path / "foreign.db"
    with closing(sqlite3.connect(foreign)) as connection:
        connection.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, title TEXT)")
        connection.commit()

    with pytest.raises(sqlite3.OperationalError, match="seq"):
        create_backup(foreign, destination)

    assert (destination / "hub.sqlite3").read_bytes() == copied
    verify_backup(destination / "manifest.json")


def test_a_copy_that_fails_keeps_the_earlier_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure while the new copy is written leaves the old copy and no partial file."""
    destination, copied = _backed_up(tmp_path)
    checked = backup_manifest._store_head
    calls: list[int] = []

    def fail_on_the_copy(connection: object) -> tuple[int, str]:
        calls.append(1)
        if len(calls) == 2:
            raise sqlite3.OperationalError("disk I/O error")
        return checked(connection)

    monkeypatch.setattr(backup_manifest, "_store_head", fail_on_the_copy)

    with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
        create_backup(tmp_path / "hub.db", destination)

    assert (destination / "hub.sqlite3").read_bytes() == copied
    assert _listing(destination) == ["hub.sqlite3", "manifest.json"]
    verify_backup(destination / "manifest.json")


def test_a_store_of_a_newer_format_is_refused_and_nothing_is_written(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A store that needs a newer format is refused as every other reader refuses it."""
    database = tmp_path / "hub.db"
    EventStore(database).close()
    with closing(sqlite3.connect(database)) as connection:
        connection.execute(
            f"UPDATE store_format SET floor = {STORE_FORMAT + 1}, floor_release = '9.0.0', "
            "last_writer_release = '9.0.0' WHERE id = 1"
        )
        connection.execute(f"PRAGMA user_version = {STORE_FORMAT + 1}")
        connection.commit()
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    before = hashlib.sha256(database.read_bytes()).hexdigest()
    destination = tmp_path / "backup"

    with pytest.raises(StoreFormatRefused):
        create_backup(database, destination)
    assert main(["backup", "create", "--db", str(database), "--dest", str(destination)]) == 1

    assert "needs store format" in capsys.readouterr().err
    assert hashlib.sha256(database.read_bytes()).hexdigest() == before
    assert not destination.exists()


def test_a_path_that_is_not_a_regular_file_is_refused_without_opening_it(tmp_path: Path) -> None:
    """A FIFO, or a directory where FIFOs do not exist, is refused before SQLite opens it.

    Opening a FIFO would block until a writer appeared.
    """
    fifo = tmp_path / "hub.db"
    if hasattr(os, "mkfifo"):
        os.mkfifo(fifo, 0o600)
    else:
        fifo.mkdir()
    destination = tmp_path / "backup"

    with pytest.raises(ReadOnlyOpenRefused, match="regular file"):
        create_backup(fifo, destination)
    assert main(["backup", "create", "--db", str(fifo), "--dest", str(destination)]) == 1

    assert not destination.exists()
