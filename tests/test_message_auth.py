# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for per-message authentication primitives
"""Per-message authentication primitive tests."""

from __future__ import annotations

import base64
import logging

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from replay_time import SimulatedTime
from synapse_channel.core.aef_domain import (
    AEF_LEGACY_EVENT_DOMAIN,
    AEF_STH_DOMAIN,
    aef_signature_preimage,
)
from synapse_channel.core.message_auth import (
    EVENT_SIGNATURE_VERSION,
    LEGACY_EVENT_SIGNATURE_VERSION,
    EventSignatureKey,
    EventSignatureTrustBundle,
    MessageAuthKey,
    MessageReplayCache,
    SignedEventVerificationResult,
    VerificationResult,
    canonical_event_frame,
    canonical_frame,
    sign_event_frame,
    sign_frame,
    verify_event_signature,
    verify_frame,
)
from synapse_channel.core.protocol import build_envelope


def test_canonical_frame_excludes_only_authentication_value() -> None:
    frame = build_envelope("ALPHA", "claim", target="System", task_id="T1", now=12.0)
    frame["auth"] = {
        "alg": "hmac-sha256",
        "kid": "main",
        "nonce": "n1",
        "sequence": 1,
        "timestamp": 123.0,
        "value": "signature-to-drop",
    }

    canonical = canonical_frame(frame)

    assert b"signature-to-drop" not in canonical
    assert b'"kid":"main"' in canonical
    assert b'"sequence":1' in canonical
    assert b'"sender":"ALPHA"' in canonical


def test_canonical_frame_preserves_non_mapping_authentication() -> None:
    frame = build_envelope("ALPHA", "claim", target="System", task_id="T1", now=12.0)
    frame["auth"] = "opaque"

    canonical = canonical_frame(frame)

    assert b'"auth":"opaque"' in canonical


def test_sign_and_verify_hmac_frame_records_replay_once() -> None:
    key = MessageAuthKey(key_id="main", secret=b"shared-secret", senders=frozenset({"ALPHA"}))
    replay = MessageReplayCache(window_seconds=30.0, max_entries=16)
    frame = build_envelope("ALPHA", "claim", target="System", task_id="T1", now=12.0)

    signed = sign_frame(
        frame,
        key=key,
        nonce="nonce-1",
        sequence=1,
        timestamp=100.0,
    )

    assert (
        verify_frame(
            signed,
            keys={key.key_id: key},
            replay_cache=replay,
            now=100.0,
            required_sender="ALPHA",
        )
        == VerificationResult.OK
    )
    assert (
        verify_frame(
            signed,
            keys={key.key_id: key},
            replay_cache=replay,
            now=100.0,
            required_sender="ALPHA",
        )
        == VerificationResult.REPLAYED
    )


def test_verify_frame_reports_sender_sequence_key_and_timestamp_failures() -> None:
    key = MessageAuthKey(key_id="main", secret=b"shared-secret", senders=frozenset({"ALPHA"}))
    signed = sign_frame(
        build_envelope("ALPHA", "claim", target="System", task_id="T1", now=12.0),
        key=key,
        nonce="nonce-1",
        sequence=1,
        timestamp=100.0,
    )

    assert (
        verify_frame(
            signed,
            keys={key.key_id: key},
            replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
            now=100.0,
            required_sender="BETA",
        )
        == VerificationResult.SENDER_MISMATCH
    )
    assert (
        verify_frame(
            signed | {"auth": signed["auth"] | {"sequence": 0}},
            keys={key.key_id: key},
            replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
            now=100.0,
            required_sender="ALPHA",
        )
        == VerificationResult.SEQUENCE_MISMATCH
    )
    assert (
        verify_frame(
            signed | {"auth": signed["auth"] | {"kid": "missing"}},
            keys={key.key_id: key},
            replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
            now=100.0,
            required_sender="ALPHA",
        )
        == VerificationResult.UNKNOWN_KEY
    )
    assert (
        verify_frame(
            signed,
            keys={key.key_id: key},
            replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
            now=200.0,
            required_sender="ALPHA",
        )
        == VerificationResult.EXPIRED
    )
    assert (
        verify_frame(
            signed,
            keys={key.key_id: MessageAuthKey(key_id="main", secret=b"shared-secret")},
            replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
            now=100.0,
            required_sender="ALPHA",
        )
        == VerificationResult.SENDER_MISMATCH
    )


