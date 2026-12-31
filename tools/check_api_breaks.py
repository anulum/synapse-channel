# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — refuse a public API break that the changelog does not declare
"""Refuse a public Python API break that the changelog does not declare.

griffe reads the ``synapse_channel`` package statically at a base commit and in
the working tree and lists what breaks a caller: a removed object, a removed or
newly required parameter, a changed default, and so on. Before 1.0 a break may
land, but only as a declared change (``docs/api-stability.md``): the broken
object's exact dotted path must appear in an unreleased ``changed`` or ``removed``
news fragment in ``changelog.d``, or in ``### Changed`` or ``### Removed`` of
``CHANGELOG.md`` under ``## [Unreleased]`` or under the version in preparation. That
is the newest version of the file while it has no tag: the commit that prepares a
release moves the fragments there. The path is matched whole, so naming a module
does not cover its members, and no other fragment type, section or released version
counts. Nothing is waived by a comment or a configuration list.

The base is the push's previous tip, or ``HEAD^`` for a pull request's merge
commit. An all-zero base (a newly created branch) is anchored at the merge base
with the default branch. The base's sources are read with ``git archive``, so the
repository is never written. A base that cannot be resolved, or a side that
cannot be loaded, fails closed. So does a griffe other than the one in the development
lock, because another version finds other breaks in the same code. Exit status: 0
when every break is declared, 1 when one is not, 2 when the comparison could not be
made.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import io
import re
import subprocess
import sys
import tarfile
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import griffe

EXIT_DECLARED = 0
EXIT_UNDECLARED = 1
EXIT_REFUSED = 2
DECLARING_SECTIONS = frozenset({"Changed", "Removed"})
"""The subsections of an unreleased section whose text can declare a break."""
FRAGMENTS = "changelog.d"
"""The towncrier news fragment directory."""
DECLARING_FRAGMENTS = (".changed.md", ".removed.md")
"""The fragment name endings whose text can declare a break."""

LOCK = Path(__file__).resolve().parents[1] / ".github/requirements/requirements-dev.txt"
"""The development lock, which names the griffe that CI compares with."""

UNRELEASED = "Unreleased"
"""The heading of the changes that no version has yet."""

_RELEASE_HEADING = re.compile(r"^## \[(?P<name>[^\]]*)\]?")
_LOCKED_GRIFFE = re.compile(r"^griffelib==([^\s\\;]+)", re.MULTILINE)
_SECTION_HEADING = re.compile(r"^### (?P<name>.+?)\s*$")


class ApiBreakRefusal(Exception):
    """The comparison could not be made, so the gate fails closed."""


@dataclass(frozen=True)
class ApiBreak:
    """One break griffe found between the base and the working tree.

    Attributes
    ----------
    path : str
        The broken object's dotted path, as the declaration must name it.
    kind : str
        griffe's description of the break.
    old : str
        The base side of the change.
    new : str
        The working-tree side of the change.
    """

    path: str
    kind: str
    old: str
    new: str


def require_locked_griffe(lock: Path) -> str:
    """Return the version of griffe that runs, or refuse one that the lock does not name.

    Parameters
    ----------
    lock : Path
        A requirements file that pins ``griffelib``.

    Returns
    -------
    str
        The version that is both installed and locked.

    Raises
    ------
    ApiBreakRefusal
        When the file cannot be read or pins no griffe, or another one is installed.
    """
    try:
        pinned = _LOCKED_GRIFFE.search(lock.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        raise ApiBreakRefusal(f"the lock cannot be read: {error}") from error
    if pinned is None:
        raise ApiBreakRefusal(f"{lock} pins no griffelib")
    running = importlib.metadata.version("griffelib")
    if running != pinned[1]:
        raise ApiBreakRefusal(
            f"griffelib {running} is installed and {pinned[1]} is locked; put the project's "
            "development environment first on PATH"
        )
    return running


def declaring_text(changelog: str, name: str = UNRELEASED) -> str:
    """Return the Changed and Removed text of one section of a changelog.

    Parameters
    ----------
    changelog : str
        The whole ``CHANGELOG.md``.
    name : str, default="Unreleased"
        The section's heading, a version or ``Unreleased``. Only the first section
        of that name is read.

    Returns
    -------
    str
        The lines under ``### Changed`` and ``### Removed`` of the section,
        joined; empty when there are none.

    Examples
    --------
    >>> declaring_text("## [Unreleased]\\n### Added\\n- `a.b`\\n### Removed\\n- `a.c`\\n")
    '- `a.c`'
    >>> declaring_text("## [Unreleased]\\n## [0.2.0]\\n### Changed\\n- `a.d`\\n", "0.2.0")
    '- `a.d`'
    """
    kept: list[str] = []
    inside = False
    declaring = False
    for line in changelog.splitlines():
        heading = _RELEASE_HEADING.match(line)
        if heading:
            if inside:
                break
            inside = heading.group("name") == name
            continue
        if not inside:
            continue
        section = _SECTION_HEADING.match(line)
        if section:
            declaring = section.group("name") in DECLARING_SECTIONS
            continue
        if declaring:
            kept.append(line)
    return "\n".join(kept)


def version_in_preparation(root: Path, changelog: str) -> str | None:
    """Return the newest version of the changelog while it is not released.

    A version is released once the tag ``v<version>`` exists. The tag of the version
    before it must be in the clone: a clone without tags cannot tell what is released.

    Parameters
    ----------
    root : Path
        Repository root with its tags fetched.
    changelog : str
        The whole ``CHANGELOG.md``.

    Returns
    -------
    str | None
        The version, or ``None`` when the newest one is released, or when the clone
        does not show that the one before it is.
    """
    headings = map(_RELEASE_HEADING.match, changelog.splitlines())
    names = [heading.group("name") for heading in headings if heading]
    versions = [name for name in names if name != UNRELEASED][:2]
    tagged = [
        _git(root, "rev-parse", "--verify", "--quiet", f"refs/tags/v{version}")[0] == 0
        for version in versions
    ]
    return versions[0] if tagged == [False, True] else None


def fragment_text(directory: Path) -> str:
    """Return the text of the unreleased ``changed`` and ``removed`` fragments.

    Parameters
    ----------
    directory : Path
        The news fragment directory.

    Returns
    -------
    str
        The fragments' text in name order, joined; empty when the directory
        holds none or does not exist.

    Raises
    ------
    OSError
        When a fragment cannot be read.
    UnicodeDecodeError
        When a fragment is not UTF-8 text.
    """
    if not directory.is_dir():
        return ""
    return "\n".join(
        path.read_text(encoding="utf-8")
        for path in sorted(directory.iterdir())
        if path.is_file() and path.name.endswith(DECLARING_FRAGMENTS)
    )


def is_declared(path: str, text: str) -> bool:
    """Return whether ``text`` names ``path`` as a whole dotted path.

    A longer path that starts or ends with ``path`` does not count, so a module
    name never covers its members. A sentence's closing full stop does.

    Examples
    --------
    >>> is_declared("pkg.mod.f", "`pkg.mod.f` now takes a runner.")
    True
    >>> is_declared("pkg.mod.f", "Changed `pkg.mod`.")
    False
    >>> is_declared("pkg.mod", "Changed `pkg.mod.f`.")
    False
    """
    pattern = rf"(?<![\w.]){re.escape(path)}(?!\w|\.\w)"
    return re.search(pattern, text) is not None


def _git(root: Path, *arguments: str) -> tuple[int, str]:
    """Run one read-only Git command in ``root``; return its status and trimmed output."""
    done = subprocess.run(
        ["git", "-C", str(root), *arguments],
        capture_output=True,
        check=False,
    )
    return done.returncode, done.stdout.decode("utf-8", "replace").strip()


def resolve_base(root: Path, base: str, default_branch: str) -> str:
    """Resolve the base revision to a commit id, or refuse it.

    Parameters
    ----------
    root : Path
        Repository root with the base's history fetched.
    base : str
        The base revision. All zeros means a newly created ref.
    default_branch : str
        The ref an all-zero base is anchored to by merge base with ``HEAD``.

    Returns
    -------
    str
        The base commit id.

    Raises
    ------
    ApiBreakRefusal
        When the base is empty or unknown, or an all-zero base has no merge base
        with the default branch.
    """
    if not base:
        raise ApiBreakRefusal("no base revision was given")
    if set(base) == {"0"}:
        status, anchor = _git(root, "merge-base", "HEAD", default_branch)
        if status != 0 or not anchor:
            raise ApiBreakRefusal(
                f"an all-zero base has no merge base with {default_branch} (git status {status})"
            )
        return anchor
    status, commit = _git(root, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}")
    if status != 0 or not commit:
        raise ApiBreakRefusal(f"the base {base!r} is not a commit in this clone")
    return commit


def export_base(root: Path, base_commit: str, search: str, destination: Path) -> Path:
    """Write the base commit's ``search`` directory under ``destination`` and return it.

    ``git archive`` reads the commit without touching the repository: no
    worktree, branch or index changes. The archive is extracted with the
    ``data`` filter, so no member can land outside ``destination``.

    Raises
    ------
    ApiBreakRefusal
        When Git cannot archive ``search`` at the base commit, or the archive
        cannot be read or extracted (including a member the filter refuses).
    """
    done = subprocess.run(
        ["git", "-C", str(root), "archive", "--format=tar", base_commit, "--", search],
        capture_output=True,
        check=False,
    )
    if done.returncode != 0:
        reason = done.stderr.decode("utf-8", "replace").strip()
        raise ApiBreakRefusal(f"git archive {base_commit[:12]} -- {search} failed: {reason}")
    try:
        with tarfile.open(fileobj=io.BytesIO(done.stdout), mode="r:") as archive:
            archive.extractall(destination, filter="data")
    except tarfile.TarError as error:
        raise ApiBreakRefusal(
            f"the archive of {base_commit[:12]} -- {search} is unreadable: {error}"
        ) from error
    return destination / search


def find_breaks(root: Path, base_commit: str, package: str, search: str) -> list[ApiBreak]:
    """Return griffe's breaks between ``base_commit`` and the working tree.

    Both sides are read from source only (no module is imported), so no code
    from either revision runs, and the repository is only read.

    Parameters
    ----------
    root : Path
        Repository root.
    base_commit : str
        The resolved base commit.
    package : str
        The top-level package to compare.
    search : str
        The source directory, relative to ``root``.

    Returns
    -------
    list[ApiBreak]
        The breaks, in griffe's order.

    Raises
    ------
    ApiBreakRefusal
        When the base cannot be exported, or griffe cannot load either side or
        compare them.
    """
    with tempfile.TemporaryDirectory(prefix="api-breaks-") as scratch:
        base_source = export_base(root, base_commit, search, Path(scratch))
        try:
            old = griffe.load(
                package,
                search_paths=[base_source],
                allow_inspection=False,
                try_relative_path=False,
            )
            new = griffe.load(
                package,
                search_paths=[root / search],
                allow_inspection=False,
                try_relative_path=False,
            )
            found = list(griffe.find_breaking_changes(old, new))
        except Exception as error:
            raise ApiBreakRefusal(f"griffe could not compare {package}: {error!r}") from error
    breaks: list[ApiBreak] = []
    for item in found:
        record = item.as_dict()
        breaks.append(
            ApiBreak(
                path=str(record["object_path"]),
                kind=str(record["kind"]),
                old=str(record["old_value"]),
                new=str(record["new_value"]),
            )
        )
    return breaks


def check(root: Path, base: str, default_branch: str, package: str, search: str) -> int:
    """Compare against the base, print every break, and return the exit status."""
    try:
        base_commit = resolve_base(root, base, default_branch)
        breaks = find_breaks(root, base_commit, package, search)
        changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
        fragments = fragment_text(root / FRAGMENTS)
    except (ApiBreakRefusal, OSError, UnicodeDecodeError) as error:
        print(f"api-breaks: refused: {error}", file=sys.stderr)
        return EXIT_REFUSED
    preparing = version_in_preparation(root, changelog)
    prepared = declaring_text(changelog, preparing) if preparing else ""
    text = "\n".join((declaring_text(changelog), prepared, fragments))
    undeclared = [item for item in breaks if not is_declared(item.path, text)]
    print(f"api-breaks: {package} against {base_commit[:12]}: {len(breaks)} break(s)")
    for item in breaks:
        state = "undeclared" if item in undeclared else "declared"
        print(f"  {state}: {item.path}: {item.kind}: {item.old} -> {item.new}")
    if undeclared:
        print(
            "api-breaks: name each undeclared path in a changelog.d fragment of type changed "
            "or removed, with what a caller must change",
            file=sys.stderr,
        )
        return EXIT_UNDECLARED
    return EXIT_DECLARED


def main(argv: Sequence[str] | None = None) -> int:
    """Run the gate from the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, help="Base revision; all zeros for a new ref.")
    parser.add_argument("--default-branch", default="origin/main")
    parser.add_argument("--package", default="synapse_channel")
    parser.add_argument("--search", default="src")
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--lock", type=Path, default=LOCK, help="The file that pins griffelib.")
    args = parser.parse_args(argv)
    try:
        require_locked_griffe(args.lock)
    except ApiBreakRefusal as error:
        print(f"api-breaks: refused: {error}", file=sys.stderr)
        return EXIT_REFUSED
    return check(args.root, args.base, args.default_branch, args.package, args.search)


if __name__ == "__main__":
    raise SystemExit(main())
