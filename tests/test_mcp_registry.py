# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — signed registry data and verification contracts
"""Exercise signed registry data through its public verification boundary."""

from __future__ import annotations

import base64
import copy
import json
import subprocess
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from synapse_channel.core.aef_canonical import canonical_json
from synapse_channel.mcp_registry import verify_registry
from synapse_channel.mcp_registry_state import RegistryStore, registry_diff

_FIXTURES = Path(__file__).parent / "fixtures" / "mcp_registry"
_DOMAIN = b"SYNAPSE-CHANNEL:MCP-REGISTRY:v1\x00"


def _document() -> dict[str, object]:
    """Read the hand-written registry fixture as JSON data."""
    value: dict[str, object] = json.loads((_FIXTURES / "registry.json").read_text())
    return value


def _trust() -> dict[str, object]:
    """Read only public test key material."""
    value: dict[str, object] = json.loads((_FIXTURES / "trust.json").read_text())
    return value


def _sign(document: dict[str, object], seed: bytes = bytes(range(32))) -> bytes:
    """Use a disposable known test key to sign the actual canonical bytes."""
    value = copy.deepcopy(document)
    value["signature"] = {"version": 1, "algorithm": "ed25519", "key_id": "test-interim"}
    signature = Ed25519PrivateKey.from_private_bytes(seed).sign(_DOMAIN + canonical_json(value))
    envelope = value["signature"]
    assert isinstance(envelope, dict)
    envelope["value"] = base64.b64encode(signature).decode("ascii")
    return canonical_json(value)


def test_verified_registry_binds_complete_signed_entry_data() -> None:
    """Valid data exposes verified generation, signer, digest and exact entry bytes."""
    registry = verify_registry(_sign(_document()), _trust())
    assert registry.generation == 7
    assert registry.key_id == "test-interim"
    assert registry.digest.startswith("sha256:")
    assert len(registry.digest) == 71
    assert registry.document()["entries"] == _document()["entries"]


def test_signature_rejects_a_changed_summary_and_another_key() -> None:
    """Neither unsigned entry changes nor an untrusted signer authenticate."""
    signed = json.loads(_sign(_document()))
    signed["entries"][0]["summary"] = "different"
    with pytest.raises(ValueError):
        verify_registry(canonical_json(signed), _trust())
    with pytest.raises(ValueError):
        verify_registry(_sign(_document(), bytes(reversed(range(32)))), _trust())


@pytest.mark.parametrize("raw", [b'{"schema":1,"schema":2}', b'{"generation":1.5}', b"\xff"])
def test_ambiguous_or_noncanonical_profile_input_is_refused(raw: bytes) -> None:
    """Duplicate keys, floats and invalid UTF-8 never reach trusted data."""
    with pytest.raises(ValueError):
        verify_registry(raw, _trust())


@pytest.mark.parametrize("generation", [True, -1, 0, "7", 2**53])
def test_generation_requires_a_positive_exact_integer(generation: object) -> None:
    """Signed generation type and range are part of the data contract."""
    document = _document()
    document["generation"] = generation
    if generation == 2**53:
        raw = json.dumps(document).encode()
    else:
        raw = _sign(document)
    with pytest.raises(ValueError):
        verify_registry(raw, _trust())


@pytest.mark.parametrize(
    ("field", "value"),
    [("schema", "synapse.other.v1"), ("extra", True), ("entries", {}), ("entries", [])],
)
def test_unknown_schema_fields_and_empty_entries_are_refused(field: str, value: object) -> None:
    """A signed document still obeys the exact registry structure."""
    document = _document()
    document[field] = value
    with pytest.raises(ValueError):
        verify_registry(_sign(document), _trust())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("command_sha256", "not-a-digest"),
        ("cwd_policy", "repository"),
        ("inherit_env", ["PATH"]),
        ("default_allowed", ["write_file"]),
        ("default_allowed", ["missing"]),
        ("env", {"TOKEN": "planted-registry-secret"}),
    ],
)
def test_signed_entries_cannot_enable_unreviewed_execution_defaults(
    field: str, value: object
) -> None:
    """Signed content cannot introduce unsafe defaults or inline credentials."""
    document = _document()
    entries = document["entries"]
    assert isinstance(entries, list)
    entries[0][field] = value
    with pytest.raises(ValueError) as failure:
        verify_registry(_sign(document), _trust())
    assert "planted-registry-secret" not in str(failure.value)


