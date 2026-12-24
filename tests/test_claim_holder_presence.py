# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — claims of disconnected holders on a real hub
"""A disconnected holder keeps its claims for the lease window, then loses them.

Every test runs a real hub and real agents on a clock the test advances, so the
claim-and-drop case, the takeover, the reconnect and the journal recovery are exercised
through the public claim path, not by calling state methods.
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import AgentHandle, close_agents, connect_agent, running_hub
from stepping_clock import SteppingClock
from synapse_channel.core.claim_holder_presence import (
    HOLDER_OFFLINE_ACTOR,
    release_abandoned_claims,
)
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind, record_claim
from synapse_channel.core.metrics import collect_hub_metrics
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.state_models import TaskClaim

_WINDOW = 10.0


async def _claim(handle: AgentHandle, task: str, paths: list[str]) -> dict[str, Any]:
    await handle.agent.claim(task, worktree="/repo", paths=paths)
    return await handle.recorder.wait_for(
        lambda m: (
            m.get("task_id") == task
            and m.get("type") in (MessageType.CLAIM_GRANTED, MessageType.CLAIM_DENIED)
            and (m.get("type") == MessageType.CLAIM_DENIED or m.get("owner") == handle.agent.name)
        )
    )


async def _claims(handle: AgentHandle) -> dict[str, dict[str, Any]]:
    handle.recorder.messages.clear()
    await handle.agent.send_message(MessageType.STATE_REQUEST, target="System")
    snapshot = await handle.recorder.wait_for(lambda m: m.get("type") == MessageType.STATE_SNAPSHOT)
    return {claim["task_id"]: claim for claim in snapshot["snapshot"]["active_claims"]}


async def _until(hub: SynapseHub, name: str, *, online: bool) -> None:
    """Wait until the hub has recorded that ``name`` is connected, or that it left."""
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        while (name in hub.clients.agent_sockets) is not online:
            await asyncio.sleep(0.01)


async def _drop(hub: SynapseHub, holder: AgentHandle) -> None:
    """Disconnect ``holder`` and wait until the hub has recorded its departure."""
    await holder.close()
    await _until(hub, holder.agent.name, online=False)


async def test_an_offline_holder_keeps_its_claim_until_the_window_then_loses_it(
    tmp_path: Path,
) -> None:
    """Claim, drop, conflict refused and visible as offline, then released and journalled."""
    store = EventStore(tmp_path / "hub.db")
    clock = SteppingClock()
    hub = SynapseHub(hub_id="syn-n3", journal=store, clock=clock, lease_offline_ttl=_WINDOW)
    async with running_hub(hub) as (_hub, uri):
        holder = await connect_agent("P/holder", uri)
        other = await connect_agent("P/other", uri)
        try:
            assert (await _claim(holder, "T-HOLD", ["src"]))["type"] == MessageType.CLAIM_GRANTED
            await _drop(hub, holder)
            other.recorder.messages.clear()
            refused = await _claim(other, "T-OTHER", ["src/a.py"])
            assert refused["type"] == MessageType.CLAIM_DENIED
            held = (await _claims(other))["T-HOLD"]
            assert held["holder_online"] is False
            assert held["holder_offline_seconds"] == 0.0

            other.recorder.messages.clear()
            clock.advance(_WINDOW)
            granted = await _claim(other, "T-OTHER", ["src/a.py"])
            released = await other.recorder.wait_for(
                lambda m: (
                    m.get("type") == MessageType.RELEASE_GRANTED
                    and m.get("released_by") == HOLDER_OFFLINE_ACTOR
                )
            )
            remaining = await _claims(other)
        finally:
            await close_agents(other)
    by_name = {metric.name: metric.value for metric in collect_hub_metrics(hub)}
    store.close()
    assert by_name["synapse_claims_released_abandoned_total"] == 1
    assert granted["type"] == MessageType.CLAIM_GRANTED
    assert (released["task_id"], released["owner"]) == ("T-HOLD", "P/holder")
    assert released["holder_offline_seconds"] == _WINDOW
    assert set(remaining) == {"T-OTHER"}
    assert remaining["T-OTHER"]["holder_online"] is True
    assert remaining["T-OTHER"]["holder_offline_seconds"] is None

    # The journal agrees: a restarted hub restores only the new holder's claim.
    reopened = EventStore(tmp_path / "hub.db")
    try:
        restored = SynapseHub(hub_id="syn-n3", journal=reopened, lease_offline_ttl=_WINDOW)
        assert set(restored.state.claims) == {"T-OTHER"}
    finally:
        reopened.close()


async def test_a_holder_that_returns_inside_the_window_keeps_its_claims() -> None:
    """Reconnecting before the window ends resets it; the next absence counts from zero."""
    clock = SteppingClock()
    hub = SynapseHub(hub_id="syn-n3", clock=clock, lease_offline_ttl=_WINDOW)
    async with running_hub(hub) as (_hub, uri):
        holder = await connect_agent("P/holder", uri)
        other = await connect_agent("P/other", uri)
        try:
            await _claim(holder, "T-HOLD", ["src"])
            await _drop(hub, holder)
            clock.advance(_WINDOW / 2)
            holder = await connect_agent("P/holder", uri)
            await _until(hub, "P/holder", online=True)
            clock.advance(_WINDOW)
            other.recorder.messages.clear()
            refused = await _claim(other, "T-OTHER", ["src/a.py"])
            held = (await _claims(other))["T-HOLD"]
            await _drop(hub, holder)
            clock.advance(_WINDOW / 2)
            other.recorder.messages.clear()
            refused_again = await _claim(other, "T-OTHER", ["src/a.py"])
        finally:
            await close_agents(holder, other)
    assert refused["type"] == MessageType.CLAIM_DENIED
    assert held["holder_online"] is True
    assert refused_again["type"] == MessageType.CLAIM_DENIED
    assert hub.counters.claims_released_abandoned == 0


async def test_after_a_restart_a_restored_claim_counts_from_hub_start(tmp_path: Path) -> None:
    """A hub that restarts cannot know when the holder left, so the window starts at boot."""
    clock = SteppingClock()
    first_store = EventStore(tmp_path / "hub.db")
    first = SynapseHub(hub_id="syn-n3", journal=first_store, clock=clock, lease_offline_ttl=_WINDOW)
    async with running_hub(first) as (_hub, uri):
        holder = await connect_agent("P/holder", uri)
        try:
            await _claim(holder, "T-HOLD", ["src"])
        finally:
            await close_agents(holder)
    first_store.close()

    clock.advance(_WINDOW)
    store = EventStore(tmp_path / "hub.db")
    hub = SynapseHub(hub_id="syn-n3", journal=store, clock=clock, lease_offline_ttl=_WINDOW)
    try:
        async with running_hub(hub) as (_hub, uri):
            other = await connect_agent("P/other", uri)
            try:
                early = await _claim(other, "T-OTHER", ["src/a.py"])
                other.recorder.messages.clear()
                clock.advance(_WINDOW)
                late = await _claim(other, "T-OTHER", ["src/a.py"])
            finally:
                await close_agents(other)
    finally:
        store.close()
    assert early["type"] == MessageType.CLAIM_DENIED
    assert late["type"] == MessageType.CLAIM_GRANTED
    assert set(hub.state.claims) == {"T-OTHER"}


async def test_a_hub_without_a_journal_releases_abandoned_claims_in_memory() -> None:
    """An in-memory hub applies the same window; there is simply nothing to journal."""
    clock = SteppingClock()
    hub = SynapseHub(hub_id="syn-n3", clock=clock, lease_offline_ttl=_WINDOW)
    async with running_hub(hub) as (_hub, uri):
        holder = await connect_agent("P/holder", uri)
        other = await connect_agent("P/other", uri)
        try:
            await _claim(holder, "T-HOLD", ["src"])
            await _drop(hub, holder)
            other.recorder.messages.clear()
            clock.advance(_WINDOW)
            granted = await _claim(other, "T-OTHER", ["src/a.py"])
        finally:
            await close_agents(other)
    assert granted["type"] == MessageType.CLAIM_GRANTED
    assert set(hub.state.claims) == {"T-OTHER"}
    assert hub.counters.claims_released_abandoned == 1


def _seed_claim(
    hub: SynapseHub,
    store: EventStore | None,
    task_id: str,
    owner: str,
    *,
    offline_since: float,
) -> TaskClaim:
    claim = TaskClaim(
        task_id=task_id,
        owner=owner,
        note="",
        claimed_at=0.0,
        lease_expires_at=10_000.0,
    )
    hub.state.claims[task_id] = claim
    hub.claim_holders._offline_since[owner] = offline_since
    if store is not None:
        record_claim(store, claim)
    return claim


async def _start_blocking_mutation(
    hub: SynapseHub,
) -> tuple[asyncio.Task[None], threading.Event]:
    entered = threading.Event()
    gate = threading.Event()

    def _hold_persist(_result: None) -> None:
        entered.set()
        assert gate.wait(timeout=HANG_GUARD_SECONDS)

    blocker = asyncio.create_task(
        hub.state_mutations.run(hub.state, lambda _state: None, persist=_hold_persist)
    )
    while not entered.is_set():
        await asyncio.sleep(0.005)
    return blocker, gate


async def test_release_abandoned_claims_rechecks_live_presence_under_mutation_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A holder reconnecting while the mutation lock is busy must not lose its claim."""
    clock = [100.0]
    store = EventStore(tmp_path / "hub.db")
    try:
        hub = SynapseHub(hub_id="syn-live", journal=store, lease_offline_ttl=5.0)
        hub.claim_holders.clock = lambda: clock[0]
        hub.claim_holders.started_at = 0.0
        _seed_claim(hub, store, "T-RECONNECT", "P/holder", offline_since=90.0)

        batch_calls = 0
        real_batch = store.append_batch

        def _spy_batch(
            events: Any, *, ts: float | None = None, durable: bool = False
        ) -> tuple[int, ...]:
            nonlocal batch_calls
            batch_calls += 1
            return real_batch(events, ts=ts, durable=durable)

        monkeypatch.setattr(store, "append_batch", _spy_batch)
        blocker, gate = await _start_blocking_mutation(hub)
        try:
            release_task = asyncio.create_task(release_abandoned_claims(hub))
            await asyncio.sleep(0.01)
            # Holder reconnects before release_abandoned_claims acquires the mutation lock.
            hub.clients.agent_sockets["P/holder"] = object()
            hub.claim_holders.returned("P/holder")
        finally:
            gate.set()
        await blocker
        released = await release_task

        assert released == []
        assert batch_calls == 0
        assert "T-RECONNECT" in hub.state.claims
        assert hub.counters.claims_released_abandoned == 0
        release_rows = [e for e in store.read_all() if e.kind == EventKind.RELEASE]
        assert release_rows == []
    finally:
        store.close()


