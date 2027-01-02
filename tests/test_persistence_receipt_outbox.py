# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — refusals of the receipt outbox and its reading of damaged rows
"""Waiting notices end only for a named reason, a named notice and a readable handover."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from synapse_channel.core.persistence import EventStore
from synapse_channel.core.persistence_receipt_outbox import RETIRED_REASON_MAILBOX_CLOSED
from test_undelivered_receipts import _seed_pending_receipt


def _waiting(path: Path) -> list[str]:
    """Return the senders of the notices that still wait, read from the file itself."""
    with closing(sqlite3.connect(path)) as observer:
        return [
            row[0]
            for row in observer.execute(
                "SELECT sender FROM delivery_receipt_outbox "
                "WHERE delivered_at IS NULL AND retired_at IS NULL ORDER BY sender"
            )
        ]


def test_an_end_needs_a_reason_and_a_notice(tmp_path: Path) -> None:
    """A refused or empty call ends nothing."""
    path = tmp_path / "hub.db"
    with closing(EventStore(path)) as store:
        _seq, notice = _seed_pending_receipt(store, sender="P/a", target="P/b", msg_id=1)
        for reason in ("", "  "):
            with pytest.raises(ValueError, match="reason must be a non-empty string"):
                store.retire_delivery_notification(notice, reason=reason)
            with pytest.raises(ValueError, match="reason must be a non-empty string"):
                store.retire_sender_delivery_notifications(["P/a"], reason=reason)
        with pytest.raises(ValueError, match="identity must be non-empty"):
            store.retire_delivery_notification("", reason="ended")
        with pytest.raises(ValueError, match="finite number"):
            store.retire_delivery_notification(notice, reason="ended", now=float("nan"))
        assert store.retire_sender_delivery_notifications([], reason="ended") == 0
        assert store.retire_sender_delivery_notifications(["", "  "], reason="ended") == 0
        assert _waiting(path) == ["P/a"]
        assert store.retire_delivery_notification(notice, reason="ended")
        assert not store.retire_delivery_notification(notice, reason="ended")
        assert _waiting(path) == []


def test_damaged_handovers_end_no_notice_and_hide_no_sound_one(tmp_path: Path) -> None:
    """A store with three unusable rows before a sound one still ends the closed seat's notice."""
    path = tmp_path / "hub.db"
    with closing(EventStore(path)) as store:
        for number, sender in enumerate(("P/closed", "P/open"), start=1):
            _seed_pending_receipt(
                store, sender=sender, target="P/b", msg_id=number, created_at=100.0
            )
    with closing(sqlite3.connect(path)) as writer, writer:
        writer.executemany(
            "INSERT INTO events (ts, kind, payload) VALUES (?, 'mailbox_handover', ?)",
            [(200.0, "{"), (200.0, '["P/open"]'), (200.0, '{"to": "P/open"}')],
        )
    EventStore(path).close()
    assert _waiting(path) == ["P/closed", "P/open"]
    with closing(sqlite3.connect(path)) as writer, writer:
        writer.execute(
            "INSERT INTO events (ts, kind, payload) VALUES (200.0, 'mailbox_handover', ?)",
            ('{"from": "P/closed"}',),
        )
    EventStore(path).close()
    assert _waiting(path) == ["P/open"]
    with closing(sqlite3.connect(path)) as observer:
        assert observer.execute(
            "SELECT retired_at, retired_reason FROM delivery_receipt_outbox "
            "WHERE sender = 'P/closed' AND retired_reason IS NOT NULL"
        ).fetchall() == [(200.0, RETIRED_REASON_MAILBOX_CLOSED)]
