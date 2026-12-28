# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — which files the processes of this user hold
"""Tell which files are still open or mapped, from the process table alone.

``lsof`` also asks the file system of every file that any process has open. One remote
mount that does not answer then stops a test that has nothing to do with it. The names in
the process table are read without asking any file system.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Iterator
from contextlib import suppress
from pathlib import Path


def paths_in_use(paths: Iterable[Path]) -> frozenset[Path]:
    """Return the files that a process of this user holds open or mapped.

    Parameters
    ----------
    paths : Iterable[Path]
        Existing files. A symbolic link counts as the file it leads to.

    Returns
    -------
    frozenset[Path]
        Those of ``paths`` in use. A process of another user, or one that ends during
        the look, adds nothing.
    """
    wanted = {str(path.resolve()): path for path in paths}
    return frozenset(
        wanted[name]
        for process in Path("/proc").iterdir()
        if process.name.isdigit()
        for name in _held_names(process)
        if name in wanted
    )


def _held_names(process: Path) -> Iterator[str]:
    """Yield the names of the files that one process has mapped or open."""
    with suppress(FileNotFoundError, PermissionError, ProcessLookupError):
        for line in (process / "maps").read_text(errors="surrogateescape").splitlines():
            yield line.split(maxsplit=5)[-1]
        for descriptor in (process / "fd").iterdir():
            with suppress(FileNotFoundError):
                yield os.readlink(descriptor)
