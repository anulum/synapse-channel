# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — forwarding half: ask a namespace's owning hub to grant a claim
"""Forwarding half of cross-hub claim routing: ask the owning hub to grant a claim.

When an agent claims a namespace through a hub that does not own it, that hub must route the
claim to the hub that does (:mod:`synapse_channel.core.namespace_ownership`). The serving half
(:mod:`synapse_channel.core.handlers.multihub_claim`) grants such a forwarded claim on the
owning side; this module is the network counterpart that reaches it. :func:`forward_claim`
opens a connection to the owning hub, sends a
:data:`~synapse_channel.core.protocol.MessageType.MULTIHUB_CLAIM_REQUEST`, and decodes the
:data:`~synapse_channel.core.protocol.MessageType.MULTIHUB_CLAIM_RESULT` the owner replies with,
both framed by the shared codec (:mod:`synapse_channel.core.multihub_claim_wire`).

A forward opens a fresh connection and closes it when done, holding no live state between claims
— the on-demand posture that keeps a non-owning hub from carrying a standing outbound surface.
Every failure mode — a refused or dropped connection, a hub error frame, a malformed or absent
result, or a timeout — is raised as :class:`ClaimForwardError`. The caller (the non-owning hub's
claim gate) relays a returned result to its client, and on a raised error falls back to refusing
the claim and naming the owner, so an unreachable owner or a split never lets a claim slip
through ungranted-but-believed-granted: the same fail-closed posture the local grant path holds.
"""

from __future__ import annotations

import asyncio
import json
from abc import abstractmethod
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from typing import Any, Protocol, cast

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.multihub_claim_wire import (
    ClaimForwardRequest,
    ClaimForwardResult,
    ClaimWireError,
    decode_claim_forward_result,
    encode_claim_forward_request,
)
from synapse_channel.core.multihub_transport import pinned_connector
from synapse_channel.core.peer_identity import PeerRegistrationSigner, signed
from synapse_channel.core.peer_token import PeerToken, current_peer_token
from synapse_channel.core.peer_uri import require_peer_uri
from synapse_channel.core.protocol import MessageType, build_envelope, loads_bounded

DEFAULT_FORWARD_TIMEOUT = 10.0
"""Seconds a single forward waits for the owner's result before failing closed."""

PING_INTERVAL = 20.0
"""Keepalive ping interval, in seconds, for the per-forward connection."""


class ClaimForwardError(SynapseError, RuntimeError):
    """Raised when forwarding a claim to its owning hub fails.

    Every transport failure — connection, protocol, decode, or timeout — surfaces as this one
    type, so the non-owning hub's claim gate catches a single error and falls back to refusing
    the claim and naming the owner rather than relaying a result it never received.
    """

    code = "claim_forward"


class ClaimForwardTimeoutError(ClaimForwardError):
    """Raised when the owning hub does not answer a forwarded claim before timeout."""

    code = "claim_forward_timeout"


Connector = Callable[[str], AbstractAsyncContextManager[Any]]
"""Connector shape retained by a configured secure claim peer."""


@dataclass(frozen=True, slots=True)
class ClaimForwardPeer:
    """How a non-owning hub reaches an owning hub to forward a claim to it.

    A non-owning hub maps an owning hub's id to one of these so a claim it does not own is
    routed to the hub that does. The map is opt-in: a hub with no entry for an owner refuses
    such a claim and names the owner, exactly as before, so no existing deployment changes.

    Attributes
    ----------
    uri : str
        The owning hub's websocket URI (``ws://`` or, with TLS, ``wss://``).
    token : PeerToken, default=None
        An authentication token carried on the forwarded request where the owner gates the
        first frame; ``None`` for an open or mutual-TLS-only owner. A token file is read
        again at each forward.
    connector : Connector | None, default=field(default=None, repr=False, compare=False)
        Pinned, optionally client-authenticated connection factory.  ``None``
        keeps the default system-CA transport.
    signer : PeerRegistrationSigner | None, default=field(default=None, repr=False, compare=False)
        Signs forwarded requests with this hub's identity key; ``None`` sends them unsigned.
    """

    uri: str
    token: PeerToken = None
    connector: Connector | None = field(default=None, repr=False, compare=False)
    signer: PeerRegistrationSigner | None = field(default=None, repr=False, compare=False)


