# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL - end-to-end tests for hub resource offers

from __future__ import annotations

from pathlib import Path

from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.state import MAX_OFFERS_PER_AGENT


async def test_resource_offer_is_broadcast_end_to_end() -> None:
    async with running_hub() as (_, uri):
        alpha = await connect_agent("ALPHA", uri)
        beta = await connect_agent("BETA", uri)
        try:
            await alpha.agent.send_message("resource", kind="llm", name="m", capacity=2)
            offered = await beta.recorder.wait_for(lambda m: m.get("type") == "resource_offered")
            assert offered["name"] == "m"
            assert offered["key"] == "ALPHA:llm:m"
        finally:
            await close_agents(alpha, beta)


async def test_resource_offer_missing_fields_errors_end_to_end() -> None:
    async with running_hub() as (_, uri):
        alpha = await connect_agent("ALPHA", uri)
        try:
            await alpha.agent.send_message("resource", kind="llm")
            error = await alpha.recorder.wait_for(lambda m: m.get("type") == "error")
            assert "kind+name" in error["payload"]
        finally:
            await close_agents(alpha)


async def test_resource_offer_quota_is_enforced_end_to_end() -> None:
    async with running_hub() as (_, uri):
        alpha = await connect_agent("ALPHA", uri)
        try:
            for index in range(MAX_OFFERS_PER_AGENT):
                await alpha.agent.send_message("resource", kind="llm", name=f"m{index}")
            await alpha.agent.send_message("resource", kind="llm", name="overflow")
            error = await alpha.recorder.wait_for(
                lambda m: m.get("type") == "error" and "quota" in str(m.get("payload"))
            )
            assert "quota" in error["payload"]
        finally:
            await close_agents(alpha)


async def test_keyed_resource_offer_replays_without_duplicate_journal_event(
    tmp_path: Path,
) -> None:
    """Replay one durable offer to its caller and broadcast it once to observers."""
    path = tmp_path / "offers.db"
    with EventStore(path) as journal:
        async with running_hub(SynapseHub(hub_id="test-resource-offer", journal=journal)) as (
            _,
            uri,
        ):
            alpha = await connect_agent("ALPHA", uri)
            beta = await connect_agent("BETA", uri)
            try:
                await alpha.agent.send_message(
                    MessageType.RESOURCE, kind="llm", name="m", capacity=2, idem_key="offer-1"
                )
                original = await alpha.recorder.wait_for(
                    lambda message: message.get("type") == MessageType.RESOURCE_OFFERED
                )
                broadcast = await beta.recorder.wait_for(
                    lambda message: message.get("type") == MessageType.RESOURCE_OFFERED
                )
                assert original == broadcast
                assert broadcast["key"] == "ALPHA:llm:m"
                alpha.recorder.messages.clear()

                await alpha.agent.send_message(
                    MessageType.RESOURCE, kind="llm", name="m", capacity=2, idem_key="offer-1"
                )

                replay = await alpha.recorder.wait_for(
                    lambda message: message.get("type") == MessageType.RESOURCE_OFFERED
                )
                assert replay == original
                await beta.agent.request_state()
                await beta.recorder.wait_for(
                    lambda message: message.get("type") == MessageType.STATE_SNAPSHOT
                )
                assert [
                    message
                    for message in beta.recorder.messages
                    if message.get("type") == MessageType.RESOURCE_OFFERED
                ] == [broadcast]
            finally:
                await close_agents(alpha, beta)

    with EventStore(path) as journal:
        (resource,) = (event for event in journal.read_all() if event.kind == EventKind.RESOURCE)
        assert resource.payload["agent"] == "ALPHA"
        assert resource.payload["name"] == "m"
        assert resource.payload["capacity"] == 2
        (operation,) = journal.read_operations()
        assert operation.response == original
        assert journal.pending_operation_outbox_count() == 0
