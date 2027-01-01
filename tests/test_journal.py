# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for durable event recording and replay

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any, TypedDict, Unpack

import pytest

from invalid_arguments import invalid_arguments
from synapse_channel.core.journal import (
    MEMORY_KINDS,
    EventKind,
    UnsupportedProtectedWriteHistoryError,
    record_chat,
    record_checkpoint,
    record_claim,
    record_finding,
    record_handoff,
    record_idempotency,
    record_identity_pin_reclaim,
    record_ledger_progress,
    record_ledger_task,
    record_multihub_equivocation,
    record_multihub_equivocation_recovery,
    record_operator_relay,
    record_release,
    record_resource,
    record_task_update,
)
from synapse_channel.core.journal_replay import (
    ReplayResult,
    replay,
    restore_active_multihub_quarantines,
)
from synapse_channel.core.ledger import Blackboard, LedgerTask, ProgressNote
from synapse_channel.core.multihub_equivocation import FederationQuarantine
from synapse_channel.core.path_identity import CanonicalPathIdentity, ClaimScopeIdentity
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.state import (
    DEFAULT_RESOURCE_TTL_SECONDS,
    GitContext,
    ResourceOffer,
    SynapseState,
    TaskClaim,
)
from synapse_channel.core.task_causality import TASK_CAUSAL_PARENT_FIELD, TaskCausalParent


def _store(tmp_path: Path) -> EventStore:
    return EventStore(tmp_path / "events.db")


def test_replay_result_preserves_the_legacy_positional_constructor() -> None:
    result = ReplayResult(SynapseState(), [], 0, Blackboard(), [], {}, ())

    assert result.corrupt_rows == ()
    assert result.relay_approvals.pending_count == 0


class _ClaimOverride(TypedDict, total=False):
    """Fields a journal test may replace on one claim."""

    task_id: str
    owner: str
    note: str
    claimed_at: float
    lease_expires_at: float
    quota_principal: str
    status: str
    data_ref: str
    worktree: str
    paths: tuple[str, ...]
    path_identity: ClaimScopeIdentity | None
    epoch: int
    version: int
    checkpoint: str
    git: GitContext | None


def _claim(**overrides: Unpack[_ClaimOverride]) -> TaskClaim:
    """Return one claim with the named fields replaced."""
    return TaskClaim(
        task_id=overrides.get("task_id", "T1"),
        owner=overrides.get("owner", "A"),
        note=overrides.get("note", "n"),
        claimed_at=overrides.get("claimed_at", 1000.0),
        lease_expires_at=overrides.get("lease_expires_at", 5000.0),
        quota_principal=overrides.get("quota_principal", ""),
        status=overrides.get("status", "claimed"),
        data_ref=overrides.get("data_ref", ""),
        worktree=overrides.get("worktree", "wt"),
        paths=overrides.get("paths", ("src",)),
        path_identity=overrides.get("path_identity"),
        epoch=overrides.get("epoch", 3),
        version=overrides.get("version", 0),
        checkpoint=overrides.get("checkpoint", ""),
        git=overrides.get("git"),
    )


