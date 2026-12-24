# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — SQLCipher open path for the live event store
"""Optional SQLCipher driver for the live hub event store.

The stock :class:`~synapse_channel.core.persistence.EventStore` uses the
standard library :mod:`sqlite3`. When an operator supplies a key file, this
module opens the same schema through SQLCipher so every page (main DB, WAL,
indexes) is encrypted at rest.

SQLCipher is an opt-in native dependency::

    pip install synapse-channel[sqlcipher]
    # or: pip install sqlcipher3

The stock install stays dependency-free. Opening a keyed store without the
driver raises a clear install hint. This path does **not** protect a running
hub's in-memory state and does **not** replace host filesystem permissions.
"""

from __future__ import annotations

import contextlib
import os
import secrets
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from synapse_channel import __version__
from synapse_channel.core.at_rest_format import KEY_BYTES
from synapse_channel.core.at_rest_keys import load_key_file
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.persistence_store_format import (
    forget_copied_journal_instance,
    record_store_format,
    refuse_newer_store_format,
)
from synapse_channel.core.private_database import (
    closing_new_side_files,
    database_uri,
    first_reading,
    private_database_uri,
)
from synapse_channel.core.private_file import close_private_file, create_private_file

SQLCIPHER_INSTALL_HINT = (
    "SQLCipher support requires the optional sqlcipher extra: "
    "pip install 'synapse-channel[sqlcipher]' (or sqlcipher3)"
)


class SqlCipherUnavailableError(SynapseError, RuntimeError):
    """Raised when a keyed store is requested but SQLCipher is not installed."""

    code = "sqlcipher_unavailable"


class SqlCipherKeyError(SynapseError, ValueError):
    """Raised when the provided key cannot open an encrypted store."""

    code = "sqlcipher_key"


class EventStoreBusyError(SynapseError, ValueError):
    """A competing SQLite transaction prevented a plaintext store from opening."""

    code = "event_store_busy"


class ReadOnlyOpenRefused(SynapseError, ValueError):
    """Raised when a read-only open finds no event store to read; nothing is created."""

    code = "event_store_read_only"


def _read_only_uri(path: str | Path) -> str:
    """Return SQLite's ``mode=ro`` URI for an existing store file, or refuse.

    A path that exists but is not a regular file, such as a directory or a FIFO, is
    refused before SQLite opens it, so a read-only open never blocks on a FIFO.

    Parameters
    ----------
    path : str | Path
        Existing store file.

    Returns
    -------
    str
        The read-only ``file:`` URI.

    Raises
    ------
    ReadOnlyOpenRefused
        When ``path`` does not exist, or is not a regular file.
    """
    target = Path(path)
    if not target.exists():
        raise ReadOnlyOpenRefused(
            f"missing event store: {target}; a read-only open creates nothing"
        )
    if not target.is_file():
        raise ReadOnlyOpenRefused(
            f"event store is not a regular file: {target}; a read-only open creates nothing"
        )
    return database_uri(target, mode="ro")


def sqlcipher_available() -> bool:
    """Return whether a SQLCipher DB-API driver can be imported."""
    try:
        import_sqlcipher_module()
    except SqlCipherUnavailableError:
        return False
    return True


def import_sqlcipher_module() -> Any:
    """Import and return the SQLCipher ``dbapi2`` module.

    Tries ``sqlcipher3.dbapi2`` (the sqlcipher3 package) first, then
    ``pysqlcipher3.dbapi2``.

    Returns
    -------
    Any
        A DB-API 2.0 module with a ``connect`` callable compatible with
        :mod:`sqlite3`.

    Raises
    ------
    SqlCipherUnavailableError
        When no supported SQLCipher package is installed.
    """
    try:
        from sqlcipher3 import dbapi2 as sqlcipher
    except ImportError:
        try:
            from pysqlcipher3 import dbapi2 as sqlcipher
        except ImportError as exc:
            raise SqlCipherUnavailableError(SQLCIPHER_INSTALL_HINT) from exc
    return sqlcipher


