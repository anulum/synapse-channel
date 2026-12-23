# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the Model Context Protocol bridge

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from hub_e2e_helpers import close_agents, running_hub
from mcp_server_helpers import seed_claim, seed_task, start_bridge, start_manifest_agent
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.mcp.reply_exchange import NoHubReplyError
from synapse_channel.mcp.server import SynapseHubBridge


def _seed_observation_store(path: Path) -> None:
    """Write one successful observed capability signal."""
    store = EventStore(path)
    store.append(
        EventKind.LEDGER_TASK,
        {
            "task_id": "DONE",
            "title": "Chat routing task",
            "description": "Fast chat dispatch.",
            "depends_on": [],
            "status": "done",
            "suggested_owner": "",
            "created_by": "planner",
            "created_at": 1.0,
            "updated_at": 2.0,
        },
        ts=1.0,
        durable=True,
    )
    store.append(
        EventKind.LEDGER_PROGRESS,
        {
            "task_id": "DONE",
            "author": "FAST",
            "kind": "assessment",
            "text": "release receipt: evidence=pytest -q; epistemic_status=supported",
            "posted_at": 3.0,
        },
        ts=3.0,
    )
    store.close()


async def test_board_returns_json() -> None:
    async with running_hub() as (_, uri):
        await seed_task(uri, "T1", "Build")
        handle = await start_bridge(uri)
        try:
            out = await handle.bridge.board()
        finally:
            await handle.close()
    board = json.loads(out)
    assert board["tasks"][0]["task_id"] == "T1"
    assert board["ready"] == ["T1"]


async def test_board_timeout() -> None:
    bridge = SynapseHubBridge(request_timeout=0.05)
    with pytest.raises(NoHubReplyError, match="did not return the board"):
        await bridge.board()


async def test_state_returns_json() -> None:
    async with running_hub() as (_, uri):
        await seed_claim(uri, "OWNER", "T1", paths=["src/a.py"])
        handle = await start_bridge(uri)
        try:
            out = await handle.bridge.state()
        finally:
            await handle.close()
    snapshot = json.loads(out)
    assert snapshot["active_claims"][0]["task_id"] == "T1"
    assert snapshot["active_claims"][0]["owner"] == "OWNER"


async def test_state_timeout() -> None:
    bridge = SynapseHubBridge(request_timeout=0.05)
    with pytest.raises(NoHubReplyError, match="did not return its state"):
        await bridge.state()


async def test_who_returns_the_roster_with_mailbox_counts() -> None:
    async with running_hub() as (_, uri):
        handle = await start_bridge(uri)
        try:
            out = await handle.bridge.snapshot_queries.who()
        finally:
            await handle.close()
    roster = json.loads(out)
    assert roster["type"] == "who_snapshot"
    assert isinstance(roster["online_agents"], list)
    assert "mailbox_pending" in roster


async def test_who_timeout() -> None:
    bridge = SynapseHubBridge(request_timeout=0.05)
    with pytest.raises(NoHubReplyError, match="the hub did not return its roster"):
        await bridge.snapshot_queries.who()


async def test_manifest_returns_json() -> None:
    async with running_hub() as (_, uri):
        advertiser = await start_manifest_agent(uri)
        handle = await start_bridge(uri)
        try:
            out = await handle.bridge.manifest()
        finally:
            await handle.close()
            await close_agents(advertiser)
    manifest = json.loads(out)
    assert manifest[0]["agent"] == "FAST"
    assert manifest[0]["task_classes"] == ["chat"]


async def test_directory_returns_json() -> None:
    async with running_hub() as (_, uri):
        advertiser = await start_manifest_agent(uri)
        handle = await start_bridge(uri)
        try:
            out = await handle.bridge.directory()
        finally:
            await handle.close()
            await close_agents(advertiser)
    directory = json.loads(out)
    assert directory["entries"][0]["id"] == "agent:FAST"
    assert directory["entries"][0]["task_classes"] == ["chat"]
    assert directory["entries"][0]["trust"] == "discovery-only"


