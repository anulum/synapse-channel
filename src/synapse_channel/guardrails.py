# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — deterministic guardrail verdicts and sanitization
"""Public, local evaluation and sanitization of an explicitly supplied policy."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

from synapse_channel.guardrail_pii import pii_findings
from synapse_channel.guardrail_policy import (
    PII_ENTITIES,
    Action,
    Check,
    KeywordRule,
    PiiRule,
    Policy,
    RegexRule,
    SecretRule,
    UrlRule,
    read_policy,
)
from synapse_channel.guardrail_regex import regex_spans
from synapse_channel.guardrail_rules import keyword_findings, secret_findings, url_findings
from synapse_channel.guardrail_scan import Span, scan_views
from synapse_channel.guardrail_text import (
    MAX_FINDINGS,
    CheckError,
    Finding,
    GuardrailError,
    digest,
    utf8,
)

__all__ = ["Policy", "Sanitized", "Verdict", "evaluate", "read_policy", "sanitize"]

VERDICT_SCHEMA = "synapse.guardrail-verdict.v1"
Outcome = Literal["pass", "fail", "error"]
_PLACEHOLDER_TYPES = sorted(PII_ENTITIES | {"keyword", "regex", "secret", "url"})
_PLACEHOLDER = re.compile(r"\[REDACTED_(?:" + "|".join(_PLACEHOLDER_TYPES).upper() + r")\]")


@dataclass(frozen=True)
class CheckVerdict:
    """One rule's findings and, when applicable, a fixed failure reason."""

    id: str
    kind: str
    action: Action
    outcome: Outcome
    findings: tuple[Finding, ...] = ()
    error: str | None = None

    def to_payload(self) -> dict[str, object]:
        """Build the public check record without the matched content."""
        payload: dict[str, object] = {
            "id": self.id,
            "kind": self.kind,
            "action": self.action.value,
            "outcome": self.outcome,
            "findings": [finding.to_payload() for finding in self.findings],
            "score": None,
        }
        if self.error is not None:
            payload["error"] = self.error
        return payload


@dataclass(frozen=True)
class Verdict:
    """A decision bound to exact inputs with no retained text."""

    policy_digest: str
    input_digest: str
    normalized_digest: str
    outcome: Outcome
    checks: tuple[CheckVerdict, ...]
    sanitized_digest: str | None
    evaluated_at_ms: int

    def to_payload(self) -> dict[str, object]:
        """Build the version-one JSON verdict, free of raw or matched input."""
        return {
            "schema": VERDICT_SCHEMA,
            "policy_digest": self.policy_digest,
            "input_digest": self.input_digest,
            "normalized_digest": self.normalized_digest,
            "outcome": self.outcome,
            "checks": [item.to_payload() for item in self.checks],
            "sanitized_digest": self.sanitized_digest,
            "evaluated_at_ms": self.evaluated_at_ms,
        }


@dataclass(frozen=True)
class Sanitized:
    """Sanitized text, or no text on an incomplete sanitization."""

    text: str | None
    verdict: Verdict


def _local_findings(
    check: KeywordRule | UrlRule | SecretRule | PiiRule, text: str
) -> Iterator[Finding]:
    if isinstance(check, KeywordRule):
        yield from keyword_findings(text, check.terms)
    elif isinstance(check, UrlRule):
        yield from url_findings(text, check)
    elif isinstance(check, SecretRule):
        yield from secret_findings(text, check.strictness)
    else:
        yield from pii_findings(text, check.entities)


def _findings(check: Check, text: str, markers: tuple[Span, ...]) -> Iterator[Finding]:
    preserve = check.action == Action.SANITIZE
    if isinstance(check, RegexRule):
        for start, end in regex_spans(check.pattern, text, markers, preserve_markers=preserve):
            yield Finding(start, end, "regex")
        return
    for view in scan_views(text, markers, preserve_markers=preserve):
        for finding in _local_findings(check, view.text):
            span = view.source_span(finding.start, finding.end)
            if span is not None:
                yield Finding(*span, finding.entity)