def pragma_key_literal(key: bytes) -> str:
    """Return a SQLCipher ``PRAGMA key`` raw-key literal for a 32-byte key.

    Parameters
    ----------
    key : bytes
        Exactly :data:`~synapse_channel.core.at_rest_format.KEY_BYTES` random key bytes.

    Returns
    -------
    str
        ``x'<hex>'`` form accepted by SQLCipher for raw binary keys.

    Raises
    ------
    ValueError
        If the key is not exactly 32 bytes.
    """
    if len(key) != KEY_BYTES:
        raise ValueError(f"SQLCipher key must be {KEY_BYTES} bytes, got {len(key)}")
    return f"x'{key.hex()}'"


def apply_sqlcipher_key(conn: Any, key: bytes) -> None:
    """Issue ``PRAGMA key`` and verify the connection can read the schema.

    Parameters
    ----------
    conn : Any
        An open SQLCipher connection.
    key : bytes
        Raw 32-byte key material.

    Raises
    ------
    SqlCipherKeyError
        When the key is rejected (wrong key or corrupted store).
    """
    literal = pragma_key_literal(key)
    # SQLCipher accepts the x'hex' form only as a SQL literal, not a bound param.
    conn.execute(f'PRAGMA key = "{literal}"')
    try:
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except Exception as exc:  # driver raises DatabaseError variants
        raise SqlCipherKeyError(
            "SQLCipher key rejected (wrong key or not an encrypted store)"
        ) from exc


def _connect_target(path: str | Path, *, read_only: bool) -> tuple[str, bool]:
    """Return the name to open and whether it is an address.

    An address never makes a file: a new database is there already, closed to others.
    A database in memory and an address of the caller are passed on as they are.
    """
    if read_only:
        return _read_only_uri(path), True
    if str(path).startswith((":memory:", "file:")):
        return str(path), False
    return private_database_uri(path), True


def connect_sqlcipher(
    path: str | Path,
    key: bytes,
    *,
    check_same_thread: bool = True,
    read_only: bool = False,
) -> Any:
    """Open a SQLCipher database at ``path`` with the given raw key.

    Parameters
    ----------
    path : str | Path
        Database file path (``:memory:`` accepted for tests).
    key : bytes
        Raw 32-byte key material.
    check_same_thread : bool, default=True
        Forwarded to the SQLCipher driver.
    read_only : bool, default=False
        Open an existing file through SQLite's ``mode=ro`` URI form.

    Returns
    -------
    Any
        An open SQLCipher connection with the key applied and verified.

    Raises
    ------
    SqlCipherUnavailableError
        When the SQLCipher driver is not installed.
    SqlCipherKeyError
        When the key cannot open the database.
    ReadOnlyOpenRefused
        When ``read_only`` is set and ``path`` is not an existing file.
    """
    sqlcipher = import_sqlcipher_module()
    target, uri = _connect_target(path, read_only=read_only)
    with closing_new_side_files(path, keep=not read_only):
        conn = sqlcipher.connect(target, check_same_thread=check_same_thread, uri=uri)
        try:
            apply_sqlcipher_key(conn, key)
        except Exception:
            conn.close()
            raise
    return conn


