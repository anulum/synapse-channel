# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — receipt-outbox lifecycle and open-time reconciliation helpers
"""Lifecycle retirement and idempotent open migration for ``delivery_receipt_outbox``."""

from __future__ import annotations

import math
import time
from collections.abc import Iterable
from typing import Any

from synapse_channel.core.finite_numbers import finite_float
from synapse_channel.core.persistence_connection import StoreConnection
from synapse_channel.core.protocol import loads_document
from synapse_channel.core.waiter_identity import (
    SEND_SIDECAR_SUFFIX,
    is_ephemeral_send_name,
)

RETIRED_REASON_SUPERSEDED = "superseded"
"""Reason stamped when a terminal receipt supersedes a waiting immediate notice."""

RETIRED_REASON_EPHEMERAL_SENDER = "ephemeral_sender"
"""Reason stamped for anonymous one-shot ``send-<pid>`` notices after disconnect."""

RETIRED_REASON_MAILBOX_CLOSED = "mailbox_closed"
"""Reason stamped when a mailbox handover or close ends the sender seat."""

RETIRED_REASON_SENDER_INACTIVE_TTL = "sender_inactive_ttl"
"""Reason stamped by offline compaction when a waiting notice exceeds the TTL."""


def _validate_reason(reason: str) -> str:
    """Return a stripped non-empty retirement reason or raise ``ValueError``."""
    cleaned = reason.strip() if isinstance(reason, str) else ""
    if not cleaned:
        raise ValueError("retirement reason must be a non-empty string")
    return cleaned


def _reference_time(now: float | None) -> float:
    """Return ``now`` as a finite epoch float, defaulting to ``time.time()``."""
    if now is None:
        return time.time()
    stamp = finite_float(now)
    if stamp is None:
        raise ValueError("retirement timestamp must be a finite number")
    return stamp


def retire_superseded_immediate(connection: Any, *, message_seq: int, stamp: float) -> None:
    """Retire any still-waiting immediate notice superseded by a terminal verdict."""
    connection.execute(
        (
            "UPDATE delivery_receipt_outbox "
            "SET retired_at = COALESCE(retired_at, ?), "
            "retired_reason = COALESCE(retired_reason, ?) "
            "WHERE message_seq = ? AND phase = 'immediate' "
            "AND delivered_at IS NULL AND retired_at IS NULL"
        ),
        (stamp, RETIRED_REASON_SUPERSEDED, message_seq),
    )


def insert_outbox_row(
    connection: Any,
    *,
    notification_id: str,
    message_seq: int,
    kind: str,
    sender: str,
    frame_json: str,
    state: str,
    stamp: float,
) -> None:
    """Insert one waiting receipt-outbox row and retire any superseded immediate notice."""
    if state in ("deferred", "expired"):
        retire_superseded_immediate(connection, message_seq=message_seq, stamp=stamp)
    connection.execute(
        (
            "INSERT INTO delivery_receipt_outbox (notification_id, message_seq, "
            "phase, sender, frame_json, attempts, delivered_at, created_at, "
            "retired_at, retired_reason) VALUES (?, ?, ?, ?, ?, 0, NULL, ?, NULL, NULL)"
        ),
        (
            notification_id,
            message_seq,
            kind.removeprefix("delivery_receipt_"),
            sender,
            frame_json,
            stamp,
        ),
    )


def _backfill_created_at(connection: Any, reference: float) -> None:
    """Backfill ``created_at`` for legacy outbox rows only when unseeded rows exist."""
    unseeded = connection.execute(
        "SELECT 1 FROM delivery_receipt_outbox WHERE created_at IS NULL LIMIT 1"
    ).fetchone()
    if unseeded is None:
        return
    connection.execute(
        (
            "UPDATE delivery_receipt_outbox "
            "SET created_at = COALESCE("
            "(SELECT events.ts FROM delivery_receipts "
            "JOIN events ON events.seq = delivery_receipts.updated_event_seq "
            "WHERE delivery_receipts.message_seq = delivery_receipt_outbox.message_seq), "
            "delivered_at, ?) "
            "WHERE created_at IS NULL"
        ),
        (reference,),
    )


def _retire_superseded_on_open(connection: Any, reference: float) -> None:
    """Retire legacy waiting immediate rows whose aggregate already reached a terminal state."""
    stale = connection.execute(
        "SELECT 1 FROM delivery_receipt_outbox AS o "
        "JOIN delivery_receipts AS r ON r.message_seq = o.message_seq "
        "WHERE o.delivered_at IS NULL AND o.retired_at IS NULL "
        "AND o.phase = 'immediate' AND r.state IN ('deferred', 'expired') "
        "LIMIT 1"
    ).fetchone()
    if stale is None:
        return
    connection.execute(
        (
            "UPDATE delivery_receipt_outbox "
            "SET retired_at = COALESCE(created_at, ?), retired_reason = ? "
            "WHERE delivered_at IS NULL AND retired_at IS NULL AND phase = 'immediate' "
            "AND EXISTS (SELECT 1 FROM delivery_receipts AS r "
            "WHERE r.message_seq = delivery_receipt_outbox.message_seq "
            "AND r.state IN ('deferred', 'expired'))"
        ),
        (reference, RETIRED_REASON_SUPERSEDED),
    )


def _retire_ephemeral_on_open(connection: Any, waiting_senders: set[str], reference: float) -> None:
    """Retire legacy waiting rows addressed to one-shot ``send-<pid>`` identities."""
    ephemeral = sorted(name for name in waiting_senders if is_ephemeral_send_name(name))
    if not ephemeral:
        return
    connection.executemany(
        (
            "UPDATE delivery_receipt_outbox "
            "SET retired_at = COALESCE(created_at, ?), retired_reason = ? "
            "WHERE delivered_at IS NULL AND retired_at IS NULL AND sender = ?"
        ),
        [(reference, RETIRED_REASON_EPHEMERAL_SENDER, name) for name in ephemeral],
    )


