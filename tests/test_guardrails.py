# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — deterministic guardrail checks
"""Verify rule decisions and redaction through the public advisory API."""

from __future__ import annotations

import asyncio
import hashlib
import json
import runpy
import sys
from collections.abc import Mapping
from io import StringIO
from multiprocessing import get_context
from multiprocessing.connection import Connection
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import synapse_channel.guardrail_regex as bounded_regex
import synapse_channel.guardrail_scan as guardrail_scan
from hang_guard import HANG_GUARD_SECONDS, read_until
from synapse_channel.guardrail_policy import Policy
from synapse_channel.guardrail_text import GuardrailError
from synapse_channel.guardrails import Sanitized, Verdict, evaluate, read_policy, sanitize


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


def decided(rules: Policy, text: str) -> Verdict:
    """Evaluate again while a busy host lets the two seconds of a regex end first."""
    return read_until(
        lambda: evaluate(rules, text),
        lambda verdict: all(row.error != "regex time limit exceeded" for row in verdict.checks),
    )


def cleaned(rules: Policy, text: str) -> Sanitized:
    """Sanitize again while a busy host lets a regex end without an answer."""
    return read_until(lambda: sanitize(rules, text), lambda result: result.text is not None)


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
    assert decided(rules, "TKT-１２３４５６").outcome == "fail"
    assert decided(rules, "TKT-00000").outcome == "pass"
    oversized_result = "TKT-123456 " * 4097
    verdict = decided(rules, oversized_result)
    assert verdict.outcome == "error"
    assert verdict.checks[0].error == "regex finding limit exceeded"
    assert decided(policy(check, on_error="fail_open"), oversized_result).outcome == "pass"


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
@settings(max_examples=40, database=None, deadline=None, derandomize=True)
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
    verdict = decided(rules, text)
    assert verdict.outcome == "pass"
    assert verdict.checks[0].findings


def _evaluate_in_daemon(sender: Connection, rules: Policy) -> None:
    with sender:
        decision = decided(rules, "sample")
        sender.send(decision.outcome)


def test_regex_kills_a_worker_over_its_budget(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Run the real process deadline and discard an incomplete detector result."""
    worker = tmp_path / "worker.py"
    worker.write_text(
        "import sys\nfrom time import sleep\nassert sys.flags.isolated\nsleep(5)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(bounded_regex, "_WORKER", worker)
    monkeypatch.setattr(bounded_regex, "_TIMEOUT_SECONDS", 0.2)
    rules = policy({"id": "slow", "kind": "regex", "pattern": "x", "action": "fail"})
    verdict = evaluate(rules, "x")
    assert verdict.outcome == "error"
    assert verdict.checks[0].error == "regex time limit exceeded"


@pytest.mark.parametrize(
    "worker_output",
    ["", "raise SystemExit(1)", "print('{}')", "print('[1]')", "print('[[0, 99]]')"],
)
def test_regex_reports_a_worker_that_exits_without_a_result(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, worker_output: str
) -> None:
    """Discard missing, malformed and out-of-range results from the worker."""
    worker = tmp_path / "worker.py"
    worker.write_text(worker_output, encoding="utf-8")
    monkeypatch.setattr(bounded_regex, "_WORKER", worker)
    rules = policy({"id": "silent", "kind": "regex", "pattern": "x", "action": "fail"})
    verdict = evaluate(rules, "x")
    assert verdict.outcome == "error"
    assert verdict.checks[0].error == "regex worker produced no complete result"
    assert not verdict.checks[0].findings


def test_regex_reports_a_runtime_that_cannot_start_a_worker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Fail closed when the interpreter is unavailable."""
    monkeypatch.setattr(bounded_regex, "sys", SimpleNamespace(executable=str(tmp_path / "absent")))
    rules = policy({"id": "worker", "kind": "regex", "pattern": "x", "action": "fail"})
    verdict = evaluate(rules, "x")
    assert verdict.outcome == "error"
    assert verdict.checks[0].error == "regex worker is unavailable"


def test_regex_supports_daemon_callers() -> None:
    """Evaluate through a real child process from an already daemonic caller."""
    context = get_context("spawn")
    rules = policy({"id": "needs-worker", "kind": "regex", "pattern": "sample", "action": "fail"})
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_evaluate_in_daemon, args=(sender, rules), daemon=True)
    with receiver, sender:
        process.start()
        sender.close()
        try:
            assert receiver.poll(HANG_GUARD_SECONDS)
            assert receiver.recv() == "fail"
        finally:
            process.join(timeout=HANG_GUARD_SECONDS)
            if process.is_alive():
                process.kill()
                process.join()
            process.close()


