# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests that files holding the history are closed to other accounts
"""The store, its backups, the relay log and the reports are closed to other accounts.

They hold every message in the clear, wherever the operator puts them. On
Windows a file mode protects nothing, so each test uses a folder whose new files
other accounts may read. Whoever opens a file before it is closed may go on reading
it, so the tests look at every file before its first byte as well as at the end.
"""

from __future__ import annotations

import errno
import logging
import os
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from _platform_caps import requires_posix_mode_bits, requires_proc
from file_watch_support import database_file, watched
from native_access_support import shared_folder
from synapse_channel import cli
from synapse_channel.a2a_outbound_response import write_a2a_receipt
from synapse_channel.a2a_store import A2ATaskStore
from synapse_channel.core.aead_envelope_counter import SqliteAeadUsageCounter
from synapse_channel.core.aef_replay_store import AefDurableReceiptIndex
from synapse_channel.core.archive_report import write_archive_report
from synapse_channel.core.at_rest_counter import PersistentMessageCounter
from synapse_channel.core.backup_manifest import create_backup
from synapse_channel.core.merkle_checkpoint import MerkleCheckpointStore, checkpoint_path_for
from synapse_channel.core.message_auth_durable import DurableMessageAuthReplayStore
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.private_file import close_private_file, open_private_file
from synapse_channel.core.relay import append_jsonl, trim_jsonl_tail
from synapse_channel.core.secure_path import (
    SecurePathError,
    SecurePathNotClosedError,
    assert_owner_only_file_path,
)
from synapse_channel.native_seat_register import register


@pytest.fixture
def shared(tmp_path: Path) -> Path:
    """Return a folder whose content other accounts may read."""
    return shared_folder(tmp_path / "shared")


def _store(folder: Path) -> None:
    """Look at the side files too, which are gone when the store is closed."""
    store = EventStore(folder / "hub.db")
    try:
        store.append("chat", {"payload": "private"})
        for name in ("hub.db", "hub.db-wal", "hub.db-shm"):
            assert_owner_only_file_path(folder / name, purpose=name)
    finally:
        store.close()


def _backup(folder: Path) -> None:
    _store(folder)
    MerkleCheckpointStore(checkpoint_path_for(folder / "hub.db")).close()
    create_backup(folder / "hub.db", shared_folder(folder / "backup"))
    assert len(list((folder / "backup").iterdir())) == 3


def _relay(folder: Path) -> None:
    for number in range(3):
        append_jsonl(folder / "relay.jsonl", {"number": number})
    assert trim_jsonl_tail(folder / "relay.jsonl", 1) == 2


def _bridge(folder: Path) -> None:
    store = A2ATaskStore(folder / "a2a.json")
    for number in ("t1", "t2"):
        store.put({"id": number, "contextId": "c1", "status": {"state": "submitted"}})


def _count(folder: Path) -> None:
    PersistentMessageCounter(folder / "key.count").increment()


def _usage(folder: Path) -> None:
    with SqliteAeadUsageCounter(folder / "usage.db") as counter:
        counter.set_count_for_migration("k1", 3)
        for name in ("usage.db", "usage.db-wal", "usage.db-shm"):
            assert_owner_only_file_path(folder / name, purpose=name)


def _seat(folder: Path) -> None:
    register(folder, native_session="session-1", seat="project/seat")


def _packet(folder: Path) -> None:
    packet = str(folder / "packet.json")
    assert cli.main(["work-state", "build", "--task", "T1", "--out", packet]) == 0


def _replay(folder: Path) -> None:
    DurableMessageAuthReplayStore(folder / "replay.db", max_entries=8, window_seconds=60.0).close()


def _receipt_index(folder: Path) -> None:
    AefDurableReceiptIndex(folder / "index.db").close()


def _progress(folder: Path) -> None:
    beat = ["progress", "beat", "--db", str(folder / "hub.db"), "--task", "T1", "--step"]
    for step in ("1", "2"):
        assert cli.main([*beat, step, "--now", step]) == 0


def _reports(folder: Path) -> None:
    EventStore(folder / "hub.db").close()
    write_archive_report(folder / "archive.html", "<!doctype html><html></html>")
    write_a2a_receipt(folder / "a2a.json", {"task": "T1"})
    card = ["fleet-scorecard", str(folder / "hub.db"), "--out", str(folder / "card.json")]
    assert cli.main(card) == 0
    check = f'"{Path(sys.executable).as_posix()}" -c pass'
    release = ["verify-release", "T1", "--name", "P/a", "--run", check]
    assert cli.main([*release, "--output", str(folder / "receipt.json")]) == 0


