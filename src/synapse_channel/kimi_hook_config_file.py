# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — bounded atomic file boundary for Kimi hook configuration
"""Safely install, replace, or remove Kimi's user-owned hook configuration.

The marker planner stays pure. This module owns the sensitive filesystem
transaction: bounded UTF-8 reads, final-component symlink rejection, owner checks,
a stable snapshot fingerprint, same-directory atomic replacement, mode
preservation, and directory fsync. Changes detected before replacement fail rather
than being overwritten.
"""

from __future__ import annotations

import hashlib
import os
import stat
import tempfile
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from synapse_channel.adapter_custody_files import validate_directory
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.owner_private_group import write_bits_refusal
from synapse_channel.durable_dir import sync_directory
from synapse_channel.kimi_hook_installer import (
    contains_hook_block,
    plan_install_hook,
    plan_uninstall_hook,
    render_marked_hook_block,
)

MAX_KIMI_CONFIG_BYTES = 1_048_576
"""Maximum Kimi config size accepted for an automatic edit (one MiB)."""

_Fingerprint = tuple[int, int, int, int, int]
HookConfigOutcome = Literal[
    "installed",
    "updated",
    "unchanged",
    "removed",
    "removed-file",
    "not-installed",
]


class KimiHookConfigFileError(SynapseError, ValueError):
    """The Kimi config path or snapshot is unsafe to mutate."""

    code = "kimi_hook_config_file"


@dataclass(frozen=True)
class ConfigSnapshot:
    """One bounded config read plus the identity required for compare-before-write.

    ``digest`` is the SHA-256 of the file's bytes at read time (``None`` when the
    file did not exist). The compare-before-write guard verifies it alongside the
    stat ``fingerprint``, so a same-size in-place rewrite within one ``mtime``/
    ``ctime`` resolution tick — invisible to stat metadata — is still refused.
    The resolved destination and nearest existing parent bind an observation
    to its original location, including observations of a missing file.
    They are excluded from value comparisons for legacy content-only callers.
    """

    text: str
    existed: bool
    fingerprint: _Fingerprint | None
    digest: bytes | None = None
    mode: int = 0o600
    target: Path | None = field(default=None, compare=False)
    boundary: tuple[Path, int, int] | None = field(default=None, compare=False)


@dataclass(frozen=True)
class HookConfigResult:
    """Outcome of one compare-before-write Kimi hook configuration transaction."""

    path: Path
    outcome: HookConfigOutcome


def _fingerprint(info: os.stat_result) -> _Fingerprint:
    return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)


