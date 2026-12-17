# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — append-only SQLite event store for durable hub state
"""EventAuthentication implementation for the existing EventStore facade."""

from __future__ import annotations

import json
import logging
import time
from functools import cache
from importlib import import_module
from pathlib import Path
from types import ModuleType
from typing import TYPE_CHECKING

from synapse_channel.core.event_row_mac import (
    ROW_MAC_ROTATED_KIND,
    RowMacAuthenticator,
    RowMacError,
    RowMacRing,
    RowMacRotationResult,
    rotate_row_mac_material,
    save_row_mac_ring,
)
from synapse_channel.core.event_row_recovery import (
    CORRUPT_EVENT_KIND,
    ROW_MAC_FAILURE_DETAILS,
    CorruptEventRow,
    decode_event_row,
    unauthenticated_row,
)
from synapse_channel.core.mailbox_pending_layout import record_inserted_event
from synapse_channel.core.persistence_connection import StoreConnection
from synapse_channel.core.persistence_schema import create_row_mac_index
from synapse_channel.core.protocol import loads_document

if TYPE_CHECKING:
    from synapse_channel.core.persistence import (
        StoredEvent,
    )
logger = logging.getLogger("synapse_channel.core.persistence")


@cache
def _record_module() -> ModuleType:
    """Load the public record module once, retaining late constructor lookup.

    Delaying the module lookup until decoding also permits either family or
    facade to be imported first, without accessing a partially defined class.
    """
    return import_module("synapse_channel.core.persistence")


def _rotation_audit_payload(
    *,
    old_kid: str,
    new_kid: str,
    cutoff_seq: int,
    recovered_after_crash: bool,
) -> str:
    """Encode the canonical JSON body of a ``row_mac_rotated`` audit event."""
    return json.dumps(
        {
            "old_kid": old_kid,
            "new_kid": new_kid,
            "cutoff_seq": cutoff_seq,
            "recovered_after_crash": recovered_after_crash,
        },
        sort_keys=True,
    )


def _matches_rotation_audit(payload: object, *, new_kid: str, cutoff_seq: int) -> bool:
    """Return whether ``payload`` records a rotation to ``new_kid`` at ``cutoff_seq``."""
    if not isinstance(payload, str):
        return False
    try:
        parsed = loads_document(payload)
    except ValueError:
        return False
    if not isinstance(parsed, dict):
        return False
    return parsed.get("new_kid") == new_kid and parsed.get("cutoff_seq") == cutoff_seq


