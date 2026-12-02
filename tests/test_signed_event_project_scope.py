# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — signed-event project-scope regression and caller-family tests
"""Verify sender-derived project scope across live hub frames and sender-only callers."""

from __future__ import annotations

import base64
import json
import time
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from websockets.asyncio.client import connect

from hub_e2e_helpers import read_until_type, running_hub
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.hub_identity_gate import HubIdentityGate
from synapse_channel.core.identity_binding import verify_registration
from synapse_channel.core.identity_pins import IdentityPinStore
from synapse_channel.core.message_auth import (
    EventSignatureKey,
    EventSignatureTrustBundle,
    MessageReplayCache,
    SignedEventVerificationResult,
    sign_event_frame,
)
from synapse_channel.core.protected_write_current_status import ProtectedWriteCurrentStatus
from synapse_channel.core.protocol import build_envelope

_NOW = 1000.0


class _RecordingSocket:
    def __init__(self) -> None:
        self.closed: tuple[int, str] | None = None

    async def close(self, *, code: int, reason: str) -> None:
        self.closed = (code, reason)


def _pub_b64(private_key: Ed25519PrivateKey) -> str:
    raw = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )
    return base64.b64encode(raw).decode("ascii")


async def test_namespaced_agent_signed_chat_and_claim_without_project_are_accepted() -> None:
    """Real hub accepts namespaced chat/claim without ``project`` and refuses foreign scope."""
    bob_key = Ed25519PrivateKey.generate()
    alice_key = Ed25519PrivateKey.generate()
    keys = {
        "k-bob": EventSignatureKey.from_private_key(
            key_id="k-bob",
            private_key=bob_key,
            senders=frozenset({"PROJ/bob"}),
            projects=frozenset({"PROJ"}),
        ),
        "k-alice": EventSignatureKey.from_private_key(
            key_id="k-alice",
            private_key=alice_key,
            senders=frozenset({"PROJ/alice"}),
            projects=frozenset({"PROJ"}),
        ),
    }
    hub = SynapseHub(
        hub_id="scope-live",
        require_per_message_auth=True,
        signed_event_trust_bundle=EventSignatureTrustBundle(
            keys=keys,
            replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=64),
        ),
    )
    now = time.time()
    async with running_hub(hub) as (_, uri):
        async with connect(uri) as alice_ws, connect(uri) as bob_ws:
            await read_until_type(alice_ws, "welcome")
            await read_until_type(bob_ws, "welcome")
            await alice_ws.send(
                json.dumps(build_envelope("PROJ/alice", "heartbeat", target="System"))
            )
            await bob_ws.send(json.dumps(build_envelope("PROJ/bob", "heartbeat", target="System")))

            chat_no_project = sign_event_frame(
                build_envelope("PROJ/bob", "chat", target="PROJ/alice", payload="hello", now=now),
                key_id="k-bob",
                private_key=bob_key,
                nonce="chat-1",
                sequence=1,
                signed_at=now,
            )
            assert "project" not in chat_no_project
            await bob_ws.send(json.dumps(chat_no_project))
            delivered = await read_until_type(alice_ws, "chat")
            assert delivered["sender"] == "PROJ/bob"
            assert delivered["payload"] == "hello"

            claim_no_project = sign_event_frame(
                build_envelope("PROJ/bob", "claim", target="System", task_id="T-LIVE", now=now),
                key_id="k-bob",
                private_key=bob_key,
                nonce="claim-2",
                sequence=2,
                signed_at=now,
            )
            assert "project" not in claim_no_project
            await bob_ws.send(json.dumps(claim_no_project))
            granted = await read_until_type(bob_ws, "claim_granted")
            assert granted["task_id"] == "T-LIVE"

            foreign_claim = sign_event_frame(
                build_envelope(
                    "PROJ/bob",
                    "claim",
                    target="System",
                    task_id="T-SPOOF",
                    project="OTHER",
                    now=now,
                ),
                key_id="k-bob",
                private_key=bob_key,
                nonce="claim-3",
                sequence=3,
                signed_at=now,
            )
            await bob_ws.send(json.dumps(foreign_claim))
            refused = await read_until_type(bob_ws, "error")
            assert refused["verification_result"] == "project_scope_mismatch"


