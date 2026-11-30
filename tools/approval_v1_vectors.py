# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — cross-language golden vectors for synapse.approval.v1 and policy-generation.v1
"""Generate and verify ``tests/fixtures/waist/approval_v1_vectors.json``.

All Ed25519 vectors are deterministic from fixed seeds so Python, TypeScript,
and independent policy-plane verifiers share byte-identical inputs, restricted
RFC 8785 preimages, WebAuthn challenges, and signatures. Composite
``ed25519+ml-dsa-65/v1`` vectors are recorded when ML-DSA is available and
verified cryptographically by ``--check``.

Usage::

    PYTHONPATH=src python tools/approval_v1_vectors.py --check
    PYTHONPATH=src python tools/approval_v1_vectors.py --write
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from synapse_channel.core.approval_envelope import (
    APPROVAL_DOMAIN,
    DECISION_APPROVE,
    DECISION_REJECT,
    POLICY_GENERATION_DOMAIN,
    ApprovalEnvelopeError,
    ApprovalTrustBundle,
    ApprovalTrustKey,
    sign_approval,
    sign_policy_generation,
    subject_digest_bytes,
    verify_approval,
    verify_approval_set,
    verify_policy_generation,
    webauthn_approval_challenge,
)
from synapse_channel.core.signature_suite import (
    ML_DSA_AVAILABLE,
    SUITE_ED25519,
    SUITE_HYBRID,
    SuiteKey,
    TrustedKey,
    b64,
)

FIXTURE = (
    Path(__file__).resolve().parent.parent
    / "tests"
    / "fixtures"
    / "waist"
    / "approval_v1_vectors.json"
)

_ALICE_ED_SEED = bytes([0x41 + (i % 16) for i in range(32)])
_BOB_ED_SEED = bytes([0x51 + (i % 16) for i in range(32)])
_POLICY_ED_SEED = bytes([0x61 + (i % 16) for i in range(32)])
_HYBRID_ED_SEED = bytes([0x71 + (i % 16) for i in range(32)])
_HYBRID_ML_SEED = bytes([0x81 + (i % 16) for i in range(32)])

_RENDERED_PLAN = b'{"action":"release","target":"0.99.69"}'
_SUBJECT_DIGEST = subject_digest_bytes(_RENDERED_PLAN)
_RULE_SET_DIGEST = hashlib.sha256(b"synapse-policy-rules-gen-7").hexdigest()
_ISSUED_AT = 1_764_300_000_000
_EXPIRES_AT = 1_764_300_300_000
_NOW_MS = 1_764_300_050_000
_NONCE_ALICE = "0102030405060708090a0b0c0d0e0f10"
_NONCE_BOB = "1112131415161718191a1b1c1d1e1f20"
_NONCE_REJECT = "2122232425262728292a2b2c2d2e2f30"
_NONCE_EXTRA = "3132333435363738393a3b3c3d3e3f40"
_NONCE_HYBRID = "4142434445464748494a4b4c4d4e4f50"


def _key_entry(name: str, key: SuiteKey, subjects: list[str]) -> dict[str, Any]:
    return {
        "name": name,
        "key_id": key.key_id(),
        "suite": key.suite,
        "public_key_hex": key.public_bytes().hex(),
        "subjects": subjects,
    }


def _sign_fixture_approval(
    key: SuiteKey,
    subject: str,
    decision: str,
    nonce: str,
    extra_fields: Mapping[str, object] | None = None,
) -> dict[str, object]:
    return sign_approval(
        key,
        subject=subject,
        subject_digest=_SUBJECT_DIGEST,
        decision=decision,
        issued_at=_ISSUED_AT,
        expires_at=_EXPIRES_AT,
        nonce=nonce,
        extra_fields=extra_fields,
    )


def _invalid_approval_cases(
    alice_key: SuiteKey, valid_approve: dict[str, object]
) -> list[dict[str, Any]]:
    unsigned_json = json.dumps(
        {k: v for k, v in valid_approve.items() if k != "signature"},
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    wrong_domain_sig = b64(alice_key.sign(POLICY_GENERATION_DOMAIN, unsigned_json))
    return [
        {
            "name": "tampered_decision",
            "expected_reason": "invalid_signature",
            "document": {**valid_approve, "decision": DECISION_REJECT},
        },
        {
            "name": "wrong_subject_digest",
            "expected_reason": "subject_digest_mismatch",
            "document": {**valid_approve, "subject_digest": "0" * 64},
        },
        {
            "name": "non_canonical_unpadded_signature",
            "expected_reason": "invalid_signature",
            "document": {**valid_approve, "signature": str(valid_approve["signature"]).rstrip("=")},
        },
        {
            "name": "unknown_critical_extension",
            "expected_reason": "invalid_approval_envelope",
            "document": {
                **valid_approve,
                "critical": ["unrecognised_future_gate"],
                "unrecognised_future_gate": True,
            },
        },
        {
            "name": "wrong_signature_domain",
            "expected_reason": "invalid_signature",
            "document": {**valid_approve, "signature": wrong_domain_sig},
        },
    ]


def _webauthn_cases() -> list[dict[str, Any]]:
    return [
        {
            "name": name,
            "rendered_plan_utf8": _RENDERED_PLAN.decode("utf-8"),
            "subject_digest": _SUBJECT_DIGEST,
            "decision": decision,
            "nonce": nonce,
            "expires_at": _EXPIRES_AT,
            "challenge_hex": webauthn_approval_challenge(
                _SUBJECT_DIGEST, decision, nonce, _EXPIRES_AT
            ).hex(),
        }
        for name, decision, nonce in (
            ("approve_challenge", DECISION_APPROVE, _NONCE_ALICE),
            ("reject_challenge", DECISION_REJECT, _NONCE_REJECT),
        )
    ]


def _valid_approval_cases(
    alice_key: SuiteKey,
    bob_key: SuiteKey,
    valid_approve: dict[str, object],
    valid_bob: dict[str, object],
    keys: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = [
        {"name": "ed25519_approve_alice", "document": valid_approve},
        {"name": "ed25519_approve_bob", "document": valid_bob},
        {
            "name": "ed25519_reject_alice",
            "document": _sign_fixture_approval(
                alice_key, "OPS/alice", DECISION_REJECT, _NONCE_REJECT
            ),
        },
        {
            "name": "ed25519_approve_n_minus_1_optional_field",
            "document": _sign_fixture_approval(
                alice_key, "OPS/alice", DECISION_APPROVE, _NONCE_EXTRA, {"ticket_ref": "OPS-42"}
            ),
        },
    ]
    if ML_DSA_AVAILABLE:
        hybrid = SuiteKey(SUITE_HYBRID, _HYBRID_ED_SEED, _HYBRID_ML_SEED)
        keys.append(_key_entry("hybrid_approver", hybrid, ["OPS/carol"]))
        cases.append(
            {
                "name": "hybrid_approve_carol",
                "document": _sign_fixture_approval(
                    hybrid, "OPS/carol", DECISION_APPROVE, _NONCE_HYBRID
                ),
            }
        )
    return cases


def _build_fixture() -> dict[str, Any]:
    alice_key = SuiteKey(SUITE_ED25519, _ALICE_ED_SEED)
    bob_key = SuiteKey(SUITE_ED25519, _BOB_ED_SEED)
    policy_key = SuiteKey(SUITE_ED25519, _POLICY_ED_SEED)
    keys = [
        _key_entry("alice_ed25519", alice_key, ["OPS/alice", "OPS/alias-sharing-alice-key"]),
        _key_entry("bob_ed25519", bob_key, ["OPS/bob"]),
        _key_entry("policy_ed25519", policy_key, []),
    ]
    valid_approve = _sign_fixture_approval(alice_key, "OPS/alice", DECISION_APPROVE, _NONCE_ALICE)
    valid_bob = _sign_fixture_approval(bob_key, "OPS/bob", DECISION_APPROVE, _NONCE_BOB)
    same_key_alias = _sign_fixture_approval(
        alice_key,
        "OPS/alias-sharing-alice-key",
        DECISION_APPROVE,
        "5152535455565758595a5b5c5d5e5f60",
    )
    valid_approvals = _valid_approval_cases(alice_key, bob_key, valid_approve, valid_bob, keys)
    policy_valid = sign_policy_generation(
        policy_key, rule_generation=7, rule_set_digest=_RULE_SET_DIGEST, issued_at=_ISSUED_AT
    )
    return {
        "contract": "synapse.approval.v1",
        "domain": APPROVAL_DOMAIN,
        "policy_generation_domain": POLICY_GENERATION_DOMAIN,
        "now_ms": _NOW_MS,
        "rendered_plan_utf8": _RENDERED_PLAN.decode("utf-8"),
        "subject_digest": _SUBJECT_DIGEST,
        "keys": keys,
        "webauthn_challenges": _webauthn_cases(),
        "valid_approvals": valid_approvals,
        "invalid_approvals": _invalid_approval_cases(alice_key, valid_approve),
        "m_of_n_cases": {
            "two_distinct_keys_and_subjects_pass": [valid_approve, valid_bob],
            "two_names_one_key_counts_as_one": [valid_approve, same_key_alias],
        },
        "policy_generation": {
            "valid": policy_valid,
            "tampered_generation": {**policy_valid, "rule_generation": 8},
        },
    }


def _trust_from_fixture(
    data: Mapping[str, Any],
) -> tuple[ApprovalTrustBundle, dict[str, TrustedKey]]:
    approval_keys: dict[str, ApprovalTrustKey] = {}
    policy_keys: dict[str, TrustedKey] = {}
    for entry in data["keys"]:
        pub = bytes.fromhex(entry["public_key_hex"])
        key_id, suite = str(entry["key_id"]), str(entry["suite"])
        approval_keys[key_id] = ApprovalTrustKey(
            key_id=key_id, suite=suite, public_key=pub, subjects=frozenset(entry["subjects"])
        )
        policy_keys[key_id] = TrustedKey(suite=suite, public=pub)
    return ApprovalTrustBundle(keys=approval_keys), policy_keys


def _check_approvals(
    data: Mapping[str, Any], bundle: ApprovalTrustBundle, expected_digest: str, now_ms: int
) -> list[str]:
    errors: list[str] = []
    for case in data["valid_approvals"]:
        doc = case["document"]
        if doc["suite"] == SUITE_HYBRID and not ML_DSA_AVAILABLE:
            continue
        try:
            verify_approval(
                doc, expected_subject_digest=expected_digest, trust_bundle=bundle, now_ms=now_ms
            )
        except ApprovalEnvelopeError as exc:
            errors.append(f"valid case {case['name']} failed: {exc}")
    for case in data["invalid_approvals"]:
        try:
            verify_approval(
                case["document"],
                expected_subject_digest=expected_digest,
                trust_bundle=bundle,
                now_ms=now_ms,
            )
        except ApprovalEnvelopeError as exc:
            want = case["expected_reason"]
            if exc.reason != want:
                errors.append(f"invalid case {case['name']}: got {exc.reason!r}, want {want!r}")
        else:
            errors.append(f"invalid case {case['name']} unexpectedly passed")
    return errors


def _check_m_of_n_and_policy(
    data: Mapping[str, Any],
    bundle: ApprovalTrustBundle,
    policy_keys: Mapping[str, TrustedKey],
    expected_digest: str,
    now_ms: int,
) -> list[str]:
    errors: list[str] = []
    m_of_n = data["m_of_n_cases"]
    try:
        verified = verify_approval_set(
            m_of_n["two_distinct_keys_and_subjects_pass"],
            expected_subject_digest=expected_digest,
            threshold=2,
            trust_bundle=bundle,
            now_ms=now_ms,
        )
        if len(verified) != 2:
            errors.append("expected 2 distinct verified approvals")
    except ApprovalEnvelopeError as exc:
        errors.append(f"two_distinct_keys_and_subjects_pass failed: {exc}")
    try:
        verify_approval_set(
            m_of_n["two_names_one_key_counts_as_one"],
            expected_subject_digest=expected_digest,
            threshold=2,
            trust_bundle=bundle,
            now_ms=now_ms,
        )
    except ApprovalEnvelopeError as exc:
        if exc.reason != "insufficient_distinct_approvals":
            errors.append(f"same-key M-of-N wrong reason: {exc.reason}")
    else:
        errors.append("two_names_one_key_counts_as_one unexpectedly passed threshold=2")
    pg = data["policy_generation"]
    try:
        verify_policy_generation(pg["valid"], trust_keys=policy_keys)
    except ApprovalEnvelopeError as exc:
        errors.append(f"policy_generation valid failed: {exc}")
    try:
        verify_policy_generation(pg["tampered_generation"], trust_keys=policy_keys)
    except ApprovalEnvelopeError:
        pass
    else:
        errors.append("policy_generation tampered_generation unexpectedly passed")
    return errors


def check_fixture(path: Path = FIXTURE) -> list[str]:
    """Verify every golden vector in ``path`` and return a list of any errors."""
    errors: list[str] = []
    data = json.loads(path.read_text(encoding="utf-8"))
    bundle, policy_keys = _trust_from_fixture(data)
    now_ms = int(data["now_ms"])
    expected_digest = str(data["subject_digest"])
    if subject_digest_bytes(str(data["rendered_plan_utf8"]).encode("utf-8")) != expected_digest:
        errors.append("rendered_plan_utf8 digest mismatch")
    for item in data["webauthn_challenges"]:
        got = webauthn_approval_challenge(
            item["subject_digest"], item["decision"], item["nonce"], int(item["expires_at"])
        ).hex()
        if got != item["challenge_hex"]:
            errors.append(f"webauthn challenge mismatch for {item['name']}")
    errors.extend(_check_approvals(data, bundle, expected_digest, now_ms))
    errors.extend(_check_m_of_n_and_policy(data, bundle, policy_keys, expected_digest, now_ms))
    return errors


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for writing or checking ``approval_v1_vectors.json``."""
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true", help="Write the frozen golden vector JSON.")
    mode.add_argument("--check", action="store_true", help="Verify the committed golden vectors.")
    parser.add_argument("--fixture", type=Path, default=FIXTURE, help="Path to vector JSON.")
    args = parser.parse_args(argv)
    if args.write:
        args.fixture.parent.mkdir(parents=True, exist_ok=True)
        args.fixture.write_text(
            json.dumps(_build_fixture(), indent=2, sort_keys=False) + "\n", encoding="utf-8"
        )
        print(f"WROTE {args.fixture}")
        return 0
    errors = check_fixture(args.fixture)
    if errors:
        for err in errors:
            print(f"FAIL: {err}", file=sys.stderr)
        return 1
    print(f"PASS: {args.fixture} verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