def parse_claim_peers(
    values: list[str],
    *,
    token: PeerToken = None,
    pins: Mapping[str, str] | None = None,
    client_certificate_file: str | None = None,
    client_key_file: str | None = None,
    signer: PeerRegistrationSigner | None = None,
) -> dict[str, ClaimForwardPeer]:
    """Parse repeatable ``HUB_ID=URI`` CLI values into a claim-forwarding route map.

    Mirrors the ``PEER=URI`` shape the watch and ownership flags already use, so an
    operator configures claim forwarding the same way. The key is the **owning
    hub id** (the value space of ``--namespace-owner``): a remote-owned claim whose
    owner has a route here is forwarded to that owner and its verdict relayed, and
    an owner with no route stays refused with the owner named — the map is opt-in
    and never opens a claim it does not have a route for.

    Parameters
    ----------
    values : list[str]
        Raw flag values, each ``HUB_ID=URI`` — the owning hub id and its
        ``ws://`` / ``wss://`` URI.
    token : PeerToken, default=None
        Authentication token applied to every route's forwarded requests, for
        owners that gate the first frame; a token file is read at each forward.
        ``None`` leaves each route unauthenticated (an open or mutual-TLS-only owner).
    pins : Mapping[str, str] | None, default=None
        Certificate pin per owning hub id.

    client_certificate_file : str | None, default=None
        Owner-only PEM client certificate presented to peers for mutual TLS;
        given with ``client_key_file``, and then every peer must be pinned.
    client_key_file : str | None, default=None
        Owner-only PEM key of that certificate; given with it.
    signer : PeerRegistrationSigner | None, default=None
        Signs every route's requests with this hub's identity key; ``None`` sends them unsigned.

    Returns
    -------
    dict[str, ClaimForwardPeer]
        Owning hub id to its forwarding route.

    Raises
    ------
    ValueError
        If a value has no ``=``, an empty hub id or URI, or a repeated hub id.
    """
    if (client_certificate_file is None) != (client_key_file is None):
        raise ValueError("multi-hub client certificate and private key must be configured together")
    peers: dict[str, ClaimForwardPeer] = {}
    for value in values:
        hub_id, sep, uri = value.partition("=")
        hub_id, uri = hub_id.strip(), uri.strip()
        if not sep or not hub_id or not uri:
            raise ValueError(f"--claim-peer must use HUB_ID=URI, got {value!r}")
        require_peer_uri("--claim-peer", hub_id, uri)
        if hub_id in peers:
            raise ValueError(f"--claim-peer names hub {hub_id!r} twice")
        pin = pins.get(hub_id) if pins is not None else None
        if client_certificate_file is not None and pin is None:
            raise ValueError(
                f"multi-hub client identity requires --claim-peer-pin for hub {hub_id!r}"
            )
        connector = (
            None
            if pin is None
            else cast(
                "Connector",
                pinned_connector(
                    pin,
                    client_certificate_file=client_certificate_file,
                    client_key_file=client_key_file,
                ),
            )
        )
        peers[hub_id] = ClaimForwardPeer(uri=uri, token=token, connector=connector, signer=signer)
    if pins is not None:
        unknown = sorted(set(pins) - set(peers))
        if unknown:
            raise ValueError(
                f"--claim-peer-pin names hubs not configured by --claim-peer: {', '.join(unknown)}"
            )
    return peers


class ClaimForwarder(Protocol):
    """Forwards a claim to an owning hub and returns its verdict.

    The seam the non-owning hub calls; :func:`forward_claim` is the shipped implementation, and
    a test injects a stand-in so the hub wiring is exercised without a real owner connection.
    """

    @abstractmethod
    async def __call__(
        self,
        request: ClaimForwardRequest,
        *,
        uri: str,
        local_id: str,
        token: PeerToken = None,
    ) -> ClaimForwardResult:
        """Forward ``request`` to the owner at ``uri`` and return the result."""


class _Socket(Protocol):
    """The minimal connection surface a forward uses: send a frame, receive frames."""

    async def send(self, message: str) -> None:
        """Send one text frame to the peer."""

    @abstractmethod
    async def recv(self) -> str | bytes:
        """Receive the next frame from the peer."""


class _Connector(Protocol):
    """Opens a peer connection as an async context manager yielding a :class:`_Socket`."""

    @abstractmethod
    def __call__(self, uri: str) -> AbstractAsyncContextManager[_Socket]:
        """Open a connection to ``uri``."""


def _default_connector(uri: str) -> AbstractAsyncContextManager[_Socket]:
    """Open a real websocket connection to ``uri`` with keepalive pings.

    A ``wss://`` URI negotiates TLS through the ``websockets`` library's default context.
    """
    return cast(AbstractAsyncContextManager[_Socket], connect(uri, ping_interval=PING_INTERVAL))


