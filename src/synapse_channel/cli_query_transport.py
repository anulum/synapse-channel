# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — shared CLI hub-query transport
"""Shared connect, request, poll, and cleanup flow for CLI queries and confirmed task writes."""

from __future__ import annotations

import asyncio
import contextlib
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from websockets.exceptions import ConnectionClosed

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.connect_failures import (
    describe_connect_failure,
    is_identity_refused_close,
    welcomed,
)
from synapse_channel.core.protocol import MessageType
from synapse_channel.terminal_text import terminal_text

AgentFactory = Callable[..., SynapseAgent]


CLOSE_REPORT_SECONDS = 1.0
"""How long a closed query connection may take to record its close reason."""


async def _query_attempt(
    *,
    uri: str,
    connect_name: str,
    failure_name: str,
    token: str | None,
    response_type: str,
    request: Callable[[SynapseAgent], Awaitable[None]],
    render: Callable[[Any], None],
    transform: Callable[[dict[str, Any]], Any],
    agent_factory: AgentFactory,
    attempts: int,
    ready_timeout: float,
    suppress_identity_refusal: bool,
    report_connect_failure: Callable[[str], None] = print,
    surface_error: bool = False,
) -> tuple[int, bool]:
    """Run one query connection and classify an identity-only refusal."""
    results: list[Any] = []
    errors: list[str] = []

    async def collect(data: dict[str, Any]) -> None:
        if data.get("type") == response_type:
            results.append(transform(data))
        elif surface_error and data.get("type") == MessageType.ERROR:
            errors.append(str(data.get("payload") or "hub refused the request"))

    agent = agent_factory(connect_name, collect, uri=uri, verbose=False, token=token)
    conn_task = asyncio.create_task(agent.connect())
    try:
        if not await welcomed(agent, conn_task, timeout=ready_timeout):
            return _connection_failure(
                agent, failure_name, uri, suppress_identity_refusal, report_connect_failure
            )
        try:
            await request(agent)
        except ConnectionClosed:
            # The hub closed the connection after its welcome, before the
            # request could be written (a refused identity, for one). Let the
            # listener record why, briefly, and report that instead of a
            # traceback; nothing was sent, so nothing is retried.
            await asyncio.wait((conn_task,), timeout=CLOSE_REPORT_SECONDS)
            return _connection_failure(
                agent, failure_name, uri, suppress_identity_refusal, report_connect_failure
            )
        await _await_reply(agent, results, errors, attempts=attempts, surface_error=surface_error)
        if results:
            render(results[-1])
            return 0, False
        if surface_error and errors:
            print(terminal_text(errors[-1]))
            return 1, False
        if agent.last_close_code is not None:
            return _connection_failure(
                agent, failure_name, uri, suppress_identity_refusal, report_connect_failure
            )
        print(
            "synapse: no matching reply before the response deadline; "
            "request outcome is unconfirmed and any write may already have been applied. "
            "Inspect the hub state before retrying; no automatic retry was made.",
            file=sys.stderr,
        )
        return 1, False
    finally:
        agent.running = False
        # Finish the WebSocket close handshake before cancelling the listener.
        # Cancelling ``connect`` directly can return to a one-shot CLI caller
        # while the hub still owns ``connect_name``.  An immediate follow-up
        # command under the same identity is then spuriously refused as a live
        # duplicate (and repeated calls can transiently consume hub capacity).
        connection = agent.connection
        if connection is not None:
            with contextlib.suppress(Exception):
                await connection.close()
        if not conn_task.done():
            conn_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await conn_task


async def _await_reply(
    agent: SynapseAgent,
    results: list[Any],
    errors: list[str],
    *,
    attempts: int,
    surface_error: bool,
) -> None:
    """Wait up to ``attempts`` short ticks for a reply, a surfaced error or a close."""
    for _ in range(attempts):
        if results or (surface_error and errors) or agent.last_close_code is not None:
            return
        await asyncio.sleep(0.05)


def _connection_failure(
    agent: SynapseAgent,
    name: str,
    uri: str,
    suppress_identity_refusal: bool,
    report: Callable[[str], None],
) -> tuple[int, bool]:
    """Classify a closed connection without treating timeout as identity refusal."""
    identity_refused = is_identity_refused_close(agent.last_close_code, agent.last_close_reason)
    if not (identity_refused and suppress_identity_refusal):
        report(
            describe_connect_failure(
                name, uri, close_code=agent.last_close_code, close_reason=agent.last_close_reason
            )
        )
    return 1, identity_refused


