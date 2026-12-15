# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — owner-local attention ordering, kind contract and cockpit projection bounds
"""Verify severity-first ordering, 9-kind Python/TypeScript parity, and bounded /attention.json."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest

from synapse_channel.core.approval_load_flags import ApprovalLoadFlag
from synapse_channel.core.attention import (
    MAX_ATTENTION_FIELD_LENGTH,
    STORED_ATTENTION_KINDS,
    AttentionEvidence,
    _approval_load_evidence,
    bound_attention_text,
)
from synapse_channel.core.attention_store import AttentionStoreError, queue_view, sync_evidence
from synapse_channel.dashboard_attention import serve_attention


def test_python_and_cockpit_stored_attention_kinds_match_exactly() -> None:
    """Python STORED_ATTENTION_KINDS and Cockpit attentionFeed.ts stay in exact lockstep."""
    feed_ts = (
        Path(__file__).resolve().parents[1]
        / "clients"
        / "cockpit"
        / "src"
        / "lib"
        / "attentionFeed.ts"
    ).read_text(encoding="utf-8")
    match = re.search(
        r"export const STORED_ATTENTION_KINDS = \[(.*?)\] as const;",
        feed_ts,
        re.DOTALL,
    )
    assert match is not None
    ts_kinds = tuple(re.findall(r'"([a-z0-9_]+)"', match.group(1)))
    assert ts_kinds == STORED_ATTENTION_KINDS
    assert len(STORED_ATTENTION_KINDS) == 10
    assert "unacked_request" in STORED_ATTENTION_KINDS


def test_severity_first_ordering_prevents_alphabetical_starvation_of_critical_alerts(
    tmp_path: Path,
) -> None:
    """Critical contradictions and reviews outrank 205 alphabetical warning approvals."""
    queue = tmp_path / "private" / "queue.db"
    now = time.time()
    evidence = [
        AttentionEvidence(
            key=f"approval:task-{idx:03d}",
            kind="approval",
            subject=f"task-{idx:03d}",
            severity="warning",
            state="open",
            action="Review the pending approval",
            source_revision=str(idx),
            observed_at=now - 500 + idx,
            expires_at=None,
        )
        for idx in range(205)
    ]
    evidence.extend(
        [
            AttentionEvidence(
                key="delivery:999",
                kind="recovery",
                subject="999",
                severity="info",
                state="open",
                action="Inspect the delivery acknowledgement",
                source_revision="206",
                observed_at=now - 600,
                expires_at=None,
            ),
            AttentionEvidence(
                key="operation-contradiction:op-crit-1",
                kind="operation_contradiction",
                subject="op-crit-1",
                severity="critical",
                state="open",
                action="Inspect the operation chain",
                source_revision="207",
                observed_at=now - 10,
                expires_at=None,
            ),
            AttentionEvidence(
                key="approval:overdue-task",
                kind="approval",
                subject="overdue-task",
                severity="critical",
                state="expired",
                action="Review the overdue approval",
                source_revision="208",
                observed_at=now - 20,
                expires_at=now - 5,
            ),
            AttentionEvidence(
                key="review:unbound-finding",
                kind="review_feedback",
                subject="review-feedback:abc",
                severity="critical",
                state="open",
                action="Bind the exact author task and session",
                source_revision="209",
                observed_at=now - 15,
                expires_at=None,
            ),
        ]
    )
    sync_evidence(queue, source="hub", evidence=evidence, now=now)
    view = queue_view(queue, now=now)
    top_keys = [row["key"] for row in view["alerts"][:4]]
    assert top_keys == [
        "approval:overdue-task",
        "operation-contradiction:op-crit-1",
        "review:unbound-finding",
        "approval:task-000",
    ]
    assert view["alerts"][-1]["key"] == "delivery:999"

    response = serve_attention(queue)
    assert response.status == 200
    payload = json.loads(response.body)
    assert len(payload["alerts"]) == 200
    assert payload["remaining"] == 9
    assert [row["key"] for row in payload["alerts"][:3]] == [
        "approval:overdue-task",
        "operation-contradiction:op-crit-1",
        "review:unbound-finding",
    ]


def test_sync_evidence_refuses_unknown_alert_kind(tmp_path: Path) -> None:
    """Unknown stored kinds fail closed at sync_evidence instead of poisoning /attention.json."""
    queue = tmp_path / "private" / "queue.db"
    bad = AttentionEvidence(
        key="mystery:1",
        kind="invented_kind",
        subject="1",
        severity="warning",
        state="open",
        action="Inspect",
        source_revision="1",
        observed_at=100.0,
        expires_at=None,
    )
    with pytest.raises(AttentionStoreError, match="evidence is invalid"):
        sync_evidence(queue, source="hub", evidence=(bad,), now=100.0)


def test_dashboard_attention_bounds_oversized_subject_and_action_for_strict_cockpit_parser(
    tmp_path: Path,
) -> None:
    """Oversized subjects and approval-load actions are bounded to <= 256 chars at projection."""
    queue = tmp_path / "private" / "queue.db"
    now = time.time()
    long_subject = "s" * 400
    long_detail = "batch-" + ("x" * 350)
    flag_ev = _approval_load_evidence(
        ApprovalLoadFlag(
            kind="approval_batch_oversized",
            subject=long_subject,
            detail=long_detail,
            seq=42,
            ts=now - 5,
        )
    )
    assert len(flag_ev.action) == MAX_ATTENTION_FIELD_LENGTH
    assert flag_ev.action.endswith("\u2026")
    assert bound_attention_text("short") == "short"

    long_action_ev = AttentionEvidence(
        key="operation-contradiction:op-long",
        kind="operation_contradiction",
        subject="o" * 320,
        severity="critical",
        state="open",
        action="a" * 320,
        source_revision="43",
        observed_at=now - 1,
        expires_at=None,
    )
    sync_evidence(queue, source="hub", evidence=(flag_ev, long_action_ev), now=now)
    response = serve_attention(queue)
    assert response.status == 200
    payload = json.loads(response.body)
    assert len(payload["alerts"]) == 2
    for row in payload["alerts"]:
        assert len(row["subject"]) <= MAX_ATTENTION_FIELD_LENGTH
        assert len(row["action"]) <= MAX_ATTENTION_FIELD_LENGTH
        assert row["subject"].endswith("\u2026")
        assert row["action"].endswith("\u2026")
