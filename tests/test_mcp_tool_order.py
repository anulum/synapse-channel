# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — deterministic MCP tool list order
"""Tool lists stay in name order on the stdio server and the HTTP server."""

from __future__ import annotations

from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from mcp_http_helpers import provision
from synapse_channel.mcp.bridge import SynapseHubBridge
from synapse_channel.mcp.http_auth import HttpTokenVerifier
from synapse_channel.mcp.http_config import RemoteSeat
from synapse_channel.mcp.http_policy import HttpOperationPolicy
from synapse_channel.mcp.http_server import HttpMcpServer
from synapse_channel.mcp.http_views import ProjectMcpViews
from synapse_channel.mcp.registration import build_mcp_server


async def test_stdio_tools_are_listed_in_name_order() -> None:
    """The stdio server returns the same name order twice, and that order is sorted."""
    server = build_mcp_server(SynapseHubBridge(request_timeout=0.05))
    first = [tool.name for tool in await server.list_tools()]
    second = [tool.name for tool in await server.list_tools()]
    assert first == second == sorted(first)
    assert first[0] == "synapse_app_task_attach"


async def test_http_tools_are_listed_in_name_order(tmp_path: Path) -> None:
    """The HTTP server sorts its own listing, independently of the stdio wrapper."""
    issuer = Ed25519PrivateKey.generate()
    grants = tmp_path / "grants.json"
    provision(grants, issuer)
    bridge = SynapseHubBridge(uri="ws://127.0.0.1:9", name="ALPHA/alice", request_timeout=0.05)
    views = ProjectMcpViews(bridge, "ALPHA")
    seat = RemoteSeat(
        seat="ALPHA/alice",
        identity_key_file=str(tmp_path / "alice.pem"),
        identity_key_id="alice-1",
        task_prefix="ALPHA/",
    )

    class _Permit(HttpOperationPolicy):
        async def authorize(self, tool: str) -> None:
            return None

    server = HttpMcpServer(
        _Permit(HttpTokenVerifier(grants), "alice", "ALPHA", seat),
        views,
    )
    build_mcp_server(bridge, server=server, views=views)
    first = [tool.name for tool in await server.list_tools()]
    second = [tool.name for tool in await server.list_tools()]
    assert first == second == sorted(first)
    assert first[0] == "synapse_app_task_attach"
