# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — delivery handler refusal and journal integrity
"""Pin the recipient stage handler's defensive response with a queued delivery."""

from __future__ import annotations

import json
from contextlib import AsyncExitStack
from pathlib import Path

import pytest

from hub_e2e_helpers import read_until_type, running_hub
from synapse_channel.core.handlers.delivery_modes import handle_delivery_stage
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from test_delivery_hub import _intent, _register


@pytest.mark.real_hub
async def test_unregistered_stage_refuses_without_changing_the_delivery(tmp_path: Path) -> None:
    """Call the handler directly because the wire registry admits only three stage verbs."""
    store = EventStore(tmp_path / "hub.db")
    async with AsyncExitStack() as peers:
        hub, uri = await peers.enter_async_context(
            running_hub(SynapseHub(journal=store, hub_id="hub-1"))
        )
        receiver, session = await _register(
            uri, "P/receiver", capabilities={"next_turn": "emulated"}
        )
        peers.push_async_callback(receiver.close)
        assert session is not None
        sender, _ = await _register(uri, "P/author")
        peers.push_async_callback(sender.close)
        request = _intent(session["incarnation"])
        await sender.send(json.dumps(request))
        status = await read_until_type(sender, MessageType.DELIVERY_STATUS)
        offer = await read_until_type(receiver, MessageType.DELIVERY_OFFER)
        key = offer["operation_key"]
        assert status["operation_key"] == key
        record = store.delivery.get(key)
        assert record is not None and record.stage == "queued"
        before = list(store.iter_events())
        await handle_delivery_stage(
            hub,
            "P/receiver",
            {
                "type": "unknown_stage",
                "mutation_id": "recipient-ack",
                "evidence": {"receipt_id": "receipt-1"},
                "protocol_version": 3,
                "operation_key": key,
                "request_id": request["request_id"],
                "task_id": request["task_id"],
            },
            hub.clients.agent_sockets["P/receiver"],
        )
        reply = await read_until_type(receiver, MessageType.DELIVERY_REFUSED)
        assert reply["reason_code"] == "invalid_shape"
        assert reply["payload"] == "delivery stage verb is unsupported"
        assert reply["request_id"] == request["request_id"]
        assert store.delivery.get(key) == record
        assert list(store.iter_events()) == before
