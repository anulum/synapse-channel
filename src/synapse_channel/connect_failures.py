# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — human-readable classification of hub connection failures
"""Turn a hub close code into an actionable command-line failure message.

When a client cannot complete its registration the command-line verbs used to
print a single generic line — ``Could not reach hub at <uri>`` — regardless of
why. That conflated a genuinely absent hub with one that accepted the socket and
then closed it on purpose: at capacity, during a takeover cooldown, or on a name
conflict. The capacity case in particular read as a total outage even though the
hub was healthy and serving every already-connected agent, which sent operators
hunting for a dead process instead of raising ``--max-clients`` or retrying.

:func:`describe_connect_failure` maps the close code the client recorded onto a
specific, actionable sentence. It distinguishes a missing welcome from a
connection that never opened.
"""

from __future__ import annotations

import asyncio
from abc import abstractmethod
from typing import Any, Protocol

from websockets.exceptions import ConnectionClosed

from synapse_channel.client.agent_dispatch import MessageCallback, invoke_message_callback
from synapse_channel.client.agent_transport import AgentTransport
from synapse_channel.client.connection_protocols import ObservableConnection
from synapse_channel.core.protocol import MessageType
from synapse_channel.terminal_text import terminal_text

CAPACITY_CLOSE_CODE = 4013
"""Hub close code for a full connection table — also used for identity refusals.

The hub overloads ``4013``: a connect refused because the table is full
(``reason="hub at capacity"``) and a registration refused because it did not
prove its identity (``reason="identity binding failed"`` / ``"identity pin
mismatch"``). A signature that the hub read too late reads ``"registration
signature expired"`` and may be sent again. Disambiguate on the reason text, not
the code alone.
"""

NAME_CONFLICT_CLOSE_CODE = 4009
"""Hub close code for an online name conflict, reserved identity, or invalid identifier.

The hub overloads ``4009``: a requested name may already be online, the global name
may be reserved for protocol provenance (``reason="reserved identity"``), or the
name may violate the ASCII identifier grammar (``reason="invalid identity"``).
Disambiguate on the reason text so an operator is not told to retry a name that can
never register.
"""


REGISTRATION_REFUSED_EXIT_CODE = 78
"""Exit status for a managed client whose registration needs operator action."""


ACCEPTANCE_TIMEOUT_SECONDS = 5.0
"""How long a one-shot client waits for the hub's verdict on its sender."""


class _ObservableConnection(ObservableConnection, Protocol):
    """The client surface :func:`closed_after_ready` drives and observes."""

    callback: MessageCallback | None

    async def request_who(self, hub: str | None = None) -> None:
        """Ask the hub for its roster as an ordinary sender frame."""


class _WelcomedConnection(Protocol):
    """The client surface :func:`welcomed` waits on."""

    @abstractmethod
    async def wait_until_ready(self, timeout: float = 5.0) -> bool:
        """Return whether the hub's welcome arrived within ``timeout`` seconds."""


WAITER_WELCOME_SECONDS = 60.0
"""How long a command that waits for messages waits for the welcome of its hub.

It has nothing else to do, and a hub that stands still because its disk does not answer
goes on afterwards. An absent hub is reported at once and does not use up this time.
"""


async def welcomed(
    agent: _WelcomedConnection, connection: asyncio.Task[None], *, timeout: float
) -> bool:
    """Wait for the hub's welcome no longer than the one connection attempt lasts.

    A refused connection ends at once, and no welcome can follow it. A command that
    makes a single attempt would otherwise sit out its whole time limit before it
    says that no hub is there. A client that connects again by itself waits with
    ``wait_until_ready`` instead: for it the end of one attempt decides nothing.

    Parameters
    ----------
    agent : _WelcomedConnection
        The connecting client.
    connection : asyncio.Task[None]
        The task that runs the client's only attempt. The caller still ends it.
    timeout : float
        Seconds to wait for the welcome while the attempt goes on.

    Returns
    -------
    bool
        ``True`` once welcomed; ``False`` when the attempt ended or the time ran out.
    """
    ready = asyncio.ensure_future(agent.wait_until_ready(timeout=timeout))
    try:
        await asyncio.wait({connection, ready}, return_when=asyncio.FIRST_COMPLETED)
        return ready.done() and ready.result()
    finally:
        ready.cancel()
        await asyncio.gather(ready, return_exceptions=True)


