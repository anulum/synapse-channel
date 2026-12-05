# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — durable counters for suppressed local seat-model refusals
"""Keep suppressed owner-local model refusals outside the immutable event stream."""

from __future__ import annotations

from synapse_channel.core.persistence_connection import StoreConnection
from synapse_channel.operations.seat_model_policy import Refusal

_SCHEMA = """
CREATE TABLE IF NOT EXISTS seat_model_refusal_counts (
    seat_ref TEXT NOT NULL,
    reason TEXT NOT NULL,
    refusal_seq INTEGER NOT NULL,
    suppressed INTEGER NOT NULL CHECK (typeof(suppressed) = 'integer' AND suppressed > 0),
    PRIMARY KEY (seat_ref, reason)
) WITHOUT ROWID
"""


def record_suppression(
    storage: StoreConnection, seat_ref: str, reason: Refusal, refusal_seq: int
) -> None:
    """Durably count a suppression against the refusal that opened its window."""
    with storage.lock:
        connection = storage.connection
        connection.execute("PRAGMA synchronous=FULL")
        committed = False
        try:
            with connection:
                connection.execute(_SCHEMA)
                connection.execute(
                    """
                    INSERT INTO seat_model_refusal_counts
                        (seat_ref, reason, refusal_seq, suppressed)
                    VALUES (?, ?, ?, 1)
                    ON CONFLICT (seat_ref, reason) DO UPDATE SET
                        suppressed = CASE
                            WHEN refusal_seq = excluded.refusal_seq THEN suppressed + 1
                            ELSE 1
                        END,
                        refusal_seq = excluded.refusal_seq
                    """,
                    (seat_ref, reason, refusal_seq),
                )
            committed = True
        finally:
            storage.restore_normal(committed)


def suppression_count(
    storage: StoreConnection, seat_ref: str, reason: Refusal, refusal_seq: int
) -> int:
    """Read the prior window's count, ignoring a counter already carried forward."""
    with storage.lock:
        storage.connection.execute(_SCHEMA)
        row = storage.connection.execute(
            """
            SELECT suppressed FROM seat_model_refusal_counts
            WHERE seat_ref = ? AND reason = ? AND refusal_seq = ?
            """,
            (seat_ref, reason, refusal_seq),
        ).fetchone()
    return 0 if row is None else int(row[0])
