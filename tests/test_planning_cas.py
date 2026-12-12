# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for planning wire project scope and version CAS

from __future__ import annotations

from pathlib import Path

import pytest

from hub_e2e_helpers import AgentHandle, close_agents, connect_agent, running_hub
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore


async def test_declare_with_project_broadcasts_scope_and_version() -> None:
    async with running_hub() as (hub, uri):
        poster = await connect_agent("SYNAPSE-CHANNEL/P", uri)
        watcher = await connect_agent("WATCH", uri)
        try:
            await poster.agent.post_task("T1", "Parser", project="SYNAPSE-CHANNEL")
            posted = await watcher.recorder.wait_for(
                lambda m: m.get("type") == "ledger_task_posted"
            )
            assert posted["task"]["project"] == "SYNAPSE-CHANNEL"
            assert posted["task"]["version"] == 1
            assert hub.blackboard.tasks["T1"].project == "SYNAPSE-CHANNEL"
        finally:
            await close_agents(poster, watcher)


async def test_declare_without_new_fields_keeps_legacy_shape() -> None:
    async with running_hub() as (hub, uri):
        poster = await connect_agent("P", uri)
        try:
            await poster.agent.post_task("T1", "Parser")
            await poster.recorder.wait_for(lambda m: m.get("type") == "ledger_task_posted")
            task = hub.blackboard.tasks["T1"]
            assert task.project == ""
            assert task.version == 1
        finally:
            await close_agents(poster)


async def test_update_with_matching_expected_version_is_accepted() -> None:
    async with running_hub() as (hub, uri):
        poster = await connect_agent("PROJ/P", uri)
        try:
            await poster.agent.post_task("T1", "Parser", project="PROJ")
            await poster.recorder.wait_for(lambda m: m.get("type") == "ledger_task_posted")
            await poster.agent.update_ledger_task(
                "T1", suggested_owner="PROJ/kimi-3dcd", expected_version=1
            )
            updated = await poster.recorder.wait_for(
                lambda m: m.get("type") == "ledger_task_updated"
            )
            assert updated["task"]["suggested_owner"] == "PROJ/kimi-3dcd"
            assert updated["task"]["version"] == 2
        finally:
            await close_agents(poster)


async def test_update_with_stale_expected_version_fails_without_mutation() -> None:
    async with running_hub() as (hub, uri):
        poster = await connect_agent("P", uri)
        try:
            await poster.agent.post_task("T1", "Parser")
            await poster.recorder.wait_for(lambda m: m.get("type") == "ledger_task_posted")
            await poster.agent.update_ledger_task("T1", suggested_owner="X", expected_version=9)
            error = await poster.recorder.wait_for(lambda m: m.get("type") == "error")
            assert "version conflict" in error["payload"]
            task = hub.blackboard.tasks["T1"]
            assert task.suggested_owner == ""
            assert task.version == 1
        finally:
            await close_agents(poster)


async def test_update_with_mistyped_expected_version_fails_closed() -> None:
    async with running_hub() as (hub, uri):
        poster = await connect_agent("P", uri)
        try:
            await poster.agent.post_task("T1", "Parser")
            await poster.recorder.wait_for(lambda m: m.get("type") == "ledger_task_posted")
            await poster.agent.send_message(
                "ledger_task_update", task_id="T1", expected_version="1"
            )
            error = await poster.recorder.wait_for(lambda m: m.get("type") == "error")
            assert "expected_version" in error["payload"]
            assert "integer" in error["payload"]
            assert hub.blackboard.tasks["T1"].version == 1
        finally:
            await close_agents(poster)


async def test_declare_with_mistyped_expected_version_fails_closed() -> None:
    async with running_hub() as (hub, uri):
        poster = await connect_agent("P", uri)
        try:
            await poster.agent.send_message(
                "ledger_task", task_id="T1", title="Parser", expected_version="0"
            )
            error = await poster.recorder.wait_for(lambda m: m.get("type") == "error")
            assert "expected_version" in error["payload"]
            assert "integer" in error["payload"]
            assert "T1" not in hub.blackboard.tasks
        finally:
            await close_agents(poster)


async def test_update_with_boolean_expected_version_fails_closed() -> None:
    async with running_hub() as (hub, uri):
        poster = await connect_agent("P", uri)
        try:
            await poster.agent.post_task("T1", "Parser")
            await poster.recorder.wait_for(lambda m: m.get("type") == "ledger_task_posted")
            await poster.agent.send_message(
                "ledger_task_update", task_id="T1", expected_version=True
            )
            error = await poster.recorder.wait_for(lambda m: m.get("type") == "error")
            assert "integer" in error["payload"]
            assert hub.blackboard.tasks["T1"].version == 1
        finally:
            await close_agents(poster)


async def test_update_project_scope_is_broadcast() -> None:
    async with running_hub() as (hub, uri):
        poster = await connect_agent("SYNAPSE-CHANNEL/P", uri)
        watcher = await connect_agent("WATCH", uri)
        try:
            await poster.agent.post_task("T1", "Parser")
            await poster.recorder.wait_for(lambda m: m.get("type") == "ledger_task_posted")
            await poster.agent.update_ledger_task("T1", project="SYNAPSE-CHANNEL")
            updated = await watcher.recorder.wait_for(
                lambda m: m.get("type") == "ledger_task_updated"
            )
            assert updated["task"]["project"] == "SYNAPSE-CHANNEL"
            assert updated["task"]["version"] == 2
        finally:
            await close_agents(poster, watcher)