class EventAuthentication:
    """Own this table family under the shared connection and lock.

    The constructor binds the existing owner connection without opening a
    second one.
    """

    def __init__(self, storage: StoreConnection) -> None:
        self.storage = storage

    def ensure_mac_column(self) -> None:
        """Add the row-authentication column to a log created before it existed."""
        columns = {
            str(info[1]) for info in self.storage.connection.execute("PRAGMA table_info(events)")
        }
        if "mac" not in columns:
            self.storage.connection.execute("ALTER TABLE events ADD COLUMN mac TEXT")
        create_row_mac_index(self.storage.connection)

    def insert_event(self, ts: float, kind: str, payload: str) -> int:
        """Insert one event row in the caller's transaction and return its sequence.

        Every writer of the ``events`` table goes through here, so with a row key
        enabled each row carries its MAC from the moment it exists.
        """
        cursor = self.storage.connection.execute(
            "INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", (ts, kind, payload)
        )
        sequence = int(cursor.lastrowid or 0)
        if self.storage.row_mac is not None:
            self.storage.connection.execute(
                "UPDATE events SET mac = ? WHERE seq = ?",
                (self.storage.row_mac.mac(sequence, ts, kind, payload), sequence),
            )
        record_inserted_event(self.storage.connection, sequence, kind, payload)
        return sequence

    def has_row_macs(self) -> bool:
        """Return whether any stored row carries a row MAC."""
        with self.storage.lock:
            row = self.storage.connection.execute(
                "SELECT 1 FROM events WHERE mac IS NOT NULL LIMIT 1"
            ).fetchone()
        return row is not None

    def verify_recovery_authentication(self) -> None:
        """Refuse recovery without the original row key or with unauthenticated rows.

        The delivery recovery transaction holds this store's lock and the SQLite
        write reservation. Encryption alone does not configure the row-MAC writer.
        Rechecking all rows here prevents an unauthenticated binding event or an
        operator recovery over quarantined history.
        """
        from synapse_channel.core.delivery_modes import DeliveryRefusal

        if self.storage.row_mac is None:
            if self.has_row_macs():
                raise DeliveryRefusal(
                    "row_authentication_required",
                    "delivery recovery requires the original event-row authentication key",
                )
            return
        if self.enable_row_mac(self.storage.row_mac):
            raise DeliveryRefusal(
                "journal_recovery_required", "delivery recovery refuses unauthenticated event rows"
            )

    def _verify_one_row(
        self,
        key: RowMacAuthenticator,
        seq: int,
        ts: object,
        kind: object,
        payload: object,
        mac: object,
    ) -> CorruptEventRow | None:
        """Verify one stored event row and return its quarantine marker on failure."""
        if isinstance(key, RowMacRing):
            diagnosis = key.diagnose(seq, ts, kind, payload, mac)
            if diagnosis is None:
                return None
            detail = diagnosis if diagnosis in ROW_MAC_FAILURE_DETAILS else None
            return unauthenticated_row(
                seq, kind, payload, mac_present=mac is not None, detail=detail
            )
        if key.verify(seq, ts, kind, payload, mac):
            return None
        return unauthenticated_row(seq, kind, payload, mac_present=mac is not None)

    def _reconcile_rotation_audit(self, ring: RowMacRing) -> None:
        """Append a missing ``row_mac_rotated`` audit row after a crash."""
        previous = ring.previous_entry
        if previous is None:
            return
        active = ring.active_entry
        rows = self.storage.connection.execute(
            "SELECT payload FROM events WHERE seq > ? AND kind = ? ORDER BY seq",
            (active.since_seq, ROW_MAC_ROTATED_KIND),
        ).fetchall()
        if any(
            _matches_rotation_audit(row[0], new_kid=active.kid, cutoff_seq=active.since_seq)
            for row in rows
        ):
            return
        payload = _rotation_audit_payload(
            old_kid=previous.kid,
            new_kid=active.kid,
            cutoff_seq=active.since_seq,
            recovered_after_crash=True,
        )
        in_tx = bool(self.storage.connection.in_transaction)
        if not in_tx:
            self.storage.connection.execute("BEGIN IMMEDIATE")
        try:
            self.insert_event(time.time(), ROW_MAC_ROTATED_KIND, payload)
            if not in_tx:
                self.storage.connection.execute("COMMIT")
        except BaseException:
            if not in_tx:
                self.storage.connection.execute("ROLLBACK")
            raise

    def enable_row_mac(self, key: RowMacAuthenticator) -> tuple[CorruptEventRow, ...]:
        """Authenticate rows written from now on and quarantine unauthenticated ones.

        Every row after ``key.since_seq`` must carry a valid MAC under ``key``.
        A row that does not is recorded as quarantined: reads return it as a
        ``corrupt_event`` marker, so replay skips it and the hub's
        journal-recovery gate refuses mutations until an operator resolves it.
        When enabling a rotated :class:`RowMacRing` on a clean journal whose
        latest ``row_mac_rotated`` audit row was lost to a crash after persisting
        the ring file, the missing audit row is reconciled before returning.

        Parameters
        ----------
        key : RowMacAuthenticator
            The hub's row key or key ring.

        Returns
        -------
        tuple[CorruptEventRow, ...]
            The quarantined rows, by sequence.
        """
        quarantine: dict[int, CorruptEventRow] = {}
        with self.storage.lock:
            rows = self.storage.connection.execute(
                "SELECT seq, ts, kind, payload, mac FROM events WHERE seq > ? ORDER BY seq",
                (key.since_seq,),
            )
            for seq, ts, kind, payload, mac in rows:
                marker = self._verify_one_row(key, int(seq), ts, kind, payload, mac)
                if marker is not None:
                    quarantine[int(seq)] = marker
            self.storage.row_mac = key
            self.storage.row_quarantine = quarantine
            if isinstance(key, RowMacRing) and not quarantine:
                self._reconcile_rotation_audit(key)
        return tuple(quarantine.values())

    def rotate_row_mac(
        self, key_path: str | Path, *, new_kid: str | None = None
    ) -> RowMacRotationResult:
        """Atomically rotate the store's row-MAC key under the writer lock.

        Holds ``self.storage.lock`` and a SQLite ``BEGIN IMMEDIATE`` write
        transaction, seals the active key at ``COALESCE(MAX(seq), 0)``,
        atomically persists the updated ``synapse-row-mac-ring.v1`` file to
        ``key_path`` before swapping memory, appends a ``row_mac_rotated`` audit
        row signed under the new key, and commits.

        Parameters
        ----------
        key_path : str | Path
            Owner-only ``<db>.rowmac.key`` path to replace atomically.
        new_kid : str | None, default=None
            Explicit key identifier for the new generation; random if omitted.

        Returns
        -------
        RowMacRotationResult
            The persisted ring, key ids, cutoff sequence, and audit row sequence.

        Raises
        ------
        RowMacError
            When row authentication is not enabled, quarantined rows exist,
            ``new_kid`` is invalid/duplicate, or persisting the ring file fails.
        """
        with self.storage.lock:
            current = self.storage.row_mac
            if current is None:
                raise RowMacError("row-authentication key must be enabled before rotation")
            if self.storage.row_quarantine:
                raise RowMacError("cannot rotate row-authentication key with quarantined rows")
            self.storage.connection.execute("BEGIN IMMEDIATE")
            try:
                tip_row = self.storage.connection.execute(
                    "SELECT COALESCE(MAX(seq), 0) FROM events"
                ).fetchone()
                cutoff_seq = int(tip_row[0]) if tip_row is not None else 0
                next_ring, old_kid, active_kid = rotate_row_mac_material(
                    current, cutoff_seq=cutoff_seq, new_kid=new_kid
                )
                save_row_mac_ring(key_path, next_ring)
                self.storage.row_mac = next_ring
                audit_payload = _rotation_audit_payload(
                    old_kid=old_kid,
                    new_kid=active_kid,
                    cutoff_seq=cutoff_seq,
                    recovered_after_crash=False,
                )
                audit_seq = self.insert_event(time.time(), ROW_MAC_ROTATED_KIND, audit_payload)
                self.storage.connection.execute("COMMIT")
            except BaseException:
                self.storage.connection.execute("ROLLBACK")
                raise
            return RowMacRotationResult(
                ring=next_ring,
                old_kid=old_kid,
                new_kid=active_kid,
                cutoff_seq=cutoff_seq,
                audit_seq=audit_seq,
            )

    @property
    def row_quarantine(self) -> frozenset[int]:
        """Sequences quarantined because their row MAC failed."""
        return frozenset(self.storage.row_quarantine)

    def decode_event(
        self, row: tuple[object, object, object, object], *, apply_row_quarantine: bool = True
    ) -> StoredEvent:
        """Return one validated event or a non-secret corrupt-row marker.

        A row quarantined by :meth:`enable_row_mac` is returned as its marker unless
        ``apply_row_quarantine`` is false (the Merkle commitment folds raw rows).
        """
        event_type: type[StoredEvent] = _record_module().StoredEvent
        seq = row[0]
        marker = (
            self.storage.row_quarantine.get(seq)
            if apply_row_quarantine and isinstance(seq, int)
            else None
        )
        if marker is not None:
            return event_type(
                seq=marker.seq, ts=0.0, kind=CORRUPT_EVENT_KIND, payload=marker.as_payload()
            )
        decoded = decode_event_row(row)
        return event_type(
            seq=decoded.seq, ts=decoded.ts, kind=decoded.kind, payload=decoded.payload
        )