def test_record_claim_writes_claim_kind(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_claim(store, _claim())
    events = store.read_all()
    store.close()
    assert events[0].kind == EventKind.CLAIM
    assert events[0].payload["task_id"] == "T1"


def test_record_operator_relay_writes_the_provenance(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_operator_relay(
        store,
        {
            "action": "release",
            "namespace": "NS",
            "task_id": "T1",
            "peer": "peer-b",
            "applied": True,
        },
    )
    events = store.read_all()
    store.close()
    assert events[0].kind == EventKind.OPERATOR_RELAY
    assert events[0].payload["peer"] == "peer-b"
    assert events[0].payload["applied"] is True


def test_record_identity_pin_reclaim_is_a_durable_audit_only_event(tmp_path: Path) -> None:
    store = _store(tmp_path)
    seq = record_identity_pin_reclaim(
        store,
        {
            "operator": "OPS/operator",
            "pin_name": "PROJ/stale",
            "expected_key_id": "machine-old",
            "reason": "holder wedged",
            "status": "applied",
            "applied": True,
        },
    )
    events = store.read_all()
    result = replay(store, now=2000.0)
    store.close()
    assert seq == events[0].seq
    assert events[0].kind == EventKind.IDENTITY_PIN_RECLAIM
    assert events[0].payload["operator"] == "OPS/operator"
    assert result.chat_history == []
    assert result.state.claims == {}


def test_multihub_equivocation_quarantine_and_recovery_are_durable(tmp_path: Path) -> None:
    store = _store(tmp_path)
    quarantine = FederationQuarantine(
        peer_id="peer-east",
        seq=9,
        accepted_fingerprint="a" * 64,
        conflicting_fingerprint="b" * 64,
        detected_at=123.0,
        observer_id="hub-local",
    )
    with pytest.raises(ValueError, match="detection time must be finite"):
        record_multihub_equivocation(store, replace(quarantine, detected_at=10**400))
    record_multihub_equivocation(store, quarantine)

    assert restore_active_multihub_quarantines(store) == {"peer-east": quarantine}
    first = store.read_all()[0]
    assert first.kind == EventKind.MULTIHUB_EQUIVOCATION
    assert first.payload["peer_id_sha256"]
    assert "payload" not in first.payload

    record_multihub_equivocation_recovery(
        store,
        peer_id="peer-east",
        recovered_at=124.0,
        recovered_by="operator",
        reason="verified generation reset",
        new_log_generation="generation-2",
    )
    assert restore_active_multihub_quarantines(store) == {}
    recovery = store.read_all()[1]
    assert recovery.kind == EventKind.MULTIHUB_EQUIVOCATION_RECOVERY
    assert recovery.payload["explicit_recovery"] is True
    assert recovery.payload["reason_sha256"]
    assert "verified generation reset" not in str(recovery.payload)
    store.close()


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"peer_id": ""}, "peer_id"),
        ({"recovered_by": ""}, "recovered_by"),
        ({"reason": ""}, "reason"),
        ({"new_log_generation": ""}, "new_log_generation"),
        ({"recovered_at": float("nan")}, "time must be finite"),
        ({"recovered_at": 10**400}, "time must be finite"),
        ({"recovered_at": "soon"}, "time must be finite"),
        ({"reason": "\ud800"}, "reason must be valid UTF-8"),
    ],
)
def test_multihub_recovery_record_rejects_incomplete_evidence(
    tmp_path: Path, changes: dict[str, object], message: str, pytestconfig: pytest.Config
) -> None:
    values: dict[str, Any] = {
        "peer_id": "east",
        "recovered_at": 10.0,
        "recovered_by": "operator",
        "reason": "verified",
        "new_log_generation": "east-g2",
    }
    values.update(changes)
    store = _store(tmp_path)
    expected = ("recovered_at",) if isinstance(values["recovered_at"], str) else ()
    with pytest.raises(ValueError, match=message):
        with invalid_arguments(pytestconfig, "core.journal", *expected):
            record_multihub_equivocation_recovery(store, **values)
    assert store.read_all() == []
    store.close()


def test_replay_skips_the_audit_only_operator_relay_event(tmp_path: Path) -> None:
    # The relay's state change rides a plain release; the operator_relay event is audit-only, so
    # replay must ignore it and reconstruct the same released state a bare release would.
    store = _store(tmp_path)
    record_claim(store, _claim())
    record_release(store, "T1")
    record_operator_relay(store, {"action": "release", "task_id": "T1", "applied": True})
    result = replay(store, now=2000.0)
    store.close()
    assert "T1" not in result.state.claims