def test_verify_frame_allows_same_sequence_when_nonce_is_new() -> None:
    key = MessageAuthKey(key_id="main", secret=b"shared-secret", senders=frozenset({"ALPHA"}))
    replay = MessageReplayCache(window_seconds=30.0, max_entries=16)
    first = sign_frame(
        build_envelope("ALPHA", "claim", target="System", task_id="T1", now=12.0),
        key=key,
        nonce="nonce-1",
        sequence=1,
        timestamp=100.0,
    )
    second = sign_frame(
        build_envelope("ALPHA", "claim", target="System", task_id="T2", now=12.0),
        key=key,
        nonce="nonce-2",
        sequence=1,
        timestamp=100.0,
    )

    assert (
        verify_frame(
            first,
            keys={key.key_id: key},
            replay_cache=replay,
            now=100.0,
            required_sender="ALPHA",
        )
        == VerificationResult.OK
    )
    assert (
        verify_frame(
            second,
            keys={key.key_id: key},
            replay_cache=replay,
            now=100.0,
            required_sender="ALPHA",
        )
        == VerificationResult.OK
    )


def test_verify_frame_rejects_future_timestamp_beyond_skew() -> None:
    key = MessageAuthKey(key_id="main", secret=b"shared-secret", senders=frozenset({"ALPHA"}))
    signed = sign_frame(
        build_envelope("ALPHA", "claim", target="System", task_id="T1", now=12.0),
        key=key,
        nonce="nonce-1",
        sequence=1,
        timestamp=102.0,
    )

    assert (
        verify_frame(
            signed,
            keys={key.key_id: key},
            replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
            now=100.0,
            required_sender="ALPHA",
        )
        == VerificationResult.EXPIRED
    )


def test_verify_frame_reports_missing_revoked_and_malformed_authentication() -> None:
    key = MessageAuthKey(key_id="main", secret=b"shared-secret", senders=frozenset({"ALPHA"}))
    signed = sign_frame(
        build_envelope("ALPHA", "claim", target="System", task_id="T1", now=12.0),
        key=key,
        nonce="nonce-1",
        sequence=1,
        timestamp=100.0,
    )
    replay = MessageReplayCache(window_seconds=30.0, max_entries=16)

    assert (
        verify_frame(
            build_envelope("ALPHA", "claim", target="System", task_id="T1", now=12.0),
            keys={key.key_id: key},
            replay_cache=replay,
            now=100.0,
            required_sender="ALPHA",
        )
        == VerificationResult.MISSING
    )
    assert (
        verify_frame(
            signed,
            keys={key.key_id: MessageAuthKey(key_id="main", secret=b"shared-secret", revoked=True)},
            replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
            now=100.0,
            required_sender="ALPHA",
        )
        == VerificationResult.REVOKED_KEY
    )
    malformed_frames = (
        signed | {"auth": signed["auth"] | {"alg": "unknown"}},
        signed | {"auth": signed["auth"] | {"timestamp": "not-a-number"}},
        signed | {"auth": signed["auth"] | {"nonce": ""}},
        signed | {"auth": signed["auth"] | {"value": ""}},
        signed | {"payload": "tampered"},
    )
    for frame in malformed_frames:
        assert (
            verify_frame(
                frame,
                keys={key.key_id: key},
                replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
                now=100.0,
                required_sender="ALPHA",
            )
            == VerificationResult.BAD_AUTHENTICATION
        )


