# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — authenticate, name-resolve, and exposure-guard inbound sockets
"""Pre-route ingress guards for the routing hub.

:class:`HubIngress` owns the checks a frame passes before it reaches the routing
pipeline: authenticating a socket's first frame against the shared-secret token,
binding the claimed sender name (enforcing uniqueness, with optional takeover),
keying the remote host for per-host rate limiting, closing a socket, and refusing —
or, when overridden, warning about — an exposed bind. It reads the live
:class:`~synapse_channel.core.hub_clients.HubClientRegistry` rather than capturing a
snapshot, and takes the hub's per-socket send and system-message factory as injected
callbacks, so it carries no back-reference to the hub — the same callback-injection
:class:`~synapse_channel.core.hub_broadcast.HubBroadcaster` uses.

The exposure configuration (authenticator, whether metrics are served and how they
are gated, and the off-loopback override) is captured at construction because the
hub never mutates it after ``__init__``; the guard warns through a logger named
``synapse.hub`` so its records stay under the hub's log namespace.
"""

from __future__ import annotations

import asyncio
import logging
from abc import abstractmethod
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from typing import Any, Protocol

from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.hub_clients import HubClientRegistry
from synapse_channel.core.hub_exposure import exposure_problems, guard_exposure
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.release_sidecar import (
    ReleaseSidecarRoster,
    is_release_sidecar,
    release_owner,
    sidecar_frame_allowed,
)
from synapse_channel.core.token_audit import TokenAudit
from synapse_channel.core.token_sessions import TokenSessions, watch_token_set
from synapse_channel.core.token_set import TokenSetAuthenticator

logger = logging.getLogger("synapse.hub")


def _release_actor(sender: str) -> str:
    """Return the seat a frame is judged as.

    A valid release sidecar is judged as its owner. Any other name, including
    a refused sidecar, is judged as itself; the frame gate refuses the latter.
    """
    owner = release_owner(sender)
    if is_release_sidecar(sender) and owner is not None:
        return owner
    return sender


_TEXT_ENVELOPE_FIELDS: tuple[str, ...] = ("sender", "target", "type", "channel")
"""Envelope fields that name or route a frame and must be text when present.

Each is consumed at ingress through ``str(data.get(field) or default)``. A bare
``str()`` coercion turns a list, dict, bool, or number into a plausible identity or
route — ``["a", "b"]`` becomes ``"['a', 'b']"``, ``True`` becomes ``"True"`` — so a
client could smuggle a type-confused sender or target past name binding. ``payload``
is deliberately excluded: a structured JSON payload is legitimate on the wire (an A2A
task frame carries ``payload`` as an object), so it keeps its documented coercion.
"""


class SecretWatch(Protocol):
    """A periodic check of a rotating secret file, run while the hub serves."""

    @abstractmethod
    def run(self) -> Coroutine[Any, Any, None]:
        """Return the check loop; it never ends on its own."""

    def flush(self) -> None:
        """Write what the check still holds; called once more when serving stops."""


async def _run_together(loops: list[Coroutine[Any, Any, None]]) -> None:
    """Run every check loop until all end; cancelling this cancels each of them."""
    await asyncio.gather(*loops)


