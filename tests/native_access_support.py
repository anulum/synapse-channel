# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — real access changes for owner-only tests on POSIX and NT
"""Open a path to other principals with the platform's own access model.

POSIX mode bits say nothing on NT, where access is decided by the DACL. A test
that must see a refusal of exposed state therefore changes the mode on POSIX
and adds an Everyone entry to the real DACL on Windows.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_EVERYONE = "*S-1-1-0"
_USERS = "*S-1-5-32-545"


def _icacls(path: Path, *arguments: str) -> str:
    done = subprocess.run(
        ["icacls", str(path), *arguments],
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def expose(path: Path, mode: int) -> None:
    """Give other principals the access that ``mode`` gives group and others.

    Parameters
    ----------
    path : pathlib.Path
        An existing file or directory owned by the test.
    mode : int
        The POSIX mode to apply. On NT its group and other write bits select
        modify access for Everyone, and read access otherwise.
    """
    if os.name != "nt":
        path.chmod(mode)
        return
    right = "M" if mode & 0o022 else "R"
    _icacls(path, "/grant", f"{_EVERYONE}:({right})")


def shared_folder(path: Path) -> Path:
    """Create a folder whose content other accounts may read.

    Parameters
    ----------
    path : pathlib.Path
        The folder to create. On NT its new files inherit read access for the local
        users group, so a file without an access list of its own shows itself.

    Returns
    -------
    pathlib.Path
        The folder.
    """
    path.mkdir()
    if os.name != "nt":
        path.chmod(0o755)
    else:
        _icacls(path, "/grant", f"{_USERS}:(OI)(CI)(RX)")
    return path


def conceal(path: Path, mode: int) -> None:
    """Undo :func:`expose` so the test's temporary tree can be removed.

    Parameters
    ----------
    path : pathlib.Path
        The path given to :func:`expose`.
    mode : int
        The owner-only POSIX mode to restore.
    """
    if os.name != "nt":
        path.chmod(mode)
        return
    _icacls(path, "/remove", _EVERYONE)


@contextmanager
def no_new_files(folder: Path) -> Iterator[None]:
    """Let nobody, the account of the test included, add a file to ``folder``.

    Parameters
    ----------
    folder : pathlib.Path
        The folder. Its access is put back at the end of the block.
    """
    if os.name != "nt":
        mode = folder.stat().st_mode & 0o777
        folder.chmod(0o555)
    else:
        _icacls(folder, "/deny", f"{_EVERYONE}:(WD)")
    try:
        yield
    finally:
        if os.name != "nt":
            folder.chmod(mode)
        else:
            _icacls(folder, "/remove:d", _EVERYONE)


def still_exposed(path: Path, mode: int) -> bool:
    """Report whether the access given by :func:`expose` is still in place.

    Parameters
    ----------
    path : pathlib.Path
        The path given to :func:`expose`.
    mode : int
        The POSIX mode that :func:`expose` applied.

    Returns
    -------
    bool
        True while the mode is unchanged, or while the DACL still names Everyone.
    """
    if os.name != "nt":
        return path.stat().st_mode & 0o777 == mode
    return "SID Found" in _icacls(path, "/findsid", _EVERYONE)
