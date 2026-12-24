# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests of what the start of a hub holds in memory
"""The start of a hub holds what the hub keeps, not everything that the journal ever took."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tracemalloc
from contextlib import closing
from pathlib import Path

from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.hub_ledger_guard import HubLedgerGuard
from synapse_channel.core.idempotency import DEFAULT_MAX_KEYS
from synapse_channel.core.journal import EventKind, record_idempotency
from synapse_channel.core.journal_replay import replay
from synapse_channel.core.persistence import EventStore

BODY = "x" * 4000
SHORT, LONG = 2 * DEFAULT_MAX_KEYS, 6 * DEFAULT_MAX_KEYS


def _journal(path: Path, count: int) -> None:
    """Write the messages, receipts and answers of a hub that took ``count`` of each."""
    EventStore(path).close()
    with closing(sqlite3.connect(path)) as connection:
        for number in range(1, count + 1):
            chat = {"type": "chat", "sender": "LAB/a", "target": "all", "msg_id": number}
            answer = json.dumps({"type": "chat_ack", "msg_id": number, "text": BODY})
            receipt = {"delivered": True, "message_id": number, "detail": BODY}
            connection.executemany(
                "INSERT INTO events (ts, kind, payload) VALUES (1.0, ?, ?)",
                (
                    (EventKind.CHAT, json.dumps({**chat, "payload": BODY})),
                    (EventKind.DELIVERY_RECEIPT_IMMEDIATE, json.dumps(receipt)),
                ),
            )
            connection.execute(
                "INSERT INTO operations VALUES (?, ?, ?, ?, ?, ?, 1.0)",
                (
                    f"LAB/a:{number}",
                    hashlib.sha256(b"request").hexdigest(),
                    answer,
                    hashlib.sha256(answer.encode()).hexdigest(),
                    number,
                    number,
                ),
            )
        connection.commit()


def _peak_of_a_restart(path: Path, count: int) -> int:
    """Start a hub on such a journal again and return the most memory that Python held meanwhile.

    The first start writes the mailbox tables, which a running hub then keeps current.
    """
    _journal(path, count)
    with EventStore(path) as store:
        SynapseHub(journal=store)
    with EventStore(path) as store:
        tracemalloc.start()
        try:
            hub = SynapseHub(journal=store, max_history=50)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        assert [row["msg_id"] for row in hub.chat_history] == list(range(count - 49, count + 1))
    return peak


def test_a_longer_journal_takes_no_more_memory(tmp_path: Path) -> None:
    """A hub with 800,000 events once needed 2.2 GB at its start and kept 1.8 GB."""
    added = 3 * (LONG - SHORT) * len(BODY)
    short = _peak_of_a_restart(tmp_path / "short.db", SHORT)
    assert _peak_of_a_restart(tmp_path / "long.db", LONG) - short < added / 10


def test_a_replay_with_bounds_holds_the_newest(tmp_path: Path) -> None:
    """The bounds cut the oldest messages and answers and change nothing else."""
    with EventStore(tmp_path / "hub.db") as store:
        for number in range(1, 6):
            store.append(EventKind.CHAT, {"payload": str(number), "msg_id": number})
        for key in ("a", "b", "c", "a", "d"):
            record_idempotency(store, key, {"key": key})
        whole, bounded = replay(store), replay(store, max_history=2, max_responses=2)
        none = replay(store, max_history=0, max_responses=0)
    assert [row["msg_id"] for row in whole.chat_history] == [1, 2, 3, 4, 5]
    assert [key for key, _answer in whole.idempotency] == ["b", "c", "a", "d"]
    assert bounded.chat_history == whole.chat_history[-2:]
    assert bounded.idempotency == whole.idempotency[-2:]
    assert (none.chat_history, none.idempotency) == ([], [])
    assert {one.message_seq for one in (whole, bounded, none)} == {5}


def test_an_answer_that_the_start_did_not_read_is_still_found(tmp_path: Path) -> None:
    """The newest records come in commit order; the journal answers for the older ones."""
    path = tmp_path / "hub.db"
    _journal(path, 5)
    with EventStore(path) as store:
        every = store.read_operations()
        newest = store.read_operations(newest=2)
        assert [one.response["msg_id"] for one in every] == [1, 2, 3, 4, 5]
        assert newest == every[-2:]
        assert store.read_operations(newest=0) == ()
        assert store.read_operations(newest=9) == every
        guard = HubLedgerGuard(max_findings_per_agent=1, journal=store, idempotency_seed=newest)
        assert "LAB/a:1" not in guard.idempotency
        assert guard.lookup_operation("LAB/a:1") == every[0]
