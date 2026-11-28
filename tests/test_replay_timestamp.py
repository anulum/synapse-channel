# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — replay timestamps must be finite and inside the window
"""A non-finite or out-of-window time never occupies the replay cache.

A registration proof stays under replay protection: the same signed frame,
captured and sent again from another socket inside the window, is refused.
"""

from __future__ import annotations

import base64

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from synapse_channel.core.hub_identity_gate import HubIdentityGate
from synapse_channel.core.identity_pins import IdentityPinStore
from synapse_channel.core.message_auth import (
    EventSignatureKey,
    EventSignatureTrustBundle,
    MessageAuthKey,
    MessageReplayCache,
    SignedEventVerificationResult,
    VerificationResult,
    sign_event_frame,
    sign_frame,
    verify_event_signature,
    verify_frame,
)
from synapse_channel.core.protocol import build_envelope

_NOW = 1_000_000.0


def _cache(capacity: int = 8) -> MessageReplayCache:
    return MessageReplayCache(window_seconds=300.0, max_entries=capacity)


def test_nan_entries_do_not_keep_a_later_honest_frame_out() -> None:
    """Eight NaN timestamps must not fill the cache past the window."""
    cache = _cache()
    for index in range(8):
        assert (
            cache.admit("k", f"s{index}", f"n{index}", 1, timestamp=float("nan"), now=_NOW)
            is VerificationResult.EXPIRED
        )
    later = _NOW + 10_000.0
    assert cache.admit("k", "honest", "fresh-nonce", 1, timestamp=later, now=later) is None
    assert len(cache._entries) == 1
    assert (
        cache.admit("k", "s", "clock", 1, timestamp=_NOW, now=float("nan"))
        is VerificationResult.EXPIRED
    )


def test_an_out_of_window_timestamp_does_not_enter_the_cache() -> None:
    """A time outside the window is refused before it is stored."""
    cache = _cache()
    assert (
        cache.admit("k", "s", "old", 1, timestamp=_NOW - 10_000.0, now=_NOW)
        is VerificationResult.EXPIRED
    )
    assert ("k", "s", "old") not in cache._entries


def test_a_non_finite_entry_is_evicted_by_time() -> None:
    """A NaN already stored is dropped on the next time eviction."""
    cache = _cache(1)
    cache._entries[("k", "s", "planted")] = ("k", "s", "planted", float("nan"))
    assert cache.admit("k", "honest", "fresh", 1, timestamp=_NOW, now=_NOW) is None


class _CountingCache(MessageReplayCache):
    """Counts how many times a check asks the cache to admit a frame."""

    def __init__(self) -> None:
        super().__init__(window_seconds=300.0, max_entries=1)
        self.admissions = 0

    def admit(
        self,
        key_id: str,
        sender: str,
        nonce: str,
        sequence: int,
        *,
        timestamp: float,
        now: float,
    ) -> VerificationResult | None:
        self.admissions += 1
        return super().admit(key_id, sender, nonce, sequence, timestamp=timestamp, now=now)


def test_verify_frame_refuses_a_nan_timestamp_before_the_cache() -> None:
    """The frame check refuses NaN before the cache is asked to store it."""
    key = MessageAuthKey(key_id="main", secret=b"shared-secret", senders=frozenset({"ALPHA"}))
    signed = sign_frame(
        build_envelope("ALPHA", "claim", target="System", task_id="T1", now=12.0),
        key=key,
        nonce="nonce-nan",
        sequence=1,
        timestamp=float("nan"),
    )
    cache = _CountingCache()
    assert (
        verify_frame(
            signed,
            keys={key.key_id: key},
            replay_cache=cache,
            now=_NOW,
            required_sender="ALPHA",
        )
        == VerificationResult.EXPIRED
    )
    assert cache.admissions == 0
    assert cache.admit("main", "ALPHA", "other", 2, timestamp=_NOW, now=_NOW) is None


def test_verify_event_signature_refuses_a_nan_timestamp_before_the_cache() -> None:
    """The event-signature check refuses NaN before the cache is asked to store it."""
    private_key = Ed25519PrivateKey.generate()
    key = EventSignatureKey.from_private_key(
        key_id="kid",
        private_key=private_key,
        senders=frozenset({"ALPHA"}),
    )
    signed = sign_event_frame(
        build_envelope("ALPHA", "claim", target="System", task_id="T1", now=12.0),
        key_id="kid",
        private_key=private_key,
        nonce="nonce-nan",
        sequence=1,
        signed_at=float("nan"),
    )
    cache = _CountingCache()
    trust = EventSignatureTrustBundle(keys={key.key_id: key}, replay_cache=cache)
    assert (
        verify_event_signature(signed, trust_bundle=trust, now=_NOW, required_sender="ALPHA")
        is SignedEventVerificationResult.EXPIRED
    )
    assert cache.admissions == 0
    assert cache.admit("kid", "ALPHA", "other", 2, timestamp=_NOW, now=_NOW) is None


