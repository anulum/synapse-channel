# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for stateless synapse.principal.v1 envelope and trust verifier
"""Contract, security, golden-vector, and statelessness tests for ``synapse.principal.v1``."""

from __future__ import annotations

import ast
import base64
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from invalid_arguments import invalid_arguments
from synapse_channel.core.identity_binding import load_identity_trust_bundle
from synapse_channel.core.message_auth import (
    EventSignatureKey,
    EventSignatureTrustBundle,
    MessageReplayCache,
)
from synapse_channel.core.principal import (
    PRINCIPAL_CONTRACT,
    AttemptBinding,
    CapabilityRef,
    DelegationLink,
    PrincipalEnvelope,
    PrincipalError,
    SenderConstraint,
    parse_principal_envelope,
    public_key_digest,
    sign_delegation_link,
    verify_principal_claim,
)
from synapse_channel.core.signature_suite import SUITE_ED25519, SUITE_HYBRID, SuiteKey

_FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "principal_v1_vectors.json"
_PRINCIPAL_SRC = (
    Path(__file__).resolve().parents[1] / "src" / "synapse_channel" / "core" / "principal.py"
)

_OP_KEY = SuiteKey(suite=SUITE_ED25519, ed25519_seed=bytes([0x14] * 32))
_SEAT_KEY = SuiteKey(suite=SUITE_ED25519, ed25519_seed=bytes([0x24] * 32))
_DEL_KEY = SuiteKey(suite=SUITE_ED25519, ed25519_seed=bytes([0x34] * 32))
_NOW_MS = 1_760_000_100_000


def _bundle(
    *entries: EventSignatureKey,
) -> EventSignatureTrustBundle:
    return EventSignatureTrustBundle(
        keys={item.key_id: item for item in entries},
        replay_cache=MessageReplayCache(window_seconds=300.0, max_entries=1024),
    )


def _default_keys() -> tuple[EventSignatureKey, EventSignatureKey, EventSignatureKey]:
    return (
        EventSignatureKey(
            key_id="operator-key-1",
            public_key=_OP_KEY.public_bytes(),
            senders=frozenset({"PROJECT/operator-1"}),
            projects=frozenset({"PROJECT"}),
        ),
        EventSignatureKey(
            key_id="seat-key-1",
            public_key=_SEAT_KEY.public_bytes(),
            senders=frozenset({"PROJECT/seat-1"}),
            projects=frozenset({"PROJECT"}),
        ),
        EventSignatureKey(
            key_id="delegate-key-1",
            public_key=_DEL_KEY.public_bytes(),
            senders=frozenset({"PROJECT/delegate-1"}),
            projects=frozenset({"PROJECT"}),
        ),
    )


def _seat_envelope(**overrides: Any) -> PrincipalEnvelope:
    base = PrincipalEnvelope(
        actor_kind="agent_seat",
        subject="PROJECT/seat-1",
        tenant_id="",
        suite="ed25519",
        key_id="seat-key-1",
        public_key_sha256=public_key_digest(_SEAT_KEY.public_bytes()),
        issued_at_ms=1_760_000_000_000,
        expires_at_ms=1_760_003_600_000,
    )
    return replace(base, **overrides)


