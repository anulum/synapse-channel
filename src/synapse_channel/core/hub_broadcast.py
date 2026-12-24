# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — fan out hub messages to sockets and named agents
"""Outbound messaging for the routing hub.

:class:`HubBroadcaster` owns how a message leaves the hub: serialising one frame to
a single socket, fanning a broadcast out to every socket the client registry admits
to fan-out (mirroring it to the relay log first), addressing one named agent, and
composing a presence update.
It reads the live socket registry rather than capturing it, mirrors through the
:class:`~synapse_channel.core.hub_relay.RelayMirror`, and takes the hub's system-message
factory and online-agents roster as injected callbacks, so it carries no back-reference
to the hub — the same callback-injection the client registry uses for sender resolution.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterable
from typing import Any

from synapse_channel.core.hub_clients import HubClientRegistry
from synapse_channel.core.hub_relay import RelayMirror
from synapse_channel.core.outbound_send import OutboundFrameDeferred, OutboundSender
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.receipt_receiver_evidence import TransportWrites
from synapse_channel.core.wake_capability import WAKE_UNKNOWN

BYSTANDER_WAIT_SECONDS = 0.5
"""Seconds one fan-out waits for clients whose outcome its caller does not report.

A client that stopped reading would otherwise hold the sender, and every client that
registers meanwhile, until the write deadline closes it. The short wait keeps a sender
from outrunning slow readers without limit.
"""


class HubBroadcaster:
    """Send hub messages to single sockets, every client, or a named agent.

    Parameters
    ----------
    clients : HubClientRegistry
        The live socket registry; its fan-out sockets
        (:meth:`~synapse_channel.core.hub_clients.HubClientRegistry.fanout_clients`)
        and ``agent_sockets`` are read fresh on each send so membership changes are
        always reflected.
    relay : RelayMirror
        Mirror every broadcast is written to before it fans out, so a disconnected
        observer can catch up from the file later.
    system : Callable[..., dict[str, Any]]
        The hub's system-message factory (``hub.system``), used to stamp a presence
        update with the hub id.
    online_agents : Callable[[], list[str]]
        Returns the current roster of registered agent names for the presence update.
    sender : OutboundSender | None, default=None
        Owner of the write deadlines; ``None`` uses the default deadlines.
    """

    def __init__(
        self,
        clients: HubClientRegistry,
        relay: RelayMirror,
        *,
        system: Callable[..., dict[str, Any]],
        online_agents: Callable[[], list[str]],
        sender: OutboundSender | None = None,
    ) -> None:
        self._clients = clients
        self._relay = relay
        self._system = system
        self._online_agents = online_agents
        self._sender = OutboundSender() if sender is None else sender
        self._writes: set[asyncio.Task[None]] = set()

    async def send_json(self, websocket: Any, data: dict[str, Any]) -> None:
        """Serialise and send one message to a single socket."""
        await self._sender.send(websocket, json.dumps(data))

    async def send_json_many(self, websocket: Any, frames: list[dict[str, Any]]) -> None:
        """Send a replay backlog, holding live frames to this socket until it ends.

        Parameters
        ----------
        websocket : Any
            Socket that receives the backlog.
        frames : list[dict[str, Any]]
            Replay frames in journal order.
        """
        await self._sender.send_backlog(websocket, [json.dumps(frame) for frame in frames])

    async def broadcast(
        self, data: dict[str, Any], *, recipients: Iterable[str] = ()
    ) -> frozenset[str]:
        """Mirror and fan out one frame, returning successful bound socket names.

        The message is mirrored to the relay log first — even with no socket
        connected — so the log captures it for a later observer. It then goes to the
        registry's fan-out sockets: every connected socket on an open hub, and only
        the authenticated, name-bound ones on a secured hub.

        Parameters
        ----------
        data : dict[str, Any]
            Frame to mirror and send.
        recipients : Iterable[str], default=()
            Names whose write the caller reports. The fan-out waits for each of them
            up to the write deadline, and for every other client only briefly.

        Returns
        -------
        frozenset[str]
            Names whose socket had taken the frame when the fan-out returned.
        """
        await self._relay.mirror_async(data)
        clients = self._clients.fanout_clients()
        owners = {socket: self._clients.socket_agent.get(socket) for socket in clients}
        if not clients:
            return frozenset()
        raw = json.dumps(data)
        capabilities = self._receipt_capabilities(data, owners.values())
        reported = set(recipients)
        awaited = {socket for socket, name in owners.items() if name in reported}
        results = await self._send_fanout(clients, raw, awaited)
        successful = frozenset(
            name
            for socket, result in zip(clients, results, strict=True)
            if result is None and (name := owners[socket]) is not None
        )
        return self._receipt_writes(successful, capabilities)

    async def broadcast_presence(self, event: str, agent: str | None = None) -> None:
        """Broadcast a presence update naming who joined or left."""
        await self.broadcast(
            self._system(
                "Presence update",
                msg_type=MessageType.PRESENCE_UPDATE,
                online_agents=self._online_agents(),
                event=event,
                agent=agent,
            )
        )

    async def send_to_agent(self, agent: str, data: dict[str, Any]) -> bool:
        """Send to a named agent's socket; return whether the send succeeded.

        A recipient can vanish between recipient resolution and this send — a
        channel member that disconnects mid fan-out leaves no live socket, and
        a socket that died before the hub pruned its binding fails the send —
        so both misses are reported as ``False``, never raised.
        """
        websocket = self._clients.agent_sockets.get(agent)
        if websocket is None:
            return False
        try:
            await self.send_json(websocket, data)
            return True
        except Exception:
            return False

    async def send_directed(
        self,
        data: dict[str, Any],
        *,
        names: Iterable[str],
        observers: Iterable[str] = (),
        sender_socket: Any = None,
    ) -> frozenset[str]:
        """Send one directed message to a named audience only, never the whole hub.

        The message is mirrored to the relay log first — exactly as
        :meth:`broadcast` does — so the durable feed still captures every directed
        message for the journal, a feeds-backed dashboard, and the federation
        follower; only the *live socket* fan-out is narrowed. It is delivered to the
        socket of each name in ``names`` (recipients and their ``-rx`` waiter sidecars)
        and in ``observers`` (granted ones) that is online, and, when given, back to
        ``sender_socket`` so the sender still sees its own message. Each socket is sent
        at most once, and a name with no live socket is skipped. The write to an
        observer or to the sender holds the fan-out only briefly.
        """
        await self._relay.mirror_async(data)
        sockets: set[Any] = set()
        if sender_socket is not None:
            sockets.add(sender_socket)
        reported = set(names)
        awaited: set[Any] = set()
        owners: dict[Any, set[str]] = {}
        for name in reported.union(observers):
            websocket = self._clients.agent_sockets.get(name)
            if websocket is not None:
                sockets.add(websocket)
                owners.setdefault(websocket, set()).add(name)
                if name in reported:
                    awaited.add(websocket)
        if not sockets:
            return frozenset()
        raw = json.dumps(data)
        audience = tuple(sockets)
        capabilities = self._receipt_capabilities(
            data, (name for names in owners.values() for name in names)
        )
        results = await self._send_fanout(audience, raw, awaited)
        successful = frozenset(
            name
            for socket, result in zip(audience, results, strict=True)
            if result is None
            for name in owners.get(socket, ())
        )
        return self._receipt_writes(successful, capabilities)

    async def _send_fanout(
        self, sockets: tuple[Any, ...], raw: str, awaited: set[Any]
    ) -> list[BaseException | None]:
        """Send one frame to each socket and wait for the ``awaited`` ones.

        A socket already in replay keeps the frame queued behind the replay and
        writes it after the backlog, in order. Fan-out waits for it at most one
        write deadline, and a frame still queued then records no receipt, so
        the rest of the fan-out is not held for the backlog.

        A write that is still open when the fan-out returns goes on by itself, in
        order, and ends with its own deadline. It counts as not delivered.
        """
        writes = [
            asyncio.create_task(self._sender.send(socket, raw, fanout=True)) for socket in sockets
        ]
        self._writes.update(writes)
        for write in writes:
            write.add_done_callback(self._settle_write)
        await asyncio.wait(writes, timeout=BYSTANDER_WAIT_SECONDS)
        reported = [
            write for socket, write in zip(sockets, writes, strict=True) if socket in awaited
        ]
        if reported:
            await asyncio.wait(reported)
        return [self._outcome(write) for write in writes]

    def _settle_write(self, write: asyncio.Task[None]) -> None:
        """Release a finished write and collect a failure nobody waits for."""
        self._writes.discard(write)
        self._outcome(write)

    @staticmethod
    def _outcome(write: asyncio.Task[None]) -> BaseException | None:
        """Return why a write did not deliver, or ``None`` when it did."""
        if not write.done():
            return OutboundFrameDeferred("the write goes on without its sender")
        return asyncio.CancelledError() if write.cancelled() else write.exception()

    def _receipt_capabilities(
        self, data: dict[str, Any], names: Iterable[str | None]
    ) -> dict[str, str] | None:
        """Capture declarations immediately before requested chat fanout."""
        if data.get("type") != MessageType.CHAT or not bool(data.get("receipt_requested")):
            return None
        return {name: self._clients.wake_capability_of(name) for name in names if name is not None}

    @staticmethod
    def _receipt_writes(
        successful: frozenset[str], capabilities: dict[str, str] | None
    ) -> frozenset[str]:
        """Retain unknown effects of failed named writes without widening success."""
        if capabilities is None:
            return successful
        evidence = {
            name: capability if name in successful else WAKE_UNKNOWN
            for name, capability in capabilities.items()
        }
        return TransportWrites(successful, evidence)
