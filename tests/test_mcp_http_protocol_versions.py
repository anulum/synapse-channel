# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — MCP protocol version negotiation and JSON-RPC error codes
"""Version negotiation and error codes of the production HTTPS MCP router.

These tests pin what MCP SDK 2.4.1 behind the production router actually
answers on the wire, including one known deviation, so that an SDK upgrade
that changes any of them fails here instead of silently changing the
published contract:

- a session negotiated at ``2025-11-25`` still accepts a request whose
  ``MCP-Protocol-Version`` header names another supported version.

The router serves the handshake revisions and exactly ``2026-07-28``. Any
other ``MCP-Protocol-Version`` header is refused before the SDK sees it, as
SDK 1.30 refused an unsupported version. A stateless request carries no
session, so each one repeats the host, bearer and capacity checks.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx2
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from mcp.types.version import HANDSHAKE_PROTOCOL_VERSIONS

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import running_hub
from mcp_http_helpers import access_token, https_server, provision
from synapse_channel.core.hub import SynapseHub
from synapse_channel.mcp.http_application import SERVED_PROTOCOL_VERSIONS, build_http_mcp_app

LATEST = "2025-11-25"
STATELESS = "2026-07-28"
SUPPORTED = ("2024-11-05", "2025-03-26", "2025-06-18", LATEST)


def test_served_versions_add_only_the_stateless_revision() -> None:
    """The served set is the handshake revisions plus exactly one modern revision."""
    assert HANDSHAKE_PROTOCOL_VERSIONS == SUPPORTED
    assert SERVED_PROTOCOL_VERSIONS == (*SUPPORTED, STATELESS)


def _initialize(version: str) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": version,
            "capabilities": {},
            "clientInfo": {"name": "version-contract", "version": "1"},
        },
    }


async def test_versions_and_error_codes_on_the_production_router(tmp_path: Path) -> None:
    """Negotiation, header validation and JSON-RPC errors as SDK 2.4.1 answers them."""
    issuer = Ed25519PrivateKey.generate()
    grants = tmp_path / "grants.json"
    trust = provision(grants, issuer)
    async with running_hub(
        SynapseHub(identity_trust_bundle=trust, require_identity_binding=True)
    ) as (_, uri):
        app = build_http_mcp_app(
            auth_file=grants,
            project="ALPHA",
            hub_uri=uri,
            allowed_hosts=["127.0.0.1:*"],
            allowed_origins=[],
        )
        async with (
            https_server(app, tmp_path) as (url, tls),
            httpx2.AsyncClient(
                verify=tls,
                timeout=HANG_GUARD_SECONDS,
                trust_env=False,
                headers={
                    "Authorization": "Bearer " + access_token(issuer),
                    "Accept": "application/json, text/event-stream",
                },
            ) as client,
        ):
            endpoint = url + "/mcp"
            # Every supported version is negotiated as requested; an unknown one gets LATEST.
            for version in SUPPORTED:
                answer = await client.post(endpoint, json=_initialize(version))
                assert answer.status_code == 200
                assert answer.json()["result"]["protocolVersion"] == version
            for requested in ("1999-01-01", STATELESS):
                unknown = await client.post(endpoint, json=_initialize(requested))
                assert unknown.json()["result"]["protocolVersion"] == LATEST

            started = await client.post(endpoint, json=_initialize(LATEST))
            headers = {
                "Mcp-Session-Id": started.headers["mcp-session-id"],
                "MCP-Protocol-Version": LATEST,
            }
            ready = await client.post(
                endpoint,
                headers=headers,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
            assert ready.status_code == 202

            async def call(body: dict[str, Any] | bytes, **extra: str) -> httpx2.Response:
                merged = {**headers, **extra}
                if isinstance(body, bytes):
                    merged["Content-Type"] = "application/json"
                    return await client.post(endpoint, headers=merged, content=body)
                return await client.post(endpoint, headers=merged, json=body)

            listing = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
            bogus = await call(listing, **{"MCP-Protocol-Version": "bogus"})
            assert bogus.status_code == 400
            assert bogus.json()["error"]["code"] == -32600
            assert "Unsupported protocol version: bogus" in bogus.json()["error"]["message"]
            assert "mcp-session-id" not in {name.lower() for name in bogus.headers}
            envelope = {
                "io.modelcontextprotocol/protocolVersion": STATELESS,
                "io.modelcontextprotocol/clientCapabilities": {},
            }
            listed_names: list[str] = []
            stateless_requests: tuple[tuple[str, dict[str, object], str | None], ...] = (
                ("tools/list", {"_meta": envelope}, None),
                ("tools/list", {"_meta": envelope}, None),
                (
                    "tools/call",
                    {"name": "synapse_board", "arguments": {}, "_meta": envelope},
                    "synapse_board",
                ),
            )
            for rpc_method, rpc_params, tool_name in stateless_requests:
                stateless_headers = {"MCP-Protocol-Version": STATELESS, "Mcp-Method": rpc_method}
                if tool_name is not None:
                    stateless_headers["Mcp-Name"] = tool_name
                stateless = await client.post(
                    endpoint,
                    headers=stateless_headers,
                    json={"jsonrpc": "2.0", "id": 9, "method": rpc_method, "params": rpc_params},
                )
                assert stateless.status_code == 200, stateless.text
                assert "mcp-session-id" not in {name.lower() for name in stateless.headers}
                if rpc_method == "tools/list":
                    names = [item["name"] for item in stateless.json()["result"]["tools"]]
                    assert names == sorted(names)
                    assert names[0] == "synapse_board"
                    listed_names.append(str(names))
                else:
                    assert stateless.json()["result"]["isError"] is False
            assert listed_names[0] == listed_names[1]
            async with httpx2.AsyncClient(
                verify=tls, timeout=HANG_GUARD_SECONDS, trust_env=False
            ) as bare:
                anonymous = await bare.post(
                    endpoint,
                    headers={
                        "MCP-Protocol-Version": STATELESS,
                        "Mcp-Method": "tools/list",
                        "Accept": "application/json, text/event-stream",
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": 9,
                        "method": "tools/list",
                        "params": {"_meta": envelope},
                    },
                )
            assert anonymous.status_code == 401
            foreign = await client.post(
                endpoint,
                headers={
                    "Authorization": "Bearer " + access_token(issuer),
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": STATELESS,
                    "Mcp-Method": "tools/list",
                    "Host": "evil.example",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 9,
                    "method": "tools/list",
                    "params": {"_meta": envelope},
                },
            )
            assert foreign.status_code == 421
            assert b"synapse_board" not in foreign.content
            # Known deviation: another supported version in the header is accepted.
            other = await call(listing, **{"MCP-Protocol-Version": "2025-06-18"})
            assert other.status_code == 200
            assert other.json()["result"]["tools"]

            malformed = await call(b"{not json")
            assert malformed.status_code == 400
            assert malformed.json()["error"]["code"] == -32700

            # SDK 1.30 answered an unknown method -32602; SDK 2 answers JSON-RPC's -32601.
            method = await call({"jsonrpc": "2.0", "id": 3, "method": "no/such"})
            assert method.json()["error"]["code"] == -32601
            params = await call(
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": 5}}
            )
            assert params.json()["error"]["code"] == -32602

            # An unknown tool is a tool-level refusal with the generic text, not a protocol error.
            tool = await call(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {"name": "no_tool", "arguments": {}},
                }
            )
            assert tool.json()["result"] == {
                "content": [
                    {"type": "text", "text": "remote MCP operation refused or unavailable"}
                ],
                "isError": True,
            }
            policy = json.loads(grants.read_text(encoding="utf-8"))
            policy["revoked_token_ids"] = ["token-1"]
            grants.write_text(json.dumps(policy), encoding="utf-8")
            grants.chmod(0o600)
            revoked = await client.post(
                endpoint,
                headers={
                    "Authorization": "Bearer " + access_token(issuer),
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": STATELESS,
                    "Mcp-Method": "tools/list",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 9,
                    "method": "tools/list",
                    "params": {"_meta": envelope},
                },
            )
            assert revoked.status_code == 401


async def test_a_stateless_request_shares_the_global_cap(tmp_path: Path) -> None:
    """A held request leaves no room for a stateless call on the same cap."""
    issuer = Ed25519PrivateKey.generate()
    grants = tmp_path / "grants.json"
    trust = provision(grants, issuer)
    async with running_hub(
        SynapseHub(identity_trust_bundle=trust, require_identity_binding=True)
    ) as (_, uri):
        app = build_http_mcp_app(
            auth_file=grants,
            project="ALPHA",
            hub_uri=uri,
            allowed_hosts=["127.0.0.1:*"],
            allowed_origins=[],
            max_requests=1,
        )
        async with (
            https_server(app, tmp_path) as (url, tls),
            httpx2.AsyncClient(
                verify=tls,
                timeout=HANG_GUARD_SECONDS,
                trust_env=False,
                headers={
                    "Authorization": "Bearer " + access_token(issuer),
                    "Accept": "application/json, text/event-stream",
                },
            ) as client,
        ):
            endpoint = url + "/mcp"
            started = await client.post(endpoint, json=_initialize(LATEST))
            assert started.status_code == 200
            headers = {
                "Mcp-Session-Id": started.headers["mcp-session-id"],
                "MCP-Protocol-Version": LATEST,
            }
            ready = await client.post(
                endpoint,
                headers=headers,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
            assert ready.status_code == 202
            async with client.stream("GET", endpoint, headers=headers) as stream:
                assert stream.status_code == 200
                refused = await client.post(
                    endpoint,
                    headers={
                        "MCP-Protocol-Version": STATELESS,
                        "Mcp-Method": "tools/list",
                    },
                    json={
                        "jsonrpc": "2.0",
                        "id": 9,
                        "method": "tools/list",
                        "params": {
                            "_meta": {
                                "io.modelcontextprotocol/protocolVersion": STATELESS,
                                "io.modelcontextprotocol/clientCapabilities": {},
                            }
                        },
                    },
                )
            assert refused.status_code == 503
            assert refused.json() == {"error": "request capacity reached"}
