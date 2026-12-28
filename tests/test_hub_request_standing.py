# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a request that waits for its turn loses it with its name

"""A waiting request changes nothing once its connection has lost the name.

State changes run one after the other, and each waits for its journal write. A request
has passed the check of its name when it joins this queue. The tests give a real hub slow
writes: the request passes the check after one of them, and its connection loses the name
during the next one.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from websockets.asyncio.client import ClientConnection, connect

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import SlowWrite, read_until_type, running_hub, send_json, until
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.state_models import TaskClaim

NAME = "PROJ/builder"
KEYED = {"idem_key": "once"}


def _hub(path: Path) -> SynapseHub:
    """Return a hub with a journal that never closes a connection for being slow."""
    return SynapseHub(
        hub_id="syn-test", auth_timeout=HANG_GUARD_SECONDS, journal=EventStore(path / "hub.db")
    )


async def _ask(websocket: ClientConnection, **frame: object) -> None:
    await send_json(websocket, **{"sender": NAME, **frame})


async def _hold_task(websocket: ClientConnection, task_id: str) -> None:
    await _ask(websocket, type="claim", task_id=task_id)
    await read_until_type(websocket, "claim_granted")


@contextlib.asynccontextmanager
async def _waiting(
    hub: SynapseHub,
    websocket: ClientConnection,
    caplog: pytest.LogCaptureFixture,
    **frame: object,
) -> AsyncIterator[None]:
    """Hold ``frame`` in the queue of the state changes, past the check of its name.

    The hub logs a request once it has passed the check, and joins the queue with it in
    the same turn. A write that was in the queue before that is therefore still ahead.
    """
    writes = [SlowWrite(hub)]
    await until(writes[-1].began.is_set)
    caplog.clear()
    await _ask(websocket, **frame)
    try:
        while f"({frame['type']})" not in caplog.text:
            writes.append(SlowWrite(hub))
            await asyncio.sleep(0)
            writes[-2].end.set()
            await until(writes[-1].began.is_set)
        yield
    finally:
        for write in writes:
            write.end.set()
        # The queue is first come, first served, and a claim has two turns in it: one to
        # free abandoned tasks, one of its own. Both are over after these two.
        for _turn in range(2):
            await hub.state_mutations.run(hub.state, lambda _state: None)
        await asyncio.gather(*(write.done for write in writes))


async def _lose(hub: SynapseHub, successor: ClientConnection, how: str) -> None:
    """Take the name away from the connection that holds it."""
    if how == "revoked":
        hub.clients.revoke_name(NAME)
        return
    holder = hub.clients.agent_sockets[NAME]
    await _ask(successor, type="heartbeat", takeover=True)
    await until(lambda: hub.clients.agent_sockets.get(NAME) is not holder)


@pytest.fixture(autouse=True)
def _hub_log(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="synapse.hub")


@pytest.mark.parametrize("how", ["revoked", "taken over"])
@pytest.mark.parametrize("key", [{}, KEYED], ids=["plain", "keyed"])
@pytest.mark.parametrize(
    "frame",
    [
        {"type": "claim", "task_id": "T-NEW"},
        {"type": "release", "task_id": "T-HELD"},
        {"type": "ledger_task", "task_id": "T-PLAN", "title": "a plan"},
    ],
    ids=lambda frame: str(frame["type"]),
)
async def test_a_waiting_request_ends_with_the_name_of_its_connection(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    frame: dict[str, str],
    key: dict[str, str],
    how: str,
) -> None:
    async with (
        running_hub(_hub(tmp_path)) as (hub, uri),
        connect(uri) as seat,
        connect(uri) as successor,
    ):
        await _hold_task(seat, "T-HELD")
        assert hub.journal is not None
        before = [event.kind for event in hub.journal.iter_events()]
        async with _waiting(hub, seat, caplog, **frame, **key):
            await _lose(hub, successor, how)
        assert set(hub.state.claims) == {"T-HELD"}
        assert hub.blackboard.tasks == {}
        assert [event.kind for event in hub.journal.iter_events()] == before


async def test_a_request_that_keeps_its_name_waits_and_is_carried_out(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    async with running_hub(_hub(tmp_path)) as (hub, uri), connect(uri) as seat:
        await _hold_task(seat, "T-HELD")
        async with _waiting(hub, seat, caplog, type="claim", task_id="T-NEW"):
            assert set(hub.state.claims) == {"T-HELD"}
        await read_until_type(seat, "claim_granted")
        assert set(hub.state.claims) == {"T-HELD", "T-NEW"}


async def test_the_hub_still_frees_an_abandoned_task_that_the_refused_request_found(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A claim request first frees abandoned tasks; that change belongs to the hub."""
    async with (
        running_hub(_hub(tmp_path)) as (hub, uri),
        connect(uri) as seat,
        connect(uri) as successor,
    ):
        await _hold_task(seat, "T-HELD")
        presence = hub.claim_holders
        presence.window = 0.0
        presence.started_at = presence.clock() - 50.0
        hub.state.claims["T-LEFT"] = TaskClaim(
            task_id="T-LEFT",
            owner="PROJ/gone",
            note="",
            claimed_at=0.0,
            lease_expires_at=hub.state.claims["T-HELD"].lease_expires_at,
        )
        async with _waiting(hub, seat, caplog, type="claim", task_id="T-NEW"):
            await _lose(hub, successor, "taken over")
        assert set(hub.state.claims) == {"T-HELD"}
