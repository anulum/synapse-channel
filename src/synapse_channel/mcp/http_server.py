# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — authenticated HTTP MCP dispatch
"""Reuse registered MCP business actions behind project and resource limits."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, TypeAlias
from urllib.parse import unquote, urlsplit

from anyio import fail_after
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp.types import (
    CallToolResult,
    InputRequiredResult,
    Resource,
    ResourceTemplate,
    TextContent,
    Tool,
)
from pydantic import AnyUrl, TypeAdapter

from synapse_channel import __version__
from synapse_channel.mcp.claim_actions import REPLAYED_RELEASE_NOTE
from synapse_channel.mcp.http_agent import HTTP_OPERATION_ID
from synapse_channel.mcp.http_arguments import HttpArgumentPolicy, authorize_read_arguments
from synapse_channel.mcp.http_config import MUTATION_TOOLS
from synapse_channel.mcp.http_inbox_bound import fit_inbox_page
from synapse_channel.mcp.http_operation_arguments import http_tool_schema, mutation_arguments
from synapse_channel.mcp.http_policy import HttpOperationPolicy
from synapse_channel.mcp.http_views import ProjectMcpViews
from synapse_channel.mcp.outcome import MCP_OUTCOME_ID
from synapse_channel.mcp.reply_exchange import DEFAULT_OPERATION_TIMEOUT

# The SDK constructs Context directly. Pydantic gives Context[None, Any] a
# distinct subclass, so keep the specialization for static checks only.
if TYPE_CHECKING:
    _HttpContext: TypeAlias = Context[None, Any]
else:
    _HttpContext: TypeAlias = Context

_REPLY = TypeAdapter(object)
_MUTATION_SUCCESS = {
    "synapse_claim": "claim granted:",
    "synapse_release": "released '",
    "synapse_handoff": "handed off '",
    "synapse_task_declare": "declared '",
    "synapse_task_update": "updated '",
    "synapse_send": "sent to ",
}

_RESOURCE_ACTIONS = {
    "synapse://board": "synapse_board",
    "synapse://state": "synapse_state",
    "synapse://manifest": "synapse_manifest",
    "synapse://directory": "synapse_directory",
}
_TEMPLATE_ACTIONS = {
    "synapse://task/{task_id}": "synapse_board",
    "synapse://agent/{agent}": "synapse_manifest",
    "synapse://resource-kind/{kind}": "synapse_state",
}


def _release_text_confirms(text: str, expected: str) -> bool:
    """Accept the fresh receipt, or that receipt followed by the replay note."""
    return text == expected or text == f"{expected}\n{REPLAYED_RELEASE_NOTE}"


def qualify_mutation_result(value: object, *, name: str, task_id: object, seat: str) -> None:
    """Retain the shared native envelope while refusing unsuccessful remote actions.

    A scoped exchange observation survives refusal; it does not establish the
    requested business effect. The fixed error text hides local diagnostics.
    """
    if not isinstance(value, CallToolResult) or value.structured_content is None:
        raise RuntimeError("remote MCP mutation result unavailable")
    structured = value.structured_content
    text = structured.get("result")
    outcome = structured.get("execution_outcome")
    if not isinstance(text, str) or not isinstance(outcome, dict):
        raise RuntimeError("remote MCP mutation result unavailable")
    expected = (
        f"released '{task_id}' with receipt owner '{seat}'"
        if name == "synapse_release"
        else _MUTATION_SUCCESS[name]
    )
    confirmed = (
        _release_text_confirms(text, expected)
        if name == "synapse_release"
        else text.startswith(expected)
    )
    if value.is_error or not confirmed:
        message = "remote MCP operation refused or unavailable"
        value.content = [TextContent(type="text", text=message)]
        value.structured_content = {"result": message, "execution_outcome": outcome}
        value.is_error = True


class HttpMcpServer(MCPServer[None]):
    """Apply remote authority while preserving the shared tool registration.

    The constructor bounds the remote limits and fills missing instructions
    from the build identity.

    Parameters
    ----------
    policy : HttpOperationPolicy
        Current issuer and operator admission for the bound seat.
    views : ProjectMcpViews
        Project-filtered public reads.
    operation_timeout : float, default=DEFAULT_OPERATION_TIMEOUT
        Upper bound including waiting for the single bridge dispatcher.
    reply_bytes : int, default=262144
        Maximum serialized content returned by an action or resource.
    **settings : Any
        Native SDK authentication settings (``token_verifier``, ``auth``). The
        transport and session limits belong to :meth:`streamable_http_app`.

    Raises
    ------
    ValueError
        If ``operation_timeout`` is not above 0 and at most 60 seconds, or
        ``reply_bytes`` is not from 1024 through 1048576.

    Notes
    -----
    One dispatcher serializes bridge correlation. The application also bounds
    admitted HTTP requests, so waiting tasks cannot grow without a fixed limit.
    """

    def __init__(
        self,
        policy: HttpOperationPolicy,
        views: ProjectMcpViews,
        *,
        operation_timeout: float = DEFAULT_OPERATION_TIMEOUT,
        reply_bytes: int = 262144,
        **settings: Any,
    ) -> None:
        if not 0 < operation_timeout <= 60 or not 1024 <= reply_bytes <= 1048576:
            raise ValueError("invalid remote MCP operation limits")
        self.policy = policy
        self.views = views
        self.arguments = HttpArgumentPolicy(views.bridge, policy.project)
        self.operation_timeout = operation_timeout
        self.reply_bytes = reply_bytes
        self.dispatch = asyncio.Lock()
        from synapse_channel.build_identity import mcp_instructions

        instructions = settings.pop("instructions", None)
        if not isinstance(instructions, str) or not instructions.strip():
            instructions = mcp_instructions()
        super().__init__("synapse", instructions=instructions, version=__version__, **settings)

    def _fits(self, value: object) -> bool:
        """Measure one serialised reply against the configured limit."""
        return len(_REPLY.dump_json(value)) <= self.reply_bytes

    def _bound(self, value: object) -> None:
        """Refuse an oversized reply before content is handed to the HTTP encoder."""
        if not self._fits(value):
            raise RuntimeError("remote MCP reply exceeds configured limit")

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        context: _HttpContext | None = None,
    ) -> CallToolResult | InputRequiredResult:
        """Authorise and execute one registered tool with a stable mutation key.

        Every refusal or failure becomes one fixed :class:`ToolError`, which the
        SDK returns as an error result and logs without a traceback.
        """
        token = None
        outcome_token = None
        try:
            with fail_after(self.operation_timeout):
                async with self.dispatch:
                    await self.policy.authorize(name)
                    authorize_read_arguments(name, arguments)
                    if name in MUTATION_TOOLS:
                        meta = context.request_context.meta if context is not None else None
                        operation, arguments = mutation_arguments(arguments, meta)
                        await self.arguments.authorize(name, arguments)
                        token = HTTP_OPERATION_ID.set(operation)
                        scope = f"{self.policy.seat.seat}\0{name}\0{operation}".encode()
                        outcome_token = MCP_OUTCOME_ID.set(
                            "mcp-" + hashlib.sha256(scope).hexdigest()
                        )
                    result = await super().call_tool(name, arguments, context)
                    if name in MUTATION_TOOLS:
                        qualify_mutation_result(
                            result,
                            name=name,
                            task_id=arguments.get("task_id"),
                            seat=self.policy.seat.seat,
                        )
                    if name == "synapse_inbox_page":
                        fit_inbox_page(result, self._fits)
                    self._bound(result)
                    return result
        except Exception:
            raise ToolError("remote MCP operation refused or unavailable") from None
        finally:
            if token is not None:
                HTTP_OPERATION_ID.reset(token)
            if outcome_token is not None:
                MCP_OUTCOME_ID.reset(outcome_token)

    async def _allowed(self, action: str) -> bool:
        """Check live authority without exposing removed grants in discovery."""
        try:
            await self.policy.authorize(action)
        except PermissionError:
            return False
        return True

    async def list_tools(self) -> list[Tool]:
        """Advertise permitted tools in tool-name order."""
        permitted = [
            http_tool_schema(tool)
            for tool in await super().list_tools()
            if await self._allowed(tool.name)
        ]
        return sorted(permitted, key=lambda tool: tool.name)

    async def list_resources(self) -> list[Resource]:
        """Remove fixed resources whose corresponding read permission was revoked."""
        return [
            item
            for item in await super().list_resources()
            if await self._allowed(_RESOURCE_ACTIONS[str(item.uri)])
        ]

    async def list_resource_templates(self) -> list[ResourceTemplate]:
        """Advertise only scoped read templates with current read authority."""
        return [
            item
            for item in await super().list_resource_templates()
            if await self._allowed(_TEMPLATE_ACTIONS[item.uri_template])
        ]

    async def read_resource(
        self, uri: AnyUrl | str, context: _HttpContext | None = None
    ) -> Iterable[ReadResourceContents] | InputRequiredResult:
        """Read project views directly so SDK diagnostics cannot log hub contents.

        Every refusal or failure becomes one fixed :class:`ResourceError`, which
        the SDK answers as a JSON-RPC error and logs without a traceback.
        """
        try:
            with fail_after(self.operation_timeout):
                async with self.dispatch:
                    value = str(uri)
                    action = _RESOURCE_ACTIONS.get(value)
                    if action is not None:
                        await self.policy.authorize(action)
                        reads = {
                            "synapse://board": self.views.board,
                            "synapse://state": self.views.state,
                            "synapse://manifest": self.views.manifest,
                            "synapse://directory": self.views.directory,
                        }
                        content = await reads[value]()
                    else:
                        content = await self._dynamic_resource(value)
                    self._bound(content)
                    return [ReadResourceContents(content=content, mime_type="text/plain")]
        except Exception:
            raise ResourceError("remote MCP resource refused or unavailable") from None

    async def _dynamic_resource(self, value: str) -> str:
        """Validate a resource identifier and resolve it through scoped public views."""
        uri = urlsplit(value)
        if (
            uri.scheme != "synapse"
            or uri.query
            or uri.fragment
            or uri.username is not None
            or uri.password is not None
            or uri.port is not None
        ):
            raise PermissionError("remote MCP resource denied")
        identifier = unquote(uri.path.removeprefix("/"))
        if not identifier or len(identifier) > 256:
            raise PermissionError("remote MCP resource denied")
        if uri.netloc == "task":
            await self.policy.authorize("synapse_board")
            return await self.views.task_resource(identifier)
        if uri.netloc == "agent":
            await self.policy.authorize("synapse_manifest")
            return await self.views.agent_resource(identifier)
        if uri.netloc == "resource-kind":
            await self.policy.authorize("synapse_state")
            return await self.views.resource_kind_resource(identifier)
        raise PermissionError("remote MCP resource denied")
