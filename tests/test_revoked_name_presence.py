# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — What others hear about a name whose key was revoked

"""A revoked name leaves once, with the connection that held it, and only if it was online."""

from __future__ import annotations

import asyncio
import json

import pytest
from websockets.asyncio.client import ClientConnection, connect

from hub_e2e_helpers import running_hub, send_json, slow_disk, until
from synapse_channel.core.name_departure import has_ended
from test_hub_name_departure import NAME, _claim, _held, _hub, _register, _told


async def _heard(observer: ClientConnection) -> list[str]:
    """Return what reached ``OBSERVER`` about the name, without a question to the busy hub."""
    heard: list[str] = []
    await (await observer.ping())
    while True:
        try:
            async with asyncio.timeout(0.5):
                frame = json.loads(await observer.recv())
        except TimeoutError:
            return heard
        if frame["type"] == "presence_update" and frame["agent"] == NAME:
            heard.append(str(frame["event"]))


async def test_a_name_revoked_before_it_was_announced_is_not_reported_as_left() -> None:
    async with (
        running_hub(_hub()) as (hub, uri),
        connect(uri) as observer,
        connect(uri) as claimant,
    ):
        await _register(observer, sender="OBSERVER")
        async with slow_disk(hub):
            await _register(claimant)
            holder = await _held(hub)
            assert hub.clients.revoke_name(NAME) is holder
            await claimant.close()
        await until(lambda: holder not in hub.clients.connected_clients)
        assert await _told(observer) == []


@pytest.mark.parametrize("takeover", [False, True], ids=["claim", "takeover"])
async def test_a_refused_claim_does_not_report_the_revoked_holder_as_left(takeover: bool) -> None:
    """The claim ends first; the connection that held the name still handles its last frames."""
    async with (
        running_hub(_hub()) as (hub, uri),
        connect(uri) as observer,
        connect(uri) as back,
    ):
        await _register(observer, sender="OBSERVER")
        first = await connect(uri)
        await _register(first)
        former = await _held(hub)
        assert await _told(observer) == ["joined"]
        async with slow_disk(hub):
            await send_json(first, type="claim", sender=NAME, task_id="T1")
            await first.close()
            await until(lambda: has_ended(former))
            await _claim(hub, back, takeover=takeover)
            (claimant,) = hub.clients.undecided_claims(NAME)
            assert hub.clients.revoke_name(NAME) is former
            await back.wait_closed()
            await until(lambda: claimant not in hub.clients.connected_clients)
            assert await _heard(observer) == []
            assert former in hub.clients.connected_clients
        await until(lambda: former not in hub.clients.connected_clients)
        assert await _told(observer) == ["left"]
