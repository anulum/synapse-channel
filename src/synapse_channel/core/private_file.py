# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — files with history, closed to other accounts
"""Close files that hold the history to other accounts, as far as the file system can.

A new file is closed from its first moment: whoever opens a file before it is
restricted may go on reading it afterwards. The mode of :func:`os.open` protects
nothing on Windows, where a new file takes over the access list of its folder, so it
is made there with an access list of its own. These functions serve the store, its
backups and the relay log, which must keep working on a file system without
permissions, such as FAT; the log then names the folder that stays open. A file
that holds a key or a token uses :func:`~synapse_channel.core.secure_path.open_new_owner_only_file`,
which refuses such a file system.
"""

from __future__ import annotations

import contextlib
import logging
import os
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Final

from synapse_channel.core.secure_path import (
    SecurePathCreateError,
    SecurePathError,
    apply_owner_only_file,
    open_new_owner_only_file,
)

logger = logging.getLogger(__name__)


def _owner_mode(path: str | Path) -> None:
    os.chmod(path, 0o600)


_CLOSE: Final[Callable[[str | Path], None]] = {"nt": apply_owner_only_file}.get(
    os.name, _owner_mode
)


@lru_cache(maxsize=256)
def _report_open_folder(folder: str) -> None:
    """Say once for each folder that its files stay open to other accounts."""
    logger.warning(
        "private files in %s cannot be closed to other accounts; "
        "use a folder that only this account may read",
        folder,
    )


def close_private_file(path: str | Path) -> None:
    """Close an existing file to other accounts where the file system can.

    Parameters
    ----------
    path : str | Path
        File to restrict. A missing file and a file system without permissions are
        passed over: the caller's data stays usable, SECURITY.md names the limit, and
        the log names the folder.
    """
    try:
        _CLOSE(path)
    except (OSError, SecurePathError):
        if os.path.exists(path):
            _report_open_folder(str(Path(path).parent))


def open_private_file(path: str | Path) -> int:
    """Create ``path`` closed to other accounts and return a descriptor to write it.

    Parameters
    ----------
    path : str | Path
        File to create. An existing file is left untouched and ends in a
        ``FileExistsError``; any other failure to create it in an ``OSError``.

    Returns
    -------
    int
        Descriptor open for writing; the caller closes it.
    """
    try:
        return open_new_owner_only_file(path, strict=True)
    except SecurePathCreateError:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    close_private_file(path)
    return descriptor


def create_private_file(path: str | Path) -> None:
    """Create ``path`` empty and closed to other accounts, before anything is written.

    Parameters
    ----------
    path : str | Path
        File to create, as in :func:`open_private_file`.
    """
    os.close(open_private_file(path))


def prepare_private_file(path: str | Path) -> None:
    """Create ``path`` closed to other accounts before a library opens it by name.

    SQLite makes a new file with the mode that the umask leaves, or with the access
    list of the folder. It takes an empty file for a new database.

    Parameters
    ----------
    path : str | Path
        File that may be absent. An existing file is left as it is, and a file that
        cannot be created is left to the library, which reports it in its own words.
    """
    with contextlib.suppress(OSError):
        create_private_file(path)
