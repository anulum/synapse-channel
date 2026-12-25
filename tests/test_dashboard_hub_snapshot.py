# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — what the hub snapshot keeps from a hub that answers in an older or odd shape
"""The hub snapshot keeps only what a hub said; its document keeps no projection inputs."""

from __future__ import annotations

from typing import Any

from cli_query_reply_helpers import query_reply_proxy
from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.protocol import MessageType
from synapse_channel.dashboard_hub_snapshot import DashboardSnapshot, fetch_dashboard_snapshot


async def test_an_old_hubs_unknown_id_and_malformed_cards_are_not_kept() -> None:
    """A real hub answers; its name and three cards change on the way to the client."""
    card = {"agent": "harbour/api", "skills": []}

    def aged(frame: dict[str, Any]) -> dict[str, Any]:
        if frame["type"] == MessageType.WELCOME:
            return {name: value for name, value in frame.items() if name != "hub_id"}
        if frame["type"] == MessageType.MANIFEST_SNAPSHOT:
            return {**frame, "manifest": [card, "not a card", 7, None]}
        return frame

    async with running_hub(SynapseHub()) as (_hub, uri):
        seat = await connect_agent("harbour/api", uri)
        try:
            async with query_reply_proxy(uri, response_type=(), lose_reply=False, change=aged) as (
                proxy,
                trace,
            ):
                snapshot = await fetch_dashboard_snapshot(
                    uri=proxy,
                    name="SYNAPSE-CHANNEL/dashboard",
                    token=None,
                    ready_timeout=HANG_GUARD_SECONDS,
                    response_timeout=HANG_GUARD_SECONDS,
                )
        finally:
            await close_agents(seat)

    assert trace.replies.count(MessageType.WELCOME) == 1
    # The client's placeholder is not a hub id: the document says "not reported", not "unknown".
    assert snapshot.hub_id == ""
    # Only mapping cards are capability cards; anything else is dropped, not served.
    assert snapshot.manifest == [card]
    assert "harbour/api" in snapshot.online_agents


def test_the_document_keeps_no_peer_marker_and_no_projection_inputs() -> None:
    snapshot = DashboardSnapshot(
        online_agents=[],
        state={},
        board={},
        manifest=[],
        agent_liveness={"harbour/api": {"proven": True}},
        wake_capabilities={"harbour/api": "waiter"},
        observed_from="east",
    )

    document = snapshot.to_dict()

    # A peer's document says so in its own advisory and peer blocks, not in this field.
    assert "observed_from" not in document
    assert "agent_liveness" not in document
    assert "wake_capabilities" not in document
    assert document["observed_peers"] == []
