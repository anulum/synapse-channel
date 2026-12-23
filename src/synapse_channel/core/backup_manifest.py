# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — consistent hub backup manifest
"""Write and check a consistent hash manifest for one hub database.

Each copy is taken with the database backup interface from a read-only
connection, so the copied file is one committed view and the source is never
written: a store an older release can still open stays at its own format floor.

A hub refuses a log that is shorter than its anti-rollback checkpoint. The
checkpoint store is therefore copied before the log: whatever the hub writes in
between only makes the copied log longer than the copied checkpoint. The copy of
the checkpoint is named so that a hub started on the copied log finds it.

The manifest records each copy's SHA-256, and the head sequence and journal
instance read from the copied log, plus a root over those values.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any, TypeVar

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.merkle_checkpoint import checkpoint_path_for
from synapse_channel.core.persistence_sqlcipher import connect_event_store
from synapse_channel.core.persistence_store_format import read_journal_instance
from synapse_channel.core.private_file import close_private_file, create_private_file
from synapse_channel.core.protocol import loads_document

MANIFEST_NAME = "manifest.json"
"""File name of the manifest written beside the snapshot."""

SNAPSHOT_NAME = "hub.sqlite3"
"""File name of the consistent database snapshot."""

CHECKPOINT_NAME = checkpoint_path_for(SNAPSHOT_NAME).name
"""File name of the checkpoint copy: where a hub looks for it beside the snapshot."""

_LOG_MANIFEST_KIND = "synapse-backup-manifest.v1"
_PAIR_MANIFEST_KIND = "synapse-backup-manifest.v2"

_Seen = TypeVar("_Seen")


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


def _root(*fields: str | int) -> str:
    """Return the manifest root over ``fields``, one line each."""
    return hashlib.sha256("".join(f"{field}\n" for field in fields).encode()).hexdigest()


def _store_head(connection: Any) -> tuple[int, str]:
    """Return a store's head sequence and journal instance.

    A database without an ``events`` table that has a ``seq`` column raises
    :class:`sqlite3.Error`, so this also refuses a database that is not an
    event store.
    """
    row = connection.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()
    record = read_journal_instance(connection)
    return int(row[0]), "" if record is None else record.instance


def _checkpoint_seq(connection: Any) -> int:
    """Return the newest sequence a checkpoint store attests, or 0 when it is empty.

    A database without a ``checkpoints`` table raises :class:`sqlite3.Error`.
    """
    row = connection.execute("SELECT COALESCE(MAX(seq), 0) FROM checkpoints").fetchone()
    return int(row[0])


def _partial(copy: Path) -> Path:
    """Return the name a copy has until the whole backup is complete."""
    return copy.with_name(f"{copy.name}.partial")


def _write_partial(source: Any, copy: Path, read: Callable[[Any], _Seen]) -> _Seen:
    """Copy ``source`` to the partial file of ``copy`` and return what ``read`` finds in it.

    ``read`` runs on the copy's own read-write connection before it closes;
    closing it lets SQLite remove the copy's ``-wal`` and ``-shm`` files.
    """
    partial = _partial(copy)
    partial.unlink(missing_ok=True)
    create_private_file(partial)
    with closing(sqlite3.connect(partial)) as target:
        source.backup(target)
        seen = read(target)
    os.chmod(partial, 0o600)
    return seen


def _copy_pair(
    source: Any, checkpoint: Path | None, destination: Path
) -> tuple[int, str, int | None]:
    """Copy the checkpoint, then the log, and put both in place once both are complete.

    Returns the copied log's head sequence and instance, and the sequence the
    copied checkpoint attests, or ``None`` without one. A copy that fails leaves
    an earlier backup as it was.
    """
    snapshot, anchor = destination / SNAPSHOT_NAME, destination / CHECKPOINT_NAME
    attested: int | None = None
    try:
        if checkpoint is not None:
            anchored, _encrypted = connect_event_store(checkpoint, read_only=True)
            with closing(anchored):
                attested = _write_partial(anchored, anchor, _checkpoint_seq)
        head_seq, instance = _write_partial(source, snapshot, _store_head)
        if attested is not None and head_seq < attested:
            raise BackupError(
                f"the log ends at {head_seq} but its checkpoint attests {attested}: "
                "a hub would refuse this log"
            )
        if attested is None:
            anchor.unlink(missing_ok=True)
        else:
            os.replace(_partial(anchor), anchor)
        os.replace(_partial(snapshot), snapshot)
    except BaseException:
        _partial(anchor).unlink(missing_ok=True)
        _partial(snapshot).unlink(missing_ok=True)
        raise
    return head_seq, instance, attested


def create_backup(database: Path, destination: Path, *, checkpoint: Path | None = None) -> Path:
    """Copy ``database`` and its checkpoint store and write a manifest beside the copies.

    Parameters
    ----------
    database : Path
        The hub event-store file to snapshot.
    destination : Path
        Directory that receives ``hub.sqlite3``, ``hub.sqlite3.checkpoint.db``
        and ``manifest.json``. It is created owner-only when missing.
    checkpoint : Path | None, default=None
        The anti-rollback checkpoint store. By default it is the one beside
        ``database``, and the backup holds the log only when there is none.

    Returns
    -------
    Path
        The written manifest.

    Raises
    ------
    BackupError
        When the destination is not a directory the caller can use, or the log
        is shorter than its checkpoint.
    ReadOnlyOpenRefused
        When ``database`` or a named ``checkpoint`` is missing or is not a
        regular file, such as a FIFO.
    EventStoreBusyError
        When a competing transaction prevents a plaintext store from opening.
    SqlCipherKeyError
        When ``database`` is encrypted or is not an SQLite database.
    StoreFormatRefused
        When ``database`` needs a newer store format than this release reads.
    sqlite3.Error
        When ``database`` is not an event store, or the checkpoint store is not
        a checkpoint store.

    Notes
    -----
    The log is opened read-only through the same opener as every other reader,
    and checked before the destination is created or changed, so a refusal
    writes nothing to either side and keeps an earlier backup.
    """
    if destination.exists() and not destination.is_dir():
        raise BackupError("backup destination is not a directory")
    if checkpoint is None:
        beside = checkpoint_path_for(database)
        checkpoint = beside if beside.exists() else None
    source, _encrypted = connect_event_store(database, read_only=True)
    with closing(source):
        _store_head(source)
        destination.mkdir(mode=0o700, parents=True, exist_ok=True)
        head_seq, instance, attested = _copy_pair(source, checkpoint, destination)
    names = [SNAPSHOT_NAME] if attested is None else [SNAPSHOT_NAME, CHECKPOINT_NAME]
    digests = [_sha256(destination / name) for name in names]
    document: dict[str, Any] = {
        "files": [
            {"name": name, "sha256": digest} for name, digest in zip(names, digests, strict=True)
        ],
        "head_seq": head_seq,
        "journal_instance": instance,
        "manifest": _LOG_MANIFEST_KIND,
        "root": _root(instance, head_seq, *digests),
    }
    if attested is not None:
        document["manifest"] = _PAIR_MANIFEST_KIND
        document["checkpoint_seq"] = attested
        document["root"] = _root(instance, head_seq, attested, *digests)
    manifest_path = destination / MANIFEST_NAME
    manifest_path.write_text(
        json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    os.chmod(manifest_path, 0o600)
    close_private_file(manifest_path)  # On Windows the mode above protects nothing.
    return manifest_path


def _load_manifest(path: Path) -> dict[str, Any]:
    """Return a manifest document, or raise when it is not the expected object."""
    try:
        document = loads_document(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise BackupError("backup manifest cannot be read") from exc
    kinds = (_LOG_MANIFEST_KIND, _PAIR_MANIFEST_KIND)
    if not isinstance(document, dict) or document.get("manifest") not in kinds:
        raise BackupError("backup manifest is not a hub backup")
    return document


def _checked_file(item: object, directory: Path) -> tuple[str, str]:
    """Return one file entry's name and digest after checking the file against it."""
    name = item.get("name") if isinstance(item, dict) else None
    recorded = item.get("sha256") if isinstance(item, dict) else None
    if not isinstance(name, str) or not isinstance(recorded, str):
        raise BackupError("backup manifest file entry is invalid")
    if name != Path(name).name or name in {"", ".", ".."}:
        raise BackupError("backup file escapes the manifest directory")
    copy = (directory / name).resolve()
    if copy.parent != directory:
        raise BackupError("backup file escapes the manifest directory")
    if not copy.is_file():
        raise BackupError("backup file is missing")
    if _sha256(copy) != recorded:
        raise BackupError("backup file hash does not match the manifest")
    return name, recorded


