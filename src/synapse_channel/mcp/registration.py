# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — MCP tool and resource registration
"""MCP server registration for Synapse coordination tools and resources."""

from __future__ import annotations

import importlib
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any, cast

from synapse_channel import __version__
from synapse_channel.mcp.bridge import SynapseHubBridge
from synapse_channel.mcp.reply_exchange import NoHubReplyError

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer

    from synapse_channel.mcp.http_views import ProjectMcpViews

MCP_EXTRA_HINT = "The MCP face needs the optional extra: pip install 'synapse-channel[mcp]'"
"""Message shown when ``synapse mcp`` runs without the ``mcp`` SDK installed."""

MCP_SERVER_MODULE = "mcp.server.mcpserver"
"""Module of the MCP SDK 2 server class; importable only with the ``mcp`` extra."""

REQUIRED_MCP_CLAIM_TOOLS: frozenset[str] = frozenset(
    {
        "synapse_claim",
        "synapse_git_claim",
        "synapse_release",
    }
)
"""Claim-path tools every MCP face must expose for git-claim coordination."""


def registered_mcp_tool_names() -> frozenset[str]:
    """Return the tool names wired by :func:`build_mcp_server` (static inventory).

    Used by ``synapse doctor --mcp-policy`` so operators can confirm claim tools
    are registered without starting a live MCP session.

    Keep this frozenset in lock-step with the ``@server.tool`` registrations in
    :func:`build_mcp_server`. Tests assert equality against
    ``await server.list_tools()`` so the doctor inventory cannot silently drift.
    """
    return frozenset(
        {
            "synapse_claim",
            "synapse_git_claim",
            "synapse_release",
            "synapse_send",
            "synapse_inbox",
            "synapse_inbox_page",
            "synapse_owned_work",
            "synapse_handoff",
            "synapse_task_declare",
            "synapse_task_update",
            "synapse_board",
            "synapse_status",
            "synapse_state",
            "synapse_manifest",
            "synapse_directory",
            "synapse_route_task",
            "synapse_resource_bids",
            "synapse_memory_recall",
            "synapse_entitlements",
            "synapse_guardrail_check",
            "synapse_app_task_offer",
            "synapse_app_task_status",
            "synapse_app_task_attach",
        }
    )


def _require_mcp_server(
    import_module: Callable[[str], Any] = importlib.import_module,
) -> type[MCPServer]:
    """Import and return the SDK's :class:`MCPServer`, or raise a clear install hint.

    The ``mcp`` SDK is an optional extra, so the import lives behind this helper
    rather than at module import time. The bridge and CLI remain importable
    without the extra.

    Parameters
    ----------
    import_module : Callable[[str], Any], default=importlib.import_module
        Module importer; injected in tests.

    Returns
    -------
    type[MCPServer]
        The ``mcp.server.mcpserver.MCPServer`` class.

    Raises
    ------
    RuntimeError
        When the ``mcp`` SDK is not installed, or an SDK older than 2.x without
        ``MCPServer`` is, with the extra to install.
    """
    try:
        module = import_module(MCP_SERVER_MODULE)
    except ImportError as exc:
        raise RuntimeError(MCP_EXTRA_HINT) from exc
    return cast("type[MCPServer]", module.MCPServer)


def _register_work_tools(
    server: MCPServer, bridge: SynapseHubBridge, views: ProjectMcpViews | None
) -> None:
    """Register scoped work readers and tools restricted to local stdio."""
    from synapse_channel.mcp.inbox_registration import register_inbox_tools
    from synapse_channel.mcp.owned_work_registration import register_owned_work_tool

    register_inbox_tools(server, bridge)
    register_owned_work_tool(server, bridge, project=views.project if views is not None else None)
    if views is None:
        from synapse_channel.mcp.guardrail_registration import register_guardrail_tool

        register_guardrail_tool(server, bridge)


def _order_stdio_tools(server: MCPServer) -> MCPServer:
    """Return a stdio server whose ``tools/list`` answer is ordered by tool name.

    Parameters
    ----------
    server : MCPServer
        Fresh stdio server, before tools are registered. The HTTP server sorts
        on its own ``list_tools`` path and must not pass through here.

    Returns
    -------
    MCPServer
        The same server, listing tools by name whenever it is asked.
    """
    listed = server.list_tools

    async def list_tools() -> list[Any]:
        tools = await listed()
        return sorted(tools, key=lambda tool: tool.name)

    object.__setattr__(server, "list_tools", list_tools)
    return server


async def _answered(query: Awaitable[str]) -> str:
    """Return the answer of a hub query, or say to the client that none came.

    The SDK keeps the text of an ordinary exception on the server. It passes the
    text of a resource error on, as an error of the resource or of the tool.
    """
    from mcp.server.mcpserver.exceptions import ResourceError

    try:
        return await query
    except NoHubReplyError as missing:
        raise ResourceError(str(missing)) from missing


