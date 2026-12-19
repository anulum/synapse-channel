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
import re
import secrets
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
    import fcntl

    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
    fd = os.open("/", flags)
    try:
        for part in path.parent.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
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

    Raises
    ------
    FileExistsError
        If the directory, receipt or pending plan already exists.
    """
    path = path.absolute()
    with _parent(path) as parent:
        receipt = path.name + ".unlinked.json"
        if {receipt, receipt + ".pending"}.intersection(os.listdir(parent)):
            raise FileExistsError(receipt)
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
    names = _names(public)
    if set(os.listdir(folder)) != set(names):
        raise ValueError("unexpected contents")
    return public, names


def _stamp(folder: int, name: str, *, links: int = 1) -> str:
    info = os.stat(name, dir_fd=folder, follow_symlinks=False)
    mode = 0o644 if name in _PUBLIC else 0o600
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_nlink != links
        or stat.S_IMODE(info.st_mode) != mode
    ):
        raise ValueError("unsafe file")
    return f"{info.st_ino}:{info.st_ctime_ns}:{info.st_size}"


def _names(public: dict[str, object]) -> list[str]:
    pq = "ml-dsa-87" if str(public["stem"]).startswith("gotm:key:root:") else "ml-dsa-65"
    return ["ed25519.dry-run.key.pem", f"{pq}.dry-run.key.pem", *_PUBLIC]


def _save(parent: int, name: str, record: dict[str, object], *, replace: bool) -> None:
    stage = ".rehearsal-" + secrets.token_hex(16)
    with ExitStack() as cleanup:
        _write(cleanup, parent, stage, frame_canonical_json(record), 0o600)
        if replace:
            os.replace(stage, name, src_dir_fd=parent, dst_dir_fd=parent)
            cleanup.pop_all()
        else:
            os.link(stage, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
    os.fsync(parent)


def _recover_link(parent: int, info: os.stat_result) -> None:
    # Only the initial no-replace publication can leave two names for the plan.
    for name in os.listdir(parent):
        if re.fullmatch(r"[.]rehearsal-[0-9a-f]{32}", name):
            candidate = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if os.path.samestat(info, candidate):
                os.unlink(name, dir_fd=parent)
                os.fsync(parent)
                return
    raise ValueError("unexpected link to pending plan")


def _plan(parent: int, directory: str, pending: str) -> dict[str, object]:
    from synapse_channel.core.protected_write_json import (
        ProtectedWriteJsonLimits,
        decode_protected_write_json,
    )

    try:
        info = os.stat(pending, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        with _directory(parent, directory) as folder:
            public, names = _check(folder)
            stamps = {name: _stamp(folder, name) for name in names}
            record = _metadata(folder, public["stem"])
            record.update(
                directory=directory,
                bundle=_read(folder, "bundle.json").decode(),
                digest64=public["digest64"],
                stamps=stamps,
                sizes={name: int(value.split(":")[-1]) for name, value in stamps.items()},
                unlinked={},
                observed_absent={},
                assurance="unlinked, not erased",
            )
            _save(parent, pending, record, replace=False)
            return record
    _stamp(parent, pending, links=2 if info.st_nlink == 2 else 1)
    record = decode_protected_write_json(
        _read(parent, pending), limits=ProtectedWriteJsonLimits(8192, 4, 4096, 96)
    )
    if info.st_nlink == 2:
        _validate_plan(parent, directory, record)
        _recover_link(parent, info)
        _stamp(parent, pending)
    return record


def _entries(record: dict[str, object], field: str) -> dict[str, str]:
    values = record.get(field)
    if not isinstance(values, dict) or not all(isinstance(v, str) for v in values.values()):
        raise ValueError("invalid recovery entries")
    return values


def _validate_plan(parent: int, directory: str, record: dict[str, object]) -> list[str]:
    public = identity(str(record.get("bundle")).encode())
    names = _names(public)
    stamps = _entries(record, "stamps")
    actions = _entries(record, "unlinked")
    missing = _entries(record, "observed_absent")
    done = actions.keys() | missing.keys()
    if (
        record.get("directory") != directory
        or record.get("digest64") != public["digest64"]
        or stamps.keys() != set(names)
        or not done <= set(names)
        or actions.keys() & missing.keys()
        or record.get("sizes")
        != {name: int(stamp.split(":")[-1]) for name, stamp in stamps.items()}
    ):
        raise ValueError("invalid recovery plan")
    header = _metadata(parent, public["stem"])
    header["inode"] = record.get("inode")
    fields = {
        "directory",
        "digest64",
        "bundle",
        "sizes",
        "stamps",
        "unlinked",
        "observed_absent",
        "assurance",
    }
    if (
        not header.items() <= record.items()
        or record.keys() != header.keys() | fields
        or type(header["inode"]) is not int
        or record["assurance"] != "unlinked, not erased"
        or done != set(names[: len(done)])
    ):
        raise ValueError("invalid recovery metadata")
    for value in (*actions.values(), *missing.values()):
        datetime.fromisoformat(value)
    return names


def _resume(parent: int, directory: str, pending: str, record: dict[str, object]) -> None:
    names = _validate_plan(parent, directory, record)
    actions = _entries(record, "unlinked")
    missing = _entries(record, "observed_absent")
    stamps = _entries(record, "stamps")
    done = actions.keys() | missing.keys()
    try:
        os.stat(directory, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        if done != set(names):
            raise ValueError("incomplete recovery plan") from None
        return
    with _directory(parent, directory) as folder:
        if os.fstat(folder).st_ino != record["inode"]:
            raise ValueError("directory changed")
        remaining = set(os.listdir(folder))
        if remaining not in (set(names[len(done) :]), set(names[len(done) + 1 :])):
            raise ValueError("unexpected recovery files")
        for name in remaining:
            if _stamp(folder, name) != stamps[name]:
                raise ValueError("file changed")
        for name in names:
            if name in done:
                continue
            if name in remaining:
                os.unlink(name, dir_fd=folder)
                actions[name] = datetime.now(UTC).isoformat()
            else:
                missing[name] = datetime.now(UTC).isoformat()
            os.fsync(folder)
            _save(parent, pending, record, replace=True)
        os.rmdir(directory, dir_fd=parent)


def destroy(path: Path) -> dict[str, object]:
    """Resume a marked rehearsal cleanup and publish its receipt once.

    Parameters
    ----------
    path : Path
        Original directory produced by this host.

    Returns
    -------
    dict[str, object]
        Public record distinguishing unlinks from observed absences.

    Raises
    ------
    FileExistsError
        If a final receipt already exists.
    """
    path = path.absolute()
    with _parent(path) as parent:
        receipt = path.name + ".unlinked.json"
        pending = receipt + ".pending"
        if receipt in os.listdir(parent):
            raise FileExistsError(receipt)
        record = _plan(parent, path.name, pending)
        os.fsync(parent)
        _resume(parent, path.name, pending, record)
        os.fsync(parent)
        for field in ("bundle", "stamps", "directory"):
            record.pop(field)
        _save(parent, receipt, record, replace=False)
        os.unlink(pending, dir_fd=parent)
        os.fsync(parent)
    return record
