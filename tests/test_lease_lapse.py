# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a lapsed lease is released in the journal before memory drops it
"""The live sweep journals one lease-lapse release, then drops the claim."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from synapse_channel.core.handlers.leasing import _claim_mutator, apply_claim_async
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.hub_service_lifetime import journal_due_leases
from synapse_channel.core.journal import EventKind, record_claim, record_release
from synapse_channel.core.journal_replay import replay
from synapse_channel.core.lease_lapse import journal_lapsed_leases
from synapse_channel.core.persistence import EventStore, StoredEvent
from synapse_channel.core.state import SynapseState
from synapse_channel.core.state_models import TaskClaim


def _claim(
    task: str,
    lease: float,
    *,
    epoch: int = 1,
    checkpoint: str = "resume",
) -> TaskClaim:
    return TaskClaim(
        task_id=task,
        owner="OWNED/alice",
        note="",
        claimed_at=1.0,
        lease_expires_at=lease,
        epoch=epoch,
        checkpoint=checkpoint,
    )


def _plant(state: SynapseState, claim: TaskClaim) -> None:
    state.claims[claim.task_id] = claim
    state.reindex_leases()


def _releases(store: EventStore) -> list[StoredEvent]:
    return list(store.iter_events(kinds=(EventKind.RELEASE,)))


class _FailingLog:
    """An event log whose first appends fail and which then delegates."""

    def __init__(self, inner: EventStore, failures: int) -> None:
        self.inner = inner
        self.failures = failures

    def append(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        ts: float | None = None,
        durable: bool = False,
    ) -> int:
        if self.failures:
            self.failures -= 1
            raise sqlite3.OperationalError("disk full")
        return self.inner.append(kind, payload, ts=ts, durable=durable)

    def iter_events(self, *, kinds: Any = None) -> Any:
        return self.inner.iter_events(kinds=kinds)


def test_a_lapsed_lease_is_released_before_the_claim_leaves_memory(tmp_path: Path) -> None:
    state = SynapseState()
    claim = _claim("T", 10.0)
    _plant(state, claim)
    with EventStore(tmp_path / "events.db") as store:
        record_claim(store, claim)
        journal_lapsed_leases(state, store, 10.0)
        state.expire_stale(10.0)
        releases = _releases(store)
        assert "T" not in state.claims
        assert state.expired_checkpoints["T"] == "resume"
        assert len(releases) == 1
        assert releases[0].payload == {
            "task_id": "T",
            "cause": "lease_lapsed",
            "lease_expires_at": 10.0,
            "epoch": 1,
        }


def test_a_failed_append_keeps_the_claim_until_a_later_sweep(tmp_path: Path) -> None:
    state = SynapseState()
    claim = _claim("T", 10.0)
    _plant(state, claim)
    with EventStore(tmp_path / "events.db") as store:
        flaky = _FailingLog(store, failures=1)
        journal_lapsed_leases(state, flaky, 10.0)
        state.expire_stale(10.0)
        assert "T" in state.claims
        assert state.expired_checkpoints == {}
        assert _releases(store) == []
        journal_lapsed_leases(state, store, 11.0)
        assert "T" not in state.claims
        assert state.expired_checkpoints["T"] == "resume"
        assert len(_releases(store)) == 1


def test_a_second_sweep_of_the_same_epoch_does_not_append_again(tmp_path: Path) -> None:
    state = SynapseState()
    claim = _claim("T", 10.0, epoch=4)
    _plant(state, claim)
    with EventStore(tmp_path / "events.db") as store:
        store.append(
            EventKind.RELEASE,
            {
                "task_id": "T",
                "cause": "lease_lapsed",
                "lease_expires_at": 10.0,
                "epoch": 4,
            },
            durable=True,
        )
        journal_lapsed_leases(state, store, 10.0)
        state.expire_stale(10.0)
        assert len(_releases(store)) == 1
        assert "T" not in state.claims
        assert state.expired_checkpoints["T"] == "resume"


def test_a_release_for_another_epoch_does_not_count(tmp_path: Path) -> None:
    state = SynapseState()
    claim = _claim("T", 10.0, epoch=2)
    _plant(state, claim)
    with EventStore(tmp_path / "events.db") as store:
        store.append(
            EventKind.RELEASE,
            {"task_id": "T", "cause": "lease_lapsed", "lease_expires_at": 10.0, "epoch": 1},
            durable=True,
        )
        record_release(store, "other")
        journal_lapsed_leases(state, store, 10.0)
        lapse = [
            event
            for event in _releases(store)
            if event.payload.get("task_id") == "T" and event.payload.get("cause") == "lease_lapsed"
        ]
        assert len(lapse) == 2
        assert "T" not in state.claims


def test_a_claim_without_a_finite_lease_is_not_released(tmp_path: Path) -> None:
    state = SynapseState()
    nan_claim = _claim("nan-task", 10.0)
    inf_claim = _claim("inf-task", 10.0, checkpoint="")
    _plant(state, nan_claim)
    state.claims[inf_claim.task_id] = inf_claim
    state.reindex_leases()
    nan_claim.lease_expires_at = float("nan")
    inf_claim.lease_expires_at = float("inf")
    with EventStore(tmp_path / "events.db") as store:
        journal_lapsed_leases(state, store, 50.0)
        state.expire_stale(50.0)
        assert "nan-task" in state.claims
        assert "inf-task" in state.claims
        assert _releases(store) == []
        state.requeue_lease("missing")


def test_a_renewed_lease_is_not_released_by_a_stale_heap_entry(tmp_path: Path) -> None:
    state = SynapseState()
    claim = _claim("T", 10.0)
    _plant(state, claim)
    claim.lease_expires_at = 500.0
    with EventStore(tmp_path / "events.db") as store:
        journal_lapsed_leases(state, store, 50.0)
        state.expire_stale(50.0)
        assert "T" in state.claims
        assert _releases(store) == []


def test_expire_skips_a_heap_entry_whose_claim_is_already_gone() -> None:
    state = SynapseState()
    _plant(state, _claim("T", 10.0))
    del state.claims["T"]
    state.expire_stale(50.0)
    assert state.expired_checkpoints == {}


def test_a_stale_heap_entry_does_not_release_a_missing_or_renewed_epoch(tmp_path: Path) -> None:
    state = SynapseState()
    gone = _claim("gone", 10.0)
    renewed = _claim("renewed", 10.0, epoch=1)
    _plant(state, gone)
    state.claims[renewed.task_id] = renewed
    state.reindex_leases()
    del state.claims["gone"]
    renewed.epoch = 2
    with EventStore(tmp_path / "events.db") as store:
        journal_lapsed_leases(state, store, 50.0)
        assert _releases(store) == []
        assert state.claims["renewed"].epoch == 2


def test_a_newer_epoch_is_left_in_place() -> None:
    state = SynapseState()
    live = _claim("T", 10.0, epoch=2, checkpoint="new")
    stale = _claim("T", 10.0, epoch=1, checkpoint="old")
    state.claims["T"] = live
    state.drop_lapsed_claim(stale)
    assert state.claims["T"] is live
    assert "T" not in state.expired_checkpoints
    empty = _claim("bare", 10.0, checkpoint="")
    state.claims["bare"] = empty
    state.drop_lapsed_claim(empty)
    assert "bare" not in state.claims
    assert "bare" not in state.expired_checkpoints


def test_replay_restores_the_checkpoint_and_appends_nothing(tmp_path: Path) -> None:
    with EventStore(tmp_path / "events.db") as store:
        claim = _claim("T", 10.0, epoch=3)
        record_claim(store, claim)
        store.append(
            EventKind.RELEASE,
            {
                "task_id": "T",
                "cause": "lease_lapsed",
                "lease_expires_at": 10.0,
                "epoch": 3,
            },
            durable=True,
        )
        before = len(list(store.iter_events()))
        restored = replay(store, now=11.0)
        assert len(list(store.iter_events())) == before
        assert "T" not in restored.state.claims
        assert restored.state.expired_checkpoints["T"] == "resume"


def test_replay_of_an_owner_release_does_not_keep_a_checkpoint(tmp_path: Path) -> None:
    with EventStore(tmp_path / "events.db") as store:
        claim = _claim("T", 10.0, checkpoint="keep-me")
        record_claim(store, claim)
        record_release(store, "T")
        restored = replay(store, now=11.0)
        assert "T" not in restored.state.claims
        assert restored.state.expired_checkpoints == {}
        assert _releases(store)[0].payload == {"task_id": "T"}


def test_replay_of_a_lapse_without_a_checkpoint_or_a_claim(tmp_path: Path) -> None:
    with EventStore(tmp_path / "events.db") as store:
        claim = _claim("bare", 10.0, checkpoint="")
        record_claim(store, claim)
        store.append(
            EventKind.RELEASE,
            {
                "task_id": "bare",
                "cause": "lease_lapsed",
                "lease_expires_at": 10.0,
                "epoch": 1,
            },
            durable=True,
        )
        store.append(
            EventKind.RELEASE,
            {
                "task_id": "absent",
                "cause": "lease_lapsed",
                "lease_expires_at": 10.0,
                "epoch": 1,
            },
            durable=True,
        )
        before = len(list(store.iter_events()))
        restored = replay(store, now=11.0)
        assert len(list(store.iter_events())) == before
        assert "bare" not in restored.state.claims
        assert restored.state.expired_checkpoints == {}


def test_a_hub_without_a_journal_keeps_memory_expiry(tmp_path: Path) -> None:
    state = SynapseState()
    _plant(state, _claim("T", 10.0))
    with EventStore(tmp_path / "events.db") as store:
        journal_due_leases(state, None, 50.0)
        assert "T" in state.claims
        assert _releases(store) == []
        journal_due_leases(state, store, 50.0)
        assert "T" not in state.claims
        assert len(_releases(store)) == 1


async def test_a_live_heartbeat_journals_the_lapse(tmp_path: Path) -> None:
    with EventStore(tmp_path / "events.db") as store:
        hub = SynapseHub(hub_id="syn-lapse", journal=store, clock=lambda: 50.0)
        _plant(hub.state, _claim("OLD", 10.0))
        socket = object()
        assert await hub._heartbeat_registered_sender("alice", socket) is False
        assert "OLD" in hub.state.claims
        hub.clients.socket_agent[socket] = "alice"
        hub.clients.agent_sockets["alice"] = socket
        assert await hub._heartbeat_registered_sender("alice", socket) is True
        assert "OLD" not in hub.state.claims
        assert hub.state.expired_checkpoints["OLD"] == "resume"
        assert len(_releases(store)) == 1


async def test_a_heartbeat_without_a_journal_still_drops_memory() -> None:
    hub = SynapseHub(hub_id="syn-lapse", clock=lambda: 50.0)
    _plant(hub.state, _claim("OLD", 10.0))
    socket = object()
    hub.clients.socket_agent[socket] = "alice"
    hub.clients.agent_sockets["alice"] = socket
    assert await hub._heartbeat_registered_sender("alice", socket) is True
    assert "OLD" not in hub.state.claims


def test_the_claim_mutator_journals_a_due_lease_first(tmp_path: Path) -> None:
    with EventStore(tmp_path / "events.db") as store:
        hub = SynapseHub(hub_id="syn-lapse", journal=store, clock=lambda: 50.0)
        _plant(hub.state, _claim("OLD", 10.0))
        mutate = _claim_mutator(hub, "alice", {"task_id": "NEW", "ttl_seconds": 30}, None)
        application = mutate(hub.state)
        assert application.ok is True
        assert "OLD" not in hub.state.claims
        assert "NEW" in hub.state.claims
        assert [event.payload["task_id"] for event in _releases(store)] == ["OLD"]


async def test_a_claim_journals_a_due_lease_before_the_grant(tmp_path: Path) -> None:
    with EventStore(tmp_path / "events.db") as store:
        hub = SynapseHub(hub_id="syn-lapse", journal=store, clock=lambda: 50.0)
        _plant(hub.state, _claim("OLD", 10.0, checkpoint="from-old"))
        application = await apply_claim_async(hub, "alice", {"task_id": "NEW", "ttl_seconds": 30})
        assert application.ok is True
        assert "OLD" not in hub.state.claims
        assert hub.state.expired_checkpoints["OLD"] == "from-old"
        assert "NEW" in hub.state.claims
        assert [event.payload.get("task_id") for event in _releases(store)] == ["OLD"]
