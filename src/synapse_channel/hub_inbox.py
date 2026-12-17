# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — authenticated durable hub inbox reads
"""Read exact-identity journal pages over the configured hub connection."""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import sys
import uuid
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from websockets.exceptions import WebSocketException

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.owner_registration import register_owner
from synapse_channel.core.protocol import MessageType, is_recipient
from synapse_channel.hub_inbox_cursor import (
    HubInboxCursor,
    hub_inbox_cursor_path,
    load_hub_inbox_cursor,
    save_hub_inbox_cursor,
)
from synapse_channel.machine_identity import machine_identity_agent_kwargs


def inbox_query(identity: str, cursor: HubInboxCursor, limit: int) -> dict[str, object]:
    """Build a versioned exact-identity request without changing the wire version.

    Parameters
    ----------
    identity : str
        Connected identity or its recognised receive-only sidecar's owner.
    cursor : HubInboxCursor
        Previously consumed hub-bound sequence.
    limit : int
        Maximum returned messages, from 1 to 100.

    Returns
    -------
    dict[str, object]
        Additive ``history_request`` fields; old hubs cannot confirm this schema.
    """
    return {
        "version": 1,
        "identity": identity,
        "hub_id": cursor.hub_id,
        "since_seq": cursor.seq,
        "limit": limit,
    }


def validate_inbox_page(
    response: dict[str, Any],
    identity: str,
    cursor: HubInboxCursor,
    *,
    roles: Iterable[str] = (),
    limit: int = 100,
) -> dict[str, Any]:
    """Validate a journal page before any local cursor can advance.

    Parameters
    ----------
    response : dict[str, Any]
        Correlated response from the authenticated hub connection.
    identity : str
        Exact requested identity.
    cursor : HubInboxCursor
        Previously accepted hub binding and sequence.
    roles : Iterable[str], default=()
        Full roles declared by this connection, used to validate role-directed rows.
    limit : int, default=100
        Requested maximum number of messages before any local filtering.

    Returns
    -------
    dict[str, Any]
        Validated page, including explicit availability and pagination state.

    Raises
    ------
    ValueError
        When the hub is legacy, the page is malformed, or its cursor crosses hubs.
    """
    _require_page_limit(limit)
    page = response.get("inbox_page")
    if not isinstance(page, dict) or type(page.get("version")) is not int or page["version"] != 1:
        raise ValueError("hub does not support durable inbox pages")
    if page.get("available") is not True:
        raise ValueError("hub refused the durable inbox query")
    hub_id, seq, messages = page.get("hub_id"), page.get("cursor"), page.get("messages")
    if (
        page.get("identity") != identity
        or not isinstance(hub_id, str)
        or not hub_id
        or (cursor.hub_id and cursor.hub_id != hub_id)
        or type(seq) is not int
        or seq < cursor.seq
        or seq > 9223372036854775807
        or type(page.get("has_more")) is not bool
        or not isinstance(messages, list)
        or len(messages) > limit
        or (page.get("has_more") and seq == cursor.seq)
    ):
        raise ValueError("invalid durable inbox page")
    _validate_messages(messages, identity, tuple(roles), cursor.seq, seq)
    return page


def _validate_messages(
    messages: list[Any], identity: str, roles: tuple[str, ...], previous: int, seq: int
) -> None:
    """Check each row against the same recipient set and ascending journal window."""
    for frame in messages:
        if (
            not isinstance(frame, dict)
            or type(frame.get("seq")) is not int
            or not previous < frame["seq"] <= seq
            or frame.get("type") != MessageType.CHAT
            or frame.get("channel")
            or frame.get("sender") == identity
            or not is_recipient(str(frame.get("target") or "all"), identity, roles)
        ):
            raise ValueError("invalid durable inbox message")
        previous = frame["seq"]


# A hang guard, not a measurement. Registration waits for the welcome.
# Five seconds expires while a loaded hub is still welcoming, and the
# socket then has no close frame. The read fails once; it is not retried.
INBOX_READY_HANG_GUARD_SECONDS = 30.0


def _require_page_limit(limit: int) -> None:
    """Apply the same page size contract to requests and received pages."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("invalid inbox read bounds")


def _require_read_bounds(limit: int, timeout: float, since: int | None) -> None:
    """Refuse a page size, deadline or explicit sequence outside the contract."""
    _require_page_limit(limit)
    if (
        not math.isfinite(timeout)
        or timeout <= 0
        or (
            since is not None
            and (type(since) is not int or since < 0 or since > 9223372036854775807)
        )
    ):
        raise ValueError("invalid inbox read bounds")


def _query_cursor(stored: HubInboxCursor, since: int | None, connected_hub: str) -> HubInboxCursor:
    """Return the cursor to send.

    An omitted sequence keeps the stored cursor, including the absent cursor
    that asks for the newest page. An explicit sequence names the stored hub
    when one is recorded, otherwise the hub that just welcomed this connection.
    """
    if since is None:
        return stored
    known = stored.hub_id or connected_hub
    if not known or known == "unknown":
        raise ValueError("explicit inbox start has no hub")
    return HubInboxCursor(known, since)


def _unavailable(agent: SynapseAgent) -> str:
    """Name why the inbox connection did not become ready, with the hub's close."""
    return (
        "hub inbox connection is unavailable "
        f"(close code {agent.last_close_code}, reason {agent.last_close_reason!r})"
    )


