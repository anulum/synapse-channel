# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — loopback service integration with disposable journal
"""Exercise the generic transport against signed loopback clients."""

import asyncio
import base64
import json
import secrets
import time
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from websockets.asyncio.client import ClientConnection, connect

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import collect_available, read_until_type, running_hub
from synapse_channel.core.frame_signature import sign_session_frame
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.identity_binding import load_identity_trust_bundle
from synapse_channel.core.message_auth import EventSignatureTrustBundle, sign_event_frame
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.service_rpc import ServiceRouter


class Seat:
    """Temporary signed WebSocket identity."""

    meta: dict[str, Any]

    def __init__(self, name: str, kid: str) -> None:
        self.name = name
        self.kid = kid
        self.key = Ed25519PrivateKey.generate()
        self.pub = base64.b64encode(self.key.public_key().public_bytes_raw()).decode()
        self.seq = 0

    async def join(self, ws: ClientConnection, **fields: Any) -> None:
        """Bind the socket to a fresh identity; further fields go into the signed heartbeat."""
        self.ws = ws
        welcome = await read_until_type(ws, "welcome")
        self.meta = dict(
            key_id=self.kid,
            private_key=self.key,
            hub_id=welcome["hub_id"],
            session_nonce=welcome["session_nonce"],
        )
        await ws.send(
            json.dumps(
                sign_event_frame(
                    dict(
                        sender=self.name,
                        type="heartbeat",
                        target="System",
                        payload="online",
                        identity_public_key=self.pub,
                        **fields,
                    ),
                    key_id=self.kid,
                    private_key=self.key,
                    nonce=secrets.token_hex(16),
                    sequence=1,
                    signed_at=time.time(),
                )
            )
        )
        await self.send("who_request")
        await read_until_type(ws, "who_snapshot")

    async def send(self, kind: str, **fields: Any) -> dict[str, Any]:
        """Sign a new frame and return its wire fields."""
        self.seq += 1
        signed = sign_session_frame(
            dict(sender=self.name, type=kind, target="System", **fields),
            seq=self.seq,
            **self.meta,
        )
        await self.ws.send(json.dumps(signed))
        return signed

    async def read(self, kind: str) -> dict[str, Any]:
        """Read a private service response."""
        return await read_until_type(self.ws, "service." + kind)

    async def expect(self, code: str) -> None:
        """Check the refusal code."""
        result = await self.read("error")
        assert result["code"] == code, result