async def test_release_abandoned_claims_rechecks_clock_under_mutation_lock(
    tmp_path: Path,
) -> None:
    """Elapsed offline duration is measured under the mutation lock, not before waiting."""
    clock = [100.0]
    store = EventStore(tmp_path / "hub.db")
    try:
        hub = SynapseHub(hub_id="syn-clock", journal=store, lease_offline_ttl=5.0)
        hub.claim_holders.clock = lambda: clock[0]
        hub.claim_holders.started_at = 0.0
        _seed_claim(hub, store, "T-OLD", "P/old", offline_since=90.0)
        _seed_claim(hub, store, "T-LATER", "P/later", offline_since=96.0)

        blocker, gate = await _start_blocking_mutation(hub)
        try:
            release_task = asyncio.create_task(release_abandoned_claims(hub))
            await asyncio.sleep(0.01)
            clock[0] = 103.0
        finally:
            gate.set()
        await blocker
        released = await release_task

        by_task = {item.task_id: item.offline_seconds for item in released}
        assert by_task == {"T-LATER": 7.0, "T-OLD": 13.0}
        assert hub.state.claims == {}
    finally:
        store.close()


async def test_release_abandoned_claims_rolls_back_journal_on_mid_batch_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mid-batch journal failure leaves zero release rows on disk and all claims intact."""
    store = EventStore(tmp_path / "rollback.db")
    try:
        hub = SynapseHub(hub_id="syn-atomic", journal=store, lease_offline_ttl=5.0)
        hub.claim_holders.clock = lambda: 100.0
        hub.claim_holders.started_at = 0.0
        _seed_claim(hub, store, "T-1", "P/one", offline_since=80.0)
        _seed_claim(hub, store, "T-2", "P/two", offline_since=80.0)

        real_insert = store.storage.insert_event
        calls = 0

        def _fail_second(ts: float, kind: str, payload: str) -> int:
            nonlocal calls
            calls += 1
            if calls == 2:
                raise sqlite3.OperationalError("simulated disk full")
            return real_insert(ts, kind, payload)

        monkeypatch.setattr(store.storage, "insert_event", _fail_second)
        with pytest.raises(sqlite3.OperationalError, match="simulated disk full"):
            await release_abandoned_claims(hub)

        assert set(hub.state.claims) == {"T-1", "T-2"}
        assert [e for e in store.read_all() if e.kind == EventKind.RELEASE] == []
    finally:
        store.close()


async def test_release_abandoned_claims_commits_single_durable_batch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Releasing multiple abandoned claims writes one durable batch with a shared timestamp."""
    store = EventStore(tmp_path / "batch.db")
    try:
        hub = SynapseHub(hub_id="syn-batch", journal=store, lease_offline_ttl=5.0)
        hub.claim_holders.clock = lambda: 100.0
        hub.claim_holders.started_at = 0.0
        _seed_claim(hub, store, "T-1", "P/one", offline_since=80.0)
        _seed_claim(hub, store, "T-2", "P/two", offline_since=80.0)

        batch_calls: list[tuple[tuple[tuple[str, Any], ...], bool]] = []
        real_batch = store.append_batch

        def _spy_batch(
            events: Any, *, ts: float | None = None, durable: bool = False
        ) -> tuple[int, ...]:
            materialised = tuple(events)
            batch_calls.append((materialised, durable))
            return real_batch(materialised, ts=ts, durable=durable)

        monkeypatch.setattr(store, "append_batch", _spy_batch)
        released = await release_abandoned_claims(hub)
        assert [item.task_id for item in released] == ["T-1", "T-2"]
        assert batch_calls == [
            (
                (
                    (EventKind.RELEASE, {"task_id": "T-1"}),
                    (EventKind.RELEASE, {"task_id": "T-2"}),
                ),
                True,
            )
        ]
        release_rows = [e for e in store.read_all() if e.kind == EventKind.RELEASE]
        assert len(release_rows) == 2
        assert release_rows[0].ts == release_rows[1].ts
    finally:
        store.close()
