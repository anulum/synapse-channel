# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the structure budget judges every pushed commit against its own parent
"""Run the real checker's ``--walk-from`` mode on real git repositories with planted pushes.

A fast-forward push can carry several commits. The old CI step compared only the
pushed tip with its parent, so a ceiling raised by an earlier commit and kept by
the tip went unseen. These tests start ``python -m tools.check_structure_budget``
as a process, the way CI starts it, and plant each case of the walk: a raise in a
non-tip commit, the four per-commit cases, and every refused anchor.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from tools.check_structure_budget import main, read_git
from tools.structure_budget_walk import DEFAULT_MAX_COMMITS, walk_range

REPO = Path(__file__).resolve().parents[1]
ZERO = "0" * 40

LEDGER_HEAD = """schema = 1
roots = ["pkg"]

[thresholds]
constructor_parameters = 12
init_attributes = 20
init_constructions = 5
function_body_lines = 60
function_branches = 15
module_internal_imports = 25
private_access = 0

[allowed_private_access]
names = ["argparse._SubParsersAction"]
"""


def _function(name: str, lines: int) -> str:
    body = "\n".join(f"    v{i} = {i}" for i in range(lines - 1))
    return f"def {name}():\n{body}\n    return 0\n"


class Repo:
    """A temporary repository whose history is built commit by commit."""

    def __init__(self, root: Path) -> None:
        self.root = root
        (root / "pkg").mkdir(parents=True)
        self.git("init", "-q", "-b", "main")

    def git(self, *arguments: str) -> str:
        done = subprocess.run(
            ["git", "-C", str(self.root), "-c", "user.name=T", "-c", "user.email=t@example.invalid"]
            + list(arguments),
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    def write(self, relative: str, text: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self, message: str = "state") -> str:
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def budget(self, *arguments: str, env: dict[str, str] | None = None) -> tuple[int, str]:
        done = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.check_structure_budget",
                *arguments,
                "--root",
                str(self.root),
                "--ledger",
                "budget.toml",
            ],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        return done.returncode, done.stdout + done.stderr

    def walk(
        self, before: str, to: str = "HEAD", *extra: str, env: dict[str, str] | None = None
    ) -> tuple[int, str]:
        return self.budget("--check", "--walk-from", before, "--to", to, *extra, env=env)


@pytest.fixture
def repo(tmp_path: Path) -> Repo:
    """Return a repository with a pre-budget commit, then the ledger adopted for a 70-line unit."""
    made = Repo(tmp_path / "work")
    made.write("pkg/long.py", _function("listed", 70))
    made.commit("before the budget")
    made.write("budget.toml", LEDGER_HEAD)
    code, out = made.budget("--update", "--baseline", "HEAD")
    assert code == 0, out
    made.commit("adopt the budget")
    return made


def test_a_raise_in_a_non_tip_commit_fails_the_walk_where_the_tip_check_passes(
    repo: Repo,
) -> None:
    before = repo.git("rev-parse", "HEAD")
    repo.write("pkg/long.py", _function("listed", 75))
    ledger = (repo.root / "budget.toml").read_text(encoding="utf-8")
    repo.write("budget.toml", ledger.replace('listed" = 70', 'listed" = 75'))
    raised = repo.commit("raise the ceiling")
    repo.write("pkg/other.py", "VALUE = 1\n")
    repo.commit("an unrelated tip")
    # The old CI step: the tip against its parent sees no rise.
    assert repo.budget("--check", "--baseline", "HEAD^")[0] == 0
    code, out = repo.walk(before)
    assert code == 1, out
    assert f"{raised}: raised_ceiling: function_body_lines pkg/long.py::listed: 70 -> 75" in out
    assert "structure budget: 1 violation(s) across 2 commit(s)" in out


def test_a_first_parent_walk_judges_the_merge_and_not_its_side_branch(repo: Repo) -> None:
    before = repo.git("rev-parse", "HEAD")
    ledger = (repo.root / "budget.toml").read_text(encoding="utf-8")
    repo.git("checkout", "-q", "-b", "side")
    repo.write("pkg/long.py", _function("listed", 75))
    repo.write("budget.toml", ledger.replace('listed" = 70', 'listed" = 75'))
    raised = repo.commit("raise a listed ceiling on the side branch")
    repo.write("pkg/long.py", _function("listed", 70))
    repo.write("budget.toml", ledger)
    repo.commit("lower it again on the side branch")
    repo.git("checkout", "-q", "main")
    repo.write("pkg/other.py", "VALUE = 1\n")
    mainline = repo.commit("a mainline commit")
    repo.git("merge", "--no-ff", "-q", "-m", "merge the side branch", "side")
    merge = repo.git("rev-parse", "HEAD")
    # Judged on its own, the side commit raises the ceiling.
    code, out = repo.walk(before, raised)
    assert code == 1, out
    assert f"{raised}: raised_ceiling: function_body_lines pkg/long.py::listed: 70 -> 75" in out
    # First-parent, the push is the mainline commit and the merge, net equal to its first parent.
    listed = walk_range(
        repo.root, before, merge, default_branch=None, max_commits=DEFAULT_MAX_COMMITS
    )
    assert listed == (mainline, merge)
    assert repo.walk(before, merge) == (0, "structure budget holds on every commit: 2 judged\n")


def test_an_empty_range_judges_the_tip_against_its_parent(repo: Repo) -> None:
    tip = repo.git("rev-parse", "HEAD")
    listed = walk_range(repo.root, tip, tip, default_branch=None, max_commits=DEFAULT_MAX_COMMITS)
    assert listed == (tip,)
    assert repo.walk(tip, tip) == (0, "structure budget holds on every commit: 1 judged\n")
    # A tip that raises a ceiling is refused even when the walk starts at it.
    ledger = (repo.root / "budget.toml").read_text(encoding="utf-8")
    repo.write("pkg/long.py", _function("listed", 75))
    repo.write("budget.toml", ledger.replace('listed" = 70', 'listed" = 75'))
    raised = repo.commit("raise a listed ceiling at the tip")
    code, out = repo.walk(raised, raised)
    assert code == 1, out
    assert f"{raised}: raised_ceiling: function_body_lines pkg/long.py::listed: 70 -> 75" in out
    assert "structure budget: 1 violation(s) across 1 commit(s)" in out


def test_a_clean_range_holds_on_every_commit(repo: Repo) -> None:
    before = repo.git("rev-parse", "HEAD")
    repo.write("pkg/a.py", "A = 1\n")
    repo.commit()
    repo.write("pkg/b.py", "B = 1\n")
    repo.commit()
    assert repo.walk(before) == (0, "structure budget holds on every commit: 2 judged\n")


def test_the_four_cases_skip_adopt_refuse_and_judge(repo: Repo) -> None:
    root_commit = repo.git("rev-list", "--max-parents=0", "HEAD")
    first = repo.git("rev-parse", "HEAD~1")
    # Skipped: neither the pre-budget commit nor its parent holds a ledger.
    second = repo.git("rev-parse", "HEAD")
    assert first == root_commit
    # Adoption: walking from the pre-budget commit judges the adopting commit on its own ledger.
    assert repo.walk(first) == (0, "structure budget holds on every commit: 1 judged\n")
    # Refused: a commit that removes the ledger its parent holds, at that commit.
    (repo.root / "budget.toml").unlink()
    removed = repo.commit("drop the ledger")
    code, out = repo.walk(second)
    assert code == 2
    assert f"ledger_removed: {removed} drops the budget.toml its parent holds" in out
    # Refused: an emptied ledger cannot be parsed.
    repo.write("budget.toml", "")
    repo.commit("empty ledger")
    code, out = repo.walk(removed)
    assert code == 2
    assert "ledger_malformed" in out


def test_a_commit_before_the_budget_is_skipped_by_name(tmp_path: Path) -> None:
    made = Repo(tmp_path / "work")
    made.write("pkg/a.py", "A = 1\n")
    base = made.commit()
    made.write("pkg/b.py", "B = 1\n")
    later = made.commit()
    code, out = made.walk(base)
    assert code == 0
    assert f"{later}: predates the structure budget; skipped" in out


def test_an_all_zero_before_walks_from_the_merge_base_with_the_default_branch(
    repo: Repo,
) -> None:
    repo.git("branch", "trunk")
    repo.write("pkg/a.py", "A = 1\n")
    repo.commit()
    repo.write("pkg/b.py", "B = 1\n")
    repo.commit()
    code, out = repo.walk(ZERO, "HEAD", "--default-branch", "trunk")
    assert (code, out) == (0, "structure budget holds on every commit: 2 judged\n")
    # When the merge base is the tip itself, the tip alone is judged against its parent.
    code, out = repo.walk(ZERO, "HEAD", "--default-branch", "HEAD")
    assert (code, out) == (0, "structure budget holds on every commit: 1 judged\n")
    code, out = repo.walk(ZERO)
    assert code == 2
    assert "an all-zero --walk-from needs --default-branch" in out


def test_an_all_zero_before_with_no_shared_history_is_refused(repo: Repo) -> None:
    tip = repo.git("rev-parse", "HEAD")
    repo.git("checkout", "-q", "--orphan", "unrelated")
    repo.commit("an unrelated root")
    code, out = repo.walk(ZERO, tip, "--default-branch", "unrelated")
    assert code == 2, out
    assert f"walk_refused: git merge-base {tip} unrelated failed with status 1" in out


def test_a_range_with_a_missing_ancestor_is_refused(repo: Repo) -> None:
    """Refuse an unreadable first-parent range even when the base is an ancestor."""
    before = repo.git("rev-parse", "HEAD")
    repo.write("pkg/long.py", _function("listed", 75))
    ledger = (repo.root / "budget.toml").read_text(encoding="utf-8")
    repo.write("budget.toml", ledger.replace('listed" = 70', 'listed" = 75'))
    missing = repo.commit("raise the ceiling")
    repo.write("pkg/other.py", "VALUE = 1\n")
    first_parent = repo.commit("an unrelated change")
    # The second parent keeps the base an ancestor when the first-parent range breaks.
    tip = repo.git(
        "commit-tree", "HEAD^{tree}", "-p", first_parent, "-p", before, "-m", "merge the base"
    )
    assert repo.budget("--check", "--baseline", first_parent)[0] == 0
    assert repo.walk(before, tip)[0] == 1

    object_path = repo.root / ".git" / "objects" / missing[:2] / missing[2:]
    object_path.chmod(stat.S_IREAD | stat.S_IWRITE)
    object_path.unlink()

    code, output = repo.walk(before, tip)
    assert code == 2, output
    assert "structure budget cannot be judged: walk_refused:" in output
    assert (
        f"{before} is not an ancestor of {tip}" in output
        or f"git rev-list {before}..{tip} failed with status 128" in output
    )


def test_a_failed_rev_list_is_refused_not_treated_as_empty(
    repo: Repo, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Refuse a real Git failure after the ancestry guard succeeds.

    A missing commit can fail the ancestry guard itself (Git for Windows
    2.56.0 does so in the previous test). Change only the rev-list invocation
    to use an unknown ref so that Git returns 128 after the real ancestry
    check on every platform.
    """
    before = repo.git("rev-parse", "HEAD")
    tip = repo.commit("an innocent tip")
    code, output = repo.walk(before, tip)
    assert code == 0, output

    run = subprocess.run

    def git_with_unavailable_range(
        argv: list[str], **options: Any
    ) -> subprocess.CompletedProcess[bytes]:
        if argv[3:] == ["rev-list", "--reverse", "--first-parent", f"{before}..{tip}"]:
            argv = [*argv[:-1], f"{before}..refs/heads/unavailable"]
        return run(argv, **options)

    monkeypatch.setattr(subprocess, "run", git_with_unavailable_range)
    code = main(
        [
            "--check",
            "--walk-from",
            before,
            "--to",
            tip,
            "--root",
            str(repo.root),
            "--ledger",
            "budget.toml",
        ]
    )
    output = capsys.readouterr().out
    assert code == 2, output
    assert f"walk_refused: git rev-list {before}..{tip} failed with status 128" in output