def _recorded_seq(document: dict[str, Any], field: str) -> int:
    """Return a manifest's sequence ``field``, or raise when it is not an integer."""
    value = document.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        raise BackupError("backup manifest head is invalid")
    return value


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
        directory, a manifest of a pair does not name both copies, or the root
        does not match the recorded fields.
    """
    document = _load_manifest(manifest_path)
    directory = manifest_path.parent.resolve()
    files = document.get("files")
    if not isinstance(files, list) or not files:
        raise BackupError("backup manifest names no files")
    checked = [_checked_file(item, directory) for item in files]
    instance = document.get("journal_instance")
    if not isinstance(instance, str):
        raise BackupError("backup manifest head is invalid")
    head_seq = _recorded_seq(document, "head_seq")
    if document["manifest"] == _LOG_MANIFEST_KIND:
        root = _root(instance, head_seq, checked[0][1])
    else:
        if [name for name, _digest in checked] != [SNAPSHOT_NAME, CHECKPOINT_NAME]:
            raise BackupError("backup manifest does not name the log and its checkpoint")
        attested = _recorded_seq(document, "checkpoint_seq")
        root = _root(instance, head_seq, attested, *(digest for _name, digest in checked))
    if root != document.get("root"):
        raise BackupError("backup manifest root does not match its contents")
