# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — local Git repository boundary
"""Find the boundary for files that must stay outside a worktree."""

from __future__ import annotations

from pathlib import Path


def discover_repository_root(start: str | Path) -> Path | None:
    """Return the nearest lexical ``.git`` ancestor of ``start``."""
    candidate = Path(start).expanduser().absolute()
    if not candidate.is_dir():
        candidate = candidate.parent
    for directory in (candidate, *candidate.parents):
        if (directory / ".git").exists():
            return directory.resolve()
    return None