def test_a_before_that_is_not_an_ancestor_is_refused(repo: Repo) -> None:
    tip = repo.git("rev-parse", "HEAD")
    repo.git("checkout", "-q", "-b", "side", "HEAD~1")
    repo.write("pkg/side.py", "S = 1\n")
    side = repo.commit()
    code, out = repo.walk(side, tip)
    assert code == 2
    assert f"walk_refused: {side} is not an ancestor of {tip}" in out
    code, out = repo.walk("no-such-revision", tip)
    assert code == 2
    assert "walk_refused: unknown revision 'no-such-revision'" in out


def test_a_range_above_the_bound_is_refused_with_the_manual_command(repo: Repo) -> None:
    before = repo.git("rev-parse", "HEAD")
    for index in range(3):
        repo.write(f"pkg/m{index}.py", f"M = {index}\n")
        repo.commit()
    tip = repo.git("rev-parse", "HEAD")
    code, out = repo.walk(before, tip, "--max-commits", "2")
    assert code == 2
    assert "walk_refused: 3 commits exceed the bound of 2" in out
    assert f"--walk-from {before} --to {tip} --max-commits 3` by hand" in out
    assert repo.walk(before, tip, "--max-commits", "3")[0] == 0


def test_the_walk_runs_only_with_check(repo: Repo) -> None:
    code, out = repo.budget("--update", "--walk-from", "HEAD~1")
    assert code == 2
    assert "--walk-from judges only, so it runs only with --check" in out


