# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — main-head CI completion policy
"""Pin the no-cancel boundary for every main-branch commit, and one run per pull request."""

from __future__ import annotations

from pathlib import Path

import yaml

GITHUB = Path(__file__).resolve().parents[1] / ".github"
CI_WORKFLOW = GITHUB / "workflows" / "ci.yml"
PUSH_FILTERS = {"branches", "branches-ignore", "tags", "tags-ignore"}


def test_each_push_head_has_a_unique_ci_concurrency_group() -> None:
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")

    assert (
        "group: ${{ github.workflow }}-${{ github.event_name == 'push' && "
        "github.sha || github.ref }}" in workflow
    )
    assert "cancel-in-progress: ${{ github.event_name != 'push' }}" in workflow


def test_ci_cannot_restore_ref_wide_push_cancellation() -> None:
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")

    assert "group: ${{ github.workflow }}-${{ github.ref }}" not in workflow
    assert "cancel-in-progress: true" not in workflow


def test_no_workflow_runs_twice_for_one_pull_request() -> None:
    """A push trigger beside ``pull_request`` names its branches or tags.

    Without that filter, a pull request from a branch of this repository, as Dependabot
    opens them, starts the workflow once for the push and once for the pull request.
    """
    checked = 0
    for path in sorted((GITHUB / "workflows").glob("*.yml")):
        # YAML 1.1 reads the bare key ``on`` as true.
        triggers = yaml.safe_load(path.read_text(encoding="utf-8"))[True]
        if {"push", "pull_request"} <= set(triggers):
            checked += 1
            assert PUSH_FILTERS & set(triggers["push"] or {}), f"{path.name} runs twice"
    assert checked >= 8


def test_dependabot_groups_the_small_updates_of_every_ecosystem() -> None:
    """Minor and patch updates of one ecosystem arrive in one pull request."""
    updates = yaml.safe_load((GITHUB / "dependabot.yml").read_text(encoding="utf-8"))["updates"]

    assert updates
    for update in updates:
        kinds = [group["update-types"] for group in update["groups"].values()]
        assert kinds == [["minor", "patch"]], (update["package-ecosystem"], update["directory"])
