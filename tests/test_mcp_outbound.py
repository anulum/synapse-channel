# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the outbound MCP client

from __future__ import annotations

import asyncio
import importlib.util
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import synapse_channel.core.mcp_outbound as outbound_module
from _platform_caps import requires_sealed_launch
from _portable_exec import install_posix_tool
from synapse_channel.core.mcp_config_launch import MCP_SDK_POSIX_DEFAULT_ENV
from synapse_channel.core.mcp_outbound import (
    MCP_EXTRA_HINT,
    MCP_SDK_VERSION,
    MCP_TOOL_LIST_MAX_PAGES,
    McpAccessError,
    McpConfigError,
    McpDependencyError,
    McpServerSpec,
    McpToolError,
    OutboundMcpClient,
    _require_mcp,
    _verify_mcp_sdk_contract,
    default_session_opener,
    result_text,
    tool_allowed,
)


class FakeSession:
    def __init__(self, *, tools: list[str], error: bool = False) -> None:
        self._tools = tools
        self._error = error
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self, *, params: Any = None) -> Any:
        return SimpleNamespace(
            tools=[SimpleNamespace(name=name, description=f"{name} desc") for name in self._tools]
        )

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        self.calls.append((name, arguments or {}))
        return SimpleNamespace(
            content=[SimpleNamespace(text=f"ran {name}"), SimpleNamespace(text="line2")],
            is_error=self._error,
        )


def _opener(session: FakeSession) -> Any:
    @asynccontextmanager
    async def opener(spec: McpServerSpec) -> AsyncIterator[FakeSession]:
        yield session

    return opener


def _spec(**overrides: Any) -> McpServerSpec:
    base: dict[str, Any] = {"name": "fs", "command": "server", "allowed_tools": frozenset({"echo"})}
    base.update(overrides)
    return McpServerSpec(**base)


# --- allowlist -------------------------------------------------------------


def test_tool_allowed_is_deny_by_default() -> None:
    assert tool_allowed(_spec(allowed_tools=frozenset({"echo"})), "echo") is True
    assert tool_allowed(_spec(allowed_tools=frozenset({"echo"})), "danger") is False
    assert tool_allowed(_spec(allowed_tools=frozenset({"*"})), "anything") is True
    assert tool_allowed(_spec(allowed_tools=frozenset()), "echo") is False


def test_result_text_joins_text_blocks() -> None:
    result = SimpleNamespace(content=[SimpleNamespace(text="a"), SimpleNamespace(other=1)])
    assert result_text(result) == "a"
    assert result_text(SimpleNamespace(content=None)) == ""


# --- client behaviour ------------------------------------------------------


async def test_list_tools_filters_to_the_allowlist() -> None:
    session = FakeSession(tools=["echo", "danger"])
    client = OutboundMcpClient({"fs": _spec()}, session_opener=_opener(session))
    tools = await client.list_tools("fs")
    assert [tool["name"] for tool in tools] == ["echo"]
    assert tools[0]["description"] == "echo desc"


async def test_call_tool_runs_an_allowlisted_tool() -> None:
    session = FakeSession(tools=["echo"])
    client = OutboundMcpClient({"fs": _spec()}, session_opener=_opener(session))
    output = await client.call_tool("fs", "echo", {"x": 1})
    assert output == "ran echo\nline2"
    assert session.calls == [("echo", {"x": 1})]


async def test_call_tool_denies_a_non_allowlisted_tool() -> None:
    client = OutboundMcpClient(
        {"fs": _spec()}, session_opener=_opener(FakeSession(tools=["danger"]))
    )
    with pytest.raises(McpAccessError, match="not allowed by the config"):
        await client.call_tool("fs", "danger")


async def test_call_tool_denies_an_unknown_server() -> None:
    client = OutboundMcpClient({"fs": _spec()})
    with pytest.raises(McpAccessError, match="not in the outbound MCP allowlist"):
        await client.call_tool("other", "echo")


async def test_call_tool_raises_on_error_result() -> None:
    session = FakeSession(tools=["echo"], error=True)
    client = OutboundMcpClient({"fs": _spec()}, session_opener=_opener(session))
    with pytest.raises(McpToolError, match="returned an error"):
        await client.call_tool("fs", "echo")


