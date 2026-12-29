# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — diff-scoped mutant gate
"""The mutant gate kills only a real test failure and leaves the checkout alone."""

from __future__ import annotations

import ast
import shutil
import subprocess
import time
from collections.abc import Sequence
from pathlib import Path

import tools.diff_mutant_gate as gate
from tools.diff_mutant_gate import (
    EXEMPT,
    INVALID,
    KILLED,
    SURVIVED,
    UNKNOWN,
    Exemption,
    Mutant,
    changed_new_lines,
    classify_exit,
    executable_lines,
    line_anchor,
    operator_mutants,
    order_tests,
    run_gate,
    source_compiles,
    source_is_valid,
)

from hang_guard import HANG_GUARD_SECONDS


def _git(directory: Path, *args: str) -> None:
    """Run git with a fixed author."""
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Gate Test",
            "-c",
            "user.email=gate@example.com",
            "-C",
            str(directory),
            *args,
        ],
        check=True,
        capture_output=True,
        text=True,
    )


def _commit_repo(tmp_path: Path, *, witnessed: bool) -> Path:
    """Build a two-commit repository whose second commit changes a return."""
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "src" / "answer.py").write_text("def answer():\n    return 0\n", encoding="utf-8")
    if witnessed:
        test = "def test_answer():\n    assert answer() == 1\n"
    else:
        test = "def test_answer():\n    assert True\n"
    (root / "tests" / "test_answer.py").write_text(
        "from answer import answer\n\n" + test,
        encoding="utf-8",
    )
    _git(root, "init")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "base")
    (root / "src" / "answer.py").write_text("def answer():\n    return 1\n", encoding="utf-8")
    _git(root, "add", "src/answer.py")
    _git(root, "commit", "-m", "change")
    return root


def test_exit_codes_and_source_checks() -> None:
    """Only exit 1 is a kill. A broken tree is invalid."""
    assert classify_exit(0) == SURVIVED
    assert classify_exit(1) == KILLED
    assert [classify_exit(rc) for rc in (2, 3, 4, 5, 9, -1)] == [
        INVALID,
        INVALID,
        INVALID,
        INVALID,
        INVALID,
        UNKNOWN,
    ]
    assert source_is_valid("def answer():\n    return 1\n", "answer.py")
    assert not source_is_valid("def answer(:\n    pass\n", "answer.py")
    argument = ast.arg(arg="a")
    tree = ast.Module(
        body=[
            ast.FunctionDef(
                name="f",
                args=ast.arguments(
                    posonlyargs=[],
                    args=[argument, argument],
                    kwonlyargs=[],
                    kw_defaults=[],
                    defaults=[],
                ),
                body=[ast.Pass()],
                decorator_list=[],
            )
        ],
        type_ignores=[],
    )
    ast.fix_missing_locations(tree)
    assert not source_compiles(tree, "dup.py")
    assert changed_new_lines("return 0\n", "return 1\n") == frozenset({1})
    assert 2 in executable_lines("def answer():\n    return 1\n")
    assert executable_lines("def answer(:\n") == frozenset()
    assert order_tests("src/answer.py", ["tests/test_other.py", "tests/test_answer.py"]) == (
        "tests/test_answer.py",
        "tests/test_other.py",
    )
    flips = operator_mutants(
        "def answer():\n    return True\n    assert 1 == 1\n",
        frozenset({0, 2, 3, 9}),
    )
    assert flips[0].replacement == "    return False"
    assert flips[1].replacement == "    assert 1 != 1"
    assert operator_mutants("def answer():\n    return 1\n", frozenset({2})) == ()
    sample = "def answer():\n    return 1\n"
    assert line_anchor(sample, 1)
    assert line_anchor(sample, 0)
    assert changed_new_lines("return 1\n", "return 1\n") == frozenset()