def test_an_unparsable_source_in_a_walked_commit_cannot_be_judged(repo: Repo) -> None:
    before = repo.git("rev-parse", "HEAD")
    repo.write("pkg/broken.py", "def broken(:\n")
    repo.commit()
    code, out = repo.walk(before)
    assert code == 2
    assert "structure budget cannot be judged" in out


def test_a_walk_without_a_runnable_git_cannot_be_judged(repo: Repo, tmp_path: Path) -> None:
    empty = tmp_path / "no-git-here"
    empty.mkdir()
    code, out = repo.walk("HEAD~1", env={**os.environ, "PATH": str(empty)})
    assert code == 2
    assert "cannot run git" in out


def test_a_walked_commit_with_a_missing_object_cannot_be_judged(repo: Repo) -> None:
    """Refuse an unavailable blob from a real walked commit."""
    before = repo.git("rev-parse", "HEAD")
    repo.write("pkg/lost.py", "LOST = 1\n")
    repo.commit()
    blob = repo.git("rev-parse", "HEAD:pkg/lost.py")
    object_path = repo.root / ".git" / "objects" / blob[:2] / blob[2:]
    object_path.chmod(stat.S_IREAD | stat.S_IWRITE)
    object_path.unlink()
    code, out = repo.walk(before)
    assert code == 2
    assert "structure budget cannot be judged: baseline_unavailable" in out


