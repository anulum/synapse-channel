# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — deterministic guardrail checks
"""Verify rule decisions and redaction through the public advisory API."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from multiprocessing import get_context
from multiprocessing.connection import Connection
from time import sleep

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import synapse_channel.guardrail_regex as bounded_regex
from synapse_channel.guardrail_policy import Policy
from synapse_channel.guardrail_text import GuardrailError
from synapse_channel.guardrails import evaluate, read_policy, sanitize


def policy(*checks: Mapping[str, object], **overrides: object) -> Policy:
    """Build an original fixture with the same versioned parser as the CLI."""
    return read_policy(
        json.dumps(
            {
                "schema": "synapse.guardrail-policy.v1",
                "name": "example",
                "normalize": {"unicode": "NFKC", "strip_zero_width": True, "max_bytes": 1048576},
                "checks": checks,
                **overrides,
            }
        )
    )


def test_keyword_check_reports_normalized_offsets_only() -> None:
    """Detect a word after normalization and keep the input out of the verdict."""
    rules = policy({"id": "terms", "kind": "keywords", "terms": ["strasse"], "action": "fail"})
    verdict = evaluate(rules, "prefix Ｓtra\u200bße\r\nsuffix")
    assert verdict.outcome == "fail"
    assert [item.to_payload() for item in verdict.checks[0].findings] == [
        {"entity": "keyword", "start": 7, "end": 13},
    ]
    assert "Straße" not in json.dumps(verdict.to_payload(), ensure_ascii=False)


def test_sanitize_is_idempotent() -> None:
    """A typed replacement removes the original span and survives a second pass."""
    rules = policy({"id": "contact", "kind": "pii", "entities": ["email"], "action": "sanitize"})
    original = "Contact qa@example.org"
    assert evaluate(rules, original).outcome == "pass"
    first = sanitize(rules, original)
    assert first.text == "Contact [REDACTED_EMAIL]"
    assert sanitize(rules, first.text).text == first.text
    assert evaluate(rules, first.text).checks[0].findings == ()


@pytest.mark.parametrize(
    "change",
    [
        {"schema": "other"},
        {"unexpected": True},
        {"name": "spaces invalid"},
        {"normalize": {"unicode": "bad"}},
        {"normalize": {"strip_zero_width": 1}},
        {"normalize": {"max_bytes": True}},
        {"normalize": {"max_bytes": 1_048_577}},
        {"normalize": {"extra": 1}},
        {"on_error": ["fail_closed"]},
        {"checks": {}},
        {"checks": []},
        {"checks": [{"id": "x", "kind": "llm_judge", "action": "fail", "threshold": 1.01}]},
        {"checks": [{}]},
    ],
)
def test_policy_refuses_unknown_or_invalid_document_options(change: dict[str, object]) -> None:
    """Reject malformed documents before running any check."""
    with pytest.raises(GuardrailError):
        policy({"id": "base", "kind": "keywords", "terms": ["x"], "action": "flag"}, **change)


@pytest.mark.parametrize(
    "check",
    [
        {"id": "x", "kind": "keywords", "terms": [], "action": "flag"},
        {"id": "x", "kind": "keywords", "terms": ["\u200b"], "action": "flag"},
        {"id": "x", "kind": "keywords", "terms": ["x"], "entities": ["email"], "action": "flag"},
        {"id": "x", "kind": "keywords", "terms": ["x"], "action": "mute"},
        {"id": "x", "kind": "keywords", "terms": [5], "action": "flag"},
        {"id": "x", "kind": "keywords", "terms": ["x" * 254], "action": "flag"},
        {"id": "x", "kind": "url", "schemes": ["1"], "hosts": [], "action": "flag"},
        {"id": "x", "kind": "url", "schemes": ["https"], "hosts": ["a..b"], "action": "flag"},
        {
            "id": "x",
            "kind": "url",
            "schemes": ["https"],
            "hosts": [],
            "userinfo": "maybe",
            "action": "flag",
        },
        {"id": "x", "kind": "secrets", "strictness": "best", "action": "flag"},
        {"id": "x", "kind": "pii", "entities": ["national-id"], "action": "flag"},
        {"id": "x", "kind": "regex", "pattern": "[", "action": "fail"},
        {"id": "x", "kind": "regex", "pattern": "", "action": "fail"},
        {"id": "x", "kind": "regex", "pattern": "(?:x+)+", "action": "fail"},
        {"id": "x", "kind": "regex", "pattern": "(?<=x)", "action": "sanitize"},
        {"id": "x", "kind": "regex", "pattern": "x" * 513, "action": "flag"},
    ],
)
def test_policy_refuses_invalid_check_options(check: dict[str, object]) -> None:
    """Keep check options within the schema and reject unsafe regex shapes."""
    with pytest.raises(GuardrailError):
        policy(check)


def test_policy_digest_is_canonical_and_ids_are_unique() -> None:
    """Formatting and key order cannot change the declared policy identity."""
    check = {"id": "x", "kind": "keywords", "terms": ["word"], "action": "flag"}
    payload = {"schema": "synapse.guardrail-policy.v1", "name": "same", "checks": [check]}
    original = read_policy(json.dumps(payload, indent=2))
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    assert original.digest == "sha256:" + hashlib.sha256(canonical).hexdigest()
    assert read_policy(canonical).digest == original.digest
    with pytest.raises(GuardrailError, match="duplicate check ID"):
        policy(check, check)
    with pytest.raises(GuardrailError, match="invalid policy JSON"):
        read_policy('{"name":"first","name":"second"}')
    with pytest.raises(GuardrailError, match="byte limit"):
        read_policy(b" " * 65_537)


def test_input_bounds_apply_before_and_after_normalization() -> None:
    """Refuse oversized input and normalization expansion without echoing it."""
    rules = policy(
        {"id": "x", "kind": "keywords", "terms": ["abc"], "action": "fail"},
        normalize={"max_bytes": 4},
    )
    with pytest.raises(GuardrailError, match="input exceeds"):
        evaluate(rules, "12345")
    with pytest.raises(GuardrailError, match="normalized input"):
        evaluate(rules, "\ufdfa")
    with pytest.raises(GuardrailError, match="Unicode scalar"):
        evaluate(rules, "\ud800")
    with pytest.raises(GuardrailError, match="nonnegative integer"):
        evaluate(rules, "abc", evaluated_at_ms=-1)


def test_whole_words_rules_and_default_error_mode() -> None:
    """Distinguish a flag and a substring from a failing whole-word match."""
    rules = policy(
        {"id": "named", "kind": "keywords", "terms": ["blue"], "action": "flag"},
        {"id": "blocked", "kind": "keywords", "terms": ["red"], "action": "fail"},
        normalize={"unicode": "none", "strip_zero_width": False},
    )
    first = evaluate(rules, "blue redder")
    assert first.outcome == "pass"
    assert first.checks[0].findings and not first.checks[1].findings
    assert evaluate(rules, "Blue RED").outcome == "fail"


@pytest.mark.parametrize(
    ("text", "outcome"),
    [
        ("https://bücher.example/docs", "pass"),
        ("https://sub.xn--bcher-kva.example/", "pass"),
        ("https://bücher.example./", "pass"),
        ("https://bücher.example.invalid/", "fail"),
        ("http://bücher.example/", "fail"),
        ("https://qa@bücher.example/", "fail"),
        ("https://bücher.example:99999/", "fail"),
        ("//bücher.example/", "fail"),
        ("https://example.invalid/", "fail"),
    ],
)
def test_urls_use_canonical_host_boundaries(text: str, outcome: str) -> None:
    """Verify scheme, IDNA host, subdomain and userinfo checks."""
    rules = policy(
        {
            "id": "links",
            "kind": "url",
            "schemes": ["https"],
            "hosts": ["bücher.example"],
            "subdomains": True,
            "userinfo": "deny",
            "action": "fail",
        }
    )
    verdict = evaluate(rules, text)
    assert verdict.outcome == outcome
    assert text not in json.dumps(verdict.to_payload(), ensure_ascii=False)


def test_url_ip_allowlist_does_not_grant_dns_subdomains() -> None:
    """A literal IP allowlist entry grants that exact address."""
    rules = policy(
        {
            "id": "links",
            "kind": "url",
            "schemes": ["https"],
            "hosts": ["192.0.2.1"],
            "subdomains": True,
            "userinfo": "allow",
            "action": "fail",
        }
    )
    assert evaluate(rules, "https://qa@192.0.2.1/").outcome == "pass"
    assert evaluate(rules, "https://node.192.0.2.1/").outcome == "fail"


@pytest.mark.parametrize(
    ("entity", "accepted", "refused"),
    [
        ("email", "qa@bücher.example", "qa..test@example.org"),
        ("phone", "+1 (202) 555-0100", "123456"),
        ("card", "4111 1111 1111 1111", "4111 1111 1111 1112"),
        ("iban", "DE89 3704 0044 0532 0130 00", "DE89 3704 0044 0532 0130 01"),
        ("ip", "2001:db8::1", "2001:rrr::1"),
        ("ip", "192.0.2.7", "300.0.2.7"),
    ],
)
def test_pii_entities_validate_spans(entity: str, accepted: str, refused: str) -> None:
    """Check typed normalised spans and reject near matches."""
    rules = policy({"id": "pii", "kind": "pii", "entities": [entity], "action": "fail"})
    assert evaluate(rules, "label " + refused).outcome == "pass"
    verdict = evaluate(rules, "label " + accepted)
    assert verdict.outcome == "fail"
    assert [finding.to_payload() for finding in verdict.checks[0].findings] == [
        {"entity": entity, "start": 6, "end": 6 + len(accepted)},
    ]


def test_secret_shapes_and_contextual_entropy_do_not_leak() -> None:
    """Detect synthetic token shapes and distinguish low-entropy values."""
    rules = policy({"id": "tokens", "kind": "secrets", "action": "fail"})
    boundaries = tuple(f"-----{kind} PRIVATE KEY-----" for kind in ("BEGIN", "END"))
    samples = (
        "ghp_" + "Ab1" * 12,
        "AKIA" + "AB" * 8,
        "xoxb-" + "Aq03" * 5,
        "npm_" + "Ab1" * 12,
        "AIza" + "Ab1" * 11 + "ab",
        "eyJdemo.aGVsbG8.testSignature",
        "token=" + "X4bM0tQa7kS2ePvU",
        f"{boundaries[0]}\nfixture\n{boundaries[1]}",
        f"{boundaries[0]}\nunfinished",
    )
    for sample in samples:
        verdict = evaluate(rules, sample)
        assert verdict.outcome == "fail"
        assert "fixture" not in json.dumps(verdict.to_payload())
        assert sample not in json.dumps(verdict.to_payload())
    assert evaluate(rules, "token=xxxxxxxxxxxxxxxxxxx and a normal message").outcome == "pass"


def test_regex_budget_and_fail_open_outcome() -> None:
    """A bounded worker rejects an incomplete result and honors the error policy."""
    check = {"id": "ticket", "kind": "regex", "pattern": "TKT-[0-9]{6}", "action": "fail"}
    rules = policy(check)
    assert evaluate(rules, "TKT-１２３４５６").outcome == "fail"
    assert evaluate(rules, "TKT-00000").outcome == "pass"
    oversized_result = "TKT-123456 " * 4097
    verdict = evaluate(rules, oversized_result)
    assert verdict.outcome == "error"
    assert verdict.checks[0].error == "regex finding limit exceeded"
    assert evaluate(policy(check, on_error="fail_open"), oversized_result).outcome == "pass"


def test_sanitize_runs_only_sanitizing_rules_and_merges_overlaps() -> None:
    """Preserve unrelated text and remove the entire union of overlapping matches."""
    rules = policy(
        {"id": "keywords", "kind": "keywords", "terms": ["contact q"], "action": "sanitize"},
        {"id": "email", "kind": "pii", "entities": ["email"], "action": "sanitize"},
        {"id": "flag", "kind": "keywords", "terms": ["keep"], "action": "fail"},
    )
    result = sanitize(rules, "contact q@example.org and keep")
    assert result.text == "[REDACTED_KEYWORD] and keep"
    assert result.verdict.sanitized_digest is not None
    assert {row.id for row in result.verdict.checks} == {"keywords", "email"}
    assert evaluate(rules, result.text).outcome == "fail"


def test_sanitization_withholds_output_if_placeholder_exceeds_limit() -> None:
    """Enforce the same size budget on any output that can be checked again."""
    rules = policy(
        {"id": "words", "kind": "keywords", "terms": ["red"], "action": "sanitize"},
        normalize={"max_bytes": 4},
    )
    result = sanitize(rules, "red")
    assert result.text is None and result.verdict.outcome == "error"
    assert result.verdict.sanitized_digest is None


@given(st.binary(max_size=20))
@settings(max_examples=40, database=None, derandomize=True)
def test_sanitizing_checks_leave_bounded_spans_and_no_residual_findings(sample: bytes) -> None:
    """Check idempotence and span containment over synthetic combinations."""
    terms = ("hello", "qa@example.org", "a@b.example", "192.0.2.5")
    parts = [terms[index % len(terms)] for index in sample]
    rules = policy(
        {"id": "contact", "kind": "pii", "entities": ["email", "ip"], "action": "sanitize"}
    )
    text = " ".join(parts)
    initial = evaluate(rules, text)
    for finding in initial.checks[0].findings:
        assert 0 <= finding.start < finding.end <= len(text)
    cleaned = sanitize(rules, text)
    assert cleaned.text is not None
    assert sanitize(rules, cleaned.text).text == cleaned.text
    assert not evaluate(rules, cleaned.text).checks[0].findings


def test_local_policy_refuses_deferred_rule_kinds() -> None:
    """A backend rule cannot run in an offline rule policy."""
    with pytest.raises(GuardrailError, match="unknown local check kind"):
        policy({"id": "backend", "kind": "llm_judge", "action": "fail"})


@pytest.mark.parametrize(
    ("pattern", "text"),
    [
        ("red|blue", "red"),
        ("(?=red)red", "red"),
        ("(?>red)", "red"),
        ("(r)?(?(1)ed|blue)", "blue"),
        ("(r)?(?(1)ed)", "red"),
    ],
)
def test_valid_regex_group_shapes_can_run(pattern: str, text: str) -> None:
    """Recognize bounded group forms without discarding the operator's regex semantics."""
    rules = policy({"id": "shape", "kind": "regex", "pattern": pattern, "action": "flag"})
    verdict = evaluate(rules, text)
    assert verdict.outcome == "pass"
    assert verdict.checks[0].findings


