# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — file boundaries for recoverable adapter installation
"""Replace adapter files under a trusted root without following target links."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.owner_private_group import write_bits_refusal
from synapse_channel.core.secure_path import (
    assert_owner_only_dir_path,
    assert_owner_only_file_path,
)
from synapse_channel.durable_dir import sync_directory
from synapse_channel.opencode_adapter_files import FileSnapshot, read_text_snapshot


class AdapterCustodyError(SynapseError, ValueError):
    """Adapter ownership or a recoverable file transaction cannot be established."""

    code = "adapter_custody"


def validate_directory(path: Path) -> None:
    """Validate an existing directory of the user's without changing it.

    A directory that is writable by its owner's private group alone is accepted,
    as a stock Ubuntu user creates it under umask 0002; see
    :mod:`synapse_channel.core.owner_private_group`.

    Parameters
    ----------
    path : pathlib.Path
        Directory below the explicitly trusted root, or its nearest existing parent.

    Raises
    ------
    AdapterCustodyError, OSError, ValueError
        The directory is linked, foreign-owned, writable by anyone but its owner
        or fails the native Windows owner-only ACL floor.
    """
    info = path.lstat()
    if (
        stat.S_ISLNK(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise AdapterCustodyError("Adapter parent is a symbolic link.")
    if not stat.S_ISDIR(info.st_mode):
        raise AdapterCustodyError("Adapter parent is not a regular directory.")
    if hasattr(os, "geteuid"):
        if info.st_uid != os.geteuid():
            raise AdapterCustodyError("Adapter parent is not owner-controlled.")
        refusal = write_bits_refusal(info, path, expected_uid=os.geteuid())
        if refusal is not None:
            raise AdapterCustodyError(f"Adapter parent is not owner-controlled: {refusal}.")
    else:
        assert_owner_only_dir_path(path, purpose="adapter parent")


def validate_private_directory(path: Path) -> None:
    """Require private Synapse state to be accessible only to its owner.

    Parameters
    ----------
    path : pathlib.Path
        A private directory such as an adapter's custody directory.

    Raises
    ------
    AdapterCustodyError, OSError, ValueError
        The directory is linked, foreign-owned, accessible by its group or others,
        or fails the native Windows owner-only ACL floor.
    """
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ):
        raise AdapterCustodyError("Adapter custody directory is not a regular directory.")
    if hasattr(os, "geteuid"):
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise AdapterCustodyError("Adapter custody directory is not owner-only.")
    else:
        assert_owner_only_dir_path(path, purpose="adapter custody")


def validate_target(root: Path, relative: str, *, create: bool) -> Path:
    """Validate the root and each adapter parent, optionally creating missing ones.

    Parameters
    ----------
    root : pathlib.Path
        Explicitly trusted home or project root. Its existing ancestors are
        resolved once; no component below that root may be a symbolic link.
    relative : str
        Catalogue-owned relative target, without parent traversal.
    create : bool
        Create missing parents owner-only. False performs no filesystem writes.

    Returns
    -------
    pathlib.Path
        Lexical target below the resolved root.

    Raises
    ------
    AdapterCustodyError, OSError
        A path is outside the root, linked, replaceable or not owner-controlled.
    """
    target, _ = capture_target(root.expanduser().resolve(), relative, create=create)
    return target


def _prepare_parents(anchor: Path, parent: Path, *, create: bool) -> None:
    """Check the nearest existing boundary and every child before descending."""
    current = anchor
    for ancestor in anchor.parents:
        try:
            current.lstat()
        except FileNotFoundError:
            current = ancestor
        else:
            break
    validate_directory(current)
    for component in parent.relative_to(current).parts:
        current /= component
        try:
            validate_directory(current)
        except FileNotFoundError:
            if not create:
                return
            try:
                current.mkdir(mode=0o700)
            except FileExistsError:
                # A concurrent creator won. Its entry must pass the same checks.
                pass
            validate_directory(current)
            sync_directory(current.parent)


def capture_target(anchor: Path, relative: str, *, create: bool) -> tuple[Path, FileSnapshot]:
    """Capture an adapter under a root resolved once by the caller.

    Parameters
    ----------
    anchor : pathlib.Path
        Absolute resolved home or project directory selected for this operation.
    relative : str
        Catalogue path below the selected directory.
    create : bool
        Create missing parents in order only after validating their parents.

    Returns
    -------
    tuple[pathlib.Path, FileSnapshot]
        Lexical path and its bounded observation, including the selected root.

    Raises
    ------
    AdapterCustodyError, OSError
        The catalogue path, a directory or the target fails validation.
    """
    part = Path(relative)
    if part.anchor or not part.parts or ".." in part.parts:
        raise AdapterCustodyError("Adapter target must remain below its selected root.")
    target = anchor / part
    _prepare_parents(anchor, target.parent, create=create)
    snapshot = read_text_snapshot(target, root=anchor)
    if snapshot.existed and target.lstat().st_nlink != 1:
        raise AdapterCustodyError("Adapter target has multiple hard links.")
    return target, snapshot


def validate_auxiliary(path: Path, *, allow_readable: bool = False) -> None:
    """Require an existing custody file to be owner-only, regular and singly linked.

    Parameters
    ----------
    path : pathlib.Path
        A lock, journal or replacement file in the private custody directory.
    allow_readable : bool, optional
        Accept a prepared replacement's original permissions, never write
        access by another user: read access for anyone, and group write only
        when the group is provably the owner's private group, as for the target
        it replaces. Its private containing directory remains required.

    Raises
    ------
    AdapterCustodyError, OSError
        The file is linked, exposed, foreign-owned or of another kind.
    """
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise AdapterCustodyError("Unsafe adapter custody file.")
    if hasattr(os, "geteuid"):
        euid = os.geteuid()
        if allow_readable:
            # A replacement keeps its target's mode, which may be 0664 under a private group.
            exposed = write_bits_refusal(info, path, expected_uid=euid) is not None
        else:
            exposed = bool(stat.S_IMODE(info.st_mode) & 0o077)
        if info.st_uid != euid or exposed:
            raise AdapterCustodyError("Adapter custody file is not owner-only.")
    else:
        assert_owner_only_file_path(path, purpose="adapter custody")


def snapshot_value(snapshot: FileSnapshot) -> str | None:
    """Distinguish an absent file from an empty existing file.

    Parameters
    ----------
    snapshot : FileSnapshot
        Validated file observation with exact UTF-8 text.

    Returns
    -------
    str or None
        Original text, or None only when the file was absent.
    """
    return snapshot.text if snapshot.existed else None


def clear_replacement(directory: Path) -> None:
    """Remove the fixed transaction scratch file only inside a recorded transaction.

    Parameters
    ----------
    directory : pathlib.Path
        Private directory belonging to the pending custody transaction.

    Raises
    ------
    AdapterCustodyError, OSError
        An existing scratch entry is not an owner-controlled regular single-link file.
    """
    path = directory / "replacement"
    try:
        path.lstat()
    except FileNotFoundError:
        return
    validate_auxiliary(path, allow_readable=True)
    path.unlink()
    sync_directory(directory)


def replace_target(
    target: Path, after: str | None, before: FileSnapshot, *, directory: Path
) -> None:
    """Apply a durably prepared replacement after rechecking the captured target.

    Parameters
    ----------
    target : pathlib.Path
        Validated adapter path.
    after : str or None
        Exact new bytes as UTF-8, or None to remove the captured file.
    before : FileSnapshot
        Snapshot captured while holding the cooperating installers' lock.
    directory : pathlib.Path
        Private journal directory containing the fixed replacement scratch file.

    Raises
    ------
    AdapterCustodyError, OSError
        The target changed or the prepared replacement could not be applied.
        The caller retains its pending journal for explicit reconciliation.
    """
    stage = directory / "replacement"
    if after is not None:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(stage, flags | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(after.encode("utf-8"))
            handle.flush()
            mode = before.mode if before.existed else 0o600
            os.chmod(descriptor if os.chmod in os.supports_fd else stage, mode)
            os.fsync(descriptor)
            created = os.fstat(descriptor)
        sync_directory(directory)
        validate_auxiliary(stage, allow_readable=True)
        if not os.path.samestat(created, stage.lstat()) or read_text_snapshot(stage).text != after:
            raise AdapterCustodyError(
                "Prepared adapter replacement changed during the transaction."
            )
    if read_text_snapshot(target, root=before.root) != before:
        raise AdapterCustodyError("Adapter target changed during the transaction.")
    if after is None:
        if before.existed:
            target.unlink()
    else:
        os.replace(stage, target)
        sync_directory(directory)
    sync_directory(target.parent)