def test_git_output_is_decoded_as_utf8_on_every_platform(tmp_path: Path) -> None:
    """A commit subject whose UTF-8 bytes the Windows code page cannot decode reads back exactly.

    "Ő" is ``C5 90`` in UTF-8, and cp1252 has no character for ``0x90``. Decoded
    with the locale's code page, the hosted Windows runner lost the whole output.
    """
    root = tmp_path / "repo"
    root.mkdir()
    for argv in (
        ["init", "-q"],
        ["config", "user.email", "walk@example.test"],
        ["config", "user.name", "Walk Test"],
        ["commit", "-q", "--allow-empty", "-m", "Ő subject"],
    ):
        subprocess.run(["git", "-C", str(root), *argv], check=True, capture_output=True)
    assert read_git(root, "log", "-1", "--format=%s").stdout == "Ő subject\n"


def test_git_output_keeps_text_mode_newline_normalisation(repo: Repo) -> None:
    """Decode a Git blob with CRLF and CR as the previous text-mode pipe did."""
    path = repo.root / "newlines.txt"
    path.write_bytes(b"one\r\ntwo\rthree\n")
    blob = repo.git("hash-object", "-w", "--no-filters", str(path))
    assert read_git(repo.root, "cat-file", "blob", blob).stdout == "one\ntwo\nthree\n"


@pytest.mark.parametrize("mode", ["baseline", "walk"])
def test_a_committed_ledger_with_invalid_utf8_is_refused_without_a_traceback(
    repo: Repo, mode: str
) -> None:
    """Both CLI modes report an undecodable Git blob with exit status 2."""
    before = repo.git("rev-parse", "HEAD")
    ledger_path = repo.root / "budget.toml"
    valid = ledger_path.read_bytes()
    ledger_path.write_bytes(valid + b"\n# invalid byte: \xff\n")
    invalid = repo.commit("corrupt ledger encoding")
    if mode == "walk":
        verdict = repo.walk(before, invalid)
    else:
        ledger_path.write_bytes(valid)
        verdict = repo.budget("--check", "--baseline", invalid)
    assert verdict == (
        2,
        "structure budget cannot be judged: baseline_unavailable: git show output is not UTF-8\n",
    )