def _closed_mailbox_cutoffs(connection: Any) -> dict[str, float]:
    """Return the latest ``mailbox_handover`` timestamp recorded per closed source seat."""
    closed_at: dict[str, float] = {}
    rows = connection.execute(
        "SELECT ts, payload FROM events WHERE kind = 'mailbox_handover' ORDER BY seq"
    ).fetchall()
    for ts_raw, encoded in rows:
        try:
            payload = loads_document(str(encoded))
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        source = str(payload.get("from") or "").strip()
        if source:
            closed_at[source] = max(closed_at.get(source, -math.inf), float(ts_raw))
    return closed_at


def _retire_closed_mailboxes_on_open(connection: Any, waiting_senders: set[str]) -> None:
    """Retire legacy waiting rows created at or before a sender's mailbox handover."""
    updates: list[tuple[float, str, str, float]] = []
    for source, closed_ts in _closed_mailbox_cutoffs(connection).items():
        for candidate in (source, f"{source}{SEND_SIDECAR_SUFFIX}"):
            if candidate not in waiting_senders:
                continue
            covered = connection.execute(
                "SELECT 1 FROM delivery_receipt_outbox "
                "WHERE delivered_at IS NULL AND retired_at IS NULL "
                "AND sender = ? AND created_at <= ? LIMIT 1",
                (candidate, closed_ts),
            ).fetchone()
            if covered is not None:
                updates.append((closed_ts, RETIRED_REASON_MAILBOX_CLOSED, candidate, closed_ts))
    if not updates:
        return
    connection.executemany(
        (
            "UPDATE delivery_receipt_outbox "
            "SET retired_at = ?, retired_reason = ? "
            "WHERE delivered_at IS NULL AND retired_at IS NULL "
            "AND sender = ? AND created_at <= ?"
        ),
        updates,
    )


def reconcile_receipt_outbox_on_open(connection: Any, *, now: float | None = None) -> None:
    """Backfill legacy outbox timestamps and retire already-ended notices without deleting rows.

    Every mutation is gated behind an indexed probe so reopening an already
    migrated store issues zero write statements and touches zero rows.

    Parameters
    ----------
    connection : Any
        The store owner's open DB-API connection inside the open path.
    now : float | None, default=None
        Optional reference epoch timestamp; defaults to ``time.time()``.
    """
    reference = _reference_time(now)
    _backfill_created_at(connection, reference)
    waiting_senders = {
        str(row[0])
        for row in connection.execute(
            "SELECT DISTINCT sender FROM delivery_receipt_outbox "
            "WHERE delivered_at IS NULL AND retired_at IS NULL"
        ).fetchall()
    }
    if not waiting_senders:
        return
    _retire_superseded_on_open(connection, reference)
    _retire_ephemeral_on_open(connection, waiting_senders, reference)
    _retire_closed_mailboxes_on_open(connection, waiting_senders)


def retire_notification_by_id(
    storage: StoreConnection,
    notification_id: str,
    *,
    reason: str,
    now: float | None = None,
) -> bool:
    """Mark one still-waiting delivery notification retired without deleting it.

    Parameters
    ----------
    storage : StoreConnection
        Shared store connection and lock.
    notification_id : str
        Stable outbox notification identifier.
    reason : str
        Non-empty retirement reason label.
    now : float | None, default=None
        Optional epoch timestamp recorded in ``retired_at``.

    Returns
    -------
    bool
        ``True`` when a waiting row was retired, ``False`` if already settled or absent.

    Raises
    ------
    ValueError
        When ``notification_id``, ``reason``, or ``now`` is invalid.
    """
    if not notification_id:
        raise ValueError("delivery notification identity must be non-empty")
    cleaned_reason = _validate_reason(reason)
    stamp = _reference_time(now)
    with storage.lock:
        with storage.connection:
            cursor = storage.connection.execute(
                (
                    "UPDATE delivery_receipt_outbox "
                    "SET retired_at = ?, retired_reason = ? "
                    "WHERE notification_id = ? AND delivered_at IS NULL AND retired_at IS NULL"
                ),
                (stamp, cleaned_reason, notification_id),
            )
        return int(cursor.rowcount) == 1


def retire_notifications_for_senders(
    storage: StoreConnection,
    senders: Iterable[str],
    *,
    reason: str,
    now: float | None = None,
) -> int:
    """Retire all still-waiting receipt notices belonging to ``senders``.

    Parameters
    ----------
    storage : StoreConnection
        Shared store connection and lock.
    senders : Iterable[str]
        Exact ``delivery_receipt_outbox.sender`` names whose waiting notices end.
    reason : str
        Non-empty retirement reason label.
    now : float | None, default=None
        Optional epoch timestamp recorded in ``retired_at``.

    Returns
    -------
    int
        Number of waiting outbox rows transitioned to retired.
    """
    cleaned_reason = _validate_reason(reason)
    stamp = _reference_time(now)
    unique_senders = tuple(dict.fromkeys(name.strip() for name in senders if name and name.strip()))
    if not unique_senders:
        return 0
    retired = 0
    with storage.lock:
        with storage.connection:
            for sender in unique_senders:
                cursor = storage.connection.execute(
                    (
                        "UPDATE delivery_receipt_outbox "
                        "SET retired_at = ?, retired_reason = ? "
                        "WHERE sender = ? AND delivered_at IS NULL AND retired_at IS NULL"
                    ),
                    (stamp, cleaned_reason, sender),
                )
                retired += max(0, int(cursor.rowcount))
    return retired