def test_replay_cache_evicts_by_window_and_rejects_capacity_pressure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = SimulatedTime(monkeypatch, 100.0)
    cache = MessageReplayCache(window_seconds=10.0, max_entries=2)

    assert cache.remember("main", "A", "old", 1, timestamp=89.0, now=clock.at(100.0)) is False
    assert cache.remember("main", "A", "n1", 2, timestamp=99.0, now=clock.at(100.0)) is True
    assert cache.remember("main", "A", "n2", 3, timestamp=100.0, now=clock.at(100.0)) is True
    assert cache.remember("main", "A", "n1", 2, timestamp=99.0, now=clock.at(100.0)) is False
    assert cache.remember("main", "A", "n3", 4, timestamp=101.0, now=clock.at(101.0)) is False
    assert cache.remember("main", "A", "n2", 3, timestamp=100.0, now=clock.at(101.0)) is False
    assert cache.remember("main", "A", "n4", 5, timestamp=112.0, now=clock.at(112.0)) is True

    resized = MessageReplayCache(window_seconds=10.0, max_entries=3)
    assert resized.remember("main", "A", "a", 1, timestamp=100.0, now=clock.at(100.0)) is True
    assert resized.remember("main", "A", "b", 2, timestamp=100.0, now=clock.at(100.0)) is True
    assert resized.remember("main", "A", "c", 3, timestamp=100.0, now=clock.at(100.0)) is True
    resized.max_entries = 1
    assert resized.remember("main", "A", "d", 4, timestamp=100.0, now=clock.at(100.0)) is False
    assert resized.remember("main", "A", "a", 5, timestamp=100.0, now=clock.at(100.0)) is False


def test_sign_and_verify_ed25519_event_signature_with_replay_surface() -> None:
    private_key = Ed25519PrivateKey.generate()
    key = EventSignatureKey.from_private_key(
        key_id="SYNAPSE-CHANNEL:main:2026-06",
        private_key=private_key,
        senders=frozenset({"ALPHA"}),
        projects=frozenset({"SYNAPSE-CHANNEL"}),
    )
    trust = EventSignatureTrustBundle(
        keys={key.key_id: key},
        replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
    )
    frame = build_envelope(
        "ALPHA",
        "claim",
        target="System",
        task_id="T1",
        project="SYNAPSE-CHANNEL",
        now=12.0,
    )

    signed = sign_event_frame(
        frame,
        key_id=key.key_id,
        private_key=private_key,
        nonce="event-nonce-1",
        sequence=1,
        signed_at=100.0,
    )

    assert signed["signature"]["algorithm"] == "ed25519"
    assert signed["signature"]["version"] == EVENT_SIGNATURE_VERSION
    assert signed["signature"]["domain"] == str(AEF_LEGACY_EVENT_DOMAIN)
    assert (
        verify_event_signature(
            signed,
            trust_bundle=trust,
            now=100.0,
            required_sender="ALPHA",
            required_project="SYNAPSE-CHANNEL",
        )
        == SignedEventVerificationResult.VALID
    )
    assert (
        verify_event_signature(
            signed,
            trust_bundle=trust,
            now=100.0,
            required_sender="ALPHA",
            required_project="SYNAPSE-CHANNEL",
        )
        == SignedEventVerificationResult.REPLAYED
    )


def test_event_signature_v2_preimage_is_domain_separated() -> None:
    private_key = Ed25519PrivateKey.generate()
    signed = sign_event_frame(
        build_envelope("ALPHA", "claim", target="System", task_id="T1", now=12.0),
        key_id="K1",
        private_key=private_key,
        nonce="n1",
        sequence=1,
        signed_at=100.0,
    )
    signature = base64.b64decode(signed["signature"]["value"], validate=True)
    canonical = canonical_event_frame(signed)

    private_key.public_key().verify(
        signature,
        aef_signature_preimage(AEF_LEGACY_EVENT_DOMAIN, canonical),
    )
    with pytest.raises(InvalidSignature):
        private_key.public_key().verify(signature, canonical)


def test_event_signature_verifier_preserves_exact_legacy_v1_profile() -> None:
    private_key = Ed25519PrivateKey.generate()
    key = EventSignatureKey.from_private_key(
        key_id="K1",
        private_key=private_key,
        senders=frozenset({"ALPHA"}),
        projects=frozenset({"P"}),
    )
    legacy = build_envelope("ALPHA", "claim", target="System", task_id="T1", project="P", now=12.0)
    legacy["signature"] = {
        "version": LEGACY_EVENT_SIGNATURE_VERSION,
        "key_id": key.key_id,
        "algorithm": "ed25519",
        "nonce": "legacy-n1",
        "sequence": 1,
        "signed_at": 100.0,
    }
    signature = private_key.sign(canonical_event_frame(legacy))
    legacy["signature"]["value"] = base64.b64encode(signature).decode("ascii")
    trust = EventSignatureTrustBundle(
        keys={key.key_id: key},
        replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
    )

    assert (
        verify_event_signature(
            legacy,
            trust_bundle=trust,
            now=100.0,
            required_sender="ALPHA",
            required_project="P",
        )
        == SignedEventVerificationResult.VALID
    )