def _record_send_close(agent: _ObservableConnection, exc: ConnectionClosed | OSError) -> None:
    """Record a hub close frame carried by ``exc`` when the client has none yet."""
    if isinstance(exc, ConnectionClosed) and agent.last_close_code is None and exc.rcvd is not None:
        agent.last_close_code = exc.rcvd.code
        agent.last_close_reason = exc.rcvd.reason


async def closed_after_ready(
    agent: _ObservableConnection, *, timeout: float = ACCEPTANCE_TIMEOUT_SECONDS
) -> bool:
    """Return whether the hub refused a just-ready connection's sender.

    The hub judges a sender only after the welcome. The client's registration
    heartbeat, its first sender frame, carries the identity proof; a name
    conflict (4009), a failed identity proof (4013) or an ownership lease (4016)
    closes the socket once the hub has judged it. A one-shot command that sent
    its operation straight away could report success for a frame the hub then
    refused and never routed, and a fixed grace window only made that less
    likely. So before the operation goes out this sends ``WHO_REQUEST`` and
    waits for the hub's answer. The hub handles one connection's frames in
    order, so the roster answer comes after its verdict on the heartbeat:

    - ``WHO_SNAPSHOT``: the sender is accepted.
    - A close, or a socket that cannot carry the request: refused. The caller
      describes it from the recorded close code and reason.
    - ``ERROR`` with ``verification_result``: an identity or frame-signature
      refusal. The close that follows is awaited so the caller can name it. If
      the hub keeps the socket open, the refusal text becomes
      ``last_close_reason`` with no close code.
    - ``ERROR`` without ``verification_result``: the sender passed the identity
      gate. Such an error can answer the heartbeat (a mutation gate refusing
      it) or the roster request (a rate limit), and nothing tells the two
      apart, so the check still waits for a roster answer. If none comes
      before ``timeout`` the gate counts as passed and the operation's own
      result decides.
    - Nothing before ``timeout``: refused, never treated as success.

    Nothing the command sent is in flight while the check runs, so no
    ``WHO_SNAPSHOT`` or ``ERROR`` that arrives meanwhile can be the result of
    its operation. Those frames are consumed here; every other frame reaches
    ``agent.callback``, which is restored on return.

    Parameters
    ----------
    agent : _ObservableConnection
        The just-connected client: its ``running`` flag, recorded close code and
        reason, message ``callback`` and ``request_who``.
    timeout : float, default=ACCEPTANCE_TIMEOUT_SECONDS
        Seconds to wait for the hub's answer.

    Returns
    -------
    bool
        ``False`` once the hub accepted the sender, ``True`` otherwise.
    """
    rosters: list[dict[str, Any]] = []
    refusals: list[dict[str, Any]] = []
    passed: list[dict[str, Any]] = []
    forward = agent.callback

    async def observe(data: dict[str, Any]) -> None:
        kind = data.get("type")
        if kind == MessageType.WHO_SNAPSHOT:
            rosters.append(data)
        elif kind == MessageType.ERROR:
            (refusals if "verification_result" in data else passed).append(data)
        elif forward is not None:
            await invoke_message_callback(forward, data)

    agent.callback = observe
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, timeout)
    try:
        try:
            await agent.request_who()
        except (ConnectionClosed, OSError) as exc:
            _record_send_close(agent, exc)
            return True
        while loop.time() < deadline:
            if not agent.running or agent.last_close_code is not None:
                return True
            if rosters and not refusals:
                return False
            await asyncio.sleep(0.02)
        if refusals:
            agent.last_close_reason = str(refusals[0].get("payload") or "frame refused")
            return True
        return not passed
    finally:
        agent.callback = forward


SUPERSEDED_CLOSE_CODE = 4010
"""Hub close code for a superseded socket — also used for authentication refusal.

The hub overloads ``4010``: a socket is closed with it both when a takeover
supersedes it (``reason="superseded"``) and when a secured hub rejects
authentication (``reason="auth denied"`` / ``"auth required"``). Disambiguate on
the reason text, not the code alone.
"""

