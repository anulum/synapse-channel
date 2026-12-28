# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — real socket admission, registration and departure
"""Observe hub connection lifetimes over isolated loopback WebSockets."""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import sqlite3
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosedError

from _platform_caps import requires_attachment_store
from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import read_json, read_until_type, running_hub, send_json
from synapse_channel.core.agent_liveness import RecipientLiveness
from synapse_channel.core.attachment_store import AttachmentStore
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.handlers.identity_enrollments import KEY_ENDED
from synapse_channel.core.handlers.identity_pins import RECLAIMED
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.hub_clients import HubClientRegistry
from synapse_channel.core.hub_connection import HubConnection
from synapse_channel.core.hub_options_limits import HubLimitsOptions
from synapse_channel.core.protocol import WIRE_PROTOCOL_VERSION
from synapse_channel.core.ratelimit import RateLimiter
from synapse_channel.core.release_sidecar import release_connection_name


@pytest.mark.parametrize(
    ("limit", "code", "reason"),
    [
        ({"max_clients": 1}, 4013, "hub at capacity"),
        ({"max_connections_per_host": 1}, 4015, "too many connections from host"),
        ({"max_unauth_clients": 1}, 4014, "too many unauthenticated connections"),
    ],
)
async def test_admission_preserves_the_first_connection(
    limit: HubLimitsOptions, code: int, reason: str
) -> None:
    """A second socket refused at each ceiling leaves the admitted socket usable."""
    token = secrets.token_hex(24)
    hub = SynapseHub(authenticator=TokenAuthenticator([token]), **limit)
    async with running_hub(hub) as (_, uri), connect(uri) as first:
        async with connect(uri) as second:
            with pytest.raises(ConnectionClosedError) as closed:
                await read_json(second)
            frame = closed.value.rcvd
            assert frame is not None and (frame.code, frame.reason) == (code, reason)
        assert len(hub.connected_clients) == len(hub.unauth_clients) == 1
        await send_json(first, sender="worker", type="heartbeat", token=token)
        welcome = await read_until_type(first, "welcome")
        assert welcome["connected_clients"] == 1
        assert welcome["protocol_version"] == WIRE_PROTOCOL_VERSION
        await send_json(first, sender="worker", type="chat", payload="still online")
        assert (await read_until_type(first, "chat"))["payload"] == "still online"
        assert not hub.unauth_clients
    assert not hub.connected_clients and not hub.online_agents()


@pytest.mark.parametrize("secured", [False, True])
@pytest.mark.parametrize("idle", [False, True])
async def test_first_frame_must_bind_before_deadline(secured: bool, idle: bool) -> None:
    """An idle client and a client sending a batch both leave no registration."""
    auth = TokenAuthenticator([secrets.token_hex(24)]) if secured else None
    hub = SynapseHub(authenticator=auth, auth_timeout=0.1 if idle else 5)
    async with running_hub(hub) as (_, uri), connect(uri) as client:
        if not secured:
            assert (await read_json(client))["type"] == "welcome"
        if not idle:
            await client.send("[]")
            assert (await read_json(client))["type"] == "error"
        with pytest.raises(ConnectionClosedError) as closed:
            await read_json(client)
        frame = closed.value.rcvd
        phase = "auth" if secured else "registration"
        assert frame is not None
        assert frame.code == (4012 if idle else 4010)
        assert frame.reason == (f"{phase} timeout" if idle else f"{phase} required")
    assert not hub.unauth_clients and not hub.connected_clients and not hub.online_agents()


_LOSSES: dict[str, tuple[Callable[[HubClientRegistry], object], int, str]] = {
    "first key": (
        lambda clients: clients.settle_first_key("worker", None),
        4013,
        "identity proof required",
    ),
    "new key": (
        lambda clients: clients.revoke_seat("worker", ending=KEY_ENDED),
        4018,
        "identity key rotated or revoked",
    ),
    "reclaim": (
        lambda clients: clients.revoke_seat("worker", ending=RECLAIMED),
        4017,
        "identity pin reclaimed",
    ),
    "no reason given": (
        lambda clients: clients.revoke_seat("worker"),
        4010,
        "registration required",
    ),
}


@pytest.mark.parametrize(
    ("loss", "held"),
    [
        (loss, held)
        for loss in _LOSSES
        for held in ("worker", release_connection_name("worker"))
        # The first key of a seat takes nothing from the seat's own connection.
        if (loss, held) != ("first key", "worker")
    ],
)
async def test_a_name_lost_in_the_first_frame_ends_with_the_reason_of_the_loss(
    loss: str, held: str
) -> None:
    """The name goes in the step in which the frame ends, before anybody has closed."""
    take_the_name, code, reason = _LOSSES[loss]
    with closing(SynapseHub()) as hub:
        callbacks = hub.component_callbacks()

        async def lose_the_name(raw: str | bytes, websocket: Any) -> None:
            await hub.handle_message(raw, websocket)
            assert hub.clients.bound_agent(websocket) == held
            take_the_name(hub.clients)

        connection = HubConnection(
            hub.clients,
            hub.capabilities,
            authenticator=None,
            auth_timeout=HANG_GUARD_SECONDS,
            rate_limiter=None,
            handle_message=lose_the_name,
            send_json=callbacks.send_json,
            system=callbacks.system,
            online_agents=callbacks.online_agents,
            broadcast_presence=callbacks.broadcast_presence,
            drop_waits=callbacks.drop_waits,
            forget_liveness=RecipientLiveness().forget,
        )
        async with (
            serve(connection.handler, "127.0.0.1", 0) as server,
            connect(f"ws://127.0.0.1:{next(iter(server.sockets)).getsockname()[1]}") as client,
        ):
            await send_json(client, sender=held, type="heartbeat")
            async with asyncio.timeout(HANG_GUARD_SECONDS):
                await client.wait_closed()
            assert (client.close_code, client.close_reason) == (code, reason)
        await hub.clients.end_detached()
        assert not hub.connected_clients and not hub.online_agents()


