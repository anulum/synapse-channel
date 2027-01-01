# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — file-scope overlap detection for work claims
"""Worktree- and path-scoped overlap detection for task claims.

The bus's scoped-authority promise is that one hub refuses overlapping live
claims. A claim may declare *where* it works: a ``worktree`` label (isolated Git
worktrees over a shared ``.git`` do not contend) and a set of ``paths`` it
intends to touch. This module decides, purely and
deterministically, whether two such scopes overlap.

The overlap model is the precise file-ownership-decomposition case: each declared
path is a file or a directory subtree, and two paths overlap when one is the
other or an ancestor directory of the other. Wildcard-glob algebra (``*``/``?``)
is intentionally out of scope for this version — declared paths are literal files
or directory prefixes — so the result is exact, never a heuristic guess. An empty
path set means the claim owns the *whole* worktree and therefore conflicts with
any other claim in that worktree.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence

logger = logging.getLogger("synapse.scoping")

DEFAULT_WORKTREE = ""
"""Label for the shared/default working tree when a claim names no worktree."""

MAX_DECLARED_PATHS = 512
"""Upper bound on distinct declared paths per claim before the scope is widened.

A claim that declares more distinct paths than this is treated as owning the whole
worktree (see :func:`normalise_paths`). The bound caps the ``O(n·m)`` cost of
pairwise overlap checks and widening — rather than dropping paths — keeps the
result conservative: it never *misses* a conflict, it only over-claims.
"""

MAX_PATH_LENGTH = 4096
"""Upper bound on the length of a single declared path before the scope is widened.

A path longer than this — or one carrying non-printable characters — is not a real
declared scope (a real message is also bounded by the hub's ``--max-msg-kb`` cap), so
:func:`normalise_paths` widens the claim to the whole worktree rather than trust or
scan it. Conservative, like the count bound: it never misses a conflict.
"""


def normalize_path(path: str) -> str:
    """Keep the original spelling of :func:`normalise_path` for callers."""
    return normalise_path(path)


def normalise_path(path: str) -> str:
    """Normalise a declared path to canonical in-worktree segments.

    The path is split on ``/`` and rebuilt: surrounding whitespace, empty
    segments (so ``//`` collapses), and ``.`` segments are dropped. Absolute paths
    and any ``..`` segment are traversal-like declarations, so they widen to the
    tree root (``""``). This is conservative: a suspicious or host-rooted scope
    may over-claim, but it cannot under-claim and miss a real file conflict.

    Parameters
    ----------
    path : str
        A declared file or directory path.

    Returns
    -------
    str
        The normalised path (``""`` for a path that names the tree root).

    Examples
    --------
    >>> normalise_path(" src//core/./scoping.py ")
    'src/core/scoping.py'
    >>> normalise_path("../etc/passwd")
    ''
    >>> normalise_path("/abs/path")
    ''
    """
    normalised = path.strip().replace("\\", "/")
    if normalised.startswith("/"):
        return ""
    segments: list[str] = []
    for segment in normalised.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            return ""
        segments.append(segment)
    return "/".join(segments)


def paths_overlap(a: str, b: str) -> bool:
    """Return whether two declared paths cover any common file.

    Two paths overlap when, after normalisation, they are equal or one is an
    ancestor directory of the other. The empty (root) path covers the whole tree
    and therefore overlaps everything.

    Parameters
    ----------
    a : str
        Declared file or directory path.
    b : str
        Other declared file or directory path.

    Returns
    -------
    bool
        ``True`` if the paths share at least one file.

    Examples
    --------
    >>> paths_overlap("src", "src/core/scoping.py")
    True
    >>> paths_overlap("src/a", "src/ab")
    False
    >>> paths_overlap("", "docs")
    True
    """
    na, nb = normalise_path(a), normalise_path(b)
    if na == nb:
        return True
    if na == "" or nb == "":
        return True
    return nb.startswith(na + "/") or na.startswith(nb + "/")


def scopes_conflict(
    worktree_a: str,
    paths_a: Sequence[str],
    worktree_b: str,
    paths_b: Sequence[str],
) -> bool:
    """Return whether two claim scopes contend for the same files.

    Scopes in different worktrees never conflict. Within the same worktree, an
    empty path set means the claim owns the whole tree (conflicts with any other
    claim there); otherwise the scopes conflict when any declared path of one
    overlaps any declared path of the other.

    Parameters
    ----------
    worktree_a : str
        Worktree label of the first claim.
    paths_a : Sequence[str]
        Declared paths of the first claim; empty means the whole worktree.
    worktree_b : str
        Worktree label of the second claim.
    paths_b : Sequence[str]
        Declared paths of the second claim; empty means the whole worktree.

    Returns
    -------
    bool
        ``True`` if the two scopes contend for at least one file.

    Examples
    --------
    >>> scopes_conflict("main", ["src"], "main", ["src/core"])
    True
    >>> scopes_conflict("main", ["src"], "feature", ["src"])
    False
    >>> scopes_conflict("main", [], "main", ["docs"])
    True
    """
    if worktree_a != worktree_b:
        return False
    if not paths_a or not paths_b:
        return True
    return any(paths_overlap(a, b) for a in paths_a for b in paths_b)


def normalize_paths(paths: Iterable[str], max_declared_paths: int | None = None) -> tuple[str, ...]:
    """Keep the original spelling of :func:`normalise_paths` for callers."""
    return normalise_paths(paths, max_declared_paths)


def normalise_paths(paths: Iterable[str], max_declared_paths: int | None = None) -> tuple[str, ...]:
    """Normalise and de-duplicate a set of declared paths, preserving order.

    Empty results (paths that normalise to the tree root) collapse the set to a
    single root entry, since owning the root already implies the whole tree.

    Parameters
    ----------
    paths : Iterable[str]
        Raw declared paths.
    max_declared_paths : int | None, default=None
        Most distinct paths to keep before the scope is widened to the whole
        worktree. Clamped up to ``1``. ``None`` (the default) uses
        :data:`MAX_DECLARED_PATHS`.

    Returns
    -------
    tuple[str, ...]
        Normalised, order-preserving, duplicate-free paths; ``("",)`` if any entry
        names the tree root, is traversal-like, absolute, over-long
        (:data:`MAX_PATH_LENGTH`) or non-printable, or the distinct count exceeds
        the cap; ``()`` if the input is empty.

    Examples
    --------
    >>> normalise_paths(["src/a", "./src/a", "docs"])
    ('src/a', 'docs')
    >>> normalise_paths(["src", "../outside"])
    ('',)
    >>> normalise_paths([])
    ()
    """
    cap = MAX_DECLARED_PATHS if max_declared_paths is None else max(1, int(max_declared_paths))
    seen: set[str] = set()
    out: list[str] = []
    for raw in paths:
        # An over-long or non-printable path is not a real declared scope; widen to the
        # whole worktree (conservative) rather than trust or scan it. The raw value is
        # never logged — it may be huge or carry control characters.
        if len(raw) > MAX_PATH_LENGTH:
            logger.debug(
                "widening claim scope: a declared path exceeds %d characters", MAX_PATH_LENGTH
            )
            return ("",)
        if not raw.isprintable():
            logger.debug("widening claim scope: a declared path has non-printable characters")
            return ("",)
        norm = normalise_path(raw)
        if norm == "":
            return ("",)
        if norm not in seen:
            seen.add(norm)
            out.append(norm)
            # Too many distinct paths: widen to the whole worktree rather than pay
            # an unbounded pairwise overlap cost. Conservative — never misses a
            # conflict; an agent wanting many files should claim their parent dir.
            if len(out) > cap:
                return ("",)
    return tuple(out)
