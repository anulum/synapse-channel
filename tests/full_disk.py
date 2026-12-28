# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — storage that takes no bytes from one process
"""Let the kernel refuse every byte that one process writes into a file.

A really full disk would hurt every program of the host. The kernel's file size limit
refuses the same writes for one process alone, with a real error of the operating
system (``EFBIG``), and another process can lift it while the first one runs. Pipes,
sockets and terminals are not files in this sense and keep working. Linux only, because
only Linux lets a process set the limit of another one.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from pathlib import Path


@contextlib.contextmanager
def no_room_for_files(pid: int = 0) -> Iterator[None]:
    """Refuse every byte that the process ``pid`` writes into a file until the block ends.

    Its log is refused as well. Programs that it starts meanwhile inherit the limit.

    Parameters
    ----------
    pid : int, default=0
        Process of this account; ``0`` is the calling one.

    Yields
    ------
    None
        While the limit holds. A process that ended meanwhile needs no other limit.
    """
    import resource

    soft, hard = resource.prlimit(pid, resource.RLIMIT_FSIZE)
    resource.prlimit(pid, resource.RLIMIT_FSIZE, (0, hard))
    try:
        yield
    finally:
        with contextlib.suppress(ProcessLookupError):
            resource.prlimit(pid, resource.RLIMIT_FSIZE, (soft, hard))


class RefusedWrites:
    """See from outside that a program tried to write into a folder and could not.

    Each attempt puts a file into the folder and takes it away again, and both change the
    time of the folder. Three changes after the first look therefore hold one whole
    attempt, whichever half came first. Two changes in one tick of the clock count as one,
    so a fast attempt is only seen later, never too early.

    Parameters
    ----------
    folder : Path
        The folder, which need not exist yet.
    """

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._times: set[int] = set()

    def seen(self) -> bool:
        """Look at the folder once more.

        Returns
        -------
        bool
            Whether one whole attempt failed since the first look.
        """
        with contextlib.suppress(FileNotFoundError):
            self._times.add(self._folder.stat().st_mtime_ns)
        return len(self._times) > 3
