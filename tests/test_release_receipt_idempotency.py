# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — durable release receipt retries

"""Verify receipt recording over real WebSockets and SQLite journals."""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

from websockets.asyncio.client import connect

from hub_e2e_helpers import connect_agent, read_until_type, running_hub, send_json
from synapse_channel.core.handlers.release_receipt_binding import handle_release_receipt_record
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.receipt_log_binding import RECEIPT_CONTENT_PROFILE

_OWNER = "ALPHA/recorder"
_KEY = "release-42"
_RECORDED = MessageType.RELEASE_RECEIPT_RECORDED


def _request() -> dict[str, Any]:
    """Return one valid release receipt request before the caller chooses its key."""
    return {
        "type": MessageType.RELEASE_RECEIPT_RECORD,
        "target": "System",
        "sender": _OWNER,
        "payload": "",
        "owner": _OWNER,
        "task_id": "ALPHA/task-42",
        "digest_profile": RECEIPT_CONTENT_PROFILE,
        "receipt_digest": "a" * 64,
    }


def _bindings(store: EventStore) -> list[int]:
    """Read the durable receipt positions independently of the hub reply."""
    return [row.seq for row in store.iter_events(kinds=[EventKind.RELEASE_RECEIPT_BINDING])]


async def test_missing_key_does_not_spend_quota_or_block_a_corrected_retry(tmp_path: Path) -> None:
    """Reject unkeyed frames, record once and replay the proof after a restart."""
    path = tmp_path / "receipts.db"
    keyed = dict(_request(), idem_key=_KEY)
    with EventStore(path) as store:
        hub = SynapseHub(journal=store)
        hub.guard_evidence_quota.max_events = 1
        async with running_hub(hub) as (_, uri), connect(uri) as socket:
            await read_until_type(socket, "welcome")
            for frame in (_request(), dict(_request(), idem_key="")):
                await send_json(socket, **frame)
                error = await read_until_type(socket, MessageType.ERROR)
                assert error["error_code"] == "release_receipt_idem_key_required"
                assert error["target"] == _OWNER
                assert _bindings(store) == []
            await send_json(socket, **keyed)
            recorded = await read_until_type(socket, _RECORDED)
            assert recorded["receipt_digest"] == keyed["receipt_digest"]
            assert _bindings(store) == [recorded["binding_seq"]]
            await send_json(socket, **keyed)
            assert await read_until_type(socket, _RECORDED) == recorded
    with EventStore(path) as reopened:
        async with running_hub(SynapseHub(journal=reopened)) as (_, uri), connect(uri) as socket:
            await read_until_type(socket, "welcome")
            await send_json(socket, **keyed)
            assert await read_until_type(socket, _RECORDED) == recorded
            await send_json(socket, **dict(keyed, receipt_digest="b" * 64))
            conflict = await read_until_type(socket, MessageType.ERROR)
            assert conflict["error_code"] == "idempotency_conflict"
            assert _bindings(reopened) == [recorded["binding_seq"]]
            assert reopened.pending_operation_outbox_count() == 0


async def test_journal_contention_returns_an_error_then_allows_the_same_key(tmp_path: Path) -> None:
    """A failed SQLite transaction must leave no binding or cached success."""
    path = tmp_path / "locked.db"
    frame = dict(_request(), idem_key=_KEY)
    with EventStore(path) as store, closing(sqlite3.connect(path)) as writer:
        async with running_hub(SynapseHub(journal=store)) as (_, uri), connect(uri) as socket:
            await read_until_type(socket, "welcome")
            writer.execute("BEGIN IMMEDIATE")
            try:
                await send_json(socket, **frame)
                error = await read_until_type(socket, MessageType.ERROR, timeout=30)
            finally:
                writer.rollback()
            assert error["error_code"] == "release_receipt_unavailable"
            assert error["target"] == _OWNER
            assert _bindings(store) == []
            assert store.pending_operation_outbox_count() == 0
            await send_json(socket, **frame)
            recorded = await read_until_type(socket, _RECORDED)
            assert _bindings(store) == [recorded["binding_seq"]]


async def test_concurrent_handler_calls_share_one_commit_and_proof(tmp_path: Path) -> None:
    """Two admitted operations reaching the actor together must share the winning result."""
    with EventStore(tmp_path / "race.db") as store:
        async with running_hub(SynapseHub(journal=store)) as (hub, uri):
            client = await connect_agent(_OWNER, uri)
            try:
                socket = hub.agent_sockets[_OWNER]
                await asyncio.gather(
                    *(
                        handle_release_receipt_record(
                            hub, _OWNER, dict(_request(), idem_key=_KEY), socket
                        )
                        for _ in range(2)
                    )
                )
                first = await client.recorder.wait_for(lambda m: m.get("type") == _RECORDED)
                client.recorder.messages.remove(first)
                second = await client.recorder.wait_for(lambda m: m.get("type") == _RECORDED)
                assert first == second
                assert _bindings(store) == [first["binding_seq"]]
                assert store.pending_operation_outbox_count() == 0
            finally:
                await client.close()