def _slow_regex_worker(
    sender: Connection, _pattern: str, _regions: tuple[tuple[int, str], ...]
) -> None:
    with sender:
        sleep(10)


def _silent_regex_worker(
    sender: Connection, _pattern: str, _regions: tuple[tuple[int, str], ...]
) -> None:
    sender.close()


def _evaluate_in_daemon(sender: Connection, rules: Policy) -> None:
    with sender:
        decision = evaluate(rules, "sample")
        sender.send(decision.checks[0].error)


def test_regex_kills_a_worker_over_its_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the real process deadline and discard an incomplete detector result."""
    monkeypatch.setattr(bounded_regex, "_worker", _slow_regex_worker)
    monkeypatch.setattr(bounded_regex, "_TIMEOUT_SECONDS", 0.02)
    rules = policy({"id": "slow", "kind": "regex", "pattern": "x", "action": "fail"})
    verdict = evaluate(rules, "x")
    assert verdict.outcome == "error"
    assert verdict.checks[0].error == "regex time limit exceeded"


def test_regex_reports_a_worker_that_exits_without_a_result(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retain the fail-closed verdict when a worker closes its side of the pipe."""
    monkeypatch.setattr(bounded_regex, "_worker", _silent_regex_worker)
    rules = policy({"id": "silent", "kind": "regex", "pattern": "x", "action": "fail"})
    verdict = evaluate(rules, "x")
    assert verdict.outcome == "error"
    assert verdict.checks[0].error == "regex worker produced no complete result"


