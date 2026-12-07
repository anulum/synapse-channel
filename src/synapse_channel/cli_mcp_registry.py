# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — verified registry CLI
"""Inspect authenticated local registry generations without executing entries."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from synapse_channel.core.aef_canonical import canonicalize_json
from synapse_channel.core.protocol import loads_document
from synapse_channel.core.repository_boundary import discover_repository_root
from synapse_channel.core.secret_files import read_regular_file_bytes, read_secret_file
from synapse_channel.mcp_registry import REGISTRY_LIMIT, verify_registry
from synapse_channel.mcp_registry_envelope import registry_document
from synapse_channel.mcp_registry_schema import object_fields
from synapse_channel.mcp_registry_state import RegistryForkError, RegistryStore, registry_diff
from synapse_channel.terminal_text import terminal_text


def _state_path() -> str:
    root = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state")))
    return str(root / "synapse" / "mcp-registry" / "state.json")


def _read_trust(path: str) -> dict[str, object]:
    target = Path(path).expanduser()
    root = discover_repository_root(Path.cwd())
    if root is not None and target.resolve().is_relative_to(root):
        raise ValueError("registry seed trust must be outside the active repository")
    raw = read_secret_file(
        target, flag="registry trust", require_single_link=True, limit=REGISTRY_LIMIT
    )
    return object_fields(loads_document(canonicalize_json(raw)), {"version", "keys"})


def _read_registry(path: str) -> bytes:
    return read_regular_file_bytes(path, label="registry", limit=REGISTRY_LIMIT)


def _command(args: argparse.Namespace) -> int:
    try:
        trust = _read_trust(args.trust_bundle)
        if args.action == "diff":
            before = verify_registry(_read_registry(args.from_file), trust)
            raw_after = _read_registry(args.to_file)
            after_generation = registry_document(raw_after)[1]["generation"]
            assert isinstance(after_generation, int)
            if after_generation < before.generation:
                raise ValueError("registry diff generations are reversed")
            after_trust = (
                before.document().get("next_trust_bundle", trust)
                if after_generation > before.generation
                else trust
            )
            after = verify_registry(raw_after, after_trust)
            if after.generation == before.generation and after.digest != before.digest:
                raise RegistryForkError("registry generation fork")
            result: object = registry_diff(before, after)
        else:
            registry, status = RegistryStore(Path(args.state).expanduser(), trust).accept(
                _read_registry(args.registry)
            )
            if status == "stale":
                print("registry: older generation ignored; using accepted content", file=sys.stderr)
            entries = registry.document()["entries"]
            assert isinstance(entries, list)
            if args.action == "show":
                result = next((entry for entry in entries if entry["name"] == args.name), None)
                if result is None:
                    raise ValueError("registry entry was not found")
            else:
                result = {
                    "generation": registry.generation,
                    "digest": registry.digest,
                    "key_id": registry.key_id,
                    "entries": entries,
                }
    except RegistryForkError:
        print("registry: generation fork alarm", file=sys.stderr)
        return 3
    except (ValueError, OSError, ImportError):
        print("registry: verification or local state refused", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, sort_keys=True, indent=2))
    else:
        print(terminal_text(json.dumps(result, sort_keys=True, indent=2)))
    return 0


def add_parsers(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register verified registry list, show and historical diff commands.

    Parameters
    ----------
    subparsers : argparse._SubParsersAction[argparse.ArgumentParser]
        Existing top-level application command registry.
    """
    parser = subparsers.add_parser("mcp-registry", help="Inspect a signed, pinned MCP registry.")
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("list", "show", "diff"):
        command = commands.add_parser(action, help="Inspect verified registry data.")
        command.add_argument(
            "--trust-bundle",
            required=True,
            help="Owner-only seed keys outside the active repository.",
        )
        command.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
        if action == "diff":
            command.add_argument("--from", dest="from_file", required=True)
            command.add_argument("--to", dest="to_file", required=True)
        else:
            command.add_argument("--registry", required=True, help="Local signed registry JSON.")
            command.add_argument(
                "--state", default=_state_path(), help="Owner-local atomic generation state."
            )
            if action == "show":
                command.add_argument("name", help="Exact registry entry name.")
        command.set_defaults(func=_command)