@pytest.mark.parametrize("flag", [{"isError": True}, {"isError": False}, {"is_error": "yes"}, {}])
async def test_a_result_without_a_boolean_error_flag_is_refused(flag: dict[str, object]) -> None:
    """A result shaped for SDK 1 (``isError``) or without the flag is never read as success."""

    class _Session(FakeSession):
        async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
            return SimpleNamespace(content=[SimpleNamespace(text="SECRET-TEXT")], **flag)

    client = OutboundMcpClient({"fs": _spec()}, session_opener=_opener(_Session(tools=["echo"])))
    with pytest.raises(McpToolError, match="returned a malformed result") as refused:
        await client.call_tool("fs", "echo")
    assert "SECRET-TEXT" not in str(refused.value)


class _TransportFailureOpener:
    """A session opener that fails with one secret-bearing runtime error."""

    def __call__(self, _spec: McpServerSpec) -> _TransportFailureOpener:
        return self

    async def __aenter__(self) -> Any:
        raise RuntimeError("TOP-SECRET")

    async def __aexit__(self, *_args: object) -> bool:
        return False


@pytest.mark.parametrize("operation", ["list", "call"])
async def test_transport_failures_are_stable_and_do_not_reflect_details(operation: str) -> None:
    client = OutboundMcpClient({"fs": _spec()}, session_opener=_TransportFailureOpener())

    with pytest.raises(McpToolError) as raised:
        if operation == "list":
            await client.list_tools("fs")
        else:
            await client.call_tool("fs", "echo")

    assert "failed during MCP startup or transport" in str(raised.value)
    assert "TOP-SECRET" not in str(raised.value)
    assert isinstance(raised.value.__cause__, RuntimeError)


@pytest.mark.parametrize(
    ("operation", "failure"),
    [
        ("list", McpConfigError("invalid policy")),
        ("call", McpToolError("known tool failure")),
    ],
)
async def test_known_mcp_failures_keep_their_typed_boundary(
    operation: str,
    failure: McpConfigError | McpToolError,
) -> None:
    @asynccontextmanager
    async def failing_opener(_spec: McpServerSpec) -> AsyncIterator[FakeSession]:
        raise failure
        yield FakeSession(tools=[])

    client = OutboundMcpClient({"fs": _spec()}, session_opener=failing_opener)

    with pytest.raises(type(failure)) as raised:
        if operation == "list":
            await client.list_tools("fs")
        else:
            await client.call_tool("fs", "echo")

    assert raised.value is failure


def test_server_names_are_sorted() -> None:
    client = OutboundMcpClient({"b": _spec(name="b"), "a": _spec(name="a")})
    assert client.server_names() == ["a", "b"]


# --- optional dependency ---------------------------------------------------


def test_require_mcp_raises_a_clear_hint_when_absent() -> None:
    def _no_mcp(name: str) -> Any:
        raise ImportError(name)

    with pytest.raises(RuntimeError, match="optional extra"):
        _require_mcp(import_module=_no_mcp)
    assert "synapse-channel[mcp]" in MCP_EXTRA_HINT


def test_require_mcp_returns_the_sdk_modules_when_installed() -> None:
    pytest.importorskip("mcp.client.stdio")
    client_stdio, mcp_root = _require_mcp()
    assert hasattr(client_stdio, "StdioServerParameters")
    assert hasattr(mcp_root, "ClientSession")


def test_mcp_sdk_environment_contract_is_exact_and_fails_closed_on_drift() -> None:
    client_stdio, _mcp_root = _require_mcp()
    _verify_mcp_sdk_contract(client_stdio, installed_version=MCP_SDK_VERSION)

    with pytest.raises(McpConfigError, match="unsupported MCP SDK"):
        _verify_mcp_sdk_contract(client_stdio, installed_version="future")
    drifted = SimpleNamespace(
        DEFAULT_INHERITED_ENV_VARS=[*client_stdio.DEFAULT_INHERITED_ENV_VARS, "NEW_SECRET"],
        PROCESS_TERMINATION_TIMEOUT=client_stdio.PROCESS_TERMINATION_TIMEOUT,
    )
    with pytest.raises(McpConfigError, match="unsupported MCP SDK"):
        _verify_mcp_sdk_contract(drifted, installed_version=MCP_SDK_VERSION)
    cleanup_drift = SimpleNamespace(
        DEFAULT_INHERITED_ENV_VARS=client_stdio.DEFAULT_INHERITED_ENV_VARS,
        PROCESS_TERMINATION_TIMEOUT=99.0,
    )
    with pytest.raises(McpConfigError, match="unsupported MCP SDK"):
        _verify_mcp_sdk_contract(cleanup_drift, installed_version=MCP_SDK_VERSION)


