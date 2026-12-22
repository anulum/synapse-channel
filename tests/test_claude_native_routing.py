# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — native plugin routing and live claim ownership
"""Drive the installed Claude recipe against isolated hub, relay and Git state."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import TextContent

from cli_e2e_helpers import git_repo, isolated_hub, run_cli
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.claude_plugin_install import apply_plugin

_FIRST = "37a77347-02f6-4183-8312-79ee6563373b"
_SECOND = "dca04c3b-f014-4d13-9f58-c5a9894024f8"
_PREFIX = "demo/claude"


def _install(home: Path, uri: str) -> Path:
    """Install the managed native recipe for subsequent real child launches."""
    exe = shutil.which("synapse")
    assert exe is not None
    return apply_plugin(
        "install",
        config_root=home / ".claude",
        identity=_PREFIX,
        uri=uri,
        synapse_bin=exe,
        native_session=True,
    ).path


@asynccontextmanager
async def _bridge(
    plugin: Path, repo: Path, home: Path, uuid: str, *, hub_source: bool = True
) -> AsyncIterator[ClientSession]:
    """Start one real MCP session from the installed executable and argument vector."""
    child = json.loads((plugin / ".mcp.json").read_bytes())["mcpServers"]["synapse"]
    env = {
        "SYN_HOME": str(home),
        "CLAUDE_CODE_SESSION_ID": uuid,
        "HOME": str(home),
        "USERPROFILE": str(home),
        "PATH": os.environ["PATH"],
    }
    if hub_source:
        env["SYN_INBOX_SOURCE"] = "hub"
    params = StdioServerParameters(command=child["command"], args=child["args"], env=env, cwd=repo)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        await client.initialize()
        yield client


async def _view(client: ClientSession, tool: str) -> dict[str, Any]:
    """Decode a structured status or inbox reply from the running server."""
    result = await client.call_tool(tool, {})
    assert not result.is_error
    part = result.content[0]
    assert isinstance(part, TextContent)
    value = json.loads(part.text)
    assert isinstance(value, dict)
    return value


def _send(uri: str, repo: Path, target: str, body: str, *, online: bool = True) -> None:
    """Wait for a receipt on the fixture hub before checking either inbox."""
    result = run_cli(
        "send",
        "--name",
        "demo/peer",
        "--target",
        target,
        "--receipt-timeout",
        "5",
        body,
        uri=uri,
        cwd=repo,
    )
    if online:
        assert result.ok(), result.output
    else:
        assert not result.ok() and f"no online recipient matched {target}" in result.output


def _hook(
    plugin: Path, repo: Path, uuid: str | None, tool: str, *, producer: str | None = None
) -> str:
    """Return the generated hook process's permission verdict for the test event."""
    guard = json.loads((plugin / "hooks/hooks.json").read_bytes())["hooks"]["PreToolUse"][0][
        "hooks"
    ][0]
    payload = {
        "hook_event_name": "PreToolUse",
        "session_id": uuid,
        "tool_use_id": "fixture-tool",
        "cwd": str(repo),
        "tool_name": tool,
        "tool_input": {"command": "git status"}
        if tool == "Bash"
        else {"file_path": str(repo / "owned.txt")},
    }
    environment = dict(os.environ)
    if producer is None:
        environment.pop("CLAUDE_CODE_SESSION_ID", None)
    else:
        environment["CLAUDE_CODE_SESSION_ID"] = producer
    result = subprocess.run(
        [guard["command"], *guard["args"]],
        input=json.dumps(payload),
        cwd=repo,
        env=environment,
        text=True,
        capture_output=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    if not result.stdout.strip():
        return "allow"
    return str(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"])


def _check_fixed_claim(plugin: Path, repo: Path, uri: str) -> None:
    """A claim held by the old unsuffixed prefix gives the native hook no rights."""
    claimed = run_cli(
        "git-claim",
        "fixed-claim",
        "--paths",
        "owned.txt",
        "--auto-release-on",
        "manual",
        "--name",
        _PREFIX,
        uri=uri,
        cwd=repo,
    )
    assert claimed.ok(), claimed.output
    assert _hook(plugin, repo, _FIRST, "Edit") == "deny"
    released = run_cli("release", "--name", _PREFIX, "--uri", uri, "--", "fixed-claim", cwd=repo)
    assert released.ok(), released.output


def _check_duplicate(repo: Path, home: Path, uri: str) -> None:
    """A second child for the same UUID refuses while its installed bridge is connected."""
    duplicate = run_cli(
        "mcp",
        "--name",
        _PREFIX,
        "--native-client",
        "claude",
        uri=uri,
        cwd=repo,
        env={"SYN_HOME": str(home), "CLAUDE_CODE_SESSION_ID": _FIRST},
    )
    assert duplicate.returncode == 1 and "already active" in duplicate.stderr


async def test_two_installed_bridges_route_messages_and_claim_hooks(tmp_path: Path) -> None:
    """Each host session sees its exact hub mail and exercises only its own worktree claim."""
    repo = git_repo(tmp_path / "repo")
    (repo / "owned.txt").write_text("fixture", encoding="utf-8")
    home = tmp_path / "runtime"
    home.mkdir()
    one, two = f"{_PREFIX}-{_FIRST}", f"{_PREFIX}-{_SECOND}"
    with isolated_hub(tmp_path) as hub:
        plugin = _install(home, hub.uri)
        async with (
            _bridge(plugin, repo, home, _FIRST) as first,
            _bridge(plugin, repo, home, _SECOND) as second,
        ):
            assert (await _view(first, "synapse_status"))["identity"] == one
            assert (await _view(second, "synapse_status"))["identity"] == two
            _check_duplicate(repo, home, hub.uri)
            _send(hub.uri, repo, one, "first note")
            _send(hub.uri, repo, two, "second note")
            _send(hub.uri, repo, _PREFIX, "prefix note", online=False)
            for bridge, identity in [(first, one), (second, two)]:
                for verb, source in (("synapse_inbox_page", "hub"), ("synapse_inbox", hub.uri)):
                    page = await _view(bridge, verb)
                    assert page["source"] == source
                    assert [row["target"] for row in page["messages"]] == [identity]
            sent = await first.call_tool(
                "synapse_send", {"target": two, "message": "reply from first"}
            )
            assert not sent.is_error
            matches = (await _view(second, "synapse_inbox_page"))["messages"]
            assert any(row["sender"] == one and row["target"] == two for row in matches)
            _check_fixed_claim(plugin, repo, hub.uri)
            lease = await first.call_tool(
                "synapse_git_claim", {"task_id": "edit-fixture", "whole_worktree": True}
            )
            assert not lease.is_error
            for tool in ("Edit", "Write", "Bash"):
                assert _hook(plugin, repo, _FIRST, tool) == "allow"
                assert _hook(plugin, repo, _SECOND, tool) == "deny"
            assert _hook(plugin, repo, _FIRST, "Edit", producer=_FIRST) == "allow"
            assert _hook(plugin, repo, None, "Edit") == "deny"
            assert _hook(plugin, repo, _FIRST, "Edit", producer=_SECOND) == "deny"
            assert _hook(plugin, repo, " " + _FIRST, "Edit") == "deny"
            assert _hook(plugin, repo, "invalid", "Write") == "deny"
    assert _hook(plugin, repo, _FIRST, "Edit") == "deny"


async def test_native_relay_cursors_survive_a_session_restart(tmp_path: Path) -> None:
    """Consume a real relay feed across a restart without consuming the sibling's cursor."""
    repo = git_repo(tmp_path / "repo")
    home = tmp_path / "runtime"
    home.mkdir()
    one, two = f"{_PREFIX}-{_FIRST}", f"{_PREFIX}-{_SECOND}"
    with isolated_hub(tmp_path, extra_args=("--relay-log", str(home / "feed.ndjson"))) as hub:
        plugin = _install(home, hub.uri)
        async with (
            _bridge(plugin, repo, home, _FIRST, hub_source=False) as first,
            _bridge(plugin, repo, home, _SECOND, hub_source=False) as second,
        ):
            assert (await _view(first, "synapse_status"))["identity"] == one
            assert (await _view(second, "synapse_status"))["identity"] == two
            _send(hub.uri, repo, one, "first note")
            _send(hub.uri, repo, two, "second note")
            page = await _view(first, "synapse_inbox")
            assert page["available"] and [row["target"] for row in page["messages"]] == [one]
        async with _bridge(plugin, repo, home, _FIRST, hub_source=False) as resumed:
            assert (await _view(resumed, "synapse_status"))["identity"] == one
            _send(hub.uri, repo, one, "follow-up")
            rows = (await _view(resumed, "synapse_inbox"))["messages"]
            assert [row["target"] for row in rows] == [one]
            assert "follow-up" in str(rows)
        async with _bridge(plugin, repo, home, _SECOND, hub_source=False) as sibling:
            rows = (await _view(sibling, "synapse_inbox"))["messages"]
            assert [row["target"] for row in rows] == [two]