def connect_event_store(
    path: str | Path,
    *,
    key: bytes | None = None,
    key_file: str | Path | None = None,
    check_same_thread: bool = True,
    read_only: bool = False,
) -> tuple[Any, bool]:
    """Open a stock or SQLCipher connection for the event store.

    Parameters
    ----------
    path : str | Path
        Database file path.
    key : bytes | None, default=None
        Raw key bytes. Mutually exclusive with ``key_file`` when both would
        disagree; when both are set, ``key`` wins.
    key_file : str | Path | None, default=None
        Owner-only 32-byte key file (checked via :func:`load_key_file`).
    check_same_thread : bool, default=True
        Forwarded to the selected SQLite driver.
    read_only : bool, default=False
        Open an existing store through SQLite's ``mode=ro`` URI form, so nothing
        is created and every write fails. The format check below still applies.

    Returns
    -------
    tuple[Any, bool]
        ``(connection, encrypted)`` where ``encrypted`` is ``True`` when the
        SQLCipher path was used.

    Raises
    ------
    ValueError
        When ``key_file`` fails validation.
    SqlCipherUnavailableError
        When a key is supplied but SQLCipher is not installed.
    SqlCipherKeyError
        When the key cannot open an encrypted store or plaintext SQLite reports NOTADB.
    EventStoreBusyError
        When a competing transaction prevents a plaintext store from opening.
    StoreFormatRefused
        When the store needs a newer store format than this release reads; the
        connection is closed and the store is left unchanged.
    ReadOnlyOpenRefused
        When ``read_only`` is set and ``path`` is not an existing file.
    """
    material = key
    if material is None and key_file is not None:
        material = load_key_file(key_file)
    if material is None:
        target, uri = _connect_target(path, read_only=read_only)
        try:
            conn = sqlite3.connect(target, check_same_thread=check_same_thread, uri=uri)
            _check_store_open(conn, path, keep=not read_only, probe_plaintext=True)
        except sqlite3.DatabaseError as exc:
            # Extended SQLite results carry the primary code in their low byte.
            primary = getattr(exc, "sqlite_errorcode", 0) & 0xFF
            if primary in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise EventStoreBusyError(
                    f"{EventStoreBusyError.code}: database is locked or busy: {path}. "
                    "Retry after the competing transaction finishes."
                ) from exc
            if primary == sqlite3.SQLITE_NOTADB:
                raise SqlCipherKeyError(
                    f"cannot open {path} as a plaintext SQLite database; "
                    "if this is a SQLCipher event store, pass key_file= or "
                    "synapse hub --db-key-file"
                ) from exc
            raise
        return conn, False
    conn = connect_sqlcipher(
        path, material, check_same_thread=check_same_thread, read_only=read_only
    )
    _check_store_open(conn, path, keep=not read_only)
    return conn, True


def _check_store_open(
    conn: Any, path: str | Path, *, keep: bool, probe_plaintext: bool = False
) -> None:
    """Read the schema on a plaintext open and check either driver's format floor.

    Close the acquired connection if anything here fails. SQLite can open an
    encrypted file descriptor successfully and reject the first schema read. That
    read makes the side files, also for a command that only reads. ``keep`` leaves them
    to a caller that turns the write-ahead log on next.
    """
    with first_reading(conn, path, keep=keep):
        if probe_plaintext:
            conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        refuse_newer_store_format(conn, path=path, reader_release=__version__)


def rekey_sqlcipher_store(
    path: str | Path,
    *,
    old_key: bytes | None = None,
    old_key_file: str | Path | None = None,
    new_key: bytes | None = None,
    new_key_file: str | Path | None = None,
) -> Mapping[str, str]:
    """Rotate the SQLCipher page key for an existing encrypted event store.

    Uses SQLCipher ``PRAGMA rekey`` so pages are re-encrypted in place. The hub
    (and every other writer) must be stopped. After success, only the new key
    opens the store.

    Parameters
    ----------
    path : str | Path
        Existing encrypted event-store path.
    old_key : bytes | None, default=None
        Current raw key; it takes precedence over ``old_key_file``.
    old_key_file : str | Path | None, default=None
        Owner-only file of the current key, used when ``old_key`` is ``None``.
    new_key : bytes | None, default=None
        Next raw key; it takes precedence over ``new_key_file``.
    new_key_file : str | Path | None, default=None
        Owner-only file of the next key, used when ``new_key`` is ``None``.

    Returns
    -------
    Mapping[str, str]
        ``{"path": ..., "status": "rekeyed"}`` on success.

    Raises
    ------
    FileNotFoundError
        When ``path`` is missing.
    ValueError
        When keys are missing or identical.
    SqlCipherUnavailableError
        When the SQLCipher driver is not installed.
    SqlCipherKeyError
        When the old key is rejected or rekey verification fails.
    """
    target = Path(path)
    if not target.is_file() and str(target) != ":memory:":
        raise FileNotFoundError(f"encrypted event store not found: {target}")
    old_material = old_key if old_key is not None else None
    if old_material is None:
        if old_key_file is None:
            raise ValueError("rekey_sqlcipher_store requires old_key or old_key_file")
        old_material = load_key_file(old_key_file)
    new_material = new_key if new_key is not None else None
    if new_material is None:
        if new_key_file is None:
            raise ValueError("rekey_sqlcipher_store requires new_key or new_key_file")
        new_material = load_key_file(new_key_file)
    if old_material == new_material:
        raise ValueError("old and new SQLCipher keys must differ")

    conn = connect_sqlcipher(target, old_material)
    try:
        literal = pragma_key_literal(new_material)
        conn.execute(f'PRAGMA rekey = "{literal}"')
        # Verify the connection still reads after rekey (same connection is rekeyed).
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        conn.commit()
    except Exception as exc:
        conn.close()
        if isinstance(exc, (SqlCipherKeyError, SqlCipherUnavailableError, ValueError)):
            raise
        raise SqlCipherKeyError(f"SQLCipher rekey failed for {target}: {exc}") from exc
    conn.close()

    # Fail closed: reopen with the new key and refuse the old key.
    verify = connect_sqlcipher(target, new_material)
    try:
        verify.execute("SELECT count(*) FROM sqlite_master").fetchone()
    finally:
        verify.close()
    try:
        leftover = connect_sqlcipher(target, old_material)
    except SqlCipherKeyError:
        pass
    else:
        leftover.close()
        raise SqlCipherKeyError(f"SQLCipher rekey for {target} left the old key usable — refusing")
    _restrict_owner(target)
    return {"path": str(target), "status": "rekeyed"}


