# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a client that comes back meets its own ended connection

"""A name has one connection, and an ended one is none, however busy the hub is.

The tests give a real hub a slow disk: one journal write that does not end holds up
every heartbeat and claim after it. A connection that ends in this time keeps its name
until its last frames are handled, and the client that held it is back before that.
A connection that begins in this time holds its name before its registration is complete.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import time
import weakref
from pathlib import Path

import pytest
from websockets.asyncio.client import ClientConnection, connect
from websockets.frames import CloseCode
from websockets.protocol import State

from _platform_caps import requires_unread_reset
from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import read_until_type, running_hub, send_json, slow_disk, until
from synapse_channel.cli_messaging_parsers import add_parsers
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.identity_keys import load_signing_key, sign_registration
from synapse_channel.core.name_departure import (
    DEPARTURE_STEP_SECONDS,
    DEPARTURE_STEPS,
    SUPERSEDED,
    Departures,
    ended_holder_left,
    has_ended,
    settle_departure,
)
from synapse_channel.core.name_ownership import DEFAULT_LEASE_OFFLINE_TTL
from synapse_channel.core.release_sidecar import release_connection_name
from synapse_channel.core.state_models import GitContext
from synapse_channel.machine_identity import ensure_machine_identity

NAME = "PROJ/builder"
OTHER = "PROJ/tester"
ON_COMMIT = GitContext(branch="b", auto_release_on="commit")


def _hub(lease_offline_ttl: float = DEFAULT_LEASE_OFFLINE_TTL) -> SynapseHub:
    """Return a hub that never closes a connection for being slow to register."""
    return SynapseHub(
        hub_id="syn-test", auth_timeout=HANG_GUARD_SECONDS, lease_offline_ttl=lease_offline_ttl
    )


async def _register(websocket: ClientConnection, **fields: object) -> None:
    """Send the registration; return once the hub has received it."""
    await send_json(websocket, **{"type": "heartbeat", "sender": NAME, **fields})
    await (await websocket.ping())


async def _register_and_end(uri: str, **fields: object) -> None:
    """Send a registration together with the close, in one piece of data.

    Sent one after the other, the hub may read the registration first and weigh it while
    the connection is still open. Read together, it knows the end when it weighs it.
    """
    async with connect(uri) as ended:
        ended.protocol.send_text(
            json.dumps({"type": "heartbeat", "sender": NAME, **fields}).encode()
        )
        ended.protocol.send_close(CloseCode.NORMAL_CLOSURE)
        ended.transport.write(b"".join(ended.protocol.data_to_send()))
        async with asyncio.timeout(HANG_GUARD_SECONDS):
            await ended.wait_closed()


async def _claim(hub: SynapseHub, websocket: ClientConnection, **fields: object) -> None:
    """Send the registration; return once the hub weighs this claim and waits with it."""
    name = str(fields.get("sender", NAME))
    waiting = len(hub.clients.undecided_claims(name))
    await send_json(websocket, **{"type": "heartbeat", "sender": name, **fields})
    await until(lambda: len(hub.clients.undecided_claims(name)) > waiting)


async def _held(hub: SynapseHub, name: str = NAME) -> object:
    await until(lambda: name in hub.clients.agent_sockets)
    return hub.clients.agent_sockets[name]


def _pinning_hub(tmp_path: Path) -> SynapseHub:
    """Return a hub that binds a name to the first key that proves it."""
    return SynapseHub(
        hub_id="syn-test", auth_timeout=HANG_GUARD_SECONDS, identity_pin_path=tmp_path / "pins.json"
    )


def _proof(
    tmp_path: Path, nonce: str = "nonce-of-the-owner", **fields: object
) -> dict[str, object]:
    """Return a registration of the name that proves the key of a machine in ``tmp_path``."""
    identity = ensure_machine_identity(base=tmp_path)
    return sign_registration(
        {
            "type": "heartbeat",
            "sender": NAME,
            "target": "System",
            "payload": "",
            "identity_public_key": identity.public_key,
            **fields,
        },
        private_key=load_signing_key(identity.key_path),
        key_id=identity.key_id,
        nonce=nonce,
        sequence=1,
    )


def _closings() -> list[asyncio.Task[object]]:
    """Return the closings of release connections that the hub has not finished."""
    return [task for task in asyncio.all_tasks() if task.get_name() == "synapse-close-unjudged"]


async def _verdict(websocket: ClientConnection, name: str = NAME) -> str:
    """Return ``held`` when the hub answers the name's own question, or its refusal."""
    await send_json(websocket, type="who_request", sender=name)
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        while True:
            kind = str(json.loads(await websocket.recv())["type"])
            if kind == "name_conflict":
                return kind
            if kind == "who_snapshot":
                return "held"