async def test_declare_project_conflict_is_reported_to_sender() -> None:
    async with running_hub() as (hub, uri):
        poster = await connect_agent("PROJ/P", uri)
        try:
            await poster.agent.post_task("T1", "Parser", project="PROJ")
            await poster.recorder.wait_for(lambda m: m.get("type") == "ledger_task_posted")
            await poster.agent.post_task("T1", "Parser", project="OTHER")
            error = await poster.recorder.wait_for(lambda m: m.get("type") == "error")
            assert "project conflict" in error["payload"]
            assert hub.blackboard.tasks["T1"].project == "PROJ"
            assert hub.blackboard.tasks["T1"].version == 1
        finally:
            await close_agents(poster)


async def test_declare_expected_version_zero_creates_only_once() -> None:
    async with running_hub() as (hub, uri):
        poster = await connect_agent("P", uri)
        try:
            await poster.agent.post_task("T1", "Parser", expected_version=0)
            posted = await poster.recorder.wait_for(lambda m: m.get("type") == "ledger_task_posted")
            assert posted["task"]["version"] == 1
            await poster.agent.post_task("T1", "Parser", expected_version=0)
            error = await poster.recorder.wait_for(lambda m: m.get("type") == "error")
            assert "version conflict" in error["payload"]
            assert hub.blackboard.tasks["T1"].version == 1
        finally:
            await close_agents(poster)


async def _start_build(planner: AgentHandle, project: str) -> None:
    """Send the same keyed edit on the first attempt and after restart."""
    await planner.agent.update_ledger_task(
        "T1",
        project=project,
        status="in_progress",
        suggested_owner="ALPHA/worker",
        expected_version=1,
        idem_key="start-build",
    )


async def _expect_plan(reader: AgentHandle, version: int, project: str, status: str) -> None:
    """Read a fresh board over the wire, including the version and assignment."""
    reader.recorder.messages.clear()
    await reader.agent.request_board()
    snapshot = await reader.recorder.wait_for(lambda m: m.get("type") == "board_snapshot")
    (task,) = snapshot["board"]["tasks"]
    assert task["task_id"] == "T1"
    assert (task["version"], task["project"], task["status"]) == (version, project, status)
    assert task["suggested_owner"] == "ALPHA/worker"


@pytest.mark.parametrize("blank", ["", "  "], ids=["empty", "whitespace"])
async def test_blank_project_update_and_first_scope_survive_restart(
    tmp_path: Path, blank: str
) -> None:
    """A blank project permits an edit only while the task has no project."""
    path = tmp_path / "board.db"
    with EventStore(path) as store:
        async with running_hub(SynapseHub(journal=store)) as (_, uri):
            planner = await connect_agent("ALPHA/planner", uri)
            try:
                await planner.agent.post_task("T1", "Build", expected_version=0)
                await planner.recorder.wait_for(lambda m: m.get("type") == "ledger_task_posted")
                await _start_build(planner, blank)
                started = await planner.recorder.wait_for(
                    lambda m: m.get("type") == "ledger_task_updated"
                )
                assert started["task"]["project"] == ""
                await _expect_plan(planner, 2, "", "in_progress")
            finally:
                await close_agents(planner)

    with EventStore(path) as store:
        async with running_hub(SynapseHub(journal=store)) as (_, uri):
            planner = await connect_agent("ALPHA/planner", uri)
            try:
                await _expect_plan(planner, 2, "", "in_progress")
                await _start_build(planner, blank)
                retry = await planner.recorder.wait_for(
                    lambda m: m.get("type") in {"error", "ledger_task_updated"}
                )
                assert retry["type"] == "ledger_task_updated"
                assert retry["task"] == started["task"]
                await _expect_plan(planner, 2, "", "in_progress")
                await planner.agent.update_ledger_task("T1", project="ALPHA", expected_version=2)
                await _expect_plan(planner, 3, "ALPHA", "in_progress")
                await planner.agent.update_ledger_task(
                    "T1", project=blank, status="cancelled", suggested_owner="", expected_version=3
                )
                error = await planner.recorder.wait_for(lambda m: m.get("type") == "error")
                assert "cannot clear scope" in error["payload"]
                await _expect_plan(planner, 3, "ALPHA", "in_progress")
                await planner.agent.update_ledger_task("T1", status="done", expected_version=3)
                await _expect_plan(planner, 4, "ALPHA", "done")
            finally:
                await close_agents(planner)

    with EventStore(path) as store:
        rows = store.read_since(0, kinds=[EventKind.LEDGER_TASK])
        assert [(row.payload["version"], row.payload["project"]) for row in rows] == [
            (1, ""),
            (2, ""),
            (3, "ALPHA"),
            (4, "ALPHA"),
        ]
        async with running_hub(SynapseHub(journal=store)) as (_, uri):
            reader = await connect_agent("ALPHA/reader", uri)
            try:
                await _expect_plan(reader, 4, "ALPHA", "done")
            finally:
                await close_agents(reader)