MESSAGE_AUTH_STORE_SUFFIX = ".message-auth.db"
"""The suffix of the replay store a hub keeps beside ``--db`` under ``--require-message-auth``."""


def rekey_sqlcipher_family(
    path: str | Path,
    *,
    old_key_file: str | Path,
    new_key_file: str | Path,
) -> list[Mapping[str, str]]:
    """Rotate the key of an event store and of the replay store beside it, together.

    A hub opens ``<db>`` and, under ``--require-message-auth``, ``<db>.message-auth.db`` with
    the same ``--db-key-file``, so the two change key together or the next start cannot open
    the second. Every member must open with the old key before anything changes. The replay
    store is rotated first; when the event store then fails, the replay store is rotated back
    to the old key before the error propagates. A replay store kept elsewhere
    (``--message-auth-replay-db``) is rotated by its own call with that path.

    Parameters
    ----------
    path : str | Path
        The event-store path given to the hub as ``--db``.
    old_key_file : str | Path
        Owner-only file of the current key.
    new_key_file : str | Path
        Owner-only file of the next key.

    Returns
    -------
    list[Mapping[str, str]]
        One ``{"path": ..., "status": "rekeyed"}`` per rotated store, the replay store first.

    Raises
    ------
    FileNotFoundError
        When the event store is missing.
    ValueError
        When the keys are identical.
    SqlCipherUnavailableError
        When the SQLCipher driver is not installed.
    SqlCipherKeyError
        When a member does not open with the old key, or a rotation fails; nothing is left
        on a mixed pair of keys.
    """
    target = Path(path)
    sibling = Path(f"{target}{MESSAGE_AUTH_STORE_SUFFIX}")
    if not target.is_file():
        raise FileNotFoundError(f"encrypted event store not found: {target}")
    old_material = load_key_file(old_key_file)
    new_material = load_key_file(new_key_file)
    if old_material == new_material:
        raise ValueError("old and new SQLCipher keys must differ")
    members = [sibling, target] if sibling.is_file() else [target]
    for member in members:
        probe = connect_sqlcipher(member, old_material)
        probe.close()
    rotated: list[Path] = []
    try:
        for member in members:
            rekey_sqlcipher_store(member, old_key=old_material, new_key=new_material)
            rotated.append(member)
    except Exception:
        for member in reversed(rotated):
            rekey_sqlcipher_store(member, old_key=new_material, new_key=old_material)
        raise
    return [{"path": str(member), "status": "rekeyed"} for member in members]


