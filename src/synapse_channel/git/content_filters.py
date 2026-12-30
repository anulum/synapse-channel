# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — keep a repository's content filters from running
"""Switch off the content filters that a repository configures.

Git starts the programs under ``filter.<name>`` when it compares the files of a worktree
with what it has stored. The names are free, so no fixed list of settings covers them. The
names are therefore read from the configuration first, which starts no program, and each of
their settings is made empty: no command, and not required.

The settings go through the environment and not through ``-c``. A name may hold an equals
sign, where ``-c`` would end it, and Git hands the environment on to the commands that it
runs inside a submodule.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

MAX_FILTER_SETTINGS = 1000
"""More settings of filters than a real repository has; an environment has a limit too."""

GitRead = Callable[[Path, Sequence[str]], bytes]
"""Run one reading Git command in a folder and return its output, or raise ``ValueError``."""


def filters_off(worktree: Path, read: GitRead) -> dict[str, str]:
    """Return the environment in which Git starts no content filter of ``worktree``.

    A file whose filter would have given the stored content again then counts as changed.

    Parameters
    ----------
    worktree : Path
        A folder of the worktree that Git is about to compare.
    read : GitRead
        Runs a reading Git command there and in each submodule.

    Returns
    -------
    dict[str, str]
        Settings that Git ranks above every configuration file, for the repository and its
        checked-out submodules; empty when none of them configures a filter.

    Raises
    ------
    ValueError
        When the configuration cannot be read or names more than
        :data:`MAX_FILTER_SETTINGS` settings of filters.
    """
    found: set[str] = set()
    for place in _worktrees(worktree, read):
        listed = read(place, ["config", "--null", "--name-only", "--list"])
        found.update(os.fsdecode(n) for n in listed.split(b"\0") if n.startswith(b"filter."))
    if len(found) > MAX_FILTER_SETTINGS:
        raise ValueError(f"the repository has more than {MAX_FILTER_SETTINGS} filter settings")
    environment = {"GIT_CONFIG_COUNT": str(len(found))} if found else {}
    for number, name in enumerate(sorted(found)):
        environment[f"GIT_CONFIG_KEY_{number}"] = name
        environment[f"GIT_CONFIG_VALUE_{number}"] = ""
    return environment


def _worktrees(worktree: Path, read: GitRead) -> Iterator[Path]:
    """Yield the top of ``worktree`` and of every checked-out submodule that Git would enter.

    A submodule can lead back to a folder that was read already; each is read once.
    """
    pending = [worktree]
    seen: set[Path] = set()
    while pending:
        shown = read(pending.pop(), ["rev-parse", "--show-toplevel"])
        top = Path(os.fsdecode(shown.removesuffix(b"\n")))
        if top in seen:
            continue
        seen.add(top)
        yield top
        for entry in read(top, ["ls-files", "--stage", "-z"]).split(b"\0"):
            submodule = top / os.fsdecode(entry.partition(b"\t")[2])
            if entry.startswith(b"160000 ") and os.path.lexists(submodule / ".git"):
                pending.append(submodule)
