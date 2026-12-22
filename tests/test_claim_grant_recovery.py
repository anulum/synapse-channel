# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — grant-broadcast recovery and advisory-wait gate contract
"""Serialized-actor follow-up: recover a committed claim whose grant broadcast is lost.

The serialized actor appends to the journal and publishes the live claim
before it returns. An in-flight cancellation still waits for the authoritative append
(``test_cancellation_waits_for_authoritative_append_before_propagating``). The
grant *broadcast*, however, is emitted by :func:`handle_claim` only *after* the
actor returns, so a cancellation in that window (a dropped requester connection
or shutdown) can leave a claim that is durably held and live-visible yet never
announced.

These tests pin two things the follow-up asked to settle:

* the recovery contract — durable/live state stays aligned across both
  cancellation windows, and the owner recovers the lost announcement with an
  idempotent re-request that renews the same claim and re-broadcasts the grant
  with one live hold that can be released normally.
* a registered wait can finish dispatch while a separate SQLite append is
  blocked. The ingress heartbeat takes the actor gate before dispatch. The
  advisory wait mutation and an unrelated commit publish to separate state.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, closing, contextmanager
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import AgentHandle, connect_agent, running_hub
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType


class _RecoveryHub(SynapseHub):
    """Observe real request tasks and pause at chosen dispatch boundaries."""

    def __init__(self, store: EventStore) -> None:
        """Run the real Hub against the test's own journal."""
        super().__init__(hub_id="claim-recovery-test", journal=store)
        self.claim_handler: asyncio.Future[asyncio.Task[None]] = (
            asyncio.get_running_loop().create_future()
        )
        self.before_grant = asyncio.Event()
        self.allow_grant = asyncio.Event()
        self.allow_grant.set()
        self.before_wait = asyncio.Event()
        self.allow_wait = asyncio.Event()
        self.allow_wait.set()

    async def _route(
        self, sender: str, msg_type: str, data: dict[str, Any], websocket: Any
    ) -> None:
        """Observe claim dispatch and optionally hold an admitted wait request."""
        if msg_type == MessageType.CLAIM and not self.claim_handler.done():
            task = asyncio.current_task()
            assert task is not None
            self.claim_handler.set_result(task)
        if msg_type == MessageType.WAIT_REQUEST:
            self.before_wait.set()
            await self.allow_wait.wait()
        await super()._route(sender, msg_type, data, websocket)

    async def broadcast(self, data: dict[str, Any]) -> frozenset[str]:
        """Allow a cancellation just before sending an actual grant."""
        if data.get("type") == MessageType.CLAIM_GRANTED:
            self.before_grant.set()
            await self.allow_grant.wait()
        return await super().broadcast(data)


@asynccontextmanager
async def _running_claim_hub(path: Path) -> AsyncIterator[tuple[_RecoveryHub, EventStore, str]]:
    """Keep the real journal open until the test server and its handlers stop."""
    with EventStore(path) as store:
        hub = _RecoveryHub(store)
        async with running_hub(hub) as (_, uri):
            yield hub, store, uri


@asynccontextmanager
async def _connected(name: str, uri: str) -> AsyncIterator[AgentHandle]:
    """Join the Hub with an SDK client and drain it on exit."""
    client = await connect_agent(name, uri)
    try:
        yield client
    finally:
        await client.close()


@contextmanager
def _hold_claim_append(store: EventStore) -> Iterator[asyncio.Event]:
    """Block an actual write with a second SQLite writer and observe its entry."""
    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    connection: sqlite3.Connection = store.storage.connection
    observing = True

    def observe(statement: str) -> None:
        """Notify the loop when SQLite attempts the actual claim insert."""
        if (
            observing
            and statement.startswith("INSERT INTO events ")
            and f", '{EventKind.CLAIM}'," in statement
        ):
            loop.call_soon_threadsafe(entered.set)

    with closing(sqlite3.connect(store.path)) as blocker:
        blocker.execute("BEGIN IMMEDIATE")
        connection.set_trace_callback(observe)
        try:
            yield entered
        finally:
            # The store closes its callback after joining the writer.
            observing = False
            blocker.rollback()


async def _claims(observer: AgentHandle) -> dict[str, dict[str, Any]]:
    """Read the live claims back through the SDK's public state request."""
    prior = {id(message) for message in observer.recorder.messages}
    await observer.agent.request_state()
    message = await observer.recorder.wait_for(
        lambda m: m.get("type") == MessageType.STATE_SNAPSHOT and id(m) not in prior
    )
    return {claim["task_id"]: claim for claim in message["snapshot"]["active_claims"]}


def _journal_claims(store: EventStore) -> list[tuple[str, str]]:
    """Read the task and owner of every durable claim and renewal."""
    return [
        (event.payload["task_id"], event.payload["owner"])
        for event in store.read_all()
        if event.kind == EventKind.CLAIM
    ]


async def _cancel_before_fanout(hub: _RecoveryHub, store: EventStore, owner: AgentHandle) -> None:
    """Cancel the real handler after its commit and before transport fanout."""
    hub.allow_grant.clear()
    try:
        await owner.agent.claim("T1", paths=["src/a.py"])
        await asyncio.wait_for(hub.before_grant.wait(), HANG_GUARD_SECONDS)
        handler = await asyncio.wait_for(hub.claim_handler, HANG_GUARD_SECONDS)
        assert hub.state.claims["T1"].owner == "A"
        assert _journal_claims(store) == [("T1", "A")]
        owner.agent.running = False
        assert handler.cancel()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(handler, 3.0)
    finally:
        hub.allow_grant.set()


