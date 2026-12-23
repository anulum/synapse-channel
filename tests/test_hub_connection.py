# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — unit tests for the hub's socket-connection lifecycle

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any, TypeVarTuple

import pytest
from websockets.exceptions import ConnectionClosed

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core.attachment_store import AttachmentStore
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.capability import CapabilityRegistry
from synapse_channel.core.hub_clients import HubClientRegistry
from synapse_channel.core.hub_connection import HubConnection
from synapse_channel.core.protocol import WIRE_PROTOCOL_VERSION, MessageType, system_message
from synapse_channel.core.ratelimit import RateLimiter


class _Socket:
    """A stand-in websocket serving queued frames via ``recv`` and async iteration."""

    def __init__(
        self,
        frames: tuple[str, ...] = (),
        *,
        remote: Any = None,
        recv_exc: BaseException | None = None,
        iter_exc: BaseException | None = None,
        close_exc: BaseException | None = None,
    ) -> None:
        self.remote_address = remote
        self._frames = list(frames)
        self._recv_exc = recv_exc
        self._iter_exc = iter_exc
        self._close_exc = close_exc
        self.closed: list[tuple[int, str]] = []

    async def recv(self) -> str:
        if self._recv_exc is not None:
            raise self._recv_exc
        return self._frames.pop(0)

    def __aiter__(self) -> _Socket:
        return self

    async def __anext__(self) -> str:
        if self._frames:
            return self._frames.pop(0)
        if self._iter_exc is not None:
            raise self._iter_exc
        raise StopAsyncIteration

    async def close(self, *, code: int, reason: str) -> None:
        self.closed.append((code, reason))
        if self._close_exc is not None:
            raise self._close_exc


class _Router:
    """Records routed frames; optionally binds the first socket it sees a name for."""

    def __init__(self, clients: HubClientRegistry | None = None, bind: str | None = None) -> None:
        self.seen: list[Any] = []
        self._clients = clients
        self._bind = bind

    async def handle_message(self, raw: str | bytes, websocket: Any) -> None:
        self.seen.append(raw)
        if self._clients is not None and self._bind is not None:
            self._clients.socket_agent.setdefault(websocket, self._bind)


class _FailingRouter(_Router):
    """Bind the registration frame, then raise on the next routed frame."""

    async def handle_message(self, raw: str | bytes, websocket: Any) -> None:
        await super().handle_message(raw, websocket)
        if len(self.seen) == 2:
            raise RuntimeError("handler failed")


class _Recorder:
    """Records every welcome (or other frame) the lifecycle sends."""

    def __init__(self) -> None:
        self.sent: list[tuple[Any, dict[str, Any]]] = []

    async def send_json(self, websocket: Any, data: dict[str, Any]) -> None:
        self.sent.append((websocket, data))