def test_remote_source_is_reserved_and_refused() -> None:
    """The first registry contract does not admit remote MCP execution."""
    document = _document()
    entries = document["entries"]
    assert isinstance(entries, list)
    entries[0]["source"]["kind"] = "remote"
    with pytest.raises(ValueError):
        verify_registry(_sign(document), _trust())


def test_signature_envelope_is_not_an_ssh_signature(tmp_path: Path) -> None:
    """An actual SSHSIG over the same registry bytes is not raw Ed25519."""
    key = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
    path = tmp_path / "disposable-key"
    path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.OpenSSH,
            serialization.NoEncryption(),
        )
    )
    path.chmod(0o600)
    document = _document()
    document["signature"] = {"version": 1, "algorithm": "ed25519", "key_id": "test-interim"}
    signed_bytes = _DOMAIN + canonical_json(document)
    result = subprocess.run(
        ["ssh-keygen", "-Y", "sign", "-f", str(path), "-n", "git"],
        input=signed_bytes,
        capture_output=True,
        check=True,
    )
    assert b"BEGIN SSH SIGNATURE" in result.stdout
    envelope = document["signature"]
    assert isinstance(envelope, dict)
    envelope["value"] = base64.b64encode(result.stdout).decode("ascii")
    with pytest.raises(ValueError):
        verify_registry(canonical_json(document), _trust())


def _replace(document: dict[str, object], path: tuple[str | int, ...], value: object) -> None:
    """Change one fixture field without emulating a production validator."""
    current: object = document
    for component in path[:-1]:
        if isinstance(current, dict) and isinstance(component, str):
            current = current[component]
        else:
            assert isinstance(current, list) and isinstance(component, int)
            current = current[component]
    last = path[-1]
    if isinstance(current, dict) and isinstance(last, str):
        current[last] = value
    else:
        assert isinstance(current, list) and isinstance(last, int)
        current[last] = value


@pytest.mark.parametrize(
    ("path", "value"),
    [
        (("entries", 0), []),
        (("entries", 0, "name"), "bad/name"),
        (("entries", 0, "summary"), "line\nbreak"),
        (("entries", 0, "publisher"), ""),
        (("entries", 0, "publisher"), "x" * 4097),
        (("entries", 0, "source"), {}),
        (("entries", 0, "source", "version"), "latest"),
        (("entries", 0, "source", "integrity"), "sha256:" + "0" * 64),
        (("entries", 0, "source", "integrity"), "sha512-!"),
        (("entries", 0, "source", "integrity"), "sha512-YQ=="),
        (("entries", 0, "source", "launch"), []),
        (("entries", 0, "source", "launch"), [False]),
        (("entries", 0, "source", "launch"), ["node"] * 33),
        (("entries", 0, "source", "kind"), "remote"),
        (("entries", 0, "env"), []),
        (("entries", 0, "env"), {"TOKEN": "ref:"}),
        (("entries", 0, "env"), {"TOKEN": "ref:line\nbreak"}),
        (
            ("entries", 0, "parameters"),
            [{"name": "root", "kind": "file", "arg": "{root}", "required": True}],
        ),
        (
            ("entries", 0, "parameters"),
            [{"name": "root", "kind": "absolute-dir", "arg": "{other}", "required": True}],
        ),
        (
            ("entries", 0, "parameters"),
            [{"name": "root", "kind": "absolute-dir", "arg": "{root}", "required": "yes"}],
        ),
        (
            ("entries", 0, "tools"),
            [{"name": "run", "descriptor_sha256": "sha256:" + "0" * 64, "risk": "admin"}],
        ),
        (("entries", 0, "default_allowed"), ["read_file", "read_file"]),
    ],
)
def test_entry_refusal_matrix(path: tuple[str | int, ...], value: object) -> None:
    """Signed fixture changes cannot cross source, scope, tool or input bounds."""
    document = _document()
    _replace(document, path, value)
    with pytest.raises(ValueError):
        verify_registry(_sign(document), _trust())


