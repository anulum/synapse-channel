# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — vendor-discovery workflow contract
"""The weekly discovery run keeps its report and proposed catalog for the review, briefly."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"
WORKFLOW = WORKFLOWS / "vendor-discovery.yml"

_PINNED = re.compile(r"actions/upload-artifact@[0-9a-f]{40} # v\d+")


def _steps() -> list[dict[str, Any]]:
    """Return the discovery job's steps."""
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = document["jobs"]["public-candidates"]["steps"]
    assert isinstance(steps, list)
    return steps


def _upload_references() -> set[str]:
    """Return every ``upload-artifact`` reference, with its version comment, in all workflows."""
    found: set[str] = set()
    for path in sorted(WORKFLOWS.glob("*.yml")):
        found.update(re.findall(r"actions/upload-artifact@\S+ # v\d+", path.read_text("utf-8")))
    return found


def test_the_report_and_proposal_are_uploaded_even_when_the_check_refuses() -> None:
    """One upload step, after the check, always run, holding exactly the two review files."""
    steps = _steps()
    names = [step.get("name", step.get("uses", "")) for step in steps]
    uploads = [step for step in steps if str(step.get("uses", "")).startswith("actions/upload-")]
    assert len(uploads) == 1
    (upload,) = uploads
    check = names.index("Compare public feeds with the reviewed catalog")
    assert steps.index(upload) > check
    assert upload["if"] == "always()"
    paths = [line.strip() for line in upload["with"]["path"].splitlines() if line.strip()]
    assert paths == [
        "${{ runner.temp }}/vendor-discovery.json",
        "${{ runner.temp }}/vendor-catalog-proposal.json",
    ]
    command = steps[check]["run"]
    assert '--report "$RUNNER_TEMP/vendor-discovery.json"' in command
    assert '--next-catalog "$RUNNER_TEMP/vendor-catalog-proposal.json"' in command


def test_a_missing_report_fails_and_the_artifact_lives_one_week() -> None:
    """No report is an error, not a warning, and the files are kept seven days, as documented."""
    (upload,) = [step for step in _steps() if "upload-artifact" in str(step.get("uses", ""))]
    assert upload["with"]["if-no-files-found"] == "error"
    assert upload["with"]["retention-days"] == 7
    assert upload["with"]["name"] == "vendor-discovery-review"
    docs = (ROOT / "docs" / "vendor-discovery.md").read_text(encoding="utf-8")
    assert "report and proposed baseline as seven-day artifacts" in docs


def test_the_upload_uses_the_one_pinned_reference_every_workflow_uses() -> None:
    """The step is pinned by commit SHA, to the same reference as every other upload step."""
    text = WORKFLOW.read_text(encoding="utf-8")
    (reference,) = re.findall(r"actions/upload-artifact@\S+ # v\d+", text)
    assert _PINNED.fullmatch(reference)
    assert _upload_references() == {reference}


def test_the_run_still_only_reads_the_repository() -> None:
    """Keeping an artifact needs no permission beyond reading the contents."""
    document = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    assert document["permissions"] == {"contents": "read"}
    assert "permissions" not in document["jobs"]["public-candidates"]
