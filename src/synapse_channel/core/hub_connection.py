# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — serve one socket from connect through authentication to teardown
"""Socket-connection lifecycle for the routing hub.

:class:`HubConnection` owns a client socket from the moment it connects to the
moment it is dropped: admitting it against the capacity, per-host, and
unauthenticated-burst ceilings; welcoming it (immediately on an open hub, or only
after the first frame authenticates on a secured one); reading the authenticated
first frame under the auth deadline; pumping subsequent frames into the routing
pipeline; and, on disconnect, releasing the agent name and broadcasting the
departure. It also wires ``SIGTERM``/``SIGINT`` to a graceful-shutdown event.

Frame routing itself stays on the hub: :class:`HubConnection` receives the hub's
:meth:`~synapse_channel.core.hub.SynapseHub.handle_message` — and the presence
broadcast, per-socket send, system-message factory, online roster, and wait-graph
pruning — as injected callbacks, so it carries no back-reference to the hub, the
same callback-injection :class:`~synapse_channel.core.hub_broadcast.HubBroadcaster`
uses. The authenticator, auth timeout, and rate limiter are captured at
construction because the hub never mutates them after ``__init__``; the connect and
disconnect notices are logged through a logger named ``synapse.hub`` so their
records stay under the hub's log namespace.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import signal
import socket
import sys
import uuid
from collections.abc import Awaitable, Callable, Iterable
from typing import Any

from websockets.exceptions import ConnectionClosed

from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.capability import CapabilityRegistry
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.hub_clients import HubClientRegistry
from synapse_channel.core.multihub_serving import capture_peer_certificate
from synapse_channel.core.name_departure import Ending
from synapse_channel.core.protocol import WIRE_PROTOCOL_VERSION, MessageType
from synapse_channel.core.ratelimit import RateLimiter

logger = logging.getLogger("synapse.hub")


class HubConnection:
    """Serve one client socket from admission through authentication to teardown.

    Parameters
    ----------
    clients : HubClientRegistry
        The live socket registry: admission ceilings, name binding, the
        unauthenticated set, and the connection roster are all read and mutated
        through it.
    capabilities : CapabilityRegistry
        The per-agent capability advertisements, cleared for an agent when its
        socket disconnects.
    authenticator : TokenAuthenticator | None
        When set, the hub is secured: a socket is welcomed only after its first
        frame authenticates, and an unauthenticated-burst ceiling applies. ``None``
        leaves the hub open, so a socket is welcomed on connect, but it must still
        bind a name on its first frame within ``auth_timeout``.
    auth_timeout : float
        Seconds to wait for a name-binding first frame before closing an idle
        socket (already clamped by the hub). Secured hubs also require the first
        frame to authenticate; open hubs only require registration.
    rate_limiter : RateLimiter | None
        The per-agent frame limiter, whose bucket for an agent is forgotten when the
        agent disconnects; ``None`` when rate limiting is disabled.
    handle_message : Callable[[str | bytes, Any], Awaitable[None]]
        The hub's frame router (``hub.handle_message``); the first authenticated
        frame and every subsequent frame are pumped through it.
    send_json : Callable[[Any, dict[str, Any]], Awaitable[None]]
        The hub's per-socket send (``hub.send_json``), used to deliver the welcome.
    system : Callable[..., dict[str, Any]]
        The hub's system-message factory (``hub.system``), used to stamp the
        welcome with the hub id.
    online_agents : Callable[[], list[str]]
        Returns the current roster of registered agent names for the welcome.
    broadcast_presence : Callable[[str, str | None], Awaitable[None]]
        The hub's presence broadcast (``hub._broadcast_presence``), used to announce
        a departure when a named socket disconnects.
    drop_waits : Callable[[str], None]
        The hub's wait-graph pruning (``hub._drop_waits``), used to remove a
        departing agent's wait edges.
    forget_liveness : Callable[[str], None]
        The hub's recipient-liveness pruning (``hub._recipient_liveness.forget``),
        used to drop a departing agent's last-reaction record so the store stays
        bounded to currently connected identities.
    abort_uploads : Callable[[str], None] | None, default=None
        Discard private staging for this exact socket incarnation at teardown.
    agent_left : Callable[[str], None] | None, default=None
        Called with a bound name when its connection leaves; ``None`` calls
        nothing.
    """

    def __init__(
        self,
        clients: HubClientRegistry,
        capabilities: CapabilityRegistry,
        *,
        authenticator: TokenAuthenticator | None,
        auth_timeout: float,
        rate_limiter: RateLimiter | None,
        handle_message: Callable[[str | bytes, Any], Awaitable[None]],
        send_json: Callable[[Any, dict[str, Any]], Awaitable[None]],
        system: Callable[..., dict[str, Any]],
        online_agents: Callable[[], list[str]],
        broadcast_presence: Callable[[str, str | None], Awaitable[None]],
        drop_waits: Callable[[str], None],
        forget_liveness: Callable[[str], None],
        abort_uploads: Callable[[str], None] | None = None,
        agent_left: Callable[[str], None] | None = None,
    ) -> None:
        self._lock_renewal_session = uuid.uuid4().hex
        self._clients = clients
        self._capabilities = capabilities
        self._authenticator = authenticator
        self._auth_timeout = auth_timeout
        self._rate_limiter = rate_limiter
        self._handle_message = handle_message
        self._send_json = send_json
        self._system = system
        self._online_agents = online_agents
        self._broadcast_presence = broadcast_presence
        self._drop_waits = drop_waits
        self._forget_liveness = forget_liveness
        self._abort_uploads = abort_uploads
        self._agent_left = agent_left
        self._close_listeners: list[Callable[[Any], None]] = []
        self._welcome_fields: Callable[[Any], dict[str, Any]] | None = None

    def add_close_listener(self, listener: Callable[[Any], None]) -> None:
        """Call ``listener`` with every socket as it is unregistered.

        Listeners run in the order they were added. A failure in one is logged
        and the others and the cleanup still run.
        """
        self._close_listeners.append(listener)

    @property
    def lock_renewal_session(self) -> str:
        """Return this hub process's fence for supervised locks."""
        return self._lock_renewal_session

    def set_welcome_fields(self, fields: Callable[[Any], dict[str, Any]]) -> None:
        """Add the fields ``fields(websocket)`` returns to every welcome frame.

        Parameters
        ----------
        fields : Callable[[Any], dict[str, Any]]
            Returns the extra welcome fields of one connection.

        Raises
        ------
        RuntimeError
            If a provider is already set; one provider is supported.
        """
        if self._welcome_fields is not None:
            raise RuntimeError("a welcome field provider is already set")
        self._welcome_fields = fields

    async def register(self, websocket: Any) -> None:
        """Record a new socket; welcome it now only on an open hub.

        On a secured hub the welcome — which carries the online roster and the
        connection count — is withheld until the socket authenticates (see
        :meth:`~synapse_channel.core.hub.SynapseHub.handle_message`), so an
        unauthenticated client never learns who is online. An open hub has nothing
        to gate, so it is welcomed on connect.
        """
        self._clients.add_client(websocket)
        # Before any frame is read: the TLS state may be gone once the peer closes.
        capture_peer_certificate(websocket)
        logger.debug(
            "Client connected: %s (total=%d)",
            id(websocket),
            len(self._clients.connected_clients),
        )
        if self._authenticator is None:
            await self.send_welcome(websocket)

    async def unregister(self, websocket: Any) -> None:
        """Drop a socket, releasing its agent name and broadcasting departure."""
        for listener in self._close_listeners:
            try:
                listener(websocket)
            except Exception:
                logger.exception("a close listener failed for a closed socket")
        lost = self._clients.lost_name(websocket)
        name = self._clients.drop_client(websocket)
        self._end_uploads(websocket, name or lost)
        if name is not None:
            self._drop_waits(name)
            if self._agent_left is not None:
                self._agent_left(name)
            self._capabilities.forget(name)
            self._forget_liveness(name)
            if self._rate_limiter is not None:
                self._rate_limiter.forget(name)
            await self._broadcast_presence("left", name)
        logger.debug(
            "Client disconnected: %s (total=%d)",
            id(websocket),
            len(self._clients.connected_clients),
        )

    def _end_uploads(self, websocket: Any, name: str | None) -> None:
        """Discard the unfinished uploads that a connection began under ``name``."""
        if name is None or self._abort_uploads is None:
            return
        try:
            self._abort_uploads(f"{name}@{id(websocket)}")
        except Exception:
            logger.exception("cannot discard disconnected attachment upload")

    async def send_welcome(self, websocket: Any) -> None:
        """Send the welcome frame (roster, connection count, and wire version) to one socket."""
        await self._send_json(
            websocket,
            self._system(
                "Welcome to Synapse",
                msg_type=MessageType.WELCOME,
                target="self",
                connected_clients=len(self._clients.connected_clients),
                online_agents=self._online_agents(),
                protocol_version=WIRE_PROTOCOL_VERSION,
                release_sidecar=True,
                lock_renewal_session=self._lock_renewal_session,
                **(self._welcome_fields(websocket) if self._welcome_fields is not None else {}),
            ),
        )

    async def authenticate_or_close(self, websocket: Any) -> bool:
        """Process the first frame under the bind/auth deadline.

        Reads one frame within ``auth_timeout``, routes it, and reports whether
        the socket is now a bound client. On a secured hub the first frame must
        also authenticate (the token gate lives inside the message router and
        the withheld welcome is sent only after bind). On an open hub only a
        name-binding registration is required. A socket that sends nothing in
        time is closed (``4012``) so an idle connection cannot hold a slot; a
        first frame that fails to bind is closed (``4010``). A name that is taken
        away before the frame is finished ends the socket with the reason for that.

        Parameters
        ----------
        websocket : Any
            New connection whose first frame must bind it in time.

        Returns
        -------
        bool
            ``True`` when the socket bound a name, ``False`` when it timed out,
            disconnected, or failed to bind (the socket is closed in every
            ``False`` case that is not an already-dropped peer).
        """
        secured = self._authenticator is not None
        try:
            first = await asyncio.wait_for(websocket.recv(), timeout=self._auth_timeout)
        except TimeoutError:
            reason = "auth timeout" if secured else "registration timeout"
            await websocket.close(code=4012, reason=reason)
            return False
        except ConnectionClosed:
            return False
        await self._handle_message(first, websocket)
        if not self._clients.is_bound(websocket):
            # The first frame did not authenticate and/or bind a name; the token
            # gate may already have closed the socket, so closing again is
            # suppressed.
            # It may also have bound a name and lost it before the frame was finished:
            # then it ends the way that whoever took the name closes it.
            reason = "auth required" if secured else "registration required"
            ending = self._clients.ending_of(websocket) or Ending(4010, reason)
            with contextlib.suppress(Exception):
                await websocket.close(code=ending.code, reason=ending.reason)
            return False
        return True

    async def handler(self, websocket: Any) -> None:
        """Serve one client connection from registration to disconnect.

        Every hub — open or secured — requires a name-binding first frame within
        ``auth_timeout`` (see :meth:`authenticate_or_close`) so idle sockets cannot
        hold capacity or per-host slots forever. On a secured hub the first frame
        must also authenticate, and a separate unauthenticated-burst cap refuses a
        new socket (code ``4014``) while that many sockets are still in their
        pre-auth window.
        """
        if self._clients.at_capacity():
            await websocket.close(code=4013, reason="hub at capacity")
            return
        if self._clients.host_at_capacity(websocket):
            await websocket.close(code=4015, reason="too many connections from host")
            return
        if self._authenticator is not None and self._clients.unauthenticated_at_capacity():
            await websocket.close(code=4014, reason="too many unauthenticated connections")
            return
        try:
            await self.register(websocket)
            if self._authenticator is not None:
                self._clients.add_unauthenticated(websocket)
                try:
                    admitted = await self.authenticate_or_close(websocket)
                finally:
                    self._clients.discard_unauthenticated(websocket)
            else:
                admitted = await self.authenticate_or_close(websocket)
            if not admitted:
                return
            async for raw in websocket:
                await self._handle_message(raw, websocket)
        except ConnectionClosed:
            pass
        finally:
            await self.unregister(websocket)

    @staticmethod
    def install_signal_handlers(loop: asyncio.AbstractEventLoop, stop: asyncio.Event) -> None:
        """Wire ``SIGTERM``/``SIGINT`` to set ``stop`` for a graceful shutdown.

        Best-effort: a platform without signal support (e.g. the Windows proactor
        loop) raises ``NotImplementedError``, which is suppressed — the hub then
        simply runs until its task is cancelled.
        """
        for sig in (signal.SIGTERM, signal.SIGINT):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, stop.set)