def test_a_removed_witness_lets_the_mutant_survive(tmp_path: Path) -> None:
    """A change with no asserting test fails the gate."""
    root = _commit_repo(tmp_path, witnessed=False)
    calls: list[int] = []

    def runner(work: Path, tests: Sequence[str]) -> int:
        calls.append(1)
        text = (work / "src" / "answer.py").read_text(encoding="utf-8")
        return 0 if "return 0" in text or "return 1" in text else 1

    report = run_gate(
        root,
        [Mutant("src/answer.py", 2, "    return 0")],
        ["tests/test_other.py", "tests/test_answer.py"],
        runner=runner,
    )
    assert not report.passed
    assert report.outcomes[0].status == SURVIVED
    assert report.checkout_unchanged
    assert (root / "src" / "answer.py").read_text(encoding="utf-8").endswith("return 1\n")
    assert calls


def test_a_witnessed_change_is_killed_and_the_checkout_is_unchanged(tmp_path: Path) -> None:
    """The real tests kill a reverted return, and the checkout bytes stay put."""
    root = _commit_repo(tmp_path, witnessed=True)
    before = (root / "src" / "answer.py").read_bytes()
    report = run_gate(
        root,
        [Mutant("src/answer.py", 2, "    return 0")],
        ["tests/test_answer.py"],
    )
    assert report.passed
    assert report.outcomes[0].status == KILLED
    assert report.checkout_unchanged
    assert (root / "src" / "answer.py").read_bytes() == before


def test_invalid_and_collection_results_are_not_kills(tmp_path: Path) -> None:
    """A syntax mutant and a collection failure are invalid, not killed."""
    root = _commit_repo(tmp_path, witnessed=True)
    mutant_runs = {"n": 0}

    def runner(work: Path, tests: Sequence[str]) -> int:
        text = (work / "src" / "answer.py").read_text(encoding="utf-8")
        if "return (" in text:
            mutant_runs["n"] += 1
        if "return 9" in text:
            mutant_runs["n"] += 1
            return 2
        return 0

    report = run_gate(
        root,
        [
            Mutant("src/answer.py", 2, "    return ("),
            Mutant("src/answer.py", 2, "    return 9"),
        ],
        ["tests/test_answer.py"],
        runner=runner,
    )
    assert [item.status for item in report.outcomes] == [INVALID, INVALID]
    assert mutant_runs["n"] == 1
    assert report.passed
    assert report.checkout_unchanged


