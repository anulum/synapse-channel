# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the agent client signs its registration under identity binding

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from websockets.asyncio.client import connect
from websockets.asyncio.server import ServerConnection, serve

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import running_hub
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.hub_identity_gate import IDENTITY_BINDING_CLOSE_CODE
from synapse_channel.core.identity_binding import verify_registration
from synapse_channel.core.identity_keys import generate_signing_key, write_signing_key
from synapse_channel.core.message_auth import (
    EventSignatureKey,
    EventSignatureTrustBundle,
    MessageReplayCache,
    SignedEventVerificationResult,
)
from synapse_channel.core.protocol import MessageType
from synapse_channel.machine_identity import MACHINE_KEY_ID_PREFIX

_SENDER = "proj/claude"
_KEY_ID = "k"


async def _heartbeat(agent: SynapseAgent, *, registration: bool = True) -> dict[str, Any]:
    """Read the envelope the agent actually sends over a local WebSocket."""
    received: asyncio.Future[str | bytes] = asyncio.get_running_loop().create_future()

    async def capture(peer: ServerConnection) -> None:
        received.set_result(await peer.recv())

    async with serve(capture, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with connect(f"ws://127.0.0.1:{port}") as connection:
            agent.transport.attach(connection)
            try:
                if registration:
                    await agent.send_message(
                        MessageType.HEARTBEAT, target="System", payload="online", sign_identity=True
                    )
                else:
                    await agent.send_message(
                        MessageType.HEARTBEAT, target="System", payload="online"
                    )
                frame = json.loads(await asyncio.wait_for(received, timeout=HANG_GUARD_SECONDS))
            finally:
                agent.transport.connection = None
    assert isinstance(frame, dict)
    assert frame["type"] == MessageType.HEARTBEAT
    return frame


def _bundle(private_key: Ed25519PrivateKey) -> EventSignatureTrustBundle:
    key = EventSignatureKey.from_private_key(
        key_id=_KEY_ID, private_key=private_key, senders=frozenset({_SENDER})
    )
    return EventSignatureTrustBundle(
        keys={_KEY_ID: key},
        replay_cache=MessageReplayCache(window_seconds=30.0, max_entries=64),
    )


def _binding_hub(private_key: Ed25519PrivateKey) -> SynapseHub:
    return SynapseHub(
        hub_id="idb", identity_trust_bundle=_bundle(private_key), require_identity_binding=True
    )


async def test_registration_heartbeat_is_identity_signed(tmp_path: Path) -> None:
    key_path = tmp_path / "id.pem"
    private_key = generate_signing_key()
    write_signing_key(key_path, private_key)
    agent = SynapseAgent(
        _SENDER, uri="ws://unused", identity_key_path=str(key_path), identity_key_id=_KEY_ID
    )
    frame = await _heartbeat(agent)
    assert frame["signature"]["key_id"] == _KEY_ID
    result = verify_registration(
        frame,
        trust_bundle=_bundle(private_key),
        now=frame["signature"]["signed_at"],
        required_sender=_SENDER,
    )
    assert result is SignedEventVerificationResult.VALID


async def test_keepalive_heartbeat_is_not_identity_signed(tmp_path: Path) -> None:
    key_path = tmp_path / "id.pem"
    write_signing_key(key_path, generate_signing_key())
    agent = SynapseAgent(
        _SENDER, uri="ws://unused", identity_key_path=str(key_path), identity_key_id=_KEY_ID
    )
    assert "signature" not in await _heartbeat(agent, registration=False)


async def test_opted_out_agent_signs_nothing() -> None:
    agent = SynapseAgent(_SENDER, uri="ws://unused", machine_identity=False)
    assert "signature" not in await _heartbeat(agent)


async def test_agent_presents_the_machine_identity_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plain construction signs with the zero-config machine key.

    This is the zero-config signing contract behind incident 2026-07-10T1603: `arm`
    pinned a name and every other verb — none of which wired the machine
    identity — was then refused with `signature missing`. The default makes
    every verb that builds an agent sign uniformly, so the lockout class
    cannot recur through a forgotten call site.
    """
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    agent = SynapseAgent(_SENDER, uri="ws://unused")
    frame = await _heartbeat(agent)
    assert frame["signature"]["key_id"].startswith(MACHINE_KEY_ID_PREFIX)


async def test_an_explicit_key_wins_over_the_machine_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    key_path = tmp_path / "explicit.pem"
    write_signing_key(key_path, generate_signing_key())
    agent = SynapseAgent(
        _SENDER, uri="ws://unused", identity_key_path=str(key_path), identity_key_id=_KEY_ID
    )
    frame = await _heartbeat(agent)
    assert frame["signature"]["key_id"] == _KEY_ID


def test_core_only_default_degrades_to_unsigned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the cryptography extra, the default construction stays unsigned.

    The 0.99.1 regression class: the machine-identity default must never turn
    a core-only install into a crash — resolution degrades to nothing and the
    agent behaves exactly like an opted-out one.
    """
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    for name in list(sys.modules):
        if name == "cryptography" or name.startswith("cryptography."):
            monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "cryptography", None)

    agent = SynapseAgent(_SENDER, uri="ws://unused")

    assert agent.signing.has_identity_key is False
    assert agent.signing.identity_key_id == ""


async def test_keyed_agent_is_admitted_by_a_binding_hub_end_to_end(tmp_path: Path) -> None:
    key_path = tmp_path / "id.pem"
    private_key = generate_signing_key()
    write_signing_key(key_path, private_key)
    async with running_hub(_binding_hub(private_key)) as (hub, uri):
        agent = SynapseAgent(
            _SENDER,
            uri=uri,
            verbose=False,
            identity_key_path=str(key_path),
            identity_key_id=_KEY_ID,
        )
        task = asyncio.create_task(agent.connect())
        try:
            assert await agent.wait_until_ready(HANG_GUARD_SECONDS)
            # Give the signed registration a moment to bind, then confirm the roster.
            for _ in range(30):
                if _SENDER in hub.online_agents():
                    break
                await asyncio.sleep(0.05)
            assert _SENDER in hub.online_agents()
        finally:
            agent.running = False
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_unsigned_agent_is_refused_by_a_binding_hub_end_to_end(tmp_path: Path) -> None:
    private_key = generate_signing_key()
    async with running_hub(_binding_hub(private_key)) as (hub, uri):
        agent = SynapseAgent(_SENDER, uri=uri, verbose=False, machine_identity=False)
        await asyncio.wait_for(agent.connect(), timeout=HANG_GUARD_SECONDS)

        assert agent.last_close_code == IDENTITY_BINDING_CLOSE_CODE
        assert _SENDER not in hub.online_agents()