async def _told(observer: ClientConnection) -> list[str]:
    """Return what the hub has told ``OBSERVER`` about the name so far."""
    await send_json(observer, type="who_request", sender="OBSERVER")
    told: list[str] = []
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        while True:
            frame = json.loads(await observer.recv())
            if frame["type"] == "who_snapshot":
                return told
            if frame["type"] == "presence_update" and frame["agent"] == NAME:
                told.append(str(frame["event"]))


async def test_a_client_that_comes_back_waits_for_its_own_last_frames() -> None:
    async with running_hub(_hub()) as (hub, uri), connect(uri) as back:
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            for task in ("T1", "T2"):
                await send_json(first, type="claim", sender=NAME, task_id=task)
            await first.close()
            await until(lambda: has_ended(former))
            await _claim(hub, back)
            assert hub.clients.agent_sockets[NAME] is former
            go_on()
            assert await _verdict(back) == "held"
        # Both claims were sent before the close; the way back in has not lost one.
        assert {hub.state.claims[task].owner for task in ("T1", "T2")} == {NAME}


async def test_a_takeover_of_an_ended_connection_is_no_takeover() -> None:
    async with running_hub(_hub()) as (hub, uri), connect(uri) as back:
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            await _claim(hub, back, takeover=True)
            go_on()
            assert await _verdict(back) == "held"
        assert hub.state.claims["T1"].owner == NAME
        assert hub.clients.counters.takeovers == 0


@pytest.mark.parametrize("fields", [{}, {"takeover": True, "lease": True}], ids=["claim", "waiter"])
async def test_an_attempt_that_gave_up_gets_neither_the_name_nor_a_lease(
    fields: dict[str, bool],
) -> None:
    """Its later frames do not claim the name either, and the next attempt finds it free."""
    async with running_hub(_hub()) as (hub, uri), connect(uri) as next_one:
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            given_up = await connect(uri)
            await _claim(hub, given_up, **fields)
            await send_json(given_up, type="claim", sender=NAME, task_id="T2")
            await given_up.close()
            go_on()
        await until(lambda: len(hub.clients.connected_clients) == 1)
        assert NAME not in hub.clients.agent_sockets
        assert not hub.clients.ownership.is_leased(NAME)
        assert "T2" not in hub.state.claims
        await _register(next_one, **fields)
        assert await _verdict(next_one) == "held"


async def test_a_registration_that_ends_at_once_locks_its_name_for_nobody() -> None:
    """The registration and the close arrive together, so nobody receives the token.

    The name was free, so the claim did not have to wait. It is registered, leaves with
    its own end, and others hear both.
    """
    hub = _hub()
    async with running_hub(hub) as (_, uri), connect(uri) as observer, connect(uri) as next_one:
        await _register(observer, sender="OBSERVER")
        await _register_and_end(uri, takeover=True, lease=True)
        await until(lambda: len(hub.clients.connected_clients) == 2)
        assert NAME not in hub.clients.agent_sockets
        assert NAME not in hub.clients.socket_agent.values()
        assert not hub.clients.ownership.is_leased(NAME)
        await _register(next_one, lease=True)
        assert await _verdict(next_one) == "held"
        assert await _told(observer) == ["joined", "left", "joined"]


async def test_a_connection_that_has_ended_evicts_no_live_holder() -> None:
    async with running_hub(_hub()) as (hub, uri), connect(uri) as holder:
        await _register(holder)
        live = await _held(hub)
        await _register_and_end(uri, takeover=True)
        await until(lambda: len(hub.clients.connected_clients) == 1)
        assert hub.clients.agent_sockets[NAME] is live
        assert await _verdict(holder) == "held"