def test_frozen_golden_vectors_round_trip_and_verify() -> None:
    """Frozen vendor-free golden vectors match canonical bytes, digests, and verification."""
    raw_text = _FIXTURE_PATH.read_text(encoding="utf-8")
    for forbidden in ("claude", "gemini", "openai", "gpt-", "grok", "anthropic"):
        assert forbidden not in raw_text.lower()
    doc = json.loads(raw_text)
    assert doc["contract"] == PRINCIPAL_CONTRACT
    trust = _bundle(
        *[
            EventSignatureKey(
                key_id=entry["key_id"],
                public_key=base64.b64decode(entry["public_key_b64"]),
                senders=frozenset({entry["subject"]}),
                projects=frozenset({"PROJECT"}),
            )
            for entry in doc["keys"]
        ]
    )
    human_trust = _bundle(trust.keys["operator-key-1"])

    for item in doc["valid"]:
        parsed_from_str = parse_principal_envelope(item["canonical_json"])
        parsed_from_bytes = parse_principal_envelope(item["canonical_json"].encode("utf-8"))
        parsed_from_map = parse_principal_envelope(item["envelope"])
        assert parsed_from_str == parsed_from_bytes == parsed_from_map
        canonical = parsed_from_str.canonical_bytes()
        assert canonical.decode("utf-8") == item["canonical_json"]
        assert hashlib.sha256(canonical).hexdigest() == item["canonical_sha256"]

        transport = (
            None
            if parsed_from_str.cnf is None
            else (parsed_from_str.cnf.kind, parsed_from_str.cnf.value)
        )
        verified = verify_principal_claim(
            parsed_from_str,
            trust,
            now_ms=doc["now_ms"],
            authenticated_signer=(parsed_from_str.subject, parsed_from_str.key_id),
            project="PROJECT",
            multi_tenant=bool(parsed_from_str.tenant_id),
            expected_tenant_id=parsed_from_str.tenant_id,
            transport_binding=transport,
            human_trust_bundle=human_trust,
            require_human_operator=(parsed_from_str.actor_kind == "human_operator"),
        )
        assert verified.envelope == parsed_from_str
        assert verified.effective_expires_at_ms == parsed_from_str.expires_at_ms
        assert verified.human_attested is (parsed_from_str.actor_kind == "human_operator")

    for bad in doc["invalid_parse"]:
        payload = bad.get("raw_text", bad.get("raw"))
        with pytest.raises(PrincipalError) as exc_info:
            parse_principal_envelope(payload)
        assert exc_info.value.reason == bad["expected_reason"]


def test_proof_of_possession_and_attempt_binding_enforced() -> None:
    """Envelopes are claims, never bearer credentials, and pin to one attempt."""
    trust = _bundle(*_default_keys())
    env = _seat_envelope()

    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(env, trust, now_ms=_NOW_MS)
    assert exc_info.value.reason == "principal_signer_mismatch"

    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            env,
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/operator-1", "operator-key-1"),
        )
    assert exc_info.value.reason == "principal_signer_mismatch"

    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            env,
            trust,
            now_ms=_NOW_MS,
            bound_transport_subject="PROJECT/operator-1",
        )
    assert exc_info.value.reason == "principal_signer_mismatch"

    via_transport = verify_principal_claim(
        env,
        trust,
        now_ms=_NOW_MS,
        bound_transport_subject="PROJECT/seat-1",
    )
    assert via_transport.key.key_id == "seat-key-1"

    attempt_1 = AttemptBinding(operation_id="op-001", attempt_id="att-1")
    attempt_2 = AttemptBinding(operation_id="op-001", attempt_id="att-2")
    verified = verify_principal_claim(
        env,
        trust,
        now_ms=_NOW_MS,
        authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
        envelope_attempt=attempt_1,
        expected_attempt=attempt_1,
    )
    assert verified.envelope == env

    for bad_attempt in (None, attempt_2):
        with pytest.raises(PrincipalError) as exc_info:
            verify_principal_claim(
                env,
                trust,
                now_ms=_NOW_MS,
                authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
                envelope_attempt=bad_attempt,
                expected_attempt=attempt_1,
            )
        assert exc_info.value.reason == "attempt_mismatch"


