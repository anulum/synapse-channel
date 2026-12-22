# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — a backup holds the log and the checkpoint a hub needs to accept it
"""A backup copies the anti-rollback checkpoint before the log, so a hub accepts the pair."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import threading
import time
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.cli import main
from synapse_channel.core.backup_manifest import BackupError, create_backup, verify_backup
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.merkle_checkpoint import (
    AntiRollbackError,
    LiveCheckpoint,
    MerkleCheckpointStore,
    checkpoint_path_for,
)
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.persistence_sqlcipher import ReadOnlyOpenRefused

LOG = "hub.sqlite3"
CHECKPOINT = "hub.sqlite3.checkpoint.db"


def _append(store: EventStore, text: str) -> None:
    """Append one chat message to ``store``."""
    store.append(EventKind.CHAT, {"sender": "alice", "payload": text}, ts=1.0)


@pytest.fixture
def database(tmp_path: Path) -> Path:
    """Return a log of three events whose checkpoint attests all of them."""
    path = tmp_path / "hub.db"
    with closing(EventStore(path)) as store:
        for number in range(3):
            _append(store, f"message {number}")
        with closing(MerkleCheckpointStore(checkpoint_path_for(path))) as checkpoints:
            checkpoints.anchor(store)
    return path


def _newest(path: Path, table: str) -> int:
    """Return the highest sequence in ``table`` of the SQLite file at ``path``."""
    with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as connection:
        return int(connection.execute(f"SELECT MAX(seq) FROM {table}").fetchone()[0])


def _start_hub(log: Path) -> None:
    """Open ``log`` as a hub does at startup, which checks it against its checkpoint."""
    with closing(EventStore(log)) as journal:
        SynapseHub(
            default_ttl_seconds=300.0,
            hub_id="syn-test",
            journal=journal,
            anti_rollback_checkpoint=True,
        ).close()


def _document(destination: Path) -> dict[str, Any]:
    """Return the manifest in ``destination``."""
    document = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def _listing(directory: Path) -> list[str]:
    """Return the names in ``directory``."""
    return sorted(entry.name for entry in directory.iterdir())


def test_a_hub_starts_on_the_copied_pair(
    database: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The checkpoint copy lies where the hub looks for it and attests the copied log."""
    destination = tmp_path / "backup"

    assert main(["backup", "create", "--db", str(database), "--dest", str(destination)]) == 0

    assert capsys.readouterr().err == ""
    assert _listing(destination) == [LOG, CHECKPOINT, "manifest.json"]
    document = _document(destination)
    assert document["manifest"] == "synapse-backup-manifest.v2"
    assert [entry["name"] for entry in document["files"]] == [LOG, CHECKPOINT]
    assert document["checkpoint_seq"] == document["head_seq"] == _newest(database, "events")
    verify_backup(destination / "manifest.json")
    _start_hub(destination / LOG)


def test_the_copied_checkpoint_still_catches_a_cut_log(database: Path, tmp_path: Path) -> None:
    """A copy whose newest event was removed is refused, as the live log would be."""
    create_backup(database, tmp_path / "backup")
    log = tmp_path / "backup" / LOG
    with closing(sqlite3.connect(log)) as connection:
        connection.execute("DELETE FROM events WHERE seq = (SELECT MAX(seq) FROM events)")
        connection.commit()

    with pytest.raises(AntiRollbackError, match="SHORTER than its checkpoint"):
        _start_hub(log)


def test_the_log_is_copied_after_the_checkpoint(database: Path, tmp_path: Path) -> None:
    """While the checkpoint store is locked, the log is not copied; later events are in the copy."""
    destination = tmp_path / "backup"
    outcome: list[Path] = []
    backup = threading.Thread(target=lambda: outcome.append(create_backup(database, destination)))
    with closing(sqlite3.connect(checkpoint_path_for(database))) as lock:
        lock.execute("BEGIN EXCLUSIVE")
        backup.start()
        deadline = time.monotonic() + HANG_GUARD_SECONDS
        while not destination.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        time.sleep(0.5)
        assert _listing(destination) == []
        with closing(EventStore(database)) as store:
            _append(store, "written while the backup waits")
        lock.rollback()
    backup.join(HANG_GUARD_SECONDS)

    assert outcome == [destination / "manifest.json"]
    document = _document(destination)
    assert document["head_seq"] == _newest(database, "events") == document["checkpoint_seq"] + 1
    _start_hub(destination / LOG)


@pytest.fixture
def writer(database: Path) -> Iterator[threading.Event]:
    """Append and anchor without a pause, as a busy hub does, until the test ends."""
    started, stop = threading.Event(), threading.Event()

    def write() -> None:
        with closing(EventStore(database)) as store:
            checkpoints = MerkleCheckpointStore(checkpoint_path_for(database))
            with closing(LiveCheckpoint(checkpoints, store)) as live:
                number = 0
                while not stop.is_set():
                    _append(store, f"busy {number}")
                    live.anchor(wait=False)
                    number += 1
                    started.set()

    thread = threading.Thread(target=write)
    thread.start()
    yield started
    stop.set()
    thread.join(HANG_GUARD_SECONDS)
    assert not thread.is_alive()


def test_every_backup_of_a_busy_log_can_be_started(
    database: Path, tmp_path: Path, writer: threading.Event
) -> None:
    """Backups taken while events are written and anchored are accepted by a hub."""
    assert writer.wait(HANG_GUARD_SECONDS)
    for number in range(5):
        destination = tmp_path / f"backup-{number}"
        create_backup(database, destination)
        verify_backup(destination / "manifest.json")
        _start_hub(destination / LOG)


