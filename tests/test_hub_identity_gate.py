# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the connection-identity admission gate

from __future__ import annotations

import base64
import logging
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from replay_time import SimulatedTime
from synapse_channel.core.hub_identity_gate import (
    DEFAULT_PINNED_IDENTITY_REPLAY_CAPACITY,
    IDENTITY_BINDING_CLOSE_CODE,
    IDENTITY_PROOF_REQUIRED,
    HubIdentityGate,
)
from synapse_channel.core.identity_binding import DEFAULT_IDENTITY_REPLAY_CAPACITY
from synapse_channel.core.identity_pins import IdentityPin, IdentityPinStore
from synapse_channel.core.message_auth import (
    DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS,
    EventSignatureKey,
    EventSignatureTrustBundle,
    MessageReplayCache,
    sign_event_frame,
)

_SENDER = "SYNAPSE-CHANNEL/claude-2759"
_NOW = 1000.0


class _FakeWebSocket:
    def __init__(self) -> None:
        self.closed: tuple[int, str] | None = None

    async def close(self, *, code: int, reason: str) -> None:
        self.closed = (code, reason)


def _bundle(private_key: Ed25519PrivateKey, *, sender: str = _SENDER) -> EventSignatureTrustBundle:
    key = EventSignatureKey.from_private_key(
        key_id="k", private_key=private_key, senders=frozenset({sender})
    )
    return EventSignatureTrustBundle(
        keys={"k": key},
        replay_cache=MessageReplayCache(window_seconds=10.0, max_entries=64),
    )


def _signed_registration(
    private_key: Ed25519PrivateKey, *, sender: str = _SENDER
) -> dict[str, Any]:
    frame = {"sender": sender, "type": "heartbeat", "target": "System", "payload": "online"}
    return sign_event_frame(
        frame, key_id="k", private_key=private_key, nonce="n1", sequence=1, signed_at=_NOW
    )


def _gate(**overrides: Any) -> tuple[HubIdentityGate, list[dict[str, Any]]]:
    sent: list[dict[str, Any]] = []

    async def send_json(_ws: Any, data: dict[str, Any]) -> None:
        sent.append(data)

    def system(message: str, **fields: Any) -> dict[str, Any]:
        return {"message": message, **fields}

    kwargs: dict[str, Any] = {
        "require_identity_binding": True,
        "identity_trust_bundle": None,
        "send_json": send_json,
        "system": system,
        "clock": lambda: _NOW,
    }
    kwargs.update(overrides)
    return HubIdentityGate(**kwargs), sent


async def test_binding_off_admits_any_socket() -> None:
    gate, sent = _gate(require_identity_binding=False)
    ws = _FakeWebSocket()

    assert await gate.verify_identity(_SENDER, {"sender": _SENDER}, ws) is True
    assert ws.closed is None
    assert sent == []


async def test_valid_signed_registration_is_admitted() -> None:
    private_key = Ed25519PrivateKey.generate()
    gate, sent = _gate(identity_trust_bundle=_bundle(private_key))
    ws = _FakeWebSocket()

    assert await gate.verify_identity(_SENDER, _signed_registration(private_key), ws) is True
    assert ws.closed is None
    assert sent == []


async def test_unsigned_frame_is_refused_and_closed() -> None:
    private_key = Ed25519PrivateKey.generate()
    gate, sent = _gate(identity_trust_bundle=_bundle(private_key))
    ws = _FakeWebSocket()

    assert await gate.verify_identity(_SENDER, {"sender": _SENDER}, ws) is False
    assert ws.closed == (IDENTITY_BINDING_CLOSE_CODE, "identity binding failed")
    assert sent and sent[0]["verification_result"] == "missing_signature"


async def test_required_but_no_bundle_fails_closed() -> None:
    gate, sent = _gate(identity_trust_bundle=None)
    ws = _FakeWebSocket()

    assert await gate.verify_identity(_SENDER, {"sender": _SENDER}, ws) is False
    assert ws.closed == (IDENTITY_BINDING_CLOSE_CODE, "identity binding failed")
    assert sent and sent[0]["verification_result"] == "unknown_key"


