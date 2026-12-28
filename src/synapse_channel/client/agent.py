# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — reusable async WebSocket client for joining the hub
"""Reusable asynchronous agent client for the Synapse hub.

:class:`SynapseAgent` wraps a single WebSocket connection to the hub: it sends
the registration heartbeat, keeps the connection alive with periodic
heartbeats, forwards every inbound message to a user callback, and exposes
typed helpers for the coordination verbs (chat, claim, release, and the
``state``/``who``/``history`` queries). It is the building block the worker,
the CLI, and any embedding application use to appear on the channel.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from websockets.asyncio.client import ClientConnection

from synapse_channel.client.agent_delivery_session import AgentDeliverySession
from synapse_channel.client.agent_dispatch import AgentDispatchMixin, MessageCallback
from synapse_channel.client.agent_lease_memory import AgentLeaseMemory, seat_store_name
from synapse_channel.client.agent_lifecycle import (
    DEFAULT_HUB_URI,
    HUB_URI_ENV_VAR,
    AgentLifecycleMixin,
    _is_connection_refused,
    default_hub_uri,
)
from synapse_channel.client.agent_outbound import AgentOutboundMixin
from synapse_channel.client.agent_queries import AgentQueryMixin
from synapse_channel.client.agent_signing_identity import AgentSigningIdentity
from synapse_channel.client.agent_transport import MINIMUM_HEARTBEAT_INTERVAL, AgentTransport
from synapse_channel.client.frame_signing_client import ClientFrameSession
from synapse_channel.core.capability_card_signing import (
    DEFAULT_CAPABILITY_CARD_LIFETIME_SECONDS,
)
from synapse_channel.core.wake_capability import WAKE_DIRECT, normalize_wake_capability

__all__ = [
    "DEFAULT_HUB_URI",
    "HUB_URI_ENV_VAR",
    "MINIMUM_HEARTBEAT_INTERVAL",
    "MessageCallback",
    "SynapseAgent",
    "_is_connection_refused",
    "default_hub_uri",
]


class SynapseAgent(AgentLifecycleMixin, AgentDispatchMixin, AgentOutboundMixin, AgentQueryMixin):
    """An async client that maintains one connection to the Synapse hub.

    Parameters
    ----------
    name : str
        Unique agent name presented to the hub.
    on_message_callback : MessageCallback | None, default=None
        Preferred: an ``async def`` called with every decoded inbound message.
        A synchronous callable that returns ``None`` is accepted for
        compatibility (only awaitables are awaited). Self-originated chat
        echoes are filtered out before the callback runs.
    uri : str, default=DEFAULT_HUB_URI
        Hub WebSocket URI. Defaults to :data:`DEFAULT_HUB_URI`.
    heartbeat_interval : float, default=20.0
        Seconds between keepalive heartbeats, clamped up to
        :data:`MINIMUM_HEARTBEAT_INTERVAL`. Defaults to ``20.0``.
    verbose : bool, default=True
        When ``True``, connection lifecycle notes are printed. Defaults to ``True``.
    token : str | None, default=None
        Shared-secret token presented on the registration message when the hub
        requires authentication. ``None`` sends no token (the default for an
        open, loopback hub).
    takeover : bool, default=False
        When ``True``, the registration asks the hub to evict a stale holder of
        ``name`` instead of failing with a name conflict. Defaults to ``False``.
    roles : tuple[str, ...], default=()
        Full ``<project>/<role>`` names this identity also answers to, declared on
        the registration heartbeat so the hub binds them — a directed message to a
        role then reaches this agent and the role shows in ``/who``. Empty by default.
    mailbox : bool, default=False
        When ``True``, the registration heartbeat declares ``mailbox: true`` and the
        agent's ``since_seq`` cursor, so a mailbox-capable hub replays the directed
        messages missed while offline; the agent then advances its cursor on every
        chat frame admitted by its acceptance gate and acknowledges live and replayed
        frames. The hub uses that receiver watermark for pending counts and can also
        confirm a deferred delivery receipt to the original sender. This does not
        acknowledge model processing. Defaults to ``False`` — an ordinary agent
        neither asks for a replay nor acks.
    mailbox_since_seq : int, default=0
        The durable journal ``seq`` the agent has already processed, used to seed
        the cursor so a caller that persists it across reconnects resumes from where
        it left off rather than replaying the whole retained window. Floored at ``0``
        (the whole window). Defaults to ``0``. A negative value means the cursor
        file is missing: the registration omits ``since_seq`` and the hub anchors
        at its tip.
    mailbox_for : str, default=""
        The identity whose backlog to replay, when it differs from ``name``. A
        wake-listener connects under a receive-only ``name`` (an ``-rx`` suffix) but
        waits on its bare identity, so it sets this to that identity and the hub
        filters the replay by it rather than by the connection name. Empty (the
        default) leaves the hub replaying the backlog for ``name`` itself — correct
        for an agent that connects under its own identity.
    mailbox_advance : Callable[[dict[str, Any]], bool] | None, default=None
        Gate consulted before the mailbox cursor advances past a chat frame (and
        before a live or replayed frame is acknowledged). A waiter that surfaces only a
        FILTERED subset of frames passes its wake filter here, so a frame it will
        never show cannot be silently consumed: an unadvanced cursor leaves the
        frame pending and a later (or correctly bound) waiter still receives it
        on replay. ``None`` (the default) advances on every chat frame — correct
        for an ordinary client whose callback processes everything it receives.
    wake_capability : str, default=WAKE_DIRECT
        Receiver capability declared on the registration heartbeat. Ordinary agents
        default to ``direct``; passive wait sockets and pane bridges override it.
    request_lease : bool, default=False
        When ``True``, the registration heartbeat declares ``lease: true``, asking
        the hub for an ownership lease on the bound name: the hub then admits a
        later claim on that name only when it presents the granted token, so a
        reconnect re-takes its own name and a stranger cannot squat it in the gap.
        Off by default — a client that does not opt in keeps classic first-come
        name semantics, and a pre-lease hub ignores the field entirely.
    owner_lease : str, default=""
        The lease token to present for the bound name, persisted from an earlier
        grant (see :mod:`synapse_channel.owner_lease`). Empty (the default)
        presents nothing, which is correct for a first claim. Updated in place
        when the hub grants a fresh lease.
    on_lease_granted : Callable[[str], None] | None, default=None
        Called with the token the moment the hub grants a lease, so the caller
        can persist it before the process exits. ``None`` (the default) only
        records the token on :attr:`owner_lease`.
    per_message_auth_key_id : str | None, default=None
        Key id used to sign mutating frames with per-message authentication.
        ``None`` leaves frame signing off.
    per_message_auth_secret : str | bytes | None, default=None
        HMAC secret paired with ``per_message_auth_key_id``. Both fields must be
        set to sign frames.
    identity_key_path : str | None, default=None
        Ed25519 identity key that signs the registration; ``None`` registers
        unsigned.
    identity_key_id : str, default=""
        Trust-bundle id of that identity key.
    capability_card_key_path : str | None, default=None
        Owner-only Ed25519 PEM used only to sign capability advertisements.
    capability_card_key_id : str, default=""
        Public id of ``capability_card_key_path`` in the hub's separate card trust
        bundle. A path and id must be supplied together.
    capability_card_project : str, default=""
        Optional assertion of the namespace prefix in ``name``. Signed live cards
        require a namespaced agent, and this value must match that hub-resolved prefix.
    capability_card_lifetime_seconds : float, default=DEFAULT_CAPABILITY_CARD_LIFETIME_SECONDS
        Lifetime recorded in each signed advertisement.
    machine_identity : bool, default=True
        Present the zero-config trust-on-first-use machine key when no explicit
        ``identity_key_path`` is given (the default). Resolution is best-effort:
        a core-only install or an unreadable key degrades to an unsigned
        connection with the module's stated one-time warning. Pass ``False``
        for a deliberately unsigned agent — a hub enforcing an identity pin for
        the name will then refuse the connection, by design. An explicit
        ``identity_key_path`` always wins over the machine default.
    ping_interval : float, default=20.0
        Seconds between client keepalive pings, so a half-open connection — a hub
        that was killed, an ungraceful restart, or an eviction whose close frame
        never arrived — is detected and :meth:`connect` returns instead of blocking
        forever. Without this a waiter can linger for days holding a dead socket.
        Defaults to ``20.0``.
    ping_timeout : float, default=60.0
        Seconds to wait for a ping reply before dropping the connection. Defaults
        to ``60.0``. A hub that stands still because its disk does not answer
        replies late, not never. A client that leaves in this time gives up its
        name and has to register it again, together with all the others.
    delivery_capabilities : dict[str, str] | None, default=None
        Version-three modes this process can actually execute. ``None`` means
        sender-only compatibility; a mapping creates a fresh in-memory session
        token and advertises only those native or emulated modes.
    persist_lease_epochs : bool, default=True
        Keep the fencing epoch of each lease this agent is granted on disk
        (:mod:`synapse_channel.client.lease_epoch_store`), so a later process
        of the same identity — ``synapse release`` after ``synapse lock``, or
        the commit hook after ``git-claim`` — still names the epoch its
        mutation acts under. On by default, so no call site can forget it;
        ``False`` keeps the memory in this process only. A release sidecar
        reads, writes and forgets that store under its owner's name, and
        never under the sidecar connection name.
    lease_epoch_root : Path | None, default=None
        Root of the epoch store; ``None`` uses
        ``$XDG_DATA_HOME/synapse/lease-epoch``.
    """

    def __init__(
        self,
        name: str,
        on_message_callback: MessageCallback | None = None,
        *,
        uri: str = DEFAULT_HUB_URI,
        heartbeat_interval: float = 20.0,
        verbose: bool = True,
        token: str | None = None,
        takeover: bool = False,
        roles: tuple[str, ...] = (),
        mailbox: bool = False,
        mailbox_since_seq: int = 0,
        mailbox_for: str = "",
        mailbox_advance: Callable[[dict[str, Any]], bool] | None = None,
        wake_capability: str = WAKE_DIRECT,
        request_lease: bool = False,
        owner_lease: str = "",
        on_lease_granted: Callable[[str], None] | None = None,
        per_message_auth_key_id: str | None = None,
        per_message_auth_secret: str | bytes | None = None,
        identity_key_path: str | None = None,
        identity_key_id: str = "",
        capability_card_key_path: str | None = None,
        capability_card_key_id: str = "",
        capability_card_project: str = "",
        capability_card_lifetime_seconds: float = DEFAULT_CAPABILITY_CARD_LIFETIME_SECONDS,
        machine_identity: bool = True,
        ping_interval: float = 20.0,
        ping_timeout: float = 60.0,
        delivery_capabilities: dict[str, str] | None = None,
        persist_lease_epochs: bool = True,
        lease_epoch_root: Path | None = None,
    ) -> None:
        self.name = name
        self.callback = on_message_callback
        self.verbose = bool(verbose)
        self.roles = tuple(roles)
        self.transport = AgentTransport(
            uri=uri,
            token=token,
            heartbeat_interval=heartbeat_interval,
            ping_interval=ping_interval,
            ping_timeout=ping_timeout,
        )
        self.wake_capability = normalize_wake_capability(wake_capability, default=WAKE_DIRECT)
        self.session = AgentDeliverySession(
            mailbox=mailbox,
            mailbox_since_seq=mailbox_since_seq,
            mailbox_for=mailbox_for,
            mailbox_advance=mailbox_advance,
            delivery_capabilities=delivery_capabilities,
        )
        self.lease_memory = AgentLeaseMemory(
            store_name=seat_store_name(name),
            persist=persist_lease_epochs,
            root=lease_epoch_root,
            request_lease=request_lease,
            owner_lease=owner_lease,
            on_lease_granted=on_lease_granted,
            takeover=takeover,
        )
        self.signing = AgentSigningIdentity(
            name=name,
            identity_key_path=identity_key_path,
            identity_key_id=identity_key_id,
            machine_identity=machine_identity,
            per_message_auth_key_id=per_message_auth_key_id,
            per_message_auth_secret=per_message_auth_secret,
            capability_card_key_path=capability_card_key_path,
            capability_card_key_id=capability_card_key_id,
            capability_card_project=capability_card_project,
            capability_card_lifetime_seconds=capability_card_lifetime_seconds,
        )

    @property
    def uri(self) -> str:
        """Hub URI this agent connects to."""
        return self.transport.uri

    @property
    def token(self) -> str | None:
        """Bearer presented on the registration heartbeat, if one was given."""
        return self.transport.token

    @property
    def connection(self) -> ClientConnection | None:
        """Socket of the current attempt, or ``None`` when detached."""
        return self.transport.connection

    @property
    def welcome_pending(self) -> bool:
        """Whether the last attempt opened a socket without receiving a welcome."""
        return self.transport.welcome_pending

    @property
    def heartbeat_interval(self) -> float:
        """Seconds between keepalive heartbeats, floored at the minimum."""
        return self.transport.heartbeat_interval

    @property
    def ping_interval(self) -> float:
        """Seconds between client keepalive pings."""
        return self.transport.ping_interval

    @property
    def ping_timeout(self) -> float:
        """Seconds to wait for a ping reply before dropping the connection."""
        return self.transport.ping_timeout

    @property
    def ready_event(self) -> asyncio.Event:
        """The event set by a welcome, the same object the transport holds."""
        return self.transport.ready_event

    @property
    def running(self) -> bool:
        """Whether the listener should keep reading."""
        return self.transport.running

    @running.setter
    def running(self, value: bool) -> None:
        """Stop or re-arm the listener."""
        self.transport.running = value

    @property
    def last_close_code(self) -> int | None:
        """Close code of the socket that just ended, or ``None``."""
        return self.transport.last_close_code

    @last_close_code.setter
    def last_close_code(self, value: int | None) -> None:
        """Record a close code from a caller that still writes this name."""
        self.transport.last_close_code = value

    @property
    def last_close_reason(self) -> str:
        """Close reason of the socket that just ended."""
        return self.transport.last_close_reason

    @last_close_reason.setter
    def last_close_reason(self, value: str) -> None:
        """Record a close reason from a caller that still writes this name."""
        self.transport.last_close_reason = value

    @property
    def lease_epochs(self) -> dict[str, int]:
        """The epoch map, the same object the lease memory holds."""
        return self.lease_memory.epochs

    @property
    def request_lease(self) -> bool:
        """Whether registration asks the hub for an ownership lease."""
        return self.lease_memory.request_lease

    @property
    def takeover(self) -> bool:
        """Whether registration asks the hub to evict a stale holder."""
        return self.lease_memory.takeover

    @property
    def owner_lease(self) -> str:
        """The owner-lease token last granted for this seat."""
        return self.lease_memory.owner_lease

    @property
    def on_lease_granted(self) -> Callable[[str], None] | None:
        """Hook invoked with the token as soon as a lease is granted."""
        return self.lease_memory.on_lease_granted

    @property
    def hub_id(self) -> str:
        """Hub identity from the latest welcome, or ``unknown`` before one arrives."""
        return self.session.hub_id

    @property
    def hub_protocol_version(self) -> int | None:
        """Protocol version from the latest welcome, or ``None`` before one arrives."""
        return self.session.hub_protocol_version

    @property
    def frame_session(self) -> ClientFrameSession | None:
        """Signing session of the current connection, set from each welcome."""
        return self.session.frame_session

    @property
    def delivery_capabilities(self) -> dict[str, str] | None:
        """Version-three modes this process can execute, or ``None`` when sender-only."""
        return self.session.delivery_capabilities

    @property
    def delivery_incarnation(self) -> str:
        """Incarnation bound from a delivery-session frame, or empty before one arrives."""
        return self.session.delivery_incarnation

    @property
    def delivery_ready_event(self) -> asyncio.Event:
        """The event set when an incarnation binds, the same object the session holds."""
        return self.session.delivery_ready_event

    @property
    def mailbox(self) -> bool:
        """Whether this connection replays a mailbox."""
        return self.session.mailbox

    @property
    def mailbox_for(self) -> str:
        """Identity whose backlog to replay, when it differs from the connection."""
        return self.session.mailbox_for

    @property
    def mailbox_advance(self) -> Callable[[dict[str, Any]], bool] | None:
        """Gate that refuses a chat frame before the cursor advances."""
        return self.session.mailbox_advance

    @property
    def mailbox_cursor(self) -> int:
        """Return the highest durable journal ``seq`` this agent has processed.

        Starts at the seeded ``mailbox_since_seq`` and advances as the agent sees
        chat frames, so a caller that persists it across reconnects — a waiter
        re-armed as a fresh process — can seed the next agent's ``mailbox_since_seq``
        and resume the backlog from where this one stopped rather than from zero.
        """
        return self.session.mailbox_cursor
