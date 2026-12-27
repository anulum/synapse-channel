# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — host integration catalog CLI
"""Inspect reviewed host capabilities and delegate to owned native lifecycles."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import stat
import sys
import tempfile
import uuid
from pathlib import Path
from typing import Any

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.client.agent import default_hub_uri
from synapse_channel.codex_mcp_package import CodexPackageError, apply_codex_package
from synapse_channel.core import process_launch
from synapse_channel.core.owner_private_group import write_bits_refusal
from synapse_channel.core.protocol import loads_document
from synapse_channel.host_versions import HOST_COMMAND_SECONDS, host_admitted
from synapse_channel.integration_catalog import HOSTS, HostCapability, host_capability
from synapse_channel.participants.pi_process import PiRpcProcess
from synapse_channel.participants.pi_rpc import PiRpcError

_ADAPTER_COMMAND_SECONDS = 6 * HOST_COMMAND_SECONDS
"""An adapter command starts at most five programs, and each has the limit of its own."""


def _binary(args: argparse.Namespace, capability: HostCapability) -> Path | None:
    """Resolve an exact chosen host executable without changing active profiles."""
    name = {
        "claude-code": "claude",
        "codex-cli": "codex",
        "pi": "pi",
        "opencode": "opencode",
        "gemini-cli": "gemini",
        "agy": "agy",
    }.get(capability.key)
    if name is None:
        return None
    found = shutil.which(args.host_bin or name)
    return Path(found).absolute() if found is not None else None


def _profile(args: argparse.Namespace, capability: HostCapability) -> Path:
    """Use the host's own default profile convention when no override is given."""
    if args.profile_root:
        return Path(args.profile_root).expanduser().absolute()
    if capability.key == "claude-code":
        return Path(os.environ.get("CLAUDE_CONFIG_DIR", str(Path.home() / ".claude")))
    if capability.key == "codex-cli":
        return Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
    if capability.key == "pi":
        return Path(os.environ.get("PI_CODING_AGENT_DIR", str(Path.home() / ".pi/agent")))
    return Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))


def _host_version(binary: Path | None) -> str | None:
    """Read a bounded non-model host version string or return unavailable."""
    if binary is None:
        return None
    try:
        result = process_launch.run(
            [str(binary), "--version"],
            stdout=process_launch.PIPE,
            stderr=process_launch.PIPE,
            text=True,
            timeout=HOST_COMMAND_SECONDS,
        )
    except (OSError, process_launch.TimeoutExpired):
        return None
    if result.returncode or len(result.stdout) > 512:
        return None
    return result.stdout.strip()


def _child_adapter(args: argparse.Namespace, capability: HostCapability) -> tuple[int, str]:
    """Keep the complete verdict for both healthy and unhealthy status checks."""
    command = [sys.executable, "-m", "synapse_channel.cli", "adapters"]
    profile = str(_profile(args, capability))
    if capability.key == "claude-code":
        command.extend(["claude-plugin", args.action, "--config-root", profile])
        if args.host_bin:
            command.extend(["--claude-bin", args.host_bin])
        native = getattr(args, "native_session", None)
        if native is not None:
            command.append("--native-session" if native else "--no-native-session")
        if args.accept_host_version:
            command.extend(["--accept-host-version", args.accept_host_version])
    else:
        action = "status" if args.action in {"inspect", "diagnose"} else args.action
        command.extend(["opencode", action, "--scope", "global", "--config-root", profile])
    if args.action == "install":
        command.extend(["--identity", args.identity, "--uri", args.uri])
        if args.synapse_bin:
            command.extend(["--synapse-bin", args.synapse_bin])
        if args.token_file:
            command.extend(["--token-file", args.token_file])
    try:
        result = process_launch.run(
            command,
            stdout=process_launch.PIPE,
            stderr=process_launch.PIPE,
            text=True,
            encoding="utf-8",
            timeout=_ADAPTER_COMMAND_SECONDS,
        )
    except (OSError, UnicodeDecodeError, process_launch.TimeoutExpired):
        return 2, "native adapter command failed"
    if result.returncode == 0 or (
        result.returncode == 1 and args.action in {"inspect", "diagnose"}
    ):
        return result.returncode, result.stdout.strip()
    return 2, result.stderr.strip()