async def test_route_task_returns_json() -> None:
    async with running_hub() as (_, uri):
        await seed_task(uri, "T1", "Chat routing task")
        advertiser = await start_manifest_agent(uri)
        handle = await start_bridge(uri)
        try:
            out = await handle.bridge.route_task("T1")
        finally:
            await handle.close()
            await close_agents(advertiser)
    recommendation = json.loads(out)
    assert recommendation["task_id"] == "T1"
    assert recommendation["candidates"][0]["agent"] == "FAST"
    assert recommendation["candidates"][0]["reasons"][0] == "task_class:chat"


async def test_resource_bids_returns_json() -> None:
    async with running_hub() as (_, uri):
        await seed_task(uri, "T1", "Chat routing task")
        advertiser = await start_manifest_agent(uri)
        await advertiser.agent.send_message("resource", kind="llm", name="chat-model", capacity=2)
        await advertiser.recorder.wait_for(
            lambda message: (
                message.get("type") == "resource_offered" and message.get("agent") == "FAST"
            )
        )
        handle = await start_bridge(uri)
        try:
            out = await handle.bridge.resource_bids("T1", resource_kind="llm")
        finally:
            await handle.close()
            await close_agents(advertiser)
    report = json.loads(out)
    assert report["task_id"] == "T1"
    assert report["candidates"][0]["resource_id"] == "resource:FAST:llm:chat-model"
    assert report["candidates"][0]["reasons"][0] == "resource_kind:llm"


async def test_route_task_returns_observed_evidence_json(tmp_path: Path) -> None:
    db = tmp_path / "events.db"
    _seed_observation_store(db)
    async with running_hub() as (_, uri):
        await seed_task(uri, "T1", "Chat routing task")
        advertiser = await start_manifest_agent(uri)
        handle = await start_bridge(uri)
        try:
            out = await handle.bridge.route_task("T1", event_store=str(db))
        finally:
            await handle.close()
            await close_agents(advertiser)
    recommendation = json.loads(out)
    assert "observed:chat" in recommendation["candidates"][0]["reasons"]
    assert recommendation["candidates"][0]["observed_evidence"] == [
        {"seq": 2, "task_id": "DONE", "tokens": ["chat", "routing", "task"]}
    ]


async def test_manifest_timeout() -> None:
    bridge = SynapseHubBridge(request_timeout=0.05)
    with pytest.raises(NoHubReplyError, match="did not return the manifest"):
        await bridge.manifest()


async def test_directory_timeout() -> None:
    bridge = SynapseHubBridge(request_timeout=0.05)
    with pytest.raises(NoHubReplyError, match="did not return the capability directory"):
        await bridge.directory()


async def test_route_task_timeout() -> None:
    bridge = SynapseHubBridge(request_timeout=0.05)
    with pytest.raises(NoHubReplyError, match="did not return semantic routing snapshots"):
        await bridge.route_task("T1")


async def test_resource_bids_timeout() -> None:
    bridge = SynapseHubBridge(request_timeout=0.05)
    with pytest.raises(NoHubReplyError, match="did not return resource bidding snapshots"):
        await bridge.resource_bids("T1")


# --- second-reply and local-input failure branches ----------------------------


_TASK_SNAPSHOTS = [
    MessageType.BOARD_SNAPSHOT,
    MessageType.MANIFEST_SNAPSHOT,
    MessageType.STATE_SNAPSHOT,
]


class _SnapshotHub(SynapseHub):
    """Serve normal snapshot requests and optionally withhold one reply kind."""

    def __init__(self, missing: str | None) -> None:
        """Track the request sequence independently from delivery of its replies."""
        super().__init__(hub_id="snapshots")
        self.missing = missing
        self.snapshots: list[str] = []

    async def send_json(self, websocket: Any, data: dict[str, Any]) -> None:
        """Record completed snapshot responses before applying the test's omission."""
        kind = data["type"]
        if kind in _TASK_SNAPSHOTS:
            self.snapshots.append(kind)
            if kind == self.missing:
                return
        await super().send_json(websocket, data)


