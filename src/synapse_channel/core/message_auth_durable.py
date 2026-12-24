# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — durable per-message-auth replay and sequence floor
"""Crash-durable nonce replay and optional sequence floor for message auth.

This store is independent of the AEF receipt index and the legacy event journal.
It closes the hub-restart hole where an in-memory nonce cache is wiped while a
captured signed frame remains inside the timestamp window.

Present (default) semantics elsewhere still treat ``sequence`` as signed
metadata only. When this store is attached:

* **nonce identity** ``(key_id, sender, nonce)`` is the durable replay key;
* **sequence floor** is opt-in via :class:`SequenceFloorMode` and is never
  enabled merely by opening a durable store path.

Modes
-----
``off``
    Durable nonces only. Sequence is stored for diagnostics and for later mode
    upgrades; it is not used to refuse frames.
``compat``
    Durable nonces; the highest accepted sequence per ``(key_id, sender)`` is
    advanced. A *lower* sequence with a *new* nonce is still admitted so a
    client that resets its counter on reconnect does not fail closed. Same
    nonce remains a replay.
``strict``
    Durable nonces plus a hard floor: any sequence less than or equal to the
    stored floor for that ``(key_id, sender)`` is refused as
    ``sequence_mismatch``. Operators must keep client counters monotonic
    across restarts when enabling this mode.

All admissions use ``BEGIN IMMEDIATE`` and ``synchronous=FULL`` so concurrent
processes cannot both accept the same nonce.
"""

from __future__ import annotations

import contextlib
import math
import threading
from enum import StrEnum
from pathlib import Path
from types import TracebackType
from typing import Protocol

from synapse_channel.core.member_text import MemberText
from synapse_channel.core.persistence import BUSY_TIMEOUT_MS
from synapse_channel.core.persistence_sqlcipher import connect_event_store
from synapse_channel.core.private_file import close_private_file
from synapse_channel.core.replay_clock import ReplayClock


class SequenceFloorMode(MemberText, StrEnum):
    """How strictly the durable store enforces per-sender sequence floors."""

    OFF = "off"
    COMPAT = "compat"
    STRICT = "strict"


class DurableAdmitResult(MemberText, StrEnum):
    """Outcome of one atomic durable admission attempt."""

    ACCEPTED = "accepted"
    EXPIRED = "expired"
    REPLAYED = "replayed"
    SEQUENCE_MISMATCH = "sequence_mismatch"
    CAPACITY = "capacity"


def _require_identity(key_id: str, sender: str, nonce: str, sequence: int) -> None:
    """Refuse an empty identity field or a sequence that is not a positive integer."""
    if not key_id or not sender or not nonce:
        raise ValueError("durable message-auth identity fields must be non-empty")
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
        raise ValueError("durable message-auth sequence must be a positive integer")


class DurableReplayLedger(Protocol):
    """The replay-ledger surface a message replay cache relies on.

    :class:`DurableMessageAuthReplayStore` is the production ledger. Any object
    with this surface can stand in for it, for example to inject a driver fault.
    """

    @property
    def replay_floor(self) -> float | None:
        """Return the oldest timestamp the ledger still admits, once known."""
        ...

    def admit(
        self,
        *,
        key_id: str,
        sender: str,
        nonce: str,
        sequence: int,
        timestamp: float,
        now: float,
        mode: SequenceFloorMode = SequenceFloorMode.OFF,
    ) -> DurableAdmitResult:
        """Admit one authenticated identity or classify the refusal."""
        ...


