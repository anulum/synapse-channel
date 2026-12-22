# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for operator writes whose answer comes late
"""An operator write must never read as lost when the hub has recorded it."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from cli_e2e_helpers import HANG_GUARD_SECONDS
from dashboard_helpers import own_origin
from hub_e2e_helpers import running_hub
from slow_link_helpers import SlowLink, slow_link
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.protocol import MessageType
from synapse_channel.dashboard import start_dashboard_server
from synapse_channel.dashboard_operator import MAY_BE_RECORDED, UNCONFIRMED, OperatorRelay

_READ_WAIT = 2.0
"""How long the dashboard waits for a read, its default."""
_TASK = "LATE-1"


@asynccontextmanager
async def _declaration() -> AsyncIterator[
    tuple[SynapseHub, SlowLink, asyncio.Task[tuple[int, dict[str, object]]]]
]:
    """Declare a task through a dashboard and stop the hub's confirmation on its way."""
    async with running_hub() as (hub, uri), slow_link(urlsplit(uri).port or 0) as (link, port):
        link.marker = _TASK.encode()
        link.open.clear()
        server = start_dashboard_server(
            host="127.0.0.1",
            port=0,
            uri=f"ws://127.0.0.1:{port}",
            name="DASH",
            token=None,
            ready_timeout=HANG_GUARD_SECONDS,
            response_timeout=_READ_WAIT,
            refresh_seconds=5,
            allow_non_loopback=False,
            operator=True,
            dashboard_token="op-token",
        )
        url = server.url("/task")

        def post() -> tuple[int, dict[str, object]]:
            headers = {
                "Content-Type": "application/json",
                "Origin": own_origin(url),
                "Authorization": "Bearer op-token",
            }
            body = json.dumps({"id": _TASK, "title": "answered late"}).encode()
            request = Request(url, data=body, headers=headers, method="POST")
            try:
                with urlopen(request, timeout=HANG_GUARD_SECONDS) as response:
                    return response.status, json.loads(response.read())
            except HTTPError as refused:
                with refused:
                    return refused.code, json.loads(refused.read())

        posted = asyncio.create_task(asyncio.to_thread(post))
        try:
            await asyncio.wait_for(link.reached.wait(), HANG_GUARD_SECONDS)
            assert _TASK in hub.blackboard.tasks
            yield hub, link, posted
        finally:
            link.open.set()
            await posted
            server.close()


async def test_a_write_waits_longer_than_a_read_for_its_answer() -> None:
    async with _declaration() as (_hub, link, posted):
        await asyncio.sleep(_READ_WAIT + 1.0)
        assert not posted.done(), posted.result()
        link.open.set()
        status, document = await posted
    assert (status, document["status"], document["ok"]) == (200, "accepted", True)


async def test_a_write_without_an_answer_is_unconfirmed_and_not_lost() -> None:
    async with _declaration() as (hub, _link, posted):
        status, document = await posted
        assert hub.blackboard.tasks[_TASK].title == "answered late"
    assert (status, document["status"], document["ok"]) == (504, UNCONFIRMED, False)
    assert str(document["detail"]).endswith(MAY_BE_RECORDED)


class _CutOff(SynapseAgent):
    """A client whose connection starts to close just before it writes a chat message."""

    async def send_message(self, msg_type: str, **fields: Any) -> None:
        if msg_type != MessageType.CHAT or self.connection is None:
            await super().send_message(msg_type, **fields)
            return
        closing = asyncio.create_task(self.connection.close())
        await asyncio.sleep(0)
        try:
            await super().send_message(msg_type, **fields)
        finally:
            await closing


async def test_a_connection_that_closes_during_the_write_is_unconfirmed() -> None:
    async with running_hub() as (_hub, uri):
        relay = OperatorRelay(uri=uri, operator_name="operator:cut", agent_factory=_CutOff)
        outcome = await relay.relay_message("all", "hello")
    assert outcome.status == UNCONFIRMED
    assert "the connection closed during the write" in outcome.detail
    assert outcome.detail.endswith(MAY_BE_RECORDED)
