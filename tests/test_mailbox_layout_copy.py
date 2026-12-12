# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — mailbox recovery from a journal copied before projection
"""Exercise the row-copy API and the tracker against real SQLite stores."""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from synapse_channel.core.journal import EventKind, record_mailbox_watermark
from synapse_channel.core.mailbox_pending import MailboxPendingTracker
from synapse_channel.core.mailbox_pending_layout import (
    LAYOUT_VERSION,
    MailboxLayoutRefused,
    copy_mailbox_layout,
    layout_version,
)
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.persistence_schema import create_event_schema


@pytest.mark.parametrize("legacy", [False, True], ids=["empty-layout", "no-layout-table"])
def test_unprojected_copy_rebuilds_pending_mail_once(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, legacy: bool
) -> None:
    """Restore acknowledgements and delivery order even when no counts can be copied."""
    plain = tmp_path / "plain.db"
    converted = tmp_path / "converted.db"
    with EventStore(plain) as store:
        chat = {"sender": "P/sender", "target": "P/a", "type": "chat", "payload": "first"}
        seen = store.append(EventKind.CHAT, chat)
        record_mailbox_watermark(store, identity="P/a", through_seq=seen, source="cursor")
        store.append(EventKind.CHAT, dict(chat, target="P/b"))
        unread = store.append(EventKind.CHAT, dict(chat, payload="last"))
        assert layout_version(store.storage.connection) == 0

    with closing(sqlite3.connect(plain)) as source, closing(sqlite3.connect(converted)) as dest:
        if legacy:
            source.execute("DROP TABLE mailbox_pending_layout")
            source.commit()
        create_event_schema(dest)
        dest.executemany(
            "INSERT INTO events (seq, ts, kind, payload) VALUES (?, ?, ?, ?)",
            source.execute("SELECT seq, ts, kind, payload FROM events ORDER BY seq"),
        )
        dest.commit()
        source.execute("PRAGMA query_only = ON")
        dest.execute("PRAGMA query_only = ON")
        assert copy_mailbox_layout(source, dest) is False
        assert dest.execute("SELECT COUNT(*) FROM events").fetchone() == (4,)

    caplog.set_level(logging.INFO, logger="synapse.hub")
    for initial in (True, False):
        caplog.clear()
        with EventStore(converted) as reopened:
            tracker = MailboxPendingTracker(reopened)
            assert ("mailbox pending layout walk started" in caplog.text) is initial
            assert layout_version(reopened.storage.connection) == LAYOUT_VERSION
            assert tracker.known_identities == ("P/b", "P/a")
            assert tracker.watermark_for("P/a") == seen
            assert tracker.pending_count("P/a") == tracker.pending_count("P/b") == 1
            messages, _ = tracker.pending_chats("P/a", through_seq=unread, limit=10)
            assert [(event.seq, event.payload["payload"]) for event in messages] == [
                (unread, "last")
            ]


def test_unreadable_layout_cannot_replace_a_working_mailbox(tmp_path: Path) -> None:
    """Leave an existing projection intact for both future and malformed versions."""
    path = tmp_path / "destination.db"
    with EventStore(path) as store, closing(sqlite3.connect(":memory:")) as source:
        seq = store.append(EventKind.CHAT, {"sender": "P/a", "target": "P/b", "payload": "keep"})
        assert MailboxPendingTracker(store).pending_count("P/b") == 1
        destination = store.storage.connection
        destination.execute("PRAGMA query_only = ON")
        source.execute("CREATE TABLE mailbox_pending_layout (version INTEGER NOT NULL)")
        source.execute("INSERT INTO mailbox_pending_layout VALUES (?)", (LAYOUT_VERSION + 1,))
        assert copy_mailbox_layout(source, destination) is False
        source.execute("UPDATE mailbox_pending_layout SET version = 'damaged'")
        with pytest.raises(MailboxLayoutRefused, match="version is not an integer"):
            copy_mailbox_layout(source, destination)

    with EventStore(path) as reopened:
        tracker = MailboxPendingTracker(reopened)
        messages, _ = tracker.pending_chats("P/b", through_seq=seq, limit=1)
        assert [event.payload["payload"] for event in messages] == ["keep"]
