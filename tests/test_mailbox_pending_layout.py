# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — durable mailbox counts stay equal to the historical scan

from __future__ import annotations

import fnmatch
import json
import logging
import random
import sqlite3
import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from websockets.asyncio.client import connect

from hub_e2e_helpers import read_until_type, running_hub
from synapse_channel.core.at_rest_keys import generate_key_file
from synapse_channel.core.dead_letters import is_directed_target
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.hub_config import HubConfig
from synapse_channel.core.journal import EventKind, record_chat
from synapse_channel.core.journal_export import NOT_INCLUDED, export_to_sqlite
from synapse_channel.core.mailbox_pending import MailboxPendingTracker
from synapse_channel.core.mailbox_pending_layout import (
    MailboxLayoutRefused,
    copy_mailbox_layout,
    count_between,
    layout_version,
    project_mailbox_layout,
    record_deleted_sequences,
    record_inserted_event,
    remember_count,
)
from synapse_channel.core.mailbox_pending_layout import (
    _project_event as project_one_event,
)
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.persistence_sqlcipher import (
    migrate_plaintext_to_sqlcipher,
    sqlcipher_available,
)
from synapse_channel.core.protocol import is_directed, is_recipient, send_target_part
from synapse_channel.core.role_mailbox import addresses_role, mailbox_role, pending_in_mailbox

_IDENTITIES = ("P/ann", "P/bob", "Q/dee", "P", "role:P/reviewer")
_TARGETS = (
    "P/ann",
    "P/bob",
    "Q/dee",
    "P",
    "P/reviewer",
    "all",
    "P/*",
    "P/b?",
    "P/a?n",
    "Q/*",
    "P/ann,P/bob",
    "P/bob,P",
    "P/ann,P/a?n",
    "P/a?n,P/an?",
    "seat@OTHER",
    "P/ann,seat@OTHER",
    ",",
)
_SENDERS = ("P/ann", "P/bob", "Q/dee", "PEER", "role:P/reviewer")
_LOOP_BOUND_SECONDS = 0.25
"""Processor time, so that other work on the host does not count."""


def _chat(store: EventStore, *, sender: str = "PEER", target: str = "PROJ/BOB") -> int:
    return store.append(
        EventKind.CHAT,
        {"sender": sender, "target": target, "type": "chat", "payload": f"to {target}"},
    )


# Copied verbatim from d6b659c9 src/synapse_channel/core/mailbox_pending.py.
_GLOB_MARKERS = frozenset("*?[")


class _HistoricalScan:
    """Run the cold count copied from d6b659c9 against one store."""

    store: EventStore | None
    _known: tuple[str, ...]
    _counts: dict[str, int]
    _watermarks: dict[str, int]
    _retired_role_watermarks: dict[str, int]

    def watermark_for(self, identity: str) -> int:
        """Return the highest accepted durable chat sequence for a mailbox."""
        name = identity.strip()
        if name in self._watermarks:
            return self._watermarks[name]
        return self._retired_role_watermarks.get(name, 0)

    def _materialise_missing_counts(self) -> None:
        """Project every cold count from one shared chat-history read."""
        missing = tuple(identity for identity in self._known if identity not in self._counts)
        if not missing:
            return
        starts = {identity: self.watermark_for(identity) + 1 for identity in missing}
        store = cast(EventStore, self.store)
        events = store.read_window(
            min_seq=min(starts.values()),
            max_seq=None,
            kinds=(EventKind.CHAT,),
        )
        counts = dict.fromkeys(missing, 0)
        exact_recipients = self._exact_recipients(missing)
        for event in events:
            payload = event.payload
            target = str(payload.get("target") or "all")
            if payload.get("channel") or not is_directed_target(target):
                continue
            sender = str(payload.get("sender") or "")
            for identity in self._recipients(target, missing, exact_recipients):
                if event.seq >= starts[identity] and sender != identity:
                    counts[identity] += 1
        self._counts.update(counts)

    @staticmethod
    def _exact_recipients(missing: Iterable[str]) -> dict[str, set[str]]:
        """Map each exact address to the cold mailboxes it reaches.

        A personal mailbox is reached by its name and its bare project; a role
        mailbox only by its role.
        """
        exact: dict[str, set[str]] = {}
        for identity in missing:
            role = mailbox_role(identity)
            addresses = (role,) if role is not None else (identity, identity.split("/", 1)[0])
            for address in addresses:
                exact.setdefault(address, set()).add(identity)
        return exact

    @staticmethod
    def _recipients(target: str, missing: Iterable[str], exact: Mapping[str, set[str]]) -> set[str]:
        """Return the cold mailboxes one directed target reaches."""
        recipients: set[str] = set()
        for part in (raw.strip() for raw in target.split(",") if raw.strip()):
            if any(marker in part for marker in _GLOB_MARKERS):
                recipients.update(identity for identity in missing if _glob_reaches(part, identity))
            else:
                recipients.update(exact.get(part, ()))
        return recipients


