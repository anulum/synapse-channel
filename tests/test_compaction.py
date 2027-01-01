# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for bounded retention of the durable event log

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from synapse_channel.core.compaction import CompactionResult, RetentionPolicy, compact
from synapse_channel.core.journal import EventKind, record_checkpoint
from synapse_channel.core.journal_replay import replay
from synapse_channel.core.persistence import EventStore, StoredEvent
from synapse_channel.core.state import TaskClaim


def _store(tmp_path: Path) -> EventStore:
    return EventStore(tmp_path / "events.db")


def _retained(store: EventStore) -> list[StoredEvent]:
    """Return the retained events except the floor records compaction journals."""
    return [event for event in store.read_all() if event.kind != EventKind.COMPACTION_FLOOR]


def _checkpoint(store: EventStore, task_id: str, *, ts: float) -> None:
    store.append(
        EventKind.CHECKPOINT,
        {"task_id": task_id, "checkpoint": f"cursor@{ts}"},
        ts=ts,
        durable=True,
    )


def _finding(store: EventStore, statement: str, *, valid_to: float | None, ts: float) -> None:
    store.append(
        EventKind.FINDING,
        {"statement": statement, "validity": {"valid_from": 0.0, "valid_to": valid_to}},
        ts=ts,
        durable=True,
    )


def _claim(task_id: str, *, checkpoint: str, epoch: int, claimed_at: float) -> TaskClaim:
    return TaskClaim(
        task_id=task_id,
        owner="A",
        note="n",
        claimed_at=claimed_at,
        lease_expires_at=claimed_at + 10_000.0,
        status="claimed",
        data_ref="",
        worktree="wt",
        paths=("src",),
        epoch=epoch,
        checkpoint=checkpoint,
    )


# -- RetentionPolicy ----------------------------------------------------------


def test_policy_is_noop_when_no_knob_is_set() -> None:
    assert RetentionPolicy().is_noop is True


def test_policy_is_not_noop_with_a_checkpoint_knob() -> None:
    assert RetentionPolicy(max_checkpoints_per_task=3).is_noop is False


def test_policy_is_not_noop_with_a_finding_knob() -> None:
    assert RetentionPolicy(finding_grace_seconds=0.0).is_noop is False


def test_policy_is_not_noop_with_explicit_corrupt_row_removal() -> None:
    assert RetentionPolicy(drop_corrupt_rows=True).is_noop is False


def test_policy_rejects_zero_checkpoints() -> None:
    # Keeping zero would drop the newest snapshot — a claim's only survivor.
    with pytest.raises(ValueError, match="at least 1"):
        RetentionPolicy(max_checkpoints_per_task=0)


def test_policy_rejects_negative_checkpoints() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        RetentionPolicy(max_checkpoints_per_task=-2)


def test_policy_rejects_negative_grace() -> None:
    with pytest.raises(ValueError, match="not be negative"):
        RetentionPolicy(finding_grace_seconds=-1.0)


def test_policy_accepts_the_minimum_boundaries() -> None:
    policy = RetentionPolicy(max_checkpoints_per_task=1, finding_grace_seconds=0.0)
    assert policy.is_noop is False


# -- CompactionResult ---------------------------------------------------------


def test_result_total_removed_is_the_sum() -> None:
    result = CompactionResult(
        checkpoints_removed=2,
        findings_removed=3,
        floor_seq=9,
        corrupt_rows_removed=4,
    )
    assert result.total_removed == 9


# -- compact: no-op -----------------------------------------------------------


