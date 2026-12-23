# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — files with history, closed to other accounts
"""Close files that hold the history to other accounts, as far as the file system can.

The mode of :func:`os.open` and :func:`os.chmod` protects nothing on Windows, where a
new file takes over the access list of its folder. These functions give such a file an
access list of its own there. They serve the store, its backups and the relay log,
which must keep working on a file system without permissions, such as FAT; a file
that holds a key or a token uses :func:`~synapse_channel.core.secure_path.open_new_owner_only_file`,
which refuses such a file system.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from pathlib import Path
from typing import Final

from synapse_channel.core.secure_path import SecurePathError, apply_owner_only_file


def _owner_mode(path: str | Path) -> None:
    os.chmod(path, 0o600)


_CLOSE: Final[Callable[[str | Path], None]] = {"nt": apply_owner_only_file}.get(
    os.name, _owner_mode
)


def close_private_file(path: str | Path) -> None:
    """Close an existing file to other accounts where the file system can.

    Parameters
    ----------
    path : str | Path
        File to restrict. A missing file and a file system without permissions are
        passed over: the caller's data stays usable, and SECURITY.md names the limit.
    """
    with contextlib.suppress(OSError, SecurePathError):
        _CLOSE(path)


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