async def forward_claim(
    request: ClaimForwardRequest,
    *,
    uri: str,
    local_id: str,
    token: PeerToken = None,
    timeout: float = DEFAULT_FORWARD_TIMEOUT,
    connector: _Connector = _default_connector,
    signer: PeerRegistrationSigner | None = None,
) -> ClaimForwardResult:
    """Forward a claim to the owning hub at ``uri`` and return its authoritative result.

    Parameters
    ----------
    request : ClaimForwardRequest
        The namespace, claimant, task id, and claim body to grant on the owning hub.
    uri : str
        The owning hub's websocket URI (``ws://`` or, with TLS, ``wss://``).
    local_id : str
        The identity stamped as the request sender, so the owner addresses the result back and
        its serving policy authorises this hub as the forwarding peer.
    token : PeerToken, default=None
        An authentication token carried on the request frame, where a secured hub gates the
        first frame; a token file is read now, so a replaced file is used by this forward.
        ``None`` (the default) sends no token, for an open hub.
    timeout : float, default=DEFAULT_FORWARD_TIMEOUT
        Seconds the forward waits for the result before failing closed.
    connector : _Connector, default=_default_connector
        Opens the owner connection; injected for testing. Defaults to a real websocket client.
    signer : PeerRegistrationSigner | None, default=None
        Signs the frame with this hub's identity key, so a peer that requires identity
        binding admits it without a client certificate (for example behind a
        TLS-terminating proxy). ``None`` sends it unsigned.

    Returns
    -------
    ClaimForwardResult
        The owning hub's verdict — granted with the authentic grant fields, or a denial with a
        reason — for the caller to relay to its client.

    Raises
    ------
    ClaimForwardError
        On any transport failure: a refused or dropped connection, a hub error frame, a
        malformed or absent result, a timeout, or an unreadable token file. The caller falls
        back to refusing the claim.
    """
    fields: dict[str, Any] = dict(encode_claim_forward_request(request))
    try:
        current = current_peer_token(token)
    except ValueError as exc:
        raise ClaimForwardError(f"claim peer token unavailable: {exc}") from None
    if current is not None:
        fields["token"] = current
    envelope = signed(
        build_envelope(local_id, MessageType.MULTIHUB_CLAIM_REQUEST, **fields), signer
    )
    try:
        async with connector(uri) as socket:
            await socket.send(json.dumps(envelope))
            frame = await asyncio.wait_for(_await_result(socket), timeout)
        return decode_claim_forward_result(frame)
    except ClaimForwardError:
        raise
    except TimeoutError as exc:
        msg = f"forwarding a claim to {uri!r} timed out after {timeout:g}s"
        raise ClaimForwardTimeoutError(msg) from exc
    # WebSocketException covers a dropped stream and also a refused handshake (an HTTP
    # error status, for one from a proxy) or a URI the client rejects.
    except (OSError, WebSocketException, ClaimWireError, json.JSONDecodeError) as exc:
        msg = f"forwarding a claim to {uri!r} failed: {exc}"
        raise ClaimForwardError(msg) from exc


async def _await_result(socket: _Socket) -> dict[str, Any]:
    """Read frames from ``socket`` until the claim result arrives.

    Frames that are neither the result nor an error (a welcome, a presence broadcast, the
    grant broadcast the owner fans out to its own agents) are skipped. A hub error frame
    raises, so a refusal fails the forward rather than hanging until the timeout.

    Parameters
    ----------
    socket : _Socket
        The open owner connection.

    Returns
    -------
    dict[str, Any]
        The decoded result frame.

    Raises
    ------
    ClaimForwardError
        If the hub replies with an error frame, or a frame is not a JSON object.
    """
    while True:
        frame = _parse_frame(await socket.recv())
        frame_type = frame.get("type")
        if frame_type == MessageType.MULTIHUB_CLAIM_RESULT:
            return frame
        if frame_type == MessageType.ERROR:
            msg = f"owning hub refused the forwarded claim: {frame.get('payload')!r}"
            raise ClaimForwardError(msg)


def _parse_frame(raw: str | bytes) -> dict[str, Any]:
    """Decode one wire frame to a JSON object, or raise :class:`ClaimForwardError`.

    The owning hub is a trust boundary, so its verdict is decoded with the same
    depth-bounded loader the hub applies to its own inbound frames — a deeply
    nested reply raises :class:`json.JSONDecodeError` and the forward fails
    closed (claim refused, owner named) instead of recursing.
    """
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    decoded = loads_bounded(text)
    if not isinstance(decoded, dict):
        msg = "owning hub sent a frame that is not a JSON object"
        raise ClaimForwardError(msg)
    return decoded
