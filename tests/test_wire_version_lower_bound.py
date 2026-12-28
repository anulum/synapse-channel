# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — a peer that names a wire version below one names none

from __future__ import annotations

import json

import pytest
from websockets.asyncio.server import ServerConnection, serve

from synapse_channel.core.multihub_transport import network_fetcher
from synapse_channel.core.multihub_wire import LogSnapshot, encode_log_snapshot
from synapse_channel.core.protocol import (
    MessageType,
    ProtocolNegotiation,
    build_envelope,
    negotiate_protocol_version,
)


@pytest.mark.parametrize("advertised", [0, -1, True])
async def test_a_follower_falls_back_when_the_peer_names_no_real_version(
    advertised: object,
) -> None:
    async def peer(websocket: ServerConnection) -> None:
        request = json.loads(await websocket.recv())
        welcome = build_envelope("syn-peer", MessageType.WELCOME, target="self", now=100.0)
        await websocket.send(json.dumps({**welcome, "protocol_version": advertised}))
        snapshot = encode_log_snapshot(LogSnapshot(events=(), next_cursor=request["after_seq"]))
        reply = build_envelope(
            "syn-peer", MessageType.MULTIHUB_LOG_SNAPSHOT, target="follower", **snapshot
        )
        await websocket.send(json.dumps(reply))

    seen: list[ProtocolNegotiation] = []
    async with serve(peer, "127.0.0.1", 0) as server:
        port = next(iter(server.sockets)).getsockname()[1]
        fetch = network_fetcher(
            f"ws://127.0.0.1:{port}", local_id="follower", protocol_warning_sink=seen.append
        )
        assert list(await fetch(0)) == []

    assert seen == [negotiate_protocol_version(None)]
    assert seen[0].effective_version == 1