class _Presence:
    """Records the departure broadcasts the lifecycle emits."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []

    async def broadcast_presence(self, event: str, agent: str | None = None) -> None:
        self.calls.append((event, agent))


_Args = TypeVarTuple("_Args")


class _Loop(asyncio.SelectorEventLoop):
    """A stand-in event loop recording (or refusing) signal-handler installs."""

    def __init__(self, *, unsupported: bool = False) -> None:
        super().__init__()
        self.handlers: list[int] = []
        self._unsupported = unsupported

    def add_signal_handler(
        self, sig: int, callback: Callable[[*_Args], object], *args: *_Args
    ) -> None:
        """Record the requested signal or simulate missing platform support."""
        if self._unsupported:
            raise NotImplementedError
        self.handlers.append(sig)


def _system(payload: str, **extra: Any) -> dict[str, Any]:
    return system_message(payload, hub_id="syn-test", **extra)


def _registry(
    *,
    max_clients: int = 8,
    max_unauth_clients: int | None = None,
    max_connections_per_host: int | None = None,
) -> HubClientRegistry:
    return HubClientRegistry(
        max_clients=max_clients,
        max_unauth_clients=max_unauth_clients,
        max_connections_per_host=max_connections_per_host,
        takeover_cooldown=0.0,
        clock=lambda: 0.0,
    )


def _connection(
    clients: HubClientRegistry,
    *,
    authenticator: TokenAuthenticator | None = None,
    auth_timeout: float = HANG_GUARD_SECONDS,
    rate_limiter: RateLimiter | None = None,
    capabilities: CapabilityRegistry | None = None,
    router: _Router | None = None,
    recorder: _Recorder | None = None,
    presence: _Presence | None = None,
    dropped: list[str] | None = None,
    forgotten: list[str] | None = None,
    abort_uploads: Any = None,
    agent_left: Any = None,
) -> HubConnection:
    rec = recorder or _Recorder()
    pres = presence or _Presence()
    drop_sink = dropped if dropped is not None else []
    forget_sink = forgotten if forgotten is not None else []
    return HubConnection(
        clients,
        capabilities or CapabilityRegistry(),
        authenticator=authenticator,
        auth_timeout=auth_timeout,
        rate_limiter=rate_limiter,
        handle_message=(router or _Router()).handle_message,
        send_json=rec.send_json,
        system=_system,
        online_agents=lambda: ["a", "b"],
        broadcast_presence=pres.broadcast_presence,
        drop_waits=drop_sink.append,
        forget_liveness=forget_sink.append,
        abort_uploads=abort_uploads,
        agent_left=agent_left,
    )


# -- register ----------------------------------------------------------------


async def test_register_welcomes_on_an_open_hub() -> None:
    clients = _registry()
    recorder = _Recorder()
    conn = _connection(clients, recorder=recorder)
    socket = _Socket()

    await conn.register(socket)

    assert socket in clients.connected_clients
    assert len(recorder.sent) == 1
    assert recorder.sent[0][1]["type"] == MessageType.WELCOME


async def test_register_withholds_welcome_on_a_secured_hub() -> None:
    clients = _registry()
    recorder = _Recorder()
    conn = _connection(clients, authenticator=TokenAuthenticator(["t"]), recorder=recorder)
    socket = _Socket()

    await conn.register(socket)

    assert socket in clients.connected_clients
    assert recorder.sent == []


# -- send_welcome ------------------------------------------------------------


async def test_send_welcome_carries_the_roster_and_count() -> None:
    clients = _registry()
    clients.add_client(_Socket())
    recorder = _Recorder()
    conn = _connection(clients, recorder=recorder)
    socket = _Socket()

    await conn.send_welcome(socket)

    _, frame = recorder.sent[0]
    assert frame["type"] == MessageType.WELCOME
    assert frame["target"] == "self"
    assert frame["connected_clients"] == 1
    assert frame["online_agents"] == ["a", "b"]
    assert frame["protocol_version"] == WIRE_PROTOCOL_VERSION


# -- unregister --------------------------------------------------------------


async def test_unregister_releases_a_bound_name_and_announces_departure() -> None:
    clients = _registry()
    socket = _Socket()
    clients.add_client(socket)
    clients.socket_agent[socket] = "a"
    clients.agent_sockets["a"] = socket
    capabilities = CapabilityRegistry()
    capabilities.advertise("a", description="worker")
    limiter = RateLimiter(rate_per_second=1.0, burst=1.0)
    assert limiter.allow("a", now=0.0)
    assert not limiter.allow("a", now=0.0)
    presence = _Presence()
    dropped: list[str] = []
    forgotten: list[str] = []
    conn = _connection(
        clients,
        rate_limiter=limiter,
        capabilities=capabilities,
        presence=presence,
        dropped=dropped,
        forgotten=forgotten,
    )

    await conn.unregister(socket)

    assert socket not in clients.connected_clients
    assert dropped == ["a"]
    assert capabilities.get("a") is None
    assert limiter.allow("a", now=0.0)
    assert forgotten == ["a"]
    assert presence.calls == [("left", "a")]


async def test_unregister_without_a_rate_limiter_skips_forget() -> None:
    clients = _registry()
    socket = _Socket()
    clients.add_client(socket)
    clients.socket_agent[socket] = "a"
    clients.agent_sockets["a"] = socket
    presence = _Presence()
    conn = _connection(clients, presence=presence)

    await conn.unregister(socket)

    assert presence.calls == [("left", "a")]


async def test_unregister_of_an_unnamed_socket_is_silent() -> None:
    clients = _registry()
    socket = _Socket()
    clients.add_client(socket)
    presence = _Presence()
    dropped: list[str] = []
    forgotten: list[str] = []
    conn = _connection(clients, presence=presence, dropped=dropped, forgotten=forgotten)

    await conn.unregister(socket)

    assert presence.calls == []
    assert dropped == []
    assert forgotten == []


async def test_unregister_reports_every_socket_to_every_listener_despite_a_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    clients = _registry()
    first, second = _Socket(), _Socket()
    clients.add_client(first)
    clients.add_client(second)
    seen: list[tuple[str, Any]] = []

    def failing(websocket: Any) -> None:
        seen.append(("failing", websocket))
        if websocket is second:
            raise RuntimeError("journal unavailable")

    def recording(websocket: Any) -> None:
        seen.append(("recording", websocket))

    conn = _connection(clients)
    conn.add_close_listener(failing)
    conn.add_close_listener(recording)
    await conn.unregister(first)
    await conn.unregister(second)

    assert seen == [
        ("failing", first),
        ("recording", first),
        ("failing", second),
        ("recording", second),
    ]
    assert "a close listener failed for a closed socket" in caplog.text
    assert clients.connected_clients == set()


def _pending_upload(store: AttachmentStore, sender: str, body: bytes) -> str:
    """Reserve one real staged upload owned by ``sender``."""
    return store.begin(
        scope="proj",
        sender=sender,
        digest=hashlib.sha256(body).hexdigest(),
        length=len(body),
        media_type="text/plain",
        provenance="claim:ATTACH-1",
        expires_at=time.time() + 60,
    )


async def test_unregister_discards_only_that_sockets_uploads(tmp_path: Path) -> None:
    """A named disconnect drops that socket's staged bytes and still departs."""
    clients = _registry()
    socket = _Socket()
    clients.add_client(socket)
    clients.socket_agent[socket] = "a"
    clients.agent_sockets["a"] = socket
    store = AttachmentStore(tmp_path / "private")
    presence = _Presence()
    dropped: list[str] = []
    try:
        own = _pending_upload(store, f"a@{id(socket)}", b"own")
        other = _pending_upload(store, "b@other", b"other")
        conn = _connection(
            clients,
            presence=presence,
            dropped=dropped,
            abort_uploads=store.abort_sender,
        )
        await conn.unregister(socket)
        senders = [row[0] for row in store.db.execute("SELECT sender FROM uploads")]
        assert senders == ["b@other"]
        assert not (store.staging / own).exists()
        assert (store.staging / other).exists()
    finally:
        store.close()
    assert dropped == ["a"]
    assert presence.calls == [("left", "a")]
    assert "a" not in clients.agent_sockets


