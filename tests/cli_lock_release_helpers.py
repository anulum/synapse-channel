# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — real lock reply forwarding fixture
"""Forward real hub frames with bounded reply-loss and delay controls."""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Iterable

from websockets.asyncio.client import connect
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core.persistence import StoredEvent
from synapse_channel.core.protocol import MessageType


def without_renewals(rows: Iterable[StoredEvent]) -> list[StoredEvent]:
    """Return the rows without those that only renew a lease.

    ``synapse lock`` renews its lease every five seconds at the latest while the command
    runs, and the journal keeps each renewal as another claim of the same epoch. How many
    there are depends on the host, so a test counts the grants.
    """
    kept: list[StoredEvent] = []
    granted: set[tuple[object, object]] = set()
    for row in rows:
        if row.kind == "claim":
            grant = (row.payload["task_id"], row.payload["epoch"])
            if grant in granted:
                continue
            granted.add(grant)
        kept.append(row)
    return kept


@contextlib.asynccontextmanager
async def release_reply_proxy(
    uri: str,
    *,
    drop_confirmation: bool,
    grant_delay: float = 0,
    inject_foreign: bool = False,
    drop_release: bool = False,
    release_applied: asyncio.Event | None = None,
    retire_on_conflict: bool = False,
) -> AsyncIterator[tuple[str, dict[str, bool | int]]]:
    """Drop selected real hub replies while forwarding actual mutations unchanged.

    ``drop_release`` loses each real release frame on its way to the hub, and
    ``release_applied`` is set when the hub's release grant passes back through the proxy.
    With ``retire_on_conflict``, keep the claiming socket open until the hub refuses
    the first reconnect, forcing the real owner registration retry without a sleep.
    """
    conflict = asyncio.Event()
    fault: dict[str, bool | int] = {
        "name_conflict": False,
        "active": True,
        "claim_denied": False,
        "release_seen": False,
        "release_dispatches": 0,
        "confirmation_queries": 0,
    }

    async def bridge(client: ServerConnection) -> None:
        """Relay the actual connection and join both forwarding tasks on disconnect."""
        async with connect(uri) as upstream:
            claimed = False

            async def inbound() -> None:
                async for raw in client:
                    frame = json.loads(raw)
                    if frame.get("type") == MessageType.RELEASE:
                        fault["release_dispatches"] = int(fault["release_dispatches"]) + 1
                        if drop_release:
                            continue
                    if "release_confirmation" in frame:
                        fault["confirmation_queries"] = int(fault["confirmation_queries"]) + 1
                    await upstream.send(raw)

            async def outbound() -> None:
                """Relay verdicts and identify the socket that acquired the claim."""
                nonlocal claimed
                async for raw in upstream:
                    frame = json.loads(raw)
                    if frame.get("type") == MessageType.CLAIM_GRANTED:
                        claimed = True
                    if inject_foreign and frame.get("type") in (
                        MessageType.CLAIM_GRANTED,
                        MessageType.RELEASE_GRANTED,
                    ):
                        for change in ({"task_id": "other-task"}, {"owner": "another-owner"}):
                            await client.send(json.dumps({**frame, **change}))
                        if frame.get("type") == MessageType.RELEASE_GRANTED:
                            for change in (
                                {"hub_id": "another-hub"},
                                {"sender": "another-peer"},
                                {"release_operation_id": "another-operation"},
                            ):
                                await client.send(json.dumps({**frame, **change}))
                    if frame.get("type") == MessageType.CLAIM_DENIED:
                        fault["claim_denied"] = True
                    if frame.get("type") == MessageType.RELEASE_GRANTED:
                        fault["release_seen"] = True
                        if release_applied is not None:
                            release_applied.set()
                        if grant_delay:
                            await asyncio.sleep(grant_delay)
                    if fault["active"] and (
                        frame.get("type") == MessageType.RELEASE_GRANTED
                        or (drop_confirmation and "release_confirmation" in frame)
                    ):
                        continue
                    await client.send(raw)

            tasks = [asyncio.create_task(inbound()), asyncio.create_task(outbound())]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                # A normal close hides the hub's retryable registration refusal.
                if upstream.close_code == 4009 and upstream.close_reason == "name conflict":
                    fault["name_conflict"] = True
                    conflict.set()
                    await client.close(code=upstream.close_code, reason=upstream.close_reason)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
            if claimed and retire_on_conflict:
                await asyncio.wait_for(conflict.wait(), timeout=HANG_GUARD_SECONDS)

    async def handler(client: ServerConnection) -> None:
        with contextlib.suppress(ConnectionClosed):
            await bridge(client)

    async with serve(handler, "127.0.0.1", 0) as server:
        yield f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}", fault