@requires_attachment_store
async def test_departure_clears_live_resources_even_with_a_busy_listener(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Close clients before and after binding, including during SQLite contention."""
    limiter = RateLimiter(rate_per_second=0.01, burst=1)
    reactions = RecipientLiveness()
    notifications: asyncio.Queue[ServerConnection] = asyncio.Queue(maxsize=1)
    departures: asyncio.Queue[ServerConnection] = asyncio.Queue()
    with (
        closing(SynapseHub(rate_limiter=limiter)) as hub,
        closing(AttachmentStore(tmp_path / "uploads")) as store,
    ):
        callbacks = hub.component_callbacks()
        connection = HubConnection(
            hub.clients,
            hub.capabilities,
            authenticator=None,
            auth_timeout=HANG_GUARD_SECONDS,
            rate_limiter=limiter,
            handle_message=callbacks.handle_message,
            send_json=callbacks.send_json,
            system=callbacks.system,
            online_agents=callbacks.online_agents,
            broadcast_presence=callbacks.broadcast_presence,
            drop_waits=callbacks.drop_waits,
            forget_liveness=reactions.forget,
            abort_uploads=store.abort_sender,
        )
        connection.set_welcome_fields(hub.frame_signing.welcome_fields)
        with pytest.raises(RuntimeError, match="already set"):
            connection.set_welcome_fields(hub.frame_signing.welcome_fields)
        connection.add_close_listener(notifications.put_nowait)
        connection.add_close_listener(hub.frame_signing.forget)
        connection.add_close_listener(departures.put_nowait)
        async with serve(connection.handler, "127.0.0.1", 0) as server:
            port = next(iter(server.sockets)).getsockname()[1]
            uri = f"ws://127.0.0.1:{port}"
            async with connect(uri) as visitor:
                assert (await read_json(visitor))["online_agents"] == []
            # Leave the first notification queued while the next socket departs.
            departed = await asyncio.wait_for(departures.get(), timeout=HANG_GUARD_SECONDS)
            assert notifications.full() and not hub.connected_clients
            async with connect(uri) as observer:
                await read_until_type(observer, "welcome")
                await send_json(observer, sender="observer", type="heartbeat")
                await read_until_type(observer, "presence_update")
                async with connect(uri) as worker:
                    welcome = await read_json(worker)
                    assert welcome["online_agents"] == ["observer"]
                    await send_json(worker, sender="worker", type="heartbeat")
                    joined = await read_until_type(observer, "presence_update")
                    assert (joined["event"], joined["agent"]) == ("joined", "worker")
                    socket = hub.agent_sockets["worker"]
                    assert hub.frame_signing.session_nonce(socket) == welcome["session_nonce"]
                    await send_json(worker, sender="worker", type="advertise", skills=["review"])
                    await read_until_type(observer, "capability_advertised")
                    assert hub.capabilities.get("worker") is not None
                    assert not limiter.allow("worker")
                    reactions.touch("worker", time.time())
                    upload = begin_transfer(store, "worker", socket)
                    pending = begin_transfer(store, "observer", hub.agent_sockets["observer"])
                    await worker.close(code=1012, reason="worker restarting")
                left = await read_until_type(observer, "presence_update")
                assert (left["event"], left["agent"]) == ("left", "worker")
                assert left["online_agents"] == ["observer"]
                assert notifications.get_nowait() is departed
                assert departures.get_nowait() is socket
                assert "a close listener failed" in caplog.text
                assert not upload.exists() and pending.exists()
                assert hub.capabilities.get("worker") is None
                assert reactions.last_reaction_at("worker") is None
                assert limiter.allow("worker")
                # A second writer holds the ledger until the observer has left.
                store.db.execute("PRAGMA busy_timeout = 0")
                with closing(sqlite3.connect(store.root / "attachments.sqlite3")) as writer:
                    writer.execute("BEGIN IMMEDIATE")
                    await observer.close()
                    last = await asyncio.wait_for(departures.get(), timeout=3)
                    assert notifications.get_nowait() is last
                    assert not hub.connected_clients and not hub.online_agents()
                    assert "cannot discard disconnected attachment upload" in caplog.text
                    assert pending.exists()
                    writer.rollback()
                store.abort_sender(f"observer@{id(last)}")
                assert not pending.exists()


def begin_transfer(store: AttachmentStore, name: str, socket: ServerConnection) -> Path:
    """Reserve and partially fill a real upload for a connected socket."""
    sender = f"{name}@{id(socket)}"
    body = name.encode()
    token = store.begin(
        scope="project",
        sender=sender,
        digest=hashlib.sha256(body).hexdigest(),
        length=len(body),
        media_type="text/plain",
        provenance="review",
        expires_at=time.time() + 300,
    )
    assert store.chunk(token, sender, 0, body[:1]) == 1
    return store.staging / token