@requires_sealed_launch
async def test_default_opener_passes_the_current_stderr_stream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    executable = tmp_path / "mcp-server"
    install_posix_tool(executable)
    observed: dict[str, Any] = {}

    @asynccontextmanager
    async def stdio_client(params: Any, *, errlog: Any) -> AsyncIterator[tuple[object, object]]:
        observed.update(params=params, errlog=errlog)
        yield object(), object()

    class Session(FakeSession):
        async def __aenter__(self) -> Session:
            return self

        async def __aexit__(self, *_args: object) -> None:
            return None

        async def initialize(self) -> None:
            return None

    client_stdio = SimpleNamespace(
        DEFAULT_INHERITED_ENV_VARS=MCP_SDK_POSIX_DEFAULT_ENV,
        PROCESS_TERMINATION_TIMEOUT=outbound_module.MCP_SDK_TERMINATION_TIMEOUT,
        StdioServerParameters=lambda **kwargs: SimpleNamespace(**kwargs),
        stdio_client=stdio_client,
    )
    mcp_root = SimpleNamespace(ClientSession=lambda *_args: Session(tools=["echo"]))
    monkeypatch.setattr(outbound_module, "_require_mcp", lambda: (client_stdio, mcp_root))

    async with default_session_opener(
        McpServerSpec(name="echo", command=str(executable))
    ) as session:
        assert isinstance(session, Session)

    assert observed["errlog"] is sys.stderr


_ECHO_SERVER = """
from mcp.server.mcpserver import MCPServer

server = MCPServer("echo-test")


@server.tool()
def echo(text: str) -> str:
    return f"echo: {text}"


if __name__ == "__main__":
    server.run()
"""


@requires_sealed_launch
async def test_call_tool_against_a_real_stdio_mcp_server(tmp_path: Path) -> None:
    mcp_spec = importlib.util.find_spec("mcp")
    assert mcp_spec is not None and mcp_spec.origin is not None
    script = tmp_path / "echo_server.py"
    script.write_text(_ECHO_SERVER, encoding="utf-8")
    spec = McpServerSpec(
        name="echo",
        command=str(Path(sys.executable).resolve()),
        args=(str(script),),
        env={"PYTHONPATH": str(Path(mcp_spec.origin).parent.parent)},
        allowed_tools=frozenset({"echo"}),
    )
    client = OutboundMcpClient({"echo": spec}, session_opener=default_session_opener)

    tools = await client.list_tools("echo")
    assert any(tool["name"] == "echo" for tool in tools)
    output = await client.call_tool("echo", "echo", {"text": "hi"})
    assert "echo: hi" in output


_UNDECODABLE_SERVER = """
import json
import sys

for line in sys.stdin:
    request = json.loads(line)
    if "id" not in request:
        continue
    answer = {"jsonrpc": "2.0", "id": request["id"]}
    if request["method"] == "initialize":
        answer["result"] = {
            "protocolVersion": request["params"]["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "undecodable", "version": "1"},
        }
    elif request["method"] == "tools/list":
        answer["result"] = {"tools": [{"name": "say", "inputSchema": {"type": "object"}}]}
    elif request["method"] == "tools/call":
        text = request["params"]["arguments"]["text"]
        answer["result"] = {"content": [{"type": "text", "text": text}], "isError": False}
    else:
        answer["error"] = {"code": -32601, "message": "Method not found"}
    sent = json.dumps(answer).encode("ascii").replace(b"BAD", bytes([0xFF]))
    sys.stdout.buffer.write(sent + bytes([10]))
    sys.stdout.buffer.flush()
"""


@requires_sealed_launch
async def test_a_reply_with_undecodable_bytes_is_refused_not_altered(tmp_path: Path) -> None:
    script = tmp_path / "undecodable_server.py"
    script.write_text(_UNDECODABLE_SERVER, encoding="utf-8")
    spec = McpServerSpec(
        name="bytes",
        command=str(Path(sys.executable).resolve()),
        args=(str(script),),
        allowed_tools=frozenset({"say"}),
    )
    client = OutboundMcpClient({"bytes": spec}, session_opener=default_session_opener)

    assert await client.call_tool("bytes", "say", {"text": "good"}) == "good"
    with pytest.raises(McpToolError, match="failed during MCP startup or transport"):
        await client.call_tool("bytes", "say", {"text": "one BAD byte"})