async def test_hub_identity_gate_sender_only_key_accepts_own_project_and_refuses_foreign() -> None:
    """Self-contained and bundle registration accept sender's own namespace and refuse foreign."""
    private_key = Ed25519PrivateKey.generate()
    sender = "PROJ/bob"
    sent: list[dict[str, Any]] = []

    async def send_json(_ws: Any, data: dict[str, Any]) -> None:
        sent.append(data)

    def system(message: str, **fields: Any) -> dict[str, Any]:
        return {"message": message, **fields}

    # Self-contained pinned registration path (ephemeral sender-only key)
    gate = HubIdentityGate(
        require_identity_binding=False,
        identity_trust_bundle=None,
        pin_store=IdentityPinStore(),
        send_json=send_json,
        system=system,
        clock=lambda: _NOW,
    )
    own_reg = sign_event_frame(
        {
            "sender": sender,
            "type": "heartbeat",
            "target": "System",
            "project": "PROJ",
            "identity_public_key": _pub_b64(private_key),
        },
        key_id="k-self",
        private_key=private_key,
        nonce="self-own",
        sequence=1,
        signed_at=_NOW,
    )
    assert await gate.verify_identity(sender, own_reg, _RecordingSocket()) is True

    foreign_reg = sign_event_frame(
        {
            "sender": sender,
            "type": "heartbeat",
            "target": "System",
            "project": "OTHER",
            "identity_public_key": _pub_b64(private_key),
        },
        key_id="k-self",
        private_key=private_key,
        nonce="self-foreign",
        sequence=2,
        signed_at=_NOW,
    )
    ws_foreign = _RecordingSocket()
    assert await gate.verify_identity(sender, foreign_reg, ws_foreign) is False
    assert sent[-1]["verification_result"] == "project_scope_mismatch"


def test_identity_binding_verify_registration_sender_only_key_project_scope() -> None:
    """``verify_registration`` accepts sender's own project on sender-only keys, refuses foreign."""
    private_key = Ed25519PrivateKey.generate()
    sender = "PROJ/bob"
    key = EventSignatureKey.from_private_key(
        key_id="k-reg", private_key=private_key, senders=frozenset({sender})
    )
    bundle = EventSignatureTrustBundle(
        keys={key.key_id: key},
        replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=16),
    )

    own = sign_event_frame(
        {"sender": sender, "type": "heartbeat", "target": "System", "project": "PROJ"},
        key_id=key.key_id,
        private_key=private_key,
        nonce="reg-own",
        sequence=1,
        signed_at=_NOW,
    )
    assert (
        verify_registration(own, trust_bundle=bundle, now=_NOW, required_sender=sender)
        is SignedEventVerificationResult.VALID
    )

    foreign = sign_event_frame(
        {"sender": sender, "type": "heartbeat", "target": "System", "project": "OTHER"},
        key_id=key.key_id,
        private_key=private_key,
        nonce="reg-foreign",
        sequence=2,
        signed_at=_NOW,
    )
    assert (
        verify_registration(foreign, trust_bundle=bundle, now=_NOW, required_sender=sender)
        is SignedEventVerificationResult.PROJECT_SCOPE_MISMATCH
    )


def test_protected_write_current_status_sender_only_key_project_scope() -> None:
    """Ed25519 current-status verifier accepts authority's own namespace and refuses foreign."""
    authority_private = Ed25519PrivateKey.generate()
    authority_key = EventSignatureKey.from_private_key(
        key_id="auth-k1",
        private_key=authority_private,
        senders=frozenset({"EXAMPLE/authority"}),
    )
    verifier = object.__new__(ProtectedWriteCurrentStatus)
    verifier._authority_key = authority_key
    verifier._response_replay = MessageReplayCache(window_seconds=30.0, max_entries=16)
    verifier._clock = lambda: _NOW
    verifier._source = {"target": "EXAMPLE/authority"}

    own_response = sign_event_frame(
        {"sender": "EXAMPLE/authority", "type": "protected_write_status", "project": "EXAMPLE"},
        key_id=authority_key.key_id,
        private_key=authority_private,
        nonce="pw-own",
        sequence=1,
        signed_at=_NOW,
    )
    verifier._verify_response(own_response)

    foreign_response = sign_event_frame(
        {"sender": "EXAMPLE/authority", "type": "protected_write_status", "project": "OTHER"},
        key_id=authority_key.key_id,
        private_key=authority_private,
        nonce="pw-foreign",
        sequence=2,
        signed_at=_NOW,
    )
    with pytest.raises(ValueError, match="current authority status signature refused"):
        verifier._verify_response(foreign_response)
