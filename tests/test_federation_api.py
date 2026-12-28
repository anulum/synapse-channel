# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the federation interface is exact, lazy and identical to its definitions
"""Pin ``synapse_channel.federation_api``: its names, their grouping and its lazy loading.

The fleet inventory guard (``tests/test_federation_consumer_contract.py``) pins the
same names by defining module and kind, and checks that each name on this surface is
its defining module's own object; this file pins the surface itself.
"""

from __future__ import annotations

import ast
import importlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

import synapse_channel
from hang_guard import HANG_GUARD_SECONDS, OUTLASTS_THE_GUARD_SECONDS
from synapse_channel import federation_api

# The federation surface inventory (109 at its introduction, 110 once the fleet tier dropped
# its record-keeping copies and read Core's wire version where it is defined, 119 with the
# operation record projector, 130 with the read-only event-log reader exports, 133 with the
# Fleet mirror contract parser exports, 141 with the owner-only path validation names
# adopted in the fleet retirement units, 142 with the public event view a follower
# applies before it fingerprints a peer's events, 144 with its version and the
# withheld-stub test, 147 with the release-receipt body-signature,
# content-digest and log-binding verifiers, 150 with the row-MAC key-ring
# exports, and 151 with the released public view versions); changing the count is a
# reviewed edit here, in the inventory guard and on the API stability page.
_SURFACE_SIZE = 151


def test_the_surface_is_sorted_unique_and_of_the_promised_size() -> None:
    assert federation_api.__all__ == sorted(set(federation_api.__all__))
    assert len(federation_api.__all__) == _SURFACE_SIZE


def test_the_capability_modules_partition_the_surface() -> None:
    owners = federation_api._CAPABILITY_OF
    assert set(owners) == set(federation_api.__all__)
    for capability in sorted(set(owners.values())):
        module = importlib.import_module(f"synapse_channel.federation_api.{capability}")
        assert module.__all__ == sorted(
            name for name, owner in owners.items() if owner == capability
        )
        for name in module.__all__:
            assert getattr(federation_api, name) is getattr(module, name)


def test_a_name_off_the_surface_is_an_attribute_error() -> None:
    with pytest.raises(AttributeError, match="has no attribute 'EventStore'"):
        _ = federation_api.EventStore
    for private_or_deferred in (
        "_private_helper",
        "MAX_MIRROR_BYTES",
        "parse_mirror_document",
        "ProtocolAwareEventFetcher",
        "create_owner_only_file",
        "apply_owner_only_file",
        "apply_owner_only_dir",
        "owner_birth_sddl",
        "owner_birth_security_descriptor",
    ):
        assert not hasattr(federation_api, private_or_deferred)


def test_listing_and_star_import_show_exactly_the_surface() -> None:
    assert dir(federation_api) == federation_api.__all__
    namespace: dict[str, object] = {}
    exec("from synapse_channel.federation_api import *", namespace)
    assert set(namespace) - {"__builtins__"} == set(federation_api.__all__)


def test_importing_the_surface_loads_no_other_module() -> None:
    probe = (
        "import sys, synapse_channel\n"
        "before = set(sys.modules)\n"
        "import synapse_channel.federation_api\n"
        "print(sorted(set(sys.modules) - before))\n"
    )
    package_root = Path(synapse_channel.__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        check=True,
        cwd=package_root,
        env={**os.environ, "PYTHONPATH": str(package_root)},
        text=True,
        timeout=HANG_GUARD_SECONDS,
    )
    assert result.stdout.strip() == "['synapse_channel.federation_api']"


def test_the_package_root_resolves_one_public_name() -> None:
    """The package root loads a public name on first use and lists the surface."""
    from synapse_channel.core.protocol import MessageType

    assert synapse_channel.MessageType is MessageType
    assert "MessageType" in dir(synapse_channel)
    with pytest.raises(AttributeError, match="has no attribute 'not_a_public_name'"):
        _ = synapse_channel.not_a_public_name


def _type_checking_bindings(source: str) -> list[tuple[str, str, str]]:
    """Return ``(module, imported name, local name)`` from ``TYPE_CHECKING`` blocks."""
    bindings: list[tuple[str, str, str]] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.If):
            continue
        test = node.test
        if not isinstance(test, ast.Name) or test.id != "TYPE_CHECKING":
            continue
        for statement in node.body:
            if not isinstance(statement, ast.ImportFrom) or statement.module is None:
                continue
            for alias in statement.names:
                bindings.append((statement.module, alias.name, alias.asname or alias.name))
    return bindings


