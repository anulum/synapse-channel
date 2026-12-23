# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li — serving half of cross-hub dead-letter forwarding (the receiver)

from __future__ import annotations

import asyncio
import ssl
import subprocess
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from websockets.asyncio.client import ClientConnection, connect

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import read_json, read_until_type, running_hub, send_json
from multihub_tls_helpers import certificate_authority, issue_identity
from synapse_channel.core.dead_letter_forwarding import FORWARDING_FIELD, forwarding_notice
from synapse_channel.core.dead_letter_forwarding_transport import forward_dead_letter
from synapse_channel.core.federation import FederationBundle, FederationPeer, ScopeGrant
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.multihub_serving import (
    MultiHubServingGrant,
    MultiHubServingPolicy,
    live_peer_certificate_der,
)
from synapse_channel.core.namespace_ownership import NamespaceOwnership
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.tls import (
    MTLSPeerTrustBundle,
    MTLSTrustedPeer,
    build_server_ssl_context,
    certificate_sha256_pin,
)

_TYPE = MessageType.DEAD_LETTER_FORWARDING
_NAMESPACE = "OWNED"
_TARGET = "OWNED/reader"
_OWNER = "syn-owner"
_ORIGIN = "syn-edge"
_DOMAIN = "domain-edge"
_KEY = "OWNED:main:2026-06"


def _pointer(target: str = _TARGET, count: int = 2) -> dict[str, Any]:
    """The honesty-bound pointer an origin hub forwards for a blackholed target."""
    return forwarding_notice(target, count, origin_hub_id=_ORIGIN, owner_hub_id=_OWNER)


# --- serving over real sockets -----------------------------------------------------------