async def _drop_message(_data: dict[str, Any]) -> None:
    """Discard a hub message — for probes that only need the connection to open."""
    return None


def _identity(data: dict[str, Any]) -> dict[str, Any]:
    """Return the message unchanged — the default reply transform for a query."""
    return data


async def _query_hub(
    *,
    uri: str,
    name: str,
    token: str | None,
    response_type: str,
    request: Callable[[SynapseAgent], Awaitable[None]],
    render: Callable[[Any], None],
    transform: Callable[[dict[str, Any]], Any] = _identity,
    agent_factory: AgentFactory = SynapseAgent,
    attempts: int = 50,
    ready_timeout: float = 5.0,
    identity_fallback_name: str | None = None,
    surface_error: bool = False,
    report_connect_failure: Callable[[str], None] = print,
) -> int:
    """Connect, issue one request, await the matching reply, render it, and exit.

    The shared connect → ready → request → poll → cleanup flow behind ``who``,
    ``state``, ``board``, ``manifest``, and the task writes; a caller supplies only
    the reply ``response_type``, how to ``request`` it, what to ``render``, and an
    optional ``transform`` from the raw message to the rendered value.

    Parameters
    ----------
    uri : str
        Hub endpoint to connect to.
    name : str
        Display name of the requester.
    token : str | None
        Shared-secret token for a secured hub.
    response_type : str
        The inbound message type that answers the request.
    request : Callable[[SynapseAgent], Awaitable[None]]
        Coroutine that issues the request on the connected agent.
    render : Callable[[Any], None]
        Renders the latest (transformed) reply; it prints and returns nothing.
    transform : Callable[[dict[str, Any]], Any], default=_identity
        Maps the raw reply to the value handed to ``render``. Identity by default.
    agent_factory : AgentFactory, default=SynapseAgent
        Factory for the client agent; injectable for testing.
    attempts : int, default=50
        Poll attempts (50 ms each) for the reply before giving up. Defaults to ``50``.
    ready_timeout : float, default=5.0
        Seconds to wait for the welcome handshake before treating the hub as
        unreachable. Defaults to ``5.0``.
    identity_fallback_name : str | None, default=None
        A separately scoped signed identity used only when the primary name is
        refused with the exact identity-binding close class. Network, capacity,
        ownership, and protocol failures never trigger the fallback.
    surface_error : bool, default=False
        When ``True``, a hub ``error`` reply to the request is printed and the
        command exits ``1`` instead of falling through to a silent ``0``.
    report_connect_failure : Callable[[str], None], default=print
        Callback that reports a connection failure; the default writes the
        diagnostic to stdout, as direct queries do.

    Returns
    -------
    int
        ``0`` only once a matching reply is rendered. ``1`` when the hub is
        unreachable, closes, sends a surfaced refusal, or no matching reply
        arrives before the response deadline. A missing reply leaves the request
        outcome unconfirmed: a write may have committed. It is never retried
        automatically or treated as an identity refusal.
    """
    fallback = str(identity_fallback_name or "").strip()
    primary_code, identity_refused = await _query_attempt(
        uri=uri,
        connect_name=name,
        failure_name=name,
        token=token,
        response_type=response_type,
        request=request,
        render=render,
        transform=transform,
        agent_factory=agent_factory,
        attempts=attempts,
        ready_timeout=ready_timeout,
        suppress_identity_refusal=bool(fallback and fallback != name),
        surface_error=surface_error,
        report_connect_failure=report_connect_failure,
    )
    if not identity_refused or not fallback or fallback == name:
        return primary_code
    fallback_code, _ = await _query_attempt(
        uri=uri,
        connect_name=fallback,
        failure_name=name,
        token=token,
        response_type=response_type,
        request=request,
        render=render,
        transform=transform,
        agent_factory=agent_factory,
        attempts=attempts,
        ready_timeout=ready_timeout,
        suppress_identity_refusal=False,
        surface_error=surface_error,
        report_connect_failure=report_connect_failure,
    )
    return fallback_code
