# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — bounded authenticated owner registration
"""Bound same-owner socket retirement without transferring or taking over identity."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from websockets.exceptions import ConnectionClosed

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.agent_dispatch import invoke_message_callback
from synapse_channel.connect_failures import closed_after_ready
from synapse_channel.core.protocol import SENDER_HUB, MessageType


async def _registered_profile(agent: SynapseAgent, timeout: float) -> bool:
    """Verify binding after an open hub's pre-registration welcome."""
    callback = agent.callback
    request_id = uuid.uuid4().hex
    bound = asyncio.Event()
    supports_confirmation = False
    deadline = asyncio.get_running_loop().time() + timeout

    async def collect(data: dict[str, Any]) -> None:
        """Consume this binding probe and preserve the caller's other inbound frames."""
        nonlocal supports_confirmation
        if data.get("type") == MessageType.WELCOME:
            supports_confirmation = bool(data.get("lock_renewal_session"))
        if (
            data.get("type") == MessageType.STATE_SNAPSHOT
            and data.get("sender") == SENDER_HUB
            and data.get("hub_id") == agent.hub_id
            and data.get("target") == agent.name
            and data.get("request_id") == request_id
        ):
            bound.set()
        elif callback is not None:
            await invoke_message_callback(callback, data)

    agent.callback = collect
    try:
        if not await agent.wait_until_ready(timeout=timeout):
            return False
        if not supports_confirmation:
            return not await closed_after_ready(
                agent,
                timeout=max(0.0, deadline - asyncio.get_running_loop().time()),
            )
        await agent.send_message(
            MessageType.STATE_REQUEST,
            target="System",
            payload="snapshot",
            request_id=request_id,
        )
        await bound.wait()
        return True
    except (ConnectionClosed, OSError):
        return False
    finally:
        agent.callback = callback


CANCEL_RETRY_SECONDS = 1.0
"""How long to wait for cancelled registration tasks before cancelling again."""


async def _cancel_registration(
    agent: SynapseAgent,
    listener: asyncio.Task[None],
    ready: asyncio.Task[bool],
) -> bool:
    """Join both tasks and report whether cancellation interrupted the listener.

    A task can swallow a cancellation: on Python 3.11, ``asyncio.wait_for``
    returns normally when its inner wait completes at the moment it is
    cancelled, and the readiness probe then goes on to wait for a reply that a
    closed socket never brings. Each unfinished task is therefore cancelled
    again every :data:`CANCEL_RETRY_SECONDS` until it ends, so a task that
    swallows one cancellation no longer holds the join; only a task that
    ignores every cancellation could keep it waiting.
    """
    unfinished = not listener.done()
    agent.running = False
    pending = {task for task in (ready, listener) if not task.done()}
    while pending:
        for task in pending:
            task.cancel()
        _done, pending = await asyncio.wait(pending, timeout=CANCEL_RETRY_SECONDS)
    for task in (ready, listener):
        # Retrieve each outcome, as the earlier gather did, so none is reported unhandled.
        if not task.cancelled():
            task.exception()
    return unfinished


async def register_owner(agent: SynapseAgent, timeout: float) -> asyncio.Task[None] | None:
    """Return a ready listener, retrying only exact name conflicts within one budget.

    Any other end of the connection ends the registration too, since nothing can
    confirm the name after it.

    Parameters
    ----------
    agent : SynapseAgent
        Original authenticated identity, with no takeover enabled.
    timeout : float
        Whole registration allowance, including retirement retries.

    Returns
    -------
    asyncio.Task[None] | None
        Caller-owned live listener, or None after refusal or timeout.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    last_refusal: tuple[int, str] | None = None
    while (remaining := deadline - loop.time()) > 0:
        listener = asyncio.create_task(agent.connect())
        ready = asyncio.create_task(_registered_profile(agent, remaining))
        try:
            done, _ = await asyncio.wait(
                (listener, ready), timeout=remaining, return_when=asyncio.FIRST_COMPLETED
            )
            if ready in done and ready.result() and not listener.done():
                return listener
            if ready in done and not ready.result():
                # The hub's close may still be on its way; the listener records it.
                await asyncio.wait((listener,), timeout=max(0.0, deadline - loop.time()))
        except BaseException:
            # A cancelled or failed attempt still joins both of its tasks.
            await _cancel_registration(agent, listener, ready)
            raise
        pending_listener = await _cancel_registration(agent, listener, ready)
        # A Git hook can finish before the hub retires its socket. Retry only
        # that precise admission refusal; credentials and ownership rules
        # remain unchanged, and no release has crossed the send boundary.
        if agent.last_close_code != 4009 or agent.last_close_reason != "name conflict":
            if pending_listener and last_refusal and agent.last_close_code is None:
                agent.last_close_code, agent.last_close_reason = last_refusal
            return None
        last_refusal = (4009, "name conflict")
        await asyncio.sleep(min(0.05, max(0.0, deadline - loop.time())))
    return None


OWNER_CLOSE_SECONDS = 0.25
"""Bound the close handshake well inside one tick, including on a silent peer."""


async def close_owner(agent: SynapseAgent, listener: asyncio.Task[None] | None) -> None:
    """Retire a bound socket normally and always join its listener.

    Cancelling the reader inside the WebSocket context first would
    signal internal error 1011 even after a successful exchange. Close
    only this connection. If its reply stalls or the surrounding lease
    deadline cancels us, abort the transport before joining the reader.
    """
    agent.running = False
    if listener is None:
        return
    connection = agent.connection
    try:
        if connection is not None:
            try:
                async with asyncio.timeout(OWNER_CLOSE_SECONDS):
                    await connection.close()
            except TimeoutError:
                connection.transport.abort()
            except asyncio.CancelledError:
                connection.transport.abort()
                raise
    finally:
        await _join_owner_listener(agent, listener)


async def _join_owner_listener(agent: SynapseAgent, listener: asyncio.Task[None]) -> None:
    """Retire a reader without passing the caller's cancellation into its cleanup."""
    loop = asyncio.get_running_loop()
    retry_at = loop.time()
    joined = asyncio.gather(listener, return_exceptions=True)
    allow_join = True
    interrupted = False
    while not joined.done():
        now = loop.time()
        if now >= retry_at:
            # A slow callback can finish after a retry falls due. Give
            # the reader one interval when it detaches to join its
            # heartbeat. Cancelling that join would prevent reuse.
            if allow_join and agent.transport.joining_heartbeat:
                allow_join = False
            else:
                listener.cancel()
            retry_at = now + OWNER_CLOSE_SECONDS
        try:
            await asyncio.wait((joined,), timeout=retry_at - now)
        except asyncio.CancelledError:
            interrupted = True
    if interrupted:
        raise asyncio.CancelledError
