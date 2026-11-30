# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — contract tests for synapse.approval.v1 and policy-generation.v1
"""Tests for signed approval envelopes, WebAuthn challenges, and policy generations."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from tools.approval_v1_vectors import FIXTURE, check_fixture
from tools.approval_v1_vectors import main as vectors_main

from synapse_channel.core.approval_envelope import (
    APPROVAL_CONTRACT,
    DECISION_APPROVE,
    DECISION_REJECT,
    POLICY_GENERATION_CONTRACT,
    ApprovalEnvelopeError,
    ApprovalReplayLedger,
    ApprovalTrustBundle,
    ApprovalTrustKey,
    PolicyGenerationTracker,
    generate_approval_nonce,
    parse_approval_envelope,
    parse_policy_generation,
    sign_approval,
    sign_policy_generation,
    subject_digest_bytes,
    verify_approval,
    verify_approval_set,
    verify_policy_generation,
    verify_webauthn_approval_challenge,
    webauthn_approval_challenge,
)
from synapse_channel.core.message_auth import (
    EventSignatureKey,
    EventSignatureTrustBundle,
    MessageReplayCache,
)
from synapse_channel.core.signature_suite import (
    ML_DSA_AVAILABLE,
    SUITE_ED25519,
    SUITE_HYBRID,
    SuiteKey,
    TrustedKey,
)

_PLAN_BYTES = b'{"action":"deploy","target":"cluster-a"}'
_DIGEST = subject_digest_bytes(_PLAN_BYTES)
_T0 = 1_764_300_000_000
_EXP = _T0 + 300_000
_NOW = _T0 + 10_000


def _ed_key(seed_byte: int) -> SuiteKey:
    return SuiteKey(SUITE_ED25519, bytes([seed_byte] * 32))


def _bundle(
    *entries: tuple[SuiteKey, frozenset[str], bool, int | None, int | None],
) -> ApprovalTrustBundle:
    keys: dict[str, ApprovalTrustKey] = {}
    for key, subjects, revoked, nb, na in entries:
        kid = key.key_id()
        keys[kid] = ApprovalTrustKey(
            key_id=kid,
            suite=key.suite,
            public_key=key.public_bytes(),
            subjects=subjects,
            revoked=revoked,
            not_before_ms=nb,
            not_after_ms=na,
        )
    return ApprovalTrustBundle(keys=keys)


def test_webauthn_challenge_binds_hub_rendered_bytes_and_fields() -> None:
    """WebAuthn challenge verifies against hub-rendered bytes and rejects any drift."""
    nonce = generate_approval_nonce()
    assert len(nonce) == 32
    challenge = webauthn_approval_challenge(_DIGEST, DECISION_APPROVE, nonce, _EXP)
    assert len(challenge) == 32
    assert verify_webauthn_approval_challenge(
        challenge,
        rendered_subject_bytes=_PLAN_BYTES,
        decision=DECISION_APPROVE,
        nonce=nonce,
        expires_at=_EXP,
    )
    assert not verify_webauthn_approval_challenge(
        challenge,
        rendered_subject_bytes=b'{"action":"deploy","target":"cluster-b"}',
        decision=DECISION_APPROVE,
        nonce=nonce,
        expires_at=_EXP,
    )
    assert not verify_webauthn_approval_challenge(
        challenge,
        rendered_subject_bytes=_PLAN_BYTES,
        decision=DECISION_REJECT,
        nonce=nonce,
        expires_at=_EXP,
    )
    with pytest.raises(ApprovalEnvelopeError, match="unsupported decision"):
        webauthn_approval_challenge(_DIGEST, "maybe", nonce, _EXP)
    with pytest.raises(ApprovalEnvelopeError, match="expires_at"):
        webauthn_approval_challenge(_DIGEST, DECISION_APPROVE, nonce, 0)


def test_sign_parse_verify_approval_ed25519_and_event_bundle_adapter() -> None:
    """Ed25519 approvals verify cleanly through native bundles and EventSignatureTrustBundle."""
    alice = _ed_key(0x11)
    doc = sign_approval(
        alice,
        subject="OPS/alice",
        subject_digest=_DIGEST,
        decision=DECISION_APPROVE,
        issued_at=_T0,
        expires_at=_EXP,
        nonce="a" * 32,
        extra_fields={"ticket": "OPS-1"},
    )
    parsed = parse_approval_envelope(doc)
    assert parsed.contract == APPROVAL_CONTRACT
    assert parsed.ignored_unknown == ("ticket",)
    assert parsed.triple == (_DIGEST, alice.key_id(), "a" * 32)

    # Adapt existing EventSignatureTrustBundle cleanly.
    ed_priv = Ed25519PrivateKey.from_private_bytes(alice.ed25519_seed)
    ev_key = EventSignatureKey.from_private_key(
        key_id=alice.key_id(),
        private_key=ed_priv,
        senders=frozenset({"OPS/alice"}),
        expires_at=_EXP / 1000.0,
    )
    adapted = ApprovalTrustBundle.from_event_signature_bundle(
        EventSignatureTrustBundle(
            keys={ev_key.key_id: ev_key},
            replay_cache=MessageReplayCache(window_seconds=300.0, max_entries=64),
        )
    )
    verified = verify_approval(
        doc,
        expected_subject_digest=_DIGEST,
        trust_bundle=adapted,
        now_ms=_NOW,
        required_decision=DECISION_APPROVE,
    )
    assert verified.subject == "OPS/alice"
    assert verified.key_id == alice.key_id()

    # Optional field tampering still invalidates the signature because it is inside the preimage.
    tampered_extra = {**doc, "ticket": "OPS-2"}
    with pytest.raises(ApprovalEnvelopeError) as exc_info:
        verify_approval(
            tampered_extra, expected_subject_digest=_DIGEST, trust_bundle=adapted, now_ms=_NOW
        )
    assert exc_info.value.reason == "invalid_signature"

    # Reserved field collision in extra_fields is refused.
    with pytest.raises(ApprovalEnvelopeError, match="collides"):
        sign_approval(
            alice,
            subject="OPS/alice",
            subject_digest=_DIGEST,
            decision=DECISION_APPROVE,
            issued_at=_T0,
            expires_at=_EXP,
            extra_fields={"signature": "bad"},
        )


def test_parse_approval_validation_and_trust_failure_modes() -> None:
    """Every structural, temporal, trust-key, suite, and replay failure fails closed by name."""
    alice = _ed_key(0x21)
    bob = _ed_key(0x22)
    doc = sign_approval(
        alice,
        subject="OPS/alice",
        subject_digest=_DIGEST,
        decision=DECISION_APPROVE,
        issued_at=_T0,
        expires_at=_EXP,
    )

    # Structural / waist parse errors.
    for bad in (
        "not-a-dict",
        {**doc, "contract": "synapse.other.v1"},
        {**doc, "approver": "OPS/alice"},
        {**doc, "approver": {"subject": " ", "key_id": alice.key_id()}},
        {**doc, "subject_digest": "not-hex"},
        {**doc, "nonce": "short"},
        {**doc, "issued_at": "123"},
        {**doc, "issued_at": _EXP, "expires_at": _EXP},
        {**doc, "signature": ""},
        {**doc, "signature": "not!valid!b64"},
        {**doc, "critical": ["future_field"], "future_field": 1},
        {**doc, "extra_float": 1.5},
    ):
        with pytest.raises(ApprovalEnvelopeError):
            parse_approval_envelope(bad)

    bundle = _bundle(
        (alice, frozenset({"OPS/alice"}), False, _T0, _EXP),
        (bob, frozenset({"OPS/bob"}), False, None, None),
    )

    # Invalid now_ms, digest mismatch, decision mismatch, time window edges.
    with pytest.raises(ApprovalEnvelopeError) as e_time:
        verify_approval(doc, expected_subject_digest=_DIGEST, trust_bundle=bundle, now_ms=-1)
    assert e_time.value.reason == "invalid_time"

    with pytest.raises(ApprovalEnvelopeError) as e_dig:
        verify_approval(doc, expected_subject_digest="0" * 64, trust_bundle=bundle, now_ms=_NOW)
    assert e_dig.value.reason == "subject_digest_mismatch"

    with pytest.raises(ApprovalEnvelopeError) as e_dec:
        verify_approval(
            doc,
            expected_subject_digest=_DIGEST,
            trust_bundle=bundle,
            now_ms=_NOW,
            required_decision=DECISION_REJECT,
        )
    assert e_dec.value.reason == "decision_mismatch"

    with pytest.raises(ApprovalEnvelopeError) as e_early:
        verify_approval(doc, expected_subject_digest=_DIGEST, trust_bundle=bundle, now_ms=_T0 - 1)
    assert e_early.value.reason == "approval_not_yet_valid"

    with pytest.raises(ApprovalEnvelopeError) as e_exp:
        verify_approval(doc, expected_subject_digest=_DIGEST, trust_bundle=bundle, now_ms=_EXP)
    assert e_exp.value.reason == "approval_expired"

    # Suite policy, unknown key, revoked key, suite mismatch, subject binding, key time bounds.
    with pytest.raises(ApprovalEnvelopeError) as e_suite:
        verify_approval(
            doc,
            expected_subject_digest=_DIGEST,
            trust_bundle=bundle,
            now_ms=_NOW,
            allowed_suites=frozenset({SUITE_HYBRID}),
        )
    assert e_suite.value.reason == "suite_not_allowed"

    with pytest.raises(ApprovalEnvelopeError) as e_unk:
        verify_approval(
            doc,
            expected_subject_digest=_DIGEST,
            trust_bundle=ApprovalTrustBundle(keys={}),
            now_ms=_NOW,
        )
    assert e_unk.value.reason == "unknown_approver_key"

    revoked_bundle = _bundle((alice, frozenset({"OPS/alice"}), True, None, None))
    with pytest.raises(ApprovalEnvelopeError) as e_rev:
        verify_approval(
            doc, expected_subject_digest=_DIGEST, trust_bundle=revoked_bundle, now_ms=_NOW
        )
    assert e_rev.value.reason == "revoked_approver_key"

    wrong_suite_bundle = ApprovalTrustBundle(
        keys={
            alice.key_id(): ApprovalTrustKey(
                key_id=alice.key_id(),
                suite=SUITE_HYBRID,
                public_key=alice.public_bytes(),
                subjects=frozenset({"OPS/alice"}),
            )
        }
    )
    with pytest.raises(ApprovalEnvelopeError) as e_sm:
        verify_approval(
            doc, expected_subject_digest=_DIGEST, trust_bundle=wrong_suite_bundle, now_ms=_NOW
        )
    assert e_sm.value.reason == "suite_mismatch"

    wrong_subj_bundle = _bundle((alice, frozenset({"OPS/other"}), False, None, None))
    with pytest.raises(ApprovalEnvelopeError) as e_subj:
        verify_approval(
            doc, expected_subject_digest=_DIGEST, trust_bundle=wrong_subj_bundle, now_ms=_NOW
        )
    assert e_subj.value.reason == "subject_not_authorised"

    future_key_bundle = _bundle((alice, frozenset({"OPS/alice"}), False, _NOW + 1, None))
    with pytest.raises(ApprovalEnvelopeError) as e_knb:
        verify_approval(
            doc, expected_subject_digest=_DIGEST, trust_bundle=future_key_bundle, now_ms=_NOW
        )
    assert e_knb.value.reason == "key_not_yet_valid"

    expired_key_bundle = _bundle((alice, frozenset({"OPS/alice"}), False, None, _NOW))
    with pytest.raises(ApprovalEnvelopeError) as e_kna:
        verify_approval(
            doc, expected_subject_digest=_DIGEST, trust_bundle=expired_key_bundle, now_ms=_NOW
        )
    assert e_kna.value.reason == "key_expired"


def test_m_of_n_distinct_keys_and_identities_and_single_use_replay() -> None:
    """Two names on one key or two keys on one identity count as one; replays are refused."""
    k1 = _ed_key(0x31)
    k2 = _ed_key(0x32)
    bundle = _bundle(
        (k1, frozenset({"OPS/alice", "OPS/alice-alias"}), False, None, None),
        (k2, frozenset({"OPS/alice", "OPS/bob"}), False, None, None),
    )
    ledger = ApprovalReplayLedger()

    a1 = sign_approval(
        k1,
        subject="OPS/alice",
        subject_digest=_DIGEST,
        decision=DECISION_APPROVE,
        issued_at=_T0,
        expires_at=_EXP,
    )
    a1_alias = sign_approval(
        k1,
        subject="OPS/alice-alias",
        subject_digest=_DIGEST,
        decision=DECISION_APPROVE,
        issued_at=_T0,
        expires_at=_EXP,
    )
    alice_second_key = sign_approval(
        k2,
        subject="OPS/alice",
        subject_digest=_DIGEST,
        decision=DECISION_APPROVE,
        issued_at=_T0,
        expires_at=_EXP,
    )
    bob = sign_approval(
        k2,
        subject="OPS/bob",
        subject_digest=_DIGEST,
        decision=DECISION_APPROVE,
        issued_at=_T0,
        expires_at=_EXP,
    )

    with pytest.raises(ApprovalEnvelopeError) as e_thresh:
        verify_approval_set(
            [a1], expected_subject_digest=_DIGEST, threshold=0, trust_bundle=bundle, now_ms=_NOW
        )
    assert e_thresh.value.reason == "invalid_threshold"

    # Two approver names signed by one key count as ONE approval (and consume nothing on failure).
    with pytest.raises(ApprovalEnvelopeError) as e_same_key:
        verify_approval_set(
            [a1, a1_alias],
            expected_subject_digest=_DIGEST,
            threshold=2,
            trust_bundle=bundle,
            now_ms=_NOW,
            consumed=ledger,
        )
    assert e_same_key.value.reason == "insufficient_distinct_approvals"
    assert ledger.snapshot() == ()

    # One identity signing with two distinct keys ALSO counts as ONE approval.
    with pytest.raises(ApprovalEnvelopeError) as e_same_subj:
        verify_approval_set(
            [a1, alice_second_key],
            expected_subject_digest=_DIGEST,
            threshold=2,
            trust_bundle=bundle,
            now_ms=_NOW,
            consumed=ledger,
        )
    assert e_same_subj.value.reason == "insufficient_distinct_approvals"
    assert ledger.snapshot() == ()

    # Two distinct keys held by two distinct identities pass threshold=2 and consume both triples.
    accepted = verify_approval_set(
        [a1, bob],
        expected_subject_digest=_DIGEST,
        threshold=2,
        trust_bundle=bundle,
        now_ms=_NOW,
        consumed=ledger,
    )
    assert len(accepted) == 2
    assert len(ledger.snapshot()) == 2
    assert ledger.is_consumed(accepted[0].triple)

    # Direct single-approval verification also refuses a consumed triple before expires_at.
    with pytest.raises(ApprovalEnvelopeError) as e_single_rep:
        verify_approval(
            a1,
            expected_subject_digest=_DIGEST,
            trust_bundle=bundle,
            now_ms=_NOW + 500,
            consumed=ledger,
        )
    assert e_single_rep.value.reason == "approval_replayed"

    # Replaying the exact same approval set before expires_at is refused.
    with pytest.raises(ApprovalEnvelopeError) as e_rep:
        verify_approval_set(
            [a1, bob],
            expected_subject_digest=_DIGEST,
            threshold=2,
            trust_bundle=bundle,
            now_ms=_NOW + 1000,
            consumed=ledger,
        )
    assert e_rep.value.reason == "approval_replayed"

    # Direct ApprovalReplayLedger duplicate consumption also refuses atomically.
    fresh_ledger = ApprovalReplayLedger()
    with pytest.raises(ApprovalEnvelopeError) as e_dup:
        fresh_ledger.consume([accepted[0].triple, accepted[0].triple])
    assert e_dup.value.reason == "approval_replayed"
    assert fresh_ledger.snapshot() == ()


def test_policy_generation_ordering_rotation_fork_alarm_and_permit_check() -> None:
    """PolicyGenerationTracker handles jumps, ignores older, keeps idempotent, and alarms forks."""
    k_old = _ed_key(0x41)
    k_new = _ed_key(0x42)
    trust = {
        k_old.key_id(): TrustedKey(SUITE_ED25519, k_old.public_bytes()),
        k_new.key_id(): TrustedKey(SUITE_ED25519, k_new.public_bytes()),
    }
    d1 = hashlib.sha256(b"rules-1").hexdigest()
    d3 = hashlib.sha256(b"rules-3").hexdigest()
    d3_fork = hashlib.sha256(b"rules-3-forked").hexdigest()

    # Invalid tracker init and empty-state fail-closed check.
    with pytest.raises(ApprovalEnvelopeError) as e_init:
        PolicyGenerationTracker(governing_generation=1, governing_digest=None)
    assert e_init.value.reason == "invalid_policy_generation_state"

    tracker = PolicyGenerationTracker()
    assert tracker.governing_generation is None and tracker.governing_digest is None
    with pytest.raises(ApprovalEnvelopeError) as e_unk_gen:
        tracker.check_permit_generation(1)
    assert e_unk_gen.value.reason == "policy_generation_unknown"
    with pytest.raises(ApprovalEnvelopeError) as e_bad_gen:
        tracker.check_permit_generation(0)
    assert e_bad_gen.value.reason == "invalid_policy_generation"

    # Accept gen 1, jump to gen 3 with rotated key, ignore older gen 1, idempotent gen 3.
    e1 = sign_policy_generation(k_old, rule_generation=1, rule_set_digest=d1, issued_at=_T0)
    assert parse_policy_generation(e1).contract == POLICY_GENERATION_CONTRACT
    out1 = tracker.apply(e1, trust_keys=trust)
    assert out1.status == "accepted" and out1.governing_generation == 1

    e3 = sign_policy_generation(k_new, rule_generation=3, rule_set_digest=d3, issued_at=_T0 + 1000)
    out3 = tracker.apply(e3, trust_keys=trust)
    assert out3.status == "accepted" and out3.governing_generation == 3

    out_old = tracker.apply(e1, trust_keys=trust)
    assert out_old.status == "ignored_older" and tracker.governing_generation == 3

    out_same = tracker.apply(e3, trust_keys=trust)
    assert out_same.status == "idempotent_same" and tracker.governing_digest == d3

    # Fork at equal generation with different digest is refused and raises an alarm.
    e3_fork = sign_policy_generation(
        k_old, rule_generation=3, rule_set_digest=d3_fork, issued_at=_T0 + 2000
    )
    out_fork = tracker.apply(e3_fork, trust_keys=trust)
    assert out_fork.status == "fork_refused" and out_fork.alarm is not None
    assert tracker.governing_digest == d3
    assert len(tracker.alarms) == 1
    assert tracker.alarms[0].conflicting_digest == d3_fork

    # Permit generation check: stale refused, current/newer accepted.
    with pytest.raises(ApprovalEnvelopeError) as e_stale:
        tracker.check_permit_generation(2)
    assert e_stale.value.reason == "policy_stale"
    tracker.check_permit_generation(3)

    # Policy-generation parse & verification negative paths.
    for bad in (
        "bad",
        {**e1, "rule_generation": 0},
        {**e1, "issued_at": -5},
    ):
        with pytest.raises(ApprovalEnvelopeError):
            parse_policy_generation(bad)

    with pytest.raises(ApprovalEnvelopeError) as e_ps:
        verify_policy_generation(e1, trust_keys=trust, allowed_suites=frozenset({SUITE_HYBRID}))
    assert e_ps.value.reason == "suite_not_allowed"

    with pytest.raises(ApprovalEnvelopeError) as e_pk:
        verify_policy_generation(e1, trust_keys={})
    assert e_pk.value.reason == "unknown_policy_key"

    wrong_suite = {k_old.key_id(): TrustedKey(SUITE_HYBRID, k_old.public_bytes())}
    with pytest.raises(ApprovalEnvelopeError) as e_psm:
        verify_policy_generation(e1, trust_keys=wrong_suite)
    assert e_psm.value.reason == "suite_mismatch"

    tampered = {**e1, "rule_generation": 9}
    with pytest.raises(ApprovalEnvelopeError) as e_psig:
        verify_policy_generation(tampered, trust_keys=trust)
    assert e_psig.value.reason == "invalid_signature"


def test_committed_golden_vectors_and_cli_tool(tmp_path: Path) -> None:
    """Committed approval_v1_vectors.json passes --check, and --write/--check round-trip cleanly."""
    assert FIXTURE.is_file()
    assert check_fixture(FIXTURE) == []
    assert vectors_main(["--check", "--fixture", str(FIXTURE)]) == 0

    out = tmp_path / "vectors.json"
    assert vectors_main(["--write", "--fixture", str(out)]) == 0
    assert vectors_main(["--check", "--fixture", str(out)]) == 0

    # Mutate a vector and confirm --check returns 1.
    broken: dict[str, Any] = json.loads(out.read_text(encoding="utf-8"))
    broken["webauthn_challenges"][0]["challenge_hex"] = "0" * 64
    out.write_text(json.dumps(broken), encoding="utf-8")
    assert vectors_main(["--check", "--fixture", str(out)]) == 1


def test_hybrid_ml_dsa_approval_when_available() -> None:
    """Composite ed25519+ml-dsa-65/v1 approvals sign and verify when OpenSSL provides ML-DSA."""
    if not ML_DSA_AVAILABLE:
        return
    hybrid = SuiteKey(SUITE_HYBRID, bytes([0x91] * 32), bytes([0x92] * 32))
    doc = sign_approval(
        hybrid,
        subject="OPS/hybrid",
        subject_digest=_DIGEST,
        decision=DECISION_APPROVE,
        issued_at=_T0,
        expires_at=_EXP,
    )
    bundle = _bundle((hybrid, frozenset({"OPS/hybrid"}), False, None, None))
    verified = verify_approval(
        doc,
        expected_subject_digest=_DIGEST,
        trust_bundle=bundle,
        now_ms=_NOW,
        allowed_suites=frozenset({SUITE_HYBRID}),
    )
    assert verified.envelope.suite == SUITE_HYBRID
