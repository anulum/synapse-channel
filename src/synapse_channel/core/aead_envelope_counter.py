# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — per-key AES-256-GCM invocation counters for anulum.aead-envelope.v2
"""Durable and in-memory per-``kid`` invocation counters for ``anulum.aead-envelope.v2``.

Random 96-bit nonces under AES-256-GCM carry a NIST SP 800-38D birthday-bound
ceiling of ``2**32`` invocations per key. ``anulum.aead-envelope.v2`` enforces
a conservative 4x safety margin: a soft rotation alert at ``2**28`` seals and
a fail-closed hard refusal (:class:`AeadKeyExhaustedError`) at ``2**30`` seals.

:class:`SqliteAeadUsageCounter` persists per-``kid`` counts in SQLite
(``aead_key_usage``) inside atomic ``BEGIN IMMEDIATE`` transactions, supporting
both exact per-seal increments (``batch_size=1``) and disjoint multi-worker
lease blocks (``batch_size > 1``) that can never push total seals past the
configured ``hard_limit``.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from abc import abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, Protocol, runtime_checkable

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.private_database import first_reading, private_database_uri
from synapse_channel.core.private_file import close_private_file

AEAD_V2_SOFT_ALERT_LIMIT: Final[int] = 2**28
"""Soft per-``kid`` seal count at which callers emit a rotation alert."""

AEAD_V2_HARD_SEAL_LIMIT: Final[int] = 2**30
"""Hard per-``kid`` seal ceiling (4x below the 2**32 random-nonce birthday bound)."""

_CREATE_USAGE_TABLE_SQL: Final[str] = (
    "CREATE TABLE IF NOT EXISTS aead_key_usage ("
    "kid TEXT PRIMARY KEY, "
    "seal_count INTEGER NOT NULL DEFAULT 0, "
    "created_at INTEGER NOT NULL"
    ")"
)


class AeadKeyExhaustedError(SynapseError, RuntimeError):
    """Raised when a key id reaches its per-key AES-256-GCM invocation cap."""

    code = "aead_key_exhausted"


@dataclass(frozen=True)
class AeadCounterReservation:
    """Outcome of reserving one AES-256-GCM seal invocation under ``kid``."""

    kid: str
    count: int
    soft_alert: bool


@runtime_checkable
class AeadUsageCounter(Protocol):
    """Tracks cumulative AES-256-GCM seal invocations per ``kid``."""

    @abstractmethod
    def current_count(self, kid: str) -> int:
        """Return the number of seals currently recorded or reserved for ``kid``."""

    @abstractmethod
    def reserve_seal(
        self,
        kid: str,
        *,
        hard_limit: int = AEAD_V2_HARD_SEAL_LIMIT,
        soft_limit: int = AEAD_V2_SOFT_ALERT_LIMIT,
    ) -> AeadCounterReservation:
        """Atomically reserve one seal under ``kid`` or raise :class:`AeadKeyExhaustedError`."""


def _validate_limits(hard_limit: int, soft_limit: int) -> None:
    """Refuse non-positive hard limits or negative soft limits."""
    if isinstance(hard_limit, bool) or hard_limit < 1:
        raise ValueError("hard_limit must be a positive integer")
    if isinstance(soft_limit, bool) or soft_limit < 0:
        raise ValueError("soft_limit must be a non-negative integer")


def _validate_non_empty_kid(kid: str) -> None:
    """Refuse an empty key identifier before updating usage rows."""
    if not kid:
        raise ValueError("kid must not be empty")


class InMemoryAeadUsageCounter:
    """Thread-safe per-process invocation counter keyed by ``kid``."""

    def __init__(self, *, initial_counts: Mapping[str, int] | None = None) -> None:
        self._lock = threading.Lock()
        self._counts: dict[str, int] = {}
        if initial_counts is not None:
            for kid, count in initial_counts.items():
                _validate_non_empty_kid(kid)
                if isinstance(count, bool) or count < 0:
                    raise ValueError(f"initial seal count for {kid!r} must be non-negative")
                self._counts[kid] = int(count)

    def current_count(self, kid: str) -> int:
        """Return the current seal count for ``kid``."""
        with self._lock:
            return self._counts.get(kid, 0)

    def reserve_seal(
        self,
        kid: str,
        *,
        hard_limit: int = AEAD_V2_HARD_SEAL_LIMIT,
        soft_limit: int = AEAD_V2_SOFT_ALERT_LIMIT,
    ) -> AeadCounterReservation:
        """Reserve one seal under ``kid`` or raise :class:`AeadKeyExhaustedError`."""
        _validate_non_empty_kid(kid)
        _validate_limits(hard_limit, soft_limit)
        with self._lock:
            current = self._counts.get(kid, 0)
            if current >= hard_limit:
                raise AeadKeyExhaustedError(
                    f"AEAD key {kid!r} has reached its hard seal limit ({hard_limit}); "
                    "rotate the key ring before sealing more data"
                )
            updated = current + 1
            self._counts[kid] = updated
            return AeadCounterReservation(
                kid=kid,
                count=updated,
                soft_alert=updated >= soft_limit,
            )


def _init_sqlite_schema(conn: sqlite3.Connection, *, retries: int = 20) -> None:
    """Enable WAL mode and create ``aead_key_usage``, retrying transient startup locks."""
    attempt = 0
    while True:
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute(_CREATE_USAGE_TABLE_SQL)
            return
        except sqlite3.OperationalError as exc:
            attempt += 1
            if "locked" not in str(exc).lower() or attempt >= retries:
                raise
            time.sleep(0.05)


class SqliteAeadUsageCounter:
    """Durable SQLite per-``kid`` invocation counter with optional batched leases.

    When ``batch_size == 1`` (the default), every seal commits an atomic
    ``BEGIN IMMEDIATE`` increment to ``aead_key_usage``. When ``batch_size > 1``,
    each instance reserves disjoint blocks of up to ``batch_size`` counts
    atomically (clamped so the persisted count never exceeds ``hard_limit``),
    eliminating per-seal write contention while staying strictly conservative
    across process crashes.
    """

    def __init__(
        self,
        db_path: str | Path,
        *,
        batch_size: int = 1,
        busy_timeout_ms: int = 30_000,
    ) -> None:
        if isinstance(batch_size, bool) or batch_size < 1:
            raise ValueError("batch_size must be at least 1")
        if isinstance(busy_timeout_ms, bool) or busy_timeout_ms < 0:
            raise ValueError("busy_timeout_ms must be non-negative")
        self._path = Path(db_path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._batch_size = int(batch_size)
        self._lock = threading.Lock()
        self._leases: dict[str, tuple[int, int]] = {}
        self._conn = sqlite3.connect(
            private_database_uri(self._path),
            uri=True,
            timeout=busy_timeout_ms / 1000.0,
            isolation_level=None,
            check_same_thread=False,
        )
        close_private_file(self._path)
        with first_reading(self._conn, self._path):
            self._conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
            _init_sqlite_schema(self._conn)

    def __enter__(self) -> SqliteAeadUsageCounter:
        """Enter the context manager and return this durable counter."""
        return self

    def __exit__(self, *_exc: object) -> None:
        """Close the SQLite connection on context exit."""
        self.close()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()

    def current_count(self, kid: str) -> int:
        """Return the persisted reserved count for ``kid`` in ``aead_key_usage``."""
        with self._lock:
            row = self._conn.execute(
                "SELECT seal_count FROM aead_key_usage WHERE kid = ?",
                (kid,),
            ).fetchone()
            return int(row[0]) if row is not None else 0

    def set_count_for_migration(self, kid: str, count: int) -> None:
        """Seed or advance ``kid``'s persisted count during migration or test setup."""
        _validate_non_empty_kid(kid)
        if isinstance(count, bool) or count < 0:
            raise ValueError("count must be a non-negative integer")
        now = int(time.time())
        with self._lock:
            self._leases.pop(kid, None)
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                self._conn.execute(
                    "INSERT INTO aead_key_usage (kid, seal_count, created_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(kid) DO UPDATE SET seal_count = excluded.seal_count",
                    (kid, int(count), now),
                )
                self._conn.execute("COMMIT")
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise

    def _lease_from_db(self, kid: str, hard_limit: int) -> tuple[int, int]:
        """Atomically reserve up to ``batch_size`` counts for ``kid`` in SQLite."""
        now = int(time.time())
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            self._conn.execute(
                "INSERT OR IGNORE INTO aead_key_usage (kid, seal_count, created_at) "
                "VALUES (?, 0, ?)",
                (kid, now),
            )
            row = self._conn.execute(
                "SELECT seal_count FROM aead_key_usage WHERE kid = ?",
                (kid,),
            ).fetchone()
            current = int(row[0]) if row is not None else 0
            remaining = hard_limit - current
            if remaining <= 0:
                self._conn.execute("ROLLBACK")
                raise AeadKeyExhaustedError(
                    f"AEAD key {kid!r} has reached its hard seal limit ({hard_limit}); "
                    "rotate the key ring before sealing more data"
                )
            grant = min(self._batch_size, remaining)
            new_limit = current + grant
            self._conn.execute(
                "UPDATE aead_key_usage SET seal_count = ? WHERE kid = ?",
                (new_limit, kid),
            )
            self._conn.execute("COMMIT")
            return current + 1, new_limit
        except AeadKeyExhaustedError:
            raise
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise

    def reserve_seal(
        self,
        kid: str,
        *,
        hard_limit: int = AEAD_V2_HARD_SEAL_LIMIT,
        soft_limit: int = AEAD_V2_SOFT_ALERT_LIMIT,
    ) -> AeadCounterReservation:
        """Reserve one seal under ``kid`` from an active lease or SQLite."""
        _validate_non_empty_kid(kid)
        _validate_limits(hard_limit, soft_limit)
        with self._lock:
            active = self._leases.get(kid)
            if active is not None:
                next_val, lease_end = active
                if next_val <= lease_end and next_val <= hard_limit:
                    self._leases[kid] = (next_val + 1, lease_end)
                    return AeadCounterReservation(
                        kid=kid,
                        count=next_val,
                        soft_alert=next_val >= soft_limit,
                    )
                self._leases.pop(kid, None)
            start, lease_end = self._lease_from_db(kid, hard_limit)
            if start < lease_end:
                self._leases[kid] = (start + 1, lease_end)
            return AeadCounterReservation(
                kid=kid,
                count=start,
                soft_alert=start >= soft_limit,
            )
