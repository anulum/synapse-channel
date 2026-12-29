# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a link to a real hub that holds the hub's answers back
"""A TCP relay between a client and a real hub, for tests of late answers."""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

_EXTENSIONS = re.compile(rb"\r\nSec-WebSocket-Extensions:[^\r]*", re.IGNORECASE)


class SlowLink:
    """A TCP relay to a hub that can hold back what the hub or the client sends.

    Without a marker every answer waits while the link is closed. With one, only
    an answer that contains the marker waits, and ``reached`` says that it came.
    While ``sending`` is cleared nothing of the client goes to the hub, and
    ``asked`` says that the client has sent something.
    """

    def __init__(self, port: int, marker: bytes = b"") -> None:
        self.port = port
        self.marker = marker
        self.reached = asyncio.Event()
        self.open = asyncio.Event()
        self.open.set()
        self.asked = asyncio.Event()
        self.sending = asyncio.Event()
        self.sending.set()
        self._clients: list[asyncio.StreamWriter] = []

    def cut(self) -> None:
        """End every connection of a client at once, whatever still waits on the link."""
        for client in self._clients:
            client.transport.abort()

    async def _copy(
        self, source: asyncio.StreamReader, sink: asyncio.StreamWriter, *, held: bool
    ) -> None:
        try:
            while data := await source.read(65536):
                if held and self.marker in data:
                    self.reached.set()
                    await self.open.wait()
                if not held and not self.sending.is_set():
                    self.asked.set()
                    await self.sending.wait()
                sink.write(data)
                await sink.drain()
        except ConnectionError:
            pass
        finally:
            sink.close()

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Relay one connection until either side closes it."""
        self._clients.append(writer)
        hub_reader, hub_writer = await asyncio.open_connection("127.0.0.1", self.port)
        # The hub refuses a Host header that names another port, so a proxy puts in its own.
        own_port = int(writer.get_extra_info("sockname")[1])
        request = await reader.readuntil(b"\r\n\r\n")
        request = request.replace(b":%d\r\n" % own_port, b":%d\r\n" % self.port, 1)
        # Without compression the hub's frames are readable, so a marker can be found.
        hub_writer.write(_EXTENSIONS.sub(b"", request))
        await asyncio.gather(
            self._copy(reader, hub_writer, held=False),
            self._copy(hub_reader, writer, held=True),
        )


@asynccontextmanager
async def slow_link(port: int, marker: bytes = b"") -> AsyncIterator[tuple[SlowLink, int]]:
    """Run a relay to the hub on ``port``; yield it with the port it listens on."""
    link = SlowLink(port, marker)
    server = await asyncio.start_server(link.handle, "127.0.0.1", 0)
    try:
        yield link, int(server.sockets[0].getsockname()[1])
    finally:
        link.open.set()
        link.sending.set()
        server.close()