@pytest.mark.parametrize("strict", [True, False])
async def test_rpc(tmp_path: Path, strict: bool) -> None:
    """Check signed rpc behavior in both fleet configurations."""
    tmp = tmp_path
    a, b, c = (
        Seat("TEST/primary", "key1"),
        Seat("TEST/backup", "key2"),
        Seat("TEST/client", "key1"),
    )
    path = tmp / "bundle"
    path.write_text(
        json.dumps(
            dict(
                keys=[
                    dict(key_id=s.kid, public_key=s.pub, senders=[s.name, c.name]) for s in (a, b)
                ]
            )
        )
    )
    bundle = load_identity_trust_bundle(path)
    grants = [("sample", s.name, s.kid) for s in (a, b, c)]
    marker = secrets.token_hex(24)
    response = secrets.token_hex(24)
    control = secrets.token_hex(24)
    checkpoint = {"revision": 1}
    with closing(EventStore(tmp / "hub.db")) as store:
        hub = SynapseHub(
            hub_id="offline",
            journal=store,
            identity_pin_path=tmp / "pins.json",
            require_signed_frames=strict,
        )
        hub.services = ServiceRouter(
            hub,
            service_bundle=bundle,
            grants=grants,
        )
        async with (
            running_hub(hub) as (_, url),
            connect(url) as wa,
            connect(url) as wb,
            connect(url) as wc,
        ):
            await a.join(wa)
            await b.join(wb)
            async with connect(url) as fresh:
                await fresh.send(
                    json.dumps(
                        dict(
                            type="service.call",
                            sender=c.name,
                            prefix="sample",
                            body=marker,
                        )
                    )
                )
                assert (await read_until_type(fresh, "welcome"))["session_nonce"]
                assert (await read_until_type(fresh, "service.error"))["code"] == "UNVERIFIED"
            await c.join(wc)
            await c.send("claim", task_id=control, paths=["src"])
            await read_until_type(wc, "claim_granted")

            async def call(rid: str) -> dict[str, Any]:
                return await c.send(
                    "service.call",
                    prefix="sample",
                    method="checkpoint",
                    request_id=rid,
                    identity={"identity_posture": "operator"},
                    body={"probe": marker},
                )

            await c.send("service.call", prefix="*")
            await c.expect("INVALID_PREFIX")
            await c.send("service.call", prefix="sample")
            await c.expect("INVALID_REQUEST")
            await call("zero")
            await c.expect("SERVICE_UNAVAILABLE")
            for s in (c, a, b):
                await s.send("service.register", prefix="sample")
                if s is a:
                    await s.read("registered")
                else:
                    await s.expect("DENIED" if s is c else "PREFIX_BUSY")
            one = await call("first")
            first = await a.read("forward")
            assert first["identity"] == dict(
                bound_name=c.name, pinned_key_id=c.kid, key_source="pin"
            )
            assert first["body"] == {"probe": marker}
            await wc.send(json.dumps(one))
            await read_until_type(wc, "error")
            await call("first")
            await c.expect("DUPLICATE")
            await call("second")
            second = await a.read("forward")
            await b.send("service.reply", token_id=first["token_id"], body="invalid")
            await b.expect("INVALID_REPLY")
            for msg, rid in [(second, "second"), (first, "first")]:
                payload = {"response": response, "checkpoint": checkpoint, "rid": rid}
                await a.send("service.reply", token_id=msg["token_id"], body=payload)
                result = await c.read("result")
                assert result["request_id"] == rid and result["body"] == payload
            await a.send("service.reply", token_id=first["token_id"], body="late")
            await a.expect("INVALID_REPLY")
            async with connect(url) as wd:
                d = Seat("TEST/second", "different")
                await d.join(wd)
                await call("shared")
                left = await a.read("forward")
                await d.send(
                    "service.call",
                    prefix="sample",
                    method="checkpoint",
                    request_id="shared",
                    body={"probe": marker},
                )
                right = await a.read("forward")
                assert (
                    left["identity"]["bound_name"] == c.name
                    and right["identity"]["bound_name"] == d.name
                )
                assert left["token_id"] != right["token_id"]
                assert left["connection_tag"] == first["connection_tag"] != right["connection_tag"]
                for query in (right, left):
                    assert query["method"] == "checkpoint"
                    snapshot = checkpoint
                    await a.send(
                        "service.reply",
                        token_id=query["token_id"],
                        body={
                            "recipient": query["identity"]["bound_name"],
                            "snapshot": snapshot,
                        },
                    )
                for seat in (c, d):
                    got = await seat.read("result")
                    assert got["request_id"] == "shared"
                    assert got["body"] == {
                        "recipient": seat.name,
                        "snapshot": checkpoint,
                    }
            await call("withdraw")
            pending = await a.read("forward")
            hub.services.replace_services(None, [])
            await c.expect("SERVICE_UNAVAILABLE")
            await a.send("service.reply", token_id=pending["token_id"], body="late")
            await a.expect("INVALID_REPLY")
            hub.services.replace_services(bundle, grants)
            await b.send("service.register", prefix="sample")
            await b.read("registered")
            await call("disconnect")
            await b.read("forward")
            await wb.close()
            await c.expect("SERVICE_UNAVAILABLE")
            await a.send("service.register", prefix="sample")
            await a.read("registered")
            await call("timeout")
            await a.read("forward")
            await c.expect("TIMEOUT")
            assert not hub.services.pending
            for i in range(16):
                await call(f"bounded{i}")
                await a.read("forward")
            await call("overflow")
            await c.expect("BUSY")
            assert len(hub.services.pending) == 16
            old_socket = hub.clients.agent_sockets[c.name]
            await wc.close()
            async with asyncio.timeout(HANG_GUARD_SECONDS):
                while hub.services.pending:
                    await asyncio.sleep(0.01)
            assert hub.services.routes
            assert hub.services.peer(old_socket) is None

        assert not hub.services.pending and not hub.services.routes

        def verify_files() -> None:
            raw = b"".join(f.read_bytes() for f in tmp.glob("hub.db*"))
            assert control.encode() in raw
            assert marker.encode() not in raw and response.encode() not in raw

        verify_files()
    verify_files()


