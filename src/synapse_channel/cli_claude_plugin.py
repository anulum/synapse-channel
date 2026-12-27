# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — optional Claude Code plugin onboarding command
"""Expose reversible plugin onboarding and the pinned host validator."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import tempfile
from functools import partial
from pathlib import Path
from typing import BinaryIO

from synapse_channel.claude_plugin_install import (
    MIN_CORE_VERSION,
    PLUGIN_VERSION,
    TESTED_HOST_VERSION,
    ClaudePluginInstallError,
    PluginInspection,
    apply_plugin,
    inspect_plugin,
    plugin_naming_mode,
    render_plugin,
)
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.client.agent import default_hub_uri
from synapse_channel.core import process_launch
from synapse_channel.host_versions import HOST_COMMAND_SECONDS, host_admitted


def _host_binary(explicit: str | None) -> str:
    """Resolve the host validator without invoking a model turn."""
    candidate = explicit or "claude"
    resolved = shutil.which(candidate)
    if resolved is None:
        raise ClaudePluginInstallError("Claude Code executable is unavailable")
    return str(Path(resolved).resolve())


def _validate(host: str, path: Path) -> bool:
    """Run the host's strict plugin validator on a complete plugin directory."""
    result = process_launch.run(
        [host, "plugin", "validate", "--strict", "--json", str(path)],
        stdout=process_launch.PIPE,
        stderr=process_launch.PIPE,
        text=True,
        timeout=HOST_COMMAND_SECONDS,
    )
    return result.returncode == 0


def _run_probe(argv: list[str], output: BinaryIO) -> int:
    """Read plain machine-checked output even when the caller forces terminal colours."""
    result = process_launch.run(
        argv,
        env={**os.environ, "PYTHON_COLORS": "0", "NO_COLOR": "1"},
        stdout=output,
        stderr=process_launch.DEVNULL,
        timeout=HOST_COMMAND_SECONDS,
    )
    return result.returncode


def _command_output(binary: str, *command: str) -> str:
    """Read at most 64 KiB of probe output from the selected installation."""
    with tempfile.TemporaryFile() as output:
        if _run_probe([binary, *command], output):
            return ""
        output.seek(0)
        data = output.read(65_537)
    return data.decode("utf-8", errors="replace") if len(data) <= 65_536 else ""


def _host_version(host: str) -> str:
    """Read the selected Claude Code host's version."""
    version = _command_output(host, "--version").strip()
    if not version:
        raise ClaudePluginInstallError("Claude Code version probe failed")
    return version


def _require_options(label: str, help_text: str, required: set[str]) -> None:
    """Require declarations for the recipe flags, ignoring mentions in descriptions."""
    declared = set(re.findall(r"^  (--[a-z0-9-]+)(?=[ \t]|$)", help_text, re.MULTILINE))
    missing = required - declared
    if missing:
        options = ", ".join(sorted(missing))
        raise ClaudePluginInstallError(f"selected Synapse {label} lacks {options} support")


def _admit_commands(binary: str, token_file: bool, native: bool) -> None:
    """Check both installed commands before staging a fixed or native plugin."""
    mcp_options = {"--name", "--uri"}
    hook_options = {"--identity", "--uri", "--ready-timeout"}
    if token_file:
        mcp_options.add("--token-file")
        hook_options.add("--token-file")
    mcp = _command_output(binary, "mcp", "--help")
    if native:
        clients = re.search(r"^  --native-client\s+\{([^}]+)\}", mcp, re.MULTILINE)
        if clients is None or "claude" not in clients[1].split(","):
            raise ClaudePluginInstallError(
                "selected Synapse MCP command lacks native Claude support"
            )
        hook_options.add("--native-session")
    _require_options("MCP command", mcp, mcp_options)
    hook = _command_output(binary, "adapters", "claude-claim-hook", "--help")
    _require_options("claim hook", hook, hook_options)


def _core_supported(binary: str) -> bool:
    """Admit only an installed Synapse command at the plugin's minimum version."""
    version = _command_output(binary, "--version").strip()
    match = re.match(r"synapse-channel (\d+)\.(\d+)\.(\d+)", version)
    minimum = tuple(int(part) for part in MIN_CORE_VERSION.split("."))
    return match is not None and tuple(map(int, match.groups())) >= minimum


def _admit_install(args: argparse.Namespace) -> tuple[str, str, str]:
    """Return the host, its version and the Synapse executable once all three are admitted."""
    host = _host_binary(args.claude_bin)
    observed = _host_version(host)
    if not host_admitted(observed, TESTED_HOST_VERSION, args.accept_host_version):
        raise ClaudePluginInstallError(
            f"Claude Code {observed} is unverified; tested host is {TESTED_HOST_VERSION}"
            "; --accept-host-version VERSION installs on one other exact version"
        )
    binary = shutil.which(args.synapse_bin or "synapse")
    if binary is None or not _core_supported(binary):
        raise ClaudePluginInstallError(
            f"selected Synapse command must be version {MIN_CORE_VERSION} or newer"
        )
    return host, observed, str(Path(binary).resolve())