_BACKLOG = 100
# A bound, not a measurement. A port taken for a later address closes every
# socket and starts again from port zero. A later address is never given a
# different port.
SHARED_PORT_ATTEMPTS = 8


class SharedPortError(SynapseError, OSError):
    """The name could not be bound to one port within ``SHARED_PORT_ATTEMPTS``."""

    code = "shared_port"


def shared_port_sockets(host: str, port: int) -> list[socket.socket] | None:
    """Bind every address of ``host`` to one port when ``port`` is zero.

    A fixed port is already shared by the server. Port zero is not: each
    resolved address would otherwise receive its own ephemeral port, and a
    client that dials another address of the same name would find nothing at
    the port the hub records. When the received port is taken for a later
    address, every socket opened for that attempt is closed and the bind
    starts again from port zero.

    Parameters
    ----------
    host : str
        The name the hub was asked to serve.
    port : int
        Requested port. Zero asks the kernel for a port.

    Returns
    -------
    list[socket.socket] | None
        Listening sockets that share one port, or ``None`` when the server
        should bind ``host`` and ``port`` itself. A name that resolves once,
        and any fixed port, take that path.

    Raises
    ------
    SharedPortError
        A later address could not take the received port within
        ``SHARED_PORT_ATTEMPTS`` attempts. The message names the addresses
        and the last port. No socket is left open.
    OSError
        The first bind failed or a later failure was unrelated to port
        availability. The original error is propagated without retrying.
    """
    if int(port) != 0:
        return None
    resolved = socket.getaddrinfo(host, 0, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)
    return bind_resolved_sockets((int(family), sockaddr) for family, _, _, _, sockaddr in resolved)


