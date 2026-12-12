# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — bounded race-aware OpenCode adapter file writes
"""Read, atomically replace, and remove OpenCode-owned files fail closed."""

from __future__ import annotations

import hashlib
import os
import stat
import tempfile
from dataclasses import dataclass
from pathlib import Path

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.owner_private_group import write_bits_refusal

DEFAULT_FILE_LIMIT = 1_048_576

_Fingerprint = tuple[int, int, int, int, int]


class OpenCodeAdapterFileError(SynapseError, OSError):
    """An OpenCode adapter path is unsafe or changed concurrently."""

    code = "opencode_adapter_file"


@dataclass(frozen=True)
class FileSnapshot:
    """Text plus identity metadata used for compare-before-replace writes.

    ``digest`` is the SHA-256 of the file's bytes at snapshot time (``None`` when
    the file did not exist). The write and remove guards verify it in addition to
    the stat ``fingerprint``, so a same-size rewrite that lands within one
    ``mtime``/``ctime`` resolution tick — which stat metadata alone cannot
    distinguish — is still refused. An explicit ``root`` keeps later writes
    and removals inside the same selected directory tree. The absolute
    target binds even an absent file to its observed location.
    """

    text: str
    existed: bool
    fingerprint: _Fingerprint | None
    digest: bytes | None
    mode: int
    root: Path | None = None
    target: Path | None = None


def _fingerprint(info: os.stat_result) -> _Fingerprint:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


def _validate_file(path: Path, info: os.stat_result) -> None:
    if not stat.S_ISREG(info.st_mode):
        raise OpenCodeAdapterFileError(f"OpenCode adapter path is not a regular file: {path}")
    if hasattr(os, "getuid"):
        if info.st_uid != os.getuid():
            raise OpenCodeAdapterFileError(
                f"OpenCode adapter path is not owned by this user: {path}"
            )
        refusal = write_bits_refusal(info, path, expected_uid=os.getuid())
        if refusal is not None:
            raise OpenCodeAdapterFileError(
                f"OpenCode adapter path is writable by group or others ({refusal}): {path}"
            )
    else:
        from synapse_channel.core.secure_path import SecurePathError, assert_owner_only_file_path

        try:
            assert_owner_only_file_path(path, purpose="OpenCode adapter file")
        except SecurePathError as exc:
            raise OpenCodeAdapterFileError(
                f"OpenCode adapter path is not owner-only: {path}"
            ) from exc


def _validate_directory(path: Path, *, managed: bool) -> None:
    """Reject links and require owner control within the managed tree on POSIX."""
    info = path.lstat()
    attributes = getattr(info, "st_file_attributes", 0)
    if not stat.S_ISDIR(info.st_mode) or attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise OpenCodeAdapterFileError(f"OpenCode adapter parent is unsafe: {path}")
    if managed and hasattr(os, "getuid"):
        uid = os.getuid()
        if info.st_uid != uid:
            raise OpenCodeAdapterFileError(
                f"OpenCode adapter parent is not owned by this user: {path}"
            )
        refusal = write_bits_refusal(info, path, expected_uid=uid)
        if refusal is not None:
            raise OpenCodeAdapterFileError(
                f"OpenCode adapter parent is writable by group or others ({refusal}): {path}"
            )


def _existing_parent(path: Path) -> Path:
    """Climb only over absent components, leaving an absent volume to fail at lstat."""
    for parent in path.parents:
        try:
            path.lstat()
        except FileNotFoundError:
            path = parent
        else:
            break
    return path


def _validate_directory_chain(path: Path, root: Path | None, *, create: bool = False) -> None:
    """Check parents in order, validating each mkdir collision before descending.

    With an explicit project or configuration root, owner checks start there
    or at its nearest existing parent. Unscoped files keep their nearest
    existing directory as the ownership boundary. System ancestors only
    need to be directories without links or reparse points.
    """
    boundary = root if root is not None else path
    if ".." in path.parts or not path.is_relative_to(boundary):
        raise OpenCodeAdapterFileError(f"OpenCode adapter parent is outside its root: {path}")
    current = _existing_parent(boundary)
    for ancestor in reversed(current.parents):
        _validate_directory(ancestor, managed=False)
    _validate_directory(current, managed=True)
    for name in path.relative_to(current).parts:
        current /= name
        try:
            _validate_directory(current, managed=True)
        except FileNotFoundError:
            if not create:
                return
            try:
                current.mkdir(mode=0o700)
            except FileExistsError:
                pass
            _validate_directory(current, managed=True)


