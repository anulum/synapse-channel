# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — append-only SQLite event store for durable hub state
"""EventMaintenance implementation for the existing EventStore facade."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from typing import Any

from synapse_channel.core.mailbox_pending_layout import record_deleted_sequences
from synapse_channel.core.persistence_connection import StoreConnection

logger = logging.getLogger("synapse_channel.core.persistence")
_PRESENT_CHUNK = 400


class EventMaintenance:
    """Own this table family under the shared connection and lock.

    The constructor binds the existing owner connection without opening a
    second one.
    """

    def __init__(self, storage: StoreConnection) -> None:
        self.storage = storage

    def delete(self, seqs: Iterable[int]) -> int:
        """Delete the events with these sequence numbers; return how many were removed.

        A maintenance primitive for retention/compaction
        (:mod:`synapse_channel.core.compaction`). A deleted sequence is never
        reused — the ``AUTOINCREMENT`` primary key only ever increases — so a
        downstream :meth:`read_since` cursor stays correct across a compaction: a
        removed sequence simply becomes a gap the cursor walks past. The delete
        commits at ``NORMAL`` durability; a delete lost to an OS crash is harmless
        because re-running compaction removes the same rows again.

        Parameters
        ----------
        seqs : Iterable[int]
            Sequence numbers to remove; an empty iterable is a no-op. A number
            named twice is deleted and counted once.

        Returns
        -------
        int
            The number of rows actually deleted.
        """
        seq_list = list(dict.fromkeys(int(s) for s in seqs))
        if not seq_list:
            return 0
        sql = (
            "DELETE FROM events WHERE seq = ? AND kind <> 'protected_write' AND "
            "substr(kind, 1, 16) <> 'protected_write_' AND NOT (kind IN ('claim', "
            "'task_update', 'checkpoint', 'handoff', 'release') AND EXISTS (SELECT "
            "1 FROM events AS protected_history WHERE protected_history.kind = "
            "'protected_write' OR protected_history.kind GLOB "
            "'protected_write_*'))"
        )
        if self.storage.has_aef_outbox:
            sql += (
                " AND NOT EXISTS (SELECT 1 FROM aef_outbox WHERE legacy_seq = "
                "events.seq AND receipt_id IS "
                "NULL)"
            )
        sql += (
            " AND NOT EXISTS (SELECT 1 FROM operations WHERE events.seq BETWEEN "
            "operations.first_event_seq AND "
            "operations.commit_seq)"
        )
        with self.storage.lock:
            removed = _removed_sequences(self.storage.connection, seq_list, sql)
            record_deleted_sequences(self.storage.connection, removed)
            self.storage.connection.commit()
        return len(removed)

    def vacuum(self) -> None:
        """Reclaim free pages left by deletes, shrinking the database file on disk.

        A ``DELETE`` marks pages free for reuse but does not return them to the
        filesystem, so a large retention sweep leaves the file the same size until
        ``VACUUM`` rewrites the database to release the free pages. It rewrites the
        whole database, so call it from a maintenance path, not the hot loop.
        """
        with self.storage.lock:
            self.storage.connection.commit()
            self.storage.connection.execute("VACUUM")

    def sync_durable_tip(self, *, path: str, wait: bool = True) -> int | None:
        """Flush committed WAL frames to the main database file and return durable ``max_seq``.

        Serialised under ``self.storage.lock`` so no append on this store can
        interleave between reading the committed tip and running the WAL
        checkpoint. Raises connection durability to ``FULL`` for the checkpoint
        and restores ``NORMAL`` afterward.

        Parameters
        ----------
        path : str
            Database path owned by the store; ``":memory:"`` has no WAL to sync.
        wait : bool, default=True
            When ``True`` (default), run ``PRAGMA wal_checkpoint(FULL)`` which
            waits up to ``busy_timeout`` for brief readers. When ``False``, run
            non-blocking ``PRAGMA wal_checkpoint(PASSIVE)`` for periodic loops.

        Returns
        -------
        int | None
            Highest committed event sequence durably present in the main
            database file, or ``None`` if an active reader prevented all WAL
            frames from being checkpointed.
        """
        with self.storage.lock:
            tip_seq = _max_event_seq(self.storage.connection)
            if path.startswith(":memory:"):
                return tip_seq
            self.storage.connection.commit()
            checkpoint_sql = (
                "PRAGMA wal_checkpoint(FULL)" if wait else "PRAGMA wal_checkpoint(PASSIVE)"
            )
            self.storage.connection.execute("PRAGMA synchronous=FULL")
            try:
                row = self.storage.connection.execute(checkpoint_sql).fetchone()
            finally:
                self.storage.restore_normal(committed=True)
            if row is None:
                return None
            busy, log, checkpointed = int(row[0]), int(row[1]), int(row[2])
            if busy != 0 or (log >= 0 and checkpointed < log):
                return None
            return tip_seq


def _max_event_seq(connection: Any) -> int:
    """Return the highest committed event sequence on ``connection``, or ``0``."""
    row = connection.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()
    return 0 if row is None or row[0] is None else int(row[0])


def _removed_sequences(connection: Any, seqs: list[int], sql: str) -> list[int]:
    """Return the sequence numbers ``sql`` actually removed."""
    before = _present_sequences(connection, seqs)
    connection.executemany(sql, ((seq,) for seq in seqs))
    after = _present_sequences(connection, seqs)
    return [seq for seq in seqs if seq in before and seq not in after]


def _present_sequences(connection: Any, seqs: list[int]) -> set[int]:
    """Return which of ``seqs`` are still rows in ``events``."""
    found: set[int] = set()
    for start in range(0, len(seqs), _PRESENT_CHUNK):
        chunk = seqs[start : start + _PRESENT_CHUNK]
        rows = connection.execute(
            "SELECT seq FROM events WHERE seq IN (SELECT value FROM json_each(?))",
            (json.dumps(chunk),),
        ).fetchall()
        found.update(int(row[0]) for row in rows)
    return found
