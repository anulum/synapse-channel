# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — shared plan refusal and recovery over the wire
"""Check that rejected unkeyed task declarations leave no durable or public trace."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel.core.approval_load import ApprovalLoad
from synapse_channel.core.approval_load_policy import parse_approval_load_policy
from synapse_channel.core.approvals import APPROVAL_NOTE_KIND, format_approval_note
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.plan_spine import registration_digest


@pytest.mark.parametrize(
    ("version", "dependencies", "reason"),
    [
        (0, (), "Task 'A' version conflict: expected v0, board has v1."),
        (1, ("B",), "Task 'A' dependencies would form a cycle."),
    ],
    ids=["stale-version", "dependency-cycle"],
)
async def test_rejected_redeclaration_preserves_plan_across_restart(
    tmp_path: Path, version: int, dependencies: tuple[str, ...], reason: str
) -> None:
    """Only the writer sees the refusal and the original version remains usable."""
    path = tmp_path / "hub.db"
    with closing(EventStore(path)) as store:
        hub = SynapseHub(journal=store, anti_rollback_checkpoint=False)
        async with running_hub(hub) as (_, uri):
            writer = await connect_agent("WRITER", uri)
            watcher = await connect_agent("WATCH", uri)
            try:
                await writer.agent.post_task("A", "Compile")
                await writer.agent.post_task("B", "Package", depends_on=("A",))
                await watcher.recorder.wait_for(
                    lambda m: m.get("type") == "ledger_task_posted" and m["task"]["task_id"] == "B"
                )
                before = hub.blackboard.snapshot()
                events = store.read_all()
                start = len(watcher.recorder.messages)
                await writer.agent.post_task(
                    "A", "Rejected", depends_on=dependencies, expected_version=version
                )
                error = await writer.recorder.wait_for(lambda m: m.get("type") == "error")
                assert error["target"] == "WRITER"
                assert error["payload"] == reason
                assert hub.blackboard.snapshot() == before
                assert store.read_all() == events
                assert store.read_operations() == ()

                # Drain the ordered observer stream through a later message.
                await writer.agent.chat("after refusal", target="WATCH")
                await watcher.recorder.wait_for(lambda m: m.get("payload") == "after refusal")
                assert not any(
                    m.get("type") in {"ledger_task_posted", "ledger_task_updated", "error"}
                    for m in watcher.recorder.messages[start:]
                )
            finally:
                await close_agents(writer, watcher)

    with closing(EventStore(path)) as reopened:
        restarted = SynapseHub(journal=reopened, anti_rollback_checkpoint=False)
        async with running_hub(restarted) as (_, uri):
            retry = await connect_agent("WRITER", uri)
            try:
                await retry.agent.send_message("board_request")
                snapshot = await retry.recorder.wait_for(
                    lambda m: m.get("type") == "board_snapshot"
                )
                assert snapshot["board"] == before
                await retry.agent.post_task("A", "Compile again", expected_version=1)
                posted = await retry.recorder.wait_for(
                    lambda m: m.get("type") == "ledger_task_posted"
                )
                assert posted["task"]["version"] == 2
                assert posted["task"]["title"] == "Compile again"
                assert [
                    event.payload["title"]
                    for event in reopened.read_all()
                    if event.kind == EventKind.LEDGER_TASK
                ] == ["Compile", "Package", "Compile again"]
                assert reopened.read_operations() == ()
            finally:
                await close_agents(retry)


@pytest.mark.parametrize("bind_on_update", [False, True], ids=["declare", "update"])
async def test_registration_cannot_be_rebound_after_restart(
    tmp_path: Path, bind_on_update: bool
) -> None:
    """Persist a plan item once and reject both ways of replacing it after replay."""
    path = tmp_path / "plan.db"
    item = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    intake = {"project": "build", "step": 1}
    digest = registration_digest(intake)
    with closing(EventStore(path)) as store:
        hub = SynapseHub(journal=store, anti_rollback_checkpoint=False)
        async with running_hub(hub) as (_, uri):
            writer = await connect_agent("WRITER", uri)
            try:
                if bind_on_update:
                    await writer.agent.post_task("A", "Compile")
                    await writer.recorder.wait_for(lambda m: m.get("type") == "ledger_task_posted")
                    await writer.agent.send_message(
                        "ledger_task_update",
                        target="System",
                        task_id="A",
                        status="in_progress",
                        plan_item=item,
                        intake_doc=intake,
                    )
                    accepted = "ledger_task_updated"
                else:
                    await writer.agent.send_message(
                        "ledger_task",
                        target="System",
                        task_id="A",
                        title="Compile",
                        plan_item=item,
                        intake_doc=intake,
                    )
                    accepted = "ledger_task_posted"
                posted = await writer.recorder.wait_for(lambda m: m.get("type") == accepted)
                assert posted["task"]["plan_item"] == item
                assert posted["task"]["registration_sha256"] == digest
                assert "intake_doc" not in posted["task"]
                original = hub.blackboard.snapshot()
            finally:
                await close_agents(writer)

    with closing(EventStore(path)) as reopened:
        restarted = SynapseHub(journal=reopened, anti_rollback_checkpoint=False)
        async with running_hub(restarted) as (_, uri):
            editor = await connect_agent("EDITOR", uri)
            try:
                assert restarted.blackboard.snapshot() == original
                events = reopened.read_all()
                for verb in ("ledger_task", "ledger_task_update"):
                    editor.recorder.messages.clear()
                    await editor.agent.send_message(
                        verb,
                        target="System",
                        task_id="A",
                        title="Replacement",
                        status="done",
                        plan_item="01ARZ3NDEKTSV4RRFFQ69G5FAW",
                        intake_doc=intake,
                    )
                    error = await editor.recorder.wait_for(lambda m: m.get("type") == "error")
                    assert error["target"] == "EDITOR"
                    assert error["payload"] == "Task 'A' plan item is immutable."
                    assert restarted.blackboard.snapshot() == original
                    assert reopened.read_all() == events
                    assert reopened.read_operations() == ()
            finally:
                await close_agents(editor)


@pytest.mark.parametrize(
    ("failed_kind", "subject"),
    [
        (EventKind.APPROVAL_LOAD_POLICY, "Approval request"),
        (EventKind.LEDGER_PROGRESS, "Progress note"),
        (EventKind.APPROVAL_LOAD_ADMITTED, "Progress note"),
    ],
)
async def test_failed_approval_write_keeps_exactly_one_place_for_retry(
    tmp_path: Path, failed_kind: str, subject: str
) -> None:
    """Abort each real SQLite write and recount only the committed request on restart."""
    path = tmp_path / "approval.db"
    policy = parse_approval_load_policy(
        {
            "schema": "synapse-approval-load-policy.v1",
            "approvers": {
                "P/reviewer": {
                    "request_rate": 1,
                    "window_seconds": 3600,
                    "min_review_seconds": 0,
                    "max_batch": 1,
                }
            },
        }
    )
    failed, retry, extra = (
        format_approval_note(subject=name, state="requested", approver="P/reviewer")
        for name in ("lost", "kept", "extra")
    )
    with closing(EventStore(path)) as store:
        hub = SynapseHub(journal=store, approval_load=ApprovalLoad(policy))
        async with running_hub(hub) as (_, uri):
            writer = await connect_agent("P/requester", uri)
            try:
                before = hub.blackboard.snapshot()
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute(
                        "CREATE TRIGGER abort_write BEFORE INSERT ON events "
                        f"WHEN NEW.kind = '{failed_kind}' "
                        "BEGIN SELECT RAISE(ABORT, 'approval write refused'); END"
                    )
                await writer.agent.post_progress("T", failed, kind=APPROVAL_NOTE_KIND)
                error = await writer.recorder.wait_for(lambda m: m.get("type") == "error")
                assert error["target"] == "P/requester"
                assert error["payload"] == f"{subject} was not journalled; mutation rolled back."
                assert hub.blackboard.snapshot() == before
                assert not store.read_since(
                    0, kinds=(EventKind.LEDGER_PROGRESS, EventKind.APPROVAL_LOAD_ADMITTED)
                )
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute("DROP TRIGGER abort_write")
                await writer.agent.post_progress("T", retry, kind=APPROVAL_NOTE_KIND)
                accepted = await writer.recorder.wait_for(
                    lambda m: m.get("type") == "ledger_progress_posted"
                )
                assert accepted["note"]["text"] == retry
                assert len(store.read_since(0, kinds=(EventKind.APPROVAL_LOAD_POLICY,))) == 1
            finally:
                await close_agents(writer)

    with closing(EventStore(path)) as reopened:
        restarted = SynapseHub(journal=reopened, approval_load=ApprovalLoad(policy))
        async with running_hub(restarted) as (_, uri):
            requester = await connect_agent("P/requester", uri)
            try:
                await requester.agent.post_progress("T", extra, kind=APPROVAL_NOTE_KIND)
                refusal = await requester.recorder.wait_for(lambda m: m.get("type") == "error")
                assert "approval_rate_exceeded" in refusal["payload"]
                note, admission = reopened.read_since(
                    0, kinds=(EventKind.LEDGER_PROGRESS, EventKind.APPROVAL_LOAD_ADMITTED)
                )
                assert note.kind == EventKind.LEDGER_PROGRESS
                assert note.payload["text"] == retry
                assert admission.kind == EventKind.APPROVAL_LOAD_ADMITTED
                assert admission.seq == note.seq + 1
                assert admission.payload["subject"] == "kept"
                assert reopened.read_operations() == ()
            finally:
                await close_agents(requester)
