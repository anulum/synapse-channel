# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the tmux server of one test run, and the end of those left behind
"""Hold a private tmux directory for one test run and end the servers of dead runs.

A run that is killed cannot stop its own tmux server. The next run does it. Each run
holds a file lock inside its directory for as long as it lives, and the kernel drops
that lock however the run ends. A lock that another run can take therefore proves that
the owner is gone. A directory without the lock file proves nothing and stays.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

from hang_guard import HANG_GUARD_SECONDS

PREFIX = "syn-tmux-"
HELD = "held-by-test-run"


def _take(path: Path, flags: int) -> int | None:
    """Return an open descriptor that holds the lock of ``path``, or None when it is taken."""
    import fcntl

    descriptor = os.open(path, flags | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(descriptor)
        return None
    return descriptor


def _end(directory: Path, *, answer_within: float = HANG_GUARD_SECONDS) -> bool:
    """Stop every server whose socket lies in ``directory`` and remove the directory.

    A test may start servers under names of its own beside the default one. A server that
    does not answer keeps the directory: its socket is the only way to reach it later.
    """
    tmux = shutil.which("tmux")
    sockets = (directory / f"tmux-{os.getuid()}").glob("*") if tmux is not None else ()
    for server in sorted(sockets):
        try:
            subprocess.run(
                [str(tmux), "-S", str(server), "kill-server"],
                capture_output=True,
                check=False,
                timeout=answer_within,
            )
        except subprocess.TimeoutExpired:
            return False
    shutil.rmtree(directory, ignore_errors=True)
    return True


def end_servers_of_dead_runs(parent: Path, *, answer_within: float = 10.0) -> list[Path]:
    """End every private server under ``parent`` whose test run no longer lives.

    Parameters
    ----------
    parent : Path
        The directory that holds the private directories.
    answer_within : float, default=10.0
        Seconds that one server may take to answer. One that does not is left for the
        next run, so this limit fails no test.

    Returns
    -------
    list of Path
        The directories removed. One that belongs to a live run, to another account or to
        nobody known is left alone, and so is one whose server does not answer.
    """
    ended = []
    for directory in sorted(parent.glob(f"{PREFIX}*")):
        with contextlib.suppress(OSError):
            if directory.is_symlink() or directory.stat().st_uid != os.getuid():
                continue
            descriptor = _take(directory / HELD, os.O_RDWR)
            if descriptor is None:
                continue
            try:
                if _end(directory, answer_within=answer_within):
                    ended.append(directory)
            finally:
                os.close(descriptor)
    return ended


@contextlib.contextmanager
def private_tmux_directory(parent: Path) -> Iterator[Path]:
    """Yield a fresh owner-only directory for the sockets of this run's tmux server.

    Parameters
    ----------
    parent : Path
        Where the directory is made; short enough for a socket path.

    Yields
    ------
    Path
        The directory. Its servers are stopped and it is removed at the end.
    """
    directory = Path(tempfile.mkdtemp(prefix=PREFIX, dir=parent))
    # The lock is taken before the file gets its name, so no other run can find it free.
    unnamed = directory / f"{HELD}.new"
    descriptor = _take(unnamed, os.O_RDWR | os.O_CREAT | os.O_EXCL)
    assert descriptor is not None
    unnamed.rename(directory / HELD)
    try:
        yield directory
    finally:
        _end(directory)
        os.close(descriptor)