def _preview(args: argparse.Namespace, before: PluginInspection) -> dict[str, object]:
    """Validate the proposed naming mode and render its files without installing them."""
    native = plugin_naming_mode(args.operation, args.native_session, before)
    if args.operation in {"install", "upgrade"}:
        render_plugin(
            identity=args.identity,
            uri=args.uri,
            token_file=Path(args.token_file) if args.token_file else None,
            synapse_bin=args.synapse_bin,
            native_session=native,
        )
    return {
        "operation": args.operation,
        "state": before.state,
        "target": str(before.path),
        "plugin_version": PLUGIN_VERSION,
        "would_change": (
            before.state == "absent" if args.operation == "install" else before.state == "owned"
        ),
    }


def _command(args: argparse.Namespace) -> int:
    """Run one non-model plugin operation and print a secret-free JSON verdict."""
    root = Path(args.config_root).expanduser()
    action = args.action
    try:
        before = inspect_plugin(root)
        choice = getattr(args, "native_session", None)
        if action in {"inspect", "diagnose"}:
            plugin_naming_mode(action, choice, before)
        verdict: dict[str, object]
        if action == "inspect":
            verdict = {"state": before.state, "version": before.version, "path": str(before.path)}
        elif action == "diagnose":
            host = _host_binary(args.claude_bin)
            version = _host_version(host)
            valid = before.state == "owned" and _validate(host, before.path)
            verdict = {
                "state": before.state,
                "version": before.version,
                "host_version": version,
                "tested_host_version": TESTED_HOST_VERSION,
                "minimum_core_version": MIN_CORE_VERSION,
                "host_valid": valid,
            }
            print(json.dumps(verdict, sort_keys=True))
            return 0 if valid else 1
        elif action == "dry-run":
            verdict = _preview(args, before)
        else:
            admit = None
            validate = None
            hosts: dict[str, object] = {}
            binary = args.synapse_bin
            if action in {"install", "upgrade"}:
                host, version, binary = _admit_install(args)
                hosts = {"host_version": version, "tested_host_version": TESTED_HOST_VERSION}
                admit = partial(_admit_commands, binary, bool(args.token_file))
                validate = partial(_validate, host)
            result = apply_plugin(
                action,
                config_root=root,
                identity=args.identity,
                uri=args.uri,
                token_file=Path(args.token_file) if args.token_file else None,
                synapse_bin=binary,
                native_session=choice,
                admit=admit,
                validate=validate,
            )
            verdict = {
                "action": action,
                "state": result.state,
                "version": result.version,
                "path": str(result.path),
                **hosts,
            }
        print(json.dumps(verdict, sort_keys=True))
        return 0
    except (ClaudePluginInstallError, OSError, ValueError, process_launch.TimeoutExpired) as exc:
        print(f"Claude plugin operation failed: {exc}", file=sys.stderr)
        return 2


def add_parser(subparsers: _SubParsers) -> None:
    """Register the optional Claude Code plugin command under ``adapters``."""
    parser = subparsers.add_parser(
        "claude-plugin", help="Inspect, validate and reversibly install the Claude Code plugin."
    )
    parser.add_argument(
        "action", choices=("inspect", "dry-run", "install", "upgrade", "diagnose", "uninstall")
    )
    parser.add_argument(
        "--config-root",
        default=os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude")),
        help="Claude Code profile root; defaults to CLAUDE_CONFIG_DIR or ~/.claude.",
    )
    parser.add_argument(
        "--native-session",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=(
            "Bind the installed MCP and claim hook to each Claude session. "
            "Upgrades preserve the installed mode."
        ),
    )
    parser.add_argument("--identity", default="", help="Exact project/seat hub identity.")
    parser.add_argument("--uri", default=default_hub_uri(), help="Hub WebSocket URI.")
    parser.add_argument("--token-file", default=None, help="Owner-only hub token file path.")
    parser.add_argument("--synapse-bin", default=None, help="Synapse executable path.")
    parser.add_argument("--claude-bin", default=None, help="Claude Code executable path.")
    parser.add_argument(
        "--accept-host-version",
        metavar="VERSION",
        default=None,
        help="Install or upgrade on this exact host version, which the project has not tested.",
    )
    parser.add_argument(
        "--operation",
        choices=("install", "upgrade", "uninstall"),
        default="install",
        help="Operation to preview with dry-run.",
    )
    parser.set_defaults(func=_command)
