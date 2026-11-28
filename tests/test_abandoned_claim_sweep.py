# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — periodic abandoned-claim sweep beside an interactive release
"""The sweep is capped and peer-aware. An interactive release stays uncapped."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from synapse_channel.core.abandoned_claim_sweep import AbandonedClaimSweep
from synapse_channel.core.claim_holder_presence import release_abandoned_claims
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.state_models import TaskClaim

_OWNER = "PROJ/worker-1"
_PEER = "PROJ/peer-1"


def _lease(task_id: str, owner: str = _OWNER, *, via_peer: str = "") -> TaskClaim:
    """Build one claim the sweep can see without a live socket."""
    return TaskClaim(
        task_id=task_id,
        owner=owner,
        note="",
        claimed_at=0.0,
        lease_expires_at=10_000.0,
        via_peer=via_peer,
    )


def _age(hub: SynapseHub) -> None:
    """Treat every unseen holder as already past the lease window."""
    presence = hub.claim_holders
    presence.window = 0.0
    presence.started_at = presence.clock() - 50.0


def _hold(hub: SynapseHub, *claims: TaskClaim) -> None:
    """Install claims directly. The tests never send a claim request."""
    for claim in claims:
        hub.state.claims[claim.task_id] = claim


async def test_a_local_holder_is_released_once_with_no_claim_request() -> None:
    """One tick releases the abandoned claim. The next tick finds nothing."""
    hub = SynapseHub()
    _age(hub)
    _hold(hub, _lease("T-1"))
    sweep = AbandonedClaimSweep(hub)

    first = await sweep.check()
    assert [item.task_id for item in first] == ["T-1"]
    assert await sweep.check() == []
    assert "T-1" not in hub.state.claims
    assert hub.counters.claims_released_abandoned == 1


async def test_a_connected_peer_keeps_a_forwarded_claim_and_a_departed_peer_does_not() -> None:
    """Selection follows the forwarding peer, not the owner who is never connected here."""
    hub = SynapseHub()
    _age(hub)
    _hold(hub, _lease("T-PEER", via_peer=_PEER))
    hub.agent_sockets[_PEER] = object()
    sweep = AbandonedClaimSweep(hub)

    assert await sweep.check() == []
    assert "T-PEER" in hub.state.claims

    del hub.agent_sockets[_PEER]
    released = await sweep.check()
    assert [item.task_id for item in released] == ["T-PEER"]
    assert await sweep.check() == []


async def test_the_sweep_releases_thirty_two_and_the_interactive_path_releases_all() -> None:
    """Thirty-three abandoned claims take two sweep ticks. A claim request is uncapped."""
    capped = SynapseHub()
    _age(capped)
    _hold(capped, *[_lease(f"T-{index:02d}") for index in range(33)])
    sweep = AbandonedClaimSweep(capped)

    first = await sweep.check()
    assert len(first) == 32
    assert [item.task_id for item in first] == [f"T-{index:02d}" for index in range(32)]
    second = await sweep.check()
    assert [item.task_id for item in second] == ["T-32"]
    assert capped.state.claims == {}

    interactive = SynapseHub()
    _age(interactive)
    _hold(interactive, *[_lease(f"T-{index:02d}") for index in range(33)])
    released = await release_abandoned_claims(interactive)
    assert len(released) == 33
    assert interactive.state.claims == {}


async def test_the_sweep_releases_the_longest_offline_claim_first() -> None:
    """Equal task order is not the cap order when one holder has been gone longer."""
    hub = SynapseHub()
    _age(hub)
    _hold(hub, _lease("T-NEW", "PROJ/newer"), _lease("T-OLD", "PROJ/older"))
    now = hub.claim_holders.clock()
    hub.claim_holders._offline_since["PROJ/newer"] = now - 5.0
    hub.claim_holders._offline_since["PROJ/older"] = now - 90.0
    hub.claim_holders.window = 1.0

    released = await AbandonedClaimSweep(hub).check()
    # The cap is 32, so both go, but the older holder is first.
    assert [item.task_id for item in released] == ["T-OLD", "T-NEW"]


async def test_a_dark_seat_without_a_journal_still_alerts() -> None:
    """The audit writer returns before the store when the hub has no journal."""
    hub = SynapseHub()
    _hold(
        hub,
        TaskClaim(
            task_id="WORK",
            owner=_OWNER,
            note="",
            claimed_at=0.0,
            lease_expires_at=time.time() + 1000.0,
        ),
    )
    hub.dark_seats._grace_seconds = 0.0

    assert await hub.dark_seats.check() == (_OWNER,)
    assert hub.dark_seats.alerts_total == 1


async def test_services_run_together_and_a_dark_seat_is_journalled_once(tmp_path: Path) -> None:
    """The hub lifetime starts both loops, and replay does not append another dark seat."""
    store = EventStore(tmp_path / "hub.db")
    hub = SynapseHub(journal=store, hub_id="syn-dark")
    _hold(
        hub,
        TaskClaim(
            task_id="WORK",
            owner=_OWNER,
            note="",
            claimed_at=0.0,
            lease_expires_at=time.time() + 1000.0,
        ),
    )
    hub._recipient_liveness.touch(_OWNER, hub.clock())
    hub.dark_seats._grace_seconds = 0.0

    await hub.dark_seats.check()
    await hub.dark_seats.check()
    rows = [event for event in store.read_all() if event.kind == EventKind.DARK_SEAT]
    assert len(rows) == 1
    assert rows[0].payload["has_live_waiter"] is False
    assert rows[0].payload["parent_proven_live"] is True
    assert hub.dark_seats.alerts_total == 1

    restarted = SynapseHub(journal=store, hub_id="syn-dark-again")
    assert [event for event in store.read_all() if event.kind == EventKind.DARK_SEAT] == rows
    assert restarted.dark_seats.alerts_total == 0

    sweep = AbandonedClaimSweep(hub, poll_seconds=0.001)
    async with sweep.running():
        await asyncio.sleep(0.02)
    async with hub._liveness_services():
        await asyncio.sleep(0)
