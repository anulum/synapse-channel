# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — every hosted job ends by itself when it hangs
"""Every job that runs on a machine names a limit against hanging.

Without one a stuck job holds its machine for six hours. The limit is no measure of
speed, so it stays far above the time that the job really takes.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
SHORTEST = 5
HOSTED_DEFAULT = 360


def _jobs() -> dict[str, dict[str, Any]]:
    """Return every job of every workflow by file and name."""
    found: dict[str, dict[str, Any]] = {}
    for path in sorted(WORKFLOWS.glob("*.y*ml")):
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        found |= {f"{path.name}:{name}": job for name, job in document["jobs"].items()}
    return found


def _limits(job: dict[str, Any]) -> list[object]:
    """Return the limit of a job, or one for each row of its matrix that sets it."""
    limit = job.get("timeout-minutes")
    named = re.fullmatch(r"\$\{\{ matrix\.(\w+) \}\}", str(limit))
    if named is None:
        return [limit]
    return [row.get(named[1]) for row in job["strategy"]["matrix"]["include"]]


JOBS = _jobs()


@pytest.mark.parametrize("name", sorted(name for name, job in JOBS.items() if "uses" not in job))
def test_a_job_on_a_machine_names_a_limit_against_hanging(name: str) -> None:
    limits = _limits(JOBS[name])
    assert limits
    for limit in limits:
        assert isinstance(limit, int), f"{name} has no timeout-minutes and may hang for six hours"
        assert SHORTEST <= limit < HOSTED_DEFAULT


def test_a_caller_leaves_the_limit_to_the_workflow_it_calls() -> None:
    callers = {name: job for name, job in JOBS.items() if "uses" in job}
    assert "publish.yml:build-release" in callers
    for name, job in callers.items():
        assert "timeout-minutes" not in job, f"GitHub refuses the key in {name}"
        assert job["uses"].startswith("./.github/workflows/"), f"{name} calls {job['uses']}"
