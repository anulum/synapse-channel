# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests of the module mutation gate
"""The gate is tested on real git repositories, with real pytest runs."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Mapping
from fractions import Fraction
from pathlib import Path

import pytest
import yaml
from tools.diff_mutant_gate import INVALID, KILLED, SURVIVED, UNKNOWN, disposable_worktree
from tools.mutation_gate import (
    Reading,
    Target,
    TargetError,
    kill_rate,
    load_targets,
    main,
    module_mutants,
    render,
    run_target,
)

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "tools" / "mutation_targets.toml"
WORKFLOW = ROOT / ".github" / "workflows" / "mutation.yml"

ROOM = "def has_room(count: int, limit: int) -> bool:\n    return count < limit\n"
WEAK_TEST = "from room import has_room\n\n\ndef test_room():\n    assert has_room(1, 5)\n"
STRONG_TEST = WEAK_TEST + "    assert not has_room(5, 5)\n"


def _git(directory: Path, *arguments: str) -> str:
    """Run git with a fixed author and return its output."""
    author = ["-c", "user.name=Gate Test", "-c", "user.email=gate@example.com"]
    completed = subprocess.run(
        ["git", *author, "-C", str(directory), *arguments],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout


def _repository(root: Path, files: Mapping[str, str]) -> Path:
    """Create a repository whose one commit holds ``files``."""
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
    _git(root, "init")
    _git(root, "add", ".")
    _git(root, "commit", "-m", "base")
    return root


def _room_repository(root: Path, test: str) -> Path:
    """Create a repository with one module, one test file and one target."""
    config = (
        '[[target]]\nname = "room"\nmodule = "src/room.py"\n'
        'tests = ["tests/test_room.py"]\nfloor = "1/1"\ntimeout = 120\n'
    )
    return _repository(
        root,
        {"src/room.py": ROOM, "tests/test_room.py": test, "targets.toml": config},
    )


def _changes(source: str) -> list[str]:
    """Return the changes that the gate makes in ``source``."""
    return [mutant.change for mutant in module_mutants(source)]


@pytest.mark.parametrize(
    ("source", "changes"),
    [
        ("a == b", ["Eq -> NotEq"]),
        ("a < b <= c", ["Lt -> LtE", "LtE -> Lt"]),
        ("a in b", ["In -> NotIn"]),
        ("a is not b", ["IsNot -> Is"]),
        ("a and b", ["And -> Or"]),
        ("a or b", ["Or -> And"]),
        ("not a", ["Not -> removed"]),
        ("-a", []),
        ("a + b", ["Add -> Sub"]),
        ("a += b", ["Add -> Sub"]),
        ("a / b", []),
        ("True", ["True -> False"]),
        ("3", ["3 -> 4"]),
        ("'text'", []),
        ("2.5", []),
    ],
)
def test_each_operator_and_constant_has_one_change(source: str, changes: list[str]) -> None:
    """A text, a fraction, a sign and a division have none."""
    assert _changes(source) == changes


def test_a_mutant_carries_the_whole_module_with_one_change() -> None:
    """The other operators keep their meaning, and the line is that of the source."""
    source = "def check(a, b):\n    # a comment\n    return a == 1 and not b\n"
    mutants = module_mutants(source)
    assert [mutant.line for mutant in mutants] == [3, 3, 3, 3]
    results = []
    for mutant in mutants:
        scope: dict[str, object] = {}
        exec(compile(mutant.source, "check.py", "exec"), scope)
        check = scope["check"]
        assert callable(check)
        results.append([bool(check(1, False)), bool(check(0, False)), bool(check(1, True))])
    assert [mutant.change for mutant in mutants] == [
        "And -> Or",
        "Eq -> NotEq",
        "1 -> 2",
        "Not -> removed",
    ]
    assert results == [
        [True, True, True],
        [False, True, False],
        [False, False, False],
        [False, False, True],
    ]


def test_annotations_and_excluded_statements_are_not_changed() -> None:
    """No test can notice a change in either of them."""
    assert _changes("def f(a: Literal[1]) -> Literal[2]:\n    b: Literal[3] = 4\n") == ["4 -> 5"]
    excluded = "if a == b:  # pragma: no cover\n    c = 1\nd = 2\n"
    assert _changes(excluded) == ["2 -> 3"]


def test_a_weak_test_lets_the_mutant_survive_and_the_target_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The survivor is named, and the checkout keeps its files and worktrees."""
    root = _room_repository(tmp_path, WEAK_TEST)
    report = tmp_path / "out" / "reports"
    arguments = ["--config", str(root / "targets.toml"), "--root", str(root)]
    assert main([*arguments, "--report", str(report)]) == 1
    output = capsys.readouterr().out
    assert "FAIL room: killed 0/1, floor 1, invalid 0" in output
    assert "survived src/room.py:2 Lt -> LtE" in output
    saved = json.loads((report / "room.json").read_text(encoding="utf-8"))
    assert saved["passed"] is False
    assert saved["readings"] == [{"line": 2, "change": "Lt -> LtE", "status": SURVIVED}]
    assert (root / "src" / "room.py").read_text(encoding="utf-8") == ROOM
    assert len(_git(root, "worktree", "list").splitlines()) == 1