def test_regex_reports_a_runtime_that_cannot_start_a_worker() -> None:
    """Detect the operating constraint against a real daemonic process."""
    context = get_context("spawn")
    rules = policy({"id": "needs-worker", "kind": "regex", "pattern": "sample", "action": "fail"})
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_evaluate_in_daemon, args=(sender, rules), daemon=True)
    with receiver, sender:
        process.start()
        sender.close()
        try:
            assert receiver.poll(10)
            assert receiver.recv() == "regex worker is unavailable"
        finally:
            process.join(timeout=2)
            if process.is_alive():
                process.kill()
                process.join()
            process.close()


@pytest.mark.parametrize(
    ("entity", "text"),
    [
        ("email", "qa@bad_label.example"),
        ("card", "0000 0000 0000 0000"),
        ("iban", "ZZ89 3704 0044 0532 0130 00"),
        ("ip", "deadbeef"),
    ],
)
def test_pii_skips_ids_without_a_valid_shape(entity: str, text: str) -> None:
    """Exclude invalid domains, repeated digits, unknown countries and plain hex words."""
    rules = policy({"id": "entities", "kind": "pii", "entities": [entity], "action": "fail"})
    assert evaluate(rules, text).outcome == "pass"


def test_iban_accepts_countries_with_complete_four_character_print_blocks() -> None:
    """Accept a length-16 Belgian sample and refuse a truncated variant."""
    rules = policy({"id": "iban", "kind": "pii", "entities": ["iban"], "action": "fail"})
    assert evaluate(rules, "BE68 5390 0754 7034").outcome == "fail"
    assert evaluate(rules, "BE68 5390 0754").outcome == "pass"


