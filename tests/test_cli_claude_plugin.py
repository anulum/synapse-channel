# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Claude Code plugin CLI and real validator tests
"""Exercise public onboarding commands against an isolated host profile."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

from _platform_caps import requires_script_launch
from cli_e2e_helpers import git_repo, git_run, isolated_hub, run_cli
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel import cli
from synapse_channel.claude_plugin_install import TESTED_HOST_VERSION, render_plugin


def _invoke(root: Path, action: str, *extra: str) -> int:
    return cli.main(
        [
            "adapters",
            "claude-plugin",
            action,
            "--config-root",
            str(root),
            "--identity",
            "TEST/claude",
            "--uri",
            "ws://127.0.0.1:8876",
            *extra,
        ]
    )


def _accepting() -> tuple[str, ...]:
    """Name the version of the installed host, as a person does when it is not the tested one."""
    answer = subprocess.run(
        ["claude", "--version"],
        capture_output=True,
        text=True,
        check=True,
        timeout=HANG_GUARD_SECONDS,
    )
    version = answer.stdout.split()[0]
    return () if version == TESTED_HOST_VERSION else ("--accept-host-version", version)


def test_dry_run_and_inspect_do_not_touch_a_profile(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "profile"
    assert _invoke(root, "inspect") == 0
    assert json.loads(capsys.readouterr().out)["state"] == "absent"
    assert _invoke(root, "dry-run") == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["operation"] == "install"
    assert plan["would_change"] is True
    assert not root.exists()
    assert _invoke(root, "dry-run", "--operation", "uninstall") == 0
    assert json.loads(capsys.readouterr().out)["would_change"] is False
    assert _invoke(root, "uninstall") == 0
    assert json.loads(capsys.readouterr().out)["state"] == "absent"


def test_diagnose_and_install_fail_cleanly_for_missing_host_or_bad_identity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A failed host probe must leave the target untouched and explain the refusal."""
    root = tmp_path / "profile"
    failed = shutil.which("where.exe" if os.name == "nt" else "false")
    assert failed is not None
    assert _invoke(root, "install", "--claude-bin", failed) == 2
    assert "Claude Code version probe failed" in capsys.readouterr().err
    assert not root.exists()
    assert _invoke(root, "install", "--claude-bin", str(tmp_path / "missing")) == 2
    assert "unavailable" in capsys.readouterr().err
    assert not root.exists()


