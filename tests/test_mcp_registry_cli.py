# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — registry installed CLI contracts
"""Run the actual registry console command with signed data fixtures."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from cli_e2e_helpers import run_cli
from hub_e2e_helpers import running_hub
from synapse_channel.advisory_lock import locked
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.secure_path import apply_owner_only_file

_FIXTURES = Path(__file__).parent / "fixtures" / "mcp_registry"


def _arguments(tmp_path: Path) -> tuple[str, ...]:
    """Provision only public seed trust and a private generation state."""
    trust = tmp_path / "trust.json"
    trust.write_bytes((_FIXTURES / "trust.json").read_bytes())
    apply_owner_only_file(trust)
    return ("--trust-bundle", str(trust), "--state", str(tmp_path / "state" / "registry.json"))


@pytest.mark.parametrize("action", ["list", "show"])
def test_console_lists_and_shows_only_verified_entries(tmp_path: Path, action: str) -> None:
    """The installed console parses both new inspection commands."""
    args = ["mcp-registry", action]
    if action == "show":
        args.append("filesystem")
    result = run_cli(
        *args,
        "--registry",
        str(_FIXTURES / "signed-registry.json"),
        "--json",
        *_arguments(tmp_path),
    )
    assert result.returncode == 0, result.output
    document = json.loads(result.stdout)
    assert document["name"] == "filesystem" if action == "show" else document["generation"] == 7
    assert not result.stderr


def test_console_rejects_untrusted_input_without_echoing_secret_content(tmp_path: Path) -> None:
    """Signature and schema refusals never echo a planted config credential."""
    args = _arguments(tmp_path)
    document = json.loads((_FIXTURES / "signed-registry.json").read_text())
    document["entries"][0]["env"] = {"TOKEN": "planted-registry-secret"}
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(document))
    result = run_cli("mcp-registry", "list", "--registry", str(path), "--json", *args)
    assert result.returncode == 2, result.output
    assert not result.stdout
    assert "planted-registry-secret" not in result.output
    assert not (tmp_path / "state" / "registry.json").exists()


def test_console_persists_rotation_ignores_stale_and_refuses_a_fork(tmp_path: Path) -> None:
    """Separate real processes share atomic generation and effective trust."""
    args = _arguments(tmp_path)
    for filename, generation in [("registry-overlap.json", 8), ("registry-owner.json", 9)]:
        result = run_cli(
            "mcp-registry", "list", "--registry", str(_FIXTURES / filename), "--json", *args
        )
        assert result.returncode == 0, result.output
        assert json.loads(result.stdout)["generation"] == generation
    state = tmp_path / "state" / "registry.json"
    before = state.read_bytes()
    stale = run_cli(
        "mcp-registry",
        "list",
        "--registry",
        str(_FIXTURES / "signed-registry.json"),
        "--json",
        *args,
    )
    assert stale.returncode == 0, stale.output
    assert json.loads(stale.stdout)["generation"] == 9
    assert "older generation ignored" in stale.stderr
    assert state.read_bytes() == before
    fork = run_cli(
        "mcp-registry", "list", "--registry", str(_FIXTURES / "registry-fork.json"), "--json", *args
    )
    assert fork.returncode == 3, fork.output
    assert "fork alarm" in fork.stderr
    assert state.read_bytes() == before
    retired = run_cli(
        "mcp-registry",
        "list",
        "--registry",
        str(_FIXTURES / "registry-retired.json"),
        "--json",
        *args,
    )
    assert retired.returncode == 2, retired.output
    assert state.read_bytes() == before


def test_console_diff_verifies_the_rotation_chain_without_writing_state(tmp_path: Path) -> None:
    """Historical comparison authenticates each side and changes no state."""
    trust = tmp_path / "trust.json"
    trust.write_bytes((_FIXTURES / "trust.json").read_bytes())
    apply_owner_only_file(trust)
    state = tmp_path / "unused-state"
    result = run_cli(
        "mcp-registry",
        "diff",
        "--from",
        str(_FIXTURES / "registry-overlap.json"),
        "--to",
        str(_FIXTURES / "registry-owner.json"),
        "--trust-bundle",
        str(trust),
        "--json",
        env={"XDG_STATE_HOME": str(state)},
    )
    assert result.returncode == 0, result.output
    assert json.loads(result.stdout) == {"added": [], "removed": [], "changed": []}
    assert not state.exists()


@pytest.mark.parametrize(
    "arguments",
    [[], ["list"], ["show"], ["diff"], ["list", "--url", "https://example.invalid/registry"]],
)
def test_console_rejects_incomplete_and_remote_registry_commands(arguments: list[str]) -> None:
    """The first local-only registry parser fails before any network or mutation."""
    result = run_cli("mcp-registry", *arguments)
    assert result.returncode == 2, result.output


def test_console_human_output_and_unknown_entry(tmp_path: Path) -> None:
    """Human output contains verified data; missing names fail without success output."""
    args = _arguments(tmp_path)
    result = run_cli(
        "mcp-registry", "list", "--registry", str(_FIXTURES / "signed-registry.json"), *args
    )
    assert result.returncode == 0, result.output
    assert "filesystem" in result.stdout
    missing = run_cli(
        "mcp-registry",
        "show",
        "absent",
        "--registry",
        str(_FIXTURES / "signed-registry.json"),
        *args,
    )
    assert missing.returncode == 2, missing.output
    assert not missing.stdout


def test_console_default_state_uses_the_owner_state_home(tmp_path: Path) -> None:
    """Omitting the override creates the documented owner-local state path."""
    args = _arguments(tmp_path)
    state_home = tmp_path / "owner-state"
    result = run_cli(
        "mcp-registry",
        "list",
        "--registry",
        str(_FIXTURES / "signed-registry.json"),
        "--trust-bundle",
        args[1],
        "--json",
        env={"XDG_STATE_HOME": str(state_home)},
    )
    assert result.returncode == 0, result.output
    state = state_home / "synapse" / "mcp-registry" / "state.json"
    assert json.loads(state.read_bytes())["generation"] == 7


def test_console_refuses_a_busy_generation_state(tmp_path: Path) -> None:
    """A real competing process cannot update a transaction held by another writer."""
    args = _arguments(tmp_path)
    path = tmp_path / "state" / "registry.json"
    with locked(path.with_name(path.name + ".lock"), blocking=False) as held:
        assert held
        result = run_cli(
            "mcp-registry", "list", "--registry", str(_FIXTURES / "signed-registry.json"), *args
        )
    assert result.returncode == 2, result.output
    assert not path.exists()


def test_console_refuses_seed_trust_inside_the_active_repository(tmp_path: Path) -> None:
    """A real repository cannot provide its own implicit trust roots."""
    repository = tmp_path / "checkout"
    subprocess.run(["git", "init", "--quiet", str(repository)], check=True)
    trust = repository / "trust.json"
    trust.write_bytes((_FIXTURES / "trust.json").read_bytes())
    apply_owner_only_file(trust)
    state = tmp_path / "state" / "registry.json"
    result = run_cli(
        "mcp-registry",
        "list",
        "--registry",
        str(_FIXTURES / "signed-registry.json"),
        "--trust-bundle",
        str(trust),
        "--state",
        str(state),
        cwd=repository,
    )
    assert result.returncode == 2, result.output
    assert not state.exists()


@pytest.mark.asyncio
@pytest.mark.real_hub
async def test_registry_inspection_does_not_mutate_the_live_hub(tmp_path: Path) -> None:
    """An actual isolated hub remains untouched by data-only registry inspection."""
    args = _arguments(tmp_path)
    journal = EventStore(tmp_path / "hub.db")
    try:
        async with running_hub(SynapseHub(journal=journal)) as (hub, uri):
            before = list(journal.iter_events())
            result = await asyncio.to_thread(
                run_cli,
                "mcp-registry",
                "list",
                "--registry",
                str(_FIXTURES / "signed-registry.json"),
                "--json",
                *args,
                env={"SYNAPSE_URI": uri},
            )
            assert result.returncode == 0, result.output
            assert not hub.state.claims
            assert not hub.clients.agent_sockets
            assert list(journal.iter_events()) == before
    finally:
        journal.close()