async def test_wrong_identity_is_refused() -> None:
    private_key = Ed25519PrivateKey.generate()
    gate, sent = _gate(identity_trust_bundle=_bundle(private_key))
    ws = _FakeWebSocket()
    # Signed and claimed as a different identity than the key is bound to.
    frame = _signed_registration(private_key, sender="SYNAPSE-CHANNEL/evil")

    assert await gate.verify_identity("SYNAPSE-CHANNEL/evil", frame, ws) is False
    assert sent and sent[0]["verification_result"] == "sender_mismatch"


def _public_key_b64(private_key: Ed25519PrivateKey) -> str:
    raw = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return base64.b64encode(raw).decode("ascii")


def _tofu_registration(
    private_key: Ed25519PrivateKey,
    *,
    sender: str,
    key_id: str,
    nonce: str,
    signed_at: float = _NOW,
    include_public_key: bool = True,
) -> dict[str, Any]:
    frame: dict[str, Any] = {
        "sender": sender,
        "type": "heartbeat",
        "target": "System",
        "payload": "online",
    }
    if include_public_key:
        frame["identity_public_key"] = _public_key_b64(private_key)
    return sign_event_frame(
        frame,
        key_id=key_id,
        private_key=private_key,
        nonce=nonce,
        sequence=1,
        signed_at=signed_at,
    )


async def test_first_use_flood_does_not_lock_out_pinned_identity_or_sidecar() -> None:
    """Filling the shared first-use replay cache must not block pinned registrations."""
    alice_key = Ed25519PrivateKey.generate()
    flood_key = Ed25519PrivateKey.generate()
    pins = IdentityPinStore()
    pins.pin("PROJ/alice", key_id="k-alice", public_key=_public_key_b64(alice_key), now=_NOW)
    gate, sent = _gate(require_identity_binding=False, pin_store=pins)

    # Exhaust the shared first-use replay cache with distinct valid unpinned registrations.
    for index in range(DEFAULT_IDENTITY_REPLAY_CAPACITY):
        flood_sender = f"PROJ/flood-{index}"
        flood_frame = _tofu_registration(
            flood_key, sender=flood_sender, key_id="k-flood", nonce=f"flood-{index}"
        )
        assert await gate.verify_identity(flood_sender, flood_frame, _FakeWebSocket()) is True

    # Confirm the shared first-use cache itself is now saturated.
    overflow_ws = _FakeWebSocket()
    overflow_frame = _tofu_registration(
        flood_key, sender="PROJ/flood-overflow", key_id="k-flood", nonce="flood-overflow"
    )
    assert await gate.verify_identity("PROJ/flood-overflow", overflow_frame, overflow_ws) is False
    assert sent[-1]["verification_result"] == "replayed"

    # An honest pinned identity and its release sidecar still register cleanly.
    alice_frame = _tofu_registration(
        alice_key, sender="PROJ/alice", key_id="k-alice", nonce="alice-1", include_public_key=False
    )
    assert await gate.verify_identity("PROJ/alice", alice_frame, _FakeWebSocket()) is True

    # Replaying that pinned registration from a second socket is still refused.
    replay_ws = _FakeWebSocket()
    assert await gate.verify_identity("PROJ/alice", alice_frame, replay_ws) is False
    assert replay_ws.closed == (IDENTITY_BINDING_CLOSE_CODE, "identity pin mismatch")
    assert sent[-1]["verification_result"] == "replayed"

    sidecar_frame = _tofu_registration(
        alice_key,
        sender="PROJ/alice-release",
        key_id="k-alice",
        nonce="alice-rel-1",
        include_public_key=False,
    )
    assert await gate.verify_identity("PROJ/alice-release", sidecar_frame, _FakeWebSocket()) is True
    sidecar_replay_ws = _FakeWebSocket()
    assert (
        await gate.verify_identity("PROJ/alice-release", sidecar_frame, sidecar_replay_ws) is False
    )
    assert sent[-1]["verification_result"] == "replayed"