@pytest.mark.parametrize(
    "write",
    [
        *(_store, _backup, _relay, _bridge, _count, _usage, _seat),
        *(_packet, _replay, _receipt_index, _progress, _reports),
    ],
)
def test_private_files_are_closed_to_others_from_their_first_moment(
    shared: Path, write: Callable[[Path], None]
) -> None:
    """No file is there before it is closed, and at the end every one is closed."""
    found: list[str] = []

    def look(event: str, args: tuple[object, ...]) -> None:
        path, flags = database_file(args[0]), args[2] if event == "open" else os.O_RDWR
        writes = isinstance(flags, int) and flags & (os.O_WRONLY | os.O_RDWR)
        if not writes or shared not in path.parents or path.is_dir():
            return
        if path.exists():
            try:
                assert_owner_only_file_path(path, purpose=path.name)
            except SecurePathError as error:
                found.append(f"{event}: {error}")
        elif event == "sqlite3.connect" or os.name == "nt":
            found.append(f"{event} makes {path.name}, which nothing has closed")

    with watched(look):
        write(shared)

    assert found == []
    left = [path for path in shared.rglob("*") if path.is_file()]
    assert left
    for path in left:
        assert_owner_only_file_path(path, purpose=path.name)


def test_an_open_store_is_closed_to_others_when_it_is_opened_again(shared: Path) -> None:
    """A store of an earlier release may still be open to them."""
    (shared / "hub.db").touch()
    with pytest.raises(SecurePathError):
        assert_owner_only_file_path(shared / "hub.db", purpose="an earlier store")

    _store(shared)

    assert_owner_only_file_path(shared / "hub.db", purpose="the store")


@pytest.mark.parametrize("make", [open_private_file, EventStore, MerkleCheckpointStore])
def test_a_file_that_somebody_named_twice_gets_no_history(
    shared: Path, make: Callable[[Path], object]
) -> None:
    """The file system keeps permissions here, so a file that stays open is an attack."""
    path, second = shared / "history", shared / "second"

    def link(_event: str, _args: tuple[object, ...]) -> None:
        if path.exists() and not second.exists():
            os.link(path, second)

    with watched(link), pytest.raises(SecurePathNotClosedError) as refused:
        make(path)

    assert not refused.value.unsupported
    assert [file.name for file in shared.iterdir()] == ["second"]
    assert second.read_bytes() == b""


@requires_posix_mode_bits
@pytest.mark.parametrize(
    ("answer", "written"),
    [(errno.ENOTSUP, True), (errno.EPERM, False), (errno.EIO, False), (errno.EACCES, False)],
)
def test_only_a_file_system_without_permissions_keeps_an_open_file(
    shared: Path, answer: int, written: bool
) -> None:
    """A system that knows no modes says so; a mere refusal may have another cause."""
    path = shared / "relay.jsonl"

    def answered(event: str, _args: tuple[object, ...]) -> None:
        if event == "os.chmod":
            raise OSError(answer, os.strerror(answer))

    with watched(answered):
        if written:
            append_jsonl(path, {"number": 1})
        else:
            with pytest.raises(SecurePathNotClosedError) as refused:
                append_jsonl(path, {"number": 1})
            assert refused.value.strerror == "the system refused to restrict a new file"

    assert path.exists() is written


@requires_posix_mode_bits
@pytest.mark.parametrize("mode", [0o644, 0o700])
def test_a_file_that_got_another_mode_shows_a_file_system_without_permissions(
    shared: Path, mode: int
) -> None:
    """FAT gives every file the mode of the mount and refuses each change of it."""
    path = shared / "relay.jsonl"

    def fat(event: str, _args: tuple[object, ...]) -> None:
        if event == "os.chmod":
            path.chmod(mode)
            raise PermissionError(errno.EPERM, os.strerror(errno.EPERM))

    with watched(fat):
        append_jsonl(path, {"number": 1})

    assert path.read_text(encoding="utf-8").count("number") == 1


@requires_posix_mode_bits
def test_a_new_file_goes_also_when_the_system_answers_nothing(shared: Path) -> None:
    """Without an answer nothing is known, so the file may not be used and does not stay."""
    path = shared / "relay.jsonl"
    asked: list[object] = []

    def silent(event: str, args: tuple[object, ...]) -> None:
        if event == "os.chmod":
            asked.append(args[0])
            if len(asked) == 2 and isinstance(args[0], int):
                os.close(args[0])
            raise PermissionError(errno.EPERM, os.strerror(errno.EPERM))

    with watched(silent), pytest.raises(SecurePathNotClosedError) as refused:
        append_jsonl(path, {"number": 1})

    assert not refused.value.unsupported
    assert len(asked) == 2
    assert list(shared.iterdir()) == []


@requires_proc
def test_a_folder_whose_files_stay_open_is_named_once(caplog: pytest.LogCaptureFixture) -> None:
    """Linux refuses to change the mode of these two files, like a file system without modes."""
    folder = Path("/proc") / str(os.getpid())
    with caplog.at_level(logging.WARNING, "synapse_channel.core.private_file"):
        for name in ("status", "stat", "absent"):
            close_private_file(folder / name)

    assert [record.getMessage() for record in caplog.records] == [
        f"private files in {folder} cannot be closed to other accounts; "
        "use a folder that only this account may read"
    ]