def test_a_log_shorter_than_its_checkpoint_keeps_the_earlier_backup(
    database: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A log a hub would refuse is not taken as a backup."""
    destination = tmp_path / "backup"
    create_backup(database, destination)
    earlier = {name: (destination / name).read_bytes() for name in _listing(destination)}
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("DELETE FROM events WHERE seq = (SELECT MAX(seq) FROM events)")
        connection.commit()

    assert main(["backup", "create", "--db", str(database), "--dest", str(destination)]) == 1

    head = _newest(database, "events")
    assert f"the log ends at {head} but its checkpoint attests {head + 1}" in (
        capsys.readouterr().err
    )
    assert {name: (destination / name).read_bytes() for name in _listing(destination)} == earlier


def test_a_log_without_a_checkpoint_is_backed_up_alone_and_says_so(
    database: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The checkpoint of an earlier backup is not left beside a newer copy of the log."""
    destination = tmp_path / "backup"
    create_backup(database, destination)
    checkpoint_path_for(database).unlink()

    assert main(["backup", "create", "--db", str(database), "--dest", str(destination)]) == 0

    assert "the backup holds the log only" in capsys.readouterr().err
    assert _listing(destination) == [LOG, "manifest.json"]
    document = _document(destination)
    assert document["manifest"] == "synapse-backup-manifest.v1"
    assert "checkpoint_seq" not in document
    verify_backup(destination / "manifest.json")


def test_a_checkpoint_store_in_another_place_is_named(database: Path, tmp_path: Path) -> None:
    """``--checkpoint-db`` names the store of a hub that keeps it elsewhere."""
    elsewhere = tmp_path / "anchors.db"
    checkpoint_path_for(database).rename(elsewhere)
    destination = tmp_path / "backup"
    command = ["backup", "create", "--db", str(database), "--dest", str(destination)]

    assert main([*command, "--checkpoint-db", str(elsewhere)]) == 0

    assert _document(destination)["checkpoint_seq"] == _newest(elsewhere, "checkpoints")
    _start_hub(destination / LOG)


def test_a_named_checkpoint_store_must_exist_and_be_one(database: Path, tmp_path: Path) -> None:
    """A wrong path or another database is refused instead of leaving the checkpoint out."""
    destination = tmp_path / "backup"

    with pytest.raises(ReadOnlyOpenRefused):
        create_backup(database, destination, checkpoint=tmp_path / "absent.db")
    with pytest.raises(sqlite3.OperationalError, match="checkpoints"):
        create_backup(database, destination, checkpoint=database)

    assert _listing(destination) == []


def test_an_empty_checkpoint_store_is_a_first_run(tmp_path: Path) -> None:
    """A checkpoint store without a checkpoint attests nothing and is copied as it is."""
    database = tmp_path / "hub.db"
    EventStore(database).close()
    MerkleCheckpointStore(checkpoint_path_for(database)).close()

    create_backup(database, tmp_path / "backup")

    assert _document(tmp_path / "backup")["checkpoint_seq"] == 0
    _start_hub(tmp_path / "backup" / LOG)


def _rewrite(manifest: Path, **changes: object) -> None:
    """Replace fields of the manifest at ``manifest``."""
    document = json.loads(manifest.read_text(encoding="utf-8"))
    manifest.write_text(json.dumps({**document, **changes}), encoding="utf-8")


def test_verify_covers_the_checkpoint_copy(database: Path, tmp_path: Path) -> None:
    """A changed checkpoint, sequence or list of files no longer matches the manifest."""
    manifest = create_backup(database, tmp_path / "backup")
    document = _document(tmp_path / "backup")

    for value in (None, "3", True):
        _rewrite(manifest, checkpoint_seq=value)
        with pytest.raises(BackupError, match="head is invalid"):
            verify_backup(manifest)
    _rewrite(manifest, checkpoint_seq=document["checkpoint_seq"] - 1)
    with pytest.raises(BackupError, match="root does not match"):
        verify_backup(manifest)
    _rewrite(manifest, checkpoint_seq=document["checkpoint_seq"], files=document["files"][:1])
    with pytest.raises(BackupError, match="the log and its checkpoint"):
        verify_backup(manifest)

    _rewrite(manifest, files=document["files"])
    verify_backup(manifest)
    copy = manifest.parent / CHECKPOINT
    copy.write_bytes(copy.read_bytes()[:-1] + b"x")
    with pytest.raises(BackupError, match="hash does not match"):
        verify_backup(manifest)


@pytest.mark.parametrize("name", ["./hub.sqlite3", "x/../hub.sqlite3", "..", ""])
def test_a_file_entry_that_is_a_path_is_refused(database: Path, tmp_path: Path, name: str) -> None:
    """Also a path that ends at the right file is not the name of a file."""
    manifest = create_backup(database, tmp_path / "backup")
    log, checkpoint = _document(tmp_path / "backup")["files"]
    _rewrite(manifest, files=[{**log, "name": name}, checkpoint])
    with pytest.raises(BackupError, match="escapes the manifest directory"):
        verify_backup(manifest)


def test_a_new_destination_is_private_and_its_manifest_is_sorted(
    database: Path, tmp_path: Path
) -> None:
    """Missing parents are created, and the manifest is readable and always in one order."""
    reference = tmp_path / "reference"
    reference.mkdir(mode=0o700)
    destination = tmp_path / "missing" / "backup"
    manifest = create_backup(database, destination)
    assert stat.S_IMODE(os.stat(destination).st_mode) == stat.S_IMODE(os.stat(reference).st_mode)
    expected = json.dumps(_document(destination), indent=2, sort_keys=True) + "\n"
    assert manifest.read_text(encoding="utf-8") == expected