def test_regex_can_run_from_an_async_caller() -> None:
    """Support the synchronous evaluation API inside an active event loop."""
    rules = policy({"id": "worker", "kind": "regex", "pattern": "sample", "action": "fail"})

    async def check() -> None:
        assert decided(rules, "sample").outcome == "fail"

    asyncio.run(check())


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


@pytest.mark.parametrize("action", ["fail", "flag", "sanitize"])
def test_redaction_markers_do_not_interrupt_detection(action: str) -> None:
    """Retain the complete source coordinates when a finding crosses markers."""
    rules = policy(
        {"id": "term", "kind": "keywords", "terms": ["hello"], "action": action},
        {"id": "shape", "kind": "regex", "pattern": "hello", "action": action},
    )
    text = "say he[REDACTED_EMAIL][REDACTED_IP]llo now"
    verdict = decided(rules, text)
    assert verdict.outcome == ("fail" if action == "fail" else "pass")
    assert [[(item.start, item.end) for item in result.findings] for result in verdict.checks] == [
        [(4, len(text) - 4)],
        [(4, len(text) - 4)],
    ]
    if action == "sanitize":
        result = cleaned(rules, text)
        assert result.text == "say [REDACTED_KEYWORD] now"
        assert cleaned(rules, result.text).text == result.text


def test_sanitization_preserves_markers_only_when_they_contain_a_finding() -> None:
    """Keep a full enclosing match, while ignoring matches wholly inside a marker."""
    rules = policy(
        {"id": "record", "kind": "regex", "pattern": "<row>[^<]*</row>", "action": "sanitize"},
        {"id": "label", "kind": "regex", "pattern": "[A-Z]+", "action": "sanitize"},
    )
    text = "start <row>[REDACTED_EMAIL]</row> end"
    result = cleaned(rules, text)
    assert result.text == "start [REDACTED_REGEX] end"
    assert [(item.start, item.end) for item in result.verdict.checks[0].findings] == [
        (6, len(text) - 4)
    ]
    assert not result.verdict.checks[1].findings
    assert cleaned(rules, result.text).text == result.text


def test_regex_marker_filtering_preserves_the_finding_budget() -> None:
    """Count real source findings after filtering ignored spans."""
    rules = policy({"id": "field", "kind": "regex", "pattern": "[A-Z]", "action": "sanitize"})
    text = "[REDACTED_EMAIL] " * 401 + "Q"
    assert cleaned(rules, text).text == text[:-1] + "[REDACTED_REGEX]"
    zero_width = policy({"id": "boundary", "kind": "regex", "pattern": "(?=o)", "action": "flag"})
    verdict = decided(zero_width, "g[REDACTED_EMAIL]o")
    result = verdict.checks[0].findings
    assert len(result) == 1 and result[0].start == result[0].end == len("g[REDACTED_EMAIL]")