def test_noop_policy_deletes_nothing(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _checkpoint(store, "T1", ts=1.0)
    _finding(store, "a", valid_to=1.0, ts=2.0)
    result = compact(store, RetentionPolicy(), floor_seq=store.max_seq())
    assert result.total_removed == 0
    assert store.count() == 2
    store.close()


def test_corrupt_rows_require_explicit_policy_and_honour_floor(tmp_path: Path) -> None:
    store = _store(tmp_path)
    first = store.append(EventKind.CLAIM, {"task_id": "T1"})
    second = store.append(EventKind.CLAIM, {"task_id": "T2"})
    store._conn.execute("UPDATE events SET payload = 'bad' WHERE seq IN (?, ?)", (first, second))
    store._conn.commit()

    unchanged = compact(store, RetentionPolicy(max_checkpoints_per_task=1), floor_seq=second)
    removed = compact(store, RetentionPolicy(drop_corrupt_rows=True), floor_seq=first)

    assert unchanged.corrupt_rows_removed == 0
    assert [row.seq for row in store.corrupt_rows()] == [second]
    assert removed.corrupt_rows_removed == 1
    store.close()


def test_explicit_corrupt_row_removal_restores_clean_reopen(tmp_path: Path) -> None:
    db = tmp_path / "events.db"
    store = EventStore(db)
    keep = store.append(EventKind.CHAT, {"payload": "keep"})
    corrupt = store.append(EventKind.CLAIM, {"task_id": "T1"})
    store._conn.execute("UPDATE events SET payload = 'not-json' WHERE seq = ?", (corrupt,))
    store._conn.commit()

    result = compact(
        store,
        RetentionPolicy(drop_corrupt_rows=True),
        floor_seq=store.max_seq(),
    )
    store.close()
    reopened = EventStore(db)

    assert result.corrupt_rows_removed == 1
    assert reopened.corrupt_rows() == ()
    assert [(event.seq, event.kind) for event in reopened.read_all()] == [
        (keep, EventKind.CHAT),
        (corrupt + 1, EventKind.COMPACTION_FLOOR),
    ]
    reopened.close()


def test_dry_run_reports_exact_corrupt_count_without_deleting(tmp_path: Path) -> None:
    store = _store(tmp_path)
    seq = store.append(EventKind.CLAIM, {"task_id": "T1"})
    store._conn.execute("UPDATE events SET payload = 'bad' WHERE seq = ?", (seq,))
    store._conn.commit()

    result = compact(
        store,
        RetentionPolicy(drop_corrupt_rows=True),
        floor_seq=seq,
        dry_run=True,
    )

    assert result.corrupt_rows_removed == 1
    assert store.count() == 1
    assert store.corrupt_rows()[0].seq == seq
    store.close()


# -- compact: checkpoint retention --------------------------------------------


def test_keeps_only_the_latest_checkpoints_per_task(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for ts in (1.0, 2.0, 3.0, 4.0):
        _checkpoint(store, "T1", ts=ts)
    result = compact(store, RetentionPolicy(max_checkpoints_per_task=2), floor_seq=store.max_seq())
    surviving = sorted(e.payload["checkpoint"] for e in _retained(store))
    store.close()
    assert result.checkpoints_removed == 2
    assert surviving == ["cursor@3.0", "cursor@4.0"]  # the two newest


def test_checkpoint_retention_is_independent_per_task(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for ts in (1.0, 2.0, 3.0):
        _checkpoint(store, "T1", ts=ts)
    for ts in (4.0, 5.0, 6.0):
        _checkpoint(store, "T2", ts=ts)
    result = compact(store, RetentionPolicy(max_checkpoints_per_task=1), floor_seq=store.max_seq())
    survivors = {e.payload["task_id"]: e.payload["checkpoint"] for e in _retained(store)}
    store.close()
    assert result.checkpoints_removed == 4  # two oldest per task
    assert survivors == {"T1": "cursor@3.0", "T2": "cursor@6.0"}


def test_fewer_checkpoints_than_the_bound_removes_none(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _checkpoint(store, "T1", ts=1.0)
    _checkpoint(store, "T1", ts=2.0)
    result = compact(store, RetentionPolicy(max_checkpoints_per_task=5), floor_seq=store.max_seq())
    store.close()
    assert result.checkpoints_removed == 0


def test_checkpoints_above_the_floor_are_never_touched(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for ts in (1.0, 2.0, 3.0):
        _checkpoint(store, "T1", ts=ts)
    events = store.read_all()
    floor = events[1].seq  # only the first two checkpoints are at or below the floor
    result = compact(store, RetentionPolicy(max_checkpoints_per_task=1), floor_seq=floor)
    remaining = sorted(e.seq for e in _retained(store))
    store.close()
    # The oldest below-floor checkpoint goes; the latest below-floor one and the
    # untouched above-floor one both survive.
    assert result.checkpoints_removed == 1
    assert remaining == [events[1].seq, events[2].seq]


def test_replay_reconstructs_a_claim_from_the_surviving_checkpoint(tmp_path: Path) -> None:
    # The correctness guarantee: keeping the latest checkpoint per task leaves
    # coordination replay reconstructing the claim exactly as before compaction.
    store = _store(tmp_path)
    record_checkpoint(store, _claim("T1", checkpoint="cursor=1", epoch=1, claimed_at=1000.0))
    record_checkpoint(store, _claim("T1", checkpoint="cursor=2", epoch=2, claimed_at=1001.0))
    record_checkpoint(store, _claim("T1", checkpoint="cursor=3", epoch=3, claimed_at=1002.0))
    result = compact(store, RetentionPolicy(max_checkpoints_per_task=1), floor_seq=store.max_seq())
    replayed = replay(store, now=2000.0)
    store.close()
    assert result.checkpoints_removed == 2
    claim = replayed.state.claims["T1"]
    assert claim.checkpoint == "cursor=3"  # the latest snapshot survived
    assert claim.epoch == 3


# -- compact: finding age-out -------------------------------------------------


def test_ages_out_a_finding_whose_window_closed(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _finding(store, "expired", valid_to=10.0, ts=1.0)
    result = compact(
        store, RetentionPolicy(finding_grace_seconds=0.0), floor_seq=store.max_seq(), now=1000.0
    )
    store.close()
    assert result.findings_removed == 1


def test_keeps_a_finding_with_an_open_window(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _finding(store, "still-true", valid_to=None, ts=1.0)
    result = compact(
        store, RetentionPolicy(finding_grace_seconds=0.0), floor_seq=store.max_seq(), now=1e9
    )
    store.close()
    assert result.findings_removed == 0


def test_finding_without_a_validity_block_is_never_aged_out(tmp_path: Path) -> None:
    store = _store(tmp_path)
    store.append(EventKind.FINDING, {"statement": "no-window"}, ts=1.0, durable=True)
    result = compact(
        store, RetentionPolicy(finding_grace_seconds=0.0), floor_seq=store.max_seq(), now=1e9
    )
    store.close()
    assert result.findings_removed == 0


def test_grace_period_protects_a_recently_closed_finding(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _finding(store, "just-closed", valid_to=100.0, ts=1.0)
    # Closed at t=100, now t=120 → only 20s ago, inside the 50s grace → kept.
    result = compact(
        store, RetentionPolicy(finding_grace_seconds=50.0), floor_seq=store.max_seq(), now=120.0
    )
    store.close()
    assert result.findings_removed == 0


def test_grace_boundary_drops_a_finding_closed_exactly_at_the_cutoff(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _finding(store, "at-cutoff", valid_to=100.0, ts=1.0)
    # cutoff = now - grace = 100; valid_to == cutoff is removed (the bound is inclusive).
    result = compact(
        store, RetentionPolicy(finding_grace_seconds=20.0), floor_seq=store.max_seq(), now=120.0
    )
    store.close()
    assert result.findings_removed == 1


def test_finding_age_out_respects_the_floor(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _finding(store, "expired-below", valid_to=10.0, ts=1.0)
    _finding(store, "expired-above", valid_to=10.0, ts=2.0)
    floor = store.read_all()[0].seq  # only the first finding is at or below the floor
    result = compact(store, RetentionPolicy(finding_grace_seconds=0.0), floor_seq=floor, now=1000.0)
    survivors = [e.payload["statement"] for e in _retained(store)]
    store.close()
    assert result.findings_removed == 1
    assert survivors == ["expired-above"]  # the unconsumed tail is protected


def test_compact_uses_the_system_clock_when_now_is_none(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _finding(store, "long-expired", valid_to=10.0, ts=1.0)  # closed in 1970
    result = compact(store, RetentionPolicy(finding_grace_seconds=0.0), floor_seq=store.max_seq())
    store.close()
    assert result.findings_removed == 1  # real wall-clock is far past valid_to


# -- compact: both knobs + reporting ------------------------------------------


def test_applies_both_knobs_in_one_sweep(tmp_path: Path) -> None:
    store = _store(tmp_path)
    for ts in (1.0, 2.0, 3.0):
        _checkpoint(store, "T1", ts=ts)
    _finding(store, "expired", valid_to=10.0, ts=4.0)
    _finding(store, "open", valid_to=None, ts=5.0)
    result = compact(
        store,
        RetentionPolicy(max_checkpoints_per_task=1, finding_grace_seconds=0.0),
        floor_seq=store.max_seq(),
        now=1000.0,
    )
    store.close()
    assert result.checkpoints_removed == 2
    assert result.findings_removed == 1
    assert result.total_removed == 3


def test_result_reports_the_honoured_floor(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _checkpoint(store, "T1", ts=1.0)
    result = compact(store, RetentionPolicy(max_checkpoints_per_task=1), floor_seq=7)
    store.close()
    assert result.floor_seq == 7


# -- settled outbox compaction ------------------------------------------------


@pytest.mark.parametrize("bad_retention", [True, -1.0, float("nan"), float("inf"), 10**400])
def test_settled_outbox_retention_rejects_invalid_values(
    tmp_path: Path, bad_retention: float | bool
) -> None:
    with pytest.raises(ValueError, match="settled_outbox_retention_seconds"):
        RetentionPolicy(settled_outbox_retention_seconds=bad_retention)
    store = _store(tmp_path)
    try:
        with pytest.raises(ValueError, match="settled outbox retention"):
            store.compact_settled_outboxes(retention_seconds=bad_retention)
        with pytest.raises(ValueError, match="reference timestamp"):
            store.compact_settled_outboxes(retention_seconds=86_400.0, now=float("nan"))
        with pytest.raises(ValueError, match="reference timestamp"):
            store.compact_settled_outboxes(retention_seconds=86_400.0, now=10**400)
        with pytest.raises(ValueError, match="reference timestamp"):
            store.compact_settled_outboxes(retention_seconds=86_400.0, now=True)
    finally:
        store.close()


def test_compact_prunes_only_old_settled_outboxes_and_keeps_events_and_replay_intact(
    tmp_path: Path,
) -> None:
    """Settled outbox rows past 24h are pruned; events, operations, and pending rows stay."""
    store = _store(tmp_path)
    now = 2_000_000.0
    old_ts = now - 90_000.0
    recent_ts = now - 3_600.0
    try:
        old_op = store.commit_operation(
            operation_key="P/s\x00claim\x00old",
            request_digest="a" * 64,
            response={"accepted": True, "id": "old"},
            events=((EventKind.CLAIM, {"task_id": "T-old", "owner": "P/s"}),),
            intent={"family": "claim", "id": "old"},
        )
        store.mark_operation_intent_delivered(old_op.operation.operation_key, "local:old")
        recent_op = store.commit_operation(
            operation_key="P/s\x00claim\x00recent",
            request_digest="b" * 64,
            response={"accepted": True, "id": "recent"},
            events=((EventKind.CLAIM, {"task_id": "T-recent", "owner": "P/s"}),),
            intent={"family": "claim", "id": "recent"},
        )
        store.mark_operation_intent_delivered(recent_op.operation.operation_key, "local:recent")
        pending_op = store.commit_operation(
            operation_key="P/s\x00claim\x00pending",
            request_digest="c" * 64,
            response={"accepted": True, "id": "pending"},
            events=((EventKind.CLAIM, {"task_id": "T-pending", "owner": "P/s"}),),
            intent={"family": "claim", "id": "pending"},
        )
        store._conn.execute(
            "UPDATE operations SET committed_at = ? WHERE operation_key IN (?, ?)",
            (old_ts, old_op.operation.operation_key, pending_op.operation.operation_key),
        )
        store._conn.execute(
            "UPDATE operations SET committed_at = ? WHERE operation_key = ?",
            (recent_ts, recent_op.operation.operation_key),
        )
        store._conn.commit()

        # Delivery receipt outbox: one old settled, one recent settled, one pending.
        for label, delivered_at in (
            ("old-delivered", old_ts),
            ("recent-delivered", recent_ts),
            ("still-pending", None),
        ):
            msg_seq = store.commit_delivery_receipt_request(
                chat={"sender": "P/a", "target": "P/b", "payload": label},
                requested={
                    "sender": "P/a",
                    "target": "P/b",
                    "message_id": 1,
                    "client_msg_id": label,
                },
            )
            notif_id = store.commit_delivery_receipt_transition(
                kind="delivery_receipt_immediate",
                payload={
                    "message_seq": msg_seq,
                    "sender": "P/a",
                    "target": "P/b",
                    "message_id": 1,
                    "delivered": True,
                },
                notification={"type": "delivery_receipt", "target": "P/a", "phase": "immediate"},
                state="immediate_delivered",
            )
            if delivered_at is not None:
                store.mark_delivery_notification_attempt(notif_id, delivered=True)
                store._conn.execute(
                    "UPDATE delivery_receipt_outbox SET delivered_at = ? WHERE notification_id = ?",
                    (delivered_at, notif_id),
                )
                store._conn.commit()

        events_before = store.read_all()
        policy = RetentionPolicy(settled_outbox_retention_seconds=86_400.0)
        assert policy.is_noop is False

        preview = compact(store, policy, floor_seq=store.max_seq(), now=now, dry_run=True)
        assert preview.operation_outbox_removed == 1
        assert preview.delivery_receipt_outbox_removed == 1
        assert preview.settled_outboxes_removed == 2
        assert preview.total_removed == 0
        assert store._conn.execute("SELECT COUNT(*) FROM operation_outbox").fetchone()[0] == 3
        assert (
            store._conn.execute("SELECT COUNT(*) FROM delivery_receipt_outbox").fetchone()[0] == 3
        )

        applied = compact(store, policy, floor_seq=store.max_seq(), now=now)
        assert applied.operation_outbox_removed == 1
        assert applied.delivery_receipt_outbox_removed == 1
        assert applied.settled_outboxes_removed == 2
        assert applied.total_removed == 0

        # No compaction_floor event was written and 100% of events remain intact.
        assert store.read_all() == events_before
        assert store.pending_operation_outbox_count() == 1
        assert len(store.pending_delivery_notifications()) == 1
        with pytest.raises(ValueError, match="min_created_at must be a finite number"):
            store.pending_delivery_notifications(min_created_at=10**400)

        remaining_ops = {
            row[0]
            for row in store._conn.execute("SELECT operation_key FROM operation_outbox").fetchall()
        }
        assert remaining_ops == {
            recent_op.operation.operation_key,
            pending_op.operation.operation_key,
        }
        assert (
            store._conn.execute("SELECT COUNT(*) FROM delivery_receipt_outbox").fetchone()[0] == 2
        )
        assert store._conn.execute("SELECT COUNT(*) FROM delivery_receipts").fetchone()[0] == 3

        # Duplicate replay of the pruned operation still succeeds via the intact operations table.
        replayed = store.commit_operation(
            operation_key=old_op.operation.operation_key,
            request_digest="a" * 64,
            response={"accepted": False},
            events=((EventKind.CLAIM, {"task_id": "ignored", "owner": "P/s"}),),
            intent={"family": "claim"},
        )
        assert replayed.outcome == "replayed"
        assert replayed.operation.response == {"accepted": True, "id": "old"}

        # A second sweep at the same clock removes nothing.
        assert store.compact_settled_outboxes(retention_seconds=86_400.0, now=now) == (0, 0)

        # Single-table sweeps (operation-only, then receipt-only) and default wall-clock path.
        store._conn.execute(
            "UPDATE operations SET committed_at = ? WHERE operation_key = ?",
            (old_ts, recent_op.operation.operation_key),
        )
        store._conn.commit()
        assert store.compact_settled_outboxes(retention_seconds=86_400.0, now=now) == (1, 0)

        store._conn.execute(
            "UPDATE delivery_receipt_outbox SET delivered_at = ? WHERE delivered_at = ?",
            (old_ts, recent_ts),
        )
        store._conn.commit()
        assert store.compact_settled_outboxes(retention_seconds=86_400.0, now=now) == (0, 1)

        # Default clock (now=None) sees no remaining settled rows.
        assert store.compact_settled_outboxes(retention_seconds=86_400.0) == (0, 0)
    finally:
        store.close()


def test_compact_settled_outboxes_commits_empty_sweep_and_rolls_back_on_error(
    tmp_path: Path,
) -> None:
    """An empty sweep releases the SQLite lock, and a mid-sweep error rolls back cleanly."""
    store = _store(tmp_path)
    now = 2_000_000.0
    old_ts = now - 90_000.0
    try:
        # 1. Empty sweep must commit so another connection can write immediately.
        assert store.compact_settled_outboxes(retention_seconds=0.0, now=now) == (0, 0)
        assert store._conn.in_transaction is False
        other = sqlite3.connect(store.path, timeout=0.0)
        try:
            other.execute("BEGIN IMMEDIATE")
            other.execute("COMMIT")
        finally:
            other.close()

        # 2. Failure on the second DELETE must roll back the first DELETE and release the lock.
        op = store.commit_operation(
            operation_key="P/s\x00claim\x00rollback",
            request_digest="f" * 64,
            response={"accepted": True, "id": "rollback"},
            events=((EventKind.CLAIM, {"task_id": "T-rb", "owner": "P/s"}),),
            intent={"family": "claim", "id": "rollback"},
        )
        store.mark_operation_intent_delivered(op.operation.operation_key, "local:rb")
        store._conn.execute(
            "UPDATE operations SET committed_at = ? WHERE operation_key = ?",
            (old_ts, op.operation.operation_key),
        )
        store._conn.commit()
        msg_seq = store.commit_delivery_receipt_request(
            chat={"sender": "P/a", "target": "P/b", "payload": "rb"},
            requested={
                "sender": "P/a",
                "target": "P/b",
                "message_id": 1,
                "client_msg_id": "rb",
            },
        )
        notif_id = store.commit_delivery_receipt_transition(
            kind="delivery_receipt_immediate",
            payload={
                "message_seq": msg_seq,
                "sender": "P/a",
                "target": "P/b",
                "message_id": 1,
                "delivered": True,
            },
            notification={"type": "delivery_receipt", "target": "P/a", "phase": "immediate"},
            state="immediate_delivered",
        )
        store.mark_delivery_notification_attempt(notif_id, delivered=True)
        store._conn.execute(
            "UPDATE delivery_receipt_outbox SET delivered_at = ? WHERE notification_id = ?",
            (old_ts, notif_id),
        )
        store._conn.execute(
            "CREATE TRIGGER fail_receipt_delete BEFORE DELETE ON delivery_receipt_outbox "
            "BEGIN SELECT RAISE(ABORT, 'simulated failure'); END"
        )
        store._conn.commit()

        with pytest.raises(sqlite3.IntegrityError, match="simulated failure"):
            store.compact_settled_outboxes(retention_seconds=86_400.0, now=now)

        assert store._conn.in_transaction is False
        assert store._conn.execute("SELECT COUNT(*) FROM operation_outbox").fetchone()[0] == 1
        assert (
            store._conn.execute("SELECT COUNT(*) FROM delivery_receipt_outbox").fetchone()[0] == 1
        )
        peer = sqlite3.connect(store.path, timeout=0.0)
        try:
            peer.execute("BEGIN IMMEDIATE")
            peer.execute("COMMIT")
        finally:
            peer.close()
        store._conn.execute("DROP TRIGGER fail_receipt_delete")
        store._conn.commit()
    finally:
        store.close()


@pytest.mark.parametrize("bad_ttl", [True, -1.0, float("nan"), float("inf"), 10**400])
def test_undelivered_receipt_ttl_rejects_invalid_values(
    tmp_path: Path, bad_ttl: float | bool
) -> None:
    """Invalid TTL durations and reference timestamps are refused cleanly."""
    with pytest.raises(ValueError, match="undelivered_receipt_ttl_seconds"):
        RetentionPolicy(undelivered_receipt_ttl_seconds=bad_ttl)
    store = _store(tmp_path)
    try:
        with pytest.raises(ValueError, match="undelivered receipt TTL"):
            store.retire_stale_receipt_outbox(ttl_seconds=bad_ttl)
        with pytest.raises(ValueError, match="reference timestamp"):
            store.retire_stale_receipt_outbox(ttl_seconds=604_800.0, now=float("nan"))
        with pytest.raises(ValueError, match="reference timestamp"):
            store.retire_stale_receipt_outbox(ttl_seconds=604_800.0, now=True)
    finally:
        store.close()


def test_retire_stale_receipt_outbox_two_step_tombstone_and_pruning(
    tmp_path: Path,
) -> None:
    """Stale waiting notices retire first, survive as tombstones, then prune past retention."""
    store = _store(tmp_path)
    now = 3_000_000.0
    old_waiting_ts = now - 700_000.0
    recent_waiting_ts = now - 3_600.0
    old_settled_ts = now - 90_000.0
    try:
        ids: dict[str, str] = {}
        for label in ("old-waiting", "recent-waiting", "old-retired", "old-delivered"):
            msg_seq = store.commit_delivery_receipt_request(
                chat={"sender": "P/a", "target": "P/b", "payload": label},
                requested={
                    "sender": "P/a",
                    "target": "P/b",
                    "message_id": 1,
                    "client_msg_id": label,
                },
            )
            ids[label] = store.commit_delivery_receipt_transition(
                kind="delivery_receipt_immediate",
                payload={
                    "message_seq": msg_seq,
                    "sender": "P/a",
                    "target": "P/b",
                    "message_id": 1,
                    "delivered": True,
                },
                notification={"type": "delivery_receipt", "target": "P/a", "phase": "immediate"},
                state="immediate_delivered",
            )
        store._conn.execute(
            "UPDATE delivery_receipt_outbox SET created_at = ? WHERE notification_id = ?",
            (old_waiting_ts, ids["old-waiting"]),
        )
        store._conn.execute(
            "UPDATE delivery_receipt_outbox SET created_at = ? WHERE notification_id = ?",
            (recent_waiting_ts, ids["recent-waiting"]),
        )
        with pytest.raises(ValueError, match="retirement timestamp must be a finite number"):
            store.retire_delivery_notification(ids["old-retired"], reason="late", now=10**400)
        store.retire_delivery_notification(
            ids["old-retired"], reason="superseded", now=old_settled_ts
        )
        store.mark_delivery_notification_attempt(ids["old-delivered"], delivered=True)
        store._conn.execute(
            "UPDATE delivery_receipt_outbox SET delivered_at = ? WHERE notification_id = ?",
            (old_settled_ts, ids["old-delivered"]),
        )
        store._conn.commit()

        events_before = store.read_all()
        policy = RetentionPolicy(
            undelivered_receipt_ttl_seconds=604_800.0,
            settled_outbox_retention_seconds=86_400.0,
        )
        assert policy.is_noop is False
        assert RetentionPolicy(undelivered_receipt_ttl_seconds=604_800.0).is_noop is False

        preview = compact(store, policy, floor_seq=store.max_seq(), now=now, dry_run=True)
        assert preview.delivery_receipt_outbox_retired == 1
        assert preview.delivery_receipt_outbox_removed == 2
        assert preview.total_removed == 0
        assert (
            store._conn.execute("SELECT COUNT(*) FROM delivery_receipt_outbox").fetchone()[0] == 4
        )

        zero_preview = compact(
            store,
            RetentionPolicy(
                undelivered_receipt_ttl_seconds=604_800.0,
                settled_outbox_retention_seconds=0.0,
            ),
            floor_seq=store.max_seq(),
            now=now,
            dry_run=True,
        )
        assert zero_preview.delivery_receipt_outbox_retired == 1
        assert zero_preview.delivery_receipt_outbox_removed == 3

        applied = compact(store, policy, floor_seq=store.max_seq(), now=now)
        assert applied.delivery_receipt_outbox_retired == 1
        assert applied.delivery_receipt_outbox_removed == 2
        assert applied.total_removed == 0
        assert store.read_all() == events_before
        assert store._conn.execute("SELECT COUNT(*) FROM delivery_receipts").fetchone()[0] == 4

        rows = store._conn.execute(
            "SELECT notification_id, retired_at, retired_reason "
            "FROM delivery_receipt_outbox ORDER BY notification_id"
        ).fetchall()
        by_id = {row[0]: (row[1], row[2]) for row in rows}
        assert set(by_id) == {ids["old-waiting"], ids["recent-waiting"]}
        assert by_id[ids["old-waiting"]] == (now, "sender_inactive_ttl")
        assert by_id[ids["recent-waiting"]] == (None, None)
        assert [row.notification_id for row in store.pending_delivery_notifications()] == [
            ids["recent-waiting"]
        ]

        # After 24 hours, settled-outbox pruning removes the tombstone while keeping recent waiting.
        later = compact(
            store,
            RetentionPolicy(settled_outbox_retention_seconds=86_400.0),
            floor_seq=store.max_seq(),
            now=now + 86_400.0,
        )
        assert later.delivery_receipt_outbox_retired == 0
        assert later.delivery_receipt_outbox_removed == 1
        remaining = [
            row[0]
            for row in store._conn.execute(
                "SELECT notification_id FROM delivery_receipt_outbox"
            ).fetchall()
        ]
        assert remaining == [ids["recent-waiting"]]
    finally:
        store.close()


def test_outbox_only_compaction_runs_without_floor_seq(tmp_path: Path) -> None:
    """Outbox-only ``compact()`` accepts omitted ``floor_seq``; event policies still require it."""
    now = 1_000_000.0
    old_ts = now - 800_000.0
    store = _store(tmp_path)
    try:
        _checkpoint(store, "T1", ts=1.0)
        _checkpoint(store, "T1", ts=2.0)
        msg_seq = store.commit_delivery_receipt_request(
            chat={"sender": "P/a", "target": "P/b", "payload": "old"},
            requested={"sender": "P/a", "target": "P/b", "message_id": 1},
        )
        old_id = store.commit_delivery_receipt_transition(
            kind="delivery_receipt_immediate",
            payload={
                "message_seq": msg_seq,
                "sender": "P/a",
                "target": "P/b",
                "message_id": 1,
                "delivered": True,
            },
            notification={"type": "delivery_receipt", "target": "P/a", "phase": "immediate"},
            state="immediate_delivered",
        )
        store._conn.execute(
            "UPDATE delivery_receipt_outbox SET created_at = ? WHERE notification_id = ?",
            (old_ts, old_id),
        )
        store._conn.commit()
        events_before = store.read_all()

        with pytest.raises(ValueError, match="floor_seq is required"):
            compact(store, RetentionPolicy(max_checkpoints_per_task=1))
        with pytest.raises(ValueError, match="floor_seq is required"):
            compact(
                store,
                RetentionPolicy(settled_outbox_retention_seconds=86_400.0),
                past_feed_acks=True,
            )

        outbox_policy = RetentionPolicy(undelivered_receipt_ttl_seconds=604_800.0)
        assert outbox_policy.touches_events is False
        result = compact(store, outbox_policy, now=now)
        assert result.floor_seq == 0
        assert result.total_removed == 0
        assert result.delivery_receipt_outbox_retired == 1
        assert store.read_all() == events_before
    finally:
        store.close()


def test_keeps_a_finding_whose_window_ends_beyond_a_float(tmp_path: Path) -> None:
    """A last day that no float can hold is not over, and the other findings still go."""
    store = _store(tmp_path)
    _finding(store, "endless", valid_to=10**400, ts=1.0)
    _finding(store, "expired", valid_to=10.0, ts=1.0)
    result = compact(
        store, RetentionPolicy(finding_grace_seconds=0.0), floor_seq=store.max_seq(), now=1e9
    )
    kept = [event.payload["statement"] for event in _retained(store)]
    store.close()
    assert (result.findings_removed, kept) == (1, ["endless"])
