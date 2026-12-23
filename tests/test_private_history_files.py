# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests that files holding the history are closed to other accounts
"""The store, its backups and the relay log are closed to other accounts.

They hold every message in the clear, wherever the operator puts them. On
Windows a file mode protects nothing, so each test uses a folder whose new files
other accounts may read.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from native_access_support import shared_folder
from synapse_channel import cli
from synapse_channel.a2a_store import A2ATaskStore
from synapse_channel.core.at_rest_counter import PersistentMessageCounter
from synapse_channel.core.backup_manifest import create_backup
from synapse_channel.core.merkle_checkpoint import MerkleCheckpointStore, checkpoint_path_for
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