def test_event_signature_verifier_rejects_domain_and_version_downgrades() -> None:
    private_key = Ed25519PrivateKey.generate()
    key = EventSignatureKey.from_private_key(
        key_id="K1",
        private_key=private_key,
        senders=frozenset({"ALPHA"}),
        projects=frozenset({"P"}),
    )
    signed = sign_event_frame(
        build_envelope("ALPHA", "claim", target="System", task_id="T1", project="P", now=12.0),
        key_id=key.key_id,
        private_key=private_key,
        nonce="n1",
        sequence=1,
        signed_at=100.0,
    )

    def fresh_trust() -> EventSignatureTrustBundle:
        return EventSignatureTrustBundle(
            keys={key.key_id: key},
            replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
        )

    wrong_domain = signed | {"signature": signed["signature"] | {"domain": str(AEF_STH_DOMAIN)}}
    wrong_signature = private_key.sign(
        aef_signature_preimage(AEF_STH_DOMAIN, canonical_event_frame(wrong_domain))
    )
    wrong_domain["signature"]["value"] = base64.b64encode(wrong_signature).decode("ascii")

    invalid_domains = (
        wrong_domain,
        signed | {"signature": {k: v for k, v in signed["signature"].items() if k != "domain"}},
        signed | {"signature": signed["signature"] | {"version": LEGACY_EVENT_SIGNATURE_VERSION}},
    )
    for invalid in invalid_domains:
        assert (
            verify_event_signature(
                invalid,
                trust_bundle=fresh_trust(),
                now=100.0,
                required_sender="ALPHA",
                required_project="P",
            )
            == SignedEventVerificationResult.INVALID_DOMAIN
        )

    for bad_version in (True, "2", 3):
        invalid = signed | {"signature": signed["signature"] | {"version": bad_version}}
        assert (
            verify_event_signature(
                invalid,
                trust_bundle=fresh_trust(),
                now=100.0,
                required_sender="ALPHA",
                required_project="P",
            )
            == SignedEventVerificationResult.BAD_SIGNATURE
        )


def test_event_signature_reports_bad_signature_scope_and_revocation_failures() -> None:
    private_key = Ed25519PrivateKey.generate()
    key = EventSignatureKey.from_private_key(
        key_id="SYNAPSE-CHANNEL:main:2026-06",
        private_key=private_key,
        senders=frozenset({"ALPHA"}),
        projects=frozenset({"SYNAPSE-CHANNEL"}),
    )
    signed = sign_event_frame(
        build_envelope(
            "ALPHA",
            "claim",
            target="System",
            task_id="T1",
            project="SYNAPSE-CHANNEL",
            now=12.0,
        ),
        key_id=key.key_id,
        private_key=private_key,
        nonce="event-nonce-1",
        sequence=1,
        signed_at=100.0,
    )

    def fresh_trust(*, revoked: bool = False) -> EventSignatureTrustBundle:
        return EventSignatureTrustBundle(
            keys={key.key_id: key.with_revoked(revoked)},
            replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
        )

    assert (
        verify_event_signature(
            signed | {"task_id": "T2"},
            trust_bundle=fresh_trust(),
            now=100.0,
            required_sender="ALPHA",
            required_project="SYNAPSE-CHANNEL",
        )
        == SignedEventVerificationResult.BAD_SIGNATURE
    )
    assert (
        verify_event_signature(
            signed,
            trust_bundle=fresh_trust(),
            now=100.0,
            required_sender="BETA",
            required_project="SYNAPSE-CHANNEL",
        )
        == SignedEventVerificationResult.SENDER_MISMATCH
    )
    assert (
        verify_event_signature(
            signed,
            trust_bundle=fresh_trust(),
            now=100.0,
            required_sender="ALPHA",
            required_project="OTHER",
        )
        == SignedEventVerificationResult.PROJECT_SCOPE_MISMATCH
    )
    assert (
        verify_event_signature(
            signed,
            trust_bundle=fresh_trust(revoked=True),
            now=100.0,
            required_sender="ALPHA",
            required_project="SYNAPSE-CHANNEL",
        )
        == SignedEventVerificationResult.REVOKED_KEY
    )