async def test_a_signed_takeover_that_has_ended_binds_no_name_to_its_key(tmp_path: Path) -> None:
    """The hub refuses the takeover, so the holder without a key keeps the name for good."""
    async with running_hub(_pinning_hub(tmp_path)) as (hub, uri), connect(uri) as back:
        holder = await connect(uri)
        await _register(holder)
        await _held(hub)
        await _register_and_end(uri, **_proof(tmp_path, takeover=True))
        await until(lambda: len(hub.clients.connected_clients) == 2)
        assert hub.identity_pins.pinned(NAME) is None
        await holder.close()
        await _register(back)
        assert await _verdict(back) == "held"


async def test_a_signed_claim_that_ends_while_an_ended_holder_leaves_binds_no_name(
    tmp_path: Path,
) -> None:
    """Holder and claimant have both ended; the next client without a key gets the name."""
    async with running_hub(_pinning_hub(tmp_path)) as (hub, uri), connect(uri) as back:
        holder = await connect(uri)
        await _register(holder)
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            await send_json(holder, type="claim", sender=NAME, task_id="T1")
            await holder.close()
            await until(lambda: has_ended(former))
            async with connect(uri) as ended:
                await send_json(ended, **_proof(tmp_path))
            await until(lambda: bool(hub.clients.undecided_claims(NAME)))
            assert hub.identity_pins.pinned(NAME) is None
            go_on()
        await until(lambda: len(hub.clients.connected_clients) == 1)
        await _register(back)
        assert await _verdict(back) == "held"


async def test_a_claim_without_a_proof_ends_when_the_name_gets_its_first_key(
    tmp_path: Path,
) -> None:
    """The unproven claim came first and waits; the owner of the key gets the name."""
    hub = _pinning_hub(tmp_path)
    async with running_hub(hub) as (_, uri), connect(uri) as stranger, connect(uri) as owner:
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            await _claim(hub, stranger, takeover=True)
            await _claim(hub, owner, **_proof(tmp_path))
            assert hub.identity_pins.pinned(NAME) is not None
            go_on()
            await read_until_type(stranger, "name_conflict")
            assert await _verdict(owner) == "held"