def test_core_trust_bundle_and_identity_file_integration(tmp_path: Path) -> None:
    """Verify Core identity_binding files, digests, senders, projects, revocation, and expiry."""
    bundle_file = tmp_path / "identity-trust.json"
    bundle_file.write_text(
        json.dumps(
            {
                "keys": [
                    {
                        "key_id": "seat-key-1",
                        "public_key": base64.b64encode(_SEAT_KEY.public_bytes()).decode("ascii"),
                        "senders": ["PROJECT/seat-1"],
                        "projects": ["PROJECT"],
                        "expires_at": (_NOW_MS + 60_000) / 1000.0,
                        "revoked": False,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    loaded = load_identity_trust_bundle(bundle_file)
    env = _seat_envelope()
    ok = verify_principal_claim(
        env,
        loaded,
        now_ms=_NOW_MS,
        authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
        project="PROJECT",
    )
    assert ok.key.key_id == "seat-key-1"

    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            env, _bundle(), now_ms=_NOW_MS, authenticated_signer=("PROJECT/seat-1", "seat-key-1")
        )
    assert exc_info.value.reason == "unknown_key_id"

    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            _seat_envelope(public_key_sha256="0" * 64),
            loaded,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
        )
    assert exc_info.value.reason == "public_key_mismatch"

    wrong_sender_bundle = _bundle(
        EventSignatureKey(
            key_id="seat-key-1",
            public_key=_SEAT_KEY.public_bytes(),
            senders=frozenset({"PROJECT/other"}),
            projects=frozenset({"PROJECT"}),
        )
    )
    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            env,
            wrong_sender_bundle,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
        )
    assert exc_info.value.reason == "subject_not_bound_to_key"

    empty_projects_bundle = _bundle(
        EventSignatureKey(
            key_id="seat-key-1",
            public_key=_SEAT_KEY.public_bytes(),
            senders=frozenset({"PROJECT/seat-1"}),
            projects=frozenset(),
        )
    )
    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            env,
            empty_projects_bundle,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
            project="PROJECT",
        )
    assert exc_info.value.reason == "project_not_bound_to_key"

    revoked_bundle = _bundle(loaded.keys["seat-key-1"].with_revoked(True))
    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            env,
            revoked_bundle,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
        )
    assert exc_info.value.reason == "key_revoked"

    expired_bundle = _bundle(
        EventSignatureKey(
            key_id="seat-key-1",
            public_key=_SEAT_KEY.public_bytes(),
            senders=frozenset({"PROJECT/seat-1"}),
            projects=frozenset({"PROJECT"}),
            expires_at=_NOW_MS / 1000.0,
        )
    )
    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            env,
            expired_bundle,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
        )
    assert exc_info.value.reason == "key_expired"


def test_human_operator_attestation_tenant_window_and_cnf_bounds() -> None:
    """Self-asserted human_operator is refused; tenant, clock, expiry, and cnf fail closed."""
    op_entry, seat_entry, _ = _default_keys()
    trust = _bundle(op_entry, seat_entry)
    human_only = _bundle(op_entry)

    forged_human = _seat_envelope(actor_kind="human_operator")
    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            forged_human,
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
            human_trust_bundle=human_only,
            require_human_operator=True,
        )
    assert exc_info.value.reason == "unattested_human_actor"

    not_human_gated = verify_principal_claim(
        forged_human,
        trust,
        now_ms=_NOW_MS,
        authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
        human_trust_bundle=human_only,
        require_human_operator=False,
    )
    assert not_human_gated.human_attested is False

    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            _seat_envelope(),
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
            multi_tenant=True,
        )
    assert exc_info.value.reason == "empty_tenant_id_refused"

    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            _seat_envelope(tenant_id=""),
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
            expected_tenant_id="tenant-alpha",
        )
    assert exc_info.value.reason == "tenant_mismatch"

    immortal = _seat_envelope(expires_at_ms=0)
    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            immortal,
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
            production_mode=True,
        )
    assert exc_info.value.reason == "immortal_principal_refused"

    non_prod = verify_principal_claim(
        immortal,
        trust,
        now_ms=_NOW_MS,
        authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
        production_mode=False,
    )
    assert non_prod.effective_expires_at_ms == 0

    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            _seat_envelope(issued_at_ms=_NOW_MS + 60_000, expires_at_ms=_NOW_MS + 120_000),
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
        )
    assert exc_info.value.reason == "principal_not_yet_valid"

    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            _seat_envelope(expires_at_ms=_NOW_MS),
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
        )
    assert exc_info.value.reason == "principal_expired"

    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            _seat_envelope(),
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
            max_clock_skew_ms=-1,
        )
    assert exc_info.value.reason == "invalid_verification_policy"

    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            _seat_envelope(),
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
            max_hops=-1,
        )
    assert exc_info.value.reason == "invalid_verification_policy"

    cnf_digest = "d" * 64
    cnf_env = _seat_envelope(cnf=SenderConstraint(kind="tls-exporter", value=cnf_digest))
    ok_cnf = verify_principal_claim(
        cnf_env,
        trust,
        now_ms=_NOW_MS,
        authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
        transport_binding=("tls-exporter", cnf_digest),
    )
    assert ok_cnf.envelope.cnf == SenderConstraint(kind="tls-exporter", value=cnf_digest)

    for bad_binding in (None, ("x5t#S256", cnf_digest), ("tls-exporter", "e" * 64)):
        with pytest.raises(PrincipalError) as exc_info:
            verify_principal_claim(
                cnf_env,
                trust,
                now_ms=_NOW_MS,
                authenticated_signer=("PROJECT/seat-1", "seat-key-1"),
                transport_binding=cast(Any, bad_binding),
            )
        assert exc_info.value.reason == "cnf_binding_mismatch"