def _assert_no_grant(observer: AgentHandle) -> None:
    """Verify that the live observer saw no grant before its state response."""
    assert not any(
        message.get("type") == MessageType.CLAIM_GRANTED for message in observer.recorder.messages
    )


async def test_handler_cancel_during_grant_broadcast_keeps_claim_aligned(tmp_path: Path) -> None:
    """A cancellation while the grant is broadcasting cannot unwind durable truth."""
    async with (
        _running_claim_hub(tmp_path / "events.db") as (hub, store, uri),
        _connected("A", uri) as owner,
        _connected("OBSERVER", uri) as observer,
    ):
        await _cancel_before_fanout(hub, store, owner)
        assert (await _claims(observer))["T1"]["owner"] == "A"
        assert _journal_claims(store) == [("T1", "A")]
        _assert_no_grant(observer)


async def test_actor_cancel_during_append_commits_without_announcing(tmp_path: Path) -> None:
    """Wait for the blocked SQLite append before propagating cancellation."""
    async with (
        _running_claim_hub(tmp_path / "events.db") as (hub, store, uri),
        _connected("A", uri) as owner,
        _connected("OBSERVER", uri) as observer,
    ):
        with _hold_claim_append(store) as append_started:
            await owner.agent.claim("T1", paths=["src/a.py"])
            await asyncio.wait_for(append_started.wait(), HANG_GUARD_SECONDS)
            handler = await asyncio.wait_for(hub.claim_handler, HANG_GUARD_SECONDS)
            owner.agent.running = False
            assert handler.cancel()
            await asyncio.sleep(0)
            assert not handler.done()
            assert "T1" not in hub.state.claims
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(handler, 3.0)
        assert (await _claims(observer))["T1"]["owner"] == "A"
        assert _journal_claims(store) == [("T1", "A")]
        assert not hub.before_grant.is_set()
        _assert_no_grant(observer)


async def test_idempotent_reclaim_recovers_the_unannounced_grant(tmp_path: Path) -> None:
    """The owner recovers a lost announcement by re-requesting the same claim."""
    async with (
        _running_claim_hub(tmp_path / "events.db") as (hub, store, uri),
        _connected("OBSERVER", uri) as observer,
    ):
        async with _connected("A", uri) as lost:
            await _cancel_before_fanout(hub, store, lost)
        before = (await _claims(observer))["T1"]
        _assert_no_grant(observer)
        assert _journal_claims(store) == [("T1", "A")]
        granted_before = hub.counters.claims_granted

        async with _connected("A", uri) as owner:
            await owner.agent.claim("T1", paths=["src/a.py"])
            grant = await owner.recorder.wait_for(
                lambda m: m.get("type") == MessageType.CLAIM_GRANTED
            )
            seen = await observer.recorder.wait_for(
                lambda m: m.get("type") == MessageType.CLAIM_GRANTED
            )
            assert grant == seen
            assert seen["task_id"] == "T1"
            assert seen["owner"] == "A"
            assert seen["ownership_epoch"] == before["ownership_epoch"]
            assert seen["lease_expires_at"] >= before["lease_expires_at"]
            active = await _claims(observer)
            assert list(active) == ["T1"]
            assert active["T1"]["lease_expires_at"] == seen["lease_expires_at"]
            assert [
                m for m in observer.recorder.messages if m.get("type") == MessageType.CLAIM_GRANTED
            ] == [seen]
            await owner.agent.release("T1", epoch=seen["epoch"])
            released = await observer.recorder.wait_for(
                lambda m: m.get("type") == MessageType.RELEASE_GRANTED
            )
            assert released["task_id"] == "T1"
            assert await _claims(observer) == {}
        assert _journal_claims(store) == [("T1", "A"), ("T1", "A")]
        assert [e.payload for e in store.read_all() if e.kind == EventKind.RELEASE] == [
            {"task_id": "T1"}
        ]
        assert hub.counters.claims_granted == granted_before + 1


async def test_advisory_wait_needs_no_actor_gate_and_survives_in_flight_commit(
    tmp_path: Path,
) -> None:
    """A wait registered during an unrelated in-flight append is not lost on publish."""
    async with (
        _running_claim_hub(tmp_path / "events.db") as (hub, store, uri),
        _connected("H", uri) as holder,
        _connected("A", uri) as author,
        _connected("W", uri) as waiter,
    ):
        await holder.agent.claim("T1", paths=["src/t1.py"])
        held = await holder.recorder.wait_for(lambda m: m.get("type") == MessageType.CLAIM_GRANTED)
        assert held["task_id"] == "T1"
        hub.allow_wait.clear()
        try:
            await waiter.agent.request_wait("T1")
            await asyncio.wait_for(hub.before_wait.wait(), HANG_GUARD_SECONDS)
            with _hold_claim_append(store) as append_started:
                await author.agent.claim("T2", paths=["src/t2.py"])
                await asyncio.wait_for(append_started.wait(), HANG_GUARD_SECONDS)
                assert list(hub.state.claims) == ["T1"]
                hub.allow_wait.set()
                notice = await waiter.recorder.wait_for(
                    lambda m: m.get("type") == MessageType.WAIT_GRANTED
                )
                assert notice["task_id"] == "T1"
                assert notice["holder"] == "H"
                assert hub.waits.get("W") == {"T1"}
        finally:
            hub.allow_wait.set()
        published = await author.recorder.wait_for(
            lambda m: m.get("type") == MessageType.CLAIM_GRANTED and m.get("task_id") == "T2"
        )
        assert published["owner"] == "A"
        assert hub.waits.get("W") == {"T1"}
        assert set(await _claims(waiter)) == {"T1", "T2"}
        assert _journal_claims(store) == [("T1", "H"), ("T2", "A")]
