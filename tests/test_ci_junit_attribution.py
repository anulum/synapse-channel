# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — attributing JUnit cases to the module that collected them
"""Attribute xunit1 cases whose defining file differs from the collecting module."""

from __future__ import annotations

import os
import subprocess
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest
from tools.ci_junit_timings import read_junit_durations

_MACHINE = '''\
"""A stateful machine whose TestCase class is defined inside Hypothesis."""

from hypothesis import settings
from hypothesis.stateful import RuleBasedStateMachine, rule


class Machine(RuleBasedStateMachine):
    """Take one trivial step."""

    @rule()
    def step(self) -> None:
        """Do nothing."""


TestMachine = Machine.TestCase
TestMachine.settings = settings(max_examples=2, stateful_step_count=2, deadline=None)
'''


def _xunit1_report(project: Path, files: dict[str, str], *paths: str) -> Path:
    """Write ``files`` into ``project``, run pytest on ``paths`` and return the xunit1 report."""
    (project / "pyproject.toml").write_text('[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')
    for name, text in files.items():
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        (project / name).write_text(text, encoding="utf-8")
    report = project / "report.xml"
    environment = {**os.environ, "PYTEST_ADDOPTS": ""}
    environment.pop("COVERAGE_FILE", None)
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-o",
            "junit_family=xunit1",
            f"--junit-xml={report}",
            *paths,
        ],
        cwd=project,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    return report


def test_a_real_stateful_case_counts_for_the_module_that_collected_it(tmp_path: Path) -> None:
    """Pytest names Hypothesis's own file; the classname still leads to the selected module."""
    report = _xunit1_report(tmp_path, {"tests/test_machine.py": _MACHINE}, "tests/test_machine.py")
    (case,) = ElementTree.parse(report).getroot().iter("testcase")
    assert case.get("file", "").replace("\\", "/").endswith("hypothesis/stateful.py")
    assert case.get("classname") == "tests.test_machine.TestMachine"

    durations = read_junit_durations(report, ["tests/test_machine.py::TestMachine::runTest"])

    assert set(durations) == {"tests/test_machine.py"}


def _report(tmp_path: Path, case: str) -> Path:
    """Write a one-case xunit1 report."""
    path = tmp_path / "report.xml"
    path.write_text(f"<testsuites><testsuite>{case}</testsuite></testsuites>", encoding="utf-8")
    return path


def test_a_case_that_neither_file_nor_classname_places_is_refused(tmp_path: Path) -> None:
    """A foreign file whose classname names no selected module stays unexpected."""
    path = _report(
        tmp_path,
        '<testcase file="lib/stateful.py" classname="tests.test_other.TestMachine" time="0.5"/>',
    )
    with pytest.raises(ValueError, match="unexpected JUnit testcase"):
        read_junit_durations(path, ["tests/test_machine.py::TestMachine::runTest"])


def test_a_classname_matches_a_module_only_at_a_dotted_boundary(tmp_path: Path) -> None:
    """The case of ``test_ab`` is never counted for the selected ``test_a`` prefix."""
    path = _report(
        tmp_path,
        '<testcase file="lib/stateful.py" classname="tests.test_ab.TestMachine" time="0.5"/>',
    )
    assert read_junit_durations(path, ["tests/test_ab.py::TestMachine::runTest"]) == {
        "tests/test_ab.py": 0.5
    }
    with pytest.raises(ValueError, match="unexpected JUnit testcase"):
        read_junit_durations(path, ["tests/test_a.py::test_one"])


def test_the_longest_selected_module_wins_a_shared_dotted_prefix(tmp_path: Path) -> None:
    """A nested module is preferred to a shorter module that prefixes its dotted name."""
    path = _report(
        tmp_path,
        '<testcase file="tests/suite.py" classname="tests.suite" time="0.25"/>'
        '<testcase file="lib/stateful.py" time="0.5"'
        ' classname="tests.suite.test_deep.TestMachine"/>',
    )
    selected = ["tests/suite.py::test_one", "tests/suite/test_deep.py::TestMachine::runTest"]
    assert read_junit_durations(path, selected) == {
        "tests/suite.py": 0.25,
        "tests/suite/test_deep.py": 0.5,
    }


def test_a_test_imported_from_a_helper_counts_for_the_importing_module(tmp_path: Path) -> None:
    """A module-level test defined in a helper has the helper as ``file`` and the module as class.

    Its classname is exactly the importing module's dotted name, with no class after it.
    """
    report = _xunit1_report(
        tmp_path,
        {
            "tests/shared_checks.py": 'def test_shared() -> None:\n    """Pass."""\n',
            "tests/test_reexport.py": (
                "from shared_checks import test_shared\n\n__all__ = ['test_shared']\n"
            ),
        },
        "tests/test_reexport.py",
    )
    (case,) = ElementTree.parse(report).getroot().iter("testcase")
    assert case.get("file", "").replace("\\", "/") == "tests/shared_checks.py"
    assert case.get("classname") == "tests.test_reexport"

    durations = read_junit_durations(report, ["tests/test_reexport.py::test_shared"])

    assert set(durations) == {"tests/test_reexport.py"}


def test_a_collection_skip_keeps_its_own_file_when_its_classname_names_a_selected_module(
    tmp_path: Path,
) -> None:
    """A skipped collector's own file decides, even when its classname names a selected module.

    Pytest itself leaves a collection skip's classname empty. An emitter that fills it in, for
    ``tests/suite/test_skip.py`` beside a selected ``tests/suite.py``, still yields
    ``tests.suite``. The skip must stay with the skipped module, not move to ``tests/suite.py``.
    """
    path = _report(
        tmp_path,
        '<testcase file="tests/suite.py" classname="tests.suite" time="0.25"/>'
        '<testcase file="tests/suite/test_skip.py" classname="tests.suite" name="test_skip"'
        ' time="0.0"><skipped message="collection skipped"/></testcase>',
    )
    durations = read_junit_durations(
        path, ["tests/suite.py::test_one"], ["tests/suite/test_skip.py"]
    )

    assert durations == {"tests/suite.py": 0.25}
