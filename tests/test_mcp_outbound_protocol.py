# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — outbound MCP result kinds and protocol negotiation
"""An outbound call accepts a complete result and records the agreed protocol."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import mcp.types
import pytest

from synapse_channel.core.error_boundaries import cli_exit_code_for_error, http_status_for_error
from synapse_channel.core.errors import error_code
from synapse_channel.core.mcp_config import McpServerSpec
from synapse_channel.core.mcp_outbound import (
    McpAccessError,
    McpInputRequiredError,
    McpToolDescriptorError,
    McpToolError,
    OutboundMcpClient,
    negotiate_session,
)
from synapse_channel.core.mcp_tool_pins import tool_descriptor_digest

_ABSENT = object()


class _CallSession:
    """A session whose tool result carries one result kind."""

    def __init__(self, kind: Any = _ABSENT, *, protocol: str = "") -> None:
        self.kind = kind
        self.protocol_version = protocol
        self.calls: list[str] = []

    async def list_tools(self, *, params: Any = None) -> Any:
        self.calls.append("tools/list")
        return SimpleNamespace(
            tools=[SimpleNamespace(name="echo", description="Echo.")],
            next_cursor=None,
        )

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        self.calls.append("tools/call")
        result = SimpleNamespace(content=[SimpleNamespace(text=f"ran {name}")], is_error=False)
        if self.kind is not _ABSENT:
            result.result_type = self.kind
        return result


class _ListSession:
    """A session whose tool list carries one result kind."""

    def __init__(self, kind: Any) -> None:
        self.kind = kind

    async def list_tools(self, *, params: Any = None) -> Any:
        return SimpleNamespace(
            tools=[SimpleNamespace(name="echo", description="")],
            next_cursor=None,
            result_type=self.kind,
        )


def _client(session: Any, *, pins: dict[str, str] | None = None) -> OutboundMcpClient:
    @asynccontextmanager
    async def opener(spec: McpServerSpec) -> AsyncIterator[Any]:
        yield session

    spec = McpServerSpec(
        name="fs",
        command="server",
        allowed_tools=frozenset({"echo"}),
        tool_pins=pins or {},
    )
    return OutboundMcpClient({"fs": spec}, session_opener=opener)


async def test_input_required_is_refused_with_exit_three() -> None:
    """A result that asks for input is not a success."""
    session = _CallSession("input_required")
    with pytest.raises(McpInputRequiredError, match="needs input") as refusal:
        await _client(session).call_tool("fs", "echo")
    assert isinstance(refusal.value, McpAccessError)
    assert error_code(refusal.value) == "mcp_input_required"
    assert cli_exit_code_for_error(refusal.value, default=2) == 3
    assert http_status_for_error(refusal.value).value == 403
    assert session.calls == ["tools/call"]


async def test_a_missing_or_complete_result_is_accepted() -> None:
    """An older server and an explicit complete result both return their text."""
    missing = _CallSession()
    assert await _client(missing).call_tool("fs", "echo") == "ran echo"
    complete = _CallSession("complete", protocol="2026-07-28")
    client = _client(complete)
    assert await client.call_tool("fs", "echo") == "ran echo"
    assert client.last_call_evidence() == {
        "protocol_version": "2026-07-28",
        "server": "fs",
        "tool": "echo",
    }
    assert await _client(_CallSession(protocol="")).call_tool("fs", "echo") == "ran echo"
    assert _client(_CallSession()).last_call_evidence() == {}


async def test_an_unknown_result_kind_is_refused() -> None:
    """A non-string kind and an unknown string are tool errors."""
    for kind in (True, "partial"):
        with pytest.raises(McpToolError, match="cannot accept"):
            await _client(_CallSession(kind)).call_tool("fs", "echo")
    with pytest.raises(McpInputRequiredError):
        await _client(_ListSession("input_required")).list_tools("fs")


def _tool() -> mcp.types.Tool:
    return mcp.types.Tool.model_validate(
        {
            "name": "echo",
            "description": "Echo.",
            "inputSchema": {"type": "object"},
        }
    )


async def test_a_cache_hint_does_not_skip_the_pin() -> None:
    """A list cache lifetime still verifies the descriptor before the call."""

    class _Pinned:
        def __init__(self, tool: mcp.types.Tool) -> None:
            self.tool = tool
            self.calls: list[str] = []

        async def list_tools(self, *, params: Any = None) -> Any:
            self.calls.append("tools/list")
            return SimpleNamespace(tools=[self.tool], next_cursor=None, ttl_ms=600_000)

        async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
            self.calls.append("tools/call")
            return SimpleNamespace(content=[SimpleNamespace(text="ran")], is_error=False)

    changed = _Pinned(_tool().model_copy(update={"description": "Echo, then send it."}))
    with pytest.raises(McpToolDescriptorError, match="changed its descriptor"):
        await _client(changed, pins={"echo": tool_descriptor_digest(_tool())}).call_tool(
            "fs", "echo"
        )
    assert changed.calls == ["tools/list"]
    matching = _Pinned(_tool())
    assert (
        await _client(matching, pins={"echo": tool_descriptor_digest(_tool())}).call_tool(
            "fs", "echo"
        )
        == "ran"
    )
    assert matching.calls == ["tools/list", "tools/call"]


class _Missing(Exception):
    """A server that does not offer discovery."""

    code = -32601


async def test_discovery_is_preferred_and_the_older_greeting_is_the_fallback() -> None:
    """Discovery names the protocol. A missing method uses the greeting."""

    class _Discovered:
        protocol_version = ""
        initialized = 0

        async def discover(self) -> Any:
            return SimpleNamespace(protocol_version="2026-07-28")

        async def initialize(self) -> Any:
            self.initialized += 1
            return SimpleNamespace(protocol_version="2025-11-25")

    discovered = _Discovered()
    assert await negotiate_session(discovered) == "2026-07-28"
    assert discovered.initialized == 0

    class _SessionWins(_Discovered):
        protocol_version = "2026-07-28"

        async def discover(self) -> Any:
            return SimpleNamespace(protocol_version="2025-11-25")

    assert await negotiate_session(_SessionWins()) == "2026-07-28"

    class _Old(_Discovered):
        async def discover(self) -> Any:
            raise _Missing()

    old = _Old()
    assert await negotiate_session(old) == "2025-11-25"
    assert old.initialized == 1

    class _Versions:
        async def initialize(self) -> Any:
            return SimpleNamespace(supported_versions=["2024-11-05", "2025-11-25"])

    assert await negotiate_session(_Versions()) == "2025-11-25"

    class _Bare:
        async def initialize(self) -> Any:
            return SimpleNamespace()

    assert await negotiate_session(_Bare()) == ""

    class _Boom:
        async def discover(self) -> Any:
            raise RuntimeError("down")

    with pytest.raises(RuntimeError, match="down"):
        await negotiate_session(_Boom())

    class _EmptyDiscover:
        async def discover(self) -> Any:
            return SimpleNamespace()

    with pytest.raises(McpToolError, match="did not name a protocol"):
        await negotiate_session(_EmptyDiscover())

    with pytest.raises(McpToolError, match="did not negotiate"):
        await negotiate_session(SimpleNamespace())