def test_event_signature_reports_missing_unknown_expired_and_malformed_metadata() -> None:
    private_key = Ed25519PrivateKey.generate()
    key = EventSignatureKey.from_private_key(
        key_id="SYNAPSE-CHANNEL:main:2026-06",
        private_key=private_key,
        senders=frozenset({"ALPHA"}),
        projects=frozenset({"SYNAPSE-CHANNEL"}),
        expires_at=99.0,
    )
    signed = sign_event_frame(
        build_envelope(
            "ALPHA",
            "claim",
            target="System",
            task_id="T1",
            project="SYNAPSE-CHANNEL",
            now=12.0,
        ),
        key_id=key.key_id,
        private_key=private_key,
        nonce="event-nonce-1",
        sequence=1,
        signed_at=100.0,
    )
    trust = EventSignatureTrustBundle(
        keys={key.key_id: key},
        replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
    )

    assert b'"signature":"opaque"' in canonical_event_frame(signed | {"signature": "opaque"})
    assert (
        verify_event_signature(
            build_envelope("ALPHA", "claim", target="System", task_id="T1", now=12.0),
            trust_bundle=trust,
            now=100.0,
            required_sender="ALPHA",
            required_project="SYNAPSE-CHANNEL",
        )
        == SignedEventVerificationResult.MISSING_SIGNATURE
    )
    assert (
        verify_event_signature(
            signed | {"signature": signed["signature"] | {"key_id": "missing"}},
            trust_bundle=trust,
            now=100.0,
            required_sender="ALPHA",
            required_project="SYNAPSE-CHANNEL",
        )
        == SignedEventVerificationResult.UNKNOWN_KEY
    )
    assert (
        verify_event_signature(
            signed,
            trust_bundle=trust,
            now=100.0,
            required_sender="ALPHA",
            required_project="SYNAPSE-CHANNEL",
        )
        == SignedEventVerificationResult.EXPIRED
    )

    valid_key = EventSignatureKey(
        key_id=key.key_id,
        public_key=key.public_key,
        senders=key.senders,
        projects=key.projects,
    )
    valid_trust = EventSignatureTrustBundle(
        keys={valid_key.key_id: valid_key},
        replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
    )
    malformed_frames = (
        signed | {"signature": signed["signature"] | {"algorithm": "rsa"}},
        signed | {"signature": signed["signature"] | {"signed_at": "bad"}},
        signed | {"signature": signed["signature"] | {"sequence": 0}},
        signed | {"signature": signed["signature"] | {"signed_at": 10.0}},
        signed | {"signature": signed["signature"] | {"nonce": ""}},
        signed | {"signature": signed["signature"] | {"value": "not-base64!!"}},
    )
    expected = (
        SignedEventVerificationResult.BAD_SIGNATURE,
        SignedEventVerificationResult.BAD_SIGNATURE,
        SignedEventVerificationResult.SEQUENCE_MISMATCH,
        SignedEventVerificationResult.BAD_SIGNATURE,
        SignedEventVerificationResult.BAD_SIGNATURE,
        SignedEventVerificationResult.BAD_SIGNATURE,
    )
    for frame, result in zip(malformed_frames, expected, strict=True):
        assert (
            verify_event_signature(
                frame,
                trust_bundle=valid_trust,
                now=100.0,
                required_sender="ALPHA",
                required_project="SYNAPSE-CHANNEL",
            )
            == result
        )