def test_type_checking_imports_are_the_runtime_lazy_exports(tmp_path: Path) -> None:
    """Every ``TYPE_CHECKING`` name is the same object the lazy export returns.

    The blocks themselves do not run. This is their applicability check: the
    parsed import, the runtime object, and a strict mypy probe of a consumer.
    """
    negative = _type_checking_bindings(
        "\n".join(
            (
                "if OTHER:",
                "    from os import path",
                "if True:",
                "    x = 1",
                "if TYPE_CHECKING:",
                "    x = 1",
                "    from . import local_name",
                "    from os import path as file_path",
                "",
            )
        )
    )
    assert negative == [("os", "path", "file_path")]

    package_root = Path(synapse_channel.__file__).resolve().parent
    surface = package_root / "federation_api" / "__init__.py"
    surface_bindings = _type_checking_bindings(surface.read_text(encoding="utf-8"))
    for module_name, imported, local in surface_bindings:
        assert local == imported
        defining = importlib.import_module(module_name)
        assert getattr(federation_api, local) is getattr(defining, imported)
    # Both ways: a lazy export without its type-only import would be untyped for a consumer.
    assert sorted(local for _, _, local in surface_bindings) == sorted(federation_api.__all__)

    for path in sorted((package_root / "federation_api").glob("*.py")):
        if path.name == "__init__.py" or not path.name.startswith("_"):
            continue
        assert _type_checking_bindings(path.read_text(encoding="utf-8")) == []

    package_source = (package_root / "__init__.py").read_text(encoding="utf-8")
    exports = synapse_channel._EXPORTS
    root_bindings = _type_checking_bindings(package_source)
    for module_name, imported, local in root_bindings:
        assert exports[local] == f"{module_name}:{imported}"
        defining = importlib.import_module(module_name)
        assert getattr(synapse_channel, local) is getattr(defining, imported)
    assert sorted(local for _, _, local in root_bindings) == sorted(exports)

    consumer = tmp_path / "consumer_probe.py"
    consumer.write_text(
        "\n".join(
            (
                "from synapse_channel import SynapseHub",
                "from synapse_channel.federation_api import ClockSkew",
                "",
                "def take(hub: SynapseHub, skew: ClockSkew) -> tuple[SynapseHub, ClockSkew]:",
                "    return hub, skew",
                "",
            )
        ),
        encoding="utf-8",
    )
    probe = subprocess.run(
        [sys.executable, "-m", "mypy", "--strict", str(consumer)],
        capture_output=True,
        check=False,
        cwd=package_root.parent,
        env={**os.environ, "PYTHONPATH": str(package_root.parent)},
        text=True,
        timeout=OUTLASTS_THE_GUARD_SECONDS,
    )
    assert probe.returncode == 0, probe.stdout + probe.stderr


_PUBLIC_CAPABILITIES = {
    "attachments": ["AttachmentError", "AttachmentStore", "MAX_CHUNK_BYTES", "request_attachment"],
    "claims": [
        "ClaimForwardError",
        "ClaimForwardRequest",
        "ClaimForwardResult",
        "ClaimWireError",
        "DEFAULT_FORWARD_TIMEOUT",
        "encode_claim_forward_request",
        "forward_claim",
    ],
    "evidence": [
        "CONTRACT_RESOURCE_ATTRIBUTE",
        "CORRELATION_CONTRACT",
        "CORRELATION_KINDS",
        "CORRELATION_SCHEMA_URL",
        "CorrelationPoint",
        "DEFAULT_EXPORT_TIMEOUT",
        "DEFAULT_MAX_GRAPH_NODES",
        "FEDERATION",
        "FederatedCausalGraph",
        "FederatedNode",
        "GRAPH_KINDS",
        "HubEventRef",
        "LIFECYCLE",
        "OtelProjection",
        "OtelSpanRecord",
        "SERVICE_NAME",
        "SPAN_ID_HEX_LENGTH",
        "SPAN_STATUS_ERROR",
        "SPAN_STATUS_UNSET",
        "SpanAttributeValue",
        "SpanLinkRecord",
        "TASK_CAUSAL_PARENT_FIELD",
        "TaskStatus",
        "build_federated_graph",
        "correlation_points",
        "parse_task_causal_parent",
        "projection_to_json",
        "push_projection",
        "span_id_for_root",
        "trace_id_for_task",
    ],
    "health": ["EntitlementAdvertError", "build_local_fleet_health", "validate_advert"],
    "identity": [
        "IdentityKeyError",
        "MTLSPeerTrustBundle",
        "MTLSTrustedPeer",
        "PeerRegistrationSigner",
        "certificate_sha256_pin",
        "certificate_sha256_pin_from_der",
        "load_peer_registration_signer",
        "load_signing_key",
    ],
    "peers": [
        "ClockSkew",
        "EventFetcher",
        "FederationBundle",
        "MultiHubAuthorisation",
        "MultiHubAuthoriser",
        "ObservedBoardConflict",
        "ObservedBoardProvenance",
        "ObservedState",
        "PING_INTERVAL",
        "PUBLIC_VIEW_VERSION",
        "PUBLIC_VIEW_VERSIONS",
        "STORE_VERSION",
        "authorise_multihub_peer",
        "fold_observed_state",
        "load_store",
        "merge_event_logs",
        "network_fetcher",
        "peer_from_dict",
        "public_event_view",
        "save_store",
        "tag_events",
    ],
    "protocol": ["MessageType", "ProtocolNegotiation", "SynapseAgent"],
    "receipts": [
        "MerkleRoot",
        "RowMacKey",
        "RowMacRing",
        "build_root",
        "check_receipt_merkle_signature",
        "load_or_create_row_mac_key",
        "load_receipt_signing_key",
        "load_receipt_verification_key",
        "render_root_markdown",
        "root_to_json",
        "row_mac_key_path",
        "sign_merkle_commitment",
        "verify_root",
    ],
    "records": [
        "DEFAULT_MAX_EVENTS",
        "DEFAULT_MAX_PAYLOAD_BYTES",
        "EventLogReader",
        "assess_retention",
        "build_export",
        "export_to_json",
        "iter_record_source",
        "render_human",
        "render_retention",
        "retention_to_json",
        "utc_event_time",
    ],
    "security": [
        "SecurePathError",
        "WindowsAce",
        "assert_owner_only_file_path",
        "current_user_key",
        "evaluate_windows_owner_only_policy",
    ],
    "spend": [
        "Connector",
        "DEFAULT_SPEND_TIMEOUT",
        "OwnerRevocation",
        "SpendEpochError",
        "SpendTransportError",
        "SpendTransportTimeoutError",
        "request_spend",
        "usable_grant",
        "verify_owner_revocation",
    ],
    "models": [
        "EventKind",
        "FederationPeer",
        "FederationRecord",
        "HubEvent",
        "JournalInstance",
        "StoredEvent",
    ],
}


