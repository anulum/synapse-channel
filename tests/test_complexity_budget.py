# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — executable complexity budget checks
"""Exercise the complexity gate with actual Ruff diagnostics and Git histories."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "src/example.py"
LEDGER = "tools/complexity_budget.toml"
TOOLS = (
    "__init__.py",
    "check_complexity_budget.py",
    "check_structure_budget.py",
    "header_year.py",
    "structure_budget_walk.py",
    "structure_initialisation.py",
    "structure_measures.py",
    "structure_revision.py",
)


def _git(project: Path, *arguments: str) -> str:
    return subprocess.check_output(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *arguments,
        ],
        text=True,
        cwd=project,
    ).strip()


def _run(project: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "tools.check_complexity_budget", *arguments],
        cwd=project,
        capture_output=True,
        text=True,
        check=False,
        timeout=HANG_GUARD_SECONDS,
    )


def _commit(project: Path, message: str) -> str:
    _git(project, "add", ".")
    _git(project, "commit", "--quiet", "-m", message)
    return _git(project, "rev-parse", "HEAD")


def _function(name: str, complexity: int) -> str:
    decisions = "".join(
        f"    if value == {option}:\n        return {option}\n" for option in range(complexity - 1)
    )
    return f"def {name}(value):\n{decisions}    return -1\n"


def _source(project: Path, value: str) -> None:
    (project / SOURCE).write_text(value, encoding="utf-8")


def _record(project: Path) -> str:
    report = _run(project, "--report")
    assert report.returncode == 0, report
    (project / LEDGER).write_text(report.stdout, encoding="utf-8")
    return report.stdout


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_environment = subprocess.check_output(["git", "rev-parse", "--local-env-vars"], text=True)
    for name in git_environment.splitlines():
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_SYSTEM", os.devnull)
    (tmp_path / "src").mkdir()
    (tmp_path / "tools").mkdir()
    for name in TOOLS:
        shutil.copyfile(ROOT / "tools" / name, tmp_path / "tools" / name)
    _git(tmp_path, "init", "--quiet", "--template=", "--initial-branch=main")
    _source(tmp_path, _function("choose", 12))
    _commit(tmp_path, "Initial source")
    return tmp_path


def test_adoption_records_the_parent_and_refuses_a_new_oversized_function(project: Path) -> None:
    assert '"src/example.py::choose" = 12' in _record(project)
    assert _run(project, "--baseline", "HEAD").returncode == 0
    _source(project, _function("choose", 12) + "\n\n" + _function("added", 11))
    assert '"src/example.py::added" = 11' in _record(project)
    rejected = _run(project)
    assert rejected.returncode == 1
    assert "choose: ceiling rose" not in rejected.stdout
    assert "added: ceiling rose from 10 to 11" in rejected.stdout


def test_lower_scores_retire_slack_and_never_reopen_it(project: Path) -> None:
    _record(project)
    _commit(project, "Adopt budget")
    _source(project, _function("choose", 11))
    stale = _run(project)
    assert stale.returncode == 1
    assert "choose: measured 11, recorded 12" in stale.stdout

    _record(project)
    assert _run(project).returncode == 0
    _commit(project, "Reduce existing ceiling")
    _source(project, _function("choose", 10))
    assert "choose" not in _record(project)
    assert _run(project).returncode == 0
    _commit(project, "Retire ceiling")

    _source(project, _function("choose", 11))
    _record(project)
    assert "choose: ceiling rose from 10 to 11" in _run(project).stdout


def test_walk_checks_each_commit_when_the_tip_has_repaired_the_source(project: Path) -> None:
    before = _git(project, "rev-parse", "HEAD")
    _source(project, _function("choose", 12) + "\n")
    predates = _commit(project, "Update source before budget adoption")
    _record(project)
    _commit(project, "Adopt budget")
    _source(project, _function("choose", 13))
    _record(project)
    raised = _commit(project, "Raise existing ceiling")
    _source(project, _function("choose", 12))
    _record(project)
    tip = _commit(project, "Restore ceiling")

    assert _run(project, "--baseline", "HEAD^").returncode == 0
    output = _run(project, "--walk-from", before, "--to", tip)
    assert output.returncode == 1
    assert f"{predates}: predates the complexity budget" in output.stdout
    assert f"{raised}: src/example.py::choose: ceiling rose from 12 to 13" in output.stdout
    assert f"{tip}: complexity budget holds" in output.stdout
    assert _git(project, "status", "--porcelain") == ""


def test_walk_refuses_removing_an_adopted_ledger(project: Path) -> None:
    _record(project)
    adopted = _commit(project, "Adopt budget")
    (project / LEDGER).unlink()
    tip = _commit(project, "Remove budget")
    refused = _run(project, "--walk-from", adopted, "--to", tip)
    assert refused.returncode == 1
    assert f"{tip}: removed {LEDGER}" in refused.stderr


def test_report_preserves_definition_identity_ignoring_inline_suppression(project: Path) -> None:
    first = _function("choose", 11).replace("def ", "def " + chr(92) + "\n", 1)
    first = first.replace("value):", "value):  # noqa: C901")
    second = _function("choose", 12).replace("def ", "async def ", 1)
    methods = "\n".join("    " + line for line in (first + "\n" + second).splitlines())
    _source(project, f"\nclass Consumer:\n{methods}\n")
    (project / "pyproject.toml").write_text(
        '[tool.ruff.lint]\nignore = ["C901"]\n', encoding="utf-8"
    )
    (project / ".gitignore").write_text("src/example.py\n", encoding="utf-8")
    report = _record(project)
    assert '"src/example.py::Consumer.choose" = 11' in report
    assert '"src/example.py::Consumer.choose#2" = 12' in report


def test_refuses_a_missing_baseline_or_unmeasurable_source(project: Path) -> None:
    _record(project)
    unknown = _run(project, "--baseline", "missing-commit")
    assert unknown.returncode == 1
    assert "git rev-parse failed" in unknown.stderr
    _source(project, "def broken(\n")
    invalid = _run(project, "--report")
    assert invalid.returncode == 1
    assert "example.py: unexpected Ruff diagnostic" in invalid.stderr


@pytest.mark.parametrize(
    ("ledger", "expected"),
    [
        ("max_complexity = 11\n[ceilings]\n", "max_complexity must be 10"),
        ("max_complexity = 10\nceilings = false\n", "ceilings must be a table"),
        (
            'max_complexity = 10\n[ceilings]\n"src/example.py::choose" = 10\n',
            "must have an integer score above 10",
        ),
    ],
)
def test_ledger_requires_a_fixed_limit_and_exact_ceilings(
    project: Path, ledger: str, expected: str
) -> None:
    (project / LEDGER).write_text(ledger, encoding="utf-8")
    refused = _run(project)
    assert refused.returncode == 1
    assert expected in refused.stderr


def test_gate_refuses_an_unavailable_measurement_scope(project: Path) -> None:
    _record(project)
    _commit(project, "Adopt budget")
    (project / SOURCE).unlink()
    empty = _run(project, "--report")
    assert empty.returncode == 1
    assert "Ruff measurement failed:" in empty.stderr
    (project / "src").rmdir()
    missing = _run(project)
    assert missing.returncode == 1
    assert "source directory is missing: src" in missing.stderr


def test_adoption_refuses_a_parent_without_package_sources(project: Path) -> None:
    (project / SOURCE).unlink()
    _commit(project, "Remove all package sources before adoption")
    _source(project, _function("choose", 12))
    _record(project)
    refused = _run(project)
    assert refused.returncode == 1
    assert "no committed Python sources under src" in refused.stderr
