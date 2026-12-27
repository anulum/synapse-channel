# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a client that comes back meets its own ended connection

"""A name whose connection has ended is not in use, however busy the hub is.

The tests give a real hub a slow disk: one journal write that does not end holds up
every heartbeat and claim after it. A connection that ends in this time keeps its name
until its last frames are handled, and the client that held it is back before that.
"""

from __future__ import annotations

import asyncio
import json
import time

import pytest
from websockets.asyncio.client import ClientConnection, connect

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import read_until_type, running_hub, send_json, slow_disk, until
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.name_departure import Departures, has_ended, holder_left, settle_departure

NAME = "PROJ/builder"


async def _register(websocket: ClientConnection, **fields: object) -> None:
    """Send the registration; return once the hub has received it."""
    await send_json(websocket, type="heartbeat", sender=NAME, **fields)
    await (await websocket.ping())


async def _held(hub: SynapseHub) -> object:
    await until(lambda: NAME in hub.clients.agent_sockets)
    return hub.clients.agent_sockets[NAME]


async def _verdict(websocket: ClientConnection) -> str:
    """Return ``held`` when the hub answers the name's own question, or its refusal."""
    await send_json(websocket, type="who_request", sender=NAME)
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        while True:
            kind = str(json.loads(await websocket.recv())["type"])
            if kind == "name_conflict":
                return kind
            if kind == "who_snapshot":
                return "held"


async def test_a_client_that_comes_back_waits_for_its_own_last_frames() -> None:
    async with running_hub() as (hub, uri), connect(uri) as back:
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            for task in ("T1", "T2"):
                await send_json(first, type="claim", sender=NAME, task_id=task)
            await first.close()
            await until(lambda: has_ended(former))
            await _register(back)
            assert hub.clients.agent_sockets[NAME] is former
            go_on()
            assert await _verdict(back) == "held"
        # Both claims were sent before the close; the way back in has not lost one.
        assert {hub.state.claims[task].owner for task in ("T1", "T2")} == {NAME}


async def test_a_takeover_of_an_ended_connection_is_no_takeover() -> None:
    async with running_hub() as (hub, uri), connect(uri) as back:
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            await _register(back, takeover=True)
            go_on()
            assert await _verdict(back) == "held"
        assert hub.state.claims["T1"].owner == NAME
        assert hub.clients.counters.takeovers == 0


async def test_two_attempts_of_one_client_wait_for_each_other() -> None:
    """The first attempt gave up while it waited; the second one gets the name."""
    async with running_hub() as (hub, uri), connect(uri) as second:
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            given_up = await connect(uri)
            await _register(given_up)
            await _register(second)
            await given_up.close()
            go_on()
            assert await _verdict(second) == "held"


async def test_a_connection_that_does_not_come_to_its_end_is_a_conflict_as_before() -> None:
    async with running_hub() as (hub, uri), connect(uri) as back:
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub):
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            await _register(back)
            refusal = await read_until_type(back, "name_conflict")
            assert refusal["target"] == NAME


@pytest.mark.parametrize("takeover", [False, True], ids=["claim", "takeover"])
@pytest.mark.parametrize("left_first", [False, True], ids=["revoked", "left, then revoked"])
async def test_a_name_revoked_during_the_wait_has_to_be_proven_again(
    left_first: bool, takeover: bool
) -> None:
    """The claim was proven before the revocation, so it must not get the name after it."""
    async with running_hub() as (hub, uri), connect(uri) as back:
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub):
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            await _register(back, takeover=takeover)
            if left_first:
                hub.clients.drop_client(former)
            assert hub.clients.revoke_name(NAME) is (None if left_first else former)
            await read_until_type(back, "name_conflict")
        await back.wait_closed()
        assert back.close_code == 4009
        assert NAME not in hub.clients.agent_sockets
        assert NAME not in hub.clients.socket_agent.values()


async def test_a_name_claimed_anew_after_its_revocation_is_not_taken_by_the_old_claim() -> None:
    async with running_hub() as (hub, uri), connect(uri) as old, connect(uri) as new:
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            await _register(old, takeover=True)
            hub.clients.revoke_name(NAME)
            await _register(new)
            await read_until_type(old, "name_conflict")
            go_on()
            assert await _verdict(new) == "held"


async def test_a_leased_name_stays_behind_its_token_when_its_holder_has_ended() -> None:
    async with running_hub() as (hub, uri), connect(uri) as stranger, connect(uri) as back:
        first = await connect(uri)
        await _register(first, lease=True)
        lease = (await read_until_type(first, "lease_granted"))["owner_lease"]
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            await _register(stranger)
            go_on()
            await read_until_type(stranger, "name_conflict")
            await stranger.wait_closed()
            assert stranger.close_code == 4016
        assert NAME not in hub.clients.agent_sockets
        await _register(back, owner_lease=lease)
        assert await _verdict(back) == "held"


async def test_the_lease_runs_out_after_a_departure_that_was_waited_for() -> None:
    """The former holder leaves as after any other disconnect, so its lease time starts."""
    hub = SynapseHub(hub_id="syn-test", lease_offline_ttl=0.0)
    async with running_hub(hub) as (_, uri), connect(uri) as other:
        first = await connect(uri)
        await _register(first, lease=True)
        await read_until_type(first, "lease_granted")
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            await _register(other)
            go_on()
            assert await _verdict(other) == "held"


async def test_an_end_the_hub_has_not_seen_is_a_conflict_until_the_queue_is_empty() -> None:
    async with running_hub() as (hub, uri), connect(uri) as early:
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            tasks = [f"T{number}" for number in range(200)]
            for task in tasks:
                await send_json(first, type="claim", sender=NAME, task_id=task)
            first.transport.abort()
            await _register(early)
            await read_until_type(early, "name_conflict")
            assert not has_ended(former)
            assert hub.clients.agent_sockets[NAME] is former
            go_on()
            await until(lambda: NAME not in hub.clients.agent_sockets)
            async with connect(uri) as late:
                await _register(late)
                assert await _verdict(late) == "held"
        assert {hub.state.claims[task].owner for task in tasks if task in hub.state.claims} == {
            NAME
        }


async def test_a_live_holder_is_refused_at_once() -> None:
    async with running_hub() as (hub, uri), connect(uri) as first, connect(uri) as other:
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub):
            await _register(other)
            await read_until_type(other, "name_conflict")
            assert hub.clients.agent_sockets[NAME] is former


async def test_a_hub_that_stood_still_has_used_up_one_step_only() -> None:
    departures: Departures = {}
    holder = object()
    waiting = asyncio.create_task(holder_left(departures, holder, step=0.02, steps=3))
    await asyncio.sleep(0)
    time.sleep(0.2)  # the whole hub stands still for longer than all three steps
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    settle_departure(departures, holder)
    assert await waiting is True


async def test_a_wait_ends_after_its_steps_and_settling_nobody_is_harmless() -> None:
    departures: Departures = {}
    holder = object()
    assert await holder_left(departures, holder, step=0.001, steps=3) is False
    settle_departure(departures, holder)
    settle_departure(departures, holder)
