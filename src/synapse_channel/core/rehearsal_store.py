# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Linux scratch storage for throwaway signing rehearsals
"""Keep throwaway files outside Git and the operator's identity stores.

Use a private scratch parent. The shared operator UID is the custody boundary.
An unlink receipt makes no claim about erasure from disk, snapshots or swap.
"""

from __future__ import annotations

import os
import socket
import stat
import sys
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from synapse_channel.core.frame_canonical import frame_canonical_json
from synapse_channel.core.rehearsal_bundle import generate, identity

_MARKER = "DRY-RUN.json"
_CUSTODY = "Shared account UID, no seat isolation. Prefer tmpfs."
_PUBLIC = ("bundle.json", "identity.json", _MARKER)


def _stores() -> set[Path]:
    home = Path.home()
    paths = {home / "synapse", home / ".synapse"}
    for name, default in (
        ("DATA", ".local/share"),
        ("CONFIG", ".config"),
        ("STATE", ".local/state"),
    ):
        paths.add(home / default / "synapse")
        paths.add(Path(os.getenv(f"XDG_{name}_HOME") or home / default) / "synapse")
    for key in ("SYN_HOME", "SYNAPSE_HOME", "SYNAPSE_DATA_DIR", "SYNAPSE_HUB_DIR"):
        if value := os.getenv(key):
            paths.add(Path(value))
    return {p.expanduser().resolve() for p in paths}


def _validate(path: Path) -> None:
    if not sys.platform.startswith("linux") or not path.name.startswith("dry-run-"):
        raise ValueError("Linux dry-run directory required")
    if ".." in path.parts or path.parent.resolve(strict=True) != path.parent:
        raise ValueError("noncanonical parent")
    stores = _stores()
    for ancestor in path.parents:
        if ancestor in stores or (ancestor / ".git").exists() or (ancestor / "hub.db").exists():
            raise ValueError("protected location")
        if (ancestor / "HEAD").exists() and (ancestor / "objects").is_dir():
            raise ValueError("bare repository")
    if path in stores:
        raise ValueError("protected directory")


@contextmanager
def _parent(path: Path) -> Iterator[int]:
    _validate(path)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    fd = os.open("/", flags)
    try:
        for part in path.parent.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _directory(parent: int, name: str) -> Iterator[int]:
    folder = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        info = os.fstat(folder)
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700:
            raise ValueError("unsafe rehearsal directory")
        yield folder
    finally:
        os.close(folder)


def _filesystem(fd: int) -> str:
    info = Path(f"/proc/self/fdinfo/{fd}").read_text(encoding="ascii")
    mount = next(line.split()[1] for line in info.splitlines() if line.startswith("mnt_id:"))
    with Path("/proc/self/mountinfo").open(encoding="utf-8", errors="replace") as mounts:
        return next(
            line.split(" - ", 1)[1].split()[0] for line in mounts if line.startswith(mount + " ")
        )


def _write(cleanup: ExitStack, folder: int, name: str, data: bytes, mode: int) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    fd = os.open(name, flags, mode, dir_fd=folder)
    cleanup.callback(os.unlink, name, dir_fd=folder)
    with os.fdopen(fd, "wb") as output:
        os.fchmod(fd, mode)
        output.write(data)
        output.flush()
        os.fsync(fd)


def _metadata(folder: int, stem: object) -> dict[str, object]:
    return {
        "dry_run": True,
        "never_trusted": True,
        "purpose": "K2 rehearsal",
        "stem": stem,
        "filesystem": _filesystem(folder),
        "host": socket.gethostname(),
        "uid": os.getuid(),
        "custody": _CUSTODY,
        "inode": os.fstat(folder).st_ino,
    }


def create(path: Path, role: str, epoch: int) -> dict[str, object]:
    """Create a new marked output directory without enrolling any keys.

    Parameters
    ----------
    path : Path
        New dry-run directory under an existing scratch parent.
    role : str
        Delegated role or root.
    epoch : int
        Positive key generation.

    Returns
    -------
    dict[str, object]
        Public identifiers only.
    """
    path = path.absolute()
    with _parent(path) as parent:
        raw, keys = generate(role, epoch)
        public = identity(raw)
        with ExitStack() as rollback:
            os.mkdir(path.name, 0o700, dir_fd=parent)
            rollback.callback(os.rmdir, path.name, dir_fd=parent)
            with _directory(parent, path.name) as folder, ExitStack() as cleanup:
                metadata = _metadata(folder, public["stem"])
                metadata["created_at"] = datetime.now(UTC).isoformat()
                _write(cleanup, folder, _MARKER, frame_canonical_json(metadata), 0o644)
                _write(cleanup, folder, "bundle.json", raw, 0o644)
                _write(cleanup, folder, "identity.json", frame_canonical_json(public), 0o644)
                for name, data in keys.items():
                    _write(cleanup, folder, name, data, 0o600)
                cleanup.pop_all()
            rollback.pop_all()
    return public


def _read(folder: int, name: str) -> bytes:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(name, flags, dir_fd=folder), "rb") as stream:
        return stream.read(8193)


def _check(folder: int) -> tuple[dict[str, object], list[str]]:
    from synapse_channel.core.protected_write_json import decode_protected_write_json
    from synapse_channel.core.rehearsal_bundle import LIMITS

    public = identity(_read(folder, "bundle.json"))
    marker = decode_protected_write_json(_read(folder, _MARKER), limits=LIMITS)
    datetime.fromisoformat(str(marker.pop("created_at", None)))
    if marker != _metadata(folder, public["stem"]):
        raise ValueError("unknown directory")
    if _read(folder, "identity.json") != frame_canonical_json(public):
        raise ValueError("identity mismatch")
    pq = "ml-dsa-87" if str(public["stem"]).startswith("gotm:key:root:") else "ml-dsa-65"
    names = ["ed25519.dry-run.key.pem", f"{pq}.dry-run.key.pem", *_PUBLIC]
    if set(os.listdir(folder)) != set(names):
        raise ValueError("unexpected contents")
    return public, names


def _size(folder: int, name: str) -> int:
    info = os.stat(name, dir_fd=folder, follow_symlinks=False)
    mode = 0o644 if name in _PUBLIC else 0o600
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
        or stat.S_IMODE(info.st_mode) != mode
    ):
        raise ValueError("unsafe file")
    return info.st_size


def destroy(path: Path) -> dict[str, object]:
    """Remove only known rehearsal files and record completed unlink operations.

    Parameters
    ----------
    path : Path
        Intact directory produced by this host.

    Returns
    -------
    dict[str, object]
        Public destruction record, also written alongside the original folder.
    """
    path = path.absolute()
    with _parent(path) as parent, _directory(parent, path.name) as folder:
        public, names = _check(folder)
        sizes = {name: _size(folder, name) for name in names}
        record = _metadata(folder, public["stem"])
        receipt = path.name + ".unlinked.json"
        actions: dict[str, str] = {}
        record.update(
            digest64=public["digest64"],
            sizes=sizes,
            unlinked=actions,
            assurance="unlinked, not erased",
        )
        fd = os.open(
            receipt, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600, dir_fd=parent
        )
        with os.fdopen(fd, "wb") as output:
            for name in names:
                os.unlink(name, dir_fd=folder)
                actions[name] = datetime.now(UTC).isoformat()
            os.rmdir(path.name, dir_fd=parent)
            output.write(frame_canonical_json(record))
            output.flush()
            os.fsync(fd)
    return record