def _marker_spans(text: str) -> tuple[Span, ...]:
    return tuple(match.span() for match in _PLACEHOLDER.finditer(text))


def _decide(check: Check, text: str, markers: tuple[Span, ...]) -> CheckVerdict:
    findings: set[Finding] = set()
    try:
        for finding in _findings(check, text, markers):
            findings.add(finding)
            if len(findings) > MAX_FINDINGS:
                raise CheckError("finding limit exceeded")
    except CheckError as error:
        return CheckVerdict(check.id, check.kind, check.action, "error", error=str(error))
    outcome: Outcome = "fail" if findings and check.action == Action.FAIL else "pass"
    return CheckVerdict(check.id, check.kind, check.action, outcome, tuple(sorted(findings)))


def _prepare(policy: Policy, text: str, at: int) -> tuple[bytes, str]:
    if type(at) is not int or at < 0:
        raise GuardrailError("evaluated_at_ms must be a nonnegative integer")
    original = utf8(text)
    if len(original) > policy.normalization.max_bytes:
        raise GuardrailError("input exceeds max_bytes")
    return original, policy.normalization.apply(text)


def _outcome(checks: tuple[CheckVerdict, ...], *, fail_closed: bool) -> Outcome:
    if fail_closed and any(
        check.action == Action.FAIL and check.outcome == "error" for check in checks
    ):
        return "error"
    return "fail" if any(check.outcome == "fail" for check in checks) else "pass"


def evaluate(policy: Policy, text: str, *, evaluated_at_ms: int = 0) -> Verdict:
    """Evaluate a policy without reading files, making network calls or retaining text."""
    original, normalized = _prepare(policy, text, evaluated_at_ms)
    markers = _marker_spans(normalized)
    checks = tuple(_decide(check, normalized, markers) for check in policy.checks)
    return Verdict(
        policy.digest,
        digest(original),
        digest(utf8(normalized)),
        _outcome(checks, fail_closed=policy.on_error == "fail_closed"),
        checks,
        None,
        evaluated_at_ms,
    )


def _replace(text: str, checks: tuple[CheckVerdict, ...]) -> str:
    spans = sorted(
        (finding for check in checks for finding in check.findings),
        key=lambda finding: (finding.start, -finding.end, finding.entity),
    )
    merged: list[Finding] = []
    for span in spans:
        if merged and span.start < merged[-1].end:
            previous = merged[-1]
            merged[-1] = Finding(previous.start, max(previous.end, span.end), previous.entity)
        else:
            merged.append(span)
    chunks: list[str] = []
    start = 0
    for span in merged:
        chunks.extend((text[start : span.start], f"[REDACTED_{span.entity.upper()}]"))
        start = span.end
    return "".join((*chunks, text[start:]))


def _sanitized_text(
    policy: Policy, rules: tuple[Check, ...], normalized: str, checks: tuple[CheckVerdict, ...]
) -> str | None:
    if any(check.outcome == "error" for check in checks):
        return None
    rewritten = _replace(normalized, checks)
    if len(utf8(rewritten)) > policy.normalization.max_bytes:
        return None
    if rewritten != normalized:
        markers = _marker_spans(rewritten)
        for rule in rules:
            checked = _decide(rule, rewritten, markers)
            if checked.outcome == "error" or checked.findings:
                return None
    return rewritten


def sanitize(policy: Policy, text: str, *, evaluated_at_ms: int = 0) -> Sanitized:
    """Apply only sanitizing checks and withhold text when checking is incomplete."""
    original, normalized = _prepare(policy, text, evaluated_at_ms)
    rules = tuple(rule for rule in policy.checks if rule.action == Action.SANITIZE)
    markers = _marker_spans(normalized)
    checks = tuple(_decide(rule, normalized, markers) for rule in rules)
    rewritten = _sanitized_text(policy, rules, normalized, checks)
    return Sanitized(
        rewritten,
        Verdict(
            policy.digest,
            digest(original),
            digest(utf8(normalized)),
            "error" if rewritten is None else "pass",
            checks,
            None if rewritten is None else digest(utf8(rewritten)),
            evaluated_at_ms,
        ),
    )