async def test_first_use_proof_replayed_after_pinning_is_refused() -> None:
    """Replaying the first-use registration frame after it pins a name fails as replayed."""
    bob_key = Ed25519PrivateKey.generate()
    pins = IdentityPinStore()
    gate, sent = _gate(require_identity_binding=False, pin_store=pins)

    first_frame = _tofu_registration(bob_key, sender="PROJ/bob", key_id="k-bob", nonce="bob-first")
    assert await gate.verify_identity("PROJ/bob", first_frame, _FakeWebSocket()) is True
    assert pins.pinned("PROJ/bob") is not None

    replay_ws = _FakeWebSocket()
    assert await gate.verify_identity("PROJ/bob", first_frame, replay_ws) is False
    assert replay_ws.closed == (IDENTITY_BINDING_CLOSE_CODE, "identity pin mismatch")
    assert sent[-1]["verification_result"] == "replayed"


async def test_pinned_identity_absorbs_retry_burst_and_enforces_subject_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sustained legitimate retry bursts stay admitted while replay and cap still hold."""
    clock = SimulatedTime(monkeypatch, _NOW)
    now = [_NOW]
    carol_key = Ed25519PrivateKey.generate()
    pins = IdentityPinStore()
    pins.pin("PROJ/carol", key_id="k-carol", public_key=_public_key_b64(carol_key), now=now[0])
    gate, sent = _gate(require_identity_binding=False, pin_store=pins, clock=lambda: now[0])

    # Exceed a full 10-second 50 ms owner-registration retry storm (200 attempts)
    # and verify the per-subject cache admits up to its full capacity without
    # false replay refusals, while rejecting a replay of an admitted frame.
    assert DEFAULT_PINNED_IDENTITY_REPLAY_CAPACITY >= 256
    first_frame: dict[str, Any] | None = None
    for index in range(DEFAULT_PINNED_IDENTITY_REPLAY_CAPACITY):
        frame = _tofu_registration(
            carol_key,
            sender="PROJ/carol",
            key_id="k-carol",
            nonce=f"carol-{index}",
            signed_at=now[0],
            include_public_key=False,
        )
        if first_frame is None:
            first_frame = frame
        assert await gate.verify_identity("PROJ/carol", frame, _FakeWebSocket()) is True

    assert first_frame is not None
    replay_ws = _FakeWebSocket()
    assert await gate.verify_identity("PROJ/carol", first_frame, replay_ws) is False
    assert sent[-1]["verification_result"] == "replayed"

    # One frame beyond the per-subject capacity inside the same freshness window is refused.
    overflow_frame = _tofu_registration(
        carol_key,
        sender="PROJ/carol",
        key_id="k-carol",
        nonce="carol-overflow",
        signed_at=now[0],
        include_public_key=False,
    )
    overflow_ws = _FakeWebSocket()
    assert await gate.verify_identity("PROJ/carol", overflow_frame, overflow_ws) is False
    assert overflow_ws.closed == (IDENTITY_BINDING_CLOSE_CODE, "identity pin mismatch")
    assert sent[-1]["verification_result"] == "replayed"

    # Once the freshness window advances, expired entries evict and carol registers cleanly.
    now[0] = clock.at(_NOW + DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS + 1.0)
    after_window = _tofu_registration(
        carol_key,
        sender="PROJ/carol",
        key_id="k-carol",
        nonce="carol-after-window",
        signed_at=now[0],
        include_public_key=False,
    )
    assert await gate.verify_identity("PROJ/carol", after_window, _FakeWebSocket()) is True


async def test_expired_pinned_replay_caches_are_pruned_without_dropping_live_nonces() -> None:
    """Pruning drops aged subject caches while keeping replay protection for live pinned nonces."""
    now = [_NOW]
    alice_key = Ed25519PrivateKey.generate()
    flood_key = Ed25519PrivateKey.generate()
    pins = IdentityPinStore()
    pins.pin("PROJ/alice", key_id="k-alice", public_key=_public_key_b64(alice_key), now=now[0])
    gate, sent = _gate(require_identity_binding=False, pin_store=pins, clock=lambda: now[0])

    # Register alice once at t=1000.0 (initial watermark 1010.0) and fill >4096 flood subjects.
    first_alice = _tofu_registration(
        alice_key,
        sender="PROJ/alice",
        key_id="k-alice",
        nonce="alice-t1000",
        signed_at=now[0],
        include_public_key=False,
    )
    assert await gate.verify_identity("PROJ/alice", first_alice, _FakeWebSocket()) is True
    for index in range(DEFAULT_IDENTITY_REPLAY_CAPACITY):
        flood_sender = f"PROJ/prune-{index}"
        flood_frame = _tofu_registration(
            flood_key,
            sender=flood_sender,
            key_id="k-flood",
            nonce=f"prune-{index}",
            signed_at=now[0],
        )
        assert await gate.verify_identity(flood_sender, flood_frame, _FakeWebSocket()) is True
    assert len(gate._pinned_replay) == DEFAULT_IDENTITY_REPLAY_CAPACITY + 1

    # At t=1008 alice re-registers (watermark moves to 1018; flood entries expire at 1010).
    now[0] = _NOW + 8.0
    second_alice = _tofu_registration(
        alice_key,
        sender="PROJ/alice",
        key_id="k-alice",
        nonce="alice-t1008",
        signed_at=now[0],
        include_public_key=False,
    )
    assert await gate.verify_identity("PROJ/alice", second_alice, _FakeWebSocket()) is True

    # At t=1012.0 the flood entries have aged out, while alice's t=1008.0 nonce is still live.
    now[0] = _NOW + 12.0
    third_alice = _tofu_registration(
        alice_key,
        sender="PROJ/alice",
        key_id="k-alice",
        nonce="alice-t1012",
        signed_at=now[0],
        include_public_key=False,
    )
    assert await gate.verify_identity("PROJ/alice", third_alice, _FakeWebSocket()) is True
    assert list(gate._pinned_replay) == ["PROJ/alice"]

    replay_ws = _FakeWebSocket()
    assert await gate.verify_identity("PROJ/alice", second_alice, replay_ws) is False
    assert sent[-1]["verification_result"] == "replayed"


async def test_pin_mismatch_reports_presented_key_id_and_xdg_hint(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A different machine key names both pinned and presented key ids in log and error."""
    alice_key = Ed25519PrivateKey.generate()
    other_key = Ed25519PrivateKey.generate()
    pins = IdentityPinStore()
    pins.pin("PROJ/alice", key_id="machine-aaa111", public_key=_public_key_b64(alice_key), now=_NOW)
    gate, sent = _gate(require_identity_binding=False, pin_store=pins)

    frame = _tofu_registration(
        other_key, sender="PROJ/alice", key_id="machine-bbb222", nonce="mismatch-1"
    )
    ws = _FakeWebSocket()
    with caplog.at_level(logging.WARNING, logger="synapse.hub"):
        assert await gate.verify_identity("PROJ/alice", frame, ws) is False

    assert ws.closed == (IDENTITY_BINDING_CLOSE_CODE, "identity pin mismatch")
    assert sent[-1]["verification_result"] == "unknown_key"
    assert [record.getMessage() for record in caplog.records] == [
        "identity pin refused name=PROJ/alice pinned_key=machine-aaa111 "
        "presented_key=machine-bbb222 detail=unknown_key"
    ]
    message = sent[-1]["message"]
    assert "is pinned to key machine-aaa111, not presented key machine-bbb222 (unknown_key)." in (
        message
    )
    assert "Check whether XDG_DATA_HOME selects another machine key" in message
    assert "synapse identity reclaim" in message
    assert "--expected-key-id=machine-aaa111" in message


