# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — real transport durable inbox tests
"""Exercise journal inbox reads through admitted WebSocket connections."""

from __future__ import annotations

import asyncio
import contextlib
import json
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.hub_inbox import read_hub_inbox
from synapse_channel.hub_inbox_cursor import (
    HubInboxCursor,
    hub_inbox_cursor_path,
    load_hub_inbox_cursor,
    save_hub_inbox_cursor,
)
from synapse_channel.mcp.bridge import SynapseHubBridge
from test_cli_lock_legacy_runtime import legacy_release_profile as legacy_release_profile


@pytest.mark.parametrize(
    "mutation",
    [
        {"version": True},
        {"version": 2},
        {"available": False},
        {"identity": "P/foreign"},
        {"hub_id": ""},
        {"hub_id": "foreign-hub"},
        {"cursor": True},
        {"cursor": -1},
        {"cursor": 2**63},
        {"has_more": "yes"},
        {"has_more": True, "cursor": 0},
        {"messages": {}},
        {"messages": [None]},
        {"messages": [{"type": "chat", "seq": True}]},
        {"messages": [{"type": "chat", "seq": 2}]},
        {"messages": [{"type": "presence", "seq": 1}]},
        {"messages": [{"type": "chat", "seq": 1, "channel": "private"}]},
        {"messages": [{"type": "chat", "seq": 1, "sender": "P/reader"}]},
        {"messages": [{"type": "chat", "seq": 1, "target": "P/foreign"}]},
        {"messages": [{"type": "chat", "seq": 1, "target": "P/reader"}] * 101},
        {
            "cursor": 2,
            "messages": [
                {"type": "chat", "seq": seq, "target": "P/reader", "sender": "P/writer"}
                for seq in (1, 2)
            ],
        },
    ],
)
@pytest.mark.parametrize("mode", ["cli", "mcp"])
async def test_untrusted_network_pages_cannot_advance_cursor(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    mutation: dict[str, Any],
    mode: str,
) -> None:
    """Require a real query and page response before accepting a refusal as evidence."""
    from websockets.asyncio.server import ServerConnection, serve

    sent_limits: list[int] = []

    async def endpoint(socket: ServerConnection) -> None:
        """Acknowledge registration and deliver the candidate reply over the connection."""
        await socket.send(json.dumps({"type": "welcome", "hub_id": "adversarial-hub"}))
        async for raw in socket:
            request = json.loads(raw)
            if request.get("type") == "who_request":
                await socket.send(json.dumps({"type": "who_snapshot", "agents": []}))
                continue
            if request.get("type") != "history_request":
                continue
            page = {
                "version": 1,
                "available": True,
                "identity": "P/reader",
                "hub_id": "adversarial-hub",
                "cursor": 1,
                "has_more": False,
                "messages": [],
                **mutation,
            }
            await socket.send(
                json.dumps(
                    {"type": "history_snapshot", "request_id": "unrelated", "inbox_page": page}
                )
            )
            await socket.send(
                json.dumps(
                    {
                        "type": "history_snapshot",
                        "request_id": request["request_id"],
                        "inbox_page": page,
                    }
                )
            )

            sent_limits.append(request["inbox_query"]["limit"])

    async with serve(endpoint, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        uri = f"ws://127.0.0.1:{port}"
        home = tmp_path / "reader"
        path = hub_inbox_cursor_path(home, uri, "P/reader")
        if mode == "cli":
            assert (
                await read_hub_inbox(
                    uri=uri, identity="P/reader", home=home, timeout=HANG_GUARD_SECONDS, limit=1
                )
                == 1
            )
            result = json.loads(capsys.readouterr().out)
        else:
            monkeypatch.setenv("SYN_INBOX_SOURCE", "hub")
            monkeypatch.setenv("SYN_HOME", str(home))
            bridge = SynapseHubBridge(uri=uri, name="P/reader", request_timeout=HANG_GUARD_SECONDS)
            task = asyncio.create_task(bridge.agent.connect())
            try:
                assert await bridge.agent.wait_until_ready(HANG_GUARD_SECONDS)
                result = json.loads(await bridge.inbox(limit=1))
            finally:
                bridge.agent.running = False
                if bridge.agent.connection is not None:
                    await bridge.agent.connection.close()
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
        assert sent_limits == [1]
        assert result["available"] is False
        assert result["error"] == "cannot read durable hub inbox; cursor unchanged"
        assert not path.exists()


async def test_handshake_refusal_returns_fixed_result_without_traceback(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from websockets.asyncio.server import ServerConnection, serve
    from websockets.http11 import Request, Response

    async def reject(connection: ServerConnection, request: Request) -> Response:
        return connection.respond(403, "fixed handshake refusal\n")

    async def unused(connection: ServerConnection) -> None:
        raise AssertionError("a rejected handshake cannot reach the handler")

    async with serve(unused, "127.0.0.1", 0, process_request=reject) as server:
        port = server.sockets[0].getsockname()[1]
        assert (
            await read_hub_inbox(
                uri=f"ws://127.0.0.1:{port}", identity="P/reader", home=tmp_path, timeout=0.1
            )
            == 1
        )
        output = capsys.readouterr()
        assert json.loads(output.out)["error"] == "cannot read durable hub inbox; cursor unchanged"
        assert "Traceback" not in output.err
        assert not (tmp_path / "hub-inbox-cursor").exists()


@pytest.mark.parametrize("unbound", [False, True])
async def test_explicit_start_requires_a_known_hub_and_the_requested_reply(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], unbound: bool
) -> None:
    """Only the requested page may move a stored cursor, and a start needs a hub."""
    from websockets.asyncio.server import ServerConnection, serve

    queries: list[dict[str, Any]] = []

    async def endpoint(socket: ServerConnection) -> None:
        """Send an unrelated page without an echo before the actual correlated page."""
        welcome = {"type": "welcome"}
        if not unbound:
            welcome["hub_id"] = "review-hub"
        await socket.send(json.dumps(welcome))
        async for raw in socket:
            frame = json.loads(raw)
            if frame.get("type") == "who_request":
                await socket.send(json.dumps({"type": "who_snapshot", "agents": []}))
            if frame.get("type") != "history_request":
                continue
            queries.append(frame["inbox_query"])
            page = {
                "version": 1,
                "available": True,
                "identity": "P/reader",
                "hub_id": "review-hub",
                "cursor": 6,
                "has_more": False,
                "messages": [],
            }
            await socket.send(
                json.dumps(
                    {
                        "type": "history_snapshot",
                        "inbox_page": {**page, "cursor": 99},
                    }
                )
            )
            await socket.send(
                json.dumps(
                    {
                        "type": "history_snapshot",
                        "request_id": frame["request_id"],
                        "inbox_page": page,
                    }
                )
            )

    async with serve(endpoint, "127.0.0.1", 0) as server:
        uri = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        path = hub_inbox_cursor_path(tmp_path, uri, "P/reader")
        if not unbound:
            save_hub_inbox_cursor(path, HubInboxCursor("review-hub", 5))
        code = await read_hub_inbox(
            uri=uri, identity="P/reader", home=tmp_path, since=5, timeout=HANG_GUARD_SECONDS
        )
        captured = capsys.readouterr()
        result = json.loads(captured.out)
        if unbound:
            assert code == 1 and result["available"] is False
            assert "explicit inbox start has no hub" in captured.err
            assert not queries and not path.exists()
        else:
            assert code == 0 and result["cursor"] == 6
            assert [q["since_seq"] for q in queries] == [5]
            assert load_hub_inbox_cursor(path) == HubInboxCursor("review-hub", 6)
