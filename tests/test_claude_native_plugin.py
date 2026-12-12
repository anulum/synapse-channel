# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — Claude plugin naming and owned upgrade contracts
"""Check that the managed bridge and hook keep the same naming mode across upgrades."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from cli_e2e_helpers import git_repo, run_cli
from synapse_channel.claude_plugin_install import (
    ClaudePluginInstallError,
    apply_plugin,
    inspect_plugin,
    render_plugin,
)
from synapse_channel.cli_doctor_mcp_hosts import classify_definition, scan_host_sources


def _binary() -> str:
    """Resolve the actual installed command used by the managed recipes."""
    exe = shutil.which("synapse")
    assert exe is not None
    return exe


def test_upgrade_preserves_or_explicitly_switches_both_recipes(tmp_path: Path) -> None:
    """Preserve a selected mode across updates and explicitly restore the fixed recipe."""
    home = tmp_path / "home"
    root = home / ".claude"
    project = git_repo(tmp_path / "repo")
    binary = _binary()

    def apply(action: str, native: bool | None) -> Path:
        """Install the paired recipe with a real executable in the private profile."""
        return apply_plugin(
            action,
            config_root=root,
            identity="P/claude",
            uri="ws://127.0.0.1:1",
            synapse_bin=binary,
            native_session=native,
        ).path

    path = apply("install", None)
    managed = [p.relative_to(path) for p in path.rglob("*") if p.is_file()]
    fixed = {p: (path / p).read_bytes() for p in managed}
    apply("upgrade", True)
    native = {p: (path / p).read_bytes() for p in managed}
    assert json.loads(native[Path(".mcp.json")])["mcpServers"]["synapse"]["args"][-2:] == [
        "--native-client",
        "claude",
    ]
    hook = json.loads(native[Path("hooks/hooks.json")])["hooks"]["PreToolUse"][0]["hooks"][0]
    assert hook["args"][-1] == "--native-session"
    assert hook["command"] == str(Path(binary).resolve())
    assert inspect_plugin(root).state == "owned"
    apply("upgrade", None)
    assert {p: (path / p).read_bytes() for p in managed} == native
    report = run_cli(
        "adapters",
        "mutation-status",
        "--home",
        str(home),
        "--project",
        str(project),
        "--json",
        cwd=project,
    )
    assert report.ok(), report.stderr
    claude = next(
        row for row in json.loads(report.stdout)["providers"] if row["provider"] == "claude"
    )
    assert claude["configuration_state"] == "configured"
    assert claude["enforcement_status"] == "not-verified"
    (project / ".mcp.json").write_bytes(native[Path(".mcp.json")])
    scan = scan_host_sources(home=home, project=project, env={})
    scopes = {
        item.scope: classify_definition(
            item, synapse_binary=Path(binary), python_executable=Path(binary), which=shutil.which
        ).status
        for item in scan.definitions
    }
    assert scopes == {"plugin": "genuine", "project": "genuine"}
    apply("upgrade", False)
    assert {p: (path / p).read_bytes() for p in managed} == fixed
    apply("upgrade", None)
    assert {p: (path / p).read_bytes() for p in managed} == fixed


def _record_owned_file(directory: Path, relative: str, data: bytes) -> None:
    """Recreate the v1 receipt for an earlier or unsupported producer's file."""
    (directory / relative).write_bytes(data)
    marker = directory / ".synapse-install.json"
    receipt = json.loads(marker.read_bytes())
    assert receipt["schema"] == "synapse-claude-plugin-install.v1"
    receipt["files"][relative] = hashlib.sha256(data).hexdigest()
    marker.write_text(json.dumps(receipt), encoding="utf-8")


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("choice", [None, False, True])
def test_owned_mismatched_recipes_refuse_before_upgrade(
    tmp_path: Path, choice: bool | None, native: bool
) -> None:
    """A checksum-owned bundle with incompatible bridge and hook modes needs manual review."""
    binary = _binary()
    state = apply_plugin(
        "install",
        config_root=tmp_path,
        identity="P/claude",
        uri="ws://localhost:1",
        synapse_bin=binary,
        native_session=native,
    )
    opposite = render_plugin(
        identity="P/claude",
        uri="ws://localhost:1",
        token_file=None,
        synapse_bin=binary,
        native_session=not native,
    )
    _record_owned_file(state.path, "hooks/hooks.json", opposite["hooks/hooks.json"])
    before = {p: p.read_bytes() for p in state.path.rglob("*") if p.is_file()}
    assert inspect_plugin(tmp_path).state == "owned"
    with pytest.raises(ClaudePluginInstallError, match="unrecognised owned plugin recipe"):
        apply_plugin(
            "upgrade",
            config_root=tmp_path,
            identity="P/claude",
            uri="ws://localhost:1",
            synapse_bin=binary,
            native_session=choice,
        )
    assert {p: p.read_bytes() for p in state.path.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize(
    "args",
    [
        ("adapters", "claude-plugin", "inspect"),
        ("adapters", "claude-plugin", "diagnose"),
        ("adapters", "claude-plugin", "uninstall"),
        ("adapters", "claude-plugin", "dry-run", "--operation", "uninstall"),
        ("integrations", "inspect", "claude-code"),
        ("integrations", "install", "codex-cli"),
    ],
)
def test_an_explicit_mode_requires_a_claude_installation(
    tmp_path: Path, args: tuple[str, ...]
) -> None:
    """The public parser refuses a mode on unrelated hosts and read-only actions."""
    result = run_cli(
        *args, "--no-native-session", cwd=tmp_path, env={"CLAUDE_CONFIG_DIR": str(tmp_path)}
    )
    assert result.returncode == 2
    assert "native session option applies only" in result.stderr


@pytest.mark.parametrize("change", ["shape", "option", "extra"])
def test_owned_unknown_mcp_definition_preserves_all_files(tmp_path: Path, change: str) -> None:
    """Refuse an unrecognised owned command even when its v1 receipt matches."""
    directory = apply_plugin(
        "install",
        config_root=tmp_path,
        identity="P/claude",
        uri="ws://localhost:1",
        synapse_bin=_binary(),
    ).path
    config = json.loads((directory / ".mcp.json").read_bytes())
    if change == "shape":
        config = {"mcpServers": {}}
    elif change == "option":
        config["mcpServers"]["synapse"]["args"].append("--future-option")
    else:
        config["future"] = {}
    _record_owned_file(directory, ".mcp.json", json.dumps(config).encode())
    before = {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()}
    with pytest.raises(ClaudePluginInstallError, match="unrecognised owned plugin recipe"):
        apply_plugin("upgrade", config_root=tmp_path, native_session=True)
    assert {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()} == before


def test_upgrade_from_earlier_fixed_hook_with_a_token_file(tmp_path: Path) -> None:
    """Upgrade the earlier fixed recipe and preserve the selected token path in both modes."""
    binary = _binary()
    token = tmp_path / "token"
    token.write_text("local-fixture", encoding="utf-8")
    token.chmod(0o600)

    def apply(action: str, native: bool | None) -> Path:
        """Run an owned installation or upgrade with the same disposable credential path."""
        return apply_plugin(
            action,
            config_root=tmp_path,
            identity="P/claude",
            uri="ws://localhost:1",
            synapse_bin=binary,
            token_file=token,
            native_session=native,
        ).path

    directory = apply("install", None)
    hook_file = directory / "hooks/hooks.json"
    modern = hook_file.read_bytes()
    earlier = json.loads(modern)
    del earlier["hooks"]["PreToolUse"][0]["hooks"][0]["onFailure"]
    _record_owned_file(directory, "hooks/hooks.json", json.dumps(earlier).encode())
    apply("upgrade", None)
    assert hook_file.read_bytes() == modern
    apply("upgrade", True)
    native = {p: p.read_bytes() for p in directory.rglob("*") if p.is_file()}
    apply("upgrade", None)
    assert {p: p.read_bytes() for p in native} == native
    for recipe in (directory / ".mcp.json", hook_file):
        assert json.dumps(str(token))[1:-1].encode() in native[recipe]
        assert b"local-fixture" not in native[recipe]


def test_native_dry_run_validates_prefix_without_a_session(tmp_path: Path) -> None:
    """Preview an install without producer state and retain the fixed-mode name limit."""
    root = tmp_path / "profile"
    args = ("adapters", "claude-plugin", "dry-run", "--config-root", str(root), "--identity")
    env = {"CLAUDE_CONFIG_DIR": str(root)}
    prefix = "a" * 80 + "/client"
    preview = run_cli(*args, prefix, "--native-session", cwd=tmp_path, env=env)
    assert preview.ok() and json.loads(preview.stdout)["would_change"]
    oversized = "a" + prefix
    refused = run_cli(*args, oversized, "--native-session", cwd=tmp_path, env=env)
    assert refused.returncode == 2 and "bounded project/client prefix" in refused.stderr
    fixed = run_cli(*args, oversized, "--no-native-session", cwd=tmp_path, env=env)
    assert fixed.ok() and not root.exists()