@asynccontextmanager
async def _query_bridge(
    *, missing: str | None = None, with_task: bool = False
) -> AsyncIterator[tuple[SynapseHubBridge, list[str]]]:
    """Connect the real bridge, optionally posting T1 through a second SDK client."""
    hub = _SnapshotHub(missing)
    async with running_hub(hub) as (_, uri):
        if with_task:
            await seed_task(uri, "T1", "Build")
        handle = await start_bridge(uri, request_timeout=0.25)
        try:
            hub.snapshots.clear()
            yield handle.bridge, hub.snapshots
        finally:
            await handle.close()


async def test_directory_reports_a_state_reply_that_never_arrives() -> None:
    """The directory times out on state after the manifest was delivered."""
    async with _query_bridge(missing=MessageType.STATE_SNAPSHOT) as (bridge, snapshots):
        with pytest.raises(NoHubReplyError, match="did not return the capability directory"):
            await bridge.directory()
        assert snapshots == _TASK_SNAPSHOTS[1:]


async def test_agent_resource_reports_a_state_reply_that_never_arrives() -> None:
    """Agent resources wait for state after receiving the live manifest."""
    async with _query_bridge(missing=MessageType.STATE_SNAPSHOT) as (bridge, snapshots):
        with pytest.raises(NoHubReplyError, match="did not return MCP agent resource snapshots"):
            await bridge.agent_resource("A")
        assert snapshots == _TASK_SNAPSHOTS[1:]


async def test_route_task_reports_each_missing_later_reply() -> None:
    """Routing stops at the first missing snapshot after a real task is posted."""
    for expected in (_TASK_SNAPSHOTS[:2], _TASK_SNAPSHOTS):
        async with _query_bridge(missing=expected[-1], with_task=True) as (bridge, snapshots):
            with pytest.raises(NoHubReplyError, match="did not return semantic routing snapshots"):
                await bridge.route_task("T1")
            assert snapshots == expected


async def test_route_task_reports_a_task_absent_from_the_board() -> None:
    """An empty live board produces the public missing-task result."""
    async with _query_bridge() as (bridge, snapshots):
        assert "task 'T9' is not on the board" in await bridge.route_task("T9")
        assert snapshots == _TASK_SNAPSHOTS


async def test_route_task_reports_a_bad_observation_store(tmp_path: Path) -> None:
    """Routing a live task exposes the local observation-store error."""
    async with _query_bridge(with_task=True) as (bridge, snapshots):
        out = await bridge.route_task("T1", event_store=str(tmp_path / "absent.db"))
        assert "missing event store" in out
        assert snapshots == _TASK_SNAPSHOTS


async def test_resource_bids_reports_each_missing_later_reply() -> None:
    """Bidding stops at a missing manifest or state after the board is delivered."""
    for expected in (_TASK_SNAPSHOTS[:2], _TASK_SNAPSHOTS):
        async with _query_bridge(missing=expected[-1], with_task=True) as (bridge, snapshots):
            with pytest.raises(NoHubReplyError, match="did not return resource bidding snapshots"):
                await bridge.resource_bids("T1")
            assert snapshots == expected


async def test_resource_bids_reports_a_task_absent_from_the_board() -> None:
    """The public bidding query reports a missing task after reading the live board."""
    async with _query_bridge() as (bridge, snapshots):
        assert "task 'T9' is not on the board" in await bridge.resource_bids("T9")
        assert snapshots == _TASK_SNAPSHOTS


async def test_memory_recall_reports_a_missing_store(tmp_path: Path) -> None:
    bridge = SynapseHubBridge(request_timeout=0.05)
    out = await bridge.memory_recall(str(tmp_path / "absent.db"), "query")
    assert "missing event store" in out
