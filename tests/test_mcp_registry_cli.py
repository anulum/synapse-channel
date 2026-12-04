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
import base64
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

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


def _write_signed_registry(
    path: Path,
    generation: int,
    *,
    owner: bool = False,
    announcement: bool = False,
    changed: bool = False,
    revoke_signer: bool = False,
) -> None:
    """Sign ASCII test input independently using stdlib JSON and a known key."""
    document = json.loads((_FIXTURES / "registry.json").read_bytes())
    document["generation"] = generation
    if changed:
        document["entries"][0]["summary"] = "Changed authenticated metadata"
    keys: list[dict[str, object]] = [
        {"key_id": "test-interim", "public_key": "A6EHv/POEL4dcN0Y50vAmWfk1jCbpQ1fHdyGZBJVMbg="},
        {"key_id": "test-owner", "public_key": "cSZR9FC6BbY4mLme9fe6RWMujiUn9/cVzWcexAJMxR4="},
    ]
    if revoke_signer:
        keys[0]["revoked"] = True
    if announcement or revoke_signer:
        document["next_trust_bundle"] = {"version": 1, "keys": keys}
    document["signature"] = {
        "version": 1,
        "algorithm": "ed25519",
        "key_id": "test-owner" if owner else "test-interim",
    }
    payload = json.dumps(
        document, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    assert payload.isascii()
    seed = bytes(reversed(range(32))) if owner else bytes(range(32))
    signature = Ed25519PrivateKey.from_private_bytes(seed).sign(
        b"SYNAPSE-CHANNEL:MCP-REGISTRY:v1\x00" + payload
    )
    document["signature"]["value"] = base64.b64encode(signature).decode("ascii")
    path.write_text(json.dumps(document))


@pytest.mark.parametrize(
    ("generation", "owner", "expected"), [(7, False, 2), (7, True, 2), (8, True, 2), (8, False, 3)]
)
def test_diff_never_rotates_trust_backwards_or_within_a_generation(
    tmp_path: Path, generation: int, owner: bool, expected: int
) -> None:
    """Only a strictly later generation can use the newly announced owner key."""
    args = _arguments(tmp_path)
    candidate = tmp_path / "to.json"
    _write_signed_registry(candidate, generation, owner=owner, changed=True)
    untouched = tmp_path / "must-not-write"
    result = run_cli(
        "mcp-registry",
        "diff",
        "--from",
        str(_FIXTURES / "registry-overlap.json"),
        "--to",
        str(candidate),
        "--trust-bundle",
        args[1],
        "--json",
        env={"XDG_STATE_HOME": str(untouched)},
    )
    assert result.returncode == expected, result.output
    assert not result.stdout
    assert not untouched.exists()


def test_diff_reuses_identical_authenticated_generation_without_state(tmp_path: Path) -> None:
    """An identical document at the same generation has no differences."""
    args = _arguments(tmp_path)
    result = run_cli(
        "mcp-registry",
        "diff",
        "--from",
        str(_FIXTURES / "registry-overlap.json"),
        "--to",
        str(_FIXTURES / "registry-overlap.json"),
        "--trust-bundle",
        args[1],
        "--json",
    )
    assert result.returncode == 0, result.output
    assert json.loads(result.stdout) == {"added": [], "removed": [], "changed": []}


@pytest.mark.parametrize("revoked", [False, True])
def test_diff_refuses_a_self_revoking_from_generation(tmp_path: Path, revoked: bool) -> None:
    """Diff cannot use a generation that revokes or omits its own signer."""
    args = _arguments(tmp_path)
    before = tmp_path / "from.json"
    _write_signed_registry(before, 8, announcement=True, revoke_signer=revoked)
    if not revoked:
        document = json.loads(before.read_bytes())
        document["next_trust_bundle"]["keys"] = document["next_trust_bundle"]["keys"][1:]
        document["signature"].pop("value")
        payload = json.dumps(
            document, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
        document["signature"]["value"] = base64.b64encode(
            Ed25519PrivateKey.from_private_bytes(bytes(range(32))).sign(
                b"SYNAPSE-CHANNEL:MCP-REGISTRY:v1\x00" + payload
            )
        ).decode("ascii")
        before.write_text(json.dumps(document))
    result = run_cli(
        "mcp-registry",
        "diff",
        "--from",
        str(before),
        "--to",
        str(_FIXTURES / "registry-owner.json"),
        "--trust-bundle",
        args[1],
        "--json",
    )
    assert result.returncode == 2, result.output
    assert not result.stdout


@pytest.mark.parametrize("side", ["from", "to"])
def test_diff_authenticates_each_side_including_valid_shape_tampering(
    tmp_path: Path, side: str
) -> None:
    """An altered summary with its old signature is refused on either side."""
    args = _arguments(tmp_path)
    paths = {"from": _FIXTURES / "registry-overlap.json", "to": _FIXTURES / "registry-owner.json"}
    document = json.loads(paths[side].read_bytes())
    document["entries"][0]["summary"] = "Unsigned change"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(document))
    paths[side] = bad
    result = run_cli(
        "mcp-registry",
        "diff",
        "--from",
        str(paths["from"]),
        "--to",
        str(paths["to"]),
        "--trust-bundle",
        args[1],
        "--json",
    )
    assert result.returncode == 2, result.output
    assert not result.stdout


def test_unauthenticated_equal_generation_is_not_a_fork_alarm(tmp_path: Path) -> None:
    """A forged equal-generation change exits two and preserves accepted state."""
    args = _arguments(tmp_path)
    good = _FIXTURES / "signed-registry.json"
    accepted = run_cli("mcp-registry", "list", "--registry", str(good), *args)
    assert accepted.returncode == 0, accepted.output
    state = Path(args[3])
    before = state.read_bytes()
    document = json.loads(good.read_bytes())
    document["entries"][0]["summary"] = "Unauthenticated same-generation change"
    bad = tmp_path / "forged.json"
    bad.write_text(json.dumps(document))
    result = run_cli("mcp-registry", "list", "--registry", str(bad), *args, "--json")
    assert result.returncode == 2, result.output
    assert not result.stdout
    assert "fork alarm" not in result.stderr
    assert state.read_bytes() == before


def _make_world_readable(path: Path) -> None:
    """Broaden a real fixture's native permissions without changing production APIs."""
    command = {
        "posix": [sys.executable, "-c", "import os,sys; os.chmod(sys.argv[1], 0o644)", str(path)],
        "nt": ["icacls", str(path), "/grant", "*S-1-1-0:(R)"],
    }[os.name]
    subprocess.run(command, check=True, capture_output=True)


@pytest.mark.parametrize("kind", ["loose", "link", "dangling", "hardlink"])
def test_console_refuses_unprotected_or_linked_seed_trust(tmp_path: Path, kind: str) -> None:
    """Real owner-floor, no-follow and single-link admission protects seed trust."""
    args = list(_arguments(tmp_path))
    trust = Path(args[1])
    if kind == "loose":
        _make_world_readable(trust)
    elif kind == "hardlink":
        alias = tmp_path / "hardlink.json"
        os.link(trust, alias)
        args[1] = str(alias)
    else:
        alias = tmp_path / "symlink.json"
        alias.symlink_to(trust if kind == "link" else tmp_path / "absent.json")
        args[1] = str(alias)
    result = run_cli(
        "mcp-registry",
        "list",
        "--registry",
        str(_FIXTURES / "signed-registry.json"),
        *args,
        "--json",
    )
    assert result.returncode == 2, result.output
    assert not result.stdout
    assert not Path(args[3]).exists()


def test_diff_accepts_an_independently_signed_newer_owner_generation(tmp_path: Path) -> None:
    """The independent input signer produces a valid forward trust-chain control."""
    args = _arguments(tmp_path)
    candidate = tmp_path / "owner-forward.json"
    _write_signed_registry(candidate, 9, owner=True)
    result = run_cli(
        "mcp-registry",
        "diff",
        "--from",
        str(_FIXTURES / "registry-overlap.json"),
        "--to",
        str(candidate),
        "--trust-bundle",
        args[1],
        "--json",
    )
    assert result.returncode == 0, result.output
    assert json.loads(result.stdout) == {"added": [], "removed": [], "changed": []}


@pytest.mark.parametrize("side", ["from", "to"])
def test_diff_refuses_an_untrusted_signer_on_either_side(tmp_path: Path, side: str) -> None:
    """A well-formed self-signed announcement cannot supply bootstrap trust."""
    args = _arguments(tmp_path)
    owner_later = tmp_path / "owner-later.json"
    _write_signed_registry(owner_later, 10, owner=True)
    before = _FIXTURES / ("registry-owner.json" if side == "from" else "signed-registry.json")
    after = owner_later if side == "from" else _FIXTURES / "registry-owner.json"
    result = run_cli(
        "mcp-registry",
        "diff",
        "--from",
        str(before),
        "--to",
        str(after),
        "--trust-bundle",
        args[1],
        "--json",
    )
    assert result.returncode == 2, result.output
    assert not result.stdout