def test_host_matching_requires_unambiguous_idna() -> None:
    """Refuse ambiguous host aliases and malformed URL syntax."""
    rules = policy(
        {
            "id": "links",
            "kind": "url",
            "schemes": ["https"],
            "hosts": ["fass.example"],
            "action": "fail",
        }
    )
    assert evaluate(rules, "https://faß.example/").outcome == "fail"
    assert evaluate(rules, "https://fass.example/a\\b").outcome == "fail"
    with pytest.raises(GuardrailError, match="host"):
        policy(
            {
                "id": "links",
                "kind": "url",
                "schemes": ["https"],
                "hosts": ["xn--bad-.example"],
                "action": "fail",
            }
        )


def test_partial_private_key_marker_is_only_a_finding_on_open() -> None:
    """A lone end marker does not claim a private key span."""
    rules = policy({"id": "key", "kind": "secrets", "action": "fail"})
    assert evaluate(rules, "-----END PRIVATE KEY-----").outcome == "pass"


def test_sanitization_cannot_return_a_truncated_or_residual_finding() -> None:
    """Withhold output when an inspection is incomplete or replacement exposes a new match."""
    too_many = policy(
        {"id": "red", "kind": "keywords", "terms": ["red"], "action": "sanitize"},
    )
    limited = sanitize(too_many, "red " * 4097)
    assert limited.text is None
    assert limited.verdict.checks[0].to_payload()["error"] == "finding limit exceeded"

    residual = policy(
        {"id": "prefix", "kind": "regex", "pattern": "[A-Z]+", "action": "sanitize"},
        {"id": "red", "kind": "keywords", "terms": ["red"], "action": "sanitize"},
    )
    assert sanitize(residual, "AXred").verdict.outcome == "error"


def test_secret_strictness_changes_context_and_entropy_gates() -> None:
    """Apply the selected context and length floor to plausible values."""
    sample = "X4bM0tQa7kS2ePvUX4bM0tQa7kS2ePvU"

    def rule(level: str) -> Policy:
        return policy(
            {
                "id": "tokens",
                "kind": "secrets",
                "strictness": level,
                "action": "fail",
            }
        )

    assert evaluate(rule("strict"), f"password={sample}").outcome == "fail"
    assert evaluate(rule("balanced"), f"password={sample}").outcome == "pass"
    assert evaluate(rule("balanced"), f"key={sample}").outcome == "fail"
    assert evaluate(rule("relaxed"), f"key={sample}").outcome == "pass"
    assert evaluate(rule("relaxed"), f"token={sample}").outcome == "fail"