class HubIngress:
    """Guard an inbound socket before its frame is routed.

    Parameters
    ----------
    clients : HubClientRegistry
        The live socket registry; ``socket_agent`` (for the already-bound check)
        and ``resolve_sender`` are read fresh on each call so membership changes
        are always reflected.
    authenticator : TokenAuthenticator | None
        When set, a socket's first frame must present a valid shared-secret token
        or it is refused and closed; ``None`` leaves the hub open (a loopback bind).
    enable_metrics : bool
        Whether the hub also serves HTTP ``/metrics`` and ``/health``; consulted by
        the exposure guard because a served-but-untokened metrics endpoint is a
        problem off loopback.
    metrics_token : str | None
        The token gating the metrics endpoint, if any; ``None`` leaves it open.
    metrics_query_token_ok : bool
        Whether the metrics token may be presented as a ``?token=`` query parameter;
        accepting it is an off-loopback problem because it leaks into URL logs.
    insecure_off_loopback : bool
        When ``True`` the exposure guard warns and proceeds instead of raising
        :class:`~synapse_channel.core.hub_exposure.InsecureBindError`.
    send_json : Callable[[Any, dict[str, Any]], Awaitable[None]]
        The hub's per-socket send (``hub.send_json``), used to deliver the
        auth-denied and name-conflict replies.
    system : Callable[..., dict[str, Any]]
        The hub's system-message factory (``hub.system``), used to stamp those
        replies with the hub id.
    token_audit : TokenAudit | None, default=None
        Journal writer for token-set admissions and refusals; ``None`` records
        nothing.
    token_sessions : TokenSessions | None, default=None
        Follows sessions admitted by an expiring token; ``None`` follows none.
    metrics_token_set : TokenAuthenticator | None, default=None
        The token set gating the metrics endpoint beside (or instead of)
        ``metrics_token``; consulted by the exposure guard like the fixed token.
    secret_watches : Sequence[SecretWatch], default=()
        The periodic checks of other rotating secret files, such as a metrics
        token set or a per-message key set; they run beside the connect-token
        loop.
    """

    def __init__(
        self,
        clients: HubClientRegistry,
        *,
        authenticator: TokenAuthenticator | None,
        enable_metrics: bool,
        metrics_token: str | None,
        metrics_query_token_ok: bool,
        insecure_off_loopback: bool,
        send_json: Callable[[Any, dict[str, Any]], Awaitable[None]],
        system: Callable[..., dict[str, Any]],
        token_audit: TokenAudit | None = None,
        token_sessions: TokenSessions | None = None,
        metrics_token_set: TokenAuthenticator | None = None,
        secret_watches: Sequence[SecretWatch] = (),
    ) -> None:
        self._clients = clients
        self._authenticator = authenticator
        self._token_audit = token_audit
        self._token_sessions = token_sessions
        self._enable_metrics = enable_metrics
        self._metrics_token = metrics_token
        self._metrics_token_set = metrics_token_set
        self._secret_watches = tuple(secret_watches)
        self._metrics_query_token_ok = metrics_query_token_ok
        self._insecure_off_loopback = insecure_off_loopback
        self._send_json = send_json
        self._system = system
        self._sidecar_roster = ReleaseSidecarRoster()

    def release_actor(self, sender: str) -> str:
        """Return the seat an ACL check should judge ``sender`` as."""
        return _release_actor(sender)

    def sidecar_frame_refused(self, sender: str, msg_type: str) -> bool:
        """Return whether a release sidecar may not send ``msg_type``."""
        if not is_release_sidecar(sender):
            return False
        return release_owner(sender) is None or not sidecar_frame_allowed(msg_type)

    def release_sidecar_is_narrowed(self, websocket: Any) -> bool:
        """Return whether a sidecar on ``websocket`` may release only its trigger.

        An open hub, and a socket admitted by a shared token, are narrowed. A
        socket whose token names the seat keeps that seat's full release.
        """
        return not self.token_names_the_seat(websocket)

    def token_names_the_seat(self, websocket: Any) -> bool:
        """Return whether the token that admitted ``websocket`` names its seat.

        A shared token admits any name, so it proves none. An open hub admits
        without a token.
        """
        return self._sidecar_roster.bound(websocket)

    def forget_owner_bound(self, websocket: Any) -> None:
        """Drop a closed socket from the sidecar roster."""
        self._sidecar_roster.forget(websocket)

    async def authorise(self, sender: str, data: dict[str, Any], websocket: Any) -> bool:
        """Gate the first message from a socket on the shared-secret token.

        Authentication is checked once, when a socket first binds a name; later
        messages on an already-bound socket are trusted. With no authenticator
        the hub is open.

        Parameters
        ----------
        sender : str
            The agent name the connection claims.
        data : dict[str, Any]
            The decoded message; the token is read from its ``token`` field.
        websocket : Any
            The sender's socket, closed (code ``4010``) when authentication fails.

        Returns
        -------
        bool
            ``True`` when the message may proceed, ``False`` when it was refused
            and the socket closed.

        Raises
        ------
        RuntimeError
            If an authenticated connection has no quota principal.
        """
        if self._clients.socket_agent.get(websocket) is not None:
            return True
        if is_release_sidecar(sender) and release_owner(sender) is None:
            await self._send_json(
                websocket,
                self._system(
                    "release sidecar name is not a seat",
                    msg_type=MessageType.AUTH_DENIED,
                    target=sender,
                ),
            )
            await websocket.close(code=4010, reason="reserved suffix")
            return False
        judged = _release_actor(sender)
        if self._authenticator is None:
            # An open hub has no credential identity. Charge every connection from
            # one network principal to the same conservative bucket, so cycling
            # asserted names cannot multiply the claim cap. On the default loopback
            # posture this intentionally makes the cap host-wide.
            host = self.remote_host(websocket)
            self._clients.set_quota_principal(websocket, f"open-host:{host}")
            return True
        ok, reason, principal, named = self._authenticate(
            self._authenticator,
            str(data.get("token") or ""),
            judged,
            websocket,
            connection=sender,
        )
        if ok:
            if principal is None:  # defensive: a successful credential must identify a bucket
                raise RuntimeError("authenticated connection has no quota principal")
            self._clients.set_quota_principal(websocket, principal)
            if named:
                self._sidecar_roster.note(websocket)
            return True
        await self._send_json(
            websocket,
            self._system(reason, msg_type=MessageType.AUTH_DENIED, target=sender),
        )
        await websocket.close(code=4010, reason="auth denied")
        return False

    def _authenticate(
        self,
        authenticator: TokenAuthenticator,
        token: str,
        sender: str,
        websocket: Any,
        *,
        connection: str,
    ) -> tuple[bool, str, str | None, bool]:
        """Check the token; for a token set, record the outcome and follow the session.

        ``sender`` is the seat the token is judged for. ``connection`` is the
        name on the socket, which is the sidecar when this is not the seat.
        The fourth value is whether the matched token names that seat. A shared
        token, which admits any name, is not name-bound.
        """
        if not isinstance(authenticator, TokenSetAuthenticator):
            ok, reason, principal = authenticator.authenticate_with_principal(token, sender)
            return ok, reason, principal, ok and authenticator.binds_agent(token, sender)
        outcome = authenticator.authenticate_outcome(token, sender)
        audit = self._token_audit
        if audit is not None and outcome.ok:
            try:
                audit.admitted(outcome.token_id, sender, connection=connection)
            except Exception:
                # No admission goes unrecorded: a failed write refuses it.
                logger.exception("cannot record a connect-token admission; refusing it")
                return False, "Authentication could not be recorded.", None, False
        elif audit is not None:
            try:
                audit.refused(outcome.token_id, outcome.code, sender, connection=connection)
            except Exception:
                logger.exception("cannot record a connect-token refusal")
        if outcome.entry is not None and self._token_sessions is not None:
            self._token_sessions.admitted(websocket, outcome.entry, connection)
        named = bool(outcome.ok and outcome.entry is not None and outcome.entry.agents)
        return outcome.ok, outcome.reason, outcome.principal, named

    def token_set_watcher(self) -> Coroutine[Any, Any, None] | None:
        """Return the check loop of the rotating secret files this hub serves, if any.

        A connect token set and each other rotating secret have a loop. A hub
        with more than one runs them in one coroutine, so the service lifetime
        starts and cancels them together.
        """
        loops: list[Coroutine[Any, Any, None]] = []
        if isinstance(self._authenticator, TokenSetAuthenticator):
            loops.append(watch_token_set(self._authenticator))
        loops.extend(watch.run() for watch in self._secret_watches)
        if not loops:
            return None
        if len(loops) == 1:
            return loops[0]
        return _run_together(loops)

    def flush_audit(self) -> None:
        """Write what the audits still hold; called when serving stops.

        That is the counts of refusal windows still open, the rows and state
        files the connect token set has queued, and the rows each secret watch
        has queued but not yet written. A failure is logged and the others are
        still written.
        """
        if self._token_audit is not None:
            try:
                self._token_audit.flush()
            except Exception:
                logger.exception("cannot record the last connect-token refusal counts")
        if isinstance(self._authenticator, TokenSetAuthenticator):
            try:
                self._authenticator.flush()
            except Exception:
                logger.exception("cannot record the last rows of the connect token set")
        for watch in self._secret_watches:
            try:
                watch.flush()
            except Exception:
                logger.exception("cannot record the last rows of a rotating secret file")

    async def resolve_sender(
        self,
        sender: str,
        websocket: Any,
        *,
        takeover: bool = False,
        lease_requested: bool = False,
        owner_lease: str = "",
    ) -> str | None:
        """Bind a socket to a sender name, enforcing ownership and uniqueness.

        When ``takeover`` is set and the name is held by another (possibly stale)
        socket, the holder is evicted and the name rebound to the newcomer — this
        lets a re-arming waiter reclaim its own ``<name>-rx`` from a ghost connection
        without waiting for the keepalive ping to reap it. A name protected by an
        ownership lease additionally requires the matching ``owner_lease`` token
        before any of that applies; ``lease_requested`` asks for a lease on a name
        that has none (see
        :meth:`~synapse_channel.core.hub_clients.HubClientRegistry.resolve_sender`).

        Returns the resolved name, or ``None`` when a name conflict or ownership
        refusal closed the socket.
        """
        return await self._clients.resolve_sender(
            sender,
            websocket,
            takeover=takeover,
            send_json=self._send_json,
            system=self._system,
            lease_requested=lease_requested,
            owner_lease=owner_lease,
        )

    def exposure_problems(self, host: str) -> list[str]:
        """Return the transport-independent exposure problems for ``host``.

        A loopback bind is always safe. Off loopback, a hub with no token — or
        with metrics served but no metrics token, or with the metrics query-string
        token accepted (it would leak into URL logs) — is a human-readable problem.
        The transport-dependent plaintext-token refusal is applied at bind time by
        :meth:`guard_exposure`, so a token-set hub can report nothing here yet still
        be refused when it would bind off loopback without TLS.
        """
        return exposure_problems(
            host,
            authenticator=self._authenticator,
            enable_metrics=self._enable_metrics,
            metrics_token=self._metrics_token,
            metrics_query_token_ok=self._metrics_query_token_ok,
            metrics_token_set=self._metrics_token_set,
        )

    def guard_exposure(self, host: str, *, tls_active: bool = False) -> None:
        """Refuse — or, when overridden, warn — before binding an exposed host.

        Off loopback without the matching guard the hub would be reachable
        unauthenticated. By default this raises
        :class:`~synapse_channel.core.hub_exposure.InsecureBindError` so the bus is
        never accidentally exposed; with ``insecure_off_loopback`` set the problems
        are logged as warnings and the bind proceeds. From the 1.0 posture a token
        presented over plaintext ``ws://`` off loopback is one of those refusals
        (the token and every frame would be readable on the wire); pass
        ``tls_active=True`` when the bind terminates TLS to clear it.
        """
        guard_exposure(
            host,
            authenticator=self._authenticator,
            enable_metrics=self._enable_metrics,
            metrics_token=self._metrics_token,
            metrics_query_token_ok=self._metrics_query_token_ok,
            metrics_token_set=self._metrics_token_set,
            insecure_off_loopback=self._insecure_off_loopback,
            tls_active=tls_active,
            logger=logger,
        )

    @staticmethod
    async def close_socket(websocket: Any, *, code: int, reason: str) -> None:
        """Close a websocket and wait for close propagation when supported."""
        await HubClientRegistry.close_socket(websocket, code=code, reason=reason)

    @staticmethod
    def remote_host(websocket: Any) -> str:
        """Return the remote host of ``websocket`` for per-host rate keying.

        Accepts the ``(host, port)`` tuple the websockets server exposes, a bare
        address, or nothing, collapsing to ``"unknown"`` so the per-host bucket
        always has a stable key.
        """
        return HubClientRegistry.remote_host(websocket)

    @staticmethod
    def mistyped_text_field(data: dict[str, Any]) -> str | None:
        """Return the first routing field present with a non-string value, or ``None``.

        Checks the identity and routing fields in :data:`_TEXT_ENVELOPE_FIELDS`. A field
        that is absent or JSON ``null`` is fine — the ingress default applies. A field
        present as any non-string (a list, dict, bool, or number) is a type-confused
        envelope and names itself here, so the caller refuses the frame instead of
        coercing it to a plausible string identity or route. ``bool`` is rejected too:
        it is an ``int`` subclass, never a ``str``, so ``sender: true`` is caught.
        """
        for field in _TEXT_ENVELOPE_FIELDS:
            value = data.get(field)
            if value is not None and not isinstance(value, str):
                return field
        return None
