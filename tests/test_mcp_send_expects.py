# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the message tool of the MCP server says what its sender expects
"""A message sent through MCP reaches a real receiver with the mark its sender chose."""

from __future__ import annotations

from typing import Any

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult

from hub_e2e_helpers import connect_agent, running_hub
from mcp_server_helpers import start_bridge
from synapse_channel.core.wake_marks import ACK_FIELD, NOTICE_FIELD, WakeMark, wake_mark
from synapse_channel.mcp.server import build_mcp_server

RECEIVER = "ALPHA/receiver"


async def _received(arguments: dict[str, Any], refusal: str = "") -> list[dict[str, Any]]:
    """Call the tool on a live hub, then send a closing message and return what arrived."""
    async with running_hub() as (_hub, uri):
        receiver = await connect_agent(RECEIVER, uri)
        sender = await start_bridge(uri, name="ALPHA/sender")
        try:
            call = build_mcp_server(sender.bridge).call_tool(
                "synapse_send", {"target": RECEIVER, "message": "report", **arguments}
            )
            if refusal:
                with pytest.raises(ToolError, match=refusal):
                    await call
            else:
                result = await call
                assert isinstance(result, CallToolResult)
                assert result.is_error is False
            await sender.bridge.send(RECEIVER, "last")
            await receiver.recorder.wait_for(lambda message: message.get("payload") == "last")
        finally:
            await sender.close()
            await receiver.close()
    chats = [message for message in receiver.recorder.messages if message.get("type") == "chat"]
    return [message for message in chats if message.get("payload") != "last"]


@pytest.mark.parametrize(
    ("expects", "mark", "fields"),
    [
        ({"expects": "reply"}, WakeMark.ASKS, {ACK_FIELD}),
        ({"expects": "nothing"}, WakeMark.NOTICE, {NOTICE_FIELD}),
        ({"expects": None}, WakeMark.UNMARKED, set()),
        ({}, WakeMark.UNMARKED, set()),
    ],
)
async def test_the_receiver_gets_the_mark_of_the_sender(
    expects: dict[str, Any], mark: WakeMark, fields: set[str]
) -> None:
    (message,) = await _received(expects)
    assert message["payload"] == "report"
    assert {name for name in (ACK_FIELD, NOTICE_FIELD) if name in message} == fields
    assert wake_mark(message) is mark


@pytest.mark.parametrize("value", ["", "Reply", "notice", True, ["reply", "nothing"]])
async def test_another_expectation_sends_nothing(value: object) -> None:
    assert await _received({"expects": value}, refusal="expects") == []


async def test_the_schema_offers_both_expectations_and_none() -> None:
    async with running_hub() as (_hub, uri):
        sender = await start_bridge(uri)
        try:
            tools = {tool.name: tool for tool in await build_mcp_server(sender.bridge).list_tools()}
        finally:
            await sender.close()
    schema = tools["synapse_send"].input_schema
    assert schema["required"] == ["target", "message"]
    assert schema["$defs"]["SenderExpects"]["enum"] == ["reply", "nothing"]
