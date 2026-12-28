# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — connection lifecycle helpers for the reusable client
"""Connection lifecycle helpers for :class:`synapse_channel.client.agent.SynapseAgent`."""

from __future__ import annotations

import asyncio
import errno
import os
from collections.abc import Callable, Coroutine
from typing import Any, Protocol

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosedError, InvalidHandshake

from synapse_channel.client.agent_delivery_session import AgentDeliverySession
from synapse_channel.client.agent_signing_identity import AgentSigningIdentity
from synapse_channel.client.agent_transport import AgentTransport
from synapse_channel.core.protocol import WIRE_PROTOCOL_VERSION, MessageType

DEFAULT_HUB_URI = "ws://localhost:8876"
"""Default hub URI; matches the hub's default bind port."""

HUB_URI_ENV_VAR = "SYNAPSE_URI"
"""Environment variable that overrides the default hub URI for the CLI."""

MAX_HUB_MESSAGE_BYTES = 8 * 1024 * 1024
"""Finite decompressed hub-response limit, aligned with cockpit live frames."""


def default_hub_uri() -> str:
    """Return the hub URI a command should use when ``--uri`` is not given.

    Reads the ``SYNAPSE_URI`` environment variable so an operator can point the
    whole CLI at a non-default hub — a remote coordinator, a second local hub on
    another port — without repeating ``--uri`` on every command. A blank or unset
    variable falls back to :data:`DEFAULT_HUB_URI`, the loopback hub. Resolved
    each time a parser is built, so every fresh CLI process reads the current
    environment; an explicit ``--uri`` on the command line still wins.
    """
    override = os.environ.get(HUB_URI_ENV_VAR, "").strip()
    return override or DEFAULT_HUB_URI


def _is_connection_refused(exc: OSError) -> bool:
    """Return whether an OS connection error is a refused hub connection."""
    if isinstance(exc, ConnectionRefusedError):
        return True
    if exc.errno == errno.ECONNREFUSED:
        return True
    text = str(exc)
    return "Connect call failed" in text and f"[Errno {errno.ECONNREFUSED}]" in text


LOCAL_SIZE_REFUSAL = "received hub message exceeds the client size limit"
"""Close reason recorded when this client, not the hub, refused a frame for its size."""


def _received_close(exc: ConnectionClosedError) -> tuple[int | None, str]:
    """Return the hub close diagnostic or the client's receive-size refusal.

    Reads the received Close frame (``exc.rcvd``) rather than the deprecated
    ``exc.code``/``exc.reason`` shortcuts. ``exc.rcvd`` is ``None`` when this side
    initiated the close. A local size refusal is reported as ``1009`` with an
    authored reason; other locally initiated closes have no hub diagnostic.
    """
    received = getattr(exc, "rcvd", None)
    if received is None:
        sent = getattr(exc, "sent", None)
        if getattr(sent, "code", None) == 1009:
            return 1009, LOCAL_SIZE_REFUSAL
        return None, ""
    code = getattr(received, "code", None)
    reason = str(getattr(received, "reason", "") or "")
    return code, reason


def _end_of_attempt(
    transport: AgentTransport, exc: InvalidHandshake | OSError | ConnectionClosedError
) -> str:
    """Record how a connection attempt ended and return the line that says so."""
    if isinstance(exc, TimeoutError) and transport.opening_unanswered:
        return "Error: the hub did not answer the opening of the connection in time."
    transport.record_answer()
    if isinstance(exc, InvalidHandshake):
        return "Error: WebSocket handshake failed. Check the hub URI and tunnel destination."
    if isinstance(exc, ConnectionClosedError):
        transport.record_close(*_received_close(exc))
    elif _is_connection_refused(exc):
        return "Error: could not connect. Is the hub running?"
    return f"Connection lost: {exc}"


async def _consume_frames(
    transport: AgentTransport,
    websocket: ClientConnection,
    dispatch: Callable[[str | bytes], Coroutine[Any, Any, None]],
) -> None:
    """Dispatch inbound frames from ``websocket`` and record a hub close before teardown."""
    try:
        async for raw in websocket:
            if not transport.running:
                break
            await dispatch(raw)
    except ConnectionClosedError as exc:
        transport.record_close(*_received_close(exc))
        raise