def _register_advisory_tools(server: MCPServer, bridge: SynapseHubBridge) -> None:
    """Register routing, bidding and memory recall, which advise and change nothing."""

    @server.tool()
    async def synapse_route_task(
        task_id: str,
        limit: int = 5,
        include_zero: bool = False,
        event_store: str | None = None,
        event_store_key_file: str | None = None,
    ) -> str:
        """Return advisory route recommendations for a board task as JSON."""
        return await _answered(
            bridge.route_task(
                task_id,
                limit,
                include_zero,
                event_store,
                event_store_key_file=event_store_key_file,
            )
        )

    @server.tool()
    async def synapse_resource_bids(
        task_id: str,
        resource_kind: str | None = None,
        limit: int = 5,
        include_zero: bool = False,
    ) -> str:
        """Return advisory resource bids for a board task as JSON."""
        return await _answered(bridge.resource_bids(task_id, resource_kind, limit, include_zero))

    @server.tool()
    async def synapse_memory_recall(
        event_store: str,
        query: str,
        limit: int = 5,
        since_seq: int = 0,
        event_store_key_file: str | None = None,
    ) -> str:
        """Return deterministic local memory recall hits as JSON."""
        return await bridge.memory_recall(
            event_store,
            query,
            limit,
            since_seq,
            event_store_key_file=event_store_key_file,
        )


def build_mcp_server(
    bridge: SynapseHubBridge,
    *,
    server_loader: Callable[[], type[MCPServer]] = _require_mcp_server,
    server: MCPServer | None = None,
    views: ProjectMcpViews | None = None,
) -> MCPServer:
    """Build an MCP server whose tools and resources delegate to ``bridge``.

    Parameters
    ----------
    bridge : SynapseHubBridge
        The translation layer holding the hub connection.
    server_loader : Callable[[], type[MCPServer]], default=_require_mcp_server
        Returns the SDK server class; injectable so a missing SDK can be tested.
    server : MCPServer | None, default=None
        Configured transport server. Omission creates the original stdio server.
    views : ProjectMcpViews | None, default=None
        Project-scoped remote read views; mutations still use the original bridge.

    Returns
    -------
    MCPServer
        A server exposing the coordination tools and read-only resources.

    Raises
    ------
    RuntimeError
        When the ``mcp`` SDK is not installed.
    """
    if server is None:
        server_class = server_loader()
        server = _order_stdio_tools(server_class("synapse", version=__version__))
    reader = views if views is not None else bridge
    from synapse_channel.mcp.outcome_tools import register_mutation_tools

    register_mutation_tools(server, bridge)

    _register_work_tools(server, bridge, views)

    @server.tool()
    async def synapse_board() -> str:
        """Return the shared task/progress blackboard as JSON."""
        return await _answered(reader.board())

    @server.tool()
    async def synapse_status() -> str:
        """Return live presence, waiter, work, resource, and mailbox counts as JSON."""
        return await _answered(reader.status())

    @server.tool()
    async def synapse_state() -> str:
        """Return the live claims and checkpoints snapshot as JSON."""
        return await _answered(reader.state())

    @server.tool()
    async def synapse_manifest() -> str:
        """Return the capability manifest of advertised agents as JSON."""
        return await _answered(reader.manifest())

    @server.tool()
    async def synapse_directory() -> str:
        """Return the discovery-only capability directory as JSON."""
        return await _answered(reader.directory())

    _register_advisory_tools(server, bridge)

    @server.tool()
    async def synapse_entitlements() -> str:
        """Return a redacted local account-ledger overview without spending authority."""
        return await bridge.entitlements()

    @server.tool()
    async def synapse_app_task_status(task_id: str) -> str:
        """Read redacted state for one human app task."""
        return await bridge.app_task_status(task_id)

    @server.resource("synapse://board")
    async def board_resource() -> str:
        """Live shared task/progress blackboard."""
        return await _answered(reader.board())

    @server.resource("synapse://state")
    async def state_resource() -> str:
        """Live claims and checkpoints snapshot."""
        return await _answered(reader.state())

    @server.resource("synapse://manifest")
    async def manifest_resource() -> str:
        """Live capability manifest of advertised agents."""
        return await _answered(reader.manifest())

    @server.resource("synapse://directory")
    async def directory_resource() -> str:
        """Live discovery-only capability directory."""
        return await _answered(reader.directory())

    @server.resource("synapse://task/{task_id}")
    async def task_resource(task_id: str) -> str:
        """Read-only board task resource by task id."""
        return await _answered(reader.task_resource(task_id))

    @server.resource("synapse://agent/{agent}")
    async def agent_resource(agent: str) -> str:
        """Read-only agent card and resource-offer resource by identity."""
        return await _answered(reader.agent_resource(agent))

    @server.resource("synapse://resource-kind/{kind}")
    async def resource_kind_resource(kind: str) -> str:
        """Read-only resource-offer resource by resource kind."""
        return await _answered(reader.resource_kind_resource(kind))

    return server