def resolve_kimi_config_path(
    override: str | None,
    *,
    environ: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve an override or ``$KIMI_CODE_HOME/config.toml`` without following it."""
    values = os.environ if environ is None else environ
    if override:
        candidate = Path(override).expanduser()
    else:
        configured_home = values.get("KIMI_CODE_HOME", "").strip()
        root = (
            Path(configured_home).expanduser()
            if configured_home
            else (home or Path.home()) / ".kimi-code"
        )
        candidate = root / "config.toml"
    return Path(os.path.abspath(candidate))


def _validate_regular_owner(path: Path, info: os.stat_result) -> None:
    """Reject non-regular, shared, exposed and oversized files before editing."""
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise KimiHookConfigFileError(f"Kimi config must be a regular file with one link: {path}")
    if hasattr(os, "geteuid"):
        if info.st_uid != os.geteuid():
            raise KimiHookConfigFileError(f"Kimi config must be owned by the current user: {path}")
        if write_bits_refusal(info, path, expected_uid=os.geteuid()) is not None:
            raise KimiHookConfigFileError(f"Kimi config is writable by another user: {path}")
    else:
        from synapse_channel.core.secure_path import SecurePathError, assert_owner_only_file_path

        try:
            assert_owner_only_file_path(path, purpose="Kimi config", require_single_link=True)
        except SecurePathError as exc:
            raise KimiHookConfigFileError(f"Kimi config must be owner-only: {path}") from exc
    _check_size(info.st_size)


def _check_size(size: int) -> None:
    """Apply the same byte ceiling to metadata and accumulated reads."""
    if size > MAX_KIMI_CONFIG_BYTES:
        raise KimiHookConfigFileError(
            f"Kimi config exceeds the {MAX_KIMI_CONFIG_BYTES}-byte automatic-edit limit."
        )


@contextmanager
def _read_bounded(path: Path, expected: os.stat_result) -> Iterator[tuple[os.stat_result, bytes]]:
    """Keep the verified file open until the caller finishes its comparisons.

    On Windows a path lookup can report creation time as ctime while fstat
    reports change time. Compare full fingerprints within each source and
    bind the two observations by identity, size and modification time.
    """
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    descriptor = os.open(path, flags)
    try:
        after = os.fstat(descriptor)
        _validate_regular_owner(path, after)
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(descriptor, min(65_536, MAX_KIMI_CONFIG_BYTES + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            _check_size(total)
        if (
            not os.path.samestat(expected, after)
            or expected.st_mtime_ns != after.st_mtime_ns
            or expected.st_size != after.st_size
            or total != after.st_size
        ):
            raise KimiHookConfigFileError("Kimi config changed while it was being opened or read.")
        yield after, b"".join(chunks)
        final = os.fstat(descriptor)
        entry = path.lstat()
        if (
            not os.path.samestat(final, entry)
            or _fingerprint(after) != _fingerprint(final)
            or _fingerprint(expected) != _fingerprint(entry)
        ):
            raise KimiHookConfigFileError("Kimi config changed during comparison.")
    finally:
        os.close(descriptor)


def _boundary(directory: Path) -> tuple[Path, int, int]:
    """Capture the nearest existing directory without creating it."""
    for parent in directory.parents:
        try:
            info = directory.lstat()
        except FileNotFoundError:
            directory = parent
        else:
            return directory, info.st_dev, info.st_ino
    info = directory.lstat()
    return directory, info.st_dev, info.st_ino


def _snapshot_target(path: Path, snapshot: ConfigSnapshot) -> Path:
    """Refuse a different target or replacement of its observed parent."""
    target = path.parent.resolve() / path.name
    if snapshot.target is not None and target != snapshot.target:
        raise KimiHookConfigFileError("Kimi config snapshot belongs to a different target.")
    if snapshot.boundary is not None and _boundary(snapshot.boundary[0]) != snapshot.boundary:
        raise KimiHookConfigFileError("Kimi config parent changed during the edit.")
    return target


def read_config_snapshot(path: Path) -> ConfigSnapshot:
    """Read one owner-controlled regular file without following its final symlink."""
    path = path.parent.resolve() / path.name
    boundary = _boundary(path.parent)
    try:
        before = path.lstat()
    except FileNotFoundError:
        return ConfigSnapshot(
            text="", existed=False, fingerprint=None, target=path, boundary=boundary
        )
    _validate_regular_owner(path, before)
    _check_parent(path.parent)

    with _read_bounded(path, before) as (after, raw):
        try:
            text = raw.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise KimiHookConfigFileError(
                "Kimi config is not valid UTF-8; refusing to edit it."
            ) from exc
    return ConfigSnapshot(
        text=text,
        existed=True,
        fingerprint=_fingerprint(after),
        digest=hashlib.sha256(raw).digest(),
        mode=stat.S_IMODE(after.st_mode),
        target=path,
        boundary=boundary,
    )


def _assert_snapshot_current(path: Path, snapshot: ConfigSnapshot) -> None:
    """Compare the observed destination, parent, metadata and exact bytes."""
    _snapshot_target(path, snapshot)
    directory, _, _ = snapshot.boundary or _boundary(path.parent)
    _check_parent(directory)
    for component in path.parent.relative_to(directory).parts:
        directory /= component
        _check_parent(directory)
    try:
        current = path.lstat()
    except FileNotFoundError:
        if snapshot.existed:
            raise KimiHookConfigFileError("Kimi config disappeared during the edit.") from None
        return
    if not snapshot.existed:
        raise KimiHookConfigFileError(
            "Kimi config appeared during the edit; refusing to overwrite it."
        )
    _validate_regular_owner(path, current)
    # Re-read and compare the content digest as well as the stat fingerprint: a
    # same-size in-place rewrite within one mtime/ctime tick leaves the fingerprint
    # identical, so only the digest catches it.
    with _read_bounded(path, current) as (info, raw):
        if (
            snapshot.fingerprint != _fingerprint(info)
            or snapshot.digest != hashlib.sha256(raw).digest()
        ):
            raise KimiHookConfigFileError(
                "Kimi config changed concurrently; no update was written."
            )


def _check_parent(directory: Path) -> None:
    """Require the same owner-controlled parent as other local adapters."""
    try:
        validate_directory(directory)
    except ValueError as exc:
        raise KimiHookConfigFileError(
            f"Kimi config parent is not a directory under owner control: {directory}"
        ) from exc


def _prepare_parent(directory: Path, snapshot: ConfigSnapshot) -> None:
    """Walk from the observed boundary, checking even concurrently created parents."""
    current, _, _ = snapshot.boundary or _boundary(directory)
    _check_parent(current)
    for component in directory.relative_to(current).parts:
        current /= component
        try:
            current.mkdir(mode=0o700)
        except FileExistsError:
            _check_parent(current)
        else:
            _check_parent(current)
            sync_directory(current.parent)


def _sync_change(directory: Path) -> None:
    """Report a failed directory sync separately from a refused edit."""
    try:
        sync_directory(directory)
    except OSError as exc:
        raise KimiHookConfigFileError(
            f"Kimi config changed but its directory could not be synced: {directory}"
        ) from exc


def _same_stage(path: Path, created: os.stat_result) -> bool:
    """Identify the original temporary file without following a replacement link."""
    try:
        return os.path.samestat(created, path.lstat())
    except FileNotFoundError:
        return False


def write_config_snapshot(path: Path, text: str, snapshot: ConfigSnapshot) -> None:
    """Replace only the observed config, retaining owner edits and unrelated files."""
    from synapse_channel.core.secure_path import apply_owner_only_file

    path = _snapshot_target(path, snapshot)
    data = text.encode("utf-8")
    if len(data) > MAX_KIMI_CONFIG_BYTES:
        raise KimiHookConfigFileError(
            f"Updated Kimi config exceeds the {MAX_KIMI_CONFIG_BYTES}-byte limit."
        )
    _prepare_parent(path.parent, snapshot)
    _assert_snapshot_current(path, snapshot)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    created = None
    try:
        with os.fdopen(descriptor, "wb") as handle:
            created = os.fstat(descriptor)
            if not hasattr(os, "fchmod"):
                apply_owner_only_file(temporary)
            handle.write(data)
            handle.flush()
            if hasattr(os, "fchmod"):
                os.fchmod(descriptor, snapshot.mode if snapshot.existed else 0o600)
            os.fsync(descriptor)
        if not _same_stage(temporary, created):
            raise KimiHookConfigFileError("Kimi config temporary file changed before publication.")
        with _read_bounded(temporary, temporary.lstat()) as (staged, raw):
            if not os.path.samestat(created, staged) or raw != data:
                raise KimiHookConfigFileError(
                    "Kimi config temporary content changed before publication."
                )
            # The final stage checks bracket even a slow destination read.
            _assert_snapshot_current(path, snapshot)
        os.replace(temporary, path)
        _sync_change(path.parent)
    finally:
        if created is not None and _same_stage(temporary, created):
            temporary.unlink(missing_ok=True)


def remove_config_snapshot(path: Path, snapshot: ConfigSnapshot) -> None:
    """Remove ``path`` only when the captured file identity is still current."""
    if not snapshot.existed:
        return
    path = _snapshot_target(path, snapshot)
    _assert_snapshot_current(path, snapshot)
    path.unlink()
    _sync_change(path.parent)


def install_hook_config(
    path: Path,
    *,
    identity: str,
    uri: str,
    ready_timeout: float,
    token_file: str | None,
    synapse_bin: str | None,
) -> HookConfigResult:
    """Install or replace the marked Synapse hook block in ``path`` atomically."""
    snapshot = read_config_snapshot(path)
    had_block = contains_hook_block(snapshot.text)
    block = render_marked_hook_block(
        identity=identity,
        uri=uri,
        ready_timeout=ready_timeout,
        token_file=token_file,
        synapse_bin=synapse_bin,
    )
    content = plan_install_hook(snapshot.text, block)
    if content == snapshot.text:
        return HookConfigResult(path, "unchanged")
    write_config_snapshot(path, content, snapshot)
    return HookConfigResult(path, "updated" if had_block else "installed")


def uninstall_hook_config(path: Path) -> HookConfigResult:
    """Remove only the marked Synapse hook block from ``path`` atomically."""
    snapshot = read_config_snapshot(path)
    if not snapshot.existed or not contains_hook_block(snapshot.text):
        return HookConfigResult(path, "not-installed")
    content = plan_uninstall_hook(snapshot.text)
    if content.strip():
        write_config_snapshot(path, content, snapshot)
        return HookConfigResult(path, "removed")
    remove_config_snapshot(path, snapshot)
    return HookConfigResult(path, "removed-file")
