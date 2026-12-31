# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — real MCP Git claim recovery
"""Exercise MCP claim confirmation through the live translation bridge."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from mcp import Client, StdioServerParameters
from mcp.types import CallToolResult

from claim_outcome_helpers import ClaimProxy, claim_proxy
from cli_e2e_helpers import git_repo
from hang_guard import HUB_ANSWER_SECONDS
from hub_e2e_helpers import running_hub
from mcp_server_helpers import start_bridge
from synapse_channel.mcp.server import build_mcp_server


async def test_mcp_recovers_lost_grant_then_confirms_without_renewal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """MCP uses the same exact read-only confirmation and persists the fence."""
    monkeypatch.chdir(git_repo(tmp_path / "repo"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    async with running_hub() as (hub, upstream):
        proxy = ClaimProxy(upstream, preserve_registration=False)
        async with claim_proxy(proxy) as uri:
            handle = await start_bridge(uri, request_timeout=0.01)
            try:
                result = await handle.bridge.git_claim(
                    "T", ["a.py"], reply_timeout=HUB_ANSWER_SECONDS
                )
                assert "claim confirmed" in result
                before = hub.state.claims["T"].as_dict()
                result = await handle.bridge.git_claim(
                    "T",
                    ["a.py"],
                    reply_timeout=HUB_ANSWER_SECONDS,
                    confirm_only=True,
                )
                assert "claim confirmed" in result
                assert hub.state.claims["T"].as_dict() == before
                assert proxy.requests.count("claim") == 1
                assert handle.bridge.agent.lease_epochs["T"] == before["epoch"]
                handle.bridge.request_timeout = HUB_ANSWER_SECONDS
                assert "with receipt" in await handle.bridge.release("T")
            finally:
                await handle.close()


async def test_mcp_names_a_planned_file_that_was_written_since(tmp_path: Path) -> None:
    """The served tool says that the claim is still held, and a repeated claim covers the file."""
    repo = git_repo(tmp_path / "repo")
    async with running_hub() as (_hub, uri):
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "synapse_channel.cli", "mcp", "--uri", uri, "--name", "me"],
            env={**os.environ, "XDG_DATA_HOME": str(tmp_path / "data"), "SYN_PROJECT": ""},
            cwd=repo,
        )
        async with Client(params) as client:

            async def claim(*, confirm_only: bool) -> str:
                return str(
                    await client.call_tool(
                        "synapse_git_claim",
                        {"task_id": "T", "paths": ["new.py"], "confirm_only": confirm_only},
                    )
                )

            assert "claim granted" in await claim(confirm_only=False)
            (repo / "new.py").write_text("value = 1\n", encoding="utf-8")
            told = await claim(confirm_only=True)
            assert "is still yours, but the file at new.py was created" in told
            assert "claim granted" in await claim(confirm_only=False)
            assert "claim confirmed" in await claim(confirm_only=True)


async def test_mcp_no_response_remains_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Losing the grant and confirmation cannot authorize work or imply denial."""
    monkeypatch.chdir(git_repo(tmp_path / "repo"))
    async with running_hub() as (_hub, upstream):
        proxy = ClaimProxy(upstream, drop_snapshots=True, preserve_registration=False)
        async with claim_proxy(proxy) as uri:
            handle = await start_bridge(uri)
            try:
                result = await handle.bridge.git_claim("T", ["a.py"], reply_timeout=0.1)
                assert "claim outcome unknown" in result
                assert "confirm_only=true" in result
                assert proxy.requests.count("claim") == 1
            finally:
                await handle.close()


async def test_registered_mcp_tool_exposes_read_only_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The registered tool schema reaches exact confirmation on the real hub."""
    monkeypatch.chdir(git_repo(tmp_path / "repo"))
    async with running_hub() as (hub, uri):
        handle = await start_bridge(uri)
        try:
            server = build_mcp_server(handle.bridge)
            await server.call_tool(
                "synapse_git_claim",
                {"task_id": "T", "paths": ["a.py"], "reply_timeout": HUB_ANSWER_SECONDS},
            )
            before = hub.state.claims["T"].as_dict()
            confirmed = await server.call_tool(
                "synapse_git_claim",
                {
                    "task_id": "T",
                    "paths": ["a.py"],
                    "reply_timeout": HUB_ANSWER_SECONDS,
                    "confirm_only": True,
                },
            )
            assert isinstance(confirmed, CallToolResult)
            assert "claim confirmed" in str(confirmed) and not confirmed.is_error
            assert hub.state.claims["T"].as_dict() == before
            unknown = await server.call_tool(
                "synapse_git_claim",
                {
                    "task_id": "ABSENT",
                    "paths": ["a.py"],
                    "reply_timeout": 0.1,
                    "confirm_only": True,
                },
            )
            assert isinstance(unknown, CallToolResult)
            assert "claim outcome unknown" in str(unknown) and unknown.is_error
        finally:
            await handle.close()


@pytest.mark.parametrize("deadline", [0.0, float("nan"), 301.0])
async def test_mcp_refuses_unbounded_deadline_before_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, deadline: float
) -> None:
    """Invalid MCP waits cannot become unbounded operations."""
    monkeypatch.chdir(git_repo(tmp_path / "repo"))
    async with running_hub() as (hub, uri):
        handle = await start_bridge(uri)
        try:
            response = await handle.bridge.git_claim("T", ["a.py"], reply_timeout=deadline)
            assert (
                response
                == "git claim refused: deadline must be finite, positive and at most 300 seconds"
            )
            assert not hub.state.claims
        finally:
            await handle.close()