class _LifecycleAgent(Protocol):
    """Attributes and helper methods required by the lifecycle mixin."""

    name: str
    roles: tuple[str, ...]
    verbose: bool
    wake_capability: str
    signing: AgentSigningIdentity
    session: AgentDeliverySession
    transport: AgentTransport

    @property
    def connection(self) -> ClientConnection | None:
        """Socket of the current attempt, or ``None`` when detached."""
        raise NotImplementedError

    @property
    def heartbeat_interval(self) -> float:
        """Seconds between keepalive heartbeats."""
        raise NotImplementedError

    @property
    def ping_interval(self) -> float:
        """Seconds between client keepalive pings."""
        raise NotImplementedError

    @property
    def ping_timeout(self) -> float:
        """Seconds to wait for a ping reply."""
        raise NotImplementedError

    @property
    def ready_event(self) -> Any:
        """The event set by a welcome."""
        raise NotImplementedError

    @property
    def running(self) -> bool:
        """Whether the listener should keep reading."""
        raise NotImplementedError

    @property
    def token(self) -> str | None:
        """Bearer presented on the registration heartbeat."""
        raise NotImplementedError

    @property
    def uri(self) -> str:
        """Hub URI this agent connects to."""
        raise NotImplementedError

    @property
    def owner_lease(self) -> str:
        """The owner-lease token last granted for this seat."""
        raise NotImplementedError

    @property
    def request_lease(self) -> bool:
        """Whether registration asks for an ownership lease."""
        raise NotImplementedError

    @property
    def takeover(self) -> bool:
        """Whether registration asks the hub to evict a stale holder."""
        raise NotImplementedError

    async def _dispatch(self, raw: str | bytes) -> None:
        """Dispatch a raw frame received from the hub."""

    async def _heartbeat_loop(self) -> None:
        """Run the periodic heartbeat loop."""

    async def _heartbeat_tick(self) -> None:
        """Send one heartbeat tick if connected."""

    def _reset_attempt(self) -> None:
        """Clear the state a previous connection attempt left behind."""

    async def connect(self, *, open_timeout: float = 60.0) -> None:
        """Connect to the hub and process frames until disconnected."""

    async def send_message(
        self,
        msg_type: str,
        *,
        target: str = "all",
        payload: str = "",
        **extra: Any,
    ) -> None:
        """Send one message envelope to the hub."""