AUTH_TIMEOUT_CLOSE_CODE = 4012
"""Hub close code emitted when a secured hub's authentication window expires."""

TAKEOVER_COOLDOWN_CLOSE_CODE = 4014
"""Hub close code for a takeover cooldown — also used for the unauth-socket cap.

The hub overloads ``4014``: a takeover refused during its cooldown
(``reason="takeover cooldown"``) and too many unauthenticated sockets from one
host (``reason="too many unauthenticated connections"``). Disambiguate on reason.
"""

PER_HOST_CAP_CLOSE_CODE = 4015
"""Hub close code emitted when a host exceeds its per-host connection cap."""

NAME_OWNED_CLOSE_CODE = 4016
"""Hub close code emitted when a leased name is claimed without its owner_lease token.

Distinct from the ``4009`` name conflict: the refusal stands whether the
name's owner is currently connected or not, and a ``takeover`` flag does not
override it — only presenting the matching lease token does.
"""


def is_superseded_close(code: int | None, reason: str) -> bool:
    """Return whether a close means a takeover displaced this connection.

    ``4010`` is overloaded (it also carries authentication refusals), so the
    reason text decides: only the takeover eviction reads ``"superseded"``. A
    displaced waiter must *yield* — a newer connection legitimately owns the
    name — rather than reconnect with a takeover of its own and fight the new
    holder for the identity indefinitely.
    """
    return code == SUPERSEDED_CLOSE_CODE and "auth" not in reason.lower()


def is_identity_refused_close(code: int | None, reason: str) -> bool:
    """Return whether a close means the hub refused this side's identity proof.

    ``4013`` is overloaded with the capacity refusal, so the reason text
    decides. For a waiter this is a *yield* verdict: the name is pinned to (or
    requires) an identity key this process does not hold, and retrying with
    the same credentials can never succeed.
    """
    return code == CAPACITY_CLOSE_CODE and "identity" in reason.lower()


def is_name_owned_close(code: int | None, reason: str) -> bool:
    """Return whether a close means an ownership lease refused this claim.

    ``4016`` is not overloaded, but the reason text is still checked so a
    proxy or future reuse cannot silently widen the match. For a waiter this
    is a *yield* verdict, like a refused takeover: another identity owns the
    name and retrying without the lease token can never succeed.
    """
    return code == NAME_OWNED_CLOSE_CODE and "owned" in reason.lower()


def is_takeover_refused_close(code: int | None, reason: str) -> bool:
    """Return whether a close means the hub refused this side's takeover.

    ``4014`` is overloaded with the unauthenticated-socket cap, so the reason
    text decides. A refused takeover means another live connection holds the
    name and the hub is protecting it (cooldown or oscillation quarantine) —
    for a re-arming waiter that is the same verdict as superseded: yield.
    """
    return code == TAKEOVER_COOLDOWN_CLOSE_CODE and "takeover" in reason.lower()


def is_name_conflict_close(code: int | None, reason: str) -> bool:
    """Return whether a close means a live connection already holds the name.

    ``4009`` is overloaded with reserved-identity and invalid-identity refusals,
    so the reason text decides: a reserved or invalid name can never register,
    while an ordinary conflict means another connection holds the name right now.
    A registration that asked for no takeover reads this as "the name is live"
    and must not retry it with a takeover.
    """
    reason_l = reason.lower()
    return (
        code == NAME_CONFLICT_CLOSE_CODE
        and "reserved" not in reason_l
        and "invalid" not in reason_l
    )


def registration_requires_change(code: int | None, reason: str) -> bool:
    """Return whether re-registering the same supervised client should stop.

    A held name, invalid or reserved name, and refused identity proof require
    a changed configuration or a new start. Capacity and unknown close reasons
    retain their existing retry policy.
    """
    return is_identity_refused_close(code, reason) or (
        code == NAME_CONFLICT_CLOSE_CODE
        and reason.lower() in {"name conflict", "invalid identity", "reserved identity"}
    )


def registration_failure_exit_code(code: int | None, reason: str) -> int:
    """Return 78 for registration requiring a change, or 1 for other failures."""
    if registration_requires_change(code, reason):
        return REGISTRATION_REFUSED_EXIT_CODE
    return 1


