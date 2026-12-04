# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — private durable guardrail verdict records
"""Validate the closed guardrail verdict contract accepted by the journal."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore

GUARDRAIL_VERDICT_SCHEMA = "synapse.guardrail-verdict.v1"
MAX_RECORD_BYTES = 262_144
_OUTCOMES = frozenset({"pass", "fail", "error"})
_ACTIONS = frozenset({"fail", "sanitize", "flag"})
_ENTITIES = {
    "keywords": {"keyword"},
    "pii": {"email", "phone", "card", "iban", "ip"},
    "regex": {"regex"},
    "secrets": {"secret"},
    "url": {"url"},
}
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
_VERDICT_FIELDS = {
    "schema",
    "policy_digest",
    "input_digest",
    "normalized_digest",
    "outcome",
    "checks",
    "sanitized_digest",
    "evaluated_at_ms",
}
_CHECK_FIELDS = {"kind", "action", "outcome", "findings", "score"}
_MAX_SPAN = 1_048_576


class GuardrailRecordError(SynapseError, ValueError):
    """A verdict fails the durable guardrail record contract."""

    code = "guardrail_record"


def is_guardrail_digest(value: object) -> bool:
    """Return whether a value names exact SHA-256 digested bytes."""
    return isinstance(value, str) and _DIGEST.fullmatch(value) is not None


def parse_guardrail_task(value: object) -> str | None:
    """Validate an optional exact task reference."""
    if value is None:
        return None
    if (
        not isinstance(value, str)
        or not 1 <= len(value) <= 256
        or not value.isprintable()
        or value != value.strip()
    ):
        raise GuardrailRecordError("a guardrail record needs an exact task identifier")
    return value


def _findings(value: object, entities: set[str], *, empty_span: bool) -> list[dict[str, Any]]:
    if not isinstance(value, list) or len(value) > 4096:
        raise GuardrailRecordError("invalid guardrail findings")
    findings = []
    for item in value:
        if not isinstance(item, dict) or set(item) != {"entity", "start", "end"}:
            raise GuardrailRecordError("invalid guardrail finding")
        entity, start, end = item["entity"], item["start"], item["end"]
        if (
            not isinstance(entity, str)
            or entity not in entities
            or type(start) is not int
            or type(end) is not int
            or not 0 <= start <= end <= _MAX_SPAN
            or (not empty_span and start == end)
        ):
            raise GuardrailRecordError("invalid guardrail finding")
        findings.append({"entity": entity, "start": start, "end": end})
    return findings


def _check(value: object) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != _CHECK_FIELDS:
        raise GuardrailRecordError("invalid guardrail check record")
    kind, action, outcome = value["kind"], value["action"], value["outcome"]
    if not isinstance(kind, str) or kind not in _ENTITIES:
        raise GuardrailRecordError("invalid recorded guardrail check kind")
    if not isinstance(action, str) or action not in _ACTIONS:
        raise GuardrailRecordError("invalid recorded guardrail action")
    if not isinstance(outcome, str) or outcome not in _OUTCOMES or value["score"] is not None:
        raise GuardrailRecordError("invalid recorded guardrail check outcome")
    findings = _findings(value["findings"], _ENTITIES[kind], empty_span=kind == "regex")
    if outcome != "error" and (outcome == "fail") != (action == "fail" and bool(findings)):
        raise GuardrailRecordError("guardrail check findings disagree with its outcome")
    if outcome == "error" and findings:
        raise GuardrailRecordError("an incomplete guardrail check cannot carry findings")
    return {"kind": kind, "action": action, "outcome": outcome, "findings": findings, "score": None}


def _outcome_matches(outcome: str, checks: list[dict[str, Any]]) -> bool:
    # A fail-open policy can choose pass or fail after a fail-action error.
    failed = any(check["outcome"] == "fail" for check in checks)
    incomplete = any(check["action"] == "fail" and check["outcome"] == "error" for check in checks)
    if outcome == "error":
        return incomplete
    return (outcome == "fail") == failed


def parse_guardrail_verdict(value: object) -> dict[str, Any]:
    """Accept only content-free rule-check verdicts with bounded typed findings."""
    if not isinstance(value, dict) or set(value) != _VERDICT_FIELDS:
        raise GuardrailRecordError("invalid guardrail verdict record")
    if value["schema"] != GUARDRAIL_VERDICT_SCHEMA or value["sanitized_digest"] is not None:
        raise GuardrailRecordError("recording requires a guardrail check verdict")
    if not all(
        is_guardrail_digest(value[key])
        for key in ("policy_digest", "input_digest", "normalized_digest")
    ):
        raise GuardrailRecordError("invalid guardrail verdict digest")
    outcome, checked_at = value["outcome"], value["evaluated_at_ms"]
    if not isinstance(outcome, str) or outcome not in _OUTCOMES:
        raise GuardrailRecordError("invalid guardrail verdict outcome")
    if type(checked_at) is not int or not 0 <= checked_at <= 2**53 - 1:
        raise GuardrailRecordError("invalid guardrail evaluation time")
    checks = value["checks"]
    if not isinstance(checks, list) or not 1 <= len(checks) <= 32:
        raise GuardrailRecordError("invalid guardrail checks")
    parsed = [_check(check) for check in checks]
    if not _outcome_matches(outcome, parsed):
        raise GuardrailRecordError("guardrail check outcomes disagree with the verdict")
    verdict = {**value, "checks": parsed}
    if len(json.dumps(verdict, separators=(",", ":")).encode()) > MAX_RECORD_BYTES:
        raise GuardrailRecordError("guardrail verdict exceeds the record limit")
    return verdict


def guardrail_summary(value: object) -> dict[str, str] | None:
    """Project only the outcome and binding digests needed by workflow readers."""
    if not isinstance(value, Mapping):
        return None
    outcome = value.get("outcome")
    policy, source = value.get("policy_digest"), value.get("input_digest")
    if (
        not isinstance(outcome, str)
        or outcome not in _OUTCOMES
        or not is_guardrail_digest(policy)
        or not is_guardrail_digest(source)
    ):
        return None
    return {"outcome": outcome, "policy_digest": str(policy), "input_digest": str(source)}


def latest_guardrails(store: EventStore, task_ids: set[str]) -> dict[str, dict[str, str]]:
    """Read the latest durable verdict for each requested task."""
    summaries: dict[str, dict[str, str]] = {}
    if not task_ids:
        return summaries
    with store.stream_events(kinds=(EventKind.GUARDRAIL_VERDICT,)) as rows:
        for row in rows:
            task_id = row.payload.get("task_id")
            if not isinstance(task_id, str) or task_id not in task_ids:
                continue
            summary = guardrail_summary(row.payload.get("verdict"))
            if summary is None:
                summaries.pop(task_id, None)
            else:
                summaries[task_id] = summary
    return summaries