def test_delegation_chain_continuity_attenuation_and_signatures() -> None:
    """Delegation chains enforce hop bounds, continuity, monotonic expiry, intent, and sigs."""
    trust = _bundle(*_default_keys())
    intent_a = "a" * 64
    intent_b = "b" * 64

    hop1 = sign_delegation_link(
        _OP_KEY,
        delegator_subject="PROJECT/operator-1",
        delegator_key_id="operator-key-1",
        delegate_subject="PROJECT/seat-1",
        delegate_key_id="seat-key-1",
        intent_sha256=intent_a,
        max_remaining_hops=2,
        issued_at_ms=1_760_000_000_000,
        expires_at_ms=1_760_002_000_000,
    )
    hop2 = sign_delegation_link(
        _SEAT_KEY,
        delegator_subject="PROJECT/seat-1",
        delegator_key_id="seat-key-1",
        delegate_subject="PROJECT/delegate-1",
        delegate_key_id="delegate-key-1",
        intent_sha256=intent_a,
        max_remaining_hops=1,
        issued_at_ms=1_760_000_010_000,
        expires_at_ms=1_760_001_500_000,
    )
    del_env = PrincipalEnvelope(
        actor_kind="agent_seat",
        subject="PROJECT/delegate-1",
        tenant_id="tenant-alpha",
        suite="ed25519",
        key_id="delegate-key-1",
        public_key_sha256=public_key_digest(_DEL_KEY.public_bytes()),
        intent_sha256=intent_a,
        issued_at_ms=1_760_000_020_000,
        expires_at_ms=1_760_001_500_000,
        delegation_chain=(hop1, hop2),
    )

    verified = verify_principal_claim(
        del_env,
        trust,
        now_ms=_NOW_MS,
        authenticated_signer=("PROJECT/delegate-1", "delegate-key-1"),
    )
    assert verified.effective_expires_at_ms == 1_760_001_500_000

    # Non-production immortal envelope narrowed by delegation expiry
    immortal_link_ok = verify_principal_claim(
        replace(
            del_env,
            expires_at_ms=0,
            delegation_chain=(
                sign_delegation_link(
                    _OP_KEY,
                    delegator_subject="PROJECT/operator-1",
                    delegator_key_id="operator-key-1",
                    delegate_subject="PROJECT/delegate-1",
                    delegate_key_id="delegate-key-1",
                    intent_sha256=intent_a,
                    max_remaining_hops=0,
                    issued_at_ms=1_760_000_000_000,
                    expires_at_ms=0,
                ),
            ),
        ),
        trust,
        now_ms=_NOW_MS,
        authenticated_signer=("PROJECT/delegate-1", "delegate-key-1"),
        production_mode=False,
    )
    assert immortal_link_ok.effective_expires_at_ms == 0

    # Hop limit exceeded
    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            del_env,
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/delegate-1", "delegate-key-1"),
            max_hops=1,
        )
    assert exc_info.value.reason == "delegation_hop_limit_exceeded"

    # Immortal link refused in production
    immortal_hop = sign_delegation_link(
        _OP_KEY,
        delegator_subject="PROJECT/operator-1",
        delegator_key_id="operator-key-1",
        delegate_subject="PROJECT/delegate-1",
        delegate_key_id="delegate-key-1",
        max_remaining_hops=0,
        issued_at_ms=1_760_000_000_000,
        expires_at_ms=0,
    )
    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            replace(del_env, delegation_chain=(immortal_hop,)),
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/delegate-1", "delegate-key-1"),
        )
    assert exc_info.value.reason == "immortal_principal_refused"

    # Expired link refused
    expired_hop = sign_delegation_link(
        _OP_KEY,
        delegator_subject="PROJECT/operator-1",
        delegator_key_id="operator-key-1",
        delegate_subject="PROJECT/delegate-1",
        delegate_key_id="delegate-key-1",
        max_remaining_hops=0,
        issued_at_ms=1_760_000_000_000,
        expires_at_ms=_NOW_MS,
    )
    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            replace(del_env, delegation_chain=(expired_hop,)),
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/delegate-1", "delegate-key-1"),
        )
    assert exc_info.value.reason == "principal_expired"

    # Chain discontinuity between links
    broken_hop2 = sign_delegation_link(
        _OP_KEY,
        delegator_subject="PROJECT/operator-1",
        delegator_key_id="operator-key-1",
        delegate_subject="PROJECT/delegate-1",
        delegate_key_id="delegate-key-1",
        intent_sha256=intent_a,
        max_remaining_hops=1,
        issued_at_ms=1_760_000_010_000,
        expires_at_ms=1_760_001_500_000,
    )
    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            replace(del_env, delegation_chain=(hop1, broken_hop2)),
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/delegate-1", "delegate-key-1"),
        )
    assert exc_info.value.reason == "delegation_chain_discontinuity"

    # Non-decreasing max_remaining_hops
    wide_hops = sign_delegation_link(
        _SEAT_KEY,
        delegator_subject="PROJECT/seat-1",
        delegator_key_id="seat-key-1",
        delegate_subject="PROJECT/delegate-1",
        delegate_key_id="delegate-key-1",
        intent_sha256=intent_a,
        max_remaining_hops=2,
        issued_at_ms=1_760_000_010_000,
        expires_at_ms=1_760_001_500_000,
    )
    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            replace(del_env, delegation_chain=(hop1, wide_hops)),
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/delegate-1", "delegate-key-1"),
        )
    assert exc_info.value.reason == "delegation_widening_refused"

    # Expiry widening between hops
    wide_exp = sign_delegation_link(
        _SEAT_KEY,
        delegator_subject="PROJECT/seat-1",
        delegator_key_id="seat-key-1",
        delegate_subject="PROJECT/delegate-1",
        delegate_key_id="delegate-key-1",
        intent_sha256=intent_a,
        max_remaining_hops=1,
        issued_at_ms=1_760_000_010_000,
        expires_at_ms=1_760_002_500_000,
    )
    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            replace(del_env, delegation_chain=(hop1, wide_exp)),
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/delegate-1", "delegate-key-1"),
        )
    assert exc_info.value.reason == "delegation_expiry_widening"

    # Intent alteration between hops
    wide_intent = sign_delegation_link(
        _SEAT_KEY,
        delegator_subject="PROJECT/seat-1",
        delegator_key_id="seat-key-1",
        delegate_subject="PROJECT/delegate-1",
        delegate_key_id="delegate-key-1",
        intent_sha256=intent_b,
        max_remaining_hops=1,
        issued_at_ms=1_760_000_010_000,
        expires_at_ms=1_760_001_500_000,
    )
    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            replace(del_env, delegation_chain=(hop1, wide_intent)),
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/delegate-1", "delegate-key-1"),
        )
    assert exc_info.value.reason == "delegation_widening_refused"

    # Tail discontinuity, expiry widening, and intent mismatch
    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            replace(del_env, delegation_chain=(hop1,)),
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/delegate-1", "delegate-key-1"),
        )
    assert exc_info.value.reason == "delegation_chain_discontinuity"

    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            replace(del_env, expires_at_ms=1_760_001_600_000),
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/delegate-1", "delegate-key-1"),
        )
    assert exc_info.value.reason == "delegation_expiry_widening"

    with pytest.raises(PrincipalError) as exc_info:
        verify_principal_claim(
            replace(del_env, intent_sha256=None),
            trust,
            now_ms=_NOW_MS,
            authenticated_signer=("PROJECT/delegate-1", "delegate-key-1"),
        )
    assert exc_info.value.reason == "delegation_widening_refused"

    # Forged signature (valid base64 wrong bytes) and malformed base64 signature
    forged_sig = base64.urlsafe_b64encode(b"\x00" * 64).decode("ascii")
    for bad_sig in (forged_sig, "!!!not-base64!!!"):
        with pytest.raises(PrincipalError) as exc_info:
            verify_principal_claim(
                replace(del_env, delegation_chain=(hop1, replace(hop2, signature=bad_sig))),
                trust,
                now_ms=_NOW_MS,
                authenticated_signer=("PROJECT/delegate-1", "delegate-key-1"),
            )
        assert exc_info.value.reason == "delegation_signature_invalid"


