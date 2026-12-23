# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — durable delivery projection failures
"""Exercise lost delivery rows through live version-three WebSocket sessions."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import ClientConnection

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import read_json, read_until_type, running_hub
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from test_delivery_hub import _intent, _register


async def _reply(sender: ClientConnection) -> dict[str, Any]:
    """Read the next delivery reply without skipping an unexpected success."""
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        while True:
            frame = await read_json(sender)
            if frame["type"] in (MessageType.DELIVERY_STATUS, MessageType.DELIVERY_REFUSED):
                return frame


@pytest.mark.real_hub
async def test_missing_offer_refuses_retry_but_reconnect_replays_later_work(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A missing first offer cannot hide or impersonate a later committed offer."""
    path = tmp_path / "hub.db"
    capabilities = {"follow_up": "native"}
    with EventStore(path) as store:
        async with running_hub(SynapseHub(journal=store, hub_id="hub-1")) as (_, uri):
            receiver, session = await _register(uri, "P/receiver", capabilities=capabilities)
            sender, _ = await _register(uri, "P/author")
            try:
                assert session is not None
                request = _intent(session["incarnation"])
                await sender.send(json.dumps(request))
                first = await _reply(sender)
                lost = await read_until_type(receiver, MessageType.DELIVERY_OFFER)
                assert first["operation_key"] == lost["operation_key"]
                with closing(sqlite3.connect(path)) as db, db:
                    deleted = db.execute(
                        "DELETE FROM delivery_notifications WHERE notification_id = ?",
                        (lost["notification_id"],),
                    )
                    assert deleted.rowcount == 1
                before = store.max_seq()
                await sender.send(json.dumps(request))
                refusal = await _reply(sender)
                assert refusal["type"] == MessageType.DELIVERY_REFUSED
                assert refusal["reason_code"] == "state_conflict"
                assert request["body"] not in json.dumps(refusal)
                assert store.max_seq() == before

                other = dict(request, request_id="req-2", idempotency_key="idem-2", task_id="T-2")
                await sender.send(json.dumps(other))
                second = await _reply(sender)
                offered = await read_until_type(receiver, MessageType.DELIVERY_OFFER)
                assert offered["operation_key"] == second["operation_key"] != first["operation_key"]
                await receiver.close()
                caplog.clear()
                receiver, resumed = await _register(uri, "P/receiver", capabilities=capabilities)
                assert resumed is not None and resumed["incarnation"] == session["incarnation"]
                replayed = await read_until_type(receiver, MessageType.DELIVERY_OFFER)
                assert replayed == offered
                assert "missing queued delivery offer" in caplog.text
                assert request["body"] not in caplog.text
                assert store.delivery.notification(lost["notification_id"]) is None
            finally:
                await receiver.close()
                await sender.close()


@pytest.mark.real_hub
async def test_status_refuses_lost_aggregate_after_expiry(tmp_path: Path) -> None:
    """Losing the index after a committed expiry must never resurrect a queued answer."""
    path = tmp_path / "hub.db"
    with EventStore(path) as store:
        async with running_hub(SynapseHub(journal=store, hub_id="hub-1")) as (_, uri):
            receiver, session = await _register(
                uri, "P/receiver", capabilities={"follow_up": "native"}
            )
            sender, _ = await _register(uri, "P/author")
            try:
                assert session is not None
                request = _intent(session["incarnation"])
                deadline = time.time() + 2.0
                request["deadline"] = deadline
                await sender.send(json.dumps(request))
                queued = await _reply(sender)
                assert queued["stage"] == "queued"
                key = queued["operation_key"]
                await read_until_type(receiver, MessageType.DELIVERY_OFFER)
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute(
                        "CREATE TRIGGER lose_projection AFTER UPDATE OF delivered_at "
                        "ON delivery_notifications WHEN NEW.audience = 'P/author' "
                        "BEGIN DELETE FROM delivery_requests "
                        "WHERE operation_key = NEW.operation_key; END"
                    )
                await asyncio.sleep(max(0.0, deadline - time.time()) + 0.05)
                await sender.send(
                    json.dumps(
                        {
                            "sender": "P/author",
                            "type": MessageType.DELIVERY_STATUS_REQUEST,
                            "target": "System",
                            "protocol_version": 3,
                            "operation_key": key,
                        }
                    )
                )
                expired = await _reply(sender)
                assert expired["stage"] == "expired" and expired["operation_key"] == key
                refusal = await _reply(sender)
                assert refusal["type"] == MessageType.DELIVERY_REFUSED
                assert refusal["reason_code"] == "state_conflict"
                assert store.delivery.get(key) is None
                assert tuple(store.iter_events())[-1].payload["stage"] == "expired"
            finally:
                await receiver.close()
                await sender.close()
