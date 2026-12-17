# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests for the pydoclint docstring consistency budget
"""Exercise the docstring budget with actual pydoclint runs over real files."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from tools.check_docstring_budget import (
    DocstringBudgetError,
    checker_options,
    judge,
    measure,
    read_budget,
)

ROOT = Path(__file__).resolve().parents[1]

MODULE = '''"""A module with docstrings that disagree with their signatures."""


def scale(value: int, factor: int) -> int:
    """Scale a value.

    Parameters
    ----------
    value : int
        The value.

    Returns
    -------
    int
        The scaled value.
    """
    return value * factor


def short(value: int) -> int:
    """Return the value."""
    if value < 0:
        raise ValueError("negative")
    return value
'''
"""One undocumented argument (DOC101, DOC103); the short docstring is skipped."""


def _project(tmp_path: Path, *, skip_short: str = "true", budget: str | None = None) -> Path:
    """Write a project with the fixture module, a checker table and a budget."""
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "mod.py").write_text(MODULE, encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        f'[tool.pydoclint]\nstyle = "numpy"\nskip-checking-short-docstrings = {skip_short}\n',
        encoding="utf-8",
    )
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "docstring_budget.toml").write_text(
        "[ceilings]\nDOC101 = 1\nDOC103 = 1\n" if budget is None else budget,
        encoding="utf-8",
    )
    return tmp_path


def _run(root: Path) -> subprocess.CompletedProcess[str]:
    """Run the tool as a command against ``root``."""
    return subprocess.run(
        [sys.executable, "-m", "tools.check_docstring_budget", "--root", str(root)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )


def test_the_repository_holds_its_recorded_ceilings() -> None:
    """The committed budget matches pydoclint's findings over the package source."""
    done = _run(ROOT)
    assert done.returncode == 0, done.stderr
    assert "every ceiling held" in done.stdout


def test_a_project_at_its_ceilings_passes(tmp_path: Path) -> None:
    """Counts equal to their ceilings pass and are summarised."""
    done = _run(_project(tmp_path))
    assert done.returncode == 0, done.stderr
    assert done.stdout == "docstring budget: 2 findings in 2 rules, every ceiling held\n"


def test_a_count_above_its_ceiling_fails(tmp_path: Path) -> None:
    """A finding the budget does not record fails with its rule named."""
    done = _run(_project(tmp_path, budget="[ceilings]\nDOC101 = 1\n"))
    assert done.returncode == 1
    assert "DOC103: 1 findings exceed the ceiling of 0" in done.stderr


def test_a_count_below_its_ceiling_fails_until_the_ceiling_falls(tmp_path: Path) -> None:
    """A fixed finding must lower its ceiling in the same change."""
    done = _run(_project(tmp_path, budget="[ceilings]\nDOC101 = 2\nDOC103 = 1\n"))
    assert done.returncode == 1
    assert "DOC101: 1 findings, below the ceiling of 2: lower its ceiling to 1" in done.stderr


def test_an_unreadable_budget_is_a_usage_failure(tmp_path: Path) -> None:
    """A budget that cannot be read stops the check with status 2."""
    done = _run(_project(tmp_path, budget="[ceilings]\nDOC101 = 0\n"))
    assert done.returncode == 2
    assert "DOC101 must have a positive integer ceiling" in done.stderr


def test_the_checker_options_reach_pydoclint(tmp_path: Path) -> None:
    """Checking short docstrings too finds the undocumented raise and return."""
    root = _project(tmp_path, skip_short="false")
    counts = measure(root / "src", checker_options(root / "pyproject.toml"))
    assert dict(counts) == {
        "DOC101": 2,
        "DOC103": 2,
        "DOC201": 1,
        "DOC203": 1,
        "DOC501": 1,
        "DOC503": 1,
    }


