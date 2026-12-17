# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — spend-ledger durability posture and fail-closed storage stamps
"""WAL durability helpers and fail-closed file stamps for :mod:`spend_ledger`.

This module keeps storage durability and cache-invalidation primitives apart from
pool accounting rules:

* **WAL + FULL durability.** :func:`enable_wal_durability` activates
  ``PRAGMA journal_mode=WAL`` and ``PRAGMA synchronous=FULL`` only after the
  caller has validated the ledger schema version, and verifies that WAL mode
  actually took effect.
* **Owner-only sidecars.** :func:`restrict_wal_sidecars` sets present ``-wal``
  and ``-shm`` sidecars to mode ``0o600``, refuses symlinked sidecars, and
  propagates permission failures instead of silently ignoring them.
* **Fail-closed storage stamps.** :func:`capture_storage_stamp` fingerprints
  the main SQLite database file and its ``-wal`` sidecar so an in-memory pool
  cache re-folds from SQLite whenever any external writer inserts, updates, or
  replaces rows.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

from synapse_channel.core.spend_pool import PoolState

_OWNER_ONLY_FILE_MODE = 0o600
_SQLITE_HEADER_BYTES = 100
_WAL_HEADER_BYTES = 32
_WAL_TAIL_BYTES = 4096
_WAL_RETRY_INTERVAL_SECONDS = 0.02

MainFileStamp = tuple[int, int, int, int, int, bytes]
"""Identity and modification fingerprint of the main SQLite ledger file."""

WalSidecarStamp = tuple[object, ...]
"""Fingerprint of the ``-wal`` sidecar, or ``(False,)`` when absent."""


@dataclass(frozen=True)
class StorageStamp:
    """Fail-closed fingerprint of a spend ledger's main file and WAL sidecar."""

    main: MainFileStamp
    wal: WalSidecarStamp


@dataclass(frozen=True)
class CachedPool:
    """Post-commit folded pool state bound to a storage stamp and index summary."""

    stamp: StorageStamp
    row_count: int
    max_seq: int
    state: PoolState


def refuse_symlink_sidecars(path: Path) -> None:
    """Raise ``OSError`` if either the ``-wal`` or ``-shm`` sidecar is a symlink."""
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{path}{suffix}")
        if sidecar.is_symlink():
            raise OSError(f"spend ledger sidecar {sidecar.name} must not be a symlink")


def restrict_wal_sidecars(path: Path) -> None:
    """Restrict any present ``-wal`` or ``-shm`` sidecar to mode ``0o600``.

    Parameters
    ----------
    path : Path
        Database file whose sidecars are restricted.

    Raises
    ------
    OSError
        When a sidecar is a symlink or ``os.chmod`` fails for any reason other
        than the sidecar disappearing concurrently.
    """
    refuse_symlink_sidecars(path)
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{path}{suffix}")
        try:
            os.chmod(sidecar, _OWNER_ONLY_FILE_MODE)
        except FileNotFoundError:
            continue


def _switch_to_wal(connection: sqlite3.Connection) -> tuple[object, ...] | None:
    """Retry SQLite's lock-upgrade refusal within the existing busy timeout."""
    started = time.monotonic()
    deadline = started
    original_timeout: int | None = None
    try:
        while True:
            try:
                row: tuple[object, ...] | None = connection.execute(
                    "PRAGMA journal_mode=WAL"
                ).fetchone()
                return row
            except sqlite3.OperationalError as error:
                if getattr(error, "sqlite_errorcode", 0) & 0xFF != sqlite3.SQLITE_BUSY:
                    raise
                if original_timeout is None:
                    original_timeout = int(connection.execute("PRAGMA busy_timeout").fetchone()[0])
                    deadline = started + original_timeout / 1000
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise
                time.sleep(min(_WAL_RETRY_INTERVAL_SECONDS, remaining))
                remaining_ms = int((deadline - time.monotonic()) * 1000)
                if remaining_ms <= 0:
                    raise
                connection.execute(f"PRAGMA busy_timeout={remaining_ms}")
    finally:
        if original_timeout is not None:
            connection.execute(f"PRAGMA busy_timeout={original_timeout}")


def enable_wal_durability(connection: sqlite3.Connection, path: Path) -> None:
    """Enable WAL mode with ``synchronous=FULL`` and restrict present sidecars.

    The caller must verify ``user_version`` and run any schema creation or
    migration before calling this function so refused files remain byte-for-byte
    unchanged.

    Parameters
    ----------
    connection : sqlite3.Connection
        Open connection to the database.
    path : Path
        Database file whose sidecars are restricted.

    Raises
    ------
    RuntimeError
        When SQLite does not confirm ``wal`` journal mode.
    OSError
        When restricting a present ``-wal`` or ``-shm`` sidecar fails.
    sqlite3.Error
        When a durability pragma fails or the existing busy timeout expires.
    """
    row = _switch_to_wal(connection)
    if row is None or str(row[0]).lower() != "wal":
        raise RuntimeError("cannot enable WAL mode on the spend ledger")
    connection.execute("PRAGMA synchronous=FULL")
    restrict_wal_sidecars(path)


def _wal_stamp(path: Path) -> WalSidecarStamp:
    """Return a deterministic fingerprint of ``path-wal``, or ``(False,)``."""
    wal = Path(f"{path}-wal")
    try:
        wal_stat = wal.stat()
        with wal.open("rb") as handle:
            wal_header = handle.read(_WAL_HEADER_BYTES)
            if wal_stat.st_size > _WAL_TAIL_BYTES:
                handle.seek(wal_stat.st_size - _WAL_TAIL_BYTES)
            wal_tail = hashlib.sha256(handle.read()).digest()
    except FileNotFoundError:
        return (False,)
    return (
        True,
        wal_stat.st_dev,
        wal_stat.st_ino,
        wal_stat.st_size,
        wal_stat.st_mtime_ns,
        wal_stat.st_ctime_ns,
        wal_header,
        wal_tail,
    )


def capture_storage_stamp(path: Path) -> StorageStamp | None:
    """Return a fail-closed storage stamp for ``path``, or ``None`` on I/O error."""
    try:
        main_stat = path.stat()
        with path.open("rb") as handle:
            header = handle.read(_SQLITE_HEADER_BYTES)
        wal = _wal_stamp(path)
    except OSError:
        return None
    main: MainFileStamp = (
        main_stat.st_dev,
        main_stat.st_ino,
        main_stat.st_size,
        main_stat.st_mtime_ns,
        main_stat.st_ctime_ns,
        header,
    )
    return StorageStamp(main=main, wal=wal)


def wal_is_empty(wal: WalSidecarStamp) -> bool:
    """Return whether ``wal`` represents an absent or zero-byte WAL sidecar."""
    return wal == (False,) or (len(wal) >= 4 and wal[0] is True and wal[3] == 0)


def stamp_matches_live(cached: StorageStamp, live: StorageStamp | None) -> bool:
    """Return whether ``live`` proves no external write occurred since ``cached``.

    When the cached post-close stamp had no WAL sidecar, opening a fresh WAL
    connection may materialize an empty zero-byte ``-wal`` file without any
    external write; any non-empty WAL or any main-file change fails closed.
    """
    if live is None or live.main != cached.main:
        return False
    if cached.wal == (False,):
        return wal_is_empty(live.wal)
    return live.wal == cached.wal