async def _pi_diagnose(args: argparse.Namespace, binary: Path) -> None:
    """Ask the real offline RPC host whether the exact extension loaded."""
    if not args.pi_model or not args.pi_extension:
        raise ValueError("pi diagnosis requires --pi-model and --pi-extension")
    extension = Path(args.pi_extension).expanduser().resolve(strict=True)
    metadata = extension.stat()
    # Group write passes only for this user's own private group (core.owner_private_group).
    unsafe = (
        write_bits_refusal(metadata, extension, expected_uid=os.geteuid()) is not None
        if hasattr(os, "geteuid")
        else bool(metadata.st_mode & 0o022)
    )
    if not stat.S_ISREG(metadata.st_mode) or unsafe:
        raise ValueError("pi extension must be an unmodified private regular file")
    environment = dict(
        os.environ,
        PI_OFFLINE="1",
        PI_TELEMETRY="0",
        PI_CODING_AGENT_DIR=str(_profile(args, host_capability("pi"))),
    )
    with tempfile.TemporaryDirectory(prefix="synapse-pi-diagnose-") as session_dir:
        argv = [
            str(binary),
            "--mode",
            "rpc",
            "--model",
            args.pi_model,
            "--session-id",
            str(uuid.uuid4()),
            "--session-dir",
            session_dir,
            "--no-context-files",
            "--no-extensions",
            "--no-approve",
            "--offline",
            "--no-tools",
            "--extension",
            str(extension),
        ]
        async with PiRpcProcess(argv, cwd=Path.cwd(), environment=environment, timeout=20) as child:
            response = await child.command("get_commands")
            data = response.get("data")
            commands = data.get("commands") if isinstance(data, dict) else None
            if not isinstance(commands, list) or not any(
                isinstance(command, dict)
                and command.get("name") == "synapse-claim-guard-health"
                and command.get("source") == "extension"
                and isinstance(command.get("sourceInfo"), dict)
                and command["sourceInfo"].get("path") == str(extension)
                for command in commands
            ):
                raise ValueError("pi claim guard did not load in the real host")


def _row(
    capability: HostCapability, observed: str | None, accepted: str | None = None
) -> dict[str, Any]:
    """Return a stable secret-free review row."""
    return {
        "host": capability.key,
        "name": capability.name,
        "capability": capability.capability,
        "package_kind": capability.package_kind,
        "verified_version": capability.verified_version,
        "rollback_version": capability.rollback_version,
        "observed_version": observed,
        "version_accepted": host_admitted(observed, capability.verified_version, accepted),
        "lifecycle": capability.lifecycle,
        "evidence": capability.evidence,
    }


def _opencode_state(details: str) -> str:
    """Distinguish incomplete ownership from a missing or ambiguous status report."""
    lines = details.splitlines()
    components = {
        line.split(":", 1)[0]: line.split(":", 1)[1].strip().split(" ", 1)[0]
        for line in lines
        if line.startswith(("config: ", "plugin: "))
    }
    if (
        len(lines) != 2
        or components.keys() != {"config", "plugin"}
        or not set(components.values()) <= {"installed", "absent"}
    ):
        return "error"
    if components == {"config": "installed", "plugin": "installed"}:
        return "installed"
    if components == {"config": "absent", "plugin": "absent"}:
        return "absent"
    return "partial"


def _report_adapter(
    args: argparse.Namespace, capability: HostCapability, row: dict[str, Any]
) -> int:
    """Parse a complete status verdict before limiting the public diagnostic."""
    code, details = _child_adapter(args, capability)
    if code == 2:
        row["state"] = "error"
    elif capability.key == "claude-code":
        try:
            row["state"] = loads_document(details)["state"]
        except (KeyError, TypeError, ValueError):
            row["state"] = "error"
            code = 2
    elif args.action in {"inspect", "diagnose"}:
        row["state"] = _opencode_state(details)
        if row["state"] == "error":
            code = 2
        elif args.action == "diagnose" and row["state"] != "installed":
            code = 1
    else:
        row["state"] = "ok"
    row["details"] = details[:2_000]
    print(json.dumps(row, sort_keys=True))
    return code