async def test_an_unproven_claim_on_the_release_connection_ends_with_the_first_key_too(
    tmp_path: Path,
) -> None:
    """The release connection of a seat with a key has to prove that key."""
    hub, side = _pinning_hub(tmp_path), release_connection_name(NAME)
    async with running_hub(hub) as (_, uri), connect(uri) as stranger, connect(uri) as owner:
        first = await connect(uri)
        await _register(first, sender=side)
        former = await _held(hub, side)
        async with slow_disk(hub) as go_on:
            await send_json(first, type="release", sender=side, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            await _claim(hub, stranger, sender=side)
            await _register(owner, **_proof(tmp_path))
            await until(lambda: hub.identity_pins.pinned(NAME) is not None)
            go_on()
            await until(lambda: not hub.clients.undecided_claims(side))
            assert side not in hub.clients.agent_sockets
            assert await _verdict(owner) == "held"


@pytest.mark.parametrize("key", [None, "another-machine", "the-same-machine"])
async def test_the_first_key_ends_an_open_release_connection_that_nobody_could_judge(
    tmp_path: Path, key: str | None
) -> None:
    """Whatever it showed was compared with nothing; the seat's own one signs in again."""
    hub, side = _pinning_hub(tmp_path), release_connection_name(NAME)
    seat = tmp_path / "the-same-machine"
    shown = {} if key is None else _proof(tmp_path / key, sender=side)
    async with running_hub(hub) as (_, uri), connect(uri) as early, connect(uri) as owner:
        await _register(early, **{"sender": side, **shown})
        former = await _held(hub, side)
        await _register(owner, **_proof(seat))
        assert await _verdict(owner) == "held"
        assert former not in hub.clients.agent_sockets.values()
        async with asyncio.timeout(HANG_GUARD_SECONDS):
            await early.wait_closed()
        assert (early.close_code, early.close_reason) == (4013, "identity proof required")
        async with connect(uri) as again:
            await _register(again, **_proof(seat, sender=side, nonce="nonce-of-the-side"))
            assert await _held(hub, side) is not former


async def test_a_release_connection_that_answers_no_close_holds_up_no_first_key(
    tmp_path: Path,
) -> None:
    """The hub would wait for its answer longer than this test may last.

    The closing leaves nothing behind when it ends, in a hub that runs for months.
    """
    hub, side = _pinning_hub(tmp_path), release_connection_name(NAME)
    hub.shutdown_close_timeout = 4 * HANG_GUARD_SECONDS
    async with running_hub(hub) as (_, uri), connect(uri) as early, connect(uri) as owner:
        await _register(early, sender=side)
        await _held(hub, side)
        early.transport.pause_reading()
        try:
            await _register(owner, **_proof(tmp_path))
            assert await _verdict(owner) == "held"
            assert side not in hub.clients.agent_sockets
            (closing,) = map(weakref.ref, _closings())
        finally:
            early.transport.resume_reading()
        async with asyncio.timeout(HANG_GUARD_SECONDS):
            await early.wait_closed()
        assert early.close_code == 4013
        await until(lambda: closing() is None)


async def test_the_end_of_the_open_closings_is_waited_for(tmp_path: Path) -> None:
    """A caller that goes on at once would leave a closing to a loop that is going away."""
    hub, side = _pinning_hub(tmp_path), release_connection_name(NAME)
    hub.shutdown_close_timeout = 4 * HANG_GUARD_SECONDS
    async with running_hub(hub) as (_, uri), connect(uri) as early, connect(uri) as owner:
        await _register(early, sender=side)
        await _held(hub, side)
        early.transport.pause_reading()
        try:
            await _register(owner, **_proof(tmp_path))
            assert await _verdict(owner) == "held"
            (closing,) = _closings()
            await hub.clients.end_detached()
            assert closing.cancelled()
        finally:
            early.transport.resume_reading()


async def test_a_first_key_without_a_release_connection_closes_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Most seats get their first key while nobody holds the name of their release connection."""
    caplog.set_level(logging.DEBUG, logger="synapse.hub")
    async with running_hub(_pinning_hub(tmp_path)) as (_, uri), connect(uri) as owner:
        await _register(owner, **_proof(tmp_path))
        assert await _verdict(owner) == "held"
        assert not _closings()
    assert "WebSocket close failed" not in caplog.text


async def test_a_takeover_leaves_its_reason_with_the_connection_that_lost_the_name() -> None:
    """Whoever closes that connection first, the client learns that it was superseded."""
    async with running_hub(_hub()) as (hub, uri), connect(uri) as former, connect(uri) as taker:
        await _register(former)
        held = await _held(hub)
        former.transport.pause_reading()
        try:
            await send_json(taker, type="heartbeat", sender=NAME, takeover=True)
            await until(lambda: hub.clients.agent_sockets[NAME] is not held)
            assert hub.clients.ending_of(held) == SUPERSEDED
        finally:
            former.transport.resume_reading()
        await former.wait_closed()
        assert (former.close_code, former.close_reason) == SUPERSEDED


async def test_a_release_connection_that_is_being_closed_ends_no_claim(tmp_path: Path) -> None:
    """Its release reaches the hub after the first key and before the close is over."""
    hub, side = _pinning_hub(tmp_path), release_connection_name(NAME)
    hub.shutdown_close_timeout = 4 * HANG_GUARD_SECONDS
    async with running_hub(hub) as (_, uri), connect(uri) as early, connect(uri) as owner:
        await _register(early, sender=side)
        await _held(hub, side)
        assert hub.state.claim(NAME, "WAITS", git=ON_COMMIT)[0]
        early.transport.pause_reading()
        try:
            await _register(owner, **_proof(tmp_path))
            assert await _verdict(owner) == "held"
            pending = len(_closings())
            await send_json(early, type="release", sender=side, task_id="WAITS", trigger="commit")
        finally:
            early.transport.resume_reading()
        await until(lambda: early.state is State.CLOSED or "WAITS" not in hub.state.claims)
        assert "WAITS" in hub.state.claims
        assert pending == 1
        await until(lambda: not _closings())
        assert await _verdict(owner) == "held"
        assert "WAITS" in hub.state.claims


async def test_a_proven_release_connection_outlasts_a_later_sign_in(tmp_path: Path) -> None:
    """Only the first key ends what was open before it; the seat comes back with the same one."""
    hub, side = _pinning_hub(tmp_path), release_connection_name(NAME)
    async with running_hub(hub) as (_, uri), connect(uri) as releasing:
        async with connect(uri) as owner:
            await _register(owner, **_proof(tmp_path))
            assert await _verdict(owner) == "held"
        await _register(releasing, **_proof(tmp_path, sender=side, nonce="nonce-of-the-side"))
        proven = await _held(hub, side)
        async with connect(uri) as again:
            await _register(again, **_proof(tmp_path, nonce="nonce-of-the-return"))
            assert await _verdict(again) == "held"
            assert hub.clients.agent_sockets[side] is proven
            assert hub.state.claim(NAME, "ENDS", git=ON_COMMIT)[0]
            await send_json(
                releasing, type="release", sender=side, task_id="ENDS", trigger="commit"
            )
            await until(lambda: "ENDS" not in hub.state.claims)


async def test_a_hub_that_is_stopped_twice_leaves_no_closing_behind(tmp_path: Path) -> None:
    """The first stop waits for the client that answers nothing, the second one does not."""
    hub, side = _pinning_hub(tmp_path), release_connection_name(NAME)
    hub.shutdown_close_timeout = 4 * HANG_GUARD_SECONDS
    serving = asyncio.create_task(hub.serve("127.0.0.1", 0))
    host, port = await hub.wait_until_serving(HANG_GUARD_SECONDS)
    uri = f"ws://{host}:{port}"
    async with connect(uri) as early, connect(uri) as owner:
        await _register(early, sender=side)
        await _held(hub, side)
        early.transport.pause_reading()
        try:
            await _register(owner, **_proof(tmp_path))
            assert await _verdict(owner) == "held"
            (closing,) = _closings()
            serving.cancel()
            await owner.wait_closed()
            assert not serving.done() and _closings()
            serving.cancel()
            await asyncio.wait({serving}, timeout=HANG_GUARD_SECONDS)
            assert serving.cancelled() and not _closings()
            # Ended by the second stop, not by a client that came to an end after all.
            assert closing.cancelled()
        finally:
            early.transport.resume_reading()


async def test_a_claim_that_has_the_name_is_out_of_reach_of_a_later_refusal() -> None:
    """The former connection does not answer its close, so the takeover is not over yet."""
    async with (
        running_hub(_hub()) as (hub, uri),
        connect(uri) as former,
        connect(uri) as back,
    ):
        await _register(former)
        held = await _held(hub)
        former.transport.pause_reading()
        await _register(back, takeover=True)
        await until(lambda: hub.clients.agent_sockets[NAME] is not held)
        hub.clients.revoke_claims(NAME)
        assert not hub.clients.is_spent(hub.clients.agent_sockets[NAME])
        former.transport.resume_reading()
        assert await _verdict(back) == "held"


def test_a_claim_waits_less_than_a_waiter_does() -> None:
    """Else the waiter has given up when its claim is decided, and its seat has none."""
    parser = argparse.ArgumentParser()
    add_parsers(parser.add_subparsers())
    patience = parser.parse_args(["wait", "--name", NAME]).ready_timeout
    assert DEPARTURE_STEPS * DEPARTURE_STEP_SECONDS <= 0.7 * patience


async def test_two_attempts_of_one_client_wait_for_each_other() -> None:
    """The first attempt gave up while it waited; the second one gets the name."""
    async with running_hub(_hub()) as (hub, uri), connect(uri) as second:
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            given_up = await connect(uri)
            await _claim(hub, given_up)
            await _claim(hub, second)
            await given_up.close()
            go_on()
            assert await _verdict(second) == "held"


async def test_a_connection_that_does_not_come_to_its_end_is_a_conflict_as_before() -> None:
    async with running_hub(_hub()) as (hub, uri), connect(uri) as back:
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub):
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            await _claim(hub, back)
            refusal = await read_until_type(back, "name_conflict")
            assert refusal["target"] == NAME


@pytest.mark.parametrize("takeover", [False, True], ids=["claim", "takeover"])
@pytest.mark.parametrize("left_first", [False, True], ids=["revoked", "left, then revoked"])
async def test_a_name_revoked_during_the_wait_has_to_be_proven_again(
    left_first: bool, takeover: bool
) -> None:
    """The claim was proven before the revocation, so it must not get the name after it."""
    async with running_hub(_hub()) as (hub, uri), connect(uri) as back:
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub):
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            await _claim(hub, back, takeover=takeover)
            if left_first:
                hub.clients.drop_client(former)
            assert hub.clients.revoke_name(NAME) is (None if left_first else former)
            await read_until_type(back, "name_conflict")
        await back.wait_closed()
        assert back.close_code == 4009
        assert NAME not in hub.clients.agent_sockets
        assert NAME not in hub.clients.socket_agent.values()


async def test_a_name_claimed_anew_after_its_revocation_is_not_taken_by_the_old_claim() -> None:
    async with running_hub(_hub()) as (hub, uri), connect(uri) as old, connect(uri) as new:
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            await _claim(hub, old, takeover=True)
            hub.clients.revoke_name(NAME)
            await _register(new)
            await read_until_type(old, "name_conflict")
            go_on()
            assert await _verdict(new) == "held"


async def test_a_revocation_leaves_the_waiting_claim_on_another_name_alone() -> None:
    async with running_hub(_hub()) as (hub, uri), connect(uri) as back, connect(uri) as other:
        first, second = await connect(uri), await connect(uri)
        await _register(first)
        await _register(second, sender=OTHER)
        holders = [await _held(hub), await _held(hub, OTHER)]
        async with slow_disk(hub) as go_on:
            for ended, name in ((first, NAME), (second, OTHER)):
                await send_json(ended, type="claim", sender=name, task_id=name)
                await ended.close()
            await until(lambda: all(has_ended(holder) for holder in holders))
            await _claim(hub, back)
            await _claim(hub, other, sender=OTHER)
            hub.clients.revoke_name(NAME)
            await read_until_type(back, "name_conflict")
            go_on()
            assert await _verdict(other, OTHER) == "held"
        assert hub.state.claims[OTHER].owner == OTHER
        assert NAME not in hub.clients.agent_sockets


async def test_a_leased_name_stays_behind_its_token_when_its_holder_has_ended() -> None:
    async with running_hub(_hub()) as (hub, uri), connect(uri) as stranger, connect(uri) as back:
        first = await connect(uri)
        await _register(first, lease=True)
        lease = (await read_until_type(first, "lease_granted"))["owner_lease"]
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            await _claim(hub, stranger)
            go_on()
            await read_until_type(stranger, "name_conflict")
            await stranger.wait_closed()
            assert stranger.close_code == 4016
        assert NAME not in hub.clients.agent_sockets
        await _register(back, owner_lease=lease)
        assert await _verdict(back) == "held"


async def test_the_lease_runs_out_after_a_departure_that_was_waited_for() -> None:
    """The former holder leaves as after any other disconnect, so its lease time starts."""
    hub = _hub(lease_offline_ttl=0.0)
    async with running_hub(hub) as (_, uri), connect(uri) as other:
        first = await connect(uri)
        await _register(first, lease=True)
        await read_until_type(first, "lease_granted")
        former = await _held(hub)
        async with slow_disk(hub) as go_on:
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            await _claim(hub, other)
            go_on()
            assert await _verdict(other) == "held"


@requires_unread_reset
async def test_an_end_the_hub_has_not_seen_is_a_conflict_until_the_queue_is_empty() -> None:
    async with running_hub(_hub()) as (hub, uri), connect(uri) as early:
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


async def test_a_name_has_one_connection_before_its_registration_is_complete() -> None:
    async with running_hub(_hub()) as (hub, uri), connect(uri) as first, connect(uri) as second:
        async with slow_disk(hub) as go_on:
            await _register(first)
            holder = await _held(hub)
            await _register(second)
            await read_until_type(second, "name_conflict")
            assert hub.clients.agent_sockets[NAME] is holder
            assert list(hub.clients.socket_agent.values()) == [NAME]
            go_on()
            assert await _verdict(first) == "held"


async def test_a_name_revoked_before_its_registration_is_complete_is_gone() -> None:
    async with running_hub(_hub()) as (hub, uri), connect(uri) as claimant:
        async with slow_disk(hub):
            await _register(claimant)
            holder = await _held(hub)
            assert hub.clients.revoke_name(NAME) is holder
        await claimant.wait_closed()
        assert claimant.close_code == 4010
        assert NAME not in hub.clients.agent_sockets
        assert NAME not in hub.clients.socket_agent.values()


async def _presence(observer: ClientConnection, *, up_to: str) -> list[str]:
    """Return what the hub told about the name until ``up_to`` came, that included."""
    told: list[str] = []
    while up_to not in told:
        update = await read_until_type(observer, "presence_update")
        if update["agent"] == NAME:
            told.append(str(update["event"]))
    return told


async def test_a_takeover_during_a_registration_announces_the_name_once() -> None:
    async with (
        running_hub(_hub()) as (hub, uri),
        connect(uri) as observer,
        connect(uri) as first,
        connect(uri) as second,
    ):
        await _register(observer, sender="OBSERVER")
        async with slow_disk(hub) as go_on:
            await _register(first)
            await _held(hub)
            await _register(second, takeover=True)
            await first.wait_closed()
            assert first.close_code == 4010
            go_on()
            assert await _verdict(second) == "held"
        await second.close()
        assert await _presence(observer, up_to="left") == ["joined", "left"]


async def test_a_connection_that_ends_during_its_registration_leaves_like_any_other() -> None:
    """Others hear that the name came and went, and its lease begins to run out."""
    hub = _hub(lease_offline_ttl=0.0)
    async with running_hub(hub) as (_, uri), connect(uri) as observer, connect(uri) as next_one:
        await _register(observer, sender="OBSERVER")
        async with slow_disk(hub):
            ended = await connect(uri)
            await _register(ended, lease=True)
            holder = await _held(hub)
            await ended.close()
            await until(lambda: has_ended(holder))
        await until(lambda: NAME not in hub.clients.agent_sockets)
        await _register(next_one)
        assert await _verdict(next_one) == "held"
        assert await _told(observer) == ["joined", "left", "joined"]


async def test_a_live_holder_is_refused_at_once() -> None:
    async with running_hub(_hub()) as (hub, uri), connect(uri) as first, connect(uri) as other:
        await _register(first)
        former = await _held(hub)
        async with slow_disk(hub):
            await _register(other)
            await read_until_type(other, "name_conflict")
            assert hub.clients.agent_sockets[NAME] is former


async def test_a_hub_that_stood_still_has_used_up_one_step_only() -> None:
    departures: Departures = {}
    held_by: list[object] = [object()]
    asked: list[bool] = []

    def ended_holder() -> object | None:
        asked.append(bool(held_by))
        return held_by[0] if held_by else None

    waiting = asyncio.create_task(ended_holder_left(departures, ended_holder, step=0.02, steps=3))
    await asyncio.sleep(0)
    time.sleep(0.2)  # the whole hub stands still for longer than all three steps
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    settle_departure(departures, held_by.pop())
    assert await waiting is True
    assert asked[-1] is False  # the wait ended because the holder left, not by its steps


async def test_a_wait_ends_after_its_steps_and_settling_nobody_is_harmless() -> None:
    departures: Departures = {}
    holder = object()
    asked: list[object] = []

    def ended_holder() -> object:
        asked.append(holder)
        return holder

    assert await ended_holder_left(departures, ended_holder, step=0.001, steps=3) is True
    assert len(asked) == 3
    settle_departure(departures, holder)
    assert departures == {}
    settle_departure(departures, holder)
    assert departures == {}


async def test_ended_holders_in_turn_share_the_steps_of_one_wait() -> None:
    departures: Departures = {}
    holders = [object() for _ in range(5)]
    waited_for: list[object] = []

    def ended_holder() -> object:
        waited_for.append(holders[len(waited_for)])
        asyncio.get_running_loop().call_soon(settle_departure, departures, waited_for[-1])
        return waited_for[-1]

    await ended_holder_left(departures, ended_holder, step=HANG_GUARD_SECONDS, steps=3)
    assert waited_for == holders[:3]


async def test_a_name_that_nobody_ended_holds_is_not_waited_for() -> None:
    assert await ended_holder_left({}, lambda: None) is False
