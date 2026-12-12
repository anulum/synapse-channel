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

from hub_e2e_helpers import read_json, read_until_type, running_hub
from synapse_channel.core.handlers.delivery_modes import handle_delivery_stage
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from test_delivery_hub import _intent, _register, _stage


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


@pytest.mark.real_hub
async def test_recipient_evidence_must_match_the_admitted_delivery(tmp_path: Path) -> None:
    """Refuse contradictory evidence without spending the recipient's mutation ID."""
    path = tmp_path / "hub.db"
    store = EventStore(path)
    async with AsyncExitStack() as peers:
        _, uri = await peers.enter_async_context(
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
        queued = await read_until_type(sender, MessageType.DELIVERY_STATUS)
        offer = await read_until_type(receiver, MessageType.DELIVERY_OFFER)
        key = queued["operation_key"]
        assert key == offer["operation_key"]
        for verb, stage, proof in (
            (MessageType.DELIVERY_BOUNDARY, "boundary_delivered", {"boundary": "turn-1"}),
            (MessageType.DELIVERY_ACK, "acknowledged", {"receipt_id": "local-1"}),
            (MessageType.DELIVERY_OUTCOME, "rejected", {"reason_code": "declined"}),
        ):
            outcome = stage if verb == MessageType.DELIVERY_OUTCOME else ""
            before = store.delivery.get(key)
            events = list(store.iter_events())
            for field in ("request_id", "task_id"):
                await _stage(
                    receiver,
                    msg_type=verb,
                    operation_key=key,
                    mutation_id=stage,
                    evidence={**proof, field: "unrelated"},
                    stage=outcome,
                )
                refusal = await read_json(receiver)
                assert refusal["type"] == MessageType.DELIVERY_REFUSED
                assert refusal["reason_code"] == "invalid_shape"
                assert store.delivery.get(key) == before
                assert list(store.iter_events()) == events
            await _stage(
                receiver,
                msg_type=verb,
                operation_key=key,
                mutation_id=stage,
                evidence={**proof, "task_id": request["task_id"]},
                stage=outcome,
            )
            for peer in (receiver, sender):
                status = await read_until_type(peer, MessageType.DELIVERY_STATUS)
                assert status["stage"] == stage
            assert len(list(store.iter_events())) == len(events) + 1

    with EventStore(path) as reopened:
        reopened.delivery.verify_replay()
        record = reopened.delivery.get(key)
        assert record is not None and record.stage == "rejected"