def test_parser_and_dataclass_fail_closed_edge_cases(pytestconfig: pytest.Config) -> None:
    """All malformed inputs, types, and bounds fail closed with PrincipalError."""
    base = _seat_envelope().to_dict()

    with pytest.raises(PrincipalError):
        with invalid_arguments(pytestconfig, "core.principal", "raw", "raw"):
            parse_principal_envelope(cast(Any, 123))
    with pytest.raises(PrincipalError):
        parse_principal_envelope("[1, 2, 3]")
    with pytest.raises(PrincipalError):
        parse_principal_envelope({**base, "bad_float": 1.5})
    with pytest.raises(PrincipalError):
        parse_principal_envelope("{not-json")
    with pytest.raises(PrincipalError):
        parse_principal_envelope({**base, "critical": "not-a-list"})
    with pytest.raises(PrincipalError):
        parse_principal_envelope({**base, "issued_at_ms": True})
    with pytest.raises(PrincipalError):
        parse_principal_envelope({**base, "policy_generation": 0})
    with pytest.raises(PrincipalError):
        parse_principal_envelope({**base, "tenant_id": 42})
    with pytest.raises(PrincipalError):
        parse_principal_envelope({**base, "actor_kind": "unknown_actor"})
    with pytest.raises(PrincipalError):
        parse_principal_envelope({**base, "suite": "rsa-2048"})
    with pytest.raises(PrincipalError):
        parse_principal_envelope({**base, "subject": "   "})
    with pytest.raises(PrincipalError):
        parse_principal_envelope({**base, "public_key_sha256": "not-hex"})
    with pytest.raises(PrincipalError):
        parse_principal_envelope({**base, "cnf": "bad"})
    with pytest.raises(PrincipalError):
        parse_principal_envelope({**base, "capability_refs": "bad"})
    with pytest.raises(PrincipalError):
        parse_principal_envelope({**base, "capability_refs": ["bad"]})
    with pytest.raises(PrincipalError):
        parse_principal_envelope({**base, "delegation_chain": "bad"})
    with pytest.raises(PrincipalError):
        parse_principal_envelope({**base, "delegation_chain": ["bad"]})
    with pytest.raises(PrincipalError):
        parse_principal_envelope({**base, "delegation_chain": [{"max_remaining_hops": -1}]})

    # Service component + hybrid suite parsing coverage
    svc = parse_principal_envelope(
        {
            **base,
            "actor_kind": "service_component",
            "suite": SUITE_HYBRID,
            "capability_refs": None,
            "delegation_chain": None,
        }
    )
    assert svc.actor_kind == "service_component"
    assert svc.suite == SUITE_HYBRID

    # Direct dataclass validation branches
    with pytest.raises(PrincipalError):
        PrincipalEnvelope(
            actor_kind="agent_seat",
            subject="PROJECT/seat-1",
            tenant_id="",
            suite="ed25519",
            key_id="seat-key-1",
            public_key_sha256="a" * 64,
            issued_at_ms=10,
            expires_at_ms=20,
            contract=cast(Any, "synapse.principal.v2"),
        )
    with pytest.raises(PrincipalError):
        _seat_envelope(tenant_id="bad\x00tenant")
    with pytest.raises(PrincipalError):
        _seat_envelope(issued_at_ms=-1)
    with pytest.raises(PrincipalError):
        _seat_envelope(issued_at_ms=20, expires_at_ms=10)
    with pytest.raises(PrincipalError):
        _seat_envelope(policy_generation=0)
    with pytest.raises(PrincipalError):
        _seat_envelope(intent_sha256="short")
    with pytest.raises(PrincipalError):
        _seat_envelope(adapter_ref="")
    with pytest.raises(PrincipalError):
        _seat_envelope(critical=("",))

    with pytest.raises(PrincipalError):
        DelegationLink(
            delegator_subject="PROJECT/a",
            delegator_suite="ed25519",
            delegator_key_id="k1",
            delegator_public_key_sha256="a" * 64,
            delegate_subject="PROJECT/b",
            delegate_key_id="k2",
            capability_refs=(),
            intent_sha256="not-hex",
            max_remaining_hops=0,
            issued_at_ms=10,
            expires_at_ms=20,
            signature="sig",
        )
    with pytest.raises(PrincipalError):
        DelegationLink(
            delegator_subject="PROJECT/a",
            delegator_suite="ed25519",
            delegator_key_id="k1",
            delegator_public_key_sha256="a" * 64,
            delegate_subject="PROJECT/b",
            delegate_key_id="k2",
            capability_refs=(),
            intent_sha256=None,
            max_remaining_hops=-1,
            issued_at_ms=10,
            expires_at_ms=20,
            signature="sig",
        )
    with pytest.raises(PrincipalError):
        DelegationLink(
            delegator_subject="PROJECT/a",
            delegator_suite="ed25519",
            delegator_key_id="k1",
            delegator_public_key_sha256="a" * 64,
            delegate_subject="PROJECT/b",
            delegate_key_id="k2",
            capability_refs=(),
            intent_sha256=None,
            max_remaining_hops=0,
            issued_at_ms=-1,
            expires_at_ms=20,
            signature="sig",
        )
    with pytest.raises(PrincipalError):
        DelegationLink(
            delegator_subject="PROJECT/a",
            delegator_suite="ed25519",
            delegator_key_id="k1",
            delegator_public_key_sha256="a" * 64,
            delegate_subject="PROJECT/b",
            delegate_key_id="k2",
            capability_refs=(),
            intent_sha256=None,
            max_remaining_hops=0,
            issued_at_ms=20,
            expires_at_ms=10,
            signature="sig",
        )
    with pytest.raises(PrincipalError):
        CapabilityRef(grant_id="", record_sha256="a" * 64)
    with pytest.raises(PrincipalError):
        AttemptBinding(operation_id="op-1", attempt_id="")


def test_principal_module_is_strictly_stateless_with_zero_database_imports() -> None:
    """Static AST witness: synapse.principal.v1 creates zero DB tables and zero identity store."""
    tree = ast.parse(_PRINCIPAL_SRC.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    forbidden_fragments = ("sqlite3", "persistence", "sqlcipher", "journal", "state_models")
    for mod in imported:
        for frag in forbidden_fragments:
            assert frag not in mod, f"stateless principal module must not import {mod!r}"
