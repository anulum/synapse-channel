# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for a release sidecar on an evicted connection
"""A connection that lost its name keeps nothing of what its former token had proven."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import Callable
from functools import partial
from pathlib import Path

import pytest
from websockets.asyncio.client import ClientConnection, connect
from websockets.client import ClientProtocol
from websockets.exceptions import ConnectionClosed
from websockets.protocol import State
from websockets.uri import parse_uri

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import read_until_type, running_hub, send_json
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore

_OWN_NAMES = [f"P/x{number}" for number in range(12)]
_TOKENS = {"victim-secret": ["P/victim"], "own-secret": _OWN_NAMES, "shared-secret": []}
_DROPPED = "frame dropped sender=P/victim-release"


async def _until(done: Callable[[], bool]) -> None:
    """Wait until the hub has come to the state that ``done`` describes."""
    deadline = time.monotonic() + HANG_GUARD_SECONDS
    while not done():
        assert time.monotonic() < deadline, "the hub did not come to the expected state"
        await asyncio.sleep(0.01)


def _logged(caplog: pytest.LogCaptureFixture, text: str) -> bool:
    """Return whether the hub has written ``text`` to its log."""
    return text in caplog.text


async def _join(
    websocket: ClientConnection, name: str, token: str, task: str, *, lease: bool = False
) -> None:
    """Register ``name`` and claim ``task``, so that the hub is past the admission."""
    seat = {"sender": name, "token": token}
    await send_json(websocket, **seat, type="heartbeat", lease=lease)
    await read_until_type(websocket, "welcome")
    await send_json(websocket, **seat, type="claim", task_id=task, paths=[task])
    await read_until_type(websocket, "claim_granted")


async def _take_over_and_leave(uri: str, name: str) -> None:
    """Take over ``name`` with a lease and end the connection in the same write."""
    protocol = ClientProtocol(parse_uri(uri))
    reader, writer = await asyncio.open_connection(protocol.uri.host, protocol.uri.port)
    protocol.send_request(protocol.connect())
    writer.writelines(protocol.data_to_send())
    while protocol.state is not State.OPEN:
        protocol.receive_data(await reader.read(4096))
    own = {"sender": name, "token": "own-secret"}
    frame = {**own, "type": "heartbeat", "takeover": True, "lease": True}
    protocol.send_text(json.dumps(frame).encode())
    protocol.send_close(1000)
    writer.writelines(protocol.data_to_send())
    await reader.read()  # until the hub ends the connection
    writer.close()


async def _release_as_the_victim(hub: SynapseHub, uri: str, own_name: str, turns: int) -> None:
    """Take over an own name, and use the evicted connection as the victim's sidecar.

    The evicted connection sends the release ``turns`` turns of the event loop
    after the takeover, so that one of the attempts meets the hub while it still
    answers the new holder and has not closed the evicted connection.
    """
    async with connect(uri) as evicted, connect(uri) as holder:
        await _join(evicted, own_name, "own-secret", f"claim of {own_name}")
        own = {"sender": own_name, "token": "own-secret"}
        await send_json(holder, **own, type="heartbeat", takeover=True, lease=True)
        for _ in range(turns):
            await asyncio.sleep(0)
        release = {"sender": "P/victim-release", "type": "release", "task_id": "T"}
        with contextlib.suppress(ConnectionClosed):
            await send_json(evicted, **release, token="shared-secret")
        await read_until_type(holder, "welcome")
    await _until(lambda: len(hub.clients.connected_clients) == 1)  # the victim's


async def test_a_connection_that_lost_its_name_never_acts_under_another(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """What the first token had proven does not release the claim of another seat."""
    caplog.set_level("INFO", logger="synapse.hub")
    with EventStore(tmp_path / "hub.db") as journal:
        hub = SynapseHub(journal=journal, authenticator=TokenAuthenticator(_TOKENS))
        async with running_hub(hub) as (_, uri), connect(uri) as victim:
            await _join(victim, "P/victim", "victim-secret", "T", lease=True)
            for number, own_name in enumerate(_OWN_NAMES):
                await _release_as_the_victim(hub, uri, own_name, turns=number % 3)
                if _logged(caplog, _DROPPED):
                    break
            kinds = [event.kind for event in journal.read_all()]
            assert EventKind.RELEASE not in kinds
            assert hub.state.claims["T"].owner == "P/victim"
            assert _logged(caplog, _DROPPED), "no attempt met the hub in time"


async def test_a_connection_whose_name_was_revoked_registers_under_no_other(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A reclaim ends the right of the old connection; a new one takes the name at once."""
    caplog.set_level("INFO", logger="synapse.hub")
    hub = SynapseHub(authenticator=TokenAuthenticator(_TOKENS))
    async with running_hub(hub) as (_, uri):
        async with connect(uri) as revoked:
            await _join(revoked, "P/x0", "own-secret", "T")
            lost = hub.clients.revoke_name("P/x0")
            assert lost is not None and hub.clients.is_spent(lost)

            for name, shown in {
                "P/x1": "P/x1 ",
                "P/x0": "P/x0 ",
                "P/x2\n\x1b[2Jforged": r"P/x2\n\x1b[2Jforged ",
                "x" * 9000: "x" * 256 + "… (9000 characters) ",
                "y" * 256: "y" * 256 + " ",
            }.items():
                await send_json(revoked, sender=name, type="heartbeat", token="own-secret")
                await _until(partial(_logged, caplog, f"frame dropped sender={shown}"))
                assert hub.clients.agent_sockets == {}

            async with connect(uri) as successor:
                await send_json(successor, sender="P/x0", type="heartbeat", token="own-secret")
                await read_until_type(successor, "welcome")
        await _until(lambda: not hub.clients.connected_clients)
        assert not hub.clients.is_spent(lost)


async def test_a_takeover_whose_sender_left_at_once_takes_no_name() -> None:
    """The end comes with the claim, so the live holder keeps its name and its connection."""
    hub = SynapseHub(authenticator=TokenAuthenticator(_TOKENS))
    async with running_hub(hub) as (_, uri), connect(uri) as holder:
        await _join(holder, "P/x0", "own-secret", "T")
        await _take_over_and_leave(uri, "P/x0")
        await _until(lambda: len(hub.clients.connected_clients) == 1)

        seat = {"sender": "P/x0", "token": "own-secret"}
        await send_json(holder, **seat, type="claim", task_id="T2", paths=["T2"])
        await read_until_type(holder, "claim_granted")
        assert not hub.clients.ownership.is_leased("P/x0")
        assert hub.state.claims["T2"].owner == "P/x0"