def _refused(row: dict[str, Any], state: str, reason: str | None = None) -> int:
    """Print the row of an operation that was not carried out and return its exit status."""
    row["state"] = state
    if reason is not None:
        row["reason"] = reason
    print(json.dumps(row, sort_keys=True))
    return 2


def _command(args: argparse.Namespace) -> int:
    """Execute one read-only inventory or explicit host package operation."""
    if getattr(args, "native_session", None) is not None and (
        args.action != "install" or args.host != "claude-code"
    ):
        print("the native session option applies only to Claude Code installation", file=sys.stderr)
        return 2
    if args.action == "list":
        print(json.dumps([_row(item, _host_version(_binary(args, item))) for item in HOSTS]))
        return 0
    if not args.host:
        print("integration host is required for this action", file=sys.stderr)
        return 2
    try:
        capability = host_capability(args.host)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    binary = _binary(args, capability)
    observed = _host_version(binary)
    row = _row(capability, observed, args.accept_host_version)
    row["action"] = args.action
    if args.action not in capability.lifecycle:
        reason = "this host has no admitted package lifecycle for this operation"
        return _refused(row, "unsupported", reason)
    if args.action in {"install", "diagnose"} and not row["version_accepted"]:
        reason = "--accept-host-version VERSION admits one other exact version"
        return _refused(row, "unverified_version", reason)
    if capability.key == "codex-cli":
        if binary is None:
            return _refused(row, "host_unavailable")
        try:
            result = apply_codex_package(
                args.action,
                profile=_profile(args, capability),
                host=binary,
                synapse_bin=Path(args.synapse_bin) if args.synapse_bin else None,
                identity=args.identity,
                uri=args.uri,
                token_file=Path(args.token_file) if args.token_file else None,
                accepted_version=args.accept_host_version,
            )
        except CodexPackageError as exc:
            return _refused(row, "error", str(exc))
        row["state"] = result.state
    elif capability.key in {"claude-code", "opencode"}:
        return _report_adapter(args, capability, row)
    elif capability.key == "pi":
        # The version gate above refuses diagnosis without an available host.
        if args.action == "diagnose" and binary is not None:
            try:
                asyncio.run(_pi_diagnose(args, binary))
            except (OSError, ValueError, PiRpcError) as exc:
                return _refused(row, "error", str(exc)[:300])
            row["state"] = "loaded"
        else:
            row["state"] = "bound_participant" if binary is not None else "host_unavailable"
            row["reason"] = "pi loads the claim guard per Synapse participant turn"
    else:
        row["state"] = "unsupported"
    print(json.dumps(row, sort_keys=True))
    return 0


def add_parsers(subparsers: _SubParsers) -> None:
    """Register the public ``synapse integrations`` review and lifecycle CLI."""
    parser = subparsers.add_parser(
        "integrations", help="Inspect and manage reviewed host packages."
    )
    parser.add_argument("action", choices=("list", "inspect", "install", "diagnose", "uninstall"))
    parser.add_argument("host", nargs="?", help="Host key from `integrations list`.")
    parser.add_argument("--profile-root", default=None)
    parser.add_argument("--host-bin", default=None)
    parser.add_argument(
        "--accept-host-version",
        metavar="VERSION",
        default=None,
        help="Install or diagnose on this exact host version, which the project has not tested.",
    )
    parser.add_argument("--synapse-bin", default=None)
    parser.add_argument(
        "--native-session",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Install the Claude Code plugin with per-session identity.",
    )
    parser.add_argument("--identity", default="")
    parser.add_argument("--uri", default=default_hub_uri())
    parser.add_argument("--token-file", default=None)
    parser.add_argument(
        "--pi-model", default=None, help="Locally configured model for offline RPC startup."
    )
    parser.add_argument(
        "--pi-extension", default=None, help="Exact existing Pi claim-guard extension file."
    )
    parser.set_defaults(func=_command)