@requires_script_launch
def test_a_host_that_starts_slowly_still_names_its_version(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A busy machine needs many seconds to start a program, and the probe waits for it."""
    host = tmp_path / "slow-host"
    host.write_text("#!/bin/sh\nsleep 11\necho 9.9.9\n", encoding="utf-8")
    host.chmod(0o700)
    assert _invoke(tmp_path / "profile", "diagnose", "--claude-bin", str(host)) == 1
    assert json.loads(capsys.readouterr().out)["host_version"] == "9.9.9"


@pytest.mark.skipif(shutil.which("claude") is None, reason="Claude Code host unavailable")
def test_diagnose_absent_plugin_and_refuse_invalid_identity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Diagnose an empty profile and refuse a malformed seat before writing."""
    root = tmp_path / "profile"
    assert _invoke(root, "diagnose") == 1
    assert json.loads(capsys.readouterr().out)["host_valid"] is False
    assert _invoke(root, "install", "--identity", "invalid", *_accepting()) == 2
    assert "exact project/seat" in capsys.readouterr().err
    assert not (root / "skills/synapse-channel").exists()


@pytest.mark.skipif(shutil.which("claude") is None, reason="Claude Code host unavailable")
def test_installer_rejects_a_non_synapse_command_before_any_write(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "profile"
    assert _invoke(root, "install", "--synapse-bin", "/bin/true", *_accepting()) == 2
    assert "selected Synapse command" in capsys.readouterr().err
    assert not root.exists()


@pytest.mark.skipif(shutil.which("claude") is None, reason="Claude Code host unavailable")
def test_installer_requires_token_file_capable_synapse_and_never_embeds_secret(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Honor the same token path on the fixed install and a native upgrade."""
    binary = shutil.which("synapse")
    assert binary is not None
    root = tmp_path / "profile"
    token = tmp_path / "secret"
    token.write_text("private-test-token\n", encoding="utf-8")
    token.chmod(0o600)
    plugin = root / "skills/synapse-channel"
    for action, options, mcp_tail, hook_tail in (
        ("install", (), [], []),
        ("upgrade", ("--native-session",), ["--native-client", "claude"], ["--native-session"]),
    ):
        assert (
            _invoke(
                root,
                action,
                "--synapse-bin",
                binary,
                "--token-file",
                str(token),
                *options,
                *_accepting(),
            )
            == 0
        )
        result = capsys.readouterr()
        assert "private-test-token" not in result.out + result.err
        manifest = (plugin / ".mcp.json").read_bytes()
        assert b"private-test-token" not in manifest
        mcp = json.loads(manifest)["mcpServers"]["synapse"]
        hooks = json.loads((plugin / "hooks/hooks.json").read_bytes())["hooks"]["PreToolUse"]
        hook = hooks[0]["hooks"][0]
        assert mcp["command"] == hook["command"] == str(Path(binary).resolve())
        for command, tail in ((mcp, mcp_tail), (hook, hook_tail)):
            args = command["args"]
            assert args.count("--token-file") == 1
            assert args[args.index("--token-file") :] == [
                "--token-file",
                str(token.resolve()),
                *tail,
            ]
        assert "private-test-token" not in json.dumps([mcp, hooks])
    assert _invoke(root, "uninstall") == 0
    capsys.readouterr()


@pytest.mark.skipif(shutil.which("claude") is None, reason="Claude Code host unavailable")
def test_installer_refuses_an_unverified_claude_version(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject a probe that succeeds but reports a different program's version."""
    root = tmp_path / "profile"
    assert _invoke(root, "install", "--claude-bin", "/bin/echo") == 2
    refusal = capsys.readouterr().err
    assert "unverified" in refusal and "--accept-host-version" in refusal
    assert not root.exists()


def _refuse_incomplete_package(
    root: Path,
    action: str,
    missing: str,
    command: str,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run a real versioned installation missing one command and verify no files change."""
    binary = shutil.which("synapse")
    assert binary is not None
    package = Path(cli.__file__).parent
    incomplete = root.parent / Path(missing).with_suffix(".zip")
    with ZipFile(incomplete, "w") as archive:
        for source in package.rglob("*.py"):
            if source.name != missing:
                archive.write(source, source.relative_to(package.parent))
    accepting = _accepting()
    before = {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    with monkeypatch.context() as env:
        env.setenv("PYTHONPATH", str(incomplete), prepend=os.pathsep)
        version = subprocess.run(
            [binary, "--version"],
            capture_output=True,
            text=True,
            check=True,
            timeout=HANG_GUARD_SECONDS,
        )
        assert version.stdout.startswith("synapse-channel ")
        for mode in ((), ("--native-session",)):
            assert _invoke(root, action, "--synapse-bin", binary, *mode, *accepting) == 2
            failure = capsys.readouterr()
            assert f"selected Synapse {command}" in failure.err
            assert not failure.out
    assert {p.relative_to(root): p.read_bytes() for p in root.rglob("*") if p.is_file()} == before
    assert not list((root / "skills").glob(".synapse-*"))


@pytest.mark.skipif(shutil.which("claude") is None, reason="Claude Code host unavailable")
def test_real_host_validates_install_upgrade_and_removal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reject broken packages before staging, then complete the full real host lifecycle."""
    root = tmp_path / "profile"
    root.mkdir()
    settings = root / "settings.json"
    settings.write_text('{"theme":"dark"}\n', encoding="utf-8")
    original = settings.read_bytes()
    accepting = _accepting()
    _refuse_incomplete_package(root, "install", "cli_mcp.py", "MCP", capsys, monkeypatch)
    assert not (root / "skills").exists()
    with monkeypatch.context() as env:
        env.setenv("PYTHON_COLORS", "1")
        env.setenv("FORCE_COLOR", "1")
        assert _invoke(root, "install", *accepting) == 0
    installed = json.loads(capsys.readouterr().out)
    assert installed["state"] == "owned"
    assert installed["tested_host_version"] == TESTED_HOST_VERSION
    host_environment = dict(os.environ, CLAUDE_CONFIG_DIR=str(root))
    loaded = subprocess.run(
        ["claude", "plugin", "list", "--json"],
        env=host_environment,
        text=True,
        capture_output=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    assert loaded.returncode == 0, loaded.stderr
    assert any(
        entry["id"] == "synapse-channel@skills-dir" and entry["enabled"]
        for entry in json.loads(loaded.stdout)
    )
    details = subprocess.run(
        ["claude", "plugin", "details", "synapse-channel@skills-dir"],
        env=host_environment,
        text=True,
        capture_output=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    assert details.returncode == 0, details.stderr
    assert "Hooks (1)" in details.stdout and "MCP servers (1)" in details.stdout
    assert _invoke(root, "diagnose") == 0
    diagnosed = json.loads(capsys.readouterr().out)
    assert diagnosed["host_valid"] is True
    assert diagnosed["host_version"] == installed["host_version"]
    assert diagnosed["host_version"].split()[0] == (accepting or (TESTED_HOST_VERSION,))[-1]
    _refuse_incomplete_package(
        root, "upgrade", "cli_claude_claim_hook.py", "claim hook", capsys, monkeypatch
    )
    assert _invoke(root, "upgrade", *accepting) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "owned"
    assert _invoke(root, "uninstall") == 0
    assert json.loads(capsys.readouterr().out)["state"] == "absent"
    assert settings.read_bytes() == original


@pytest.mark.skipif(shutil.which("claude") is None, reason="Claude Code host unavailable")
async def test_installed_plugin_reads_real_hub_and_enforces_live_claim(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run the installed MCP server and claim hook against an isolated live hub."""
    mcp = pytest.importorskip("mcp")
    mcp_stdio = pytest.importorskip("mcp.client.stdio")
    root = tmp_path / "profile"
    repo = git_repo(tmp_path / "workspace")
    git_run(repo, "branch", "-M", "main")
    binary = shutil.which("synapse")
    assert binary is not None
    with isolated_hub(tmp_path) as hub:
        install = run_cli(
            "adapters",
            "claude-plugin",
            "install",
            "--config-root",
            str(root),
            "--identity",
            "TEST/claude",
            "--uri",
            hub.uri,
            "--synapse-bin",
            binary,
            *_accepting(),
        )
        assert install.returncode == 0, install.stderr
        plugin = root / "skills/synapse-channel"
        config = json.loads((plugin / ".mcp.json").read_text(encoding="utf-8"))
        server = config["mcpServers"]["synapse"]
        environment = dict(os.environ)
        environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
        monkeypatch.chdir(repo)
        params = mcp.StdioServerParameters(
            command=server["command"],
            args=server["args"],
            env=environment,
        )
        async with mcp_stdio.stdio_client(params) as (read, write):
            async with mcp.ClientSession(read, write) as session:
                await session.initialize()
                names = {tool.name for tool in (await session.list_tools()).tools}
                assert {"synapse_board", "synapse_git_claim"} <= names
                board = await session.call_tool("synapse_board", {})
                assert not board.is_error, board
                claim = await session.call_tool(
                    "synapse_git_claim", {"task_id": "plugin-claim", "paths": ["owned.txt"]}
                )
                assert not claim.is_error, claim

        hook = json.loads((plugin / "hooks/hooks.json").read_text(encoding="utf-8"))
        command = hook["hooks"]["PreToolUse"][0]["hooks"][0]
        for filename, allowed in (("owned.txt", True), ("unclaimed.txt", False)):
            target = repo / filename
            event = {
                "session_id": "plugin-host-test",
                "tool_use_id": filename,
                "cwd": str(repo),
                "hook_event_name": "PreToolUse",
                "tool_name": "Write",
                "tool_input": {"file_path": str(target), "content": "hello"},
            }
            result = subprocess.run(
                [command["command"], *command["args"]],
                input=json.dumps(event),
                text=True,
                capture_output=True,
                cwd=repo,
                env=environment,
                timeout=HANG_GUARD_SECONDS,
                check=False,
            )
            assert result.returncode == 0, result.stderr
            if allowed:
                assert result.stdout == ""
                target.write_text("hello", encoding="utf-8")
            else:
                denial = json.loads(result.stdout)["hookSpecificOutput"]
                assert denial["permissionDecision"] == "deny"
                assert not target.exists()
        assert (repo / "owned.txt").read_text(encoding="utf-8") == "hello"
        released = run_cli("release", "plugin-claim", "--name", "TEST/claude", uri=hub.uri)
        assert released.returncode == 0, released.stderr


def test_rendered_plugin_hook_blocks_when_the_hook_itself_fails() -> None:
    """The packaged plugin's PreToolUse hook carries the recipe's fail-closed setting."""
    files = render_plugin(
        identity="proj/seat",
        uri="ws://127.0.0.1:8876",
        token_file=None,
        synapse_bin=sys.executable,
    )
    hooks = json.loads(files["hooks/hooks.json"])
    (group,) = hooks["hooks"]["PreToolUse"]
    (hook,) = group["hooks"]
    assert hook["type"] == "command"
    assert hook["onFailure"] == "block"
