# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — operable multi-hub serving-policy configuration tests

from __future__ import annotations

import json
from pathlib import Path
from typing import TypedDict, Unpack

import pytest

from synapse_channel.core.federation import FederationPeer, ScopeGrant
from synapse_channel.core.federation_store import (
    FederationRecord,
    PeerProvenance,
    save_store,
)
from synapse_channel.core.multihub_serving_config import (
    MultiHubServingConfigError,
    load_multihub_serving_config,
)

_PIN = "sha256:" + ("a" * 64)


def _store(
    path: Path,
    *,
    namespaces: frozenset[str] = frozenset({"PROJECT"}),
    keys: frozenset[str] = frozenset({"key-1"}),
    pins: frozenset[str] = frozenset({_PIN}),
    revoked: bool = False,
) -> Path:
    peer = FederationPeer(
        domain_id="domain-a",
        namespaces=namespaces,
        certificate_pins=pins,
        signing_key_ids=keys,
        scope_grants=(ScopeGrant("observe", "PROJECT"),),
        revoked=revoked,
    )
    save_store(
        path,
        [FederationRecord(peer, PeerProvenance("ceremony", 1.0, "operator"))],
    )
    return path


def _document(**updates: object) -> dict[str, object]:
    document: dict[str, object] = {
        "version": 1,
        "federation_store": "federation.json",
        "client_ca_file": "client-ca.pem",
        "grants": [
            {
                "sender": "fleet-a",
                "domain_id": "domain-a",
                "namespace": "PROJECT",
                "signing_key_id": "key-1",
            }
        ],
    }
    document.update(updates)
    return document


class _StoreOverrides(TypedDict, total=False):
    """Vary one backing-store field while preserving the fixture's other defaults."""

    namespaces: frozenset[str]
    keys: frozenset[str]
    pins: frozenset[str]


def _policy(
    tmp_path: Path,
    document: dict[str, object] | None = None,
    **store_overrides: Unpack[_StoreOverrides],
) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    _store(tmp_path / "federation.json", **store_overrides)
    client_ca = tmp_path / "client-ca.pem"
    client_ca.write_text("public CA material\n", encoding="utf-8")
    client_ca.chmod(0o600)
    path = tmp_path / "serving-policy.json"
    path.write_text(json.dumps(document or _document()), encoding="utf-8")
    path.chmod(0o600)
    return path


def test_loads_relative_paths_and_composes_one_trust_source(tmp_path: Path) -> None:
    loaded = load_multihub_serving_config(_policy(tmp_path))

    assert loaded.client_ca_file == tmp_path / "client-ca.pem"
    assert loaded.client_ca_data == b"public CA material"
    assert loaded.federation_store == tmp_path / "federation.json"
    assert loaded.policy.federation.domains() == ("domain-a",)
    grant = loaded.policy.grants["fleet-a"]
    assert (grant.domain_id, grant.namespace, grant.signing_key_id) == (
        "domain-a",
        "PROJECT",
        "key-1",
    )
    trusted = loaded.policy.mtls.peers["domain-a"]
    assert trusted.certificate_pins == frozenset({_PIN})
    assert trusted.projects == frozenset({"PROJECT"})


def test_preserves_revocation_as_a_live_deny_policy(tmp_path: Path) -> None:
    path = _policy(tmp_path)
    _store(tmp_path / "federation.json", revoked=True)

    loaded = load_multihub_serving_config(path)

    peer = loaded.policy.federation.peer("domain-a")
    assert peer is not None
    assert peer.revoked is True
    assert loaded.policy.mtls.peers["domain-a"].revoked is True


@pytest.mark.parametrize(
    ("document", "message"),
    [
        (_document(version=2), "unsupported"),
        (_document(version=True), "version must be an integer"),
        (_document(grants=[]), "non-empty list"),
        (_document(extra=True), "unknown fields"),
        (
            _document(
                grants=[
                    {
                        "sender": "fleet-a",
                        "domain_id": "domain-a",
                        "namespace": "PROJECT",
                        "signing_key_id": "key-1",
                    },
                    {
                        "sender": "fleet-a",
                        "domain_id": "domain-a",
                        "namespace": "PROJECT",
                        "signing_key_id": "key-1",
                    },
                ]
            ),
            "sender 'fleet-a' twice",
        ),
    ],
)
def test_refuses_ambiguous_or_unsupported_documents(
    tmp_path: Path, document: dict[str, object], message: str
) -> None:
    with pytest.raises(MultiHubServingConfigError, match=message):
        load_multihub_serving_config(_policy(tmp_path, document))


