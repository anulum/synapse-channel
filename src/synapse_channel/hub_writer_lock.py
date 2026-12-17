# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — hub-lifetime OS writer lock beside an on-disk event store
"""Coordinate exclusive hub ownership of an on-disk event store via ``<db>.writer.lock``.

SQLite WAL mode lets an idle serving hub hold no write transaction, so a second
hub process or an offline key-rotation tool could otherwise mutate the store or
its companion key files concurrently. This module places one OS-backed advisory
lock beside the canonical database path for the entire lifetime of a serving
hub process and refuses a second holder immediately.

Non-hub :class:`~synapse_channel.core.persistence.EventStore` callers (such as
read/inspect/stream helpers) keep SQLite's existing concurrency untouched.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from synapse_channel.advisory_lock import locked
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.secure_path import SecurePathError

HUB_WRITER_LOCK_SUFFIX = ".writer.lock"
"""Suffix of the advisory writer-lock file placed beside a hub's event store."""

__all__ = [
    "HUB_WRITER_LOCK_SUFFIX",
    "HubWriterLockError",
    "hold_hub_writer_lock",
    "hold_hub_writer_locks",
    "hub_writer_lock_path",
]


class HubWriterLockError(SynapseError, RuntimeError):
    """Raised when the hub event-store writer lock cannot be acquired safely."""

    code = "hub_writer_lock"


def hub_writer_lock_path(db_path: str | Path) -> Path:
    """Return the canonical ``<db>.writer.lock`` path for an on-disk event store.

    Parameters
    ----------
    db_path : str | Path
        Filesystem path of the hub's SQLite event store.

    Returns
    -------
    Path
        Resolved path with :data:`HUB_WRITER_LOCK_SUFFIX` appended.

    Raises
    ------
    ValueError
        When ``db_path`` is empty or ``":memory:"``.
    """
    raw = str(db_path)
    if not raw or raw == ":memory:":
        raise ValueError("in-memory event store has no filesystem writer lock")
    resolved = Path(raw).resolve()
    return Path(f"{resolved}{HUB_WRITER_LOCK_SUFFIX}")


@contextmanager
def hold_hub_writer_lock(
    db_path: str | Path,
    *,
    purpose: str = "hub event store writer lock",
) -> Iterator[Path]:
    """Acquire and hold the non-blocking exclusive writer lock for ``db_path``.

    The lock file lives beside the resolved database path so relative spellings
    and symlinks to the same database contend on the same lock. Existing parent
    directory permissions (for example ``0755`` or shared ``/tmp``) are never
    mutated, while the lock file itself is created owner-only and proven
    owner-only through its opened descriptor before taking the OS advisory lock.
    The kernel releases the lock automatically when the process exits or dies.

    Parameters
    ----------
    db_path : str | Path
        On-disk event-store path.
    purpose : str, default="hub event store writer lock"
        Human label placed in security and acquisition failure messages.

    Yields
    ------
    pathlib.Path
        Path to the held ``<db>.writer.lock`` file.

    Raises
    ------
    HubWriterLockError
        When another hub or writer already holds the lock, or when the lock
        path fails owner-only / non-symlink / regular-file validation.
    ValueError
        When ``db_path`` is empty or ``":memory:"``.
    """
    lock_path = hub_writer_lock_path(db_path)
    with contextlib.ExitStack() as stack:
        try:
            acquired = stack.enter_context(
                locked(
                    lock_path,
                    blocking=False,
                    purpose=purpose,
                    private_parent=False,
                )
            )
        except (OSError, SecurePathError) as exc:
            raise HubWriterLockError(f"cannot acquire hub writer lock {lock_path}: {exc}") from exc
        if not acquired:
            raise HubWriterLockError(
                f"event store {db_path} is already held by another hub or writer ({lock_path})"
            )
        yield lock_path


@contextmanager
def hold_hub_writer_locks(
    db_paths: Iterable[str | Path],
    *,
    purpose: str = "hub event store writer lock",
) -> Iterator[tuple[Path, ...]]:
    """Acquire non-blocking exclusive writer locks for distinct on-disk stores.

    Paths are deduplicated by canonical lock path, ``""`` and ``":memory:"`` are
    skipped, and locks are acquired in sorted canonical order so concurrent
    multi-store offline commands cannot deadlock.

    Parameters
    ----------
    db_paths : Iterable[str | Path]
        On-disk event-store paths to lock for the duration of an offline write.
    purpose : str, default="hub event store writer lock"
        Human label placed in security and acquisition failure messages.

    Yields
    ------
    tuple of pathlib.Path
        Canonical lock paths held for the duration of the block.
    """
    canonical: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    for db_path in db_paths:
        raw = str(db_path)
        if not raw or raw == ":memory:":
            continue
        lock_path = hub_writer_lock_path(raw)
        if lock_path not in seen:
            seen.add(lock_path)
            canonical.append((raw, lock_path))
    canonical.sort(key=lambda item: str(item[1]))
    with contextlib.ExitStack() as stack:
        held = tuple(
            stack.enter_context(hold_hub_writer_lock(raw, purpose=purpose))
            for raw, _lock_path in canonical
        )
        yield held