async def test_unregister_still_departs_when_upload_discard_fails(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A failed upload discard is logged and does not keep the departed name."""
    clients = _registry()
    socket = _Socket()
    clients.add_client(socket)
    clients.socket_agent[socket] = "a"
    clients.agent_sockets["a"] = socket
    presence = _Presence()
    dropped: list[str] = []

    def fail(sender: str) -> None:
        raise RuntimeError(f"staging stuck for {sender}")

    conn = _connection(clients, presence=presence, dropped=dropped, abort_uploads=fail)
    with caplog.at_level(logging.ERROR, logger="synapse.hub"):
        await conn.unregister(socket)

    assert dropped == ["a"]
    assert presence.calls == [("left", "a")]
    assert "a" not in clients.agent_sockets
    assert "cannot discard disconnected attachment upload" in caplog.text
    assert f"a@{id(socket)}" in caplog.text


async def test_unregister_reports_the_name_to_the_claim_holder() -> None:
    """A named disconnect tells the claim holder that this name left."""
    clients = _registry()
    socket = _Socket()
    clients.add_client(socket)
    clients.socket_agent[socket] = "a"
    clients.agent_sockets["a"] = socket
    left: list[str] = []
    presence = _Presence()
    conn = _connection(clients, presence=presence, agent_left=left.append)
    await conn.unregister(socket)
    assert left == ["a"]
    assert presence.calls == [("left", "a")]
    assert "a" not in clients.agent_sockets


async def test_welcome_carries_fields_from_one_provider() -> None:
    clients = _registry()
    socket = _Socket()
    recorder = _Recorder()
    conn = _connection(clients, recorder=recorder)
    conn.set_welcome_fields(lambda websocket: {"session_nonce": f"n-{id(websocket)}"})
    await conn.send_welcome(socket)
    with pytest.raises(RuntimeError, match="already set"):
        conn.set_welcome_fields(lambda websocket: {})
    assert recorder.sent[-1][1]["session_nonce"] == f"n-{id(socket)}"


# -- authenticate_or_close ---------------------------------------------------


async def test_authenticate_or_close_times_out() -> None:
    clients = _registry()
    conn = _connection(clients, authenticator=TokenAuthenticator(["t"]), auth_timeout=0.05)
    socket = _Socket(recv_exc=TimeoutError())

    assert await conn.authenticate_or_close(socket) is False
    assert socket.closed == [(4012, "auth timeout")]


async def test_authenticate_or_close_open_hub_registration_timeout() -> None:
    clients = _registry()
    conn = _connection(clients, authenticator=None, auth_timeout=0.05)
    socket = _Socket(recv_exc=TimeoutError())

    assert await conn.authenticate_or_close(socket) is False
    assert socket.closed == [(4012, "registration timeout")]


async def test_authenticate_or_close_open_hub_refuses_unbound_first_frame() -> None:
    clients = _registry()
    router = _Router(clients, bind=None)
    conn = _connection(clients, authenticator=None, router=router)
    socket = _Socket(("frame",))

    assert await conn.authenticate_or_close(socket) is False
    assert socket.closed == [(4010, "registration required")]


async def test_authenticate_or_close_on_a_dropped_socket() -> None:
    clients = _registry()
    conn = _connection(clients, authenticator=TokenAuthenticator(["t"]))
    socket = _Socket(recv_exc=ConnectionClosed(None, None))

    assert await conn.authenticate_or_close(socket) is False
    assert socket.closed == []


async def test_authenticate_or_close_admits_a_bound_first_frame() -> None:
    clients = _registry()
    router = _Router(clients, bind="a")
    conn = _connection(clients, authenticator=TokenAuthenticator(["t"]), router=router)
    socket = _Socket(("frame",))

    assert await conn.authenticate_or_close(socket) is True
    assert router.seen == ["frame"]
    assert socket.closed == []


async def test_authenticate_or_close_refuses_an_unbound_first_frame() -> None:
    clients = _registry()
    router = _Router(clients, bind=None)
    conn = _connection(clients, authenticator=TokenAuthenticator(["t"]), router=router)
    socket = _Socket(("frame",))

    assert await conn.authenticate_or_close(socket) is False
    assert socket.closed == [(4010, "auth required")]


async def test_authenticate_or_close_suppresses_a_failing_late_close() -> None:
    # The token gate may already have closed the socket; a second close that raises
    # is swallowed, and the refusal still returns False.
    clients = _registry()
    router = _Router(clients, bind=None)
    conn = _connection(clients, authenticator=TokenAuthenticator(["t"]), router=router)
    socket = _Socket(("frame",), close_exc=RuntimeError("already closed"))

    assert await conn.authenticate_or_close(socket) is False
    assert socket.closed == [(4010, "auth required")]


# -- handler -----------------------------------------------------------------


async def test_handler_refuses_when_at_capacity() -> None:
    clients = _registry(max_clients=1)
    clients.add_client(_Socket())
    conn = _connection(clients)
    socket = _Socket()

    await conn.handler(socket)

    assert socket.closed == [(4013, "hub at capacity")]
    assert socket not in clients.connected_clients


async def test_handler_refuses_when_host_at_capacity() -> None:
    clients = _registry(max_connections_per_host=1)
    clients.add_client(_Socket(remote=None))  # occupies the "unknown" host slot
    conn = _connection(clients)
    socket = _Socket(remote=None)

    await conn.handler(socket)

    assert socket.closed == [(4015, "too many connections from host")]


async def test_handler_refuses_an_unauthenticated_burst() -> None:
    clients = _registry(max_unauth_clients=1)
    clients.add_unauthenticated(_Socket())
    conn = _connection(clients, authenticator=TokenAuthenticator(["t"]))
    socket = _Socket()

    await conn.handler(socket)

    assert socket.closed == [(4014, "too many unauthenticated connections")]


async def test_handler_open_hub_pumps_frames_then_unregisters() -> None:
    clients = _registry()
    router = _Router(clients, bind="agent")
    recorder = _Recorder()
    conn = _connection(clients, router=router, recorder=recorder)
    socket = _Socket(("one", "two"))

    await conn.handler(socket)

    assert recorder.sent[0][1]["type"] == MessageType.WELCOME  # open hub welcomes on connect
    assert router.seen == ["one", "two"]
    assert socket not in clients.connected_clients  # unregistered in the finally


async def test_handler_cleans_up_when_welcome_transport_closes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clients = _registry()
    recorder = _Recorder()

    async def disconnect_on_send(websocket: object, data: dict[str, Any]) -> None:
        raise ConnectionClosed(None, None)

    monkeypatch.setattr(recorder, "send_json", disconnect_on_send)
    connection = _connection(clients, recorder=recorder)
    closed: list[object] = []
    connection.add_close_listener(closed.append)
    socket = _Socket()

    await connection.handler(socket)

    assert socket not in clients.connected_clients
    assert closed == [socket]


async def test_handler_open_hub_times_out_without_registration() -> None:
    clients = _registry()
    conn = _connection(clients, authenticator=None, auth_timeout=0.05)
    socket = _Socket(recv_exc=TimeoutError())

    await conn.handler(socket)

    assert socket.closed == [(4012, "registration timeout")]
    assert socket not in clients.connected_clients


async def test_handler_open_hub_refuses_unbound_first_frame() -> None:
    clients = _registry()
    router = _Router(clients, bind=None)
    conn = _connection(clients, authenticator=None, router=router)
    socket = _Socket(("no-name",))

    await conn.handler(socket)

    assert socket.closed == [(4010, "registration required")]
    assert router.seen == ["no-name"]
    assert socket not in clients.connected_clients


async def test_handler_secured_hub_authenticates_then_pumps() -> None:
    clients = _registry()
    router = _Router(clients, bind="a")
    conn = _connection(clients, authenticator=TokenAuthenticator(["t"]), router=router)
    socket = _Socket(("auth", "msg"))

    await conn.handler(socket)

    assert router.seen == ["auth", "msg"]
    assert socket not in clients.unauth_clients  # discarded in the finally
    assert socket not in clients.connected_clients


async def test_handler_secured_hub_returns_when_auth_fails() -> None:
    clients = _registry()
    router = _Router(clients, bind=None)  # never binds → authentication fails
    conn = _connection(clients, authenticator=TokenAuthenticator(["t"]), router=router)
    socket = _Socket(("auth",))

    await conn.handler(socket)

    assert socket.closed == [(4010, "auth required")]
    assert router.seen == ["auth"]  # the pump loop never ran
    assert socket not in clients.connected_clients


async def test_handler_suppresses_connection_closed_mid_stream() -> None:
    clients = _registry()
    router = _Router(clients, bind="agent")
    conn = _connection(clients, router=router)
    socket = _Socket(("one",), iter_exc=ConnectionClosed(None, None))

    await conn.handler(socket)  # ConnectionClosed after the first frame is swallowed

    assert router.seen == ["one"]
    assert socket not in clients.connected_clients  # still unregistered


async def test_handler_propagates_unexpected_router_failure_and_unregisters() -> None:
    clients = _registry()
    router = _FailingRouter(clients, bind="agent")
    conn = _connection(clients, router=router)
    socket = _Socket(("register", "boom"))

    with pytest.raises(RuntimeError, match="handler failed"):
        await conn.handler(socket)

    assert router.seen == ["register", "boom"]
    assert socket not in clients.connected_clients


# -- install_signal_handlers -------------------------------------------------


def test_install_signal_handlers_wires_both_signals() -> None:
    """The real loop receives one shutdown request per supported termination signal."""
    import signal

    with closing(_Loop()) as loop:
        HubConnection.install_signal_handlers(loop, asyncio.Event())
        assert loop.handlers == [signal.SIGTERM, signal.SIGINT]


def test_install_signal_handlers_tolerates_unsupported_platforms() -> None:
    """A platform without signal support leaves the shutdown event unset."""
    stop = asyncio.Event()
    with closing(_Loop(unsupported=True)) as loop:
        HubConnection.install_signal_handlers(loop, stop)
        assert loop.handlers == []
        assert not stop.is_set()