def _write_peer_cert(tmp_path: Path) -> tuple[str, bytes]:
    """Write a self-signed peer certificate; return its pin and live DER bytes."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    certfile = tmp_path / "peer-cert.pem"
    keyfile = tmp_path / "peer-key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=peer-edge",
            "-keyout",
            str(keyfile),
            "-out",
            str(certfile),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    pin = certificate_sha256_pin(certfile)
    der = x509.load_pem_x509_certificate(certfile.read_bytes()).public_bytes(
        serialization.Encoding.DER
    )
    return pin, der


def _serving_policy(
    pin: str, der: bytes | None = None, *, sender: str = "peer"
) -> MultiHubServingPolicy:
    """Build a serving policy trusting ``sender`` as the forwarding peer for the namespace."""
    return MultiHubServingPolicy(
        federation=FederationBundle(
            [
                FederationPeer(
                    domain_id=_DOMAIN,
                    namespaces=frozenset({_NAMESPACE}),
                    certificate_pins=frozenset({pin}),
                    signing_key_ids=frozenset({_KEY}),
                    scope_grants=(ScopeGrant(verb="release", namespace=_NAMESPACE),),
                )
            ]
        ),
        mtls=MTLSPeerTrustBundle(
            peers={
                _DOMAIN: MTLSTrustedPeer(
                    peer_id=_DOMAIN,
                    certificate_pins=frozenset({pin}),
                    signing_key_ids=frozenset({_KEY}),
                    projects=frozenset({_NAMESPACE}),
                )
            }
        ),
        grants={
            sender: MultiHubServingGrant(
                domain_id=_DOMAIN, namespace=_NAMESPACE, signing_key_id=_KEY
            )
        },
        clock=lambda: 0.0,
        cert_source=live_peer_certificate_der if der is None else lambda _websocket: der,
    )


def _owns() -> NamespaceOwnership:
    """An ownership map under which the owning hub authoritatively owns the namespace."""
    return NamespaceOwnership(owners={_NAMESPACE: _OWNER}, local_hub_id=_OWNER)


@asynccontextmanager
async def _connect(
    uri: str, name: str, *, ssl_context: ssl.SSLContext | None = None
) -> AsyncIterator[ClientConnection]:
    """Register a client and close its socket when the fixture exits."""
    async with connect(uri, ssl=ssl_context) as websocket:
        await read_until_type(websocket, MessageType.WELCOME)
        await send_json(websocket, sender=name, type=MessageType.HEARTBEAT)
        await read_until_type(websocket, MessageType.PRESENCE_UPDATE)
        yield websocket


async def test_an_authorised_forwarding_is_recorded_and_broadcast(tmp_path: Path) -> None:
    pin, der = _write_peer_cert(tmp_path)
    store = EventStore(tmp_path / "events.db")
    hub = SynapseHub(
        hub_id=_OWNER,
        multihub_serving_policy=_serving_policy(pin, der),
        namespace_ownership=_owns(),
        journal=store,
    )
    async with running_hub(hub) as (_, uri):
        async with _connect(uri, "watcher") as watcher:
            async with _connect(uri, "peer") as peer:
                await send_json(peer, sender="peer", type=_TYPE, **{FORWARDING_FIELD: _pointer()})
                broadcast = await read_until_type(watcher, _TYPE)
    # The owning hub's operators learn of the gap the peer reported.
    assert broadcast["forwarding_target"] == _TARGET
    assert broadcast["forwarding_count"] == 2
    assert broadcast["origin_hub_id"] == _ORIGIN
    assert _TARGET in broadcast["payload"]
    # The inbound side of the two-hub audit trail: direction 'in', naming the verified peer.
    audit = [e.payload for e in store.read_all() if e.kind == EventKind.DEAD_LETTER_FORWARDING]
    store.close()
    assert audit == [
        {
            "target": _TARGET,
            "count": 2,
            "origin_hub_id": _ORIGIN,
            "owner_hub_id": _OWNER,
            "direction": "in",
            "peer": "peer",
        }
    ]


async def test_the_real_transport_reaches_a_running_owner_hub(tmp_path: Path) -> None:
    # The default connector over a real socket: forward_dead_letter carries the pointer to a
    # running owner hub, which authorises, journals, and broadcasts it — proving the whole wire path
    # end to end without a mutual-TLS handshake.
    pin, der = _write_peer_cert(tmp_path)
    store = EventStore(tmp_path / "events.db")
    hub = SynapseHub(
        hub_id=_OWNER,
        multihub_serving_policy=_serving_policy(pin, der, sender=_ORIGIN),
        namespace_ownership=_owns(),
        journal=store,
    )
    async with running_hub(hub) as (_, uri):
        async with _connect(uri, "watcher") as watcher:
            await forward_dead_letter(
                _pointer(), uri=uri, local_id=_ORIGIN
            )  # real default connector
            broadcast = await read_until_type(watcher, _TYPE)
    assert broadcast["forwarding_target"] == _TARGET
    assert broadcast["origin_hub_id"] == _ORIGIN
    audit = [e.payload for e in store.read_all() if e.kind == EventKind.DEAD_LETTER_FORWARDING]
    store.close()
    assert audit[0]["direction"] == "in"
    assert audit[0]["peer"] == _ORIGIN


async def test_a_forwarding_from_an_unauthorised_peer_is_dropped(tmp_path: Path) -> None:
    pin, der = _write_peer_cert(tmp_path)
    store = EventStore(tmp_path / "events.db")
    # The policy trusts "peer"; an unknown sender is not authorised to forward.
    hub = SynapseHub(
        hub_id=_OWNER,
        multihub_serving_policy=_serving_policy(pin, der, sender="peer"),
        namespace_ownership=_owns(),
        journal=store,
    )
    async with running_hub(hub) as (_, uri):
        async with _connect(uri, "watcher") as watcher:
            async with _connect(uri, "impostor") as impostor:
                await send_json(
                    impostor, sender="impostor", type=_TYPE, **{FORWARDING_FIELD: _pointer()}
                )
                # A benign chat after the dropped forward is the sync point: once it is broadcast,
                # the forward ahead of it on the same socket has already been handled (and dropped).
                await send_json(impostor, sender="impostor", type="chat", payload="ping")
                await read_until_type(watcher, "chat")
    assert [e for e in store.read_all() if e.kind == EventKind.DEAD_LETTER_FORWARDING] == []
    store.close()


@asynccontextmanager
async def _forwarding_connections(
    tmp_path: Path,
    *,
    ownership: NamespaceOwnership | None,
    granted_sender: str | None = "peer",
    journal: EventStore | None = None,
) -> AsyncIterator[tuple[ClientConnection, ClientConnection]]:
    """Yield an observer and a certificate-bearing peer on an isolated TLS Hub."""
    ca_key, ca_cert = certificate_authority("forwarding test CA")
    material = ca_cert.public_bytes(serialization.Encoding.PEM)
    server = issue_identity(tmp_path, "owner", ca_key=ca_key, ca_cert=ca_cert, server=True)
    peer = issue_identity(tmp_path, "peer", ca_key=ca_key, ca_cert=ca_cert)
    server_context = build_server_ssl_context(
        certfile=server.cert, keyfile=server.key, client_ca_data=material
    )
    assert server_context is not None
    observer_context = ssl.create_default_context(cadata=material.decode("ascii"))
    peer_context = ssl.create_default_context(cadata=material.decode("ascii"))
    peer_context.load_cert_chain(peer.cert, peer.key)
    policy = (
        None
        if granted_sender is None
        else _serving_policy(certificate_sha256_pin(peer.cert), sender=granted_sender)
    )
    hub = SynapseHub(
        hub_id=_OWNER,
        multihub_serving_policy=policy,
        namespace_ownership=ownership,
        journal=journal,
    )
    async with (
        running_hub(hub, ssl_context=server_context) as (_, uri),
        _connect(uri, "watcher", ssl_context=observer_context) as watcher,
        _connect(uri, "peer", ssl_context=peer_context) as sender,
    ):
        yield watcher, sender


async def _send_forwarding_and_collect(
    watcher: ClientConnection, peer: ClientConnection, *, include_pointer: bool = True
) -> list[dict[str, Any]]:
    """Capture every notice received before a later chat on the same sender socket."""
    fields = {FORWARDING_FIELD: _pointer()} if include_pointer else {}
    await send_json(peer, sender="peer", type=_TYPE, **fields)
    marker = "forwarding observation complete"
    await send_json(peer, sender="peer", type=MessageType.CHAT, payload=marker)
    notices: list[dict[str, Any]] = []
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        while True:
            message = await read_json(watcher)
            if message.get("type") == _TYPE:
                notices.append(message)
            if message.get("type") == MessageType.CHAT and message.get("payload") == marker:
                return notices


async def test_a_hub_with_no_serving_policy_drops_the_forwarding(tmp_path: Path) -> None:
    """A Hub without grants leaves the observer and durable audit empty."""
    with EventStore(tmp_path / "events.db") as store:
        async with _forwarding_connections(
            tmp_path, ownership=_owns(), granted_sender=None, journal=store
        ) as (watcher, peer):
            assert await _send_forwarding_and_collect(watcher, peer) == []
            assert not any(
                event.kind == EventKind.DEAD_LETTER_FORWARDING for event in store.read_all()
            )


async def test_a_refused_peer_is_dropped(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A connected TLS peer needs its own forwarding grant."""
    async with _forwarding_connections(
        tmp_path, ownership=_owns(), granted_sender="someone-else"
    ) as (watcher, peer):
        assert await _send_forwarding_and_collect(watcher, peer) == []
    assert "Refused dead-letter forwarding from unauthorised peer 'peer'" in caplog.text


