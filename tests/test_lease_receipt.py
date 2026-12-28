# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a lease whose token nobody received locks nothing
"""A client that dies before it has its lease token leaves its name free.

Each test runs a real hub. Its client speaks the WebSocket protocol by hand, because a
ready-made client answers every ping by itself, and here it matters which one was the last.
The last test kills a real process while it stores its token.
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import pytest
from websockets.asyncio.client import ClientConnection, connect
from websockets.client import ClientProtocol
from websockets.frames import Frame, Opcode
from websockets.protocol import State
from websockets.uri import parse_uri

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import running_hub, send_json, until
from synapse_channel.core.hub import SynapseHub

NAME = "PROJ/builder"


class ManualClient:
    """A WebSocket client that answers a ping only when the test says so."""

    def __init__(
        self, uri: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self._protocol = ClientProtocol(parse_uri(uri))
        self._reader = reader
        self._writer = writer
        self._answers: list[bytes] = []
        self._messages: list[dict[str, object]] = []

    async def _receive(self) -> None:
        """Take in what the hub sent, and keep the answers to its pings."""
        async with asyncio.timeout(HANG_GUARD_SECONDS):
            data = await self._reader.read(65536)
        assert data, "the hub closed the connection"
        self._protocol.receive_data(data)
        self._answers += self._protocol.data_to_send()
        for event in self._protocol.events_received():
            if isinstance(event, Frame) and event.opcode is Opcode.TEXT:
                self._messages.append(json.loads(bytes(event.data)))

    def _send(self) -> None:
        self._writer.write(b"".join(self._protocol.data_to_send()))

    async def _ask(self, answer: str, **message: object) -> dict[str, object]:
        """Send a message and return the hub's answer of this type."""
        self._protocol.send_text(json.dumps({"sender": NAME, **message}).encode())
        self._send()
        while True:
            while not self._messages:
                await self._receive()
            message = self._messages.pop(0)
            if message["type"] == answer:
                return message

    async def register(self) -> str:
        """Claim the name with a lease; return the token once the hub has let the name in."""
        self._protocol.send_request(self._protocol.connect())
        self._send()
        while self._protocol.state is State.CONNECTING:
            await self._receive()
        granted = await self._ask("lease_granted", type="heartbeat", lease=True)
        await self._ask("who_snapshot", type="who_request")
        return str(granted["owner_lease"])

    async def answer(self) -> None:
        """Wait for a ping of the hub and answer it."""
        while not self._answers:
            await self._receive()
        self._writer.write(b"".join(self._answers))
        self._answers.clear()

    def die(self) -> None:
        """End the connection as the end of a process does, without a close frame."""
        self._writer.close()

    def close(self) -> None:
        """End the connection with a close frame."""
        self._protocol.send_close(1000)
        self._send()
        self._writer.close()


@asynccontextmanager
async def manual_client(uri: str) -> AsyncIterator[ManualClient]:
    """Connect a client whose answers the test gives by hand."""
    where = parse_uri(uri)
    reader, writer = await asyncio.open_connection(where.host, where.port)
    try:
        yield ManualClient(uri, reader, writer)
    finally:
        writer.close()


async def _gone(hub: SynapseHub) -> None:
    await until(lambda: NAME not in hub.clients.agent_sockets)


async def _verdict(websocket: ClientConnection, **fields: object) -> str:
    """Claim the name and return the type of the answer that decides it."""
    await send_json(websocket, type="heartbeat", sender=NAME, lease=True, **fields)
    await send_json(websocket, type="who_request", sender=NAME)
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        while True:
            kind = str(json.loads(await websocket.recv())["type"])
            if kind in {"lease_granted", "name_conflict", "who_snapshot"}:
                return kind


