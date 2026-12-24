# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — SQLite files that no other account may read
"""Let SQLite open private databases without making a file that others may read.

SQLite makes a new database with the mode that the umask leaves, or with the access
list of the folder, and closing it afterwards leaves a moment in which another account
may open it and go on reading. So the files are made here, closed, and SQLite, which
takes an empty file for a new database and for an absent side file, fills them.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any
from urllib.parse import quote

from synapse_channel.core.private_file import close_private_file, create_private_file
from synapse_channel.core.secure_path import SecurePathNotClosedError


def database_uri(path: str | Path, *, mode: str) -> str:
    """Return the address under which SQLite opens a file and never makes one.

    Parameters
    ----------
    path : str | Path
        Filesystem path of the database, also on a network share of Windows.
    mode : str
        ``ro`` to read or ``rw`` to read and write.

    Returns
    -------
    str
        The ``file:`` address with an empty host and every special character escaped.
    """
    name = Path(path).absolute().as_posix()
    root = "" if name.startswith("/") else "/"
    return f"file://{root}{quote(os.fsencode(name), safe='/:')}?mode={mode}"


def private_database_uri(path: str | Path) -> str:
    """Make ``path`` closed to other accounts if it is absent, and return its address.

    Parameters
    ----------
    path : str | Path
        Filesystem path of the database. An existing file is left as it is, and a link
        to a file that is absent gets that file. A new file that does not close is an
        error, except on a file system that keeps no permissions.

    Returns
    -------
    str
        The address that opens the file and never makes it. If the folder takes no new
        file, SQLite reports the absent database in its own words.

    Raises
    ------
    SecurePathNotClosedError
        When the file system keeps permissions and the new file stays open to others.
    """
    try:
        create_private_file(os.path.realpath(path))
    except SecurePathNotClosedError:
        raise
    except OSError:
        pass  # It exists, or the folder takes none: SQLite only opens it and says which.
    return database_uri(path, mode="rw")


@contextmanager
def closing_new_side_files(path: str | Path, *, keep: bool = False) -> Iterator[None]:
    """Keep the ``-wal`` and ``-shm`` files closed that a reading of the block makes.

    On POSIX SQLite gives them the owner and the mode of the database. On Windows they
    would take over the access list of the folder, so they are made here, before the
    block. Whatever the end of the block, the files that were absent are closed then,
    because another process may have removed one in between and SQLite made it again.
    One that was there before belongs to a hub that runs, which has closed it.

    Parameters
    ----------
    path : str | Path
        Filesystem path of the database. Nothing is done for one that is absent.
    keep : bool, default=False
        Leave the files that the block did not use, for a caller that turns the
        write-ahead log on next. A block that fails leaves none of them.
    """
    # SQLite follows a link on POSIX before it names the side files, on Windows it does not.
    name = os.path.realpath(path) if os.name == "posix" else str(path)
    sides = (f"{name}-wal", f"{name}-shm") if os.path.isfile(name) else ()
    absent = [side for side in sides if not _in_use(side)]
    done = False
    try:
        for side in absent:
            _BEFORE(side)
        yield
        done = True
    finally:
        for side in absent:
            close_private_file(side)
            if not (keep and done):
                _AFTER(side)


@contextmanager
def first_reading(connection: Any, path: str | Path, *, keep: bool = False) -> Iterator[None]:
    """Read a store for the first time over an open connection, which a failure closes.

    That reading makes the side files, as in :func:`closing_new_side_files`. The
    connection is closed when they cannot be made, and otherwise before they are
    removed, because Windows removes no file that is open.

    Parameters
    ----------
    connection : Any
        Connection of either driver that has read nothing yet.
    path : str | Path
        Filesystem path of its database.
    keep : bool, default=False
        As in :func:`closing_new_side_files`.
    """
    with (
        _closed_on_failure(connection),
        closing_new_side_files(path, keep=keep),
        _closed_on_failure(connection),
    ):
        yield


@contextmanager
def _closed_on_failure(connection: Any) -> Iterator[None]:
    """Close the connection when the block fails; a second call does nothing."""
    try:
        yield
    except BaseException:
        connection.close()
        raise


def _in_use(side: str) -> bool:
    """Return whether a side file has content; SQLite takes an empty one for absent."""
    try:
        return os.path.getsize(side) > 0
    except FileNotFoundError:
        return False


def _make_side_file(side: str) -> None:
    """Make an absent side file closed to others; close an empty one that is there.

    A folder that takes no new file takes none of SQLite either, which reads a store
    without a write-ahead log all the same.
    """
    try:
        create_private_file(side)
    except SecurePathNotClosedError:
        raise
    except OSError:
        close_private_file(side)


def _remove_unused_side_file(side: str) -> None:
    """Remove a side file that nobody took over; Windows keeps one that is open."""
    if not _in_use(side):
        with suppress(OSError):
            os.unlink(side)


def _leave_to_sqlite(side: str) -> None:
    """Do nothing where SQLite itself gives a side file the mode of the database."""


_BEFORE, _AFTER = {"nt": (_make_side_file, _remove_unused_side_file)}.get(
    os.name, (_leave_to_sqlite, _leave_to_sqlite)
)
"""What happens to an absent side file before and after a block on this system."""
