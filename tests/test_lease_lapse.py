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
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel.core.handlers.leasing import _claim_mutator, apply_claim_async
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind, record_claim, record_release
from synapse_channel.core.journal_replay import replay
from synapse_channel.core.lease_lapse import journal_due_leases, journal_lapsed_leases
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

    def read_latest(self, *, kinds: Any = None, limit: int | None = None) -> list[StoredEvent]:
        return self.inner.read_latest(kinds=kinds, limit=limit)


class _CountingLog(_FailingLog):
    """A log that notes how many rows each search reads."""

    def __init__(self, inner: EventStore) -> None:
        super().__init__(inner, failures=0)
        self.limits: list[int | None] = []

    def read_latest(self, *, kinds: Any = None, limit: int | None = None) -> list[StoredEvent]:
        self.limits.append(limit)
        return super().read_latest(kinds=kinds, limit=limit)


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


def test_a_failed_append_is_tried_again_and_blocks_nobody(tmp_path: Path) -> None:
    """The lease is over for everybody; only its row is still owed."""
    state = SynapseState()
    _plant(state, _claim("T", 10.0))
    _plant(state, _claim("U", 10.5))
    with EventStore(tmp_path / "events.db") as store:
        journal_lapsed_leases(state, _FailingLog(store, failures=1), 11.0)
        assert state.claims == {}
        assert state.expired_checkpoints == {"T": "resume", "U": "resume"}
        assert _releases(store) == []
        assert state.unrecorded_lapses() == ((10.0, "T", 1), (10.5, "U", 1))
        journal_lapsed_leases(state, store, 12.0)
        assert [event.payload["task_id"] for event in _releases(store)] == ["T", "U"]
        assert state.unrecorded_lapses() == ()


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
    state.heartbeat("alice", 50.0)
    assert "T" not in state.claims
    assert state.unrecorded_lapses() == ((10.0, "T", 1),)
    journal_due_leases(state, None, 50.0)
    assert state.unrecorded_lapses() == ()
    with EventStore(tmp_path / "events.db") as store:
        journal_due_leases(state, store, 50.0)
        assert _releases(store) == []


async def test_a_hub_on_the_clocks_of_the_host_writes_the_end_of_a_lease(tmp_path: Path) -> None:
    """The leases end by wall time; a hub that asks its monotonic clock ends none."""
    ended, running = time.time() - 1.0, time.time() + 3600.0
    with EventStore(tmp_path / "events.db") as store:
        hub = SynapseHub(hub_id="syn-lapse", journal=store)
        _plant(hub.state, _claim("OLD", ended))
        _plant(hub.state, _claim("LIVE", running))
        async with running_hub(hub) as (serving, uri):
            client = await connect_agent("alice", uri)
            await close_agents(client)
        assert [event.payload for event in _releases(store)] == [
            {"task_id": "OLD", "cause": "lease_lapsed", "lease_expires_at": ended, "epoch": 1}
        ]
        assert set(serving.state.claims) == {"LIVE"}


def _snapshot(state: SynapseState) -> object:
    return state.snapshot(now=11.0)


def _another_heartbeat(state: SynapseState) -> object:
    state.heartbeat("carol", 11.0)
    return None


def _a_claim_of_the_same_task(state: SynapseState) -> object:
    return state.claim("bob", "T", ttl_seconds=30.0, now=11.0)


def _a_claim_of_the_same_file(state: SynapseState) -> object:
    return state.claim("bob", "OTHER", ttl_seconds=30.0, paths=["src/a.py"], now=11.0)