async def test_a_pointer_for_an_unowned_namespace_is_dropped(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """An enrolled peer's notice stays with the Hub that owns the namespace."""
    elsewhere = NamespaceOwnership(owners={_NAMESPACE: "another-hub"}, local_hub_id=_OWNER)
    async with _forwarding_connections(tmp_path, ownership=elsewhere) as (watcher, peer):
        assert await _send_forwarding_and_collect(watcher, peer) == []
    assert "namespace 'OWNED' is not owned here" in caplog.text


async def test_a_forwarding_with_no_ownership_map_is_dropped(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """An enrolled peer's notice is refused if local ownership is unavailable."""
    async with _forwarding_connections(tmp_path, ownership=None) as (watcher, peer):
        assert await _send_forwarding_and_collect(watcher, peer) == []
    assert "namespace 'OWNED' is not owned here" in caplog.text


async def test_a_malformed_frame_is_dropped(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """An incomplete notice from the TLS peer reaches the wire validation."""
    async with _forwarding_connections(tmp_path, ownership=_owns()) as (watcher, peer):
        assert await _send_forwarding_and_collect(watcher, peer, include_pointer=False) == []
    assert "Dropped malformed dead-letter forwarding from peer 'peer'" in caplog.text


async def test_without_a_journal_the_operators_are_still_told(tmp_path: Path) -> None:
    """An observer receives the verified notice when the Hub runs without a journal."""
    async with _forwarding_connections(tmp_path, ownership=_owns()) as (watcher, peer):
        (notice,) = await _send_forwarding_and_collect(watcher, peer)
    assert notice["forwarding_target"] == _TARGET
    assert notice["forwarding_count"] == 2
    assert notice["origin_hub_id"] == _ORIGIN