def _glob_reaches(part: str, identity: str) -> bool:
    """Return whether a glob target part reaches a mailbox.

    A role mailbox is reached when its role matches the part; a personal mailbox
    when its name or its bare project does.
    """
    role = mailbox_role(identity)
    if role is not None:
        return addresses_role(part, role)
    project = identity.split("/", 1)[0]
    return fnmatch.fnmatchcase(identity, part) or fnmatch.fnmatchcase(project, part)


def _historical_counts(
    store: EventStore, identities: tuple[str, ...], watermarks: Mapping[str, int]
) -> dict[str, int]:
    """Count ``identities`` with the copied scan and the tracker's watermarks."""
    scan = _HistoricalScan()
    scan.store = store
    scan._known = identities
    scan._counts = {}
    scan._watermarks = dict(watermarks)
    scan._retired_role_watermarks = {}
    scan._materialise_missing_counts()
    return scan._counts


def _assert_matches(store: EventStore, tracker: MailboxPendingTracker) -> None:
    tracker.snapshot(("P/ann",), lambda _name: ("P/reviewer",))
    assert tracker.pending_count("P/reviewer") == 0
    counted = _historical_counts(
        store,
        _IDENTITIES,
        {identity: tracker.watermark_for(identity) for identity in _IDENTITIES},
    )
    for identity in _IDENTITIES:
        assert tracker.pending_count(identity) == counted[identity]


def test_export_leaves_mailbox_counts_out_of_the_portable_file() -> None:
    assert any("mailbox pending counts" in item for item in NOT_INCLUDED)
    assert "not a hub store" in (export_to_sqlite.__doc__ or "")