def test_a_test_of_the_boundary_kills_the_mutant(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The target passes, and a killed mutant is not listed."""
    root = _room_repository(tmp_path, STRONG_TEST)
    arguments = ["--config", str(root / "targets.toml"), "--root", str(root)]
    assert main([*arguments, "--target", "room"]) == 0
    assert capsys.readouterr().out == "pass room: killed 1/1, floor 1, invalid 0\n"


def test_tests_that_fail_without_a_mutant_fail_the_target(tmp_path: Path) -> None:
    """No mutant is tried, because every one would seem killed."""
    root = _room_repository(tmp_path, STRONG_TEST + "    assert has_room(9, 5)\n")
    (target,) = load_targets(root / "targets.toml", root)
    report = run_target(root, target)
    assert not report.passed
    assert report.readings == ()
    assert report.detail == "the tests do not pass without a mutant"


def test_a_mutant_that_never_ends_is_unknown_and_counts(tmp_path: Path) -> None:
    """A run that exceeds its time limit is not a kill."""
    source = (
        "def wait(ready: bool) -> bool:\n    while not ready:\n        pass\n    return ready\n"
    )
    test = "from loop import wait\n\n\ndef test_wait():\n    assert wait(ready=1)\n"
    root = _repository(tmp_path, {"src/loop.py": source, "tests/test_loop.py": test})
    target = Target("loop", "src/loop.py", ("tests/test_loop.py",), Fraction(1), 10.0)
    report = run_target(root, target)
    assert [reading.status for reading in report.readings] == [UNKNOWN]
    assert report.detail == "killed 0/1, floor 1, invalid 0"
    assert not report.passed


def test_a_module_that_no_mutant_can_load_fails_the_target(tmp_path: Path) -> None:
    """Mutants that stop the collection are invalid, and nothing is measured."""
    source = "READY = not False\nif not READY:\n    raise RuntimeError\n"
    test = "import state\n\n\ndef test_state():\n    assert state.READY\n"
    root = _repository(tmp_path, {"src/state.py": source, "tests/test_state.py": test})
    target = Target("state", "src/state.py", ("tests/test_state.py",), Fraction(1), 120.0)
    report = run_target(root, target)
    assert {reading.status for reading in report.readings} == {INVALID}
    assert report.detail == "no mutant could be run"
    assert not report.passed


def test_the_kill_rate_leaves_out_invalid_mutants() -> None:
    """An unknown mutant lowers the rate as a survivor does."""
    statuses = [KILLED, KILLED, SURVIVED, UNKNOWN, INVALID]
    readings = [Reading(1, "Eq -> NotEq", status) for status in statuses]
    assert kill_rate(readings) == (2, 4)


TARGET = (
    '[[target]]\nname = "a"\nmodule = "a.py"\ntests = ["test_a.py"]\nfloor = "3/4"\ntimeout = 9\n'
)


def _config(root: Path, text: str) -> Path:
    """Write a configuration beside the files that it names."""
    (root / "a.py").touch()
    (root / "test_a.py").touch()
    path = root / "targets.toml"
    path.write_bytes(text.encode())
    return path


def test_a_target_is_read_with_an_exact_floor(tmp_path: Path) -> None:
    """The floor is a share, not a rounded decimal."""
    assert load_targets(_config(tmp_path, TARGET), tmp_path) == (
        Target("a", "a.py", ("test_a.py",), Fraction(3, 4), 9.0),
    )


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("target = [", "cannot be read"),
        ("", "names no target"),
        ("target = [1]", "is a table"),
        (TARGET + TARGET, "repeats the target 'a'"),
        (TARGET.replace('name = "a"\n', ""), "needs the text 'name'"),
        (TARGET.replace('["test_a.py"]', "[]"), "needs a list of tests"),
        (TARGET.replace('["test_a.py"]', '["test_a.py", 1]'), "needs a list of tests"),
        (TARGET.replace("test_a.py", "test_b.py"), "does not exist: test_b.py"),
        (TARGET.replace("3/4", "most"), "needs a floor"),
        (TARGET.replace("3/4", "3/0"), "needs a floor"),
        (TARGET.replace("3/4", "0"), "outside 0 to 1"),
        (TARGET.replace("3/4", "5/4"), "outside 0 to 1"),
        (TARGET.replace("timeout = 9", "timeout = true"), "whole seconds"),
        (TARGET.replace("timeout = 9", "timeout = 0"), "whole seconds"),
        (TARGET.replace("timeout = 9", "timeout = 1.5"), "whole seconds"),
    ],
)
def test_a_configuration_that_cannot_be_measured_is_refused(
    tmp_path: Path, text: str, reason: str
) -> None:
    """The reason names what is wrong."""
    with pytest.raises(TargetError, match=reason):
        load_targets(_config(tmp_path, text), tmp_path)


def test_a_bad_input_ends_with_its_own_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unknown name and a missing file are not failures of a target."""
    config = _config(tmp_path, TARGET)
    arguments = ["--config", str(config), "--root", str(tmp_path)]
    assert main([*arguments, "--target", "b"]) == 2
    assert capsys.readouterr().err == "mutation gate: the configuration has no target 'b'\n"
    assert main(["--config", str(tmp_path / "none.toml"), "--root", str(tmp_path)]) == 2
    assert "cannot be read" in capsys.readouterr().err


def test_the_command_reports_its_status_to_the_shell(tmp_path: Path) -> None:
    """A workflow step sees the refusal of a configuration."""
    command = [sys.executable, "-m", "tools.mutation_gate", "--config", str(tmp_path / "none")]
    completed = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    assert completed.returncode == 2
    assert completed.stderr.startswith("mutation gate: the configuration cannot be read")


def test_a_directory_without_git_has_no_worktree(tmp_path: Path) -> None:
    """The reason of git reaches the caller."""
    with pytest.raises(RuntimeError, match="not a git repository"), disposable_worktree(tmp_path):
        pytest.fail("a worktree was created")


def test_the_targets_of_this_repository_name_mutants_of_critical_modules() -> None:
    """Each target has something to change, and each test file names its module."""
    targets = load_targets(CONFIG, ROOT)
    assert {"auth", "acl", "frame-canonical", "merkle", "backup-manifest"} <= {
        target.name for target in targets
    }
    for target in targets:
        assert module_mutants((ROOT / target.module).read_text(encoding="utf-8"))
        module = Path(target.module).stem
        for test in target.tests:
            assert module in (ROOT / test).read_text(encoding="utf-8"), (target.name, test)


def test_the_workflow_runs_every_target_and_keeps_the_reports() -> None:
    """The gate runs each week from the committed configuration."""
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    triggers = workflow[True]
    assert triggers["schedule"]
    assert "workflow_dispatch" in triggers
    (job,) = workflow["jobs"].values()
    commands = " ".join(step.get("run", "") for step in job["steps"])
    assert "python -m tools.mutation_gate --config tools/mutation_targets.toml" in commands
    assert "--target" not in commands
    kept = [step for step in job["steps"] if "upload-artifact" in step.get("uses", "")]
    assert [step["if"] for step in kept] == ["always()"]


def test_the_result_names_each_mutant_that_was_not_killed(tmp_path: Path) -> None:
    """A reader finds the line without the JSON report."""
    root = _room_repository(tmp_path, WEAK_TEST)
    (target,) = load_targets(root / "targets.toml", root)
    assert render(run_target(root, target)).splitlines()[1:] == [
        "  survived src/room.py:2 Lt -> LtE"
    ]
