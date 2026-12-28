# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the per-test outcome record of a real pytest run
"""Run pytest with ``tools.pytest_outcomes`` on a small project and read its record."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tools.pytest_outcomes import phase_outcome

ROOT = Path(__file__).resolve().parents[1]

PROJECT = {
    "test_mixed.py": (
        "import pytest\n"
        "@pytest.fixture\n"
        "def broken_teardown():\n"
        "    yield\n"
        "    raise RuntimeError('teardown broke')\n"
        "def test_passes():\n"
        "    assert True\n"
        "def test_fails():\n"
        "    assert 1 == 2, 'body failed'\n"
        "def test_skips():\n"
        # Split so the skip ledger does not count this fixture project's own skip.
        "    pytest." + "skip('not here')\n"
        "def test_teardown_breaks(broken_teardown):\n"
        "    assert True\n"
    ),
    "test_unimportable.py": "import yaml_that_does_not_exist\n",
}


def _run(root: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    env = dict(
        os.environ,
        PYTHONPATH=str(ROOT),
        PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *extra],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_every_outcome_and_collection_failure_is_recorded(tmp_path: Path) -> None:
    root = tmp_path / "project"
    root.mkdir()
    (root / "pyproject.toml").write_text('[tool.pytest.ini_options]\naddopts = ""\n')
    for name, body in PROJECT.items():
        (root / name).write_text(body, encoding="utf-8")

    result = _run(
        root,
        "-p",
        "tools.pytest_outcomes",
        "--outcomes-output",
        "out/outcomes.json",
        "--continue-on-collection-errors",
    )

    record = json.loads((root / "out" / "outcomes.json").read_text(encoding="utf-8"))
    assert result.returncode == record["exitstatus"] == 1
    assert record["schema"] == 1
    assert record["python"] == ".".join(str(part) for part in sys.version_info[:3])
    assert record["tests"] == {
        "test_mixed.py::test_fails": "failed",
        "test_mixed.py::test_passes": "passed",
        "test_mixed.py::test_skips": "skipped",
        "test_mixed.py::test_teardown_breaks": "error",
    }
    assert "body failed" in record["messages"]["test_mixed.py::test_fails"]
    assert "teardown broke" in record["messages"]["test_mixed.py::test_teardown_breaks"]
    assert set(record["messages"]) == {
        "test_mixed.py::test_fails",
        "test_mixed.py::test_teardown_breaks",
    }
    (failure,) = record["collection_errors"]
    assert failure["nodeid"] == "test_unimportable.py"
    assert "No module named 'yaml_that_does_not_exist'" in failure["error"]


def test_only_the_listed_tests_run_and_an_unknown_name_ends_nothing(tmp_path: Path) -> None:
    """A test that is gone would end the session when it is named as an argument."""
    root = tmp_path / "listed"
    root.mkdir()
    (root / "pyproject.toml").write_text('[tool.pytest.ini_options]\naddopts = ""\n')
    (root / "test_mixed.py").write_text(PROJECT["test_mixed.py"], encoding="utf-8")
    (root / "only.json").write_text('["test_mixed.py::test_fails", "test_mixed.py::test_gone"]')
    selection = ("--outcomes-only", "only.json", "--outcomes-output", "out.json")
    result = _run(root, "-p", "tools.pytest_outcomes", *selection)
    record = json.loads((root / "out.json").read_text(encoding="utf-8"))
    assert record["tests"] == {"test_mixed.py::test_fails": "failed"}
    assert result.returncode == record["exitstatus"] == 1


def test_without_an_output_path_nothing_is_recorded(tmp_path: Path) -> None:
    root = tmp_path / "quiet"
    root.mkdir()
    (root / "pyproject.toml").write_text('[tool.pytest.ini_options]\naddopts = ""\n')
    (root / "test_one.py").write_text("def test_one():\n    assert True\n", encoding="utf-8")
    result = _run(root, "-p", "tools.pytest_outcomes")
    assert result.returncode == 0, result.stdout + result.stderr
    assert sorted(path.name for path in root.iterdir()) == ["pyproject.toml", "test_one.py"]


@pytest.mark.parametrize(
    ("when", "outcome", "expected"),
    [
        ("setup", "failed", "error"),
        ("call", "failed", "failed"),
        ("teardown", "failed", "error"),
        ("setup", "skipped", "skipped"),
        ("call", "passed", "passed"),
    ],
)
def test_a_failed_setup_or_teardown_is_an_error(when: str, outcome: str, expected: str) -> None:
    assert phase_outcome(when, outcome) == expected
