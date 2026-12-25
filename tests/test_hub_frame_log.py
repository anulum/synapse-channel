# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests of the level at which the hub logs a frame
"""Receipts and heartbeats of a registered connection stay out of the normal log."""

from __future__ import annotations

import io
import logging

import pytest
from websockets.asyncio.client import connect

from hub_e2e_helpers import read_until_type, running_hub, send_json
from synapse_channel.core.logging_setup import configure_logging


async def test_routine_frames_are_logged_for_debugging_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The first frame that binds a name and every message keep their line."""
    caplog.set_level(logging.DEBUG, logger="synapse.hub")
    async with running_hub() as (_hub, uri), connect(uri) as alpha, connect(uri) as beta:
        for socket, name in ((alpha, "ALPHA"), (beta, "BETA")):
            await send_json(socket, sender=name, type="heartbeat", payload="online")
        await send_json(alpha, sender="ALPHA", type="heartbeat", payload="alive")
        await send_json(beta, sender="BETA", type="ack", seq=1)
        await send_json(alpha, sender="ALPHA", target="BETA", type="chat", payload="hello")
        await send_json(beta, sender="BETA", target="ALPHA", type="chat", payload="and hello")
        await read_until_type(beta, "chat")
        await read_until_type(alpha, "chat")

    frames = sorted(
        (record.getMessage(), record.levelname)
        for record in caplog.records
        if record.getMessage().startswith("[")
    )
    assert frames == [
        ("[ALPHA -> BETA] (chat): hello", "INFO"),
        ("[ALPHA -> all] (heartbeat): alive", "DEBUG"),
        ("[ALPHA -> all] (heartbeat): online", "INFO"),
        ("[BETA -> ALPHA] (chat): and hello", "INFO"),
        ("[BETA -> all] (ack): ", "DEBUG"),
        ("[BETA -> all] (heartbeat): online", "INFO"),
    ]


@pytest.mark.parametrize("level", ["INFO", "DEBUG"])
async def test_opened_and_closed_connections_are_logged_for_debugging_only(level: str) -> None:
    """A waiter that connects again and again writes no line that names nobody."""
    root = logging.getLogger("synapse")
    before = (root.handlers[:], root.propagate, root.level)
    log = io.StringIO()
    configure_logging(level=level, stream=log)
    try:
        async with running_hub() as (_hub, uri):
            async with connect(uri) as seat:
                await send_json(seat, sender="ALPHA", type="heartbeat", payload="online")
                await send_json(seat, sender="ALPHA", target="all", type="chat", payload="hello")
                await read_until_type(seat, "chat")
            logging.getLogger("synapse.hub.ws").info("connection rejected (401 Unauthorized)")
    finally:
        root.handlers[:], root.propagate = before[:2]
        root.setLevel(before[2])
    written = log.getvalue()
    lines = ("Client connected", "connection open", "Client disconnected", "connection closed")
    assert [line in written for line in lines] == [level == "DEBUG"] * 4
    assert "[ALPHA -> all] (heartbeat): online" in written
    assert "connection rejected (401 Unauthorized)" in written