_Address = tuple[int, tuple[object, ...]]


def bind_resolved_sockets(resolved: Iterable[_Address]) -> list[socket.socket] | None:
    """Bind a pre-resolved set of local TCP addresses to one ephemeral port.

    Parameters
    ----------
    resolved : Iterable[_Address]
        Family and numeric socket address pairs from passive stream lookups.
        The supplied port is replaced. IPv6 scope is part of the address.

    Returns
    -------
    list[socket.socket] | None
        One nonblocking listener per distinct endpoint, in input order.
        The caller owns the sockets. Fewer than two distinct addresses
        return None so the caller can use its ordinary single bind.

    Raises
    ------
    OSError
        Invalid endpoint or a failure to open a listener.
    SharedPortError
        Every attempt encountered an occupied port on a later address.
    """
    addresses = _unique_addresses(resolved)
    if len(addresses) < 2:
        return None
    last_port = 0
    for _attempt in range(SHARED_PORT_ATTEMPTS):
        with contextlib.ExitStack() as cleanup:
            first = _listen(addresses[0], 0)
            cleanup.callback(first.close)
            opened = [first]
            assigned = int(first.getsockname()[1])
            try:
                for address in addresses[1:]:
                    listener = _listen(address, assigned)
                    cleanup.callback(listener.close)
                    opened.append(listener)
            except OSError as exc:
                if exc.errno != errno.EADDRINUSE:
                    raise
                last_port = assigned
                continue
            cleanup.pop_all()
            return opened
    names = " and ".join(str(sockaddr[0]) for _family, sockaddr in addresses)
    raise SharedPortError(f"could not bind {names} on one port; last port was {last_port}")