@pytest.mark.parametrize("field", ["entries", "parameters", "tools"])
def test_duplicate_names_are_refused(field: str) -> None:
    """Repeated entry, parameter and tool names cannot have ambiguous meaning."""
    document = _document()
    if field == "entries":
        values = document["entries"]
    else:
        entries = document["entries"]
        assert isinstance(entries, list)
        values = entries[0][field]
    assert isinstance(values, list)
    values.append(copy.deepcopy(values[0]))
    with pytest.raises(ValueError):
        verify_registry(_sign(document), _trust())


@pytest.mark.parametrize("kind", ["pypi", "binary"])
def test_sha256_package_sources_are_explicitly_pinned(kind: str) -> None:
    """Non-npm source data carries an algorithm-qualified immutable artifact pin."""
    document = _document()
    entries = document["entries"]
    assert isinstance(entries, list)
    entries[0]["source"]["kind"] = kind
    entries[0]["source"]["integrity"] = "sha256:" + "4" * 64
    entries[0]["env"] = {"TOKEN": "ref:operator-token"}
    assert verify_registry(_sign(document), _trust()).generation == 7
    entries[0]["source"]["integrity"] = "md5:" + "4" * 32
    with pytest.raises(ValueError):
        verify_registry(_sign(document), _trust())


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("version", True),
        ("algorithm", "sshsig"),
        ("key_id", "missing"),
        ("value", "!"),
        ("value", "YQ=="),
        ("extra", True),
    ],
)
def test_signature_metadata_is_bound_and_exact(field: str, value: object) -> None:
    """Malformed, foreign or extended envelopes are not valid registry signatures."""
    document = json.loads(_sign(_document()))
    document["signature"][field] = value
    with pytest.raises(ValueError):
        verify_registry(canonical_json(document), _trust())


@pytest.mark.parametrize(
    "trust", [None, [], {"version": 1, "keys": []}, {"version": 1, "keys": [{}, {}, {}]}]
)
def test_trust_is_explicit_bounded_and_structured(trust: object) -> None:
    """No missing, empty or unbounded trust bundle is accepted."""
    with pytest.raises(ValueError):
        verify_registry(_sign(_document()), trust)


def test_a_bundle_with_only_revoked_keys_is_not_usable() -> None:
    """Revocation never leaves a hidden trusted signer behind."""
    trust = _trust()
    keys = trust["keys"]
    assert isinstance(keys, list)
    keys[0]["revoked"] = True
    with pytest.raises(ValueError):
        verify_registry(_sign(_document()), trust)


def test_registry_size_is_bounded_before_decoding() -> None:
    """Excess input is rejected before JSON or signature processing."""
    with pytest.raises(ValueError):
        verify_registry(b"x" * 1_048_577, _trust())


def test_a_valid_signature_cannot_bypass_the_registry_size_limit(tmp_path: Path) -> None:
    """The size guard rejects otherwise valid signed data before any state write."""
    document = _document()
    original = document["entries"]
    assert isinstance(original, list)
    entries = []
    for index in range(128):
        entry = copy.deepcopy(original[0])
        entry.update(name=f"entry-{index}", summary="s" * 4000, notes="n" * 4000)
        entries.append(entry)
    document["entries"] = entries
    raw = _sign(document)
    assert len(raw) > 1_048_576
    with pytest.raises(ValueError, match="size limit"):
        verify_registry(raw, _trust())
    path = tmp_path / "state" / "registry.json"
    with pytest.raises(ValueError, match="size limit"):
        RegistryStore(path, _trust()).accept(raw)
    assert not path.exists()