@pytest.mark.parametrize(
    "ends_it", [_snapshot, _another_heartbeat, _a_claim_of_the_same_task, _a_claim_of_the_same_file]
)
def test_every_call_that_ends_a_lease_leaves_its_row_to_be_written(
    tmp_path: Path, ends_it: Callable[[SynapseState], object]
) -> None:
    """Whichever call notices the end, the claim is over at once and its row follows."""
    state = SynapseState()
    assert state.claim("alice", "T", ttl_seconds=30.0, paths=["src/a.py"], now=-20.0)[0]
    epoch = state.claims["T"].epoch
    with EventStore(tmp_path / "events.db") as store:
        journal_due_leases(state, store, 9.0)
        ends_it(state)
        held = state.claims.get("T")
        assert held is None or (held.owner, held.epoch) == ("bob", epoch + 1)
        assert _releases(store) == []
        journal_due_leases(state, store, 11.0)
        assert [event.payload for event in _releases(store)] == [
            {"task_id": "T", "cause": "lease_lapsed", "lease_expires_at": 10.0, "epoch": epoch}
        ]


async def test_the_end_of_a_lease_stands_before_the_next_claim_of_its_task(tmp_path: Path) -> None:
    with EventStore(tmp_path / "events.db") as store:
        hub = SynapseHub(hub_id="syn-lapse", journal=store)
        _plant(hub.state, _claim("T", time.time() - 1.0))
        application = await apply_claim_async(hub, "bob", {"task_id": "T", "ttl_seconds": 30})
        assert application.ok is True
        rows = [(event.kind, event.payload.get("cause")) for event in store.iter_events()]
        assert rows == [(EventKind.RELEASE, "lease_lapsed"), (EventKind.CLAIM, None)]
        assert hub.state.claims["T"].owner == "bob"


@pytest.mark.parametrize(("epoch", "stays"), [(1, True), (2, False), (None, False)])
def test_replay_applies_the_end_of_a_lease_to_that_lease_only(
    tmp_path: Path, epoch: int | None, stays: bool
) -> None:
    """A row that arrives late must not end the claim that followed."""
    with EventStore(tmp_path / "events.db") as store:
        record_claim(store, _claim("T", 100.0, epoch=2))
        row = {"task_id": "T", "cause": "lease_lapsed", "lease_expires_at": 10.0}
        store.append(EventKind.RELEASE, row if epoch is None else {**row, "epoch": epoch})
        restored = replay(store, now=50.0)
        assert ("T" in restored.state.claims) is stays


def test_a_lease_that_ended_while_no_hub_ran_is_not_written_by_the_next_one(
    tmp_path: Path,
) -> None:
    with EventStore(tmp_path / "events.db") as store:
        record_claim(store, _claim("T", 10.0))
        state = replay(store, now=50.0).state
        assert state.claims == {} and state.unrecorded_lapses() == ()
        journal_due_leases(state, store, 51.0)
        assert _releases(store) == []


@pytest.mark.parametrize("newer", [0, 63, 64, 300])
def test_an_earlier_row_is_found_behind_newer_releases(tmp_path: Path, newer: int) -> None:
    """The row of a failed append stands behind whatever was released since."""
    state = SynapseState()
    _plant(state, _claim("T", 10.0, epoch=4))
    row = {"task_id": "T", "cause": "lease_lapsed", "lease_expires_at": 10.0, "epoch": 4}
    with EventStore(tmp_path / "events.db") as store:
        store.append(EventKind.RELEASE, row, ts=10.5)
        for number in range(newer):
            store.append(EventKind.RELEASE, {"task_id": f"other-{number}"}, ts=11.0)
        journal_lapsed_leases(state, store, 12.0)
        assert len(_releases(store)) == newer + 1
        assert state.claims == {}


def test_releases_before_the_end_of_the_lease_are_not_searched(tmp_path: Path) -> None:
    """The search stops at the first page that reaches back before the end of the lease."""
    state = SynapseState()
    _plant(state, _claim("T", 1000.0))
    with EventStore(tmp_path / "events.db") as store:
        for number in range(500):
            store.append(EventKind.RELEASE, {"task_id": f"old-{number}"}, ts=float(number))
        asked = _CountingLog(store)
        journal_lapsed_leases(state, asked, 1001.0)
        assert asked.limits == [64]
        assert _releases(store)[-1].payload["task_id"] == "T"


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