def test_event_signature_enforces_key_projects_without_required_project() -> None:
    """Bare and namespaced senders enforce sender-derived and key project scope."""
    private_key = Ed25519PrivateKey.generate()
    scoped = EventSignatureKey.from_private_key(
        key_id="K-SCOPED",
        private_key=private_key,
        senders=frozenset({"ALPHA", "PROJ/bob"}),
        projects=frozenset({"SYNAPSE-CHANNEL", "PROJ"}),
    )
    wrong_scoped = EventSignatureKey.from_private_key(
        key_id="K-WRONG",
        private_key=private_key,
        senders=frozenset({"PROJ/bob"}),
        projects=frozenset({"OTHER"}),
    )
    unscoped = EventSignatureKey.from_private_key(
        key_id="K-UNSCOPED",
        private_key=private_key,
        senders=frozenset({"ALPHA", "PROJ/bob"}),
    )
    cases = (
        ("ALPHA", scoped, None, SignedEventVerificationResult.PROJECT_SCOPE_MISMATCH),
        ("ALPHA", scoped, "OTHER", SignedEventVerificationResult.PROJECT_SCOPE_MISMATCH),
        ("ALPHA", scoped, "SYNAPSE-CHANNEL", SignedEventVerificationResult.VALID),
        ("ALPHA", unscoped, "UNGRANTED", SignedEventVerificationResult.PROJECT_SCOPE_MISMATCH),
        ("ALPHA", unscoped, None, SignedEventVerificationResult.VALID),
        ("PROJ/bob", scoped, None, SignedEventVerificationResult.VALID),
        ("PROJ/bob", scoped, "PROJ", SignedEventVerificationResult.VALID),
        ("PROJ/bob", scoped, "OTHER", SignedEventVerificationResult.PROJECT_SCOPE_MISMATCH),
        ("PROJ/bob", wrong_scoped, None, SignedEventVerificationResult.PROJECT_SCOPE_MISMATCH),
        ("PROJ/bob", wrong_scoped, "OTHER", SignedEventVerificationResult.PROJECT_SCOPE_MISMATCH),
        ("PROJ/bob", wrong_scoped, "PROJ", SignedEventVerificationResult.PROJECT_SCOPE_MISMATCH),
        ("PROJ/bob", unscoped, None, SignedEventVerificationResult.VALID),
        ("PROJ/bob", unscoped, "PROJ", SignedEventVerificationResult.VALID),
        ("PROJ/bob", unscoped, "OTHER", SignedEventVerificationResult.PROJECT_SCOPE_MISMATCH),
    )
    for seq, (sender, key, project, expected) in enumerate(cases, start=1):
        trust = EventSignatureTrustBundle(
            keys={key.key_id: key},
            replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
        )
        extra: dict[str, str] = {"project": project} if project is not None else {}
        frame = sign_event_frame(
            build_envelope(sender, "claim", target="System", task_id="T1", now=12.0, **extra),
            key_id=key.key_id,
            private_key=private_key,
            nonce=f"n-{seq}",
            sequence=seq,
            signed_at=100.0,
        )
        result = verify_event_signature(
            frame, trust_bundle=trust, now=100.0, required_sender=sender
        )
        assert result is expected


def test_partial_clock_step_back_within_window_admits_frame_without_resetting_floor_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """In-window frames still pass while wall time stays behind the high-water mark."""
    key = MessageAuthKey(key_id="k1", secret=b"s" * 32, senders=frozenset({"A/one"}))
    replay = MessageReplayCache(window_seconds=30.0, max_entries=16)

    def _signed(nonce: str, sequence: int, timestamp: float) -> dict[str, object]:
        return sign_frame(
            build_envelope("A/one", "chat", payload="hi", now=timestamp),
            key=key,
            nonce=nonce,
            sequence=sequence,
            timestamp=timestamp,
        )

    assert (
        verify_frame(
            _signed("n1", 1, 1000.0),
            keys={key.key_id: key},
            replay_cache=replay,
            now=1000.0,
            required_sender="A/one",
        )
        is VerificationResult.OK
    )

    with caplog.at_level(logging.WARNING):
        assert (
            verify_frame(
                _signed("n2", 2, 968.0),
                keys={key.key_id: key},
                replay_cache=replay,
                now=995.0,
                required_sender="A/one",
            )
            is VerificationResult.EXPIRED
        )
        assert (
            verify_frame(
                _signed("n3", 3, 995.0),
                keys={key.key_id: key},
                replay_cache=replay,
                now=995.0,
                required_sender="A/one",
            )
            is VerificationResult.OK
        )
        assert (
            verify_frame(
                _signed("n4", 4, 969.0),
                keys={key.key_id: key},
                replay_cache=replay,
                now=995.0,
                required_sender="A/one",
            )
            is VerificationResult.EXPIRED
        )

    floor_warnings = [record for record in caplog.records if "replay floor" in record.getMessage()]
    assert len(floor_warnings) == 1