@pytest.mark.parametrize("answers", [0, 1])
async def test_a_client_that_dies_before_it_has_its_token_locks_nothing(answers: int) -> None:
    async with running_hub() as (hub, uri), manual_client(uri) as killed:
        await killed.register()
        for _answer in range(answers):
            await killed.answer()
        assert hub.clients.ownership.is_leased(NAME)
        killed.die()
        await _gone(hub)
        assert not hub.clients.ownership.is_leased(NAME)
        async with connect(uri) as next_start:
            assert await _verdict(next_start) == "lease_granted"


async def test_a_client_that_has_its_token_keeps_its_name_when_it_dies() -> None:
    async with running_hub() as (hub, uri), manual_client(uri) as killed:
        token = await killed.register()
        await killed.answer()
        await killed.answer()
        killed.die()
        await _gone(hub)
        async with connect(uri) as stranger, connect(uri) as owner:
            assert await _verdict(stranger) == "name_conflict"
            assert await _verdict(owner, owner_lease=token) == "who_snapshot"


async def test_a_client_that_closes_its_connection_keeps_its_name() -> None:
    """It may have stored the token and left before it saw a ping."""
    async with running_hub() as (hub, uri), manual_client(uri) as left:
        token = await left.register()
        left.close()
        await _gone(hub)
        async with connect(uri) as stranger, connect(uri) as owner:
            assert await _verdict(stranger) == "name_conflict"
            assert await _verdict(owner, owner_lease=token) == "who_snapshot"


async def test_a_token_that_was_shown_needs_no_answer() -> None:
    """The second connection dies too, and the name still waits for its token."""
    async with running_hub() as (hub, uri), manual_client(uri) as first:
        token = await first.register()
        former = hub.clients.agent_sockets[NAME]
        async with connect(uri) as second:
            claim = {"sender": NAME, "takeover": True, "owner_lease": token}
            await send_json(second, type="heartbeat", **claim)
            await until(lambda: hub.clients.agent_sockets[NAME] is not former)
            first.die()
            second.transport.abort()
        await _gone(hub)
        async with connect(uri) as stranger:
            assert await _verdict(stranger) == "name_conflict"


async def test_a_token_that_was_stored_but_not_confirmed_is_replaced() -> None:
    async with running_hub() as (hub, uri), manual_client(uri) as killed:
        token = await killed.register()
        killed.die()
        await _gone(hub)
        async with connect(uri) as next_start:
            assert await _verdict(next_start, owner_lease=token) == "lease_granted"
            assert not hub.clients.ownership.matches(NAME, token)


async def test_a_late_answer_does_not_confirm_the_lease_of_somebody_else() -> None:
    """The name was revoked and claimed anew while the first client had not answered."""
    async with (
        running_hub() as (hub, uri),
        manual_client(uri) as former,
        manual_client(uri) as killed,
    ):
        await former.register()
        hub.clients.revoke_name(NAME)
        await killed.register()
        await former.answer()
        await former.answer()
        former.close()
        await until(lambda: len(hub.clients.connected_clients) == 1)
        killed.die()
        await _gone(hub)
        assert not hub.clients.ownership.is_leased(NAME)


_STORING = """
import asyncio, sys
from synapse_channel import SynapseAgent

def store(token):
    print("granted", flush=True)
    sys.stdin.read()

async def ignore(message):
    pass

agent = SynapseAgent(
    sys.argv[1], ignore, uri=sys.argv[2], request_lease=True, on_lease_granted=store, verbose=False
)
asyncio.run(agent.connect())
"""


async def test_a_process_killed_while_it_stores_its_token_locks_nothing() -> None:
    async with running_hub() as (hub, uri):
        child = await asyncio.create_subprocess_exec(
            sys.executable,
            "-c",
            _STORING,
            NAME,
            uri,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
        )
        assert child.stdout is not None
        try:
            async with asyncio.timeout(HANG_GUARD_SECONDS):
                assert (await child.stdout.readline()).strip() == b"granted"
        finally:
            child.kill()
            await child.communicate()
        await _gone(hub)
        assert not hub.clients.ownership.is_leased(NAME)