def _read_validated(path: Path, limit: int) -> tuple[os.stat_result, bytes]:
    """Open, validate, and read one owner-controlled file without following symlinks.

    Opens ``path`` with ``O_NOFOLLOW``, validates the opened file, and reads its
    bounded content, returning the post-open ``fstat`` and the raw bytes.
    """
    # O_BINARY: on Windows a descriptor opened without it translates CRLF and
    # stops at Ctrl-Z, so the edit limit and the snapshot would not see the file.
    descriptor = os.open(
        path,
        os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0),
    )
    try:
        info = os.fstat(descriptor)
        _validate_file(path, info)
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(descriptor, min(65_536, limit + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > limit:
                raise OpenCodeAdapterFileError(
                    f"OpenCode adapter file exceeds the {limit}-byte edit limit: {path}"
                )
    finally:
        os.close(descriptor)
    return info, b"".join(chunks)


def read_text_snapshot(
    path: Path, *, limit: int = DEFAULT_FILE_LIMIT, root: Path | None = None
) -> FileSnapshot:
    """Read a bounded, owner-controlled UTF-8 file without following links.

    Set ``root`` to the resolved project or configuration directory to
    check each managed parent, even when the leaf is missing. The returned
    snapshot retains this boundary for publication and removal.
    """
    if root is not None:
        root = root.absolute()
        path = path.absolute()
    _validate_directory_chain(path.parent, root)
    try:
        before = path.lstat()
    except FileNotFoundError:
        return FileSnapshot("", False, None, None, 0o600, root, path.absolute())
    _validate_file(path, before)
    after, data = _read_validated(path, limit)
    # Windows updates the metadata timestamp on open, so ctime is not a race
    # signal here. Device, inode, size and content mtime still are.
    if (
        before.st_dev != after.st_dev
        or before.st_ino != after.st_ino
        or before.st_size != after.st_size
        or before.st_mtime_ns != after.st_mtime_ns
    ):
        raise OpenCodeAdapterFileError(f"OpenCode adapter path changed while opening: {path}")
    try:
        text = data.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise OpenCodeAdapterFileError(f"OpenCode adapter file is not UTF-8: {path}") from exc
    return FileSnapshot(
        text,
        True,
        _fingerprint(after),
        hashlib.sha256(data).digest(),
        stat.S_IMODE(after.st_mode),
        root,
        path.absolute(),
    )


def _assert_current(path: Path, snapshot: FileSnapshot) -> None:
    try:
        current = path.lstat()
    except FileNotFoundError:
        if snapshot.existed:
            raise OpenCodeAdapterFileError(f"OpenCode adapter path disappeared: {path}") from None
        return
    if not snapshot.existed:
        raise OpenCodeAdapterFileError(f"OpenCode adapter path appeared concurrently: {path}")
    _validate_file(path, current)
    # Re-read the content and compare its digest as well as the stat fingerprint:
    # a same-size rewrite within one mtime/ctime tick leaves the fingerprint
    # identical, so only the digest catches it.
    info, data = _read_validated(path, DEFAULT_FILE_LIMIT)
    if (
        snapshot.fingerprint != _fingerprint(info)
        or snapshot.digest != hashlib.sha256(data).digest()
    ):
        raise OpenCodeAdapterFileError(f"OpenCode adapter path changed concurrently: {path}")


def _fsync_directory(path: Path) -> None:
    """Durably flush directory metadata when the platform supports it.

    Windows refuses ``os.open`` on directories, so directory fsync is skipped
    after the file itself has already been fsynced.
    """
    if os.name == "nt" or not hasattr(os, "O_DIRECTORY"):
        return
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _snapshot_target(path: Path, snapshot: FileSnapshot) -> Path:
    """Bind a later operation to the absolute path observed at read time."""
    target = path.absolute()
    if snapshot.target is not None and target != snapshot.target:
        raise OpenCodeAdapterFileError(f"OpenCode adapter snapshot has a different target: {path}")
    return target


def _same_temporary(path: Path, created: os.stat_result) -> bool:
    """Recognize the file allocated by this writer, without following its leaf."""
    try:
        return os.path.samestat(created, path.lstat())
    except FileNotFoundError:
        return False


def write_text_snapshot(path: Path, text: str, snapshot: FileSnapshot) -> None:
    """Recheck the directory boundary and snapshot before atomic replacement."""
    path = _snapshot_target(path, snapshot)
    data = text.encode("utf-8")
    if len(data) > DEFAULT_FILE_LIMIT:
        raise OpenCodeAdapterFileError(f"Updated OpenCode adapter file is too large: {path}")
    _validate_directory_chain(path.parent, snapshot.root, create=True)
    _assert_current(path, snapshot)
    from synapse_channel.core.secure_path import apply_owner_only_file

    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(name)
    created = None
    try:
        created = os.fstat(descriptor)
        if hasattr(os, "fchmod"):
            os.fchmod(descriptor, snapshot.mode if snapshot.existed else 0o600)
        with os.fdopen(descriptor, "wb", closefd=True) as handle:
            descriptor = -1
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        _validate_directory_chain(path.parent, snapshot.root)
        _assert_current(path, snapshot)
        if not _same_temporary(temporary, created):
            raise OpenCodeAdapterFileError(f"OpenCode adapter temporary file changed: {temporary}")
        os.replace(temporary, path)
        # POSIX already has fchmod for mode preservation; Windows needs DACL.
        if not hasattr(os, "fchmod"):
            apply_owner_only_file(path)
        _fsync_directory(path.parent)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
        if created is not None and _same_temporary(temporary, created):
            temporary.unlink(missing_ok=True)


def remove_snapshot(path: Path, snapshot: FileSnapshot) -> None:
    """Remove a captured file only under its validated boundary and identity."""
    if not snapshot.existed:
        return
    path = _snapshot_target(path, snapshot)
    _validate_directory_chain(path.parent, snapshot.root)
    _assert_current(path, snapshot)
    path.unlink()
    _fsync_directory(path.parent)