def test_budget_timeout_exemption_and_a_red_baseline(tmp_path: Path) -> None:
    """The gate stops at the budget, records a timeout, and honours a fresh anchor."""
    root = _commit_repo(tmp_path, witnessed=True)
    source = (root / "src" / "answer.py").read_text(encoding="utf-8")
    digest = line_anchor(source, 2)
    accepted = Exemption("src/answer.py", digest, "equivalent", True)
    blank = Exemption("src/answer.py", digest, "", True)
    stale = Exemption("src/answer.py", "0" * 64, "equivalent", True)

    def green(work: Path, tests: Sequence[str]) -> int:
        return 0

    exempted = run_gate(
        root,
        [Mutant("src/answer.py", 2, "    return 0")],
        ["tests/test_answer.py"],
        exemptions=(accepted, blank, stale),
        runner=green,
    )
    assert exempted.passed
    assert exempted.outcomes[0].status == EXEMPT

    ticks = {"n": 0}

    def clock() -> float:
        ticks["n"] += 1
        if ticks["n"] < 4:
            return 0.0
        return 100.0

    def failing(work: Path, tests: Sequence[str]) -> int:
        return 0

    timed = run_gate(
        root,
        [Mutant("src/answer.py", 2, "    return 0")],
        ["tests/test_answer.py"],
        timeout=5,
        runner=failing,
        clock=clock,
    )
    assert timed.outcomes[0].status == UNKNOWN
    assert not timed.passed

    calls = {"n": 0}

    def counting(work: Path, tests: Sequence[str]) -> int:
        calls["n"] += 1
        text = (work / "src" / "answer.py").read_text(encoding="utf-8")
        return 1 if "return 0" in text or "return 4" in text else 0

    limited = run_gate(
        root,
        [Mutant("src/answer.py", 2, "    return 0"), Mutant("src/answer.py", 2, "    return 4")],
        ["tests/test_answer.py"],
        budget=1,
        runner=counting,
    )
    assert len(limited.outcomes) == 1
    assert limited.outcomes[0].status == KILLED
    assert calls["n"] == 2

    def red(work: Path, tests: Sequence[str]) -> int:
        return 2

    baseline = run_gate(
        root,
        [Mutant("src/answer.py", 2, "    return 0")],
        ["tests/test_answer.py"],
        runner=red,
    )
    assert not baseline.passed
    assert baseline.outcomes == ()
    assert "baseline" in baseline.detail

    def quiet(work: Path, tests: Sequence[str]) -> int:
        return 0

    outside = run_gate(
        root,
        [Mutant("src/answer.py", 1, "def answer():")],
        ["tests/test_answer.py"],
        runner=quiet,
    )
    assert outside.outcomes[0].status == INVALID
    assert "changed statement" in outside.outcomes[0].detail
    missed = gate._one_mutant(
        root,
        root,
        Mutant("src/answer.py", 99, "    return 0"),
        ["tests/test_answer.py"],
        runner=quiet,
        timeout=5,
        clock=lambda: 0.0,
    )
    assert missed.status == INVALID

    def explode(work: Path, tests: Sequence[str]) -> int:
        raise TimeoutError

    exploded = run_gate(
        root,
        [Mutant("src/answer.py", 2, "    return 0")],
        ["tests/test_answer.py"],
        runner=explode,
    )
    assert not exploded.passed
    assert exploded.outcomes == ()

    other = _commit_repo(tmp_path / "fresh-case", witnessed=True)
    fresh = other / "src" / "fresh.py"
    fresh.write_text("def fresh():\n    return 1\n", encoding="utf-8")
    _git(other, "add", "src/fresh.py")
    _git(other, "commit", "-m", "fresh")
    created = run_gate(
        other,
        [Mutant("src/fresh.py", 2, "    return 0")],
        ["tests/test_answer.py"],
        runner=quiet,
    )
    assert created.outcomes[0].status == SURVIVED

    tampered = _commit_repo(tmp_path / "tamper-case", witnessed=True)

    def scribble(work: Path, tests: Sequence[str]) -> int:
        text = (work / "src" / "answer.py").read_text(encoding="utf-8")
        if "return 0" in text:
            (tampered / "src" / "answer.py").write_text("tampered\n", encoding="utf-8")
            return 1
        return 0

    dirtied = run_gate(
        tampered,
        [Mutant("src/answer.py", 2, "    return 0")],
        ["tests/test_answer.py"],
        runner=scribble,
    )
    assert not dirtied.passed
    assert dirtied.detail == "the gate wrote into the checkout"
    assert not dirtied.checkout_unchanged

    missing = tmp_path / "not-a-repo"
    missing.mkdir()
    assert gate._files_visible(missing) is False
    (root / "src" / "answer.py").write_text("dirty\n", encoding="utf-8")
    assert gate._files_visible(root) is False
    wait_name = "_wait_until_visible"
    original_wait = getattr(gate, wait_name)
    setattr(gate, wait_name, lambda _path: False)
    try:
        failed = False
        try:
            gate._add_worktree(root)
        except RuntimeError:
            failed = True
        assert failed
    finally:
        setattr(gate, wait_name, original_wait)
    refused = run_gate(missing, [], [], runner=quiet)
    assert not refused.passed
    assert refused.outcomes == ()
    seen = {"n": 0}

    def hidden_then_shown(_path: Path) -> bool:
        seen["n"] += 1
        return seen["n"] > 1

    visible_name = "_files_visible"
    original_visible = getattr(gate, visible_name)
    setattr(gate, visible_name, hidden_then_shown)
    try:
        assert gate._wait_until_visible(missing) is True
        setattr(gate, visible_name, lambda _path: False)
        assert gate._wait_until_visible(missing) is False
    finally:
        setattr(gate, visible_name, original_visible)
    leftover = tmp_path / "leftover"
    leftover.mkdir()
    gate._drop_worktree(missing, leftover)
    assert not leftover.exists()

    def expired(*_args: object, **_kwargs: object) -> None:
        raise subprocess.TimeoutExpired(["pytest"], 60)

    def broken(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("runner")

    runner_name = "DEFAULT_COMMAND_RUNNER"
    original_runner = getattr(gate, runner_name)
    setattr(gate, runner_name, expired)
    try:
        assert gate.pytest_runner(tmp_path, ["tests/test_answer.py"]) == -1
        setattr(gate, runner_name, broken)
        raised = False
        try:
            gate.pytest_runner(tmp_path, ["tests/test_answer.py"])
        except RuntimeError:
            raised = True
        assert raised
    finally:
        setattr(gate, runner_name, original_runner)
    which_name = "shutil"
    command_shutil = getattr(gate, which_name)
    which_attr = "which"
    original_which = getattr(command_shutil, which_attr)
    setattr(command_shutil, which_attr, lambda _name: None)
    try:
        assert gate._show(root, "HEAD", "src/answer.py") is None
    finally:
        setattr(command_shutil, which_attr, original_which)


def test_the_tests_of_a_mutant_cannot_take_the_memory_of_the_machine(tmp_path: Path) -> None:
    """A test that asks for the whole limit is refused where the system has ``prlimit``."""
    (tmp_path / "test_memory.py").write_text(
        "import pytest\n\n\n"
        "def test_a_large_block_is_refused():\n"
        "    with pytest.raises(MemoryError):\n"
        f"        bytes({gate.MEMORY_LIMIT_BYTES})\n",
        encoding="utf-8",
    )
    refused = 0 if shutil.which("prlimit") else 1
    assert gate.pytest_runner(tmp_path, ["test_memory.py"], timeout=HANG_GUARD_SECONDS) == refused


def test_a_failure_that_no_memory_is_left_to_report_stays_a_failure(tmp_path: Path) -> None:
    """Pytest ends with an internal error when its report cannot get memory; a test had failed."""
    (tmp_path / "conftest.py").write_text(
        "def pytest_runtest_logreport(report):\n"
        "    if report.failed:\n"
        f"        report.sections.append(('memory', str(len(bytes({gate.MEMORY_LIMIT_BYTES})))))\n",
        encoding="utf-8",
    )
    (tmp_path / "test_failure.py").write_text(
        "def test_that_fails():\n    assert not 'noticed'\n", encoding="utf-8"
    )
    assert gate.pytest_runner(tmp_path, ["test_failure.py"], timeout=HANG_GUARD_SECONDS) == 1


def test_the_default_clock_enforces_a_timeout(tmp_path: Path) -> None:
    """A real clock stops a slow mutant, and the runner receives that limit."""
    root = _commit_repo(tmp_path, witnessed=True)

    def slow_mutant(work: Path, tests: Sequence[str]) -> int:
        text = (work / "src" / "answer.py").read_text(encoding="utf-8")
        if "return 0" in text:
            time.sleep(0.2)
        return 0

    report = run_gate(
        root,
        [Mutant("src/answer.py", 2, "    return 0")],
        ["tests/test_answer.py"],
        timeout=0.05,
        runner=slow_mutant,
    )
    assert report.outcomes[0].status == UNKNOWN
    assert not report.passed

    seen: list[float | None] = []

    def capture(
        _argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> gate._Output:
        del cwd, env
        seen.append(timeout)
        return gate._Output(0, "", "")

    command_name = "_command"
    original = getattr(gate, command_name)
    setattr(gate, command_name, capture)
    try:
        assert gate.pytest_runner(tmp_path, ["tests/test_answer.py"], timeout=0.25) == 0
        assert gate.pytest_runner(tmp_path, ["tests/test_answer.py"]) == 0
    finally:
        setattr(gate, command_name, original)
    assert seen == [0.25, 60.0]

    def bound(work: Path, tests: Sequence[str], *, timeout: float = 60.0) -> int:
        del work, tests
        seen.append(timeout)
        return 0

    runner_attr = "pytest_runner"
    original_pytest = getattr(gate, runner_attr)
    setattr(gate, runner_attr, bound)
    try:
        empty = run_gate(root, [], ["tests/test_answer.py"], timeout=7.5)
    finally:
        setattr(gate, runner_attr, original_pytest)
    assert empty.passed
    assert seen[-1] == 7.5
