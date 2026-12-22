# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — an HTTP operation waits for a slow hub as long as it was told to
"""The operation timeout of the HTTP bridge also bounds its wait for the hub."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from mcp_http_helpers import access_token, https_server, operation_meta, provision
from mcp_reconnect_helpers import stop_hub, wait_for_identity
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.persistence import EventStore
from synapse_channel.mcp.http_application import build_http_mcp_app
from synapse_channel.mcp.reply_exchange import DEFAULT_REQUEST_TIMEOUT

_HELD_SECONDS = DEFAULT_REQUEST_TIMEOUT + 1.0
"""Longer than the reply wait of the stdio bridge, which the HTTP bridge once used."""


class SlowLink:
    """A TCP relay to a hub that can hold back what the hub sends."""

    def __init__(self, port: int) -> None:
        self.port = port
        self.open = asyncio.Event()
        self.open.set()

    async def _copy(
        self, source: asyncio.StreamReader, sink: asyncio.StreamWriter, *, held: bool
    ) -> None:
        try:
            while data := await source.read(65536):
                if held:
                    await self.open.wait()
                sink.write(data)
                await sink.drain()
        except ConnectionError:
            pass
        finally:
            sink.close()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Relay one connection until either side closes it."""
        hub_reader, hub_writer = await asyncio.open_connection("127.0.0.1", self.port)
        # The hub refuses a Host header that names another port, so a proxy puts in its own.
        own_port = int(writer.get_extra_info("sockname")[1])
        request = await reader.readuntil(b"\r\n\r\n")
        hub_writer.write(request.replace(b":%d\r\n" % own_port, b":%d\r\n" % self.port, 1))
        await asyncio.gather(
            self._copy(reader, hub_writer, held=False),
            self._copy(hub_reader, writer, held=True),
        )


@asynccontextmanager
async def slow_link(port: int) -> AsyncIterator[tuple[SlowLink, int]]:
    """Run a relay to the hub on ``port``; yield it with the port it listens on."""
    link = SlowLink(port)
    server = await asyncio.start_server(link.handle, "127.0.0.1", 0)
    try:
        yield link, int(server.sockets[0].getsockname()[1])
    finally:
        link.open.set()
        server.close()


async def test_an_operation_outlasts_a_reply_that_comes_late(tmp_path: Path) -> None:
    """A task is declared although the hub's answer takes longer than the stdio wait."""
    issuer = Ed25519PrivateKey.generate()
    grants = tmp_path / "grants.json"
    trust = provision(grants, issuer)
    store = EventStore(tmp_path / "hub.db")
    hub = SynapseHub(journal=store, identity_trust_bundle=trust, require_identity_binding=True)
    task = asyncio.create_task(hub.serve("127.0.0.1", 0))
    try:
        _, port = await hub.wait_until_serving()
        async with slow_link(port) as (link, relay_port):
            app = build_http_mcp_app(
                auth_file=grants,
                project="ALPHA",
                hub_uri=f"ws://127.0.0.1:{relay_port}",
                allowed_hosts=["127.0.0.1:*"],
                allowed_origins=[],
                operation_timeout=60.0,
            )
            bearer = access_token(issuer, scope="synapse:read synapse:mutate")
            async with (
                https_server(app, tmp_path) as (url, tls),
                httpx2.AsyncClient(
                    verify=tls,
                    timeout=90,
                    trust_env=False,
                    headers={"Authorization": f"Bearer {bearer}"},
                ) as client,
                streamable_http_client(url + "/mcp", http_client=client) as (read, write),
                ClientSession(read, write) as session,
            ):
                await session.initialize()
                await wait_for_identity(session, hub, "ALPHA/alice", also=("ALPHA/bob",))
                link.open.clear()
                try:
                    declared = asyncio.create_task(
                        session.call_tool(
                            "synapse_task_declare",
                            {"task_id": "ALPHA/late", "title": "answered late"},
                            meta=operation_meta("late"),
                        )
                    )
                    await asyncio.sleep(_HELD_SECONDS)
                    assert not declared.done(), declared.result()
                finally:
                    link.open.set()
                result = await declared
                assert not result.is_error, result.content
        assert hub.blackboard.tasks["ALPHA/late"].created_by == "ALPHA/alice"
    finally:
        await stop_hub(task)
        store.close()