def test_a_relayed_directed_chat_is_counted(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        record_chat(
            store,
            {
                "sender": "PEER",
                "target": "PROJ/BOB",
                "type": "chat",
                "payload": "forwarded",
                "forwarded_from": "seat@OTHER",
                "forward_id": "relay-1",
            },
        )
        tracker = MailboxPendingTracker(store)
        assert tracker.pending_count("PROJ/BOB") == 1
        assert "seat@OTHER" not in tracker.known_identities
    finally:
        store.close()


def test_a_hub_qualified_part_is_stored_and_is_not_a_local_mailbox(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        _chat(store, target="seat@OTHER")
        tracker = MailboxPendingTracker(store)
        assert tracker.known_identities == ()
        hit = store.storage.connection.execute(
            "SELECT address FROM mailbox_address_hits"
        ).fetchone()
        assert hit is not None and hit[0] == "seat@OTHER"
    finally:
        store.close()


def test_comma_and_glob_parts_count_a_chat_once(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        _chat(store, target="PROJ/BOB,PROJ")
        _chat(store, target="PROJ/BOB,PROJ/BO?")
        _chat(store, target="PROJ/BO?,PROJ/B?B")
        _chat(store, target="PROJ/*")
        _chat(store, target="NO/zz?")
        store.append(
            EventKind.MAILBOX_WATERMARK,
            {"identity": "PROJ/BOB", "through_seq": True, "source": "cursor"},
        )
        tracker = MailboxPendingTracker(store)
        assert tracker.pending_count("PROJ/BOB") == 3
        assert tracker.pending_count("NO/ann") == 0
    finally:
        store.close()


def test_deleting_a_counted_chat_matches_the_scan(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        first = _chat(store)
        second = _chat(store)
        tracker = MailboxPendingTracker(store)
        assert tracker.advance("PROJ/BOB", first, source="cursor") is True
        assert store.delete([first]) == 1
        mark = tracker.watermark_for("PROJ/BOB")
        counted = _historical_counts(store, ("PROJ/BOB",), {"PROJ/BOB": mark})
        assert tracker.pending_count("PROJ/BOB") == counted["PROJ/BOB"]
        assert store.delete([second]) == 1
        assert tracker.pending_count("PROJ/BOB") == 0
        cleared = _historical_counts(
            store, ("PROJ/BOB",), {"PROJ/BOB": tracker.watermark_for("PROJ/BOB")}
        )
        assert cleared["PROJ/BOB"] == 0
        assert store.delete([]) == 0
    finally:
        store.close()


def test_a_sequence_the_delete_keeps_keeps_its_hit(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        first = _chat(store)
        second = _chat(store)
        protected = store.append("protected_write", {"kept": True})
        tracker = MailboxPendingTracker(store)
        store.storage.connection.execute(
            "INSERT INTO mailbox_address_hits (seq, address, sender) VALUES (?, ?, ?)",
            (protected, "PROJ/BOB", "PEER"),
        )
        store.storage.connection.commit()
        assert store.delete([first, protected]) == 1
        left = {
            int(row[0])
            for row in store.storage.connection.execute("SELECT seq FROM mailbox_address_hits")
        }
        assert left == {second, protected}
        assert tracker.pending_count("PROJ/BOB") == 1
        assert store.read_window(min_seq=protected, max_seq=protected)
    finally:
        store.close()


def test_an_unknown_layout_refuses_startup_without_rewriting_rows(tmp_path: Path) -> None:
    path = tmp_path / "hub.db"
    EventStore(path).close()
    raw = sqlite3.connect(path)
    raw.execute("DELETE FROM mailbox_pending_layout")
    raw.execute("INSERT INTO mailbox_pending_layout (version) VALUES (2)")
    raw.execute(
        "INSERT INTO mailbox_pending_counts (identity, pending, watermark) VALUES ('KEEP', 4, 9)"
    )
    raw.commit()
    raw.close()
    with pytest.raises(MailboxLayoutRefused):
        EventStore(path)
    raw = sqlite3.connect(path)
    try:
        assert raw.execute("SELECT version FROM mailbox_pending_layout").fetchone()[0] == 2
        assert raw.execute("SELECT pending FROM mailbox_pending_counts").fetchone()[0] == 4
    finally:
        raw.close()


def test_a_non_integer_layout_version_refuses_startup(tmp_path: Path) -> None:
    path = tmp_path / "hub.db"
    EventStore(path).close()
    raw = sqlite3.connect(path)
    raw.execute("INSERT INTO mailbox_pending_layout (version) VALUES ('no')")
    raw.commit()
    raw.close()
    with pytest.raises(MailboxLayoutRefused):
        EventStore(path)


def test_a_missing_known_column_is_added_and_an_empty_window_is_zero(tmp_path: Path) -> None:
    path = tmp_path / "partial.db"
    raw = sqlite3.connect(path)
    raw.execute("CREATE TABLE mailbox_pending_counts (identity TEXT PRIMARY KEY)")
    raw.execute(
        "CREATE TABLE mailbox_address_hits ("
        "seq INTEGER NOT NULL, address TEXT NOT NULL, PRIMARY KEY(seq, address))"
    )
    from synapse_channel.core.mailbox_pending_layout import ensure_mailbox_schema

    ensure_mailbox_schema(raw)
    columns = {str(row[1]) for row in raw.execute("PRAGMA table_info(mailbox_pending_counts)")}
    assert {"pending", "watermark"} <= columns
    sender = {str(row[1]) for row in raw.execute("PRAGMA table_info(mailbox_address_hits)")}
    assert "sender" in sender
    assert count_between(raw, "P/ann", 5, 1) == 0
    raw.close()


def test_inserted_rows_ignore_bad_payloads_and_a_closed_window(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        connection = store.storage.connection
        remember_count(connection, "PROJ/BOB", 0, 50)
        record_inserted_event(connection, 10, EventKind.CHAT, "{")
        record_inserted_event(connection, 11, EventKind.CHAT, "[]")
        record_inserted_event(
            connection,
            12,
            EventKind.CHAT,
            json.dumps({"sender": "PEER", "target": "PROJ/BOB", "type": "chat", "payload": "x"}),
        )
        record_inserted_event(connection, 13, "claim", "{}")
        record_inserted_event(
            connection,
            60,
            EventKind.MAILBOX_WATERMARK,
            json.dumps({"identity": "", "through_seq": 1, "source": "cursor"}),
        )
        record_inserted_event(
            connection,
            61,
            EventKind.MAILBOX_WATERMARK,
            json.dumps({"identity": "PROJ/BOB", "through_seq": True, "source": "cursor"}),
        )
        record_inserted_event(connection, 62, EventKind.MAILBOX_WATERMARK, "{")
        record_inserted_event(
            connection,
            63,
            EventKind.MAILBOX_WATERMARK,
            json.dumps({"identity": "PROJ/BOB", "through_seq": 1, "source": "cursor"}),
        )
        record_deleted_sequences(connection, [])
        connection.commit()
        row = connection.execute(
            "SELECT pending, watermark FROM mailbox_pending_counts WHERE identity = 'PROJ/BOB'"
        ).fetchone()
        assert row == (0, 50)
        project_one_event(
            connection,
            SimpleNamespace(kind=EventKind.CHAT, seq=1, payload=["not", "an", "object"]),
            {},
            set(),
            [],
        )
    finally:
        store.close()


def test_the_walk_logs_and_finishes_before_the_hub_listens(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        _chat(store, target="P/ann")
        caplog.set_level(logging.INFO, logger="synapse.hub")
        hub = SynapseHub.from_config(HubConfig(journal=store, hub_id="pending-layout"))
        try:
            assert hub.bound_address is None
            assert "mailbox pending layout walk started event_rows=1" in caplog.text
            assert "mailbox pending layout walk finished event_rows=1 hit_rows=1" in caplog.text
            assert layout_version(store.storage.connection) == 1
            caplog.clear()
            MailboxPendingTracker(store)
            assert "mailbox pending layout walk started" not in caplog.text
            project_mailbox_layout(store)
        finally:
            hub.close()
    finally:
        store.close()


def test_a_cold_count_and_a_warm_canary_work_under_a_quarter_second(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        payload = {"sender": "PEER", "target": "P", "type": "chat", "payload": "x"}
        store.append_batch([("chat", payload) for _ in range(1000)])
        tracker = MailboxPendingTracker(store)
        assert tracker.pending_count("P") == 1000
        started = time.thread_time()
        counts = tracker.snapshot(("P", "P/ann"), lambda _name: ())
        worked = time.thread_time() - started
    finally:
        store.close()
    assert counts == {"P": 1000, "P/ann": 1000}
    assert worked < _LOOP_BOUND_SECONDS


def test_a_plain_name_loaded_after_its_role_stays_out_of_the_projection(tmp_path: Path) -> None:
    path = tmp_path / "hub.db"
    store = EventStore(path)
    try:
        _chat(store, target="P/reviewer")
        tracker = MailboxPendingTracker(store)
        assert tracker.bind_roles("P/bob", ("P/reviewer",)) is True
        connection = store.storage.connection
        row = connection.execute(
            "SELECT pending, watermark FROM mailbox_pending_counts WHERE identity = 'P/reviewer'"
        ).fetchone()
        assert row is not None
        connection.execute("DELETE FROM mailbox_pending_counts WHERE identity = 'P/reviewer'")
        connection.execute(
            "INSERT INTO mailbox_pending_counts (identity, pending, watermark) VALUES "
            "('P/reviewer', ?, ?)",
            (int(row[0]), int(row[1])),
        )
        connection.commit()
    finally:
        store.close()
    reopened = EventStore(path)
    try:
        restored = MailboxPendingTracker(reopened)
        assert "P/reviewer" not in restored.known_identities
        assert "role:P/reviewer" in restored.known_identities
    finally:
        reopened.close()


def test_random_chats_acknowledgements_and_deletes_match_the_scan(tmp_path: Path) -> None:
    rng = random.Random(20261116)
    for trial in range(8):
        store = EventStore(tmp_path / f"trial-{trial}.db")
        try:
            _append_random(store, rng)
            if rng.random() < 0.5:
                _delete_one_chat(store, rng)
            tracker = MailboxPendingTracker(store)
            _acknowledge_and_delete(store, tracker, rng)
            _assert_matches(store, tracker)
        finally:
            store.close()
        reopened = EventStore(tmp_path / f"trial-{trial}.db")
        try:
            _assert_matches(reopened, MailboxPendingTracker(reopened))
        finally:
            reopened.close()


def _append_random(store: EventStore, rng: random.Random) -> None:
    for index in range(24):
        target = rng.choice(_TARGETS)
        sender = rng.choice(_SENDERS)
        if index % 11 == 0:
            record_chat(
                store,
                {
                    "sender": sender,
                    "target": target,
                    "type": "chat",
                    "payload": "relayed",
                    "forwarded_from": "seat@OTHER",
                    "forward_id": f"relay-{index}",
                    **({"channel": "ops"} if index % 17 == 0 else {}),
                },
            )
            continue
        payload: dict[str, Any] = {
            "sender": sender,
            "target": target,
            "type": "chat",
            "payload": f"n{index}",
        }
        if index % 13 == 0:
            payload["channel"] = "ops"
        store.append(EventKind.CHAT, payload)
    store.append("claim", {"n": 1})


def _delete_one_chat(store: EventStore, rng: random.Random) -> None:
    chats = [event.seq for event in store.read_since(0) if event.kind == EventKind.CHAT]
    if chats:
        store.delete([rng.choice(chats)])


def _acknowledge_and_delete(
    store: EventStore, tracker: MailboxPendingTracker, rng: random.Random
) -> None:
    chats = [event.seq for event in store.read_since(0) if event.kind == EventKind.CHAT]
    if not chats:
        return
    tracker.acknowledge(rng.choice(_SENDERS), rng.choice(chats), roles=("P/reviewer",))
    store.delete([rng.choice(chats)])


@pytest.mark.skipif(not sqlcipher_available(), reason="sqlcipher3 not installed")
def test_conversion_copies_a_finished_layout(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    plain = tmp_path / "plain.db"
    encrypted = tmp_path / "enc.db"
    key = generate_key_file(tmp_path / "hub.key")
    source = EventStore(plain)
    _chat(source, target="PROJ/BOB")
    MailboxPendingTracker(source)
    copied = source.storage.connection.execute(
        "SELECT COUNT(*) FROM mailbox_address_hits"
    ).fetchone()
    source.close()
    assert migrate_plaintext_to_sqlcipher(plain, encrypted, key_file=key)["rows"] == 1
    opened = EventStore(encrypted, key_file=key)
    try:
        assert layout_version(opened.storage.connection) == 1
        caplog.set_level(logging.INFO, logger="synapse.hub")
        tracker = MailboxPendingTracker(opened)
        assert "mailbox pending layout walk started" not in caplog.text
        assert tracker.pending_count("PROJ/BOB") == 1
        assert copied is not None and copied[0] == 1
        reached = opened.storage.connection.execute(
            "SELECT value FROM json_each(?)",
            ('["PROJ/BOB"]',),
        ).fetchone()
        assert reached is not None and reached[0] == "PROJ/BOB"
        assert count_between(opened.storage.connection, "PROJ/BOB", 1, None) == 1
    finally:
        opened.close()


@pytest.mark.skipif(not sqlcipher_available(), reason="sqlcipher3 not installed")
def test_conversion_leaves_an_unprojected_store_to_walk(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    plain = tmp_path / "plain.db"
    encrypted = tmp_path / "enc.db"
    key = generate_key_file(tmp_path / "hub.key")
    source = EventStore(plain)
    _chat(source, target="PROJ/BOB,PROJ")
    source.close()
    migrate_plaintext_to_sqlcipher(plain, encrypted, key_file=key)
    opened = EventStore(encrypted, key_file=key)
    try:
        assert layout_version(opened.storage.connection) == 0
        caplog.set_level(logging.INFO, logger="synapse.hub")
        tracker = MailboxPendingTracker(opened)
        assert "mailbox pending layout walk started" in caplog.text
        assert tracker.pending_count("PROJ/BOB") == 1
        assert layout_version(opened.storage.connection) == 1
    finally:
        opened.close()


async def test_a_cold_count_answers_when_the_chat_journal_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cold mailbox still answers after the chat journal refuses further reads.

    The startup walk may read the journal. ``P/ann`` is absent from that
    projection: only the bare project was addressed. Once the tracker exists,
    a cold snapshot, a cold pending count, and a who request must not read it.
    """
    store = EventStore(tmp_path / "hub.db")
    hub: SynapseHub | None = None
    try:
        _chat(store, sender="PEER", target="P")
        _chat(store, sender="PEER", target="P")
        hub = SynapseHub(journal=store, anti_rollback_checkpoint=False, hub_id="cold-count")
        assert "P/ann" not in hub.mailbox_pending.known_identities

        def _refuse_journal_read(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("chat journal read")

        monkeypatch.setattr(EventStore, "read_window", _refuse_journal_read)
        monkeypatch.setattr(EventStore, "iter_events", _refuse_journal_read)
        tracker = hub.mailbox_pending
        counts = tracker.snapshot(("P/ann",), lambda _name: ())
        assert counts is not None
        assert counts["P/ann"] == 2
        assert counts["P"] == 2
        assert tracker.pending_count("P/ann") == 2
        async with running_hub(hub) as (_serving, uri):
            async with connect(uri) as websocket:
                await read_until_type(websocket, "welcome")
                await websocket.send(json.dumps({"sender": "SEAT", "type": "who_request"}))
                who = await read_until_type(websocket, "who_snapshot")
        assert who["mailbox_pending"]["P/ann"] == 2
        assert who["mailbox_pending"]["P"] == 2
    finally:
        if hub is not None:
            hub.close()
        store.close()


def _raw_chat(connection: Any, target: str = "PROJ/BOB") -> None:
    connection.execute(
        "INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)",
        (
            0.0,
            "chat",
            json.dumps({"sender": "PEER", "target": target, "type": "chat", "payload": "raw"}),
        ),
    )


def test_raw_inserts_are_counted_when_the_store_reopens(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "hub.db"
    store = EventStore(path)
    try:
        _chat(store, target="PROJ/BOB")
        MailboxPendingTracker(store)
        _raw_chat(store.storage.connection)
        _raw_chat(store.storage.connection)
        store.storage.connection.commit()
    finally:
        store.close()
    reopened = EventStore(path)
    try:
        caplog.set_level(logging.INFO, logger="synapse.hub")
        tracker = MailboxPendingTracker(reopened)
        assert "journal changed outside this layout" in caplog.text
        counted = _historical_counts(
            reopened,
            ("PROJ/BOB",),
            {"PROJ/BOB": tracker.watermark_for("PROJ/BOB")},
        )
        assert tracker.pending_count("PROJ/BOB") == counted["PROJ/BOB"] == 3
    finally:
        reopened.close()


def test_a_raw_delete_is_counted_when_the_store_reopens(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "hub.db"
    store = EventStore(path)
    try:
        first = _chat(store)
        _chat(store)
        MailboxPendingTracker(store)
        store.storage.connection.execute("DELETE FROM events WHERE seq = ?", (first,))
        store.storage.connection.commit()
    finally:
        store.close()
    reopened = EventStore(path)
    try:
        caplog.set_level(logging.INFO, logger="synapse.hub")
        tracker = MailboxPendingTracker(reopened)
        assert "journal changed outside this layout" in caplog.text
        counted = _historical_counts(
            reopened,
            ("PROJ/BOB",),
            {"PROJ/BOB": tracker.watermark_for("PROJ/BOB")},
        )
        assert tracker.pending_count("PROJ/BOB") == counted["PROJ/BOB"] == 1
    finally:
        reopened.close()


def test_a_clean_reopen_does_not_walk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "hub.db"
    store = EventStore(path)
    try:
        _chat(store, target="PROJ/BOB")
        MailboxPendingTracker(store)
    finally:
        store.close()
    reopened = EventStore(path)
    try:

        def _refuse_journal_read(*_args: object, **_kwargs: object) -> None:
            raise RuntimeError("walk")

        monkeypatch.setattr(reopened, "read_window", _refuse_journal_read)
        caplog.set_level(logging.INFO, logger="synapse.hub")
        tracker = MailboxPendingTracker(reopened)
        assert tracker.pending_count("PROJ/BOB") == 1
        assert "journal changed outside this layout" not in caplog.text
        assert "mailbox pending layout walk started" not in caplog.text
    finally:
        reopened.close()


def test_a_layout_row_without_extent_columns_is_projected_again(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "hub.db"
    store = EventStore(path)
    try:
        _chat(store, target="PROJ/BOB")
        _chat(store, target="PROJ/BOB")
        MailboxPendingTracker(store)
    finally:
        store.close()
    raw = sqlite3.connect(path)
    raw.execute("ALTER TABLE mailbox_pending_layout RENAME TO mailbox_pending_layout_old")
    raw.execute("CREATE TABLE mailbox_pending_layout (version INTEGER NOT NULL)")
    raw.execute(
        "INSERT INTO mailbox_pending_layout (version) "
        "SELECT version FROM mailbox_pending_layout_old"
    )
    raw.execute("DROP TABLE mailbox_pending_layout_old")
    raw.commit()
    raw.close()
    reopened = EventStore(path)
    try:
        columns = {
            str(row[1])
            for row in reopened.storage.connection.execute(
                "PRAGMA table_info(mailbox_pending_layout)"
            )
        }
        assert {"projected_through", "chat_rows"} <= columns
        caplog.set_level(logging.INFO, logger="synapse.hub")
        tracker = MailboxPendingTracker(reopened)
        assert "journal changed outside this layout" in caplog.text
        counted = _historical_counts(
            reopened,
            ("PROJ/BOB",),
            {"PROJ/BOB": tracker.watermark_for("PROJ/BOB")},
        )
        assert tracker.pending_count("PROJ/BOB") == counted["PROJ/BOB"] == 2
    finally:
        reopened.close()


_TEXT_THROUGH = ("UPDATE mailbox_pending_layout SET projected_through = 'damaged'",)
_TEXT_CHAT_ROWS = ("UPDATE mailbox_pending_layout SET chat_rows = 'damaged'",)
_NO_EXTENT_COLUMNS = (
    "ALTER TABLE mailbox_pending_layout RENAME TO mailbox_pending_layout_old",
    "CREATE TABLE mailbox_pending_layout (version INTEGER NOT NULL)",
    "INSERT INTO mailbox_pending_layout (version) SELECT version FROM mailbox_pending_layout_old",
    "DROP TABLE mailbox_pending_layout_old",
)


def _projected_store(path: Path) -> int:
    store = EventStore(path)
    try:
        seq = _chat(store, target="PROJ/BOB")
        MailboxPendingTracker(store)
    finally:
        store.close()
    return seq


@pytest.mark.parametrize(
    "damage", [_TEXT_THROUGH, _TEXT_CHAT_ROWS], ids=["projected-through", "chat-rows"]
)
def test_a_stored_extent_that_is_not_an_integer_is_projected_again(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, damage: tuple[str, ...]
) -> None:
    path = tmp_path / "hub.db"
    seq = _projected_store(path)
    raw = sqlite3.connect(path)
    for statement in damage:
        raw.execute(statement)
    raw.commit()
    raw.close()
    reopened = EventStore(path)
    try:
        caplog.set_level(logging.INFO, logger="synapse.hub")
        tracker = MailboxPendingTracker(reopened)
        assert "journal changed outside this layout" in caplog.text
        assert tracker.pending_count("PROJ/BOB") == 1
        stored = reopened.storage.connection.execute(
            "SELECT projected_through, chat_rows FROM mailbox_pending_layout"
        ).fetchall()
        assert stored == [(seq, 1)]
    finally:
        reopened.close()


@pytest.mark.parametrize(
    "damage", [_NO_EXTENT_COLUMNS, _TEXT_THROUGH], ids=["no-extent-columns", "text-extent"]
)
def test_a_copy_without_a_usable_source_extent_is_projected_again(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, damage: tuple[str, ...]
) -> None:
    plain = tmp_path / "plain.db"
    converted = tmp_path / "converted.db"
    seq = _projected_store(plain)
    source = sqlite3.connect(plain)
    destination = sqlite3.connect(converted)
    try:
        for statement in damage:
            source.execute(statement)
        source.commit()
        source.backup(destination)
        destination.execute("DROP TABLE mailbox_address_hits")
        destination.execute("DROP TABLE mailbox_pending_counts")
        destination.execute("DROP TABLE mailbox_pending_layout")
        assert copy_mailbox_layout(source, destination)
        destination.commit()
        assert destination.execute(
            "SELECT version, projected_through, chat_rows FROM mailbox_pending_layout"
        ).fetchall() == [(1, 0, 0)]
        assert destination.execute("SELECT seq, address FROM mailbox_address_hits").fetchall() == [
            (seq, "PROJ/BOB")
        ]
    finally:
        source.close()
        destination.close()
    opened = EventStore(converted)
    try:
        caplog.set_level(logging.INFO, logger="synapse.hub")
        tracker = MailboxPendingTracker(opened)
        assert "journal changed outside this layout" in caplog.text
        assert tracker.pending_count("PROJ/BOB") == 1
    finally:
        opened.close()


def _counter_names(store: EventStore) -> set[str]:
    return {
        str(row[0])
        for row in store.storage.connection.execute("SELECT identity FROM mailbox_pending_counts")
    }


def test_a_waiter_counter_is_pruned_once_and_a_restart_does_not_write_it_back(
    tmp_path: Path,
) -> None:
    """A historical mention and a stale row clear once; snapshot does not restore them."""
    path = tmp_path / "hub.db"
    owner = "SYNAPSE-CHANNEL/worker-1"
    sidecar = f"{owner}-rx"
    pane = f"{owner}-pane-rx"
    release = f"{owner}-release-rx"
    store = EventStore(path)
    try:
        _chat(store, target=owner)
        _chat(store, target=sidecar)
        _chat(store, target="SYNAPSE-CHANNEL")
        store.append(
            EventKind.CHAT,
            {
                "sender": "PEER",
                "target": "SYNAPSE-CHANNEL",
                "type": "chat",
                "payload": "channel",
                "channel": "room",
            },
        )
        _chat(store, target="SYNAPSE-CHANNEL/*")
        MailboxPendingTracker(store)
    finally:
        store.close()
    raw = sqlite3.connect(path)
    raw.execute(
        "INSERT INTO mailbox_pending_counts (identity, pending, watermark) VALUES (?, 50, 0)",
        (sidecar,),
    )
    raw.execute(
        "INSERT INTO mailbox_pending_counts (identity, pending, watermark) VALUES (?, 7, 0)",
        (pane,),
    )
    raw.execute(
        "INSERT INTO mailbox_pending_counts (identity, pending, watermark) VALUES (?, 3, 0)",
        (release,),
    )
    raw.commit()
    raw.close()
    opened = EventStore(path)
    try:
        tracker = MailboxPendingTracker(opened)
        counts = tracker.snapshot((sidecar, pane, owner), lambda _name: ())
        assert sidecar not in _counter_names(opened)
        assert pane not in _counter_names(opened)
        assert release in _counter_names(opened)
        assert counts is not None
        assert sidecar not in counts
        assert counts[owner] == 2
        assert tracker.pending_count(sidecar) == 0
        assert sidecar not in _counter_names(opened)
        assert layout_version(opened.storage.connection) == 1
    finally:
        opened.close()
    again = EventStore(path)
    try:
        before = again.storage.connection.total_changes
        MailboxPendingTracker(again)
        assert again.storage.connection.total_changes == before
        assert sidecar not in _counter_names(again)
        assert pane not in _counter_names(again)
        assert layout_version(again.storage.connection) == 1
    finally:
        again.close()


def test_mail_to_send_sidecars_routes_to_owning_mailbox_in_reads_and_counts(
    tmp_path: Path,
) -> None:
    """Mail to ``<seat>-tx``, ``<project>-tx``, and ``<role>-tx`` routes to its owner."""
    assert send_target_part("P/agent-1-tx") == "P/agent-1"
    assert send_target_part("P-tx") == "P"
    assert send_target_part("-tx") == "-tx"
    assert send_target_part("P/-tx") == "P/-tx"
    assert send_target_part("P/agent-1 -tx") == "P/agent-1 -tx"
    assert send_target_part("P/agent-1-tx@hub2") == "P/agent-1-tx@hub2"
    assert send_target_part("P/agent-*-tx") == "P/agent-*-tx"

    assert is_recipient("P/agent-1-tx", "P/agent-1")
    assert not is_recipient("P/agent-1-tx", "P/agent-2")
    assert is_recipient("P-tx", "P/agent-1")
    assert is_directed("P/agent-1-tx", "P/agent-1")
    assert not is_directed("P-tx", "P/agent-1")
    assert is_directed("P-tx", "P")
    assert addresses_role("P/coord-tx", "P/coord")
    assert is_recipient("P/coord-tx", "P/agent-1", roles=("P/coord",))
    assert is_directed("P/coord-tx", "P/agent-1", roles=("P/coord",))
    assert pending_in_mailbox({"sender": "PEER", "target": "P/agent-1-tx"}, "P/agent-1")
    assert pending_in_mailbox({"sender": "PEER", "target": "P/coord-tx"}, "role:P/coord")

    path = tmp_path / "tx_routing.db"
    owner = "P/agent-1"
    tx = f"{owner}-tx"
    role = "P/coord"
    role_key = f"role:{role}"
    role_tx = f"{role_key}-tx"
    store = EventStore(path)
    try:
        seq_proj = _chat(store, sender="PEER", target="P-tx")
        seq_seat = _chat(store, sender="PEER", target=tx)
        seq_dedup = _chat(store, sender="PEER", target=f"{owner},{tx}")
        seq_glob_dedup = _chat(store, sender="PEER", target=f"P/agent-?,{tx}")
        seq_role = _chat(store, sender="PEER", target=f"{role}-tx")
        seq_rx_tx = _chat(store, sender="PEER", target=f"{owner}-rx-tx")
        assert seq_rx_tx > 0

        tracker = MailboxPendingTracker(store)
        tracker.learn_roles((role, f"{owner}-tx"))
        tracker.advance(tx, seq_seat, source="test")
        counts = tracker.snapshot((tx,), lambda _name: ())
        assert counts is not None
        assert tx not in counts
        assert role_tx not in counts
        assert "P-tx" not in counts
        assert counts[owner] == 4  # seq_proj, seq_seat, seq_dedup (once), seq_glob_dedup (once)
        assert counts[role_key] == 1
        assert tracker.pending_count(tx) == 0
        assert tracker.pending_count(role_tx) == 0
        assert count_between(store.storage.connection, tx, 1, None) == 0
        assert tx not in _counter_names(store)
        assert role_tx not in _counter_names(store)
        assert "P-tx" not in _counter_names(store)

        # Reads match counts: pending_chats returns every routed -tx message for the seat & role.
        seat_chats, _ = tracker.pending_chats(owner, through_seq=store.max_seq(), limit=20)
        assert [event.seq for event in seat_chats] == [
            seq_proj,
            seq_seat,
            seq_dedup,
            seq_glob_dedup,
        ]
        role_chats, _ = tracker.pending_chats(role_key, through_seq=store.max_seq(), limit=20)
        assert [event.seq for event in role_chats] == [seq_role]

        # Live append & delete targeting <seat>-tx update the owner's stored counter in place.
        seq_live = _chat(store, sender="PEER", target=tx)
        tracker.observe_chat(seq_live, {"sender": "PEER", "target": tx})
        assert tracker.pending_count(owner) == 5
        assert store.delete((seq_live,)) == 1

        # Acknowledging drains the routed -tx mail cleanly.
        assert tracker.acknowledge(owner, seq_glob_dedup)
        assert tracker.pending_count(owner) == 0
        assert tracker.acknowledge(owner, seq_role, roles=(role,))
        assert tracker.pending_count(role_key) == 0
    finally:
        store.close()


def test_stale_tx_counters_prune_refresh_owner_counts_and_restart_writes_nothing(
    tmp_path: Path,
) -> None:
    """Upgrading a store prunes stale ``-tx`` counters, refreshes owners, and stays quiet."""
    path = tmp_path / "legacy_tx_upgrade.db"
    owner = "P/agent-1"
    tx = f"{owner}-tx"
    owner_no_tx_counter = "P/agent-2"
    role = "P/coord"
    role_key = f"role:{role}"
    role_tx = f"{role_key}-tx"
    store = EventStore(path)
    try:
        _chat(store, sender="PEER", target=owner)
        _chat(store, sender="PEER", target=tx)
        _chat(store, sender="PEER", target="P-tx")
        _chat(store, sender="PEER", target=f"{role}-tx")
        seq_no_counter = _chat(store, sender="PEER", target=f"{owner_no_tx_counter}-tx")
        _chat(store, sender="PEER", target="P/agent-?-tx")
        tracker = MailboxPendingTracker(store)
        tracker.learn_roles((role,))
        tracker.snapshot((owner, owner_no_tx_counter), lambda _name: (role,))
    finally:
        store.close()

    # Simulate a pre-upgrade hub.db where owner counters omitted -tx hits, P/agent-2-tx
    # has hits without any -tx counter row, and stale -tx rows exist elsewhere.
    raw = sqlite3.connect(path)
    raw.execute(
        "UPDATE mailbox_pending_counts SET pending = 1 WHERE identity = ?",
        (owner,),
    )
    raw.execute(
        "UPDATE mailbox_pending_counts SET pending = 0 WHERE identity IN (?, ?)",
        (owner_no_tx_counter, role_key),
    )
    raw.execute(
        "INSERT OR REPLACE INTO mailbox_pending_counts (identity, pending, watermark) "
        "VALUES (?, 42, 0), (?, 7, 0), (?, 19, 0), (?, 5, 0), (?, 2, 0)",
        (tx, "P-tx", role_tx, f"{owner}-rx-tx", "P/ghost-tx"),
    )
    raw.commit()
    raw.close()

    opened = EventStore(path)
    try:
        tracker = MailboxPendingTracker(opened)
        names = _counter_names(opened)
        assert tx not in names
        assert "P-tx" not in names
        assert role_tx not in names
        assert f"{owner}-rx-tx" not in names
        assert owner in names
        assert tracker.pending_count(owner) == 3  # owner + tx + P-tx
        assert tracker.pending_count(owner_no_tx_counter) == 2  # P/agent-2-tx + P-tx
        assert tracker.pending_count(role_key) == 1
        assert layout_version(opened.storage.connection) == 1
    finally:
        opened.close()

    # Second open (restart) must perform zero writes, and acknowledging P/agent-2 drains cleanly.
    again = EventStore(path)
    try:
        before = again.storage.connection.total_changes
        tracker = MailboxPendingTracker(again)
        assert again.storage.connection.total_changes == before
        assert tracker.pending_count(owner) == 3
        assert tracker.pending_count(owner_no_tx_counter) == 2
        assert tracker.pending_count(role_key) == 1
        assert layout_version(again.storage.connection) == 1
        assert tracker.acknowledge(owner_no_tx_counter, seq_no_counter)
        assert tracker.pending_count(owner_no_tx_counter) == 0
    finally:
        again.close()
