# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — paired MCP and claim-hook recipes for Claude Code
"""Render and recognise the routing arguments owned by the Claude Code plugin."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from synapse_channel.core.protocol import loads_document
from synapse_channel.native_session_identity import validate_native_prefix


def mcp_arguments(identity: str, uri: str, token: str | None, native: bool) -> list[str]:
    """Return the MCP child arguments in the installed recipe's stable order.

    Parameters
    ----------
    identity : str
        Exact fixed address or native project/client prefix.
    uri : str
        Hub WebSocket address used by the child.
    token : str or None
        Absolute path to the owner-only token file, when configured.
    native : bool
        Derive the address from the current Claude session when true.

    Returns
    -------
    list of str
        Arguments following the installed Synapse executable.
    """
    args = ["mcp", "--name", identity, "--uri", uri]
    if token is not None:
        args.extend(["--token-file", token])
    if native:
        validate_native_prefix(identity)
        args.extend(["--native-client", "claude"])
    return args


def hook_arguments(
    identity: str, uri: str, timeout: float, token: str | None, native: bool
) -> list[str]:
    """Return the paired claim hook arguments without capturing a session UUID.

    Parameters
    ----------
    identity : str
        Exact fixed address or native project/client prefix.
    uri : str
        Hub WebSocket address used by the child.
    timeout : float
        Maximum time for each hub connection and snapshot phase.
    token : str or None
        Absolute path to the owner-only token file, when configured.
    native : bool
        Derive the address from the current Claude session when true.

    Returns
    -------
    list of str
        Arguments for the PreToolUse command.
    """
    args = [
        "adapters",
        "claude-claim-hook",
        "--identity",
        identity,
        "--uri",
        uri,
        "--ready-timeout",
        str(timeout),
    ]
    if token is not None:
        args.extend(["--token-file", token])
    if native:
        validate_native_prefix(identity)
        args.append("--native-session")
    return args


def hook_settings(binary: str, args: list[str], timeout: int) -> dict[str, Any]:
    """Compose the managed Claude settings fragment in its stable serialisation order.

    Parameters
    ----------
    binary : str
        Absolute Synapse executable.
    args : list of str
        Arguments passed directly to the executable.
    timeout : int
        Host deadline for the entire hook, in seconds.

    Returns
    -------
    dict
        Claude settings fragment for Edit, Write and Bash.
    """
    return {
        "hooks": {
            "PreToolUse": [
                {
                    "matcher": "Edit|Write|Bash",
                    "hooks": [
                        {
                            "type": "command",
                            "command": binary,
                            "args": args,
                            "timeout": timeout,
                            "onFailure": "block",
                            "statusMessage": "Verifying Synapse file claim",
                        }
                    ],
                }
            ]
        }
    }


def _mode_for_pair(mcp: object, hooks: object) -> bool:
    """Require a single matching managed child and hook before preserving their mode."""
    match mcp:
        case {
            "mcpServers": {
                "synapse": {
                    "command": str(binary),
                    "args": ["mcp", "--name", str(identity), "--uri", str(uri), *options],
                }
            }
        }:
            pass
        case _:
            raise ValueError("unrecognised Claude MCP plugin recipe")
    native = options[-2:] == ["--native-client", "claude"]
    extras = options[:-2] if native else options
    match extras:
        case []:
            token = None
        case ["--token-file", str(path)]:
            token = path
        case _:
            raise ValueError("unrecognised Claude MCP plugin options")
    expected = {"command": binary, "args": mcp_arguments(identity, uri, token, native)}
    if mcp != {"mcpServers": {"synapse": expected}}:
        raise ValueError("unrecognised Claude MCP plugin recipe")
    expected_hook = hook_settings(binary, hook_arguments(identity, uri, 2.0, token, native), 6)
    if hooks == expected_hook:
        return native
    if not native:
        # Earlier fixed-mode installations predate the host's onFailure setting.
        del expected_hook["hooks"]["PreToolUse"][0]["hooks"][0]["onFailure"]
        if hooks == expected_hook:
            return False
    raise ValueError("Claude plugin MCP and hook recipes disagree")


def owned_native_mode(directory: Path) -> bool:
    """Read the paired mode from a plugin whose managed checksums have been verified.

    Parameters
    ----------
    directory : pathlib.Path
        Plugin directory returned by an owned inspection.

    Returns
    -------
    bool
        True for native names, false for the recognised fixed recipes.

    Raises
    ------
    ValueError
        If the managed commands are unrecognised or disagree.
    OSError
        If either recipe can no longer be read.
    """
    mcp = loads_document((directory / ".mcp.json").read_bytes())
    hooks = loads_document((directory / "hooks/hooks.json").read_bytes())
    return _mode_for_pair(mcp, hooks)
