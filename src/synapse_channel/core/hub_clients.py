# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — client connection accounting for the routing hub
"""Client connection accounting for the routing hub."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from functools import partial
from typing import Any

from synapse_channel.core.agent_session_attributes import (
    AgentSessionAttributes,
)
from synapse_channel.core.agent_session_attributes import (
    DeliverySession as DeliverySession,
)
from synapse_channel.core.connection_capacity import ConnectionCapacity
from synapse_channel.core.delivery_modes import DeliveryRefusal
from synapse_channel.core.hub_address import is_hub_qualified_name
from synapse_channel.core.hub_counters import HubCounters
from synapse_channel.core.identifiers import is_valid_sender
from synapse_channel.core.lease_receipt import ask_for_receipt, broke_off
from synapse_channel.core.name_departure import (
    SUPERSEDED,
    UNJUDGED,
    Departures,
    Ending,
    ended_holder_left,
    has_ended,
    settle_departure,
)
from synapse_channel.core.name_ownership import DEFAULT_LEASE_OFFLINE_TTL, NameOwnership
from synapse_channel.core.protocol import SENDER_HUB, MessageType
from synapse_channel.core.release_sidecar import release_connection_name
from synapse_channel.core.role_mailbox import is_role_mailbox_key
from synapse_channel.core.takeover_policy import TakeoverPolicy
from synapse_channel.core.terminal_text import terminal_name

logger = logging.getLogger("synapse.hub")

_RESERVED_AGENT_NAMES = frozenset({SENDER_HUB.casefold(), "synapse", "system"})
"""Global names reserved for hub and protocol provenance."""


def _disallowed_sender_refusal(sender: str) -> tuple[str, str, str] | None:
    """Return ``(log_prefix, payload, close_reason)`` for a reserved or invalid sender.

    Reserved names are judged before the identifier grammar so existing protocol
    provenance and ``@``-qualified refusals keep their exact ``reserved identity``
    close reason and payload wording.
    """
    if HubClientRegistry.is_reserved_sender(sender):
        text = (
            f"Name '{sender}' uses the '@' form reserved for seats on peer hubs. "
            "Choose a local agent name without '@'."
            if is_hub_qualified_name(sender)
            else f"Name '{sender}' is reserved for hub protocol provenance. "
            "Choose a non-reserved agent name."
        )
        return ("reserved identity refused", text, "reserved identity")
    if not is_valid_sender(sender):
        text = (
            f"Name '{terminal_name(sender)}' is not a valid agent identifier. "
            "Use 1-256 ASCII characters (letters, digits, '.', '_', '-') with at most "
            "one '/' namespace separator, and not 'all'."
        )
        return ("invalid identity refused", text, "invalid identity")
    return None


class HubClientRegistry:
    """Own live socket sets, name bindings, and admission predicates."""

    def __init__(
        self,
        *,
        counters: HubCounters | None = None,
        max_clients: int,
        max_unauth_clients: int | None,
        max_connections_per_host: int | None,
        takeover_cooldown: float,
        clock: Callable[[], float],
        takeover_oscillation_window: float = 30.0,
        takeover_oscillation_threshold: int = 5,
        takeover_quarantine: float = 60.0,
        lease_offline_ttl: float = DEFAULT_LEASE_OFFLINE_TTL,
        secured: bool = False,
        name_revoked: Callable[[str], None] = lambda name: None,
    ) -> None:
        self.counters = counters if counters is not None else HubCounters()
        self._clock = clock
        self._secured = secured
        self._name_revoked = name_revoked
        self._capacity = ConnectionCapacity(
            max_clients=max_clients,
            max_unauth_clients=max_unauth_clients,
            max_connections_per_host=max_connections_per_host,
            remote_host=HubClientRegistry.remote_host,
        )
        self._takeover = TakeoverPolicy(
            cooldown=takeover_cooldown,
            window=takeover_oscillation_window,
            threshold=takeover_oscillation_threshold,
            quarantine=takeover_quarantine,
            counters=self.counters,
            clock=clock,
        )
        self._sessions = AgentSessionAttributes()
        self.ownership = NameOwnership(clock=clock, offline_ttl=lease_offline_ttl)
        self.connected_clients: set[Any] = set()
        self.unauth_clients: set[Any] = set()
        self.agent_sockets: dict[str, Any] = {}
        self.socket_agent: dict[Any, str] = {}
        self.socket_quota_principals: dict[Any, str] = {}
        self._socket_identity_proofs: dict[Any, tuple[str, str]] = {}
        self._spent: dict[Any, tuple[str, Ending | None]] = {}
        self._departures: Departures = {}
        self._claims: dict[Any, str] = {}
        self._unannounced: set[str] = set()
        self._revoked: dict[str, Any] = {}
        self._detached: set[asyncio.Task[None]] = set()

    @property
    def max_clients(self) -> int:
        """Total live sockets the hub will hold."""
        return self._capacity.max_clients

    @property
    def max_unauth_clients(self) -> int:
        """Sockets allowed to sit in the pre-authentication window."""
        return self._capacity.max_unauth_clients

    @property
    def max_connections_per_host(self) -> int | None:
        """Sockets allowed from one remote host, or ``None`` when uncapped."""
        return self._capacity.max_connections_per_host

    @property
    def takeover_cooldown(self) -> float:
        """Minimum gap between accepted takeovers of one name."""
        return self._takeover.cooldown

    @property
    def takeover_oscillation_window(self) -> float:
        """How far back oscillation stamps still count."""
        return self._takeover.window

    @property
    def takeover_oscillation_threshold(self) -> int:
        """Accepted takeovers inside the window that open a quarantine."""
        return self._takeover.threshold

    @property
    def takeover_quarantine(self) -> float:
        """How long a quarantine pins the current owner."""
        return self._takeover.quarantine

    @property
    def agent_roles(self) -> dict[str, tuple[str, ...]]:
        """The role map, the same object the hub holds."""
        return self._sessions.roles

    def at_capacity(self) -> bool:
        """Return whether the total connection table is full."""
        return len(self.connected_clients) >= self.max_clients

    def unauthenticated_at_capacity(self) -> bool:
        """Return whether the pre-authentication connection table is full."""
        return len(self.unauth_clients) >= self.max_unauth_clients

    def host_at_capacity(self, websocket: Any) -> bool:
        """Return whether ``websocket``'s remote host already holds its socket cap."""
        return self._capacity.host_at_capacity(websocket)

    def fanout_clients(self) -> tuple[Any, ...]:
        """Return the sockets a one-to-many write may reach.

        On an open hub that is every connected socket. On a secured hub it is only
        the sockets bound to a name: a socket binds a name only after its first frame
        passed the token gate, so a socket still in its pre-authentication window
        receives no fan-out, and neither does one whose name was revoked or taken
        over. This is an allow-list on purpose: a socket that is connected but not
        bound is left out, whatever state it is in. Writes to one socket, such as a
        refusal, the welcome or a replay, do not come through here.

        Returns
        -------
        tuple[Any, ...]
            The sockets, in the connection table's order.
        """
        if not self._secured:
            return tuple(self.connected_clients)
        return tuple(socket for socket in self.connected_clients if socket in self.socket_agent)

    def add_client(self, websocket: Any) -> None:
        """Record a newly admitted socket."""
        self.connected_clients.add(websocket)
        self._capacity.note_connected(websocket)

    def drop_client(self, websocket: Any) -> str | None:
        """Drop a socket and return the active agent name that disappeared, if any.

        A name whose registration was not complete yet was never announced as online, so
        it does not count as one that disappeared. A fresh lease goes with a connection
        that broke off before its client had the token. A revoked name disappears with
        the connection that held it, unless its seat has come back in the meantime.
        """
        self.connected_clients.discard(websocket)
        self.socket_quota_principals.pop(websocket, None)
        self._socket_identity_proofs.pop(websocket, None)
        lost, _ending = self._spent.pop(websocket, (None, None))
        self._capacity.note_disconnected(websocket)
        name = self.socket_agent.pop(websocket, None)
        announced = False
        if name is not None and self.agent_sockets.get(name) == websocket:
            announced = name not in self._unannounced
            self._unannounced.discard(name)
            self.agent_sockets.pop(name, None)
            self._sessions.clear(name)
            if broke_off(websocket):
                self.ownership.release_unconfirmed(name)
            self.ownership.mark_offline(name)
        settle_departure(self._departures, websocket)
        if lost is not None and self._revoked.get(lost) is websocket:
            del self._revoked[lost]
            return lost
        return name if announced else None

    def revoke_name(self, name: str, *, ending: Ending | None = None) -> Any | None:
        """Detach ``name`` and release its ownership lease for operator recovery.

        This is the synchronous half of a governed reclaim, whether explicit
        break-glass or a consume-stale holder whose recovery TTL elapsed. The caller
        has already passed policy and removed the durable identity pin; detaching
        both registry maps before its next ``await`` prevents a new claimant from
        racing with a socket that still appears to own the name.
        The returned socket remains in ``connected_clients`` until its normal
        connection teardown runs, so the caller may send a final notice and
        close it without bypassing connection accounting.

        A claim on the name that is still being decided was proven before the
        revocation. It loses its right to register too and is refused.

        Parameters
        ----------
        name : str
            Agent identity whose live binding and lease are revoked.
        ending : Ending | None, default=None
            How the caller closes the connection (see :meth:`ending_of`).

        Returns
        -------
        Any | None
            The previously bound socket, or ``None`` when the name was offline.
        """
        websocket = self.agent_sockets.pop(name, None)
        if websocket is not None:
            self._take_name_from(websocket, name, ending)
            if name not in self._unannounced:
                self._revoked[name] = websocket
                self._name_revoked(name)
        self.revoke_claims(name)
        self._unannounced.discard(name)
        self._sessions.clear(name)
        self.ownership.release(name)
        return websocket

    def revoke_seat(
        self, name: str, *, keep: bool = False, ending: Ending | None = None
    ) -> tuple[Any, ...]:
        """Detach ``name`` and its release connection after their key was revoked.

        The release connection of a seat proves itself with the seat's key, so what ends
        the key ends it as well.

        Parameters
        ----------
        name : str
            Agent identity whose key was revoked.
        keep : bool, default=False
            Leave the seat's own connection and refuse only the undecided claims on it.
        ending : Ending | None, default=None
            How the caller closes the connections (see :meth:`ending_of`).

        Returns
        -------
        tuple[Any, ...]
            The connections that lost a name, for the caller to close.
        """
        if keep:
            self.revoke_claims(name)
        held = (
            None if keep else self.revoke_name(name, ending=ending),
            self.revoke_name(release_connection_name(name), ending=ending),
        )
        return tuple(websocket for websocket in held if websocket is not None)

    def revoke_claims(self, name: str) -> None:
        """Refuse every claim on ``name`` that is not decided yet.

        Its proof is older than the change that ends it: a revocation of the name, or a
        new key of the seat that holds it, whose own connection goes on.
        """
        self._spent.update(dict.fromkeys(self.undecided_claims(name), (name, None)))

    def revoke_other_claims(self, name: str, websocket: Any) -> None:
        """Refuse every claim on ``name`` that is not decided yet, except that of ``websocket``.

        Its proof gave the name its first key. The other claims were admitted before the name
        had one, whatever they brought with them.
        """
        others = (claim for claim in self.undecided_claims(name) if claim is not websocket)
        self._spent.update(dict.fromkeys(others, (name, None)))

    def settle_first_key(self, name: str, websocket: Any) -> None:
        """End what was admitted before ``name`` got its first key, except ``websocket``.

        The release connection has to prove the same key. Before the pin nobody could judge
        that, so the connection that holds its name ends as well as the claims on it. It
        loses the name at once and is closed apart: a client that does not answer the close
        must not hold up the registration that proved the key.

        Parameters
        ----------
        name : str
            Agent identity that is pinned to its first key.
        websocket : Any
            The connection that proved the key and goes on.
        """
        self.revoke_other_claims(name, websocket)
        unjudged = self.revoke_name(release_connection_name(name), ending=UNJUDGED)
        if unjudged is not None:
            closing = asyncio.get_running_loop().create_task(
                self.close_socket(unjudged, code=UNJUDGED.code, reason=UNJUDGED.reason),
                name="synapse-close-unjudged",
            )
            self._detached.add(closing)
            closing.add_done_callback(self._detached.discard)

    async def end_detached(self) -> None:
        """Cancel and join what still waits for a client when the hub has stopped.

        These are the open closings and the open questions about a token. A stop that was
        interrupted does not wait for every client's answer.
        """
        for task in self._detached:
            task.cancel()
        await asyncio.gather(*self._detached, return_exceptions=True)

    def belongs_to_another(self, name: str, claim: dict[str, Any], websocket: Any) -> bool:
        """Return whether ``claim`` on ``name`` is refused because another client has the name.

        Either the name is leased and the claim does not show the token, or a live
        connection holds it and the claim does not take it over, or does so too soon. A
        claim whose own connection has ended gives way to every holder, and nobody else
        gives way to a holder that has ended.
        """
        if self.ownership.is_leased(name):
            return not self.ownership.matches(name, str(claim.get("owner_lease") or ""))
        holder = self.agent_sockets.get(name)
        if holder is None or holder is websocket:
            return False
        if has_ended(websocket) or has_ended(holder):
            return has_ended(websocket)
        return not claim.get("takeover") or self._takeover.refuses(name, self._clock())

    def undecided_claims(self, name: str) -> tuple[Any, ...]:
        """Return the connections whose claim on ``name`` the hub has not decided yet."""
        return tuple(claimant for claimant, claimed in self._claims.items() if claimed == name)

    @contextmanager
    def claiming(self, name: str, websocket: Any) -> Iterator[None]:
        """Let a revocation of ``name`` reach a claim that is not decided yet.

        A claim is proven first and bound later, and both can wait. Without this, a name
        that was revoked in between would go to a claim whose proof no longer counts.
        """
        self._claims[websocket] = name
        try:
            yield
        finally:
            self._claims.pop(websocket, None)

    def _take_name_from(self, websocket: Any, name: str, ending: Ending | None) -> None:
        """Detach a live socket from ``name`` and end its right to register."""
        self.socket_agent.pop(websocket, None)
        self._spent[websocket] = (name, ending)
        settle_departure(self._departures, websocket)

    def is_spent(self, websocket: Any) -> bool:
        """Return whether the socket lost its name while it was connected.

        A connection registers once. The hub is about to close a spent socket, and
        what its former token, key and quota had settled must not serve another name
        in the meantime. The mark is set in the step that takes the name, before any
        other task can run, and it goes with the socket.
        """
        return websocket in self._spent

    def lost_name(self, websocket: Any) -> str | None:
        """Return the name that a spent socket held or claimed, until the socket is dropped.

        What the hub keeps under the name and the connection together, such as an
        unfinished upload, ends with the connection and needs the name for it.

        Parameters
        ----------
        websocket : Any
            The connection.

        Returns
        -------
        str | None
            The lost name, or ``None`` when the connection lost none.
        """
        lost, _ending = self._spent.get(websocket, (None, None))
        return lost

    def ending_of(self, websocket: Any) -> Ending | None:
        """Return how a connection that lost its name ends, or ``None`` when nobody said.

        A connection holds its name before its first frame is finished. When the name is
        taken in that time, the end of the frame and the close by whoever took the name
        come in any order. Both use this, so the client always learns the real reason.

        Parameters
        ----------
        websocket : Any
            The connection.

        Returns
        -------
        Ending | None
            The code and reason that whoever took the name gave with it.
        """
        _lost, ending = self._spent.get(websocket, (None, None))
        return ending

    def add_unauthenticated(self, websocket: Any) -> None:
        """Record a socket in its secured-hub pre-authentication window."""
        self.unauth_clients.add(websocket)

    def discard_unauthenticated(self, websocket: Any) -> None:
        """Remove a socket from the secured-hub pre-authentication window."""
        self.unauth_clients.discard(websocket)

    def is_bound(self, websocket: Any) -> bool:
        """Return whether the socket has already bound an agent name."""
        return websocket in self.socket_agent

    def set_quota_principal(self, websocket: Any, principal: str) -> None:
        """Bind a non-empty claim-quota principal to one admitted socket.

        The binding is connection metadata, never a client-asserted frame field.
        Secured connections receive a credential fingerprint; open connections
        receive the ingress-derived remote-host fallback. Re-registration on the
        same socket cannot replace it because authentication runs only once.
        """
        value = principal.strip()
        if value:
            self.socket_quota_principals.setdefault(websocket, value)

    def quota_principal(self, websocket: Any, *, fallback_agent: str) -> str:
        """Return the socket's quota bucket or a compatibility fallback.

        Production ingress always binds a principal before sender resolution. The
        agent fallback preserves direct/unit integrations that invoke handlers
        without traversing ingress; it does not weaken the network path.
        """
        return self.socket_quota_principals.get(websocket, f"legacy-agent:{fallback_agent}")

    @staticmethod
    def is_reserved_sender(sender: str) -> bool:
        """Return whether ``sender`` impersonates a protocol or peer-hub identity.

        Matching is case-insensitive because downstream presentation layers may
        normalise case. Only the complete global name is reserved; a project-scoped
        identity such as ``PROJ/system`` remains an ordinary agent address. Every
        name containing ``@`` is reserved as well: that form denotes a seat on a
        peer hub (:mod:`synapse_channel.core.hub_address`), so a local client may
        never present a forwarded sender or a remote target as its own name. A name
        starting with ``role:`` is the mailbox key of a role
        (:mod:`synapse_channel.core.role_mailbox`), so no connection may take it.
        """
        return (
            sender.casefold() in _RESERVED_AGENT_NAMES
            or is_hub_qualified_name(sender)
            or is_role_mailbox_key(sender)
        )

    def record_identity_proof(self, websocket: Any, sender: str, key_id: str) -> None:
        """Remember that ``websocket`` registered as ``sender`` with a signature under ``key_id``.

        The caller records only a registration it verified against the operator's identity
        trust bundle; a trust-on-first-use proof, whose key the client chose, is never
        recorded.
        """
        self._socket_identity_proofs[websocket] = (sender, key_id)

    def identity_proof(self, websocket: Any) -> tuple[str, str] | None:
        """Return ``(sender, key_id)`` while ``websocket`` is still bound to that sender."""
        proof = self._socket_identity_proofs.get(websocket)
        if proof is None or self.socket_agent.get(websocket) != proof[0]:
            return None
        return proof

    def bound_agent(self, websocket: Any) -> str | None:
        """Return the agent name bound to the socket, if any."""
        return self.socket_agent.get(websocket)

    def set_agent_socket(self, sender: str, websocket: Any) -> bool:
        """Complete the registration of ``sender``; return whether it was newly online.

        The name belongs to ``websocket`` since :meth:`resolve_sender` bound it. Only now
        may it be announced, once, and by the connection that holds it at this moment.
        """
        is_new_agent = sender in self._unannounced or sender not in self.agent_sockets
        self._unannounced.discard(sender)
        self._revoked.pop(sender, None)
        self.agent_sockets[sender] = websocket
        return is_new_agent

    def _owns(self, name: str, websocket: Any) -> bool:
        """Return whether ``websocket`` is the live owner of ``name``."""
        return (
            self.agent_sockets.get(name) is websocket and self.socket_agent.get(websocket) == name
        )

    def bind_protocol_version(self, name: str, websocket: Any, version: int | None) -> int:
        """Bind a peer's advertised wire version to its currently owned socket."""
        if not self._owns(name, websocket):
            raise DeliveryRefusal("unauthorised_requester", "socket is not bound to the identity")
        return self._sessions.bind_protocol_version(name, version)

    def protocol_version_of(self, name: str) -> int:
        """Return the bound peer version, or legacy version one when absent."""
        return self._sessions.protocol_version_of(name)

    def bind_delivery_session(
        self,
        name: str,
        websocket: Any,
        *,
        token: object,
        capabilities: object,
        hub_id: str,
    ) -> DeliverySession:
        """Bind a verified version-three session to its current authenticated socket.

        The caller must have completed the hub's name and identity gates. The
        256-bit process token is never stored: only a hub/name-separated digest
        is public. Reconnect with the same in-memory token retains the
        incarnation; a fresh process receives a different one.
        """
        if not self._owns(name, websocket):
            raise DeliveryRefusal("unauthorised_requester", "socket is not bound to the identity")
        return self._sessions.bind_delivery_session(
            name, token=token, capabilities=capabilities, hub_id=hub_id
        )

    def delivery_session(self, name: str) -> DeliverySession | None:
        """Return a copy of the current socket's advertised delivery contract."""
        return self._sessions.delivery_session(name)

    def set_roles(self, name: str, roles: tuple[str, ...]) -> None:
        """Bind the roles ``name`` answers to, replacing any previous set.

        An empty tuple clears the binding, so a re-register that drops a role removes
        it. Roles are additional ``<project>/<role>`` addresses, not exclusive — a role
        may be held by more than one agent, and a message to it reaches every holder.
        """
        self._sessions.set_roles(name, roles)

    def roles_of(self, name: str) -> tuple[str, ...]:
        """Return the roles ``name`` currently answers to (empty tuple if none)."""
        return self._sessions.roles_of(name)

    def set_wake_capability(self, name: str, capability: str) -> None:
        """Bind ``name`` to a declared receiver wake capability."""
        self._sessions.set_wake_capability(name, capability)

    def wake_capability_of(self, name: str) -> str:
        """Return ``name``'s declared wake capability, or ``unknown`` if absent."""
        return self._sessions.wake_capability_of(name)

    def _classify_takeover(self, sender: str, now: float) -> str:
        """Decide a takeover and leave every takeover map on the policy."""
        return self._takeover.classify(sender, now)

    async def _admit_owner(
        self,
        sender: str,
        websocket: Any,
        *,
        lease_requested: bool,
        send_json: Callable[[Any, dict[str, Any]], Awaitable[None]],
        system: Callable[..., dict[str, Any]],
    ) -> None:
        """Complete a successful bind: freeze lease expiry and grant when asked.

        Runs at every bind site the moment the registry maps point at the new
        owner. The lease mint happens in the synchronous prefix — before the
        grant frame's send awaits — so from the instant a takeover swap or a
        fresh bind completes, a concurrently arriving claim on the same name
        already sees the lease and is gated on its token. The grant frame goes
        only to the owning socket, never a broadcast: the token is a bearer
        credential. A socket that has ended already gets no lease, because nobody
        would have its token and the name would be locked until the lease lapses. Whether
        the token arrived is asked afterwards (:mod:`~synapse_channel.core.lease_receipt`).

        The claim is decided here. A revocation that comes later finds the holder.

        Parameters
        ----------
        sender : str
            The name that just bound.
        websocket : Any
            The socket that now owns it, and the only recipient of the grant.
        lease_requested : bool
            Whether the claimant opted into ownership leasing (the
            registration frame's ``lease`` field). Without it no lease is
            minted, preserving classic semantics for pre-lease clients.
        send_json : Callable[[Any, dict[str, Any]], Awaitable[None]]
            Coroutine used to deliver the grant frame.
        system : Callable[..., dict[str, Any]]
            Factory for the grant frame payload.
        """
        self._claims.pop(websocket, None)
        self.ownership.mark_online(sender)
        if not lease_requested or self.ownership.is_leased(sender) or has_ended(websocket):
            return
        token = self.ownership.grant(sender)
        await send_json(
            websocket,
            system(
                f"Ownership lease granted for '{sender}'. Persist the token and "
                "present it as owner_lease on every reconnect.",
                msg_type=MessageType.LEASE_GRANTED,
                target=sender,
                owner_lease=token,
                lease_name=sender,
            ),
        )
        ask_for_receipt(self._detached, websocket, partial(self.ownership.confirm, sender, token))

    async def _replace_owner(
        self,
        sender: str,
        websocket: Any,
        former: Any,
        *,
        lease_requested: bool,
        send_json: Callable[[Any, dict[str, Any]], Awaitable[None]],
        system: Callable[..., dict[str, Any]],
    ) -> None:
        """Carry out an accepted takeover and close the connection that lost the name.

        Swap-then-close: both maps point to the new owner before the close handshake
        awaits. The eviction used to leave ``agent_sockets[sender]`` pointing at the
        dying socket across that await, so a concurrent directed send resolved a
        closed socket and a concurrent takeover of the same name read the
        already-evicted owner and co-bound a second live socket.
        """
        self._take_name_from(former, sender, SUPERSEDED)
        self.socket_agent[websocket] = sender
        self.agent_sockets[sender] = websocket
        logger.info(
            "takeover accepted sender=%s requester_host=%s previous_host=%s reason=superseded",
            sender,
            self.remote_host(websocket),
            self.remote_host(former),
        )
        # The lease mint inside _admit_owner shares the swap's atomic prefix: it
        # runs before this coroutine next suspends, so a concurrent claim already
        # sees the lease it must match.
        try:
            await self._admit_owner(
                sender,
                websocket,
                lease_requested=lease_requested,
                send_json=send_json,
                system=system,
            )
        finally:
            # The new owner may be gone before its grant is sent. The former
            # connection holds no name any more and has to end all the same.
            await self.close_socket(former, code=SUPERSEDED.code, reason=SUPERSEDED.reason)

    async def _until_ended_holder_left(self, sender: str, websocket: Any) -> None:
        """Wait while a connection that has ended still holds ``sender``.

        The caller then decides on the holder it finds: none, a live one, or one that did
        not get to its end in time. A claimant that has ended while it waited gave up. It
        is spent: neither this claim nor a later frame of it takes the name.
        """

        def ended_holder() -> Any | None:
            holder = self.agent_sockets.get(sender)
            return holder if holder is not None and has_ended(holder) else None

        if await ended_holder_left(self._departures, ended_holder) and has_ended(websocket):
            self._spent[websocket] = (sender, None)

    async def _refuse_damped_takeover(self, sender: str, websocket: Any) -> bool:
        """Close a takeover that the cooldown or the quarantine forbids.

        Parameters
        ----------
        sender : str
            The name that the takeover claims.
        websocket : Any
            The connection that claims it.

        Returns
        -------
        bool
            Whether the takeover was refused and its connection closed.
        """
        verdict = self._classify_takeover(sender, self._clock())
        if verdict == "quarantine_enter":
            logger.warning(
                "takeover quarantine sender=%s requester_host=%s "
                "reason=oscillation; pinning current owner for %.0fs",
                sender,
                self.remote_host(websocket),
                self.takeover_quarantine,
            )
        if verdict in ("quarantine_enter", "quarantine_active"):
            await self.close_socket(websocket, code=4014, reason="takeover quarantine")
            return True
        if verdict == "cooldown":
            logger.info(
                "takeover refused sender=%s requester_host=%s reason=takeover cooldown",
                sender,
                self.remote_host(websocket),
            )
            await self.close_socket(websocket, code=4014, reason="takeover cooldown")
            return True
        return False

    async def _refuse_conflict(
        self,
        sender: str,
        websocket: Any,
        *,
        send_json: Callable[[Any, dict[str, Any]], Awaitable[None]],
        system: Callable[..., dict[str, Any]],
    ) -> None:
        """Answer a claim on a name that is in use, and close its connection."""
        logger.info(
            "name conflict sender=%s requester_host=%s holder_host=%s reason=name conflict",
            sender,
            self.remote_host(websocket),
            self.remote_host(self.agent_sockets.get(sender)),
        )
        await send_json(
            websocket,
            system(
                f"Name '{sender}' is already online from another session. Use a unique --name.",
                msg_type="name_conflict",
                target=sender,
            ),
        )
        await self.close_socket(websocket, code=4009, reason="name conflict")

    async def _refuse_owned(
        self,
        sender: str,
        websocket: Any,
        *,
        send_json: Callable[[Any, dict[str, Any]], Awaitable[None]],
        system: Callable[..., dict[str, Any]],
    ) -> None:
        """Answer a claim on a leased name without its token, and close its connection."""
        logger.info(
            "ownership refused sender=%s requester_host=%s reason=name owned",
            sender,
            self.remote_host(websocket),
        )
        await send_json(
            websocket,
            system(
                f"Name '{sender}' is protected by an ownership lease. "
                "Reconnect presenting its owner_lease token, wait "
                f"{self.ownership.offline_ttl:.0f}s after its holder "
                "disconnects for the lease to lapse, or choose a "
                "unique --name.",
                msg_type=MessageType.NAME_CONFLICT,
                target=sender,
            ),
        )
        await self.close_socket(websocket, code=4016, reason="name owned")

    async def resolve_sender(
        self,
        sender: str,
        websocket: Any,
        *,
        takeover: bool,
        send_json: Callable[[Any, dict[str, Any]], Awaitable[None]],
        system: Callable[..., dict[str, Any]],
        lease_requested: bool = False,
        owner_lease: str = "",
    ) -> str | None:
        """Bind a socket to a sender name, enforcing ownership and takeover rules.

        Parameters
        ----------
        sender : str
            The name the socket claims.
        websocket : Any
            The socket claiming it.
        takeover : bool
            Whether the claim may evict a current holder of ``sender``.
        send_json : Callable[[Any, dict[str, Any]], Awaitable[None]]
            Coroutine used to deliver the refusal system message on a name
            conflict or a denied name switch, and the lease-grant frame.
        system : Callable[..., dict[str, Any]]
            Factory for those system message payloads.
        lease_requested : bool, default=False
            Whether the claimant asks for an ownership lease on the name it
            binds (the registration frame's ``lease`` field). Opt-in: absent,
            the name keeps today's first-come semantics, so a pre-lease client
            is never locked out of its own re-arm.
        owner_lease : str, default=""
            The lease token the claimant presents for ``sender``. Required —
            and verified — whenever the name holds a live lease, whether its
            owner is currently connected or not.

        Returns
        -------
        str | None
            The resolved name, or ``None`` when the claim was refused and the
            socket closed.

        Notes
        -----
        The ownership gate runs before every other admission rule: a claim on
        a leased name that does not present the matching token is refused with
        close code ``4016`` (``"name owned"``) regardless of its ``takeover``
        flag, so a stranger can neither squat a leased name in its owner's
        reconnect gap nor evict the live owner. A claim that does present the
        token still passes through the takeover damping — cooldown, and the
        oscillation quarantine — so two processes sharing one lease cannot
        evict each other indefinitely.

        A holder whose connection has ended is not a conflict. The claim waits until
        the hub has handled its last frames and freed the name, for about three
        seconds at most, and is decided after that by the rules above. This wait
        comes before the ownership gate, so nothing can change between the gate and
        the binding. A claim whose name was revoked, or first pinned to a key, while
        it was decided is refused, and so is one whose own connection ended while it
        waited. A connection that the hub knows to have ended never evicts a live holder.
        A client that was killed has told nobody, so its takeover can still do so.

        A first claim sets ``agent_sockets`` and ``socket_agent`` in one step, before
        its registration is complete, so a second claim on the name meets a holder.
        An accepted takeover rebinds ``agent_sockets`` and ``socket_agent`` to
        the new owner *synchronously, before* the eviction close handshake
        awaits. From any other task's point of view the name therefore switches
        owner atomically: no interleaving can resolve the name to the evicted
        socket or observe the name unheld mid-takeover. The lease mint shares
        that atomic prefix (see :meth:`_admit_owner`).
        """
        refusal = _disallowed_sender_refusal(sender)
        if refusal is not None:
            log_prefix, text, close_reason = refusal
            logger.warning(
                "%s sender=%s requester_host=%s",
                log_prefix,
                terminal_name(sender),
                self.remote_host(websocket),
            )
            await send_json(
                websocket,
                system(text, msg_type=MessageType.NAME_CONFLICT, target=sender),
            )
            await self.close_socket(websocket, code=4009, reason=close_reason)
            return None

        known_sender = self.socket_agent.get(websocket)
        if known_sender is None:
            await self._until_ended_holder_left(sender, websocket)
            if self.is_spent(websocket):
                await self._refuse_conflict(sender, websocket, send_json=send_json, system=system)
                return None
            if self.ownership.is_leased(sender) and not self.ownership.matches(sender, owner_lease):
                await self._refuse_owned(sender, websocket, send_json=send_json, system=system)
                return None
            owner_ws = self.agent_sockets.get(sender)
            if owner_ws is not None and owner_ws != websocket:
                if takeover and not has_ended(websocket):
                    if await self._refuse_damped_takeover(sender, websocket):
                        return None
                    await self._replace_owner(
                        sender,
                        websocket,
                        owner_ws,
                        lease_requested=lease_requested,
                        send_json=send_json,
                        system=system,
                    )
                    return sender
                await self._refuse_conflict(sender, websocket, send_json=send_json, system=system)
                return None
            # Both maps in one step: a claim, a revocation or a departure that comes before
            # this registration is complete has to find the holder.
            self.socket_agent[websocket] = sender
            self.agent_sockets[sender] = websocket
            self._unannounced.add(sender)
            await self._admit_owner(
                sender,
                websocket,
                lease_requested=lease_requested,
                send_json=send_json,
                system=system,
            )
            return sender
        if known_sender != sender:
            logger.info(
                "name switch denied original_sender=%s requested_sender=%s remote_host=%s "
                "reason=name switch",
                known_sender,
                sender,
                self.remote_host(websocket),
            )
            await send_json(
                websocket,
                system(
                    f"Sender name switch denied: '{known_sender}' -> '{sender}'. "
                    "Reconnect with a new --name.",
                    msg_type="name_conflict",
                    target=known_sender,
                ),
            )
            await self.close_socket(websocket, code=4009, reason="name switch")
            return None
        return known_sender

    @staticmethod
    async def close_socket(websocket: Any, *, code: int, reason: str) -> None:
        """Close the socket and wait for the closing handshake when supported.

        Transport failures end cleanup with a debug message naming the exception class.
        Task cancellation propagates to the caller.

        Parameters
        ----------
        websocket : Any
            Transport with an asynchronous close method and an optional wait_closed method.
        code : int
            WebSocket close status sent to the peer.
        reason : str
            Explanation sent to the peer in the close frame.
        """
        try:
            await websocket.close(code=code, reason=reason)
            wait_closed: Callable[[], Awaitable[object]] | None = getattr(
                websocket, "wait_closed", None
            )
            if callable(wait_closed):
                await wait_closed()
        except Exception as exc:
            logger.debug("WebSocket close failed (%s)", type(exc).__name__)

    @staticmethod
    def remote_host(websocket: Any) -> str:
        """Return the remote host of ``websocket`` for per-host rate keying."""
        address = getattr(websocket, "remote_address", None)
        if isinstance(address, (tuple, list)) and address:
            return str(address[0])
        return str(address) if address else "unknown"
