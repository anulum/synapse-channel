# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — dependency-review workflow contract
"""Hold the pull-request dependency review to its trigger, pin, severity and visibility gate.

The workflow is read as YAML. The visibility gate's own shell script is also
run, with ``curl`` replaced by a stub that prints a chosen API answer and the
real ``jq`` reading it, so a gate that passes a private repository fails here.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from hang_guard import HANG_GUARD_SECONDS

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "dependency-review.yml"

_REVIEW_ACTION = (
    "actions/dependency-review-action@bbc44d14a204704ccc493733616cd1e93a0321ec"  # v5.0.1
)
_GATE_STEP = "Require a public repository"


def _workflow() -> dict[Any, Any]:
    workflow: dict[Any, Any] = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    return workflow


def _steps() -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = _workflow()["jobs"]["review"]["steps"]
    return steps


def test_it_runs_on_pull_requests_to_main_with_no_token_scope_but_contents_read() -> None:
    workflow = _workflow()
    # PyYAML reads the bare key ``on`` as the boolean true.
    assert workflow[True] == {"pull_request": {"branches": ["main"]}}
    assert workflow["permissions"] == {}
    assert workflow["concurrency"]["cancel-in-progress"] is True
    assert set(workflow["jobs"]) == {"review"}
    job = workflow["jobs"]["review"]
    assert job["runs-on"] == "ubuntu-latest"
    assert 0 < job["timeout-minutes"] <= 15
    assert job["permissions"] == {"contents": "read"}


def test_the_review_is_pinned_fails_on_moderate_and_never_comments_or_warns_only() -> None:
    reviews = [step for step in _steps() if str(step.get("uses", "")).startswith(_REVIEW_ACTION)]
    assert len(reviews) == 1
    assert reviews[0]["with"] == {"fail-on-severity": "moderate", "comment-summary-in-pr": False}
    text = WORKFLOW.read_text(encoding="utf-8")
    assert f"uses: {_REVIEW_ACTION} # v5.0.1" in text
    for refused in ("warn-only", "allow-licenses", "deny-licenses", "pull-requests:"):
        assert refused not in text, refused


def test_the_visibility_gate_runs_before_the_checkout_and_the_review() -> None:
    names = [step.get("name") or step.get("uses") for step in _steps()]
    gate = names.index(_GATE_STEP)
    assert gate == 1
    assert str(names[2]).startswith("actions/checkout@")
    assert str(names[3]) == "Review the dependency changes"
    script = _gate_script()
    assert "curl -fsSL --proto '=https'" in script
    assert "jq -r '.private | tojson'" in script
    assert script.startswith("set -euo pipefail\n")


def _gate_script() -> str:
    (gate,) = [step for step in _steps() if step.get("name") == _GATE_STEP]
    assert gate["env"] == {"GH_TOKEN": "${{ github.token }}"}
    script: str = gate["run"]
    return script


def _run_gate(
    tmp_path: Path, answer: str, *, curl_status: int = 0
) -> subprocess.CompletedProcess[str]:
    """Run the gate script with ``curl`` stubbed to print ``answer`` and exit ``curl_status``."""
    stubs = tmp_path / "bin"
    stubs.mkdir()
    curl = stubs / "curl"
    curl.write_text(
        f"#!/bin/sh\nprintf '%s' '{answer}'\nexit {curl_status}\n",
        encoding="utf-8",
    )
    curl.chmod(0o700)
    jq = shutil.which("jq")
    assert jq is not None, "the gate's own jq must be installed to test it"
    (stubs / "jq").symlink_to(jq)
    bash = shutil.which("bash")
    assert bash is not None
    environment = {
        "PATH": f"{stubs}{os.pathsep}{os.environ['PATH']}",
        "GH_TOKEN": "test-token",
        "GITHUB_API_URL": "https://api.github.invalid",
        "GITHUB_REPOSITORY": "anulum/synapse-channel",
    }
    return subprocess.run(  # test-only run of the workflow's own script with a stub curl
        [bash, "-c", _gate_script()],
        env=environment,
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )


def test_the_gate_lets_a_public_repository_through(tmp_path: Path) -> None:
    done = _run_gate(tmp_path, '{"private": false}')
    assert done.returncode == 0, done.stdout + done.stderr
    assert "dependency review runs" in done.stdout


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        ('{"private": true}', "::error::the repository is private"),
        ('{"private": null}', "::error::unexpected repository visibility: null"),
        ("{}", "::error::unexpected repository visibility: null"),
        ('{"private": "false"}', '::error::unexpected repository visibility: "false"'),
    ],
    ids=["private", "null", "missing", "string"],
)
def test_the_gate_fails_closed_unless_the_api_says_public(
    tmp_path: Path, answer: str, message: str
) -> None:
    done = _run_gate(tmp_path, answer)
    assert done.returncode == 1
    assert message in done.stdout


def test_the_gate_fails_when_the_api_cannot_be_read(tmp_path: Path) -> None:
    done = _run_gate(tmp_path, '{"private": false}', curl_status=22)
    assert done.returncode != 0
    assert "dependency review runs" not in done.stdout