def _refused_or_full(reason: str) -> str:
    """Return the guidance for ``4013``, which a refused proof and a full hub share.

    Parameters
    ----------
    reason : str
        The hub's reason text in lower case.

    Returns
    -------
    str
        What to do about a foreign key, a late signature or a full connection table.
    """
    if "identity" in reason:
        return (
            "identity proof refused: the name is bound to an identity key this "
            "process did not prove. Connect from the machine holding that key, "
            "or follow the recovery path in the hub error message"
        )
    if "expired" in reason:
        return (
            "the signed registration reached the hub outside its time window: the hub "
            "or this machine was too busy, or their clocks differ. Connect again; if "
            "this repeats, compare the clocks"
        )
    return (
        "hub at capacity: too many connections are open. Retry shortly, reap "
        "stale waiters, or restart the hub with a higher --max-clients"
    )


def _guidance_for(code: int, reason: str) -> str | None:
    """Return actionable guidance for a hub close, disambiguating reused codes.

    Parameters
    ----------
    code : int
        The WebSocket close code the hub sent.
    reason : str
        The hub-supplied reason text, used to split the overloaded ``4010`` and
        ``4014`` codes into their distinct authentication and takeover meanings.

    Returns
    -------
    str | None
        Guidance for a recognised deliberate close, or ``None`` for an
        unrecognised code.
    """
    reason_l = reason.lower()
    if code == NAME_CONFLICT_CLOSE_CODE:
        if "reserved" in reason_l:
            return (
                "name is reserved for hub protocol provenance and cannot be registered. "
                "Choose a non-reserved global --name or a project-scoped identity"
            )
        if "invalid" in reason_l:
            return (
                "name is not a valid agent identifier and cannot be registered. "
                "Choose an ASCII --name using letters, digits, '.', '_' or '-' "
                "with at most one '/' namespace separator"
            )
        return "name already online from another session. Reconnect with a unique --name"
    if code == CAPACITY_CLOSE_CODE:
        return _refused_or_full(reason_l)
    if code == SUPERSEDED_CLOSE_CODE:
        if "auth" in reason_l:
            return (
                "authentication rejected by the secured hub. Pass a valid --token (or --token-file)"
            )
        return "connection superseded by a takeover from another session holding this name"
    if code == AUTH_TIMEOUT_CLOSE_CODE:
        return (
            "authentication timed out: the secured hub closed the socket before a "
            "valid token arrived. Authenticate sooner"
        )
    if code == TAKEOVER_COOLDOWN_CLOSE_CODE:
        if "unauth" in reason_l or "too many" in reason_l:
            return (
                "too many unauthenticated connections from this host. Authenticate "
                "sooner or retry once earlier sockets clear"
            )
        return "takeover refused during the cooldown window. Wait for the cooldown, then retry"
    if code == PER_HOST_CAP_CLOSE_CODE:
        return (
            "per-host connection cap reached. Close other sockets from this host or "
            "raise --max-connections-per-host"
        )
    if code == NAME_OWNED_CLOSE_CODE:
        return (
            "name is protected by an ownership lease held by another identity. "
            "Reconnect presenting its owner_lease token, wait for the offline "
            "lease window to lapse, or choose a unique --name"
        )
    return None