async def test_pin_refusal_without_signature_or_blank_key_id_logs_none_and_keeps_wording(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Absent, blank, or non-string key ids log presented_key=none without mismatch wording."""
    alice_key = Ed25519PrivateKey.generate()
    pins = IdentityPinStore()
    pins.pin("PROJ/alice", key_id="machine-aaa111", public_key=_public_key_b64(alice_key), now=_NOW)
    gate, sent = _gate(require_identity_binding=False, pin_store=pins)

    cases: list[tuple[dict[str, Any], str]] = [
        ({"sender": "PROJ/alice"}, "signature missing"),
        ({"sender": "PROJ/alice", "signature": "not-a-dict"}, "signature missing"),
        ({"sender": "PROJ/alice", "signature": {"key_id": "   \t\n"}}, "unknown_key"),
        ({"sender": "PROJ/alice", "signature": {"key_id": 12345}}, "unknown_key"),
    ]
    for frame, expected_detail in cases:
        caplog.clear()
        ws = _FakeWebSocket()
        with caplog.at_level(logging.WARNING, logger="synapse.hub"):
            assert await gate.verify_identity("PROJ/alice", frame, ws) is False
        assert ws.closed == (IDENTITY_BINDING_CLOSE_CODE, "identity pin mismatch")
        assert sent[-1]["verification_result"] == expected_detail
        assert [record.getMessage() for record in caplog.records] == [
            f"identity pin refused name=PROJ/alice pinned_key=machine-aaa111 "
            f"presented_key=none detail={expected_detail}"
        ]
        message = sent[-1]["message"]
        assert (
            f"is pinned to key machine-aaa111 ({expected_detail}). "
            "Connect from the machine holding that key" in message
        )
        assert "not presented key" not in message
        assert "XDG_DATA_HOME" not in message


async def test_pin_refusal_same_key_id_and_trailing_space_are_distinguished(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Same-key failures omit mismatch wording; trailing-space keys are flagged as distinct."""
    alice_key = Ed25519PrivateKey.generate()
    long_key_id = "k" * 70
    pins = IdentityPinStore()
    pins.pin("PROJ/alice", key_id="machine-aaa111", public_key=_public_key_b64(alice_key), now=_NOW)
    pins.pin("PROJ/long", key_id=long_key_id, public_key=_public_key_b64(alice_key), now=_NOW)
    gate, sent = _gate(require_identity_binding=False, pin_store=pins)

    expired = _tofu_registration(
        alice_key,
        sender="PROJ/alice",
        key_id="machine-aaa111",
        nonce="expired-1",
        signed_at=_NOW - DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS - 5.0,
        include_public_key=False,
    )
    with caplog.at_level(logging.WARNING, logger="synapse.hub"):
        assert await gate.verify_identity("PROJ/alice", expired, _FakeWebSocket()) is False
    assert [record.getMessage() for record in caplog.records] == [
        "identity pin refused name=PROJ/alice pinned_key=machine-aaa111 "
        "presented_key=machine-aaa111 detail=expired"
    ]
    assert "not presented key" not in sent[-1]["message"]
    assert "XDG_DATA_HOME" not in sent[-1]["message"]

    caplog.clear()
    long_expired = _tofu_registration(
        alice_key,
        sender="PROJ/long",
        key_id=long_key_id,
        nonce="long-expired-1",
        signed_at=_NOW - DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS - 5.0,
        include_public_key=False,
    )
    with caplog.at_level(logging.WARNING, logger="synapse.hub"):
        assert await gate.verify_identity("PROJ/long", long_expired, _FakeWebSocket()) is False
    assert [record.getMessage() for record in caplog.records] == [
        f"identity pin refused name=PROJ/long pinned_key={long_key_id} "
        f"presented_key={'k' * 64}... detail=expired"
    ]
    assert "not presented key" not in sent[-1]["message"]

    caplog.clear()
    trailing_space = _tofu_registration(
        alice_key,
        sender="PROJ/alice",
        key_id="machine-aaa111 ",
        nonce="space-1",
        include_public_key=False,
    )
    with caplog.at_level(logging.WARNING, logger="synapse.hub"):
        assert await gate.verify_identity("PROJ/alice", trailing_space, _FakeWebSocket()) is False
    assert [record.getMessage() for record in caplog.records] == [
        r"identity pin refused name=PROJ/alice pinned_key=machine-aaa111 "
        r"presented_key=machine-aaa111\x20 detail=unknown_key"
    ]
    assert r"not presented key machine-aaa111\x20 (unknown_key)." in sent[-1]["message"]


async def test_pin_mismatch_sanitizes_and_bounds_adversarial_presented_key_id(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Control characters, whitespace, line separators, and huge key ids stay safe and bounded."""
    alice_key = Ed25519PrivateKey.generate()
    other_key = Ed25519PrivateKey.generate()
    pins = IdentityPinStore()
    pins.pin("PROJ/alice", key_id="machine-aaa111", public_key=_public_key_b64(alice_key), now=_NOW)
    gate, sent = _gate(require_identity_binding=False, pin_store=pins)

    adversarial_key_id = "\x1b[31mspoof\nfake detail=valid\u2028next"
    frame = _tofu_registration(
        other_key, sender="PROJ/alice", key_id=adversarial_key_id, nonce="adv-1"
    )
    with caplog.at_level(logging.WARNING, logger="synapse.hub"):
        assert await gate.verify_identity("PROJ/alice", frame, _FakeWebSocket()) is False
    expected_token = r"\x1b[31mspoof\nfake\x20detail=valid\u2028next"
    log_line = caplog.records[-1].getMessage()
    assert log_line.split(" ") == [
        "identity",
        "pin",
        "refused",
        "name=PROJ/alice",
        "pinned_key=machine-aaa111",
        f"presented_key={expected_token}",
        "detail=unknown_key",
    ]
    assert "\x1b" not in log_line and "\n" not in log_line and "\u2028" not in log_line
    assert f"not presented key {expected_token} (unknown_key)." in sent[-1]["message"]
    assert "\x1b" not in sent[-1]["message"] and "\n" not in sent[-1]["message"]

    caplog.clear()
    huge_key_id = "m-" + ("a" * 200)
    huge_frame = _tofu_registration(
        other_key, sender="PROJ/alice", key_id=huge_key_id, nonce="adv-2"
    )
    with caplog.at_level(logging.WARNING, logger="synapse.hub"):
        assert await gate.verify_identity("PROJ/alice", huge_frame, _FakeWebSocket()) is False
    expected_huge = "m-" + ("a" * 62) + "..."
    assert len(expected_huge) == 67
    assert f"presented_key={expected_huge} detail=unknown_key" in caplog.records[-1].getMessage()
    assert f"not presented key {expected_huge} (unknown_key)." in sent[-1]["message"]
    assert ("a" * 65) not in sent[-1]["message"]

    caplog.clear()
    expanded_key_id = "\x1b" * 20
    expanded_frame = _tofu_registration(
        other_key, sender="PROJ/alice", key_id=expanded_key_id, nonce="adv-3"
    )
    with caplog.at_level(logging.WARNING, logger="synapse.hub"):
        assert await gate.verify_identity("PROJ/alice", expanded_frame, _FakeWebSocket()) is False
    expected_expanded = (r"\x1b" * 16) + "..."
    assert len(expected_expanded) == 67
    assert (
        f"presented_key={expected_expanded} detail=unknown_key" in caplog.records[-1].getMessage()
    )
    assert f"not presented key {expected_expanded} (unknown_key)." in sent[-1]["message"]


@pytest.mark.parametrize("signature", ["not-a-mapping", ["key_id", "k"], 7])
async def test_an_unpinned_registration_whose_signature_is_not_a_mapping_proves_nothing(
    signature: object,
) -> None:
    """A present but non-mapping signature is no proof: classic admission, or a refusal.

    It never reaches the self-contained verification, so nothing is pinned, and a hub
    that requires a proof refuses it as unproven rather than failing on its shape.
    """
    carol_key = Ed25519PrivateKey.generate()
    frame = {
        "sender": "PROJ/carol",
        "identity_public_key": _public_key_b64(carol_key),
        "signature": signature,
    }
    pins = IdentityPinStore()
    gate, sent = _gate(require_identity_binding=False, pin_store=pins)
    ws = _FakeWebSocket()
    assert await gate.verify_identity("PROJ/carol", frame, ws) is True
    assert ws.closed is None and sent == []
    assert pins.pinned("PROJ/carol") is None

    strict, strict_sent = _gate(
        require_identity_binding=False, pin_store=pins, require_identity_proof=lambda: True
    )
    strict_ws = _FakeWebSocket()
    assert await strict.verify_identity("PROJ/carol", frame, strict_ws) is False
    assert strict_ws.closed == (IDENTITY_BINDING_CLOSE_CODE, "identity proof required")
    assert strict_sent[-1]["verification_result"] == IDENTITY_PROOF_REQUIRED
    assert pins.pinned("PROJ/carol") is None


async def test_a_literal_backslash_renders_apart_from_an_escape(
    caplog: pytest.LogCaptureFixture,
) -> None:
    r"""The rendering is one-to-one: a literal backslash doubles, so ``\x20`` is not a space."""
    alice_key = Ed25519PrivateKey.generate()
    other_key = Ed25519PrivateKey.generate()
    pins = IdentityPinStore()
    pins.pin("PROJ/alice", key_id="machine-aaa111", public_key=_public_key_b64(alice_key), now=_NOW)
    gate, sent = _gate(require_identity_binding=False, pin_store=pins)

    rendered: dict[str, str] = {}
    for index, key_id in enumerate(("k\\x20z", "k z", "a\\b", "\\" * 40)):
        frame = _tofu_registration(
            other_key, sender="PROJ/alice", key_id=key_id, nonce=f"backslash-{index}"
        )
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="synapse.hub"):
            assert await gate.verify_identity("PROJ/alice", frame, _FakeWebSocket()) is False
        line = caplog.records[-1].getMessage()
        token = line.split(" presented_key=", 1)[1].split(" detail=", 1)[0]
        assert f"not presented key {token} (unknown_key)." in sent[-1]["message"]
        rendered[key_id] = token

    assert rendered["k\\x20z"] == r"k\\x20z"
    assert rendered["k z"] == r"k\x20z"
    assert rendered["k\\x20z"] != rendered["k z"]
    assert rendered["a\\b"] == r"a\\b"
    assert rendered["\\" * 40] == "\\" * 64 + "..."  # doubled, then bounded


async def test_corrupt_pinned_public_key_fails_closed_as_unknown_key() -> None:
    """An undecodable base64 public key returned by a pin store is refused as unknown_key."""

    class _CorruptPinStore(IdentityPinStore):
        def pinned(self, name: str) -> IdentityPin | None:
            if name == "PROJ/alice":
                return IdentityPin(
                    key_id="k-alice",
                    public_key="%%%not-valid-base64%%%",
                    pinned_at=_NOW,
                )
            return super().pinned(name)

    alice_key = Ed25519PrivateKey.generate()
    gate, sent = _gate(
        require_identity_binding=False,
        pin_store=_CorruptPinStore(),
        clock=lambda: _NOW,
    )
    frame = _tofu_registration(
        alice_key,
        sender="PROJ/alice",
        key_id="k-alice",
        nonce="corrupt-pin-1",
        signed_at=_NOW,
        include_public_key=False,
    )

    assert await gate.verify_identity("PROJ/alice", frame, _FakeWebSocket()) is False
    assert sent[-1]["verification_result"] == "unknown_key"
