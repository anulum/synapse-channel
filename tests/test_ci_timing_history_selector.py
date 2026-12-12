# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — shard timing history selector policy tests
"""Prove the workflow uses plans and reads timing history qualified on main."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

_ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize(
    ("workflow", "planner", "worker", "aggregate", "history", "required", "prefix"),
    [
        (
            "ci.yml",
            "test-timings",
            "test",
            "test-complete",
            "ci",
            ["test-complete"],
            "core-ci-junit-v1-main",
        ),
        (
            "cross-os.yml",
            "macos-timings",
            "macos-shard",
            "macos-complete",
            "macos-history",
            ["macos-complete", "cross-os-filesystem"],
            "core-macos-junit-v1-main",
        ),
    ],
)
def test_workflow_freezes_the_plan_and_caches_only_qualified_main_history(
    workflow: str,
    planner: str,
    worker: str,
    aggregate: str,
    history: str,
    required: list[str],
    prefix: str,
) -> None:
    """Trace the actual workflow from central planner to qualified history write."""
    jobs = yaml.safe_load((_ROOT / ".github/workflows" / workflow).read_text())["jobs"]
    (restore,) = (
        step
        for step in jobs[planner]["steps"]
        if step.get("uses", "").startswith("actions/cache/restore@")
    )
    (save,) = (
        step
        for step in jobs[history]["steps"]
        if step.get("uses", "").startswith("actions/cache/save@")
    )
    assert set(required) <= set(jobs[history]["needs"])
    condition = "github.event_name == 'push' && github.ref == 'refs/heads/main'"
    assert save.get("if", jobs[history].get("if")) == condition
    key = prefix + "-${{ github.run_id }}-${{ github.run_attempt }}"
    assert restore["with"] == {"path": "timing-history", "key": key, "restore-keys": prefix + "-"}
    assert save["with"] == {"path": "timing-history", "key": key}
    (original,) = (step for step in jobs[planner]["steps"] if step.get("id") == "original")
    (upload,) = (
        step
        for step in jobs[planner]["steps"]
        if step.get("name") == "Publish the immutable run assignments"
    )
    artifact = original["env"]["PLAN_ARTIFACT"]
    assert upload["with"]["name"] == artifact
    assert "${{ github.run_id }}" in artifact and "${{ github.run_attempt }}" not in artifact
    assert upload["if"] == "steps.original.outputs.found == 'false'"
    assert "overwrite" not in upload["with"]
    matrix = jobs[worker]["strategy"]["matrix"]
    if workflow == "ci.yml":
        assert matrix == {"include": "${{ fromJSON(needs.test-timings.outputs.workers) }}"}
        assert jobs[planner]["env"] == {"SHARD_COUNT": "8", "COVERAGE_COUNT": "11"}
        assert jobs[planner]["outputs"]["workers"] == "${{ steps.matrix.outputs.workers }}"
        assert (
            jobs[planner]["outputs"]["coverage_count"]
            == "${{ steps.matrix.outputs.coverage_count }}"
        )
    else:
        assert matrix["shard"] == "${{ fromJSON(needs." + planner + ".outputs.indices) }}"
    worker_commands = "\n".join(str(step.get("run", "")) for step in jobs[worker]["steps"])
    aggregate_commands = "\n".join(str(step.get("run", "")) for step in jobs[aggregate]["steps"])
    if workflow == "ci.yml":
        assert (
            "--coverage-count ${{ needs.test-timings.outputs.coverage_count }}"
            in aggregate_commands
        )
        assert worker_commands.count("--shard-count=${{ needs.test-timings.outputs.count }}") == 1
        assert (
            worker_commands.count("--shard-count=${{ needs.test-timings.outputs.coverage_count }}")
            == 2
        )
    assert "--shard-plan=planning/" in worker_commands
    assert "--junitxml=worker.xml -o junit_family=xunit1" in worker_commands
    assert "--allow-earlier-attempts" in aggregate_commands
    assert "--plan" in aggregate_commands and "planning" in aggregate_commands