@pytest.mark.parametrize("strict", [True, False])
async def test_summary(tmp_path: Path, strict: bool) -> None:
    """Check signed summary behavior in both fleet configurations."""
    tmp = tmp_path
    pub, one, two, other = [
        Seat("TEST/" + i, i) for i in ("publisher", "first", "second", "excluded")
    ]

    def bundle(label: str, people: list[Seat]) -> EventSignatureTrustBundle:
        path = tmp / label
        path.write_text(
            json.dumps(
                {
                    "keys": [
                        {"key_id": p.kid, "public_key": p.pub, "senders": [p.name]} for p in people
                    ]
                }
            )
        )
        return load_identity_trust_bundle(path)

    topic = "sample.summary"
    ns = "TEST"
    marker = secrets.token_hex(24)
    users = [one, two]
    rows = [{"id": f"TEST-{i + 1}", "label": marker} for i in range(25)]
    fields = dict(
        topic=topic,
        namespace=ns,
        records=rows,
        counts={"ready": 10000},
        sequence=1,
        digest="a" * 64,
    )
    with closing(EventStore(tmp / "hub.db")) as store:
        hub = SynapseHub(
            hub_id="offline",
            journal=store,
            identity_pin_path=tmp / "pins.json",
            require_signed_frames=strict,
        )
        hub.services = ServiceRouter(
            hub,
            service_bundle=bundle("pub", [pub]),
            grants=[("sample", pub.name, pub.kid)],
            summary_readers=[(topic, ns, p.name, p.kid) for p in users]
            + [(topic, ns, "TEST/offline", "offline")],
            reader_bundle=bundle("users", users),
        )
        async with (
            running_hub(hub) as (_, url),
            connect(url) as a,
            connect(url) as b,
            connect(url) as c,
            connect(url) as z,
        ):
            for seat, ws in zip((pub, one, two, other), (a, b, c, z), strict=True):
                await seat.join(ws)
            await pub.send("service.register", prefix="sample")
            await pub.read("registered")

            async def reject(code: str, who: Seat = pub, **changes: Any) -> None:
                await who.send("service.summary", **(fields | changes))
                await who.expect(code)

            await reject("DENIED", other)
            await reject("INVALID_TOPIC", topic=4)
            await reject("INVALID_TOPIC", topic="bad")
            await reject("DENIED", namespace="PRIVATE")
            await reject("DENIED", topic="sample.event")
            await reject("INVALID_SUMMARY", records=rows + [{}])
            await reject("INVALID_SUMMARY", counts={"ready": True})
            await reject("INVALID_SUMMARY", sequence=0)
            await hub.services.summary(
                hub.services.routes["sample"], dict(fields, records=[{"bad": float("nan")}])
            )
            await pub.expect("INVALID_SUMMARY")

            async def raw(size: int | None = None, **changes: Any) -> None:
                pub.seq += 1
                signed = sign_session_frame(
                    {
                        "sender": pub.name,
                        "target": "System",
                        "type": "service.summary",
                        **fields,
                        **changes,
                    },
                    seq=pub.seq,
                    **pub.meta,
                )
                wire = json.dumps(signed, ensure_ascii=False).encode()
                if size:
                    assert len(wire) < size
                    wire = wire.ljust(size)
                await a.send(wire.decode())

            await raw(65537)
            await pub.expect("FRAME_TOO_LARGE")
            await raw(records=[{"label": "ž" * 12000}])
            await pub.expect("FRAME_TOO_LARGE")
            await raw(65536)
            assert (await pub.read("summary_sent"))["sent"] == 2
            for seat in users:
                result = await seat.read("summary_event")
                assert result == {"type": "service.summary_event", **fields}
            await reject("RATE_LIMITED")
            await asyncio.sleep(1.05)
            hub.services.reader_bundle = None
            await pub.send("service.summary", **fields)
            assert (await pub.read("summary_sent"))["sent"] == 0
            hub.services.replace_services(None, [])
            await reject("DENIED")
            for ws in (b, c, z):
                assert not any(
                    msg.get("type") == "service.summary_event"
                    for msg in await collect_available(ws)
                )
            assert not hub.blackboard.tasks
        assert marker.encode() not in b"".join(f.read_bytes() for f in tmp.glob("hub.db*"))


@pytest.mark.parametrize("kind", ["service.call", "service.reply"])
async def test_limits(tmp_path: Path, kind: str, caplog: pytest.LogCaptureFixture) -> None:
    """Enforce raw bytes and close repeated invalid signatures even on optional hubs."""
    import logging

    from websockets.exceptions import ConnectionClosed

    from synapse_channel.core.frame_signature_gate import BAD_SIGNATURE_LIMIT

    caplog.set_level(logging.INFO)
    hub = SynapseHub(identity_pin_path=tmp_path / "pins.json")
    client = Seat("TEST/alice", "a")
    async with running_hub(hub) as (_, url), connect(url) as socket:
        await client.join(socket)
        await client.send(kind, prefix="sample", body="x" * 65536)
        await client.expect("FRAME_TOO_LARGE")
        secret = secrets.token_hex(20)
        frame = await client.send(
            kind, prefix="sample", method="query", request_id="audit123", body=secret
        )
        await client.expect("INVALID_REPLY" if kind == "service.reply" else "SERVICE_UNAVAILABLE")
        assert "request_id=audit123" in caplog.text and secret not in caplog.text
        for _ in range(BAD_SIGNATURE_LIMIT):
            await socket.send(json.dumps(frame))
            await read_until_type(socket, "error")
        with pytest.raises(ConnectionClosed):
            await socket.recv()
        assert socket.close_code == 4013