def migrate_plaintext_to_sqlcipher(
    source: str | Path,
    destination: str | Path,
    *,
    key: bytes | None = None,
    key_file: str | Path | None = None,
) -> Mapping[str, int]:
    """Offline-copy a plaintext event store into a new SQLCipher database.

    The hub (and any other writer) must be stopped. ``destination`` must not
    already exist. SQLCipher's ``sqlcipher_export`` copies the whole database:
    every table with its rows, every index and trigger, and the events table's
    ``AUTOINCREMENT`` counter. So sequences keep their numbers, compaction never
    hands a deleted sequence out again, and state such as pending outbox rows
    survives the conversion. A source this release cannot read is refused before
    anything is copied. The copy then drops the journal instance it carried over
    and records this release's store format, which is at least the source's, so it
    starts a new journal instance whose floor is its highest sequence.
    All of that happens in an owner-only staging file created exclusively beside
    ``destination``. Only the finished copy is published, by a hard link that
    refuses an existing destination. A failure at any step publishes nothing and
    removes the staging file, so a destination never carries its source's instance.

    Parameters
    ----------
    source : str | Path
        Existing plaintext SQLite event-store path.
    destination : str | Path
        New encrypted database path (must not exist).
    key : bytes | None, default=None
        Raw key bytes for the destination.
    key_file : str | Path | None, default=None
        Key file for the destination when ``key`` is omitted.

    Returns
    -------
    Mapping[str, int]
        ``{"rows": N}`` for the number of events copied.

    Raises
    ------
    FileNotFoundError
        When ``source`` is missing.
    FileExistsError
        When ``destination`` already exists.
    ValueError
        When neither ``key`` nor ``key_file`` is supplied.
    SqlCipherUnavailableError
        When SQLCipher is not installed.
    StoreFormatRefused
        When the source needs a newer store format than this release reads.
    """
    src = Path(source)
    dst = Path(destination)
    if not src.is_file():
        raise FileNotFoundError(f"plaintext event store not found: {src}")
    if dst.exists():
        raise FileExistsError(f"encrypted destination already exists: {dst}")
    material = key if key is not None else None
    if material is None:
        if key_file is None:
            raise ValueError("migrate_plaintext_to_sqlcipher requires key or key_file")
        material = load_key_file(key_file)

    plain = sqlite3.connect(str(src))
    try:
        refuse_newer_store_format(plain, path=src, reader_release=__version__)
        rows = int(plain.execute("SELECT count(*) FROM events").fetchone()[0])
    finally:
        plain.close()
    staging = _create_staging(dst)
    try:
        _export_whole_store(src, staging, material)
        _finish_converted_copy(staging, material)
        os.link(staging, dst)
    finally:
        _discard_staging(staging)
    _restrict_owner(dst)
    _restrict_owner(Path(f"{dst}-wal"))
    _restrict_owner(Path(f"{dst}-shm"))
    return {"rows": rows}


def _create_staging(destination: Path) -> Path:
    """Exclusively create the empty owner-only file a conversion fills before publishing it."""
    staging = destination.with_name(f".{destination.name}.{secrets.token_hex(8)}.converting")
    create_private_file(staging)
    return staging


def _export_whole_store(source: Path, staging: Path, key: bytes) -> None:
    """Copy every table, index, trigger and sequence counter of ``source`` into ``staging``."""
    exporter = import_sqlcipher_module().connect(str(source))
    try:
        # SQLCipher accepts the x'hex' key only as a SQL literal; the path is bound.
        exporter.execute(
            f'ATTACH DATABASE ? AS encrypted KEY "{pragma_key_literal(key)}"', (str(staging),)
        )
        exporter.execute("SELECT sqlcipher_export('encrypted')")
        exporter.execute("DETACH DATABASE encrypted")
    finally:
        exporter.close()


def _finish_converted_copy(staging: Path, key: bytes) -> None:
    """Give the exported copy a new journal instance, this release's format and WAL mode."""
    enc = connect_sqlcipher(staging, key)
    try:
        forget_copied_journal_instance(enc)
        record_store_format(enc, release=__version__)
        enc.commit()
        enc.execute("PRAGMA journal_mode=WAL")
        enc.commit()
    finally:
        enc.close()


def _discard_staging(staging: Path) -> None:
    """Remove a conversion's staging file and its journal siblings, whichever exist."""
    for path in (staging, *(Path(f"{staging}{suffix}") for suffix in ("-wal", "-shm", "-journal"))):
        with contextlib.suppress(FileNotFoundError):
            path.unlink()


def _restrict_owner(path: Path) -> None:
    """Best-effort owner-only access for an on-disk path."""
    if not path.exists() or str(path).startswith(":memory:"):
        return
    close_private_file(path)
