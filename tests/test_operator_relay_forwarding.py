# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — dedicated tests for the origin half of the operator relay

from __future__ import annotations

import ssl
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from cryptography.hazmat.primitives import serialization
from websockets.asyncio.client import connect

from hub_e2e_helpers import read_until_type, running_hub, send_json
from multihub_tls_helpers import certificate_authority, issue_identity
from synapse_channel.core import operator_relay_forwarding as orf
from synapse_channel.core.acl import OPERATOR_RELAY, AclPolicy, AclRule
from synapse_channel.core.federation import FederationBundle, FederationPeer, ScopeGrant
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import RELAY_DIRECTION_IN, RELAY_DIRECTION_OUT, EventKind
from synapse_channel.core.multihub_serving import MultiHubServingGrant, MultiHubServingPolicy
from synapse_channel.core.namespace_ownership import NamespaceOwnership, OwnershipDecision
from synapse_channel.core.operator_relay_routing import RelayRoute, RelayRouteKind
from synapse_channel.core.operator_relay_transport import (
    OperatorRelayPeer,
    RelayTransportError,
    parse_relay_peers,
)
from synapse_channel.core.operator_relay_wire import (
    RelayActionRequest,
    RelayActionResult,
    RelayWireError,
    decode_relay_result,
    encode_relay_request,
)
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.tls import (
    MTLSPeerTrustBundle,
    MTLSTrustedPeer,
    build_server_ssl_context,
    certificate_sha256_pin,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

_REQUEST = RelayActionRequest(
    action="force_release",
    namespace="lab-a/shared",
    task_id="t1",
    operator="alice",
    origin_hub_id="",
    reason="stuck",
    break_glass=False,
    idem_key="relay-attempt-7",
)


_RELAY_GRANT = AclPolicy(
    [AclRule(OPERATOR_RELAY, "namespace", "lab-a/shared", "", "alice may relay in lab-a")]
)
"""The origin's policy: the requester ``alice`` may relay in the request's namespace."""


def _relay_owner_policy(namespace: str, origin_id: str, pin: str) -> MultiHubServingPolicy:
    """Enrol the fixture origin certificate for release in a single namespace."""
    domain = "relay-fixture-origin"
    key_id = "relay-fixture-key"
    return MultiHubServingPolicy(
        federation=FederationBundle(
            [
                FederationPeer(
                    domain_id=domain,
                    namespaces=frozenset({namespace}),
                    certificate_pins=frozenset({pin}),
                    signing_key_ids=frozenset({key_id}),
                    scope_grants=(ScopeGrant(verb="release", namespace=namespace),),
                )
            ]
        ),
        mtls=MTLSPeerTrustBundle(
            peers={
                domain: MTLSTrustedPeer(
                    peer_id=domain,
                    certificate_pins=frozenset({pin}),
                    signing_key_ids=frozenset({key_id}),
                    projects=frozenset({namespace}),
                )
            }
        ),
        grants={
            origin_id: MultiHubServingGrant(
                domain_id=domain, namespace=namespace, signing_key_id=key_id
            )
        },
        clock=lambda: 0.0,
    )


class _Ownership(NamespaceOwnership):
    def __init__(self, owner_hub_id: str = "syn-owner") -> None:
        super().__init__(owners={"lab-a/shared": owner_hub_id}, local_hub_id="syn-origin")
        self.resolve_calls: list[tuple[str, tuple[str, ...]]] = []

    def resolve(self, namespace: str, *, asserting_hubs: Iterable[str] = ()) -> OwnershipDecision:
        hubs = tuple(asserting_hubs)
        self.resolve_calls.append((namespace, hubs))
        return super().resolve(namespace, asserting_hubs=hubs)


class _Recorder:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.relayed: list[dict[str, Any]] = []

    def system(self, text: str, **fields: Any) -> dict[str, Any]:
        return {"text": text, **fields}

    async def send_json(self, websocket: Any, payload: dict[str, Any]) -> None:
        self.sent.append(payload)


def _build(
    *,
    ownership: _Ownership | None,
    forwarder: Any,
    journal: EventStore | None = None,
    observed: Any = None,
    recorder: _Recorder,
    acl_policy: AclPolicy | None = _RELAY_GRANT,
) -> orf.OperatorRelayForwarding:
    return orf.OperatorRelayForwarding(
        namespace_ownership=ownership,
        relay_peers=None,
        relay_forwarder=forwarder,
        observed_asserting_hubs=observed,
        hub_id="syn-origin",
        journal=journal,
        send_json=recorder.send_json,
        system=recorder.system,
        acl_policy=acl_policy,
    )


async def _noop_forwarder(request: RelayActionRequest, **kwargs: Any) -> RelayActionResult:
    raise AssertionError("forwarder should not be reached in this test")


class TestProceedPaths:
    """Frames the gate lets through to the local serving handler."""

    async def test_non_relay_message_proceeds(self) -> None:
        rec = _Recorder()
        gate = _build(ownership=_Ownership(), forwarder=_noop_forwarder, recorder=rec)
        proceed = await gate.route("alice", "chat", {"namespace": "lab-a/shared"}, object())
        assert proceed is True
        assert rec.sent == []

    async def test_no_ownership_map_proceeds(self) -> None:
        rec = _Recorder()
        gate = _build(ownership=None, forwarder=_noop_forwarder, recorder=rec)
        proceed = await gate.route(
            "alice", MessageType.OPERATOR_RELAY_REQUEST, {"namespace": "lab-a/shared"}, object()
        )
        assert proceed is True

    async def test_empty_namespace_proceeds(self) -> None:
        rec = _Recorder()
        gate = _build(ownership=_Ownership(), forwarder=_noop_forwarder, recorder=rec)
        proceed = await gate.route(
            "alice", MessageType.OPERATOR_RELAY_REQUEST, {"namespace": "  "}, object()
        )
        assert proceed is True

    async def test_locally_owned_relay_proceeds(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(
            orf,
            "route_operator_relay",
            lambda decision, *, relay_peers: RelayRoute(RelayRouteKind.APPLY_LOCAL),
        )
        rec = _Recorder()
        own = _Ownership()
        gate = _build(ownership=own, forwarder=_noop_forwarder, recorder=rec)
        proceed = await gate.route(
            "alice", MessageType.OPERATOR_RELAY_REQUEST, {"namespace": "lab-a/shared"}, object()
        )
        assert proceed is True
        assert rec.sent == []
        assert own.resolve_calls == [("lab-a/shared", ())]


class TestHandledPaths:
    """Frames the gate handles itself (forward, refuse, or reject)."""

    async def test_malformed_request_is_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        peer = OperatorRelayPeer(uri="wss://owner.test", token="tok")
        monkeypatch.setattr(
            orf,
            "route_operator_relay",
            lambda d, *, relay_peers: RelayRoute(RelayRouteKind.FORWARD, peer=peer),
        )

        def _boom(data: dict[str, Any]) -> RelayActionRequest:
            raise RelayWireError("bad frame")

        monkeypatch.setattr(orf, "decode_relay_request", _boom)
        rec = _Recorder()
        gate = _build(ownership=_Ownership(), forwarder=_noop_forwarder, recorder=rec)
        proceed = await gate.route(
            "alice", MessageType.OPERATOR_RELAY_REQUEST, {"namespace": "lab-a/shared"}, object()
        )
        assert proceed is False
        assert rec.sent[0]["msg_type"] == MessageType.ERROR
        assert "Malformed operator relay request" in rec.sent[0]["text"]

    async def test_forward_relays_owner_verdict_and_audits(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        peer = OperatorRelayPeer(uri="wss://owner.test", token="tok")
        monkeypatch.setattr(
            orf,
            "route_operator_relay",
            lambda d, *, relay_peers: RelayRoute(RelayRouteKind.FORWARD, peer=peer),
        )
        monkeypatch.setattr(orf, "decode_relay_request", lambda data: _REQUEST)
        audits: list[dict[str, Any]] = []
        monkeypatch.setattr(
            orf, "record_operator_relay", lambda journal, payload: audits.append(payload)
        )
        verdict = RelayActionResult(
            applied=True,
            action="force_release",
            namespace="lab-a/shared",
            task_id="t1",
            owner_hub_id="syn-owner",
            detail="released",
        )
        forwarded: dict[str, Any] = {}

        async def _forwarder(request: RelayActionRequest, **kwargs: Any) -> RelayActionResult:
            forwarded["request"] = request
            forwarded["kwargs"] = kwargs
            return verdict

        rec = _Recorder()
        with EventStore(":memory:") as journal:
            gate = _build(
                ownership=_Ownership(),
                forwarder=_forwarder,
                journal=journal,
                observed=lambda ns: ["syn-observer"],
                recorder=rec,
            )
            proceed = await gate.route(
                "alice", MessageType.OPERATOR_RELAY_REQUEST, {"namespace": "lab-a/shared"}, object()
            )
        assert proceed is False
        # The forwarded request carries this hub's id as its origin.
        assert forwarded["request"].origin_hub_id == "syn-origin"
        assert forwarded["request"].idem_key == "relay-attempt-7"
        assert forwarded["kwargs"]["uri"] == "wss://owner.test"
        assert forwarded["kwargs"]["token"] == "tok"
        assert rec.sent[0]["msg_type"] == MessageType.OPERATOR_RELAY_RESULT
        assert audits[0]["direction"] == RELAY_DIRECTION_OUT
        assert audits[0]["applied"] is True

    async def test_invalid_forward_route_without_a_peer_fails_closed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            orf,
            "route_operator_relay",
            lambda d, *, relay_peers: RelayRoute(RelayRouteKind.FORWARD),
        )
        monkeypatch.setattr(orf, "decode_relay_request", lambda data: _REQUEST)
        rec = _Recorder()
        gate = _build(ownership=_Ownership(), forwarder=_noop_forwarder, recorder=rec)
        proceed = await gate.route(
            "alice", MessageType.OPERATOR_RELAY_REQUEST, {"namespace": "lab-a/shared"}, object()
        )
        assert proceed is False
        assert rec.sent[0]["detail"] == "relay route has no configured peer"

    async def test_forward_passes_a_configured_secure_connector(self, tmp_path: Path) -> None:
        """Apply a release through a pinned, client-authenticated relay and audit both sides."""
        namespace = "RELAYTEST"
        origin_id, owner_id = "syn-origin", "syn-owner"
        holder = f"{namespace}/holder"
        request = replace(_REQUEST, action="release", namespace=namespace, origin_hub_id=origin_id)
        ca_key, ca_cert = certificate_authority("operator relay test CA")
        ca_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
        owner_tls = issue_identity(tmp_path, "owner", ca_key=ca_key, ca_cert=ca_cert, server=True)
        origin_tls = issue_identity(tmp_path, "origin", ca_key=ca_key, ca_cert=ca_cert)
        owner_context = build_server_ssl_context(
            certfile=owner_tls.cert, keyfile=owner_tls.key, client_ca_data=ca_pem
        )
        assert owner_context is not None
        holder_context = ssl.create_default_context(cadata=ca_pem.decode("ascii"))
        owners = {namespace: owner_id}
        origin_db, owner_db = tmp_path / "origin.db", tmp_path / "owner.db"
        with EventStore(owner_db) as owner_journal, EventStore(origin_db) as origin_journal:
            owner = SynapseHub(
                hub_id=owner_id,
                journal=owner_journal,
                namespace_ownership=NamespaceOwnership(owners=owners, local_hub_id=owner_id),
                multihub_serving_policy=_relay_owner_policy(
                    namespace, origin_id, certificate_sha256_pin(origin_tls.cert)
                ),
            )
            async with (
                running_hub(owner, ssl_context=owner_context) as (_, owner_uri),
                connect(owner_uri, ssl=holder_context) as holder_socket,
            ):
                await read_until_type(holder_socket, MessageType.WELCOME)
                await send_json(
                    holder_socket, sender=holder, type=MessageType.CLAIM, task_id=request.task_id
                )
                granted = await read_until_type(holder_socket, MessageType.CLAIM_GRANTED)
                assert granted["task_id"] == request.task_id
                peers = parse_relay_peers(
                    [f"{owner_id}={owner_uri}"],
                    pins={owner_id: certificate_sha256_pin(owner_tls.cert)},
                    client_certificate_file=str(origin_tls.cert),
                    client_key_file=str(origin_tls.key),
                )
                origin = SynapseHub(
                    hub_id=origin_id,
                    journal=origin_journal,
                    namespace_ownership=NamespaceOwnership(owners=owners, local_hub_id=origin_id),
                    relay_peers=peers,
                    acl_policy=AclPolicy([AclRule(OPERATOR_RELAY, "namespace", namespace)]),
                )
                async with running_hub(origin) as (_, origin_uri), connect(origin_uri) as operator:
                    await read_until_type(operator, MessageType.WELCOME)
                    await send_json(
                        operator,
                        sender=request.operator,
                        type=MessageType.OPERATOR_RELAY_REQUEST,
                        **encode_relay_request(request),
                    )
                    reply = decode_relay_result(
                        await read_until_type(operator, MessageType.OPERATOR_RELAY_RESULT)
                    )
                    assert reply.applied is True
                    assert reply.owner_hub_id == owner_id
                    assert reply.task_id == request.task_id
                    assert request.task_id not in owner.state.claims

        with EventStore(owner_db) as owner_journal, EventStore(origin_db) as origin_journal:
            (outbound,) = (
                e.payload for e in origin_journal.read_all() if e.kind == EventKind.OPERATOR_RELAY
            )
            (inbound,) = (
                e.payload for e in owner_journal.read_all() if e.kind == EventKind.OPERATOR_RELAY
            )
        assert (outbound["direction"], outbound["owner_hub_id"]) == (RELAY_DIRECTION_OUT, owner_id)
        assert (inbound["direction"], inbound["peer"]) == (RELAY_DIRECTION_IN, origin_id)
        assert inbound["previous_owner"] == holder
        assert (inbound["task_id"], inbound["operator"]) == (request.task_id, request.operator)
        assert outbound["detail"] == inbound["detail"] == reply.detail

    async def test_forward_transport_failure_fails_closed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        peer = OperatorRelayPeer(uri="wss://owner.test")
        monkeypatch.setattr(
            orf,
            "route_operator_relay",
            lambda d, *, relay_peers: RelayRoute(RelayRouteKind.FORWARD, peer=peer),
        )
        monkeypatch.setattr(orf, "decode_relay_request", lambda data: _REQUEST)
        audits: list[dict[str, Any]] = []
        monkeypatch.setattr(
            orf, "record_operator_relay", lambda journal, payload: audits.append(payload)
        )

        async def _forwarder(request: RelayActionRequest, **kwargs: Any) -> RelayActionResult:
            raise RelayTransportError("owner unreachable")

        rec = _Recorder()
        with EventStore(":memory:") as journal:
            gate = _build(
                ownership=_Ownership(), forwarder=_forwarder, journal=journal, recorder=rec
            )
            proceed = await gate.route(
                "alice", MessageType.OPERATOR_RELAY_REQUEST, {"namespace": "lab-a/shared"}, object()
            )
        assert proceed is False
        assert rec.sent[0]["msg_type"] == MessageType.OPERATOR_RELAY_RESULT
        assert rec.sent[0]["detail"] == orf._FORWARD_FAILED
        assert audits[0]["applied"] is False

    async def test_forward_without_journal_skips_audit(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        peer = OperatorRelayPeer(uri="wss://owner.test")
        monkeypatch.setattr(
            orf,
            "route_operator_relay",
            lambda d, *, relay_peers: RelayRoute(RelayRouteKind.FORWARD, peer=peer),
        )
        monkeypatch.setattr(orf, "decode_relay_request", lambda data: _REQUEST)
        audits: list[dict[str, Any]] = []
        monkeypatch.setattr(
            orf, "record_operator_relay", lambda journal, payload: audits.append(payload)
        )
        verdict = RelayActionResult(
            applied=True,
            action="force_release",
            namespace="lab-a/shared",
            task_id="t1",
            owner_hub_id="syn-owner",
        )

        async def _forwarder(request: RelayActionRequest, **kwargs: Any) -> RelayActionResult:
            return verdict

        rec = _Recorder()
        gate = _build(ownership=_Ownership(), forwarder=_forwarder, journal=None, recorder=rec)
        await gate.route(
            "alice", MessageType.OPERATOR_RELAY_REQUEST, {"namespace": "lab-a/shared"}, object()
        )
        assert audits == []

    async def test_unrouted_owner_is_refused_with_reason(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            orf,
            "route_operator_relay",
            lambda d, *, relay_peers: RelayRoute(RelayRouteKind.REFUSE, reason="no relay route"),
        )
        monkeypatch.setattr(orf, "decode_relay_request", lambda data: _REQUEST)
        rec = _Recorder()
        own = _Ownership(owner_hub_id="syn-owner")
        gate = _build(ownership=own, forwarder=_noop_forwarder, recorder=rec)
        proceed = await gate.route(
            "alice", MessageType.OPERATOR_RELAY_REQUEST, {"namespace": "lab-a/shared"}, object()
        )
        assert proceed is False
        assert rec.sent[0]["msg_type"] == MessageType.OPERATOR_RELAY_RESULT
        assert rec.sent[0]["detail"] == "no relay route"
        assert rec.sent[0]["applied"] is False