async def test_service_acl(tmp_path: Path) -> None:
    """Message grants for ordinary seats cannot authorize service endpoints."""
    from synapse_channel.core.acl import MESSAGE, AclPolicy, AclRule

    policy = AclPolicy([AclRule(MESSAGE, "endpoint", "service.call", "TEST", "query only")])
    hub = SynapseHub(identity_pin_path=tmp_path / "pins.json", acl_policy=policy, require_acl=True)
    client = Seat("TEST/alice", "a")
    async with running_hub(hub) as (_, url), connect(url) as socket:
        await client.join(socket)
        await client.send("service.register", prefix="sample")
        await read_until_type(socket, "error")
        assert not hub.services.routes
        await client.send("service.call", prefix="sample", method="query", request_id="abc")
        await client.expect("SERVICE_UNAVAILABLE")


async def test_owner_lifetime(tmp_path: Path) -> None:
    """Expire owners and requests independently of connection-level cleanup."""
    from dataclasses import replace

    owner = Seat("TEST/owner", "owner")
    caller = Seat("TEST/caller", "caller")
    path = tmp_path / "keys"
    path.write_text(
        json.dumps(
            {"keys": [{"key_id": owner.kid, "public_key": owner.pub, "senders": [owner.name]}]}
        )
    )
    bundle = load_identity_trust_bundle(path)
    hub = SynapseHub(identity_pin_path=tmp_path / "pins")
    router = hub.services
    router.replace_services(bundle, [(prefix, owner.name, owner.kid) for prefix in ("foo", "bar")])
    async with running_hub(hub) as (_, url), connect(url) as a, connect(url) as b:
        await owner.join(a)
        await caller.join(b)

        async def register(prefix: str) -> None:
            await owner.send("service.register", prefix=prefix)
            await owner.read("registered")

        async def start(prefix: str) -> str:
            await caller.send("service.call", prefix=prefix, method="ask", request_id=prefix)
            return str((await owner.read("forward"))["token_id"])

        await owner.send("service.register", prefix="forbidden")
        await owner.expect("DENIED")
        await register("foo")
        await register("bar")
        token = await start("foo")
        second = await start("bar")
        router.pending[token] = replace(router.pending[token], deadline=0)
        await owner.send("service.reply", token_id=token)
        await caller.expect("TIMEOUT")
        router.expire(token)
        router.service_bundle = None
        await owner.send("service.reply", token_id=second)
        await caller.expect("SERVICE_UNAVAILABLE")
        await caller.send("service.call", prefix="foo", method="ask", request_id="1")
        await caller.expect("SERVICE_UNAVAILABLE")
        assert not router.routes
        router.service_bundle = bundle
        await register("foo")
        await register("bar")
        token = await start("foo")
        await start("bar")
        router.retire("bar")
        await caller.expect("SERVICE_UNAVAILABLE")
        socket = hub.clients.agent_sockets[caller.name]
        hub.identity_pins.reclaim(caller.name, expected_key_id=caller.kid)
        assert router.peer(socket) is None
        await owner.send("service.reply", token_id=token)
        await owner.send("who_request")
        await read_until_type(a, "who_snapshot")
        assert not router.pending
        hub.identity_pins.pin(caller.name, key_id=caller.kid, public_key=caller.pub)
        token = await start("foo")
        hub.frame_signing.forget(socket)
        router.expire(token)
        assert not router.pending
        await router.route(caller.name, "service.call", {}, socket)
        await caller.expect("UNVERIFIED")


@pytest.mark.parametrize("withdraw", [False, True])
async def test_forward_failure(tmp_path: Path, withdraw: bool) -> None:
    """Inject an outbound I/O failure after real signed ingress, including withdrawal."""

    class BrokenWrite(SynapseHub):
        async def send_json(self, websocket: Any, data: dict[str, Any]) -> None:
            """Fail just the owner's forwarded write after a possible route change."""
            if data.get("type") == "service.forward":
                if withdraw:
                    self.services.retire("foo")
                raise OSError("outbound failure")
            await super().send_json(websocket, data)

    owner = Seat("TEST/owner", "owner")
    caller = Seat("TEST/caller", "caller")
    path = tmp_path / "keys"
    path.write_text(
        json.dumps(
            {"keys": [{"key_id": owner.kid, "public_key": owner.pub, "senders": [owner.name]}]}
        )
    )
    hub = BrokenWrite(identity_pin_path=tmp_path / "pins")
    hub.services.replace_services(
        load_identity_trust_bundle(path), [("foo", owner.name, owner.kid)]
    )
    async with running_hub(hub) as (_, url), connect(url) as a, connect(url) as b:
        await owner.join(a)
        await caller.join(b)
        await owner.send("service.register", prefix="foo")
        await owner.read("registered")
        await caller.send("service.call", prefix="foo", method="ask", request_id="a")
        await caller.expect("SERVICE_UNAVAILABLE")
        assert not hub.services.routes and not hub.services.pending
