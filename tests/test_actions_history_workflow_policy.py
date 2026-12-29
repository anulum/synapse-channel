# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — recent Actions history workflow contract
"""Pin the history audit's bounded, fail-visible, read-only behavior."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "actions-history-audit.yml"


def test_history_audit_is_weekly_manual_and_read_only() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    event_block = text.split("\non:\n", 1)[1].split("\npermissions:\n", 1)[0]
    permission_block = text.split("\npermissions:\n", 1)[1].split("\nconcurrency:\n", 1)[0]

    assert 'cron: "10 6 * * 1"' in event_block
    assert "\n  workflow_dispatch:" in event_block
    assert "\n  push:" not in event_block
    assert "\n  pull_request:" not in event_block
    assert permission_block.strip().splitlines() == ["actions: read", "  contents: read"]
    assert "cancel-in-progress: false" in text
    assert "timeout-minutes: 10" in text


def test_history_query_and_classifier_are_bounded_and_fail_visible() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")

    assert "--branch main" in text
    assert "--limit 500" in text
    assert (
        "--json databaseId,conclusion,status,workflowName,workflowDatabaseId,headSha,"
        "headBranch,createdAt,event,displayTitle\n" in text
    )
    assert "--input actions-history.json" in text
    assert "--exclude-workflow actions-history-audit" in text
    assert "continue-on-error" not in text
    assert "if: always()" in text
    assert "actions-history*.json" in text
    assert "if-no-files-found: error" in text
    assert "retention-days: 30" in text


def test_preview_runs_are_judged_by_the_job_that_ends_them() -> None:
    """The audit asks for a job that ``python-next`` really ends with when it ran."""
    text = WORKFLOW.read_text(encoding="utf-8")
    asked = re.findall(r'--deciding-job "([^"=]+)=([^"]+)"', text)
    assert [workflow for workflow, _ in asked] == ["python-next"]

    preview = (WORKFLOW.parent / "python-next.yml").read_text(encoding="utf-8")
    assert "\nname: python-next\n" in preview
    last = re.findall(r"^  ([a-z]+):\n    name: (.+)$", preview, flags=re.MULTILINE)[-1]
    assert last == ("compare", asked[0][1])

    collect, judge = text.index("> actions-history-jobs.json"), text.index("--jobs actions-history")
    assert collect < judge
    assert 'select(.workflowName == "python-next" and .conclusion == "success")' in text


def test_history_workflow_uses_only_expected_sha_pinned_actions() -> None:
    text = WORKFLOW.read_text(encoding="utf-8")
    actions = re.findall(r"uses: ([^\s@]+)@([0-9a-f]{40})(?:\s|$)", text)

    assert actions == [
        ("step-security/harden-runner", "2729a7c62761011636927c1fdd6ae297c79cf96c"),
        ("actions/checkout", "3d3c42e5aac5ba805825da76410c181273ba90b1"),
        ("actions/setup-python", "6d4fd22b20465ccc0f7354476588e8df7c9ca0e0"),
        ("actions/upload-artifact", "cf430e030ddbb5b0abf93d22962f4752f3646cd9"),
    ]
