# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — consistent hub backup manifest
"""Write and check a consistent hash manifest for one hub database.

The snapshot is taken with the database backup interface from a read-only
connection, so the copied file is one committed view and the source log is never
written: a store an older release can still open stays at its own format floor.
The manifest records the copy's SHA-256, and the head sequence and journal
instance read from that same copy, plus a root over those three values.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.persistence_sqlcipher import connect_event_store
from synapse_channel.core.persistence_store_format import read_journal_instance
from synapse_channel.core.protocol import loads_document

MANIFEST_NAME = "manifest.json"
"""File name of the manifest written beside the snapshot."""

SNAPSHOT_NAME = "hub.sqlite3"
"""File name of the consistent database snapshot."""

_MANIFEST_KIND = "synapse-backup-manifest.v1"


class BackupError(SynapseError, ValueError):
    """A backup could not be written or its manifest does not match the bytes.

    The constructor records ``message`` as the error text.

    Parameters
    ----------
    message : str
        Operator-facing reason, without a stored payload.

    Attributes
    ----------
    code : str, default="backup_manifest"
        Stable machine-readable failure class of this error.
    """

    code: str = "backup_manifest"

    def __init__(self, message: str) -> None:
        super().__init__(message)


def _sha256(path: Path) -> str:
    """Return the SHA-256 hex digest of ``path``."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _root(instance: str, head_seq: int, file_sha256: str) -> str:
    """Return the manifest root over the instance, head and file digest."""
    preimage = f"{instance}\n{head_seq}\n{file_sha256}\n".encode()
    return hashlib.sha256(preimage).hexdigest()


def _store_head(connection: Any) -> tuple[int, str]:
    """Return a store's head sequence and journal instance.

    A database without an ``events`` table that has a ``seq`` column raises
    :class:`sqlite3.Error`, so this also refuses a database that is not an
    event store.
    """
    row = connection.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()
    record = read_journal_instance(connection)
    return int(row[0]), "" if record is None else record.instance


def _copy_store(source: Any, snapshot: Path) -> tuple[int, str]:
    """Copy ``source`` to ``snapshot`` and return the copy's head and instance.

    The copy is written beside ``snapshot`` and moved over it only once it is
    complete, so a copy that fails leaves an earlier backup in place. The head
    and instance are read through the copy's own read-write connection before it
    closes; closing it lets SQLite remove the copy's ``-wal`` and ``-shm`` files.
    """
    partial = snapshot.with_name(f"{snapshot.name}.partial")
    partial.unlink(missing_ok=True)
    try:
        with closing(sqlite3.connect(partial)) as target:
            source.backup(target)
            head = _store_head(target)
        os.chmod(partial, 0o600)
        os.replace(partial, snapshot)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    return head


def create_backup(database: Path, destination: Path) -> Path:
    """Copy ``database`` consistently and write a manifest beside the copy.

    Parameters
    ----------
    database : Path
        The hub event-store file to snapshot.
    destination : Path
        Directory that receives ``hub.sqlite3`` and ``manifest.json``. It is
        created owner-only when missing.

    Returns
    -------
    Path
        The written manifest.

    Raises
    ------
    BackupError
        When the destination is not a directory the caller can use.
    ReadOnlyOpenRefused
        When ``database`` is missing or is not a regular file, such as a FIFO.
    EventStoreBusyError
        When a competing transaction prevents a plaintext store from opening.
    SqlCipherKeyError
        When ``database`` is encrypted or is not an SQLite database.
    StoreFormatRefused
        When ``database`` needs a newer store format than this release reads.
    sqlite3.Error
        When ``database`` is not an event store.

    Notes
    -----
    The source is opened read-only through the same opener as every other
    reader, and checked before the destination is created or changed, so a
    refusal writes nothing to either side and keeps an earlier backup.
    """
    if destination.exists() and not destination.is_dir():
        raise BackupError("backup destination is not a directory")
    snapshot = destination / SNAPSHOT_NAME
    manifest_path = destination / MANIFEST_NAME
    source, _encrypted = connect_event_store(database, read_only=True)
    with closing(source):
        _store_head(source)
        destination.mkdir(mode=0o700, parents=True, exist_ok=True)
        head_seq, instance = _copy_store(source, snapshot)
    file_sha256 = _sha256(snapshot)
    document = {
        "files": [{"name": SNAPSHOT_NAME, "sha256": file_sha256}],
        "head_seq": head_seq,
        "journal_instance": instance,
        "manifest": _MANIFEST_KIND,
        "root": _root(instance, head_seq, file_sha256),
    }
    manifest_path.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    os.chmod(manifest_path, 0o600)
    return manifest_path


def _load_manifest(path: Path) -> dict[str, Any]:
    """Return a manifest document, or raise when it is not the expected object."""
    try:
        document = loads_document(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise BackupError("backup manifest cannot be read") from exc
    if not isinstance(document, dict) or document.get("manifest") != _MANIFEST_KIND:
        raise BackupError("backup manifest is not a hub backup")
    return document


def verify_backup(manifest_path: Path) -> None:
    """Refuse a manifest whose recorded hashes or root do not match the files.

    Parameters
    ----------
    manifest_path : Path
        The manifest written by :func:`create_backup`. Files are read from the
        same directory, and a name may not leave that directory.

    Raises
    ------
    BackupError
        When a file is missing, its digest differs, its name escapes the
        directory, or the root does not match the recorded fields.
    """
    document = _load_manifest(manifest_path)
    directory = manifest_path.parent.resolve()
    files = document.get("files")
    if not isinstance(files, list) or not files:
        raise BackupError("backup manifest names no files")
    digests: list[str] = []
    for item in files:
        if not isinstance(item, dict):
            raise BackupError("backup manifest file entry is invalid")
        name = item.get("name")
        recorded = item.get("sha256")
        if not isinstance(name, str) or not isinstance(recorded, str):
            raise BackupError("backup manifest file entry is invalid")
        if name != Path(name).name or name in {"", ".", ".."}:
            raise BackupError("backup file escapes the manifest directory")
        snapshot = (directory / name).resolve()
        if snapshot.parent != directory:
            raise BackupError("backup file escapes the manifest directory")
        if not snapshot.is_file():
            raise BackupError("backup file is missing")
        actual = _sha256(snapshot)
        if actual != recorded:
            raise BackupError("backup file hash does not match the manifest")
        digests.append(actual)
    instance = document.get("journal_instance")
    head_seq = document.get("head_seq")
    if not isinstance(instance, str) or isinstance(head_seq, bool) or not isinstance(head_seq, int):
        raise BackupError("backup manifest head is invalid")
    if _root(instance, head_seq, digests[0]) != document.get("root"):
        raise BackupError("backup manifest root does not match its contents")