class AgentLifecycleMixin:
    """Manage WebSocket connection setup, readiness, heartbeat, and shutdown."""

    def _reset_attempt(self: _LifecycleAgent) -> None:
        """Clear the state a previous connection attempt left behind.

        Readiness, the delivery incarnation, the close diagnostics and the
        frame-signing session all belong to one connection. A signing session
        in particular must not outlive it: the next welcome opens a new one,
        and a frame signed for the old one in between would be refused.
        """
        self.transport.reset_attempt()
        self.session.reset_attempt()

    async def connect(self: _LifecycleAgent, *, open_timeout: float = 60.0) -> None:
        """Open the connection and run the inbound listener until it closes.

        Sends the registration heartbeat, starts the keepalive loop, then
        dispatches each inbound message to the callback. Connection failures are
        reported (when verbose) and end the loop. A refused or invalid WebSocket
        upgrade ends the attempt without propagating a transport traceback;
        callers still require a welcome before treating the hub as ready.

        Each call is one connection attempt that owns its state: readiness is
        cleared when the attempt starts and again when it ends, ``running`` is
        re-armed, the previous close diagnostics and frame-signing session are
        reset, and the attempt's heartbeat task is cancelled and awaited before
        the call returns, so a disconnected agent is never ready and a later
        call on the same agent connects afresh. The mailbox cursor and any
        owner lease survive across attempts. A second call while an attempt
        is still active is refused instead of racing the live listener.

        Parameters
        ----------
        open_timeout : float, default=60.0
            Seconds to wait for the hub to answer the opening of the connection, floored at
            ``0.1``. A machine accepts connections for a hub that stands still, and the hub
            answers them when it goes on. A refusal ends the attempt at once.

        Raises
        ------
        RuntimeError
            If another :meth:`connect` call on this agent has not returned yet.
        """
        self.transport.start_attempt(self.name)
        self._reset_attempt()
        heartbeat: asyncio.Task[None] | None = None
        try:
            async with connect(
                self.uri,
                ping_interval=self.ping_interval,
                ping_timeout=self.ping_timeout,
                open_timeout=max(open_timeout, 0.1),
                max_size=MAX_HUB_MESSAGE_BYTES,
            ) as websocket:
                self.transport.attach(websocket)
                if self.verbose:
                    print(f"[{self.name}] Online and connected to Synapse.")
                # Register identity immediately so presence and /who are accurate
                # before the first user-issued command. The token (if any) rides
                # this first message, which is where the hub gates authentication;
                # ``takeover`` asks the hub to evict a stale holder of this name.
                extra: dict[str, Any] = {}
                if self.token:
                    extra["token"] = self.token
                if self.takeover:
                    extra["takeover"] = True
                extra["wake_capability"] = self.wake_capability
                extra["protocol_version"] = WIRE_PROTOCOL_VERSION
                extra.update(self.session.registration_fields())
                if (identity_public_key := self.signing.identity_public_key()) is not None:
                    # Carry the public half of the signing key so a first-use
                    # hub can verify the registration self-contained and pin
                    # the name to it (trust-on-first-use); an operator-bundle
                    # hub simply ignores the field.
                    extra["identity_public_key"] = identity_public_key
                if self.request_lease:
                    # Opt into a hub ownership lease on the bound name; the hub
                    # answers a fresh grant with a lease_granted frame.
                    extra["lease"] = True
                if self.owner_lease:
                    # Present the persisted token so a leased name admits this
                    # reconnect as its owner instead of refusing it as a stranger.
                    extra["owner_lease"] = self.owner_lease
                if self.roles:
                    # Declare the roles this identity answers to so the hub binds them
                    # to this socket: /who shows them and a directed message to a role
                    # is delivered to its holder instead of counted a dead letter.
                    extra["roles"] = list(self.roles)
                extra.update(self.session.heartbeat_fields())
                await self.send_message(
                    MessageType.HEARTBEAT,
                    target="System",
                    payload="online",
                    sign_identity=True,
                    **extra,
                )
                heartbeat = asyncio.create_task(self._heartbeat_loop())
                self.transport.bind_heartbeat(heartbeat)

                await _consume_frames(self.transport, websocket, self._dispatch)
        except (InvalidHandshake, OSError, ConnectionClosedError) as exc:
            line = _end_of_attempt(self.transport, exc)
            if self.verbose:
                print(f"[{self.name}] {line}")
        finally:
            self.transport.close_listener()
            self.session.end_attempt()
            if heartbeat is not None:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)
            self.transport.release_attempt()

    async def wait_until_ready(self: _LifecycleAgent, timeout: float = 5.0) -> bool:
        """Wait until the hub's welcome message has been received.

        Parameters
        ----------
        timeout : float, default=5.0
            Maximum seconds to wait, floored at ``0.1``. Defaults to ``5.0``.

        Returns
        -------
        bool
            ``True`` if the welcome arrived in time, ``False`` on timeout.
        """
        try:
            await asyncio.wait_for(self.ready_event.wait(), timeout=max(timeout, 0.1))
            return True
        except TimeoutError:
            return False

    async def _heartbeat_loop(self: _LifecycleAgent) -> None:
        """Send a keepalive heartbeat every ``heartbeat_interval`` seconds."""
        while self.running:
            await asyncio.sleep(self.heartbeat_interval)
            await self._heartbeat_tick()

    async def _heartbeat_tick(self: _LifecycleAgent) -> None:
        """Send one keepalive heartbeat if the connection is open."""
        if self.connection is None:
            return
        await self.send_message(MessageType.HEARTBEAT, target="System", payload="alive")

    def start(self: _LifecycleAgent) -> None:
        """Run :meth:`connect` to completion on a fresh event loop.

        Intended as a blocking entry point for scripts. ``Ctrl+C`` is caught and
        reported instead of raising.
        """
        try:
            asyncio.run(self.connect())
        except KeyboardInterrupt:
            if self.verbose:
                print(f"\n[{self.name}] Shutting down.")
