# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — isolated opt-in service RPC transport
"""Bounded ephemeral RPC on the existing session gates.

Summary records and digests are supplied by the publisher. Core authenticates
the connection but does not attest content. Routing state is memory-only.
The prefix-scoped connection tag correlates replies across requests. It is
not a credential and it changes when a socket reconnects.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import secrets
import time
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from websockets.exceptions import ConnectionClosed

from synapse_channel.core.frame_signature_gate import bundle_key, pin_key
from synapse_channel.core.message_auth import EventSignatureTrustBundle
from synapse_channel.core.protocol import MessageType as M
from synapse_channel.core.service_grants import PREFIX, ServiceGrantFile

if TYPE_CHECKING:
    from synapse_channel.core.hub import SynapseHub

logger = logging.getLogger("synapse.hub.services")
LIMIT = 65536
RPC = frozenset({M.SERVICE_SUMMARY, M.SERVICE_REGISTER, M.SERVICE_CALL, M.SERVICE_REPLY})
LABEL = PREFIX
TOKEN = re.compile(r"[a-zA-Z0-9_-]{1,64}")


@dataclass(frozen=True)
class Peer:
    """Socket identity with proof of the current signing key."""

    socket: object
    name: str
    kid: str
    source: str
    key: bytes


@dataclass(frozen=True)
class Pending:
    """Bounded reply correlation without request contents."""

    caller: Peer
    owner: Peer
    prefix: str
    request_id: str
    deadline: float
    timer: asyncio.TimerHandle


class ServiceRouter:
    """Route ephemeral requests only for explicitly enrolled service owners."""

    def __init__(
        self,
        hub: SynapseHub,
        *,
        service_bundle: EventSignatureTrustBundle | None = None,
        grants: Iterable[tuple[str, str, str]] = (),
        summary_readers: Iterable[tuple[str, str, str, str]] = (),
        reader_bundle: EventSignatureTrustBundle | None = None,
        source: ServiceGrantFile | None = None,
    ) -> None:
        self.hub = hub
        self.routes: dict[str, Peer] = {}
        self.summary_readers = frozenset(summary_readers)
        self.reader_bundle = reader_bundle
        self.source = source
        self.refreshing = asyncio.Lock()
        self.next_summary: dict[tuple[str, str], float] = {}
        self.pending: dict[str, Pending] = {}
        self.audit: Counter[str] = Counter()
        self.jobs: set[asyncio.Task[None]] = set()
        self.replace_services(service_bundle, grants)

    def replace_services(
        self, bundle: EventSignatureTrustBundle | None, grants: Iterable[tuple[str, str, str]]
    ) -> None:
        """Revoke old routes before any new owner can register."""
        self.service_bundle = bundle
        self.grants = frozenset(grants)
        for prefix in tuple(self.routes):
            self.retire(prefix)

    async def refresh(self) -> None:
        """Take over a changed file of grants; a service it still grants keeps its route.

        The file is looked at in a worker thread, so that a slow disk delays service frames
        alone. Its state and its grants count together, on the loop and one look after the
        other: a look that is cancelled leaves nothing behind and is made again.
        """
        if self.source is None:
            return
        async with self.refreshing:
            look = await asyncio.to_thread(self.source.look)
            if look is None:
                return
            self.source.accept(look)
            self.service_bundle, self.grants = look.grants.bundle, look.grants.grants
            for prefix, owner in tuple(self.routes.items()):
                if not self.enrolled(prefix, owner):
                    self.retire(prefix)

    def peer(self, ws: object) -> Peer | None:
        """Resolve the active signer and its current public key."""
        name = self.hub.clients.bound_agent(ws)
        if not name or self.hub.clients.agent_sockets.get(name) is not ws:
            return None
        signer = self.hub.frame_signing.signer(ws, name)
        if not signer:
            return None
        key = (
            bundle_key(self.hub.identity_trust_bundle, signer.key_id, name, time.time())
            if signer.source == "bundle"
            else pin_key(self.hub.identity_pins, signer.key_id, name)
        )
        if key is None:
            return None
        return Peer(ws, name, signer.key_id, signer.source, key.public_bytes_raw())

    def enrolled(self, prefix: str, p: Peer) -> bool:
        """Require the operator key and the exact prefix grant."""
        if (prefix, p.name, p.kid) not in self.grants or self.peer(p.socket) != p:
            return False
        key = bundle_key(self.service_bundle, p.kid, p.name, time.time())
        return key is not None and key.public_bytes_raw() == p.key

    async def deliver(self, ws: object, **data: object) -> bool:
        """Bound each socket write and report transport failure."""
        try:
            async with asyncio.timeout(2):
                await self.hub.send_json(ws, data)
            return True
        except (TimeoutError, ConnectionClosed, OSError):
            return False

    async def error(self, ws: object, code: str, prefix: str = "", request_id: str = "") -> None:
        """Count a refusal and notify the requester without its payload."""
        self.audit[code] += 1
        await self.deliver(
            ws, type=M.SERVICE_ERROR, code=code, prefix=prefix, request_id=request_id
        )

    def complete(self, token: str) -> Pending:
        """Consume a pending request and cancel its deadline."""
        item = self.pending.pop(token)
        item.timer.cancel()
        return item

    def expire(self, token: str, code: str = "TIMEOUT") -> None:
        """Discard a request and notify only the original session."""
        if token not in self.pending:
            return
        item = self.complete(token)
        if self.peer(item.caller.socket) == item.caller:
            task = asyncio.create_task(
                self.error(item.caller.socket, code, item.prefix, item.request_id)
            )
            self.jobs.add(task)
            task.add_done_callback(self.jobs.discard)

    def retire(self, prefix: str) -> None:
        """Remove a route and cancel its outstanding requests."""
        del self.routes[prefix]
        for token, item in tuple(self.pending.items()):
            if item.prefix == prefix:
                self.expire(token, "SERVICE_UNAVAILABLE")

    def disconnect(self, websocket: object) -> None:
        """Drop the disconnected caller and its service grants."""
        for token, item in tuple(self.pending.items()):
            if item.caller.socket is websocket:
                self.complete(token)
        for prefix, owner in tuple(self.routes.items()):
            if owner.socket is websocket:
                self.retire(prefix)

    async def preflight(
        self,
        ws: object,
        bound: str | None,
        sender: str,
        raw: str | bytes,
    ) -> bool:
        """Reject oversized frames and callers without an established signer."""
        size = len(raw) if isinstance(raw, bytes) else len(raw.encode("utf-8"))
        if size > LIMIT:
            await self.error(ws, "FRAME_TOO_LARGE")
            return False
        if bound != sender or self.hub.frame_signing.signer(ws, sender) is None:
            await self.error(ws, "UNVERIFIED")
            return False
        return True

    @staticmethod
    def _log(sender: str, kind: str, data: dict[str, Any]) -> None:
        """Log metadata only after admission and rate limiting."""
        prefix = data.get("prefix")
        rid = data.get("request_id")
        logger.info(
            "service sender=%r type=%s prefix=%s request_id=%s body_bytes=%d",
            sender,
            kind,
            prefix if isinstance(prefix, str) and LABEL.fullmatch(prefix) else "-",
            rid if isinstance(rid, str) and TOKEN.fullmatch(rid) else "-",
            len(json.dumps(data.get("body", data.get("records"))).encode()),
        )

    async def route(
        self, sender: str, msg_type: str, data: dict[str, Any], websocket: object
    ) -> None:
        """Handle a verified request after all ordinary inbound gates."""
        p = self.peer(websocket)
        if not p or p.name != sender:
            return await self.error(websocket, "UNVERIFIED")
        self._log(sender, msg_type, data)
        await self.refresh()
        if self.peer(websocket) != p:
            return await self.error(websocket, "UNVERIFIED")
        if msg_type == M.SERVICE_SUMMARY:
            return await self.summary(p, data)
        if msg_type == M.SERVICE_REPLY:
            return await self._reply(p, data)
        prefix = data.get("prefix")
        if not isinstance(prefix, str) or not LABEL.fullmatch(prefix):
            return await self.error(websocket, "INVALID_PREFIX")
        owner = self.routes.get(prefix)
        if owner and not self.enrolled(prefix, owner):
            self.retire(prefix)
            owner = None
        if msg_type == M.SERVICE_REGISTER:
            if not self.enrolled(prefix, p):
                return await self.error(websocket, "DENIED", prefix)
            if owner:
                return await self.error(websocket, "PREFIX_BUSY", prefix)
            self.routes[prefix] = p
            await self.deliver(websocket, type=M.SERVICE_REGISTERED, prefix=prefix)
            return
        await self._call(p, owner, prefix, data)

    async def _reply(self, p: Peer, data: dict[str, Any]) -> None:
        """Verify reply ownership and cancel the deadline before forwarding."""
        websocket = p.socket
        token = str(data.get("token_id") or "")
        item = self.pending.get(token)
        if not item or item.owner != p or self.routes.get(item.prefix) != p:
            return await self.error(websocket, "INVALID_REPLY")
        if not self.enrolled(item.prefix, p):
            self.retire(item.prefix)
            return
        if asyncio.get_running_loop().time() >= item.deadline:
            self.expire(token)
            return
        self.complete(token)
        if self.peer(item.caller.socket) == item.caller:
            await self.deliver(
                item.caller.socket,
                type=M.SERVICE_RESULT,
                request_id=item.request_id,
                body=data.get("body"),
            )
        return

    async def _call(self, p: Peer, owner: Peer | None, prefix: str, data: dict[str, Any]) -> None:
        """Bound outstanding requests and retire failed transports."""
        websocket = p.socket
        rid = data.get("request_id")
        method = data.get("method")
        if (
            not isinstance(rid, str)
            or not TOKEN.fullmatch(rid)
            or not isinstance(method, str)
            or not LABEL.fullmatch(method)
        ):
            return await self.error(websocket, "INVALID_REQUEST")
        if not owner:
            return await self.error(websocket, "SERVICE_UNAVAILABLE", prefix, rid)
        if (
            len(self.pending) + len(self.jobs) >= 256
            or sum(i.caller == p for i in self.pending.values()) >= 16
        ):
            return await self.error(websocket, "BUSY", prefix, rid)
        if any(i.caller == p and i.request_id == rid for i in self.pending.values()):
            return await self.error(websocket, "DUPLICATE", prefix, rid)
        token = secrets.token_hex(24)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 5
        self.pending[token] = Pending(
            p, owner, prefix, rid, deadline, loop.call_at(deadline, self.expire, token)
        )
        if not await self.deliver(
            owner.socket,
            type=M.SERVICE_FORWARD,
            connection_tag=hashlib.sha256(
                f"{prefix}/{self.hub.frame_signing.session_nonce(p.socket)}".encode("ascii")
            ).hexdigest(),
            token_id=token,
            prefix=prefix,
            method=method,
            body=data.get("body"),
            identity={
                "bound_name": p.name,
                "pinned_key_id": p.kid,
                "key_source": p.source,
            },
        ):
            if self.routes.get(prefix) is owner:
                self.retire(prefix)

    async def summary(self, p: Peer, data: dict[str, Any]) -> None:
        """One namespace per frame. Only configured readers receive a copy."""
        topic = data.get("topic")
        ns = data.get("namespace")
        if not isinstance(topic, str) or not isinstance(ns, str) or not TOKEN.fullmatch(ns):
            return await self.error(p.socket, "INVALID_TOPIC")
        prefix, _, suffix = topic.partition(".")
        if not LABEL.fullmatch(prefix) or not LABEL.fullmatch(suffix):
            return await self.error(p.socket, "INVALID_TOPIC")
        if self.routes.get(prefix) != p or not self.enrolled(prefix, p):
            return await self.error(p.socket, "DENIED")
        audience = [
            (name, kid) for t, n, name, kid in self.summary_readers if (t, n) == (topic, ns)
        ]
        if not audience:
            return await self.error(p.socket, "DENIED")
        try:
            frame = self._summary_frame(topic, ns, data)
            size = len(json.dumps(frame, allow_nan=False).encode("utf-8"))
        except (ValueError, OverflowError):
            return await self.error(p.socket, "INVALID_SUMMARY")
        if size > LIMIT:
            return await self.error(p.socket, "FRAME_TOO_LARGE")
        now = asyncio.get_running_loop().time()
        if now < self.next_summary.get((topic, ns), 0):
            return await self.error(p.socket, "RATE_LIMITED")
        self.next_summary[topic, ns] = now + 1

        sent = 0
        for offset in range(0, len(audience), 16):
            sent += sum(
                await asyncio.gather(
                    *(
                        self._forward_summary(p, prefix, *pair, frame)
                        for pair in audience[offset : offset + 16]
                    )
                )
            )
        await self.deliver(
            p.socket,
            type=M.SERVICE_SUMMARY_SENT,
            topic=topic,
            namespace=ns,
            sequence=frame["sequence"],
            sent=sent,
        )

    async def _forward_summary(
        self, p: Peer, prefix: str, name: str, kid: str, frame: dict[str, Any]
    ) -> bool:
        """Recheck owner and reader identities for each write."""
        ws = self.hub.clients.agent_sockets.get(name)
        if ws is None or self.routes.get(prefix) != p or not self.enrolled(prefix, p):
            return False
        reader = self.peer(ws)
        key = bundle_key(self.reader_bundle, kid, name, time.time())
        if not reader or reader.kid != kid or not key or key.public_bytes_raw() != reader.key:
            return False
        return await self.deliver(ws, **frame)

    @staticmethod
    def _summary_frame(topic: str, ns: str, data: dict[str, Any]) -> dict[str, Any]:
        """Project the permitted fields and reject unbounded record sets."""
        records = data.get("records")
        counts = data.get("counts")
        seq = data.get("sequence")
        digest = data.get("digest")
        if (
            not isinstance(records, list)
            or len(records) > 25
            or not all(isinstance(row, dict) for row in records)
            or not isinstance(counts, dict)
            or not counts
            or len(counts) > 64
            or not all(
                LABEL.fullmatch(k) and type(v) is int and 0 <= v < 2**63 for k, v in counts.items()
            )
            or type(seq) is not int
            or not 0 < seq < 2**63
            or not isinstance(digest, str)
            or not re.fullmatch("[a-f0-9]{64}", digest)
        ):
            raise ValueError("invalid summary")
        frame = {
            "type": M.SERVICE_SUMMARY_EVENT,
            "topic": topic,
            "namespace": ns,
            "records": records,
            "counts": counts,
            "sequence": seq,
            "digest": digest,
        }
        return frame