def _unique_addresses(resolved: Iterable[_Address]) -> list[_Address]:
    """Validate every endpoint before opening sockets, preserving resolver order."""
    found: list[_Address] = []
    seen: set[tuple[int, str, int]] = set()
    for family, sockaddr in resolved:
        if (family, len(sockaddr)) not in (
            (socket.AF_INET, 2),
            (socket.AF_INET6, 2),
            (socket.AF_INET6, 4),
        ):
            raise OSError("expected an IPv4 or IPv6 socket address")
        packed = socket.inet_pton(family, str(sockaddr[0]))
        host = socket.inet_ntop(family, packed)
        scope = 0
        address: tuple[object, ...] = (host, 0)
        if family == socket.AF_INET6:
            flow = _integer(sockaddr[2]) if len(sockaddr) == 4 else 0
            scope = _integer(sockaddr[3]) if len(sockaddr) == 4 else 0
            if not 0 <= flow <= 0xFFFFF or not 0 <= scope <= 0xFFFFFFFF:
                raise OSError("IPv6 flow or scope out of range")
            address = (host, 0, flow, scope)
        key = (family, host, scope)
        if key in seen:
            continue
        seen.add(key)
        found.append((family, address))
    return found


def _integer(value: object) -> int:
    """Return ``value`` when it is an integer address field."""
    if type(value) is int:
        return value
    raise OSError("address info did not carry an integer field")


def _listen(address: _Address, port: int) -> socket.socket:
    """Open one listening socket for ``address`` on ``port``."""
    family, sockaddr = address
    listening = socket.socket(family, socket.SOCK_STREAM)
    try:
        if family == socket.AF_INET6 and hasattr(socket, "IPV6_V6ONLY"):
            listening.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        if sys.platform == "win32":
            # Winsock's SO_REUSEADDR lets another socket listen on the same endpoint.
            # Sole ownership refuses that, and reports a taken port as in use.
            listening.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listening.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listening.bind((sockaddr[0], port, *sockaddr[2:]))
        listening.listen(_BACKLOG)
        listening.setblocking(False)
    except BaseException:
        listening.close()
        raise
    return listening