_UNBACKED_GRANT_CASES: tuple[tuple[_StoreOverrides, dict[str, object], str], ...] = (
    ({}, {"domain_id": "missing"}, "unknown federation domain"),
    ({"namespaces": frozenset({"OTHER"})}, {}, "namespace is absent"),
    ({"keys": frozenset({"other-key"})}, {}, "signing key is absent"),
    ({"pins": frozenset()}, {}, "has no certificate pin"),
)


@pytest.mark.parametrize(("store_overrides", "grant_updates", "message"), _UNBACKED_GRANT_CASES)
def test_refuses_grants_not_backed_by_federation_material(
    tmp_path: Path,
    store_overrides: _StoreOverrides,
    grant_updates: dict[str, object],
    message: str,
) -> None:
    """Reject a grant when a required backing-store field is absent."""
    document = _document()
    grants = document["grants"]
    assert isinstance(grants, list)
    first_grant = grants[0]
    assert isinstance(first_grant, dict)
    grant = dict(first_grant)
    grant.update(grant_updates)
    document["grants"] = [grant]
    path = _policy(tmp_path, document, **store_overrides)

    with pytest.raises(MultiHubServingConfigError, match=message):
        load_multihub_serving_config(path)


def test_refuses_duplicate_json_fields_and_symlinked_policy(tmp_path: Path) -> None:
    path = _policy(tmp_path)
    path.write_text(
        '{"version":1,"version":1,"federation_store":"federation.json",'
        '"client_ca_file":"client-ca.pem","grants":[]}',
        encoding="utf-8",
    )
    with pytest.raises(MultiHubServingConfigError, match="repeats field 'version'"):
        load_multihub_serving_config(path)

    target = _policy(tmp_path / "other")
    alias = tmp_path / "policy-link.json"
    alias.symlink_to(target)
    with pytest.raises(MultiHubServingConfigError, match="cannot securely open"):
        load_multihub_serving_config(alias)


def test_refuses_missing_client_ca_before_hub_start(tmp_path: Path) -> None:
    path = _policy(tmp_path)
    (tmp_path / "client-ca.pem").unlink()

    with pytest.raises(MultiHubServingConfigError, match="multi-hub client CA"):
        load_multihub_serving_config(path)


@pytest.mark.parametrize("trust_name", ["federation.json", "client-ca.pem"])
def test_refuses_symlinked_referenced_trust_input(tmp_path: Path, trust_name: str) -> None:
    path = _policy(tmp_path)
    target = tmp_path / trust_name
    moved = tmp_path / f"real-{trust_name}"
    target.rename(moved)
    target.symlink_to(moved)

    with pytest.raises(MultiHubServingConfigError, match="cannot securely open"):
        load_multihub_serving_config(path)


@pytest.mark.parametrize("trust_name", ["serving-policy.json", "federation.json", "client-ca.pem"])
def test_refuses_non_owner_only_trust_input(tmp_path: Path, trust_name: str) -> None:
    path = _policy(tmp_path)
    (tmp_path / trust_name).chmod(0o644)

    with pytest.raises(MultiHubServingConfigError, match="owner-only|accessible by other"):
        load_multihub_serving_config(path)


def test_an_identity_grant_loads_and_may_rest_on_a_pinless_peering(tmp_path: Path) -> None:
    path = _policy(tmp_path)
    _store(tmp_path / "federation.json", pins=frozenset())
    grant: dict[str, object] = {
        "sender": "fleet-a",
        "domain_id": "domain-a",
        "namespace": "PROJECT",
        "signing_key_id": "key-1",
        "identity_key_id": " fleet-a-identity ",
    }
    document = _document(grants=[grant])
    path.write_text(json.dumps(document), encoding="utf-8")

    loaded = load_multihub_serving_config(path)

    assert loaded.policy.grants["fleet-a"].identity_key_id == "fleet-a-identity"
    assert loaded.policy.mtls.peers["domain-a"].certificate_pins == frozenset()
    assert (
        load_multihub_serving_config(_policy(tmp_path / "plain"))
        .policy.grants["fleet-a"]
        .identity_key_id
        is None
    )

    grant["identity_key_id"] = "  "
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(MultiHubServingConfigError, match=r"grants\[0\]\.identity_key_id"):
        load_multihub_serving_config(path)