def test_replay_reconstructs_claim_scope_and_epoch(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_claim(store, _claim(epoch=3, worktree="wt", paths=("src", "tests")))
    result = replay(store, now=2000.0)
    store.close()

    claim = result.state.claims["T1"]
    assert claim.owner == "A"
    assert claim.worktree == "wt"
    assert claim.paths == ("src", "tests")
    assert claim.epoch == 3
    assert result.state._epoch_seq == 3
    assert result.state.last_seen["A"] == 1000.0


def test_replay_preserves_private_claim_quota_principal(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_claim(store, _claim(quota_principal="auth-token:stable"))
    event = store.read_all()[0]
    result = replay(store, now=2000.0)
    store.close()

    assert event.payload["quota_principal"] == "auth-token:stable"
    claim = result.state.claims["T1"]
    assert claim.quota_principal == "auth-token:stable"
    assert "quota_principal" not in claim.as_dict()


def test_replayed_principal_quota_cannot_be_reset_by_name_rotation(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_claim(
        store,
        _claim(
            task_id="T1",
            owner="A",
            worktree="wt1",
            quota_principal="auth-token:stable",
        ),
    )
    record_claim(
        store,
        _claim(
            task_id="T2",
            owner="A-ROTATED",
            worktree="wt2",
            quota_principal="auth-token:stable",
        ),
    )
    result = replay(store, now=2000.0, max_claims_per_agent=2)
    store.close()

    refused, message = result.state.claim(
        "A-ROTATED-AGAIN",
        "T3",
        now=2001.0,
        worktree="wt3",
        quota_principal="auth-token:stable",
    )
    assert refused is False
    assert "principal claim quota" in message


def test_replay_legacy_claim_charges_quota_to_recorded_owner(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.append(EventKind.CLAIM, _claim().as_dict(), durable=True)
    result = replay(store, now=2000.0)
    store.close()

    assert result.state.claims["T1"].quota_principal == "A"


def test_replay_seeds_custom_per_agent_quotas(tmp_path: Path) -> None:
    store = _store(tmp_path)
    result = replay(store, max_claims_per_agent=7, max_offers_per_agent=3)
    store.close()
    assert result.state.max_claims_per_agent == 7
    assert result.state.max_offers_per_agent == 3


def test_replay_seeds_custom_blackboard_progress_bounds(tmp_path: Path) -> None:
    store = _store(tmp_path)
    result = replay(store, max_progress=9, max_progress_per_author=4, max_progress_per_task=5)
    store.close()
    assert result.blackboard.max_progress == 9
    assert result.blackboard.max_progress_per_author == 4
    assert result.blackboard.max_progress_per_task == 5


def test_replay_seeds_custom_max_paths_per_claim(tmp_path: Path) -> None:
    store = _store(tmp_path)
    result = replay(store, max_paths_per_claim=9)
    store.close()
    assert result.state.max_paths_per_claim == 9


def test_replay_reconstructs_git_context(tmp_path: Path) -> None:
    store = _store(tmp_path)
    ctx = GitContext(branch="feature/x", base="develop", auto_release_on="commit")
    record_claim(store, _claim(git=ctx))
    result = replay(store, now=2000.0)
    store.close()
    assert result.state.claims["T1"].git == ctx


def test_replay_reconstructs_additive_path_identity(tmp_path: Path) -> None:
    identity = ClaimScopeIdentity(
        worktree_path="wt",
        case_sensitive=True,
        paths=(CanonicalPathIdentity("src", "resolved/src", "1:2"),),
    )
    store = _store(tmp_path)
    record_claim(store, _claim(path_identity=identity))
    result = replay(store, now=2000.0)
    store.close()

    assert result.state.claims["T1"].path_identity == identity


def test_replay_release_removes_claim(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_claim(store, _claim())
    record_release(store, "T1")
    result = replay(store, now=2000.0)
    store.close()
    assert "T1" not in result.state.claims


def test_record_checkpoint_writes_checkpoint_kind(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_checkpoint(store, _claim(checkpoint="cursor=9"))
    events = store.read_all()
    store.close()
    # Distinct kind so the read-side can pick out resume summaries.
    assert events[0].kind == EventKind.CHECKPOINT
    assert events[0].payload["checkpoint"] == "cursor=9"


def test_record_handoff_writes_handoff_kind(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_handoff(store, _claim(owner="B"))
    events = store.read_all()
    store.close()
    assert events[0].kind == EventKind.HANDOFF
    assert events[0].payload["owner"] == "B"


def test_replay_reconstructs_claim_from_checkpoint_kind(tmp_path: Path) -> None:
    # A checkpoint event carries the full claim snapshot, so coordination replay
    # reconstructs the claim — including the durable checkpoint — from it.
    store = _store(tmp_path)
    record_claim(store, _claim(checkpoint=""))
    record_checkpoint(store, _claim(checkpoint="cursor=9", epoch=4))
    result = replay(store, now=2000.0)
    store.close()
    claim = result.state.claims["T1"]
    assert claim.checkpoint == "cursor=9"
    assert claim.epoch == 4


def test_replay_reconstructs_owner_from_handoff_kind(tmp_path: Path) -> None:
    # A handoff event reconstructs ownership exactly as a claim event would.
    store = _store(tmp_path)
    record_claim(store, _claim(owner="A"))
    record_handoff(store, _claim(owner="B"))
    result = replay(store, now=2000.0)
    store.close()
    assert result.state.claims["T1"].owner == "B"


def test_replay_task_update_overwrites_claim(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_claim(store, _claim(status="claimed", epoch=3))
    record_task_update(store, _claim(status="completed", data_ref="mem://x", epoch=4))
    result = replay(store, now=2000.0)
    store.close()
    claim = result.state.claims["T1"]
    assert claim.status == "completed"
    assert claim.data_ref == "mem://x"
    assert result.state._epoch_seq == 4


def test_replay_reconstructs_resource_offer(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_resource(
        store,
        ResourceOffer(
            agent="A", kind="llm", name="m", capacity=2, meta={"v": "8G"}, offered_at=1900.0
        ),
    )
    result = replay(store, now=1950.0)
    store.close()
    offer = result.state.resources["A:llm:m"]
    assert offer.capacity == 2
    assert offer.meta == {"v": "8G"}


def test_replay_collects_chat_history_and_message_seq(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_chat(store, {"type": "chat", "payload": "a", "msg_id": 1})
    record_chat(store, {"type": "chat", "payload": "b", "msg_id": 2})
    result = replay(store, now=2000.0)
    store.close()
    assert [m["payload"] for m in result.chat_history] == ["a", "b"]
    assert result.message_seq == 2


def test_record_ledger_task_replays_blackboard_task(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_ledger_task(
        store,
        LedgerTask(
            task_id="PLAN",
            title="Plan",
            created_at=1000.0,
            updated_at=1001.0,
            description="do the work",
            depends_on=("READY",),
            status="blocked",
            suggested_owner="A",
            created_by="planner",
        ),
    )
    result = replay(store, now=2000.0)
    store.close()
    task = result.blackboard.tasks["PLAN"]
    assert task.title == "Plan"
    assert task.depends_on == ("READY",)
    assert task.status == "blocked"


def test_record_ledger_task_preserves_parent_outside_replayed_task(tmp_path: Path) -> None:
    store = _store(tmp_path)
    parent = TaskCausalParent("hub-a", 3, "a" * 64)
    record_ledger_task(
        store,
        LedgerTask(task_id="PLAN", title="Plan", created_at=1.0, updated_at=2.0),
        causal_parent=parent,
    )

    event = store.read_all()[0]
    result = replay(store, now=3.0)
    store.close()

    assert event.payload[TASK_CAUSAL_PARENT_FIELD] == parent.to_dict()
    assert TASK_CAUSAL_PARENT_FIELD not in result.blackboard.tasks["PLAN"].as_dict()


def test_record_ledger_progress_replays_blackboard_note(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_ledger_progress(
        store,
        ProgressNote(
            task_id="PLAN",
            author="A",
            kind="assessment",
            text="checked",
            posted_at=1000.0,
        ),
    )
    result = replay(store, now=2000.0)
    store.close()
    assert [
        (note.task_id, note.author, note.kind, note.text) for note in result.blackboard.progress
    ] == [("PLAN", "A", "assessment", "checked")]


def test_replay_applies_blackboard_progress_retention(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for text in ("a1", "a2", "a3"):
        store.append(
            EventKind.LEDGER_PROGRESS,
            ProgressNote(task_id="T", author="A", kind="note", text=text).as_dict(),
        )
    store.append(
        EventKind.LEDGER_PROGRESS,
        ProgressNote(task_id="T", author="B", kind="note", text="b1").as_dict(),
    )
    result = replay(store, max_progress=10, max_progress_per_author=2, max_progress_per_task=3)
    store.close()
    assert [(note.author, note.text) for note in result.blackboard.progress] == [
        ("A", "a2"),
        ("A", "a3"),
        ("B", "b1"),
    ]


def test_replay_counts_existing_findings_by_actor(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_finding(store, {"statement": "a", "provenance": {"actor": "A"}})
    record_finding(store, {"statement": "b", "provenance": {"actor": "A"}})
    record_finding(store, {"statement": "c", "provenance": {"actor": "B"}})
    result = replay(store, now=2000.0)
    store.close()
    assert result.finding_counts_by_actor == {"A": 2, "B": 1}


def test_replay_ignores_findings_without_actor(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_finding(store, {"statement": "a", "provenance": {"actor": ""}})
    record_finding(store, {"statement": "b", "provenance": "legacy"})
    result = replay(store, now=2000.0)
    store.close()
    assert result.finding_counts_by_actor == {}


def test_replay_expires_stale_claim(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_claim(store, _claim(lease_expires_at=1500.0))
    result = replay(store, now=2000.0)  # lease already lapsed
    store.close()
    assert "T1" not in result.state.claims


def test_replay_expires_an_offer_past_the_default_resource_ttl(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for name, offered_at in (("stale", 1000.0), ("fresh", 1950.0)):
        record_resource(
            store,
            ResourceOffer(
                agent="A", kind="llm", name=name, capacity=1, meta={}, offered_at=offered_at
            ),
        )
    result = replay(store, now=1000.0 + DEFAULT_RESOURCE_TTL_SECONDS + 1.0)
    store.close()
    assert set(result.state.resources) == {"A:llm:fresh"}


@pytest.mark.parametrize(
    "kind", ["protected_write", "protected_write_admission", "protected_write_future"]
)
def test_replay_never_skips_unsupported_protected_custody(tmp_path: Path, kind: str) -> None:
    store = _store(tmp_path)
    record_claim(store, _claim())
    store.append(kind, {"private": "must-not-appear-in-exception"})
    record_release(store, "T1")
    with pytest.raises(UnsupportedProtectedWriteHistoryError, match="sequence 2") as caught:
        replay(store, now=2000.0)
    assert "must-not-appear" not in str(caught.value)
    assert store.count() == 3
    prefix = replay(store, now=2000.0, up_to_seq=1)
    assert "T1" in prefix.state.claims
    store.close()


def test_replay_preserves_persisted_claim_version(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_claim(store, _claim(version=7))
    assert replay(store, now=2000.0).state.claims["T1"].version == 7
    store.close()


def test_replay_skips_unknown_event_kind(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.append("mystery", {"whatever": 1})
    record_claim(store, _claim())
    result = replay(store, now=2000.0)
    store.close()
    assert "T1" in result.state.claims  # known event still applied


def test_memory_kinds_are_the_read_side_ingest_set() -> None:
    # The read-side ingests the query-stream, the atoms, and episodic state — and
    # never the pure coordination kinds (claims/releases/resources/ledger).
    assert MEMORY_KINDS == {
        EventKind.RECALL,
        EventKind.FINDING,
        EventKind.CHECKPOINT,
        EventKind.HANDOFF,
    }
    assert EventKind.CLAIM not in MEMORY_KINDS
    assert EventKind.CHAT not in MEMORY_KINDS


def test_record_idempotency_writes_idempotency_kind(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_idempotency(store, "k1", {"type": "claim_granted", "task_id": "T1"})
    events = store.read_all()
    store.close()
    assert events[0].kind == EventKind.IDEMPOTENCY
    assert events[0].payload == {
        "key": "k1",
        "response": {"type": "claim_granted", "task_id": "T1"},
    }


def test_replay_reconstructs_idempotency_latest_per_key(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_idempotency(store, "k1", {"v": 1})
    record_idempotency(store, "k1", {"v": 2})  # re-remembered: latest wins, moves to end
    record_idempotency(store, "k2", {"v": 3})
    result = replay(store, now=2000.0)
    store.close()
    assert result.idempotency == [("k1", {"v": 2}), ("k2", {"v": 3})]


def test_replay_idempotency_skips_a_blank_key(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_idempotency(store, "", {"v": 1})  # a keyless mutation leaves no guard
    record_idempotency(store, "k1", {"v": 2})
    result = replay(store, now=2000.0)
    store.close()
    assert result.idempotency == [("k1", {"v": 2})]


def test_replay_empty_log_yields_empty_state(tmp_path: Path) -> None:
    store = _store(tmp_path)
    result = replay(store, now=2000.0)
    store.close()
    assert result.state.claims == {}
    assert result.chat_history == []
    assert result.message_seq == 0


def test_replay_up_to_seq_bounds_the_reconstruction(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_claim(store, _claim(task_id="T1"))  # seq 1
    record_claim(store, _claim(task_id="T2"))  # seq 2

    at1 = replay(store, up_to_seq=1, now=1000.0)
    at2 = replay(store, up_to_seq=2, now=1000.0)
    full = replay(store, now=1000.0)

    assert {c.task_id for c in at1.state.claims.values()} == {"T1"}
    assert {c.task_id for c in at2.state.claims.values()} == {"T1", "T2"}
    assert {c.task_id for c in full.state.claims.values()} == {"T1", "T2"}


def test_replay_up_to_seq_none_is_the_whole_log(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_claim(store, _claim(task_id="T1"))
    assert (
        replay(store, up_to_seq=None, now=1000.0).state.claims
        == replay(store, now=1000.0).state.claims
    )


def test_replay_event_kind_filter_decodes_only_the_requested_projection(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_claim(store, _claim(task_id="T1"))
    record_chat(store, {"type": "chat", "payload": "hello", "msg_id": 7})

    projected = replay(store, now=1000.0, event_kinds={EventKind.CLAIM})

    assert set(projected.state.claims) == {"T1"}
    assert projected.chat_history == []
    assert projected.message_seq == 0
    store.close()


def test_record_chat_returns_the_journalled_seq(tmp_path: Path) -> None:
    # The hub stamps this seq on the outgoing chat frame as the backlog cursor, so
    # record_chat must surface the durable sequence the chat was persisted under.
    store = _store(tmp_path)
    first = record_chat(store, {"type": "chat", "payload": "a", "msg_id": 1})
    second = record_chat(store, {"type": "chat", "payload": "b", "msg_id": 2})
    events = store.read_all()
    store.close()
    assert second == first + 1
    assert [event.seq for event in events] == [first, second]


def test_replay_skips_corrupt_row_but_preserves_surrounding_valid_state(tmp_path: Path) -> None:
    store = _store(tmp_path)
    record_claim(store, _claim(task_id="T1", epoch=1))
    record_claim(store, _claim(task_id="T2", epoch=2))
    corrupt_seq = store.max_seq()
    record_claim(store, _claim(task_id="T3", epoch=3))
    store._conn.execute("UPDATE events SET payload = 'not-json' WHERE seq = ?", (corrupt_seq,))
    store._conn.commit()

    result = replay(store, now=2000.0)

    assert set(result.state.claims) == {"T1", "T3"}
    assert result.state._epoch_seq == 3
    assert len(result.corrupt_rows) == 1
    assert result.corrupt_rows[0].seq == corrupt_seq
    assert result.corrupt_rows[0].original_kind == EventKind.CLAIM
    store.close()