def _report_page(page: dict[str, Any], uri: str) -> None:
    """Flush a validated page with its source before the caller persists the cursor."""
    print(
        json.dumps(
            {
                **page,
                "source": uri,
                "transport_boundary": "read does not prove model processing",
            }
        ),
        flush=True,
    )


def _report_failure(identity: str, exc: BaseException) -> None:
    """Print the unchanged refusal page and name the cause on stderr.

    Stdout keeps the stable refusal object; stderr carries the exception type
    and message so a failed read can be diagnosed without changing that object.
    """
    print(
        json.dumps(
            {
                "available": False,
                "identity": identity,
                "error": "cannot read durable hub inbox; cursor unchanged",
            }
        ),
        flush=True,
    )
    print(f"inbox read failed: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


async def read_hub_inbox(
    *,
    uri: str,
    identity: str,
    home: Path,
    token: str | None = None,
    limit: int = 50,
    timeout: float = INBOX_READY_HANG_GUARD_SECONDS,
    since: int | None = None,
) -> int:
    """Print one authenticated page and then persist its isolated local cursor.

    Parameters
    ----------
    uri : str
        Hub endpoint.
    identity : str
        Exact identity to connect as; no existing receiver is displaced, and a
        closing connection of the same identity is waited for within
        ``timeout``.
    home : Path
        Owner-local coordination home.
    token : str | None, default=None
        Hub secret read at runtime; never stored in a cursor.
    limit : int, default=50
        Returned messages per page, from 1 to 100.
    timeout : float, default=INBOX_READY_HANG_GUARD_SECONDS
        Positive welcome and response deadline in seconds. The default is
        :data:`INBOX_READY_HANG_GUARD_SECONDS`. One attempt; a missed welcome
        is a failure, not a second connection.
    since : int | None, default=None
        Explicit journal sequence on the known hub. ``None`` uses the stored
        cursor. Sequence 0 with that hub pages forward; it is not the absent
        cursor.

    Returns
    -------
    int
        Zero after a validated page and durable cursor; one on refusal or failure.
        No failure falls back to an unrelated local feed.
    """
    agent: SynapseAgent | None = None
    task: asyncio.Task[None] | None = None
    try:
        _require_read_bounds(limit, timeout, since)
        path = hub_inbox_cursor_path(home, uri, identity)
        cursor = load_hub_inbox_cursor(path)
        request_id = uuid.uuid4().hex
        reply: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()

        async def receive(data: dict[str, Any]) -> None:
            """Accept the matching page or an unversioned legacy refusal only."""
            if data.get("type") == MessageType.HISTORY_SNAPSHOT and not reply.done():
                echo = data.get("request_id")
                if echo == request_id or (echo is None and "inbox_page" not in data):
                    reply.set_result(data)

        agent = SynapseAgent(
            identity,
            receive,
            uri=uri,
            token=token,
            verbose=False,
            **machine_identity_agent_kwargs(),
        )
        task = await register_owner(agent, timeout)
        if task is None:
            raise ValueError(_unavailable(agent))
        query_cursor = _query_cursor(cursor, since, str(agent.hub_id or ""))
        await agent.send_message(
            MessageType.HISTORY_REQUEST,
            target="System",
            payload="durable inbox",
            request_id=request_id,
            inbox_query=inbox_query(identity, query_cursor, limit),
        )
        response = await asyncio.wait_for(reply, timeout=timeout)
        page = validate_inbox_page(response, identity, query_cursor, roles=agent.roles, limit=limit)
        if page["hub_id"] != agent.hub_id:
            raise ValueError("inbox page does not belong to the connected hub")
        _report_page(page, uri)
        save_hub_inbox_cursor(path, HubInboxCursor(page["hub_id"], page["cursor"]))
        return 0
    except (TimeoutError, OSError, ValueError, WebSocketException) as exc:
        _report_failure(identity, exc)
        return 1
    finally:
        if agent is not None:
            agent.running = False
            if agent.connection is not None:
                with contextlib.suppress(Exception):
                    await agent.connection.close()
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