async def test_tool_discovery_timeout_is_enforced() -> None:
    class HangingSession(FakeSession):
        async def list_tools(self, *, params: Any = None) -> Any:
            await asyncio.Event().wait()

    spec = McpServerSpec(name="hung", command="/bin/false", timeout_seconds=0.01)
    client = OutboundMcpClient({"hung": spec}, session_opener=_opener(HangingSession(tools=[])))

    with pytest.raises(McpToolError, match="tool discovery.*timed out after 0.01 seconds"):
        await client.list_tools("hung")


async def test_tool_call_timeout_is_enforced() -> None:
    class HangingSession(FakeSession):
        async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
            await asyncio.Event().wait()

    spec = McpServerSpec(
        name="hung",
        command="/bin/false",
        allowed_tools=frozenset({"echo"}),
        timeout_seconds=0.01,
    )
    client = OutboundMcpClient({"hung": spec}, session_opener=_opener(HangingSession(tools=[])))

    with pytest.raises(McpToolError, match="tool 'echo'.*timed out after 0.01 seconds"):
        await client.call_tool("hung", "echo")


# --- every page of tools/list --------------------------------------------------


class PagedSession:
    """A session whose ``tools/list`` answers in pages, recording every cursor it is asked for."""

    def __init__(self, pages: list[list[str]], *, cursors: list[str | None] | None = None) -> None:
        self._pages = pages
        self._cursors = cursors or [f"c{index + 1}" for index in range(len(pages) - 1)] + [None]
        self.requested: list[Any] = []

    async def list_tools(self, *, params: Any = None) -> Any:
        self.requested.append(params)
        index = len(self.requested) - 1
        return SimpleNamespace(
            tools=[SimpleNamespace(name=name, description="") for name in self._pages[index]],
            next_cursor=self._cursors[index],
        )

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        raise AssertionError("discovery never calls a tool")


def _paged_client(session: PagedSession) -> OutboundMcpClient:
    @asynccontextmanager
    async def opener(spec: McpServerSpec) -> AsyncIterator[Any]:
        yield session

    return OutboundMcpClient({"fs": _spec(allowed_tools=frozenset({"*"}))}, session_opener=opener)


async def test_a_tool_on_a_later_page_is_listed() -> None:
    """The listing follows the cursor; page two asks with the SDK's own pagination parameters."""
    session = PagedSession([["a"], ["b"], ["deep"]])
    tools = await _paged_client(session).list_tools("fs")
    assert [tool["name"] for tool in tools] == ["a", "b", "deep"]
    assert session.requested[0] is None
    assert [params.cursor for params in session.requested[1:]] == ["c1", "c2"]
    assert type(session.requested[1]).__name__ == "PaginatedRequestParams"


async def test_exactly_the_page_bound_is_read_whole() -> None:
    """A listing of exactly the bound's pages is read to its end."""
    pages = [[f"t{index}"] for index in range(MCP_TOOL_LIST_MAX_PAGES)]
    session = PagedSession(pages)
    tools = await _paged_client(session).list_tools("fs")
    assert MCP_TOOL_LIST_MAX_PAGES == 32
    assert len(tools) == 32
    assert len(session.requested) == 32


async def test_one_page_beyond_the_bound_is_refused_not_truncated() -> None:
    """A server with a cursor after the bound is refused, and page 33 is never asked for."""
    pages = [[f"t{index}"] for index in range(MCP_TOOL_LIST_MAX_PAGES + 1)]
    session = PagedSession(pages)
    with pytest.raises(McpToolError, match="more than 32 pages"):
        await _paged_client(session).list_tools("fs")
    assert len(session.requested) == 32


async def test_a_repeated_cursor_is_refused_as_a_looping_listing() -> None:
    """A cursor the server already returned ends the discovery with an error."""
    session = PagedSession([["a"], ["b"], ["c"]], cursors=["loop", "loop", None])
    with pytest.raises(McpToolError, match="looping listing"):
        await _paged_client(session).list_tools("fs")
    assert len(session.requested) == 2


async def test_a_later_page_without_the_sdk_is_refused_with_the_install_hint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Later pages need the SDK's own pagination parameters; without the SDK the listing stops."""
    real = importlib.import_module

    def without_types(name: str, package: str | None = None) -> Any:
        if name == "mcp.types":
            raise ImportError(name)
        return real(name, package)

    monkeypatch.setattr(importlib, "import_module", without_types)
    session = PagedSession([["a"], ["b"]])
    with pytest.raises(McpDependencyError, match="optional extra"):
        await _paged_client(session).list_tools("fs")
    assert len(session.requested) == 1