def describe_connect_failure(
    name: str,
    uri: str,
    *,
    close_code: int | None = None,
    close_reason: str = "",
    welcome_timeout: float | None = None,
    opening_timeout: float | None = None,
) -> str:
    """Return a command-line message explaining why a hub connection failed.

    Parameters
    ----------
    name : str
        Client identity used as the bracketed message prefix.
    uri : str
        Hub URI shown when the failure is an absent or unreachable hub.
    close_code : int | None, default=None
        WebSocket close code the client recorded for the most recent connection,
        or ``None`` when the socket never connected (a refused or absent hub) or
        the hub refused the sender without closing it.
    close_reason : str, default=""
        Close reason text the hub supplied, appended with its control characters
        written out when it adds detail beyond the recognised guidance. With no
        close code it is the refusal
        :func:`closed_after_ready` recorded for an open socket.
    welcome_timeout : float | None, default=None
        Seconds allowed for the welcome, when this attempt opened a socket and
        the welcome did not arrive. A recorded close or refusal takes precedence.
    opening_timeout : float | None, default=None
        Seconds allowed for the opening of the connection, when nothing answered it.

    Returns
    -------
    str
        A specific, actionable line for a recognised deliberate close, the
        recorded refusal for an open socket, a missing-welcome diagnostic,
        a line for an opening that nothing answered, or the generic
        ``Could not reach hub`` line when the socket did not open.
    """
    if close_code is None:
        if close_reason:
            return (
                f"[{name}] Hub refused this sender without closing: {terminal_text(close_reason)}."
            )
        if welcome_timeout is not None:
            return (
                f"[{name}] Connected to hub at {uri}. "
                f"No welcome arrived within {welcome_timeout:g}s."
            )
        if opening_timeout is not None:
            return (
                f"[{name}] The hub at {uri} did not answer the opening of the connection "
                f"within {opening_timeout:g}s."
            )
        return f"[{name}] Could not reach hub at {uri}."
    guidance = _guidance_for(close_code, close_reason)
    if guidance is None:
        detail = f": {terminal_text(close_reason)}" if close_reason else ""
        return f"[{name}] Hub closed the connection (code {close_code}){detail}."
    reason = close_reason.strip()
    suffix = f" (hub said: {terminal_text(reason)})" if reason and reason not in guidance else ""
    return f"[{name}] {guidance} (code {close_code}){suffix}."


class ConnectionAttempt(Protocol):
    """The close and welcome state a client records for its latest connection attempt."""

    @property
    def last_close_code(self) -> int | None:
        """The close code of the latest connection, or ``None``."""

    @property
    @abstractmethod
    def last_close_reason(self) -> str:
        """The close reason the hub supplied, or an empty string."""

    @property
    @abstractmethod
    def welcome_pending(self) -> bool:
        """Whether the latest attempt opened a socket without receiving a welcome."""

    @property
    @abstractmethod
    def transport(self) -> AgentTransport:
        """The part of the client that owns its connection attempts."""


def describe_attempt_failure(
    name: str, uri: str, attempt: ConnectionAttempt, *, ready_timeout: float
) -> str:
    """Return :func:`describe_connect_failure` for ``attempt``'s recorded close and welcome.

    Parameters
    ----------
    name : str
        The client name, shown in the message.
    uri : str
        The hub address, shown in the message.
    attempt : ConnectionAttempt
        The client whose latest attempt failed.
    ready_timeout : float
        Seconds the client allowed for the welcome; reported, at least 0.1, when a
        socket opened and no welcome arrived, or when nothing answered the opening.

    Returns
    -------
    str
        The same line :func:`describe_connect_failure` gives for those fields.
    """
    allowed = max(ready_timeout, 0.1)
    return describe_connect_failure(
        name,
        uri,
        close_code=attempt.last_close_code,
        close_reason=attempt.last_close_reason,
        welcome_timeout=allowed if attempt.welcome_pending else None,
        opening_timeout=allowed if attempt.transport.opening_unanswered else None,
    )


def explain_silent_outcome(
    name: str,
    uri: str,
    *,
    close_code: int | None,
    close_reason: str,
    fallback: str,
) -> str:
    """Explain a request that produced no application reply.

    A claim or lock waits for a granted/denied reply and otherwise reports a flat
    "no response"/"timed out". When the hub closed the socket — because the name
    was already online, the hub was full, or a takeover superseded it — that
    close code is the real reason the reply never came. Surface it instead of the
    generic fallback so the caller sees the actionable cause.

    Parameters
    ----------
    name : str
        Client identity, forwarded to :func:`describe_connect_failure`.
    uri : str
        Hub endpoint, forwarded to :func:`describe_connect_failure`.
    close_code : int | None
        Close code the client recorded, or ``None`` when the socket stayed open
        (a genuine no-reply that the fallback already describes).
    close_reason : str
        Close reason text the hub supplied.
    fallback : str
        Message to return when no close code was recorded.

    Returns
    -------
    str
        The classified connection-close message, or ``fallback`` when the socket
        was never closed with a code.
    """
    if close_code is None:
        return fallback
    return describe_connect_failure(name, uri, close_code=close_code, close_reason=close_reason)
