# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — existing event-store table schemas
"""Create existing table families without committing or backfilling their contents."""

from __future__ import annotations

from typing import Any

EVENT_KIND_INDEX = "events_kind_seq_ts_idx"
"""Name of the index over every event's kind; a log of an older release lacks it."""


def create_row_mac_index(connection: Any) -> None:
    """Index authenticated rows after the owner has installed the MAC column.

    Parameters
    ----------
    connection : Any
        The owner's existing DB-API connection. This additive index makes
        read-only authentication-enrollment probes independent of journal size.
    """
    connection.execute(
        "CREATE INDEX IF NOT EXISTS event_row_mac_idx ON events(mac) WHERE mac IS NOT NULL"
    )


def create_delivery_replay_index(connection: Any) -> None:
    """Index version-three delivery events so startup replay audit skips unrelated rows.

    Parameters
    ----------
    connection : Any
        The owner's existing DB-API connection. The partial predicate matches
        :func:`~synapse_channel.core.delivery_replay.verify_delivery_replay`
        literally so SQLite uses this index instead of scanning ``events``.
    """
    connection.execute(
        "CREATE INDEX IF NOT EXISTS events_delivery_intent_kind_seq_idx "
        "ON events(kind, seq) WHERE kind IN ("
        "'delivery_cancel_requested', "
        "'delivery_intent_accepted', "
        "'delivery_intent_queued', "
        "'delivery_intent_transition', "
        "'delivery_receiving_hub_bound')"
    )


def create_receipt_backfill_index(connection: Any) -> None:
    """Index delivery-receipt events so startup watermark backfill skips unrelated rows.

    Parameters
    ----------
    connection : Any
        The owner's existing DB-API connection. The partial predicate matches
        :meth:`~synapse_channel.core.persistence_receipts.ReceiptTable.backfill`
        literally so SQLite uses this index instead of scanning ``events``.
    """
    connection.execute(
        "CREATE INDEX IF NOT EXISTS events_delivery_receipt_kind_seq_idx "
        "ON events(kind, seq) WHERE kind IN ("
        "'delivery_receipt_deferred', "
        "'delivery_receipt_expired', "
        "'delivery_receipt_immediate', "
        "'delivery_receipt_requested')"
    )


def create_event_schema(connection: Any) -> None:
    """Create the append-only event table without changing transaction ownership.

    Parameters
    ----------
    connection : Any
        The owner's existing SQLite or SQLCipher DB-API connection.
    """
    connection.execute(
        "CREATE TABLE IF NOT EXISTS events ("
        "seq INTEGER PRIMARY KEY AUTOINCREMENT, "
        "ts REAL NOT NULL, "
        "kind TEXT NOT NULL, "
        "payload TEXT NOT NULL)"
    )


def create_event_kind_index(connection: Any) -> None:
    """Index events by kind so that a read of chosen kinds skips the rest of the log.

    Parameters
    ----------
    connection : Any
        The owner's existing DB-API connection. A log of an older release gets
        the index at its next writable open, which reads the whole log once.
        The timestamp column lets the log metrics be answered without a payload.
    """
    connection.execute(f"CREATE INDEX IF NOT EXISTS {EVENT_KIND_INDEX} ON events(kind, seq, ts)")


def create_operation_schema(connection: Any) -> None:
    """Create the keyed operation and evidence-outbox tables in their original order.

    Parameters
    ----------
    connection : Any
        The owner's DB-API connection; no commit is performed here.
    """
    connection.execute(
        "CREATE TABLE IF NOT EXISTS operations ("
        "operation_key TEXT PRIMARY KEY, "
        "request_digest TEXT NOT NULL, "
        "response_json TEXT NOT NULL, "
        "response_sha256 TEXT NOT NULL, "
        "first_event_seq INTEGER NOT NULL, "
        "commit_seq INTEGER NOT NULL, "
        "committed_at REAL NOT NULL)"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS operation_outbox ("
        "operation_key TEXT PRIMARY KEY, "
        "intent_json TEXT NOT NULL, "
        "receipt_id TEXT, "
        "FOREIGN KEY(operation_key) REFERENCES operations(operation_key))"
    )


def create_receipt_schema(connection: Any) -> None:
    """Create receipt aggregates and their notification outbox before legacy backfill.

    Parameters
    ----------
    connection : Any
        The owner's DB-API connection; backfill and commit remain with the owner.
    """
    connection.execute(
        "CREATE TABLE IF NOT EXISTS delivery_receipts ("
        "message_seq INTEGER PRIMARY KEY, "
        "sender TEXT NOT NULL, "
        "target TEXT NOT NULL, "
        "message_id INTEGER NOT NULL, "
        "client_msg_id TEXT NOT NULL, "
        "state TEXT NOT NULL, "
        "delivered INTEGER, "
        "deferred INTEGER NOT NULL, "
        "acked_by TEXT NOT NULL, "
        "updated_event_seq INTEGER NOT NULL, "
        "FOREIGN KEY(message_seq) REFERENCES events(seq), "
        "FOREIGN KEY(updated_event_seq) REFERENCES events(seq))"
    )
    connection.execute(
        "CREATE TABLE IF NOT EXISTS delivery_receipt_outbox ("
        "notification_id TEXT PRIMARY KEY, "
        "message_seq INTEGER NOT NULL, "
        "phase TEXT NOT NULL, "
        "sender TEXT NOT NULL, "
        "frame_json TEXT NOT NULL, "
        "attempts INTEGER NOT NULL DEFAULT 0, "
        "delivered_at REAL, "
        "created_at REAL, "
        "retired_at REAL, "
        "retired_reason TEXT, "
        "FOREIGN KEY(message_seq) REFERENCES delivery_receipts(message_seq))"
    )
    outbox_columns = {
        str(row[1]) for row in connection.execute("PRAGMA table_info(delivery_receipt_outbox)")
    }
    if "created_at" not in outbox_columns:
        connection.execute("ALTER TABLE delivery_receipt_outbox ADD COLUMN created_at REAL")
    if "retired_at" not in outbox_columns:
        connection.execute("ALTER TABLE delivery_receipt_outbox ADD COLUMN retired_at REAL")
    if "retired_reason" not in outbox_columns:
        connection.execute("ALTER TABLE delivery_receipt_outbox ADD COLUMN retired_reason TEXT")
    connection.execute(
        "CREATE INDEX IF NOT EXISTS delivery_receipt_outbox_pending_idx "
        "ON delivery_receipt_outbox(sender, delivered_at)"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS delivery_receipt_outbox_waiting_idx "
        "ON delivery_receipt_outbox(sender, created_at) "
        "WHERE delivered_at IS NULL AND retired_at IS NULL"
    )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS delivery_receipt_outbox_unseeded_idx "
        "ON delivery_receipt_outbox(notification_id) "
        "WHERE created_at IS NULL"
    )


def create_aef_schema(connection: Any) -> None:
    """Create the existing AEF outbox only after its kinds have been enrolled.

    Parameters
    ----------
    connection : Any
        The owner's DB-API connection; enrollment and commit remain with the owner.
    """
    connection.execute(
        "CREATE TABLE IF NOT EXISTS aef_outbox ("
        "legacy_seq INTEGER PRIMARY KEY, "
        "receipt_id TEXT UNIQUE, "
        "FOREIGN KEY(legacy_seq) REFERENCES events(seq))"
    )