@pytest.mark.parametrize("capability", sorted(_PUBLIC_CAPABILITIES))
def test_public_capability_keeps_its_exact_exports_and_object_identity(capability: str) -> None:
    """Check the API by importing each capability as an external consumer."""
    module = importlib.import_module(f"synapse_channel.federation_api.{capability}")
    expected = _PUBLIC_CAPABILITIES[capability]
    assert module.__all__ == expected
    assert dir(module) == expected
    module_file = module.__file__
    assert module_file is not None
    module_path = Path(module_file)
    typed = _type_checking_bindings(module_path.read_text(encoding="utf-8"))
    assert sorted(local for _, _, local in typed) == expected

    namespace: dict[str, object] = {}
    exec(f"from {module.__name__} import *", namespace)
    assert set(namespace) - {"__builtins__"} == set(expected)
    for name in expected:
        assert namespace[name] is getattr(federation_api, name)
    with pytest.raises(AttributeError, match="has no attribute 'unknown_export'"):
        _ = module.unknown_export


def test_shared_models_import_without_loading_the_hub_or_optional_dependencies() -> None:
    """Check module import in a fresh process before resolving any model."""
    code = (
        "import sys, synapse_channel, functools\n"
        "before = set(sys.modules)\n"
        "from synapse_channel.federation_api import models\n"
        "loaded = set(sys.modules) - before\n"
        "print(sorted(name for name in loaded "
        "if name.split('.')[0] not in sys.stdlib_module_names))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        check=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
    )
    assert ast.literal_eval(result.stdout) == [
        "synapse_channel.federation_api",
        "synapse_channel.federation_api._public",
        "synapse_channel.federation_api.models",
    ]


def test_shared_models_preserve_static_consumer_types(tmp_path: Path) -> None:
    """Type-check a consumer importing the model and a capability operation."""
    consumer = tmp_path / "consumer.py"
    consumer.write_text(
        "from collections.abc import Iterable\n"
        "from synapse_channel.federation_api.models import EventKind, HubEvent, StoredEvent\n"
        "from synapse_channel.federation_api.peers import ObservedState, fold_observed_state\n"
        "from typing import assert_type\n"
        "def consume(event: StoredEvent) -> str:\n"
        "    assert_type(event.kind, str)\n"
        "    assert_type(EventKind.CHAT, str)\n"
        "    return event.kind\n"
        "def fold(events: Iterable[HubEvent]) -> ObservedState:\n"
        "    return assert_type(fold_observed_state(events), ObservedState)\n",
        encoding="utf-8",
    )
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--strict",
            "--cache-dir",
            str(tmp_path / "mypy"),
            str(consumer),
        ],
        capture_output=True,
        text=True,
        timeout=OUTLASTS_THE_GUARD_SECONDS,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
