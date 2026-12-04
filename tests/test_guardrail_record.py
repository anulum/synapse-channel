# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — closed durable guardrail record contract
"""Reject unbounded and inconsistent records before they reach the journal."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

from synapse_channel.core.guardrail_record import (
    GUARDRAIL_VERDICT_SCHEMA,
    GuardrailRecordError,
    latest_guardrails,
    parse_guardrail_task,
    parse_guardrail_verdict,
)
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.workflow import WorkflowError, parse_workflow
from synapse_channel.guardrail_text import digest


def _record() -> dict[str, Any]:
    return {
        "schema": GUARDRAIL_VERDICT_SCHEMA,
        "policy_digest": digest(b"policy"),
        "input_digest": digest(b"artifact"),
        "normalized_digest": digest(b"artifact"),
        "outcome": "pass",
        "checks": [
            {"kind": "keywords", "action": "fail", "outcome": "pass", "findings": [], "score": None}
        ],
        "sanitized_digest": None,
        "evaluated_at_ms": 1000,
    }


@pytest.mark.parametrize("task", ["", " ", " task ", 0, "bad\nline", "a" * 257])
def test_a_record_needs_an_exact_optional_task(task: object) -> None:
    with pytest.raises(GuardrailRecordError, match="exact task identifier"):
        parse_guardrail_task(task)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"input": "unrequested text"}, "invalid guardrail verdict record"),
        ({"schema": "future"}, "requires a guardrail check"),
        ({"sanitized_digest": digest(b"edited")}, "requires a guardrail check"),
        ({"input_digest": "invalid"}, "invalid guardrail verdict digest"),
        ({"outcome": "unexpected"}, "invalid guardrail verdict outcome"),
        ({"evaluated_at_ms": True}, "invalid guardrail evaluation time"),
        ({"checks": []}, "invalid guardrail checks"),
        ({"outcome": "error"}, "checks? outcomes disagree"),
        ({"outcome": "fail"}, "checks? outcomes disagree"),
    ],
)
def test_the_record_refuses_invalid_verdict_metadata(
    change: dict[str, object], reason: str
) -> None:
    with pytest.raises(GuardrailRecordError, match=reason):
        parse_guardrail_verdict({**_record(), **change})


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"unknown": True}, "invalid guardrail check record"),
        ({"kind": "llm_judge"}, "invalid recorded guardrail check kind"),
        ({"action": "ignore"}, "invalid recorded guardrail action"),
        ({"score": 0.7}, "invalid recorded guardrail check outcome"),
        ({"findings": "text"}, "invalid guardrail findings"),
        ({"findings": [None]}, "invalid guardrail finding"),
        ({"findings": [{"entity": "email", "start": 0, "end": 1}]}, "invalid guardrail finding"),
        ({"findings": [{"entity": "keyword", "start": 1, "end": 1}]}, "invalid guardrail finding"),
        ({"outcome": "fail"}, "findings disagree"),
        (
            {"outcome": "error", "findings": [{"entity": "keyword", "start": 0, "end": 1}]},
            "incomplete guardrail check cannot carry findings",
        ),
    ],
)
def test_the_record_refuses_invalid_check_metadata(change: dict[str, object], reason: str) -> None:
    payload = _record()
    payload["checks"][0].update(change)
    with pytest.raises(GuardrailRecordError, match=reason):
        parse_guardrail_verdict(payload)


def test_incomplete_checks_can_produce_fail_closed_and_fail_open_records() -> None:
    closed = _record()
    closed["checks"][0]["outcome"] = "error"
    closed["outcome"] = "error"
    opened = {**closed, "outcome": "pass"}
    assert parse_guardrail_verdict(closed) == closed
    assert parse_guardrail_verdict(opened) == opened


def test_record_byte_budget_applies_even_when_each_check_is_valid() -> None:
    payload = _record()
    check = payload["checks"][0]
    check["action"] = "flag"
    check["findings"] = [{"entity": "keyword", "start": i, "end": i + 1} for i in range(4096)]
    assert parse_guardrail_verdict(payload) == payload
    payload["checks"].append(deepcopy(check))
    with pytest.raises(GuardrailRecordError, match="record limit"):
        parse_guardrail_verdict(payload)


def test_an_unreadable_latest_verdict_clears_the_older_guardrail_summary(tmp_path: Path) -> None:
    with EventStore(tmp_path / "hub.db") as store:
        parsed = parse_guardrail_verdict(_record())
        store.append(EventKind.GUARDRAIL_VERDICT, {"task_id": "push/send", "verdict": parsed})
        store.append(EventKind.GUARDRAIL_VERDICT, {"task_id": "push/other", "verdict": parsed})
        assert latest_guardrails(store, set()) == {}
        assert set(latest_guardrails(store, {"push/send"})) == {"push/send"}
        store.append(EventKind.GUARDRAIL_VERDICT, {"task_id": "push/send"})
        assert latest_guardrails(store, {"push/send"}) == {}
        store.append(EventKind.GUARDRAIL_VERDICT, {"task_id": "push/send", "verdict": {}})
        assert latest_guardrails(store, {"push/send"}) == {}


@pytest.mark.parametrize(
    "requires",
    [{"guardrail": "fail"}, {"guardrail": "pass", "guardrail_policy": "undigested"}],
)
def test_workflow_checks_the_grant_predicate_shape_at_compile_time(
    requires: dict[str, str],
) -> None:
    with pytest.raises(WorkflowError, match="guardrail"):
        parse_workflow({"name": "push", "steps": [{"id": "send", "requires": requires}]})
