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
other accounts may read.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from native_access_support import shared_folder
from synapse_channel import cli
from synapse_channel.a2a_outbound_response import write_a2a_receipt
from synapse_channel.a2a_store import A2ATaskStore
from synapse_channel.core.archive_report import write_archive_report
from synapse_channel.core.at_rest_counter import PersistentMessageCounter
from synapse_channel.core.backup_manifest import create_backup
from synapse_channel.core.merkle_checkpoint import MerkleCheckpointStore, checkpoint_path_for
from synapse_channel.core.message_auth_durable import DurableMessageAuthReplayStore
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.relay import append_jsonl, trim_jsonl_tail
from synapse_channel.core.secure_path import assert_owner_only_file_path
from synapse_channel.native_seat_register import register


@pytest.fixture
def shared(tmp_path: Path) -> Path:
    """Return a folder whose content other accounts may read."""
    return shared_folder(tmp_path / "shared")


def _assert_closed(*paths: Path) -> None:
    for path in paths:
        assert_owner_only_file_path(path, purpose=path.name)


def test_an_open_store_and_its_side_files_are_closed_to_others(shared: Path) -> None:
    database = shared / "hub.db"
    store = EventStore(database)
    try:
        store.append("chat", {"payload": "private"})

        _assert_closed(database, shared / "hub.db-wal", shared / "hub.db-shm")
    finally:
        store.close()


def test_a_backup_is_closed_to_others(shared: Path) -> None:
    database = shared / "hub.db"
    store = EventStore(database)
    store.append("chat", {"payload": "private"})
    store.close()
    anchor = MerkleCheckpointStore(checkpoint_path_for(database))
    anchor.close()
    folder = shared_folder(shared / "backup")

    create_backup(database, folder)

    copies = sorted(folder.iterdir())
    assert len(copies) == 3
    _assert_closed(*copies)


def test_a_checkpoint_store_is_closed_to_others(shared: Path) -> None:
    path = shared / "hub.db.checkpoints"
    MerkleCheckpointStore(path).close()

    _assert_closed(path)


def test_a_relay_log_stays_closed_to_others_when_it_is_trimmed(shared: Path) -> None:
    log = shared / "relay.jsonl"
    for number in range(3):
        append_jsonl(log, {"number": number})
    _assert_closed(log)

    trim_jsonl_tail(log, 1)

    _assert_closed(log)


def test_the_state_of_a_bridge_is_closed_to_others(shared: Path) -> None:
    state = shared / "a2a.json"
    A2ATaskStore(state).put({"id": "t1", "contextId": "c1", "status": {"state": "submitted"}})

    _assert_closed(state)


def test_the_message_count_of_a_key_is_closed_to_others(shared: Path) -> None:
    sidecar = shared / "key.count"
    PersistentMessageCounter(sidecar).increment()

    _assert_closed(sidecar)


def test_a_seat_registration_is_closed_to_others(shared: Path) -> None:
    _assert_closed(register(shared, native_session="session-1", seat="project/seat"))


def test_a_packet_of_work_state_is_closed_to_others(shared: Path) -> None:
    packet = shared / "packet.json"

    assert cli.main(["work-state", "build", "--task", "T1", "--out", str(packet)]) == 0

    _assert_closed(packet)


def test_the_replay_store_of_signed_messages_is_closed_to_others(shared: Path) -> None:
    path = shared / "replay.db"
    with DurableMessageAuthReplayStore(path, max_entries=8, window_seconds=60.0):
        _assert_closed(path)


def test_the_progress_record_beside_a_journal_is_closed_to_others(shared: Path) -> None:
    journal = shared / "hub.db"
    beat = ["progress", "beat", "--db", str(journal), "--task", "T1", "--step"]
    for step in ("1", "2"):
        assert cli.main([*beat, step, "--now", step]) == 0

        _assert_closed(shared / "hub.db.execution-progress.json")


def test_reports_about_the_history_are_closed_to_others(shared: Path) -> None:
    journal, receipt, card = shared / "hub.db", shared / "receipt.json", shared / "card.json"
    EventStore(journal).close()
    check = f'"{Path(sys.executable).as_posix()}" -c pass'

    write_archive_report(shared / "archive.html", "<!doctype html><html></html>")
    write_a2a_receipt(shared / "a2a.json", {"task": "T1"})
    assert cli.main(["fleet-scorecard", str(journal), "--out", str(card)]) == 0
    release = ["verify-release", "T1", "--name", "P/a", "--run", check, "--output", str(receipt)]
    assert cli.main(release) == 0

    _assert_closed(shared / "archive.html", shared / "a2a.json", card, receipt)