def test_options_are_passed_in_camel_case(tmp_path: Path) -> None:
    """Kebab-case keys of the table become the visitor's keyword arguments."""
    root = _project(tmp_path)
    assert checker_options(root / "pyproject.toml") == {
        "style": "numpy",
        "skipCheckingShortDocstrings": True,
    }


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[tool]\nruff = {}\n", "has no [tool.pydoclint] table"),
        ("[tool.pydoclint]\n", "has no [tool.pydoclint] table"),
        ("tool = 1\n", "has no [tool.pydoclint] table"),
        ("[tool.pydoclint\n", "cannot read"),
    ],
)
def test_a_missing_or_broken_checker_table_is_refused(
    tmp_path: Path, text: str, message: str
) -> None:
    """The options table must exist, be a table and parse."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(text, encoding="utf-8")
    with pytest.raises(DocstringBudgetError, match=message.replace("[", r"\[")):
        checker_options(pyproject)


def test_a_missing_pyproject_is_refused(tmp_path: Path) -> None:
    """A project without ``pyproject.toml`` has no options to read."""
    with pytest.raises(DocstringBudgetError, match="cannot read"):
        checker_options(tmp_path / "pyproject.toml")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("ceilings = 1\n", r"has no \[ceilings\] table"),
        ("[other]\n", r"has no \[ceilings\] table"),
        ("[ceilings]\nD101 = 1\n", "'D101' is not a pydoclint rule code"),
        ("[ceilings]\nDOC101 = true\n", "DOC101 must have a positive integer ceiling"),
        ('[ceilings]\nDOC101 = "1"\n', "DOC101 must have a positive integer ceiling"),
        ("[ceilings]\nDOC101 = -1\n", "DOC101 must have a positive integer ceiling"),
    ],
)
def test_a_malformed_budget_is_refused(tmp_path: Path, text: str, message: str) -> None:
    """Every key is a rule code and every ceiling a positive integer."""
    budget = tmp_path / "budget.toml"
    budget.write_text(text, encoding="utf-8")
    with pytest.raises(DocstringBudgetError, match=message):
        read_budget(budget)


def test_a_valid_budget_is_read(tmp_path: Path) -> None:
    """Rule codes map to their ceilings."""
    budget = tmp_path / "budget.toml"
    budget.write_text("[ceilings]\nDOC101 = 3\nDOC501 = 7\n", encoding="utf-8")
    assert read_budget(budget) == {"DOC101": 3, "DOC501": 7}


def test_a_source_that_does_not_parse_is_refused(tmp_path: Path) -> None:
    """A syntax error stops the measurement instead of hiding findings."""
    root = _project(tmp_path)
    (root / "src" / "pkg" / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    with pytest.raises(DocstringBudgetError, match="cannot parse"):
        measure(root / "src", checker_options(root / "pyproject.toml"))


def test_a_source_that_is_not_utf8_is_refused(tmp_path: Path) -> None:
    """Bytes that do not decode stop the measurement."""
    root = _project(tmp_path)
    (root / "src" / "pkg" / "undecodable.py").write_bytes(b'"""Bytes \xff that do not decode."""\n')
    with pytest.raises(DocstringBudgetError, match="cannot parse"):
        measure(root / "src", checker_options(root / "pyproject.toml"))


def test_an_option_pydoclint_does_not_know_is_refused(tmp_path: Path) -> None:
    """A misspelt option in the table is an error, not a silent default."""
    root = _project(tmp_path)
    with pytest.raises(DocstringBudgetError, match="pydoclint refused an option"):
        measure(root / "src", {"style": "numpy", "skipCheckingShortDocstringz": True})


def test_judge_names_each_differing_rule_in_order() -> None:
    """Rises, falls and falls to zero each get their own instruction."""
    assert judge({"DOC101": 3, "DOC105": 1}, {"DOC101": 2, "DOC103": 4, "DOC105": 2}) == [
        "DOC101: 3 findings exceed the ceiling of 2",
        "DOC103: 0 findings, below the ceiling of 4: remove its ceiling",
        "DOC105: 1 findings, below the ceiling of 2: lower its ceiling to 1",
    ]


def test_judge_accepts_counts_equal_to_their_ceilings() -> None:
    """Equal counts and ceilings leave nothing to report."""
    assert judge({"DOC101": 2}, {"DOC101": 2}) == []
    assert judge({}, {}) == []
