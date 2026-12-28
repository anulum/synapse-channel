# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — per-test outcomes and collection failures as one JSON record
"""Record the outcome of every test and every collection failure of one pytest run.

``python-next`` compares a prerelease interpreter's run with the green 3.15 lane of
the same commit test by test, so it needs each node ID's outcome, not a summary.
Load with ``-p tools.pytest_outcomes --outcomes-output PATH``. The record is
written when the session finishes, whatever its exit status.

An outcome is ``error`` when setup or teardown failed, ``failed`` when the test
body failed, ``skipped`` when it was skipped, and ``passed`` otherwise. A worse
phase wins: a test whose body passed but whose teardown failed is an ``error``.
The end of the report of every failed or errored test is kept beside its outcome.

``--outcomes-only PATH`` names a JSON list of node IDs and leaves every other collected
test out. Naming the IDs as arguments would end the whole session when one of them is
not found.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import cast

import pytest

SCHEMA = 1
"""Version of the record layout."""

MAX_ERROR_CHARS = 4000
"""How much of a failure's report is kept (its end, where the cause is)."""

_RANK = {"passed": 0, "skipped": 1, "failed": 2, "error": 3}


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register the output path of the outcome record."""
    group = parser.getgroup("outcomes")
    group.addoption("--outcomes-output", type=Path)
    group.addoption("--outcomes-only", type=Path)


def pytest_configure(config: pytest.Config) -> None:
    """Start recording when an output path was given."""
    output = cast("Path | None", config.getoption("outcomes_output"))
    if output is not None:
        config.pluginmanager.register(OutcomeRecorder(output), "synapse-outcomes")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Keep only the tests listed in the ``--outcomes-only`` file, when one was given."""
    only = cast("Path | None", config.getoption("outcomes_only"))
    if only is None:
        return
    wanted = set(json.loads(only.read_text(encoding="utf-8")))
    config.hook.pytest_deselected(items=[item for item in items if item.nodeid not in wanted])
    items[:] = [item for item in items if item.nodeid in wanted]


def phase_outcome(when: str, outcome: str) -> str:
    """Return the outcome one report phase gives its test.

    Parameters
    ----------
    when : str
        ``setup``, ``call`` or ``teardown``.
    outcome : str
        pytest's ``passed``, ``failed`` or ``skipped`` for that phase.

    Returns
    -------
    str
        ``error`` for a failed setup or teardown, otherwise ``outcome``.
    """
    if outcome == "failed" and when != "call":
        return "error"
    return outcome


class OutcomeRecorder:
    """Collects outcomes during the session and writes them at its end.

    Parameters
    ----------
    output : pathlib.Path
        Where the JSON record is written.
    """

    def __init__(self, output: Path) -> None:
        self.output = output
        self.tests: dict[str, str] = {}
        self.messages: dict[str, str] = {}
        self.collection_errors: list[dict[str, str]] = []

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        """Keep the worst outcome any phase of a test reported, and why it failed."""
        outcome = phase_outcome(report.when, report.outcome)
        current = self.tests.get(report.nodeid)
        if current is None or _RANK[outcome] > _RANK[current]:
            self.tests[report.nodeid] = outcome
            if outcome in {"failed", "error"}:
                self.messages[report.nodeid] = report.longreprtext[-MAX_ERROR_CHARS:]

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        """Keep every module or package that could not be collected, with its cause."""
        if report.failed:
            self.collection_errors.append(
                {"nodeid": report.nodeid, "error": str(report.longrepr)[-MAX_ERROR_CHARS:]}
            )

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        """Write the record, including the session's exit status."""
        record = {
            "schema": SCHEMA,
            "python": ".".join(str(part) for part in sys.version_info[:3]),
            "python_release": f"{sys.version_info.releaselevel}{sys.version_info.serial}",
            "exitstatus": int(exitstatus),
            "tests": dict(sorted(self.tests.items())),
            "messages": dict(sorted(self.messages.items())),
            "collection_errors": self.collection_errors,
        }
        self.output.parent.mkdir(parents=True, exist_ok=True)
        self.output.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
