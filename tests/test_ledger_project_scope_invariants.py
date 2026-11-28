# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — witnesses for task project-scope immutability and namespace agreement
"""Verify that task project scope is set once, agrees with namespace, and readers fail closed."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel.core.acl import BOARD, AclPolicy, AclRule
from synapse_channel.core.approvals import (
    APPROVAL_NOTE_KIND,
    format_approval_note,
    run_approval_report,
)
from synapse_channel.core.compute_credit import approval_subject, suggest_compute_work
from synapse_channel.core.entitlement_store import append_event, read_events
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind, record_ledger_task
from synapse_channel.core.journal_replay import replay
from synapse_channel.core.ledger import Blackboard, LedgerTask
from synapse_channel.core.notification_events import (
    NOTIFICATION_FIELD,
    notification_metadata,
    task_notification,
)
from synapse_channel.core.pending_index import scoped_owner, task_scope_agrees
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.ready_dispatch import plan_dispatches

AS_OF = datetime(2026, 9, 23, 12, tzinfo=UTC)


def _alpha_board_policy() -> AclPolicy:
    return AclPolicy(
        rules=[
            AclRule(
                permission=BOARD,
                target_kind="board",
                target_pattern="ALPHA/*",
                namespace="ALPHA",
                reason="ALPHA seats may write ALPHA board tasks only",
            ),
        ]
    )


def _seed_beta_compute_ledger(path: Path) -> None:
    def _ev(kind: str, event_id: str, **fields: object) -> dict[str, object]:
        return {
            "event_id": event_id,
            "kind": kind,
            "recorded_at": "2026-09-23T10:00:00Z",
            "source": "operator:owner",
            "confidence": "operator",
            **fields,
        }

    for event in (
        _ev("account", "a1", account_id="a", label="GPU", status="active"),
        _ev(
            "pool",
            "p1",
            pool_id="p",
            account_id="a",
            unit="gpu_seconds",
            resource_kind="gpu_time",
            capabilities=["cuda"],
            data_classes=["internal"],
            eligible_projects=["BETA"],
            idle_cost={"amount_per_hour": "0.4", "currency": "USD"},
        ),
        _ev(
            "window",
            "w1",
            window_id="w",
            pool_id="p",
            starts_at="2026-09-22T00:00:00Z",
            ends_at="2026-09-24T00:00:00Z",
            grant="100",
            unit="gpu_seconds",
            price_revision="r1",
        ),
        _ev(
            "balance",
            "b1",
            window_id="w",
            window_event_id="w1",
            source_event_id="balance-1",
            remaining="80",
            observed_at="2026-09-23T11:00:00Z",
        ),
        _ev(
            "usage",
            "u1",
            window_id="w",
            window_event_id="w1",
            source_event_id="job-1",
            amount="10",
            observed_at="2026-09-23T11:30:00Z",
        ),
    ):
        assert append_event(path, event)


def _compute_candidate(task_id: str, project: str) -> dict[str, object]:
    return {
        "task_id": task_id,
        "project": project,
        "resource_kind": "gpu_time",
        "capability": "cuda",
        "data_class": "internal",
        "unit": "gpu_seconds",
        "required_amount": "30",
        "estimated_total_cost": "2",
        "max_total_cost": "3",
        "cost_currency": "USD",
        "price_revision": "r1",
        "priority": 1,
        "board_version": 1,
        "authorisation_expires_at": "2026-09-24T00:00:00Z",
    }


def _approve_candidate(store_path: Path, candidate: dict[str, object]) -> None:
    subject = approval_subject(candidate)
    store = EventStore(store_path)
    try:
        for index, (state, actor) in enumerate(
            (("requested", "BETA/worker"), ("approved", "CEO/claude"))
        ):
            store.append(
                EventKind.LEDGER_PROGRESS,
                {
                    "author": actor,
                    "kind": APPROVAL_NOTE_KIND,
                    "task_id": subject,
                    "text": format_approval_note(subject=subject, state=state),
                },
                ts=AS_OF.timestamp() - 20 + index * 10,
                durable=True,
            )
    finally:
        store.close()


async def test_acl_holder_cannot_rescope_alpha_task_to_beta_or_wake_beta_seat() -> None:
    """An ALPHA/* board holder must never re-scope ALPHA/task1 to BETA or wake BETA/victim."""
    hub = SynapseHub(require_acl=True, acl_policy=_alpha_board_policy())
    async with running_hub(hub) as (_hub, uri):
        attacker = await connect_agent("ALPHA/actor", uri)
        watcher = await connect_agent("BETA/victim", uri)
        try:
            await attacker.agent.post_task("ALPHA/task1", "Alpha work", project="ALPHA")
            await attacker.recorder.wait_for(lambda m: m.get("type") == "ledger_task_posted")

            await attacker.agent.update_ledger_task(
                "ALPHA/task1",
                project="BETA",
                suggested_owner="BETA/victim",
            )
            reply = await attacker.recorder.wait_for(
                lambda m: m.get("type") in {"error", "ledger_task_updated"}
            )
            assert reply["type"] == "error"
            assert "project conflict" in reply["payload"]

            task = hub.blackboard.tasks["ALPHA/task1"]
            assert task.project == "ALPHA"
            assert task.suggested_owner == ""
            assert task.version == 1

            updates = [
                msg
                for msg in watcher.recorder.messages
                if msg.get("type") == "ledger_task_updated"
                or (
                    isinstance(msg.get(NOTIFICATION_FIELD), dict)
                    and msg[NOTIFICATION_FIELD].get("recipient") == "BETA/victim"
                )
            ]
            assert updates == []
        finally:
            await close_agents(attacker, watcher)


async def test_declare_and_update_refuse_namespace_mismatch_and_clear() -> None:
    """Declare-time mismatch, clearing a non-empty scope, and invalid bare scoping are refused."""
    hub = SynapseHub()
    async with running_hub(hub) as (_hub, uri):
        alpha = await connect_agent("ALPHA/planner", uri)
        bare = await connect_agent("BARE", uri)
        try:
            # Declare-time namespaced mismatch: ALPHA/x with project=BETA.
            await alpha.agent.post_task("ALPHA/x", "Cross-project", project="BETA")
            err = await alpha.recorder.wait_for(
                lambda m: m.get("type") in {"error", "ledger_task_posted"}
            )
            assert err["type"] == "error"
            assert "project conflict" in err["payload"]
            assert "ALPHA/x" not in hub.blackboard.tasks

            # Declare-time namespaced mismatch via default_project.
            alpha.recorder.messages.clear()
            await alpha.agent.post_task("BETA/y", "Cross-default", default_project="ALPHA")
            err2 = await alpha.recorder.wait_for(
                lambda m: m.get("type") in {"error", "ledger_task_posted"}
            )
            assert err2["type"] == "error"
            assert "project conflict" in err2["payload"]
            assert "BETA/y" not in hub.blackboard.tasks

            # Bare caller cannot scope a bare task explicitly or via default_project.
            await bare.agent.post_task("T-BARE", "Unscoped", project="BETA")
            err3 = await bare.recorder.wait_for(
                lambda m: m.get("type") in {"error", "ledger_task_posted"}
            )
            assert err3["type"] == "error"
            assert "project conflict" in err3["payload"]
            assert "T-BARE" not in hub.blackboard.tasks

            bare.recorder.messages.clear()
            await bare.agent.post_task("T-BARE", "Unscoped", default_project="BETA")
            err4 = await bare.recorder.wait_for(
                lambda m: m.get("type") in {"error", "ledger_task_posted"}
            )
            assert err4["type"] == "error"
            assert "project conflict" in err4["payload"]
            assert "T-BARE" not in hub.blackboard.tasks

            # Bare caller CAN declare an unscoped bare task, then cannot scope it via update.
            bare.recorder.messages.clear()
            await bare.agent.post_task("T-BARE", "Unscoped")
            await bare.recorder.wait_for(lambda m: m.get("type") == "ledger_task_posted")
            assert hub.blackboard.tasks["T-BARE"].project == ""

            bare.recorder.messages.clear()
            await bare.agent.update_ledger_task("T-BARE", project="BETA")
            err5 = await bare.recorder.wait_for(
                lambda m: m.get("type") in {"error", "ledger_task_updated"}
            )
            assert err5["type"] == "error"
            assert "project conflict" in err5["payload"]
            assert hub.blackboard.tasks["T-BARE"].project == ""
            assert hub.blackboard.tasks["T-BARE"].version == 1

            # Namespaced caller cannot scope a bare task to another project.
            alpha.recorder.messages.clear()
            await alpha.agent.post_task("T-FOREIGN", "Other", project="BETA")
            err6 = await alpha.recorder.wait_for(
                lambda m: m.get("type") in {"error", "ledger_task_posted"}
            )
            assert err6["type"] == "error"
            assert "project conflict" in err6["payload"]
            assert "T-FOREIGN" not in hub.blackboard.tasks

            # Namespaced caller CAN scope a bare task to its own project, then cannot clear it.
            alpha.recorder.messages.clear()
            await alpha.agent.post_task("T-OWN", "Own", project="ALPHA")
            await alpha.recorder.wait_for(lambda m: m.get("type") == "ledger_task_posted")
            assert hub.blackboard.tasks["T-OWN"].project == "ALPHA"

            alpha.recorder.messages.clear()
            await alpha.agent.update_ledger_task("T-OWN", project="")
            err7 = await alpha.recorder.wait_for(
                lambda m: m.get("type") in {"error", "ledger_task_updated"}
            )
            assert err7["type"] == "error"
            assert "project conflict" in err7["payload"]
            assert hub.blackboard.tasks["T-OWN"].project == "ALPHA"
            assert hub.blackboard.tasks["T-OWN"].version == 1
        finally:
            await close_agents(alpha, bare)


def test_update_task_refuses_changing_clearing_or_mismatched_first_scope() -> None:
    """Pure Blackboard.update_task enforces set-once and namespace/caller agreement."""
    board = Blackboard()
    ok, _ = board.post_task(
        task_id="ALPHA/t1", title="One", author="ALPHA/planner", project="ALPHA", now=1.0
    )
    assert ok

    ok_change, msg_change = board.update_task(
        "ALPHA/t1", project="BETA", author="ALPHA/planner", now=2.0
    )
    assert not ok_change and "project conflict" in msg_change
    assert board.tasks["ALPHA/t1"].project == "ALPHA"
    assert board.tasks["ALPHA/t1"].version == 1

    ok_clear, msg_clear = board.update_task("ALPHA/t1", project="", author="ALPHA/planner", now=2.0)
    assert not ok_clear and "project conflict" in msg_clear
    assert board.tasks["ALPHA/t1"].project == "ALPHA"
    assert board.tasks["ALPHA/t1"].version == 1

    # Unscoped namespaced task can only be scoped to its own prefix via update_task.
    ok_unscoped, _ = board.post_task(task_id="ALPHA/t2", title="Two", author="ALPHA/planner")
    assert ok_unscoped
    ok_wrong, msg_wrong = board.update_task("ALPHA/t2", project="BETA", author="ALPHA/planner")
    assert not ok_wrong and "project conflict" in msg_wrong
    assert board.tasks["ALPHA/t2"].project == ""
    assert board.tasks["ALPHA/t2"].version == 1

    ok_right, _ = board.update_task("ALPHA/t2", project="ALPHA", author="ALPHA/planner")
    assert ok_right
    assert board.tasks["ALPHA/t2"].project == "ALPHA"
    assert board.tasks["ALPHA/t2"].version == 2

    # Unscoped namespaced task refuses mismatched scope on re-declare (post_task).
    ok_redec_seed, _ = board.post_task(task_id="ALPHA/t3", title="Three", author="ALPHA/planner")
    assert ok_redec_seed
    ok_redec_bad, msg_redec_bad = board.post_task(
        task_id="ALPHA/t3", title="Three", author="ALPHA/planner", project="BETA"
    )
    assert not ok_redec_bad and "project conflict" in msg_redec_bad
    assert board.tasks["ALPHA/t3"].project == ""
    assert board.tasks["ALPHA/t3"].version == 1

    # Degenerate authors (" ALPHA/planner", "ALPHA/") cannot scope a bare task.
    for bad_author in (" ALPHA/planner", "ALPHA/"):
        ok_bad, msg_bad = board.post_task(
            task_id="T-DEGEN", title="Degen", author=bad_author, project="ALPHA"
        )
        assert not ok_bad and "project conflict" in msg_bad
        assert "T-DEGEN" not in board.tasks

    # Empty project always fails task_scope_agrees.
    assert not task_scope_agrees("ALPHA/t1", "")
    assert not task_scope_agrees("T-BARE", "")


def test_historical_mismatched_record_replays_and_readers_fail_closed(tmp_path: Path) -> None:
    """Replay accepts historical mismatched records; all three readers give no BETA effect."""
    hub_db = tmp_path / "hub.db"
    store = EventStore(hub_db)
    historical = LedgerTask(
        task_id="ALPHA/task1",
        title="Historical mismatch",
        created_at=AS_OF.timestamp() - 3600,
        updated_at=AS_OF.timestamp() - 3600,
        status="open",
        suggested_owner="BETA/victim",
        project="BETA",
        version=1,
        created_by="ALPHA/planner",
    )
    valid_beta = LedgerTask(
        task_id="BETA/task2",
        title="Valid Beta",
        created_at=AS_OF.timestamp() - 3600,
        updated_at=AS_OF.timestamp() - 3600,
        status="open",
        suggested_owner="",
        project="BETA",
        version=1,
        created_by="BETA/planner",
    )
    record_ledger_task(store, historical)
    record_ledger_task(store, valid_beta)
    replayed = replay(store, now=AS_OF.timestamp())
    store.close()

    # Replay never refuses the historical record.
    assert "ALPHA/task1" in replayed.blackboard.tasks
    assert replayed.blackboard.tasks["ALPHA/task1"].project == "BETA"

    # Reader 1: scoped_owner + notification_events + pending_assignments fail closed.
    assert not scoped_owner("ALPHA/task1", "BETA/victim", "BETA")
    assert (
        notification_metadata(
            "tasks",
            "ALPHA/planner",
            "BETA/victim",
            historical.as_dict(),
        )
        is None
    )
    assert task_notification(historical.as_dict(), "ALPHA/planner", "") is None
    assert "ALPHA/task1" not in replayed.blackboard.pending_assignments.entries

    # Reader 2: ready_dispatch refuses ALPHA/task1 for BETA workers and dispatches BETA/task2.
    plan = plan_dispatches(
        tasks=[
            {**historical.as_dict(), "suggested_owner": ""},
            valid_beta.as_dict(),
        ],
        ready_ids=frozenset({"ALPHA/task1", "BETA/task2"}),
        claims=[],
        cards=[{"agent": "BETA/worker", "task_classes": [], "skills": [], "advertised_at": 100.0}],
        online=frozenset({"BETA/worker-rx"}),
        wake_capabilities={"BETA/worker-rx": "pane_bridge"},
        project="BETA",
        now=AS_OF.timestamp(),
        capacity=2,
    )
    assert [assignment.task_id for assignment in plan.assignments] == ["BETA/task2"]
    assert "ALPHA/task1" in plan.skipped

    # Reader 3: compute_credit excludes historical mismatched ALPHA/task1, keeps valid BETA/task2.
    entitlement_db = tmp_path / "entitlements.db"
    _seed_beta_compute_ledger(entitlement_db)
    bad_candidate = _compute_candidate("ALPHA/task1", "BETA")
    good_candidate = _compute_candidate("BETA/task2", "BETA")
    _approve_candidate(hub_db, bad_candidate)
    _approve_candidate(hub_db, good_candidate)

    report = suggest_compute_work(
        read_events(entitlement_db),
        [bad_candidate, good_candidate],
        run_approval_report(hub_db),
        replayed.blackboard,
        reviewer="CEO/claude",
        as_of=AS_OF,
    )
    assert [item["task_id"] for item in report["suggestions"]] == ["BETA/task2"]
    assert report["excluded"] == [
        {"task_id": "ALPHA/task1", "reason": "no_matching_ready_board_task"}
    ]