def test_entry_notes_are_optional_and_snapshot_projections_are_detached() -> None:
    """Optional public metadata does not weaken or mutate authenticated content."""
    document = _document()
    entries = document["entries"]
    assert isinstance(entries, list)
    entries[0].pop("notes")
    registry = verify_registry(_sign(document), _trust())
    projected = registry.document()["entries"]
    assert isinstance(projected, list)
    projected[0]["summary"] = "changed outside the snapshot"
    assert registry.document()["entries"] == entries


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema", "other"),
        ("seed_digest", "wrong"),
        ("registry", False),
        ("digest", "wrong"),
        ("generation", True),
    ],
)
def test_corrupt_state_never_resets_generation_or_trust(
    tmp_path: Path, field: str, value: object
) -> None:
    """Owner-state corruption is a refusal, never an implicit fresh bootstrap."""
    path = tmp_path / "state" / "registry.json"
    store = RegistryStore(path, _trust())
    raw = _sign(_document())
    assert store.accept(raw)[1] == "accepted"
    assert store.accept(raw)[1] == "unchanged"
    record = json.loads(path.read_bytes())
    record[field] = value
    path.write_bytes(canonical_json(record))
    before = path.read_bytes()
    with pytest.raises(ValueError):
        store.accept(raw)
    assert path.read_bytes() == before


def test_rotation_cannot_revoke_the_announcing_signer(tmp_path: Path) -> None:
    """A trusted announcement retains its signer for the announcing generation."""
    path = tmp_path / "state" / "registry.json"
    store = RegistryStore(path, _trust())
    store.accept(_sign(_document()))
    before = path.read_bytes()
    document = _document()
    document["generation"] = 8
    owner = json.loads((_FIXTURES / "registry-owner.json").read_text())["next_trust_bundle"]
    document["next_trust_bundle"] = owner
    with pytest.raises(ValueError):
        store.accept(_sign(document))
    assert path.read_bytes() == before


def test_replacing_seed_trust_does_not_reset_existing_state(tmp_path: Path) -> None:
    """The operator must reconcile a changed bootstrap rather than silently resetting."""
    path = tmp_path / "state" / "registry.json"
    RegistryStore(path, _trust()).accept(_sign(_document()))
    before = path.read_bytes()
    owner = json.loads((_FIXTURES / "registry-owner.json").read_text())["next_trust_bundle"]
    with pytest.raises(ValueError):
        RegistryStore(path, owner).accept((_FIXTURES / "registry-owner.json").read_bytes())
    assert path.read_bytes() == before


def test_state_input_limit_precedes_any_publication(tmp_path: Path) -> None:
    """Oversized candidate data cannot create a governing state."""
    path = tmp_path / "state" / "registry.json"
    with pytest.raises(ValueError):
        RegistryStore(path, _trust()).accept(b"x" * 1_048_577)
    assert not path.exists()


def test_diff_exposes_exact_package_and_tool_pin_changes() -> None:
    """Reviewers see every changed field rather than only an entry name."""
    before = verify_registry(_sign(_document()), _trust())
    document = _document()
    entries = document["entries"]
    assert isinstance(entries, list)
    entries[0]["source"]["version"] = "1.2.4"
    entries[0]["command_sha256"] = "sha256:" + "5" * 64
    entries[0]["tools"][0]["descriptor_sha256"] = "sha256:" + "6" * 64
    after = verify_registry(_sign(document), _trust())
    difference = registry_diff(before, after)
    assert difference["added"] == [] and difference["removed"] == []
    before_entries = before.document()["entries"]
    assert isinstance(before_entries, list)
    assert difference["changed"] == [
        {"name": "filesystem", "before": before_entries[0], "after": entries[0]}
    ]
    entries[0]["name"] = "git-reader"
    renamed = verify_registry(_sign(document), _trust())
    assert registry_diff(before, renamed) == {
        "added": ["git-reader"],
        "removed": ["filesystem"],
        "changed": [],
    }