class _ExpiredCache(MessageReplayCache):
    """Reports every admission as expired, after the signature has verified."""

    def __init__(self) -> None:
        super().__init__(window_seconds=300.0, max_entries=1)

    def admit(
        self,
        key_id: str,
        sender: str,
        nonce: str,
        sequence: int,
        *,
        timestamp: float,
        now: float,
    ) -> VerificationResult | None:
        return VerificationResult.EXPIRED


def test_an_expired_admission_stays_expired_for_a_signed_event() -> None:
    """A cache that refuses for expiry is not reported as a replay."""
    private_key = Ed25519PrivateKey.generate()
    key = EventSignatureKey.from_private_key(
        key_id="kid",
        private_key=private_key,
        senders=frozenset({"ALPHA"}),
    )
    signed = sign_event_frame(
        build_envelope("ALPHA", "claim", target="System", task_id="T1", now=12.0),
        key_id="kid",
        private_key=private_key,
        nonce="nonce-fresh",
        sequence=1,
        signed_at=_NOW,
    )
    trust = EventSignatureTrustBundle(keys={key.key_id: key}, replay_cache=_ExpiredCache())
    assert (
        verify_event_signature(signed, trust_bundle=trust, now=_NOW, required_sender="ALPHA")
        is SignedEventVerificationResult.EXPIRED
    )


def _public_key(private_key: Ed25519PrivateKey) -> str:
    raw = private_key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return base64.b64encode(raw).decode("ascii")


class _Socket:
    """Record whether the gate closed this connection."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.closed = False

    async def close(self, *_args: object, **_kwargs: object) -> None:
        self.closed = True


def _registration(private_key: Ed25519PrivateKey, nonce: str, sequence: int) -> dict[str, object]:
    body = {
        "sender": "PROJ/alice",
        "type": "heartbeat",
        "payload": "online",
        "identity_public_key": _public_key(private_key),
    }
    return sign_event_frame(
        body,
        key_id="kid-alice",
        private_key=private_key,
        nonce=nonce,
        sequence=sequence,
        signed_at=_NOW,
    )


def _pinning_gate(refusals: list[tuple[str, object]]) -> HubIdentityGate:
    async def send_json(socket: _Socket, message: dict[str, object]) -> None:
        refusals.append((socket.name, message.get("verification_result")))

    return HubIdentityGate(
        require_identity_binding=False,
        identity_trust_bundle=None,
        send_json=send_json,
        system=lambda *_args, **kwargs: dict(kwargs),
        pin_store=IdentityPinStore(),
        clock=lambda: _NOW,
    )


async def test_a_captured_registration_replayed_from_another_socket_is_refused() -> None:
    """The registration that pinned a name cannot be replayed to take that name."""
    private_key = Ed25519PrivateKey.generate()
    captured = _registration(private_key, "n-1", 1)
    refusals: list[tuple[str, object]] = []
    gate = _pinning_gate(refusals)
    victim, attacker = _Socket("victim"), _Socket("attacker")

    assert await gate.verify_identity("PROJ/alice", dict(captured), victim) is True
    assert await gate.verify_identity("PROJ/alice", dict(captured), attacker) is False
    assert attacker.closed is True
    assert victim.closed is False
    assert refusals == [("attacker", "replayed")]


async def test_a_fresh_registration_of_the_pinned_key_is_still_admitted() -> None:
    """Replay protection refuses the captured frame, not the key's later proofs."""
    private_key = Ed25519PrivateKey.generate()
    refusals: list[tuple[str, object]] = []
    gate = _pinning_gate(refusals)

    first_frame = _registration(private_key, "n-1", 1)
    later_frame = _registration(private_key, "n-2", 2)
    first = await gate.verify_identity("PROJ/alice", first_frame, _Socket("a"))
    again = await gate.verify_identity("PROJ/alice", later_frame, _Socket("b"))

    assert (first, again) == (True, True)
    assert refusals == []
