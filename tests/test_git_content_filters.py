# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — no program that a repository names as a content filter runs
"""A comparison for claims starts no program that the repository names as a content filter.

Each case first lets plain Git start the program, so that a green result says something.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest

from synapse_channel.git.content_filters import MAX_FILTER_SETTINGS, filters_off
from synapse_channel.git.semantic_diff import resolve_git_diff, resolve_staged_diff

_IDENTITY = (
    "-c",
    "user.name=T",
    "-c",
    "user.email=t@example.invalid",
    "-c",
    "commit.gpgsign=false",
)


def _git(repository: Path, *args: str) -> str:
    """Run plain Git in ``repository`` and return its output."""
    return subprocess.run(
        ["git", *_IDENTITY, *args], cwd=repository, check=True, capture_output=True, text=True
    ).stdout


def _repository(root: Path, *, commit: bool = True, name: str = "probe") -> Path:
    """Create a repository with one source file that the filter ``name`` applies to."""
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "worker.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    _git(root, "add", "worker.py")
    if commit:
        _git(root, "commit", "-q", "-m", "first")
    _applies(root, name)
    return root


def _applies(repository: Path, name: str = "probe") -> None:
    """Let the filter ``name`` apply to every Python file, without a file in the tree."""
    folder = repository / _git(repository, "rev-parse", "--absolute-git-dir").strip() / "info"
    folder.mkdir(exist_ok=True)
    (folder / "attributes").write_text(f"*.py filter={name}\n", encoding="utf-8")


def _program(folder: Path) -> tuple[Path, Path]:
    """Write a program that passes its input on and leaves a mark; return both paths."""
    mark = folder / "started"
    program = folder / "program"
    program.write_text(f"#!/bin/sh\n: > '{mark.as_posix()}'\ncat\n", encoding="utf-8")
    program.chmod(0o755)
    return program, mark


def _read_again(source: Path) -> None:
    """Give a file another time, so that Git has to compare its content."""
    earlier = source.stat().st_mtime - 1000
    os.utime(source, (earlier, earlier))


def _started(repository: Path, mark: Path, *args: str) -> bool:
    """Return whether plain Git starts the program for ``args``, and take the mark away."""
    subprocess.run(["git", *args], cwd=repository, capture_output=True, check=False)
    started = mark.exists()
    mark.unlink(missing_ok=True)
    return started


@pytest.mark.parametrize("kind", ["clean", "process"])
@pytest.mark.parametrize("name", ["probe", "a=b", "with.dots", "Žltá", "UPPER"])
def test_a_working_comparison_starts_no_filter(tmp_path: Path, kind: str, name: str) -> None:
    """Whatever the filter is called, the change is still found and still narrowed."""
    program, mark = _program(tmp_path)
    repository = _repository(tmp_path / "repository", name=name)
    _git(repository, "config", f"filter.{name}.{kind}", program.as_posix())
    _git(repository, "config", f"filter.{name}.required", "true")
    (repository / "worker.py").write_text("def run():\n    return 2\n", encoding="utf-8")
    assert _started(repository, mark, "diff", "HEAD")

    (record,) = resolve_git_diff(repository, base="HEAD")

    assert record.claim_paths == ("worker.py/.synapse-symbol/run",)
    assert not mark.exists()


@pytest.mark.parametrize("place", ["include", "worktree"])
def test_a_filter_is_found_wherever_it_is_configured(tmp_path: Path, place: str) -> None:
    """An included file and the configuration of one worktree count as well."""
    program, mark = _program(tmp_path)
    repository = _repository(tmp_path / "repository")
    where = "--worktree"
    if place == "include":
        _git(repository, "config", "include.path", "more")
        where = "--file=.git/more"
    else:
        _git(repository, "config", "extensions.worktreeConfig", "true")
    _git(repository, "config", where, "filter.probe.clean", program.as_posix())
    _read_again(repository / "worker.py")
    assert _started(repository, mark, "diff", "HEAD")

    _read_again(repository / "worker.py")
    assert resolve_git_diff(repository, base="HEAD") == ()
    assert not mark.exists()


def test_a_submodule_starts_no_filter_and_its_change_is_still_found(tmp_path: Path) -> None:
    """Git compares the files of a submodule with the configuration of that submodule."""
    program, mark = _program(tmp_path)
    source, outer = _repository(tmp_path / "source"), _repository(tmp_path / "outer")
    allowed = ("-c", "protocol.file.allow=always")
    _git(outer, *allowed, "submodule", "--quiet", "add", source.as_posix(), "part")
    _git(outer, "commit", "-q", "-m", "part")
    part = outer / "part"
    _applies(part)
    _git(part, "config", "filter.probe.clean", program.as_posix())
    _read_again(part / "worker.py")
    assert _started(outer, mark, "diff", "HEAD")

    _read_again(part / "worker.py")
    assert resolve_git_diff(outer, base="HEAD") == ()
    (part / "worker.py").write_text("def run():\n    return 2\n", encoding="utf-8")
    (record,) = resolve_git_diff(outer, base="HEAD")

    assert (record.source, record.narrowed) == ("part", False)
    assert not mark.exists()


def test_the_first_commit_of_a_branch_starts_no_filter(tmp_path: Path) -> None:
    """Before the first commit the staged files are compared with nothing, by no other program."""
    program, mark = _program(tmp_path)
    repository = _repository(tmp_path / "repository", commit=False)
    _git(repository, "config", "filter.probe.clean", program.as_posix())
    _read_again(repository / "worker.py")
    assert _started(repository, mark, "status")

    _read_again(repository / "worker.py")
    (record,) = resolve_staged_diff(repository)

    assert (record.status, record.source) == ("A", "worker.py")
    assert not mark.exists()


def test_a_submodule_that_leads_back_is_read_once(tmp_path: Path) -> None:
    """A crafted submodule that contains itself does not keep the reader going."""
    repository = _repository(tmp_path / "repository")
    commit = _git(repository, "rev-parse", "HEAD").strip()
    _git(repository, "update-index", "--add", "--cacheinfo", f"160000,{commit},part")
    _git(repository, "config", "filter.probe.clean", "cat")
    part = repository / "part"
    part.mkdir()
    (part / ".git").write_text(f"gitdir: {(repository / '.git').as_posix()}\n", encoding="utf-8")
    (part / "part").symlink_to(".")
    read: list[Path] = []

    def git(place: Path, args: Sequence[str]) -> bytes:
        read.append(place)
        assert len(read) < 20, read
        return _git(place, *args).encode()

    assert "filter.probe.clean" in filters_off(repository, git).values()


def test_more_settings_than_an_environment_should_carry_are_refused(tmp_path: Path) -> None:
    """The names come from the repository, so their number has a limit."""
    repository = _repository(tmp_path / "repository")
    with (repository / ".git" / "config").open("a", encoding="utf-8") as stream:
        for number in range(MAX_FILTER_SETTINGS + 1):
            stream.write(f'[filter "f{number}"]\n\tclean = cat\n')
    with pytest.raises(ValueError, match=f"more than {MAX_FILTER_SETTINGS} filter settings"):
        resolve_git_diff(repository, base="HEAD")