class DurableMessageAuthReplayStore:
    """SQLite-backed nonce ledger and optional sequence floor for message auth.

    Parameters
    ----------
    path : str | Path
        SQLite database path. Use a dedicated file; do not share table names
        with the legacy event journal or AEF index (this module creates its own
        tables only).
    max_entries : int
        Maximum retained nonce rows after timestamp eviction. When the live
        window is full, new nonces are refused rather than evicting in-window
        identities (same capacity policy as the in-memory cache).
    window_seconds : float
        Nonce retention age matched to the verification timestamp window.
    key_file : str | Path | None, default=None
        Owner-only SQLCipher key file; the ledger then follows the hub
        journal's encrypted-at-rest posture.
    key : bytes | None, default=None
        Raw SQLCipher key bytes; they take precedence over ``key_file``.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        max_entries: int,
        window_seconds: float,
        key_file: str | Path | None = None,
        key: bytes | None = None,
    ) -> None:
        self.path = str(path)
        self.max_entries = max(int(max_entries), 1)
        self.window_seconds = max(float(window_seconds), 0.001)
        self._lock = threading.Lock()
        if self.path != ":memory:" and not self.path.startswith("file:"):
            parent = Path(self.path).expanduser().resolve().parent
            parent.mkdir(parents=True, exist_ok=True)
        self._conn, self._encrypted = connect_event_store(
            self.path,
            key=key,
            key_file=key_file,
        )
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS message_auth_nonces ("
            "key_id TEXT NOT NULL, "
            "sender TEXT NOT NULL, "
            "nonce TEXT NOT NULL, "
            "sequence INTEGER NOT NULL CHECK(sequence >= 1), "
            "auth_timestamp REAL NOT NULL, "
            "PRIMARY KEY(key_id, sender, nonce))"
        )
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_message_auth_nonces_ts "
            "ON message_auth_nonces(auth_timestamp)"
        )
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS message_auth_sequence_floors ("
            "key_id TEXT NOT NULL, "
            "sender TEXT NOT NULL, "
            "floor_sequence INTEGER NOT NULL CHECK(floor_sequence >= 1), "
            "updated_at REAL NOT NULL, "
            "PRIMARY KEY(key_id, sender))"
        )
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS message_auth_high_water ("
            "singleton INTEGER PRIMARY KEY CHECK(singleton = 1), "
            "high_water REAL NOT NULL)"
        )
        self._clock = ReplayClock(
            window_seconds=self.window_seconds, high_water=self._load_high_water()
        )
        self._restrict(self.path)
        self._restrict(f"{self.path}-wal")
        self._restrict(f"{self.path}-shm")

    def _load_high_water(self) -> float | None:
        """Read the persisted high-water mark, deriving and writing it for an older store.

        A store written before the mark existed takes its newest retained
        timestamp. When that row dates from a forward clock glitch, the floor
        starts high and frames stamped with the true time are refused until the
        wall clock passes it: a refusal window, never a replay.
        """
        row = self._conn.execute(
            "SELECT high_water FROM message_auth_high_water WHERE singleton = 1"
        ).fetchone()
        if row is not None:
            return float(row[0])
        newest = self._conn.execute(
            "SELECT MAX(auth_timestamp) FROM message_auth_nonces"
        ).fetchone()[0]
        if newest is None:
            return None
        self._conn.execute(
            "INSERT INTO message_auth_high_water (singleton, high_water) VALUES (1, ?)",
            (float(newest),),
        )
        self._conn.commit()
        return float(newest)

    @property
    def replay_floor(self) -> float | None:
        """Return the oldest timestamp this ledger still admits, once known."""
        return self._clock.floor

    @property
    def encrypted(self) -> bool:
        """Return whether SQLCipher protects this replay ledger at rest."""
        return self._encrypted

    def admit(
        self,
        *,
        key_id: str,
        sender: str,
        nonce: str,
        sequence: int,
        timestamp: float,
        now: float,
        mode: SequenceFloorMode = SequenceFloorMode.OFF,
    ) -> DurableAdmitResult:
        """Atomically admit one authenticated identity or classify the refusal.

        Parameters
        ----------
        key_id : str
            Id of the key that authenticated the frame.
        sender : str
            Sender the frame authenticated as.
        nonce : str
            Frame nonce; a repeat within the window is a replay.
        sequence : int
            Positive signed sequence metadata from the frame.
        timestamp : float
            Authentication timestamp carried on the frame.
        now : float
            Verifier wall-clock time used for eviction and floor bookkeeping.
        mode : SequenceFloorMode, default=SequenceFloorMode.OFF
            Sequence-floor policy for this admission.

        Returns
        -------
        DurableAdmitResult
            ``accepted`` only when the row is committed. Database failures
            propagate and must be treated as fail-closed by the caller.
        """
        _require_identity(key_id, sender, nonce, sequence)
        mode_value = SequenceFloorMode(mode)
        auth_ts = float(timestamp)
        now_float = float(now)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                floor = self._evict_below_floor(now_float)
                if auth_ts < floor:
                    self._conn.rollback()
                    return DurableAdmitResult.EXPIRED
                existing = self._conn.execute(
                    "SELECT sequence FROM message_auth_nonces "
                    "WHERE key_id = ? AND sender = ? AND nonce = ?",
                    (key_id, sender, nonce),
                ).fetchone()
                if existing is not None:
                    self._conn.rollback()
                    return DurableAdmitResult.REPLAYED
                if mode_value is SequenceFloorMode.STRICT:
                    floor_row = self._conn.execute(
                        "SELECT floor_sequence FROM message_auth_sequence_floors "
                        "WHERE key_id = ? AND sender = ?",
                        (key_id, sender),
                    ).fetchone()
                    if floor_row is not None and sequence <= int(floor_row[0]):
                        self._conn.rollback()
                        return DurableAdmitResult.SEQUENCE_MISMATCH
                live_count = int(
                    self._conn.execute("SELECT COUNT(*) FROM message_auth_nonces").fetchone()[0]
                )
                if live_count >= self.max_entries:
                    self._conn.rollback()
                    return DurableAdmitResult.CAPACITY
                self._conn.execute(
                    "INSERT INTO message_auth_nonces "
                    "(key_id, sender, nonce, sequence, auth_timestamp) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (key_id, sender, nonce, sequence, auth_ts),
                )
                if mode_value is not SequenceFloorMode.OFF:
                    floor_row = self._conn.execute(
                        "SELECT floor_sequence FROM message_auth_sequence_floors "
                        "WHERE key_id = ? AND sender = ?",
                        (key_id, sender),
                    ).fetchone()
                    if floor_row is None or sequence > int(floor_row[0]):
                        self._conn.execute(
                            "INSERT INTO message_auth_sequence_floors "
                            "(key_id, sender, floor_sequence, updated_at) "
                            "VALUES (?, ?, ?, ?) "
                            "ON CONFLICT(key_id, sender) DO UPDATE SET "
                            "floor_sequence = excluded.floor_sequence, "
                            "updated_at = excluded.updated_at",
                            (key_id, sender, sequence, now_float),
                        )
                self._conn.commit()
            except BaseException:
                with contextlib.suppress(BaseException):
                    self._conn.rollback()
                raise
        return DurableAdmitResult.ACCEPTED

    def _evict_below_floor(self, now: float) -> float:
        """Advance the replay floor, persist its mark and evict below it; return the floor.

        It runs inside the admission's transaction, so the mark is written with the
        eviction and a deleted row always lies below the persisted floor. A peer
        that already committed a higher mark raises this process before the floor
        is computed.
        """
        self._clock.raise_high_water(self._persisted_high_water())
        floor = self._clock.advance(now)
        self._write_high_water(self._clock.high_water)
        self._conn.execute("DELETE FROM message_auth_nonces WHERE auth_timestamp < ?", (floor,))
        return floor

    def _persisted_high_water(self) -> float | None:
        """Return the stored mark, refusing a non-finite row."""
        row = self._conn.execute(
            "SELECT high_water FROM message_auth_high_water WHERE singleton = 1"
        ).fetchone()
        if row is None:
            return None
        mark = float(row[0])
        if not math.isfinite(mark):
            raise ValueError("persisted replay high-water mark must be finite")
        return mark

    def _write_high_water(self, mark: float | None) -> None:
        """Persist ``mark`` without ever lowering the stored row."""
        if mark is None:
            return
        self._conn.execute(
            "INSERT INTO message_auth_high_water (singleton, high_water) VALUES (1, ?) "
            "ON CONFLICT(singleton) DO UPDATE SET high_water = excluded.high_water "
            "WHERE excluded.high_water > message_auth_high_water.high_water",
            (mark,),
        )

    def floor(self, key_id: str, sender: str) -> int | None:
        """Return the durable sequence floor for ``(key_id, sender)``, if any."""
        with self._lock:
            row = self._conn.execute(
                "SELECT floor_sequence FROM message_auth_sequence_floors "
                "WHERE key_id = ? AND sender = ?",
                (key_id, sender),
            ).fetchone()
        if row is None:
            return None
        return int(row[0])

    def nonce_count(self) -> int:
        """Return the number of retained durable nonces."""
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM message_auth_nonces").fetchone()
        return int(row[0])

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self._conn.close()

    def __enter__(self) -> DurableMessageAuthReplayStore:
        """Return this open store for a context manager."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Close the store when leaving a context manager."""
        self.close()

    @staticmethod
    def _restrict(path: str) -> None:
        if path == ":memory:" or path.startswith("file:"):
            return
        close_private_file(path)