@pytest.mark.parametrize(
    ("limit", "expected"),
    [(3, [[0, 1], [0, 5], [5, 5]]), (1, None)],
)
def test_regex_worker_returns_sorted_bounded_source_spans(
    limit: int, expected: list[list[int]] | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run the worker entry point with its real JSON streams."""
    request = json.dumps(["ab|a|m|(?=$)", "a[m]b", [[1, 4]], True, limit])
    response = StringIO()
    monkeypatch.setattr(sys, "stdin", StringIO(request))
    monkeypatch.setattr(sys, "stdout", response)

    runpy.run_path(guardrail_scan.__file__, run_name="__main__")

    assert json.loads(response.getvalue()) == expected


def test_policy_rejects_nested_variable_regex_repeats_at_load() -> None:
    """Check the lint boundary without running a costly pattern."""
    with pytest.raises(GuardrailError, match="nested variable regex repeat"):
        policy({"id": "shape", "kind": "regex", "pattern": "(?:x{1,2})+", "action": "flag"})
    rules = policy({"id": "shape", "kind": "regex", "pattern": "(?:xy{2})+", "action": "flag"})
    assert evaluate(rules, "xyy").checks[0].findings


@pytest.mark.parametrize("opening", ['{"token": "', '"ENV_API_KEY" = "', "ENV_ACCESS_TOKEN="])
def test_contextual_values_in_json_and_environment_assignments(opening: str) -> None:
    """Remove only the synthetic value and retain the context and punctuation."""
    value = "B6aJ2nV7kY0cU4rX"
    rules = policy({"id": "secret", "kind": "secrets", "action": "sanitize"})
    assert sanitize(rules, opening + value + '"').text == opening + '[REDACTED_SECRET]"'


@pytest.mark.parametrize("kind", ["PRIVATE", "SECRET"])
def test_pgp_private_material_uses_the_complete_block_span(kind: str) -> None:
    """Treat the PGP armor around synthetic material as one finding."""
    start, end = (f"-----{edge} PGP {kind} KEY BLOCK-----" for edge in ("BEGIN", "END"))
    rules = policy({"id": "secret", "kind": "secrets", "action": "sanitize"})
    assert sanitize(rules, f"before {start}\nfixture\n{end} after").text == (
        "before [REDACTED_SECRET] after"
    )


@pytest.mark.parametrize(
    ("before", "address", "after"),
    [
        ("http://", "192.0.2.9", ":8080/a"),
        ("peer:", "192.0.2.9", "."),
        ("[", "::ffff:192.0.2.9", "]:443"),
        ("peer=", "2001:db8::1", ";"),
    ],
)
def test_ip_sanitization_keeps_prefixes_and_ports(before: str, address: str, after: str) -> None:
    """Redact the address itself, retaining neighboring syntax."""
    rules = policy({"id": "ip", "kind": "pii", "entities": ["ip"], "action": "sanitize"})
    result = sanitize(rules, before + address + after)
    assert result.text == before + "[REDACTED_IP]" + after
    (finding,) = result.verdict.checks[0].findings
    assert (finding.start, finding.end) == (len(before), len(before) + len(address))
    assert evaluate(rules, "999.0.2.9").checks[0].findings == ()


def test_phone_sanitization_includes_the_international_prefix() -> None:
    """Keep no partial international prefix in redacted text."""
    rules = policy({"id": "phone", "kind": "pii", "entities": ["phone"], "action": "sanitize"})
    assert sanitize(rules, "sample +1-202-555-0147").text == "sample [REDACTED_PHONE]"


@pytest.mark.parametrize("mark", ["\u034f", "\ufe0f", "\U000e0100"])
def test_zero_width_normalization_strips_selected_ignorable_marks(mark: str) -> None:
    """Cover three non-format ignorables with the same opt-out as format characters."""
    check = {"id": "word", "kind": "keywords", "terms": ["hello"], "action": "fail"}
    word = "hello"
    text = word[:3] + mark + word[3:]
    assert evaluate(policy(check), text).outcome == "fail"
    keep = policy(check, normalize={"strip_zero_width": False})
    assert evaluate(keep, text).outcome == "pass"
