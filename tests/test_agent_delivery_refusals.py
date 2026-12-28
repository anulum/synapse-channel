# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — client-side delivery refusals against real hubs
"""Refuse delivery verbs locally when the hub or the requested stage cannot carry them."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import running_hub
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.delivery_modes import DeliveryRefusal
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType, build_envelope


@pytest.fixture(autouse=True)
def _private_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep every default data path of a real hub inside the test's directory."""
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


@asynccontextmanager
async def _connected(journal: Path, hub_id: str) -> AsyncIterator[SynapseAgent]:
    """Connect one agent to a real journalled hub and unwind both on exit."""
    async with running_hub(SynapseHub(journal=EventStore(journal), hub_id=hub_id)) as (_hub, uri):
        agent = SynapseAgent("P/sender", uri=uri, machine_identity=False)
        task = asyncio.create_task(agent.connect())
        try:
            assert await agent.wait_until_ready(HANG_GUARD_SECONDS)
            yield agent
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.real_hub
async def test_hub_without_a_stable_identity_cannot_carry_delivery(tmp_path: Path) -> None:
    """A hub that announces no stable id refuses every delivery verb before any send."""
    async with _connected(tmp_path / "hub.db", "unknown") as agent:
        assert agent.hub_id == "unknown"
        assert agent.hub_protocol_version is not None
        with pytest.raises(DeliveryRefusal, match="^hub has no stable identity$") as status:
            await agent.request_delivery_status("a" * 64)
        assert status.value.code == "unsupported_profile"
        with pytest.raises(DeliveryRefusal, match="^hub has no stable identity$") as stage:
            await agent.report_delivery_stage(
                "a" * 64,
                request_id="request-1",
                task_id="task-1",
                mutation_id="mutation-1",
                stage="completed",
                evidence={"executor_ref": "local", "outcome_code": "success"},
            )
        assert stage.value.code == "unsupported_profile"


@pytest.mark.real_hub
async def test_recipient_cannot_report_a_hub_owned_stage(tmp_path: Path) -> None:
    """queued and expired belong to the hub; a recipient report of them is refused locally."""
    async with _connected(tmp_path / "hub.db", "hub-1") as agent:
        await agent.request_delivery_status("a" * 64)
        for stage in ("queued", "expired"):
            with pytest.raises(DeliveryRefusal, match="^unsupported recipient stage$") as caught:
                await agent.report_delivery_stage(
                    "a" * 64,
                    request_id="request-1",
                    task_id="task-1",
                    mutation_id=f"mutation-{stage}",
                    stage=stage,
                    evidence={},
                )
            assert caught.value.code == "invalid_shape"


@asynccontextmanager
async def _busy_listener(tmp_path: Path) -> AsyncIterator[SynapseAgent]:
    """Keep a real listener inside a callback so socket cleanup cannot race the test."""
    reading = asyncio.Event()
    release = asyncio.Event()

    async def hold_roster(frame: dict[str, Any]) -> None:
        """Keep the listener busy until the transport has finished closing."""
        if frame["type"] == MessageType.WHO_SNAPSHOT:
            reading.set()
            await release.wait()

    async with _connected(tmp_path / "hub.db", "hub-1") as agent:
        agent.callback = hold_roster
        try:
            await agent.request_who()
            await asyncio.wait_for(reading.wait(), HANG_GUARD_SECONDS)
            yield agent
        finally:
            release.set()


@pytest.mark.real_hub
async def test_delivery_refuses_a_closed_socket_before_listener_cleanup(tmp_path: Path) -> None:
    """A pending roster callback can keep the closed socket attached to a ready client."""
    async with _busy_listener(tmp_path) as agent:
        socket = agent.connection
        assert socket is not None
        await socket.close()
        assert agent.connection is socket and agent.ready_event.is_set()
        with pytest.raises(ConnectionError, match="delivery connection closed before send"):
            await agent.cancel_delivery("a" * 64, mutation_id="cancel-1")


@pytest.mark.real_hub
async def test_delivery_reports_detachment_during_a_serialized_send(tmp_path: Path) -> None:
    """A completed write to the previous socket cannot confirm the current attempt."""
    fragment_sent = asyncio.Event()
    finish = asyncio.Event()
    requesting = asyncio.Event()

    async with _busy_listener(tmp_path) as agent:
        socket = agent.connection
        assert socket is not None

        async def fragments() -> AsyncIterator[str]:
            """Hold a real WebSocket message open to serialize the following write."""
            frame = json.dumps(build_envelope(agent.name, MessageType.WHO_REQUEST, target="System"))
            yield frame[:1]
            fragment_sent.set()
            await finish.wait()
            yield frame[1:]

        async def request_status() -> None:
            """Signal entry before the status query waits behind the first message."""
            requesting.set()
            with pytest.raises(ConnectionError, match="delivery connection changed during send"):
                await agent.request_delivery_status("a" * 64)

        async with asyncio.timeout(HANG_GUARD_SECONDS), asyncio.TaskGroup() as group:
            group.create_task(socket.send(fragments()))
            await fragment_sent.wait()
            query = group.create_task(request_status())
            await requesting.wait()
            assert not query.done()
            agent.transport.close_listener()
            finish.set()
            await query
