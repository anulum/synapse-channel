# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for narrow-waist contract compatibility and critical fields
"""Verify waist identity parsing, critical fields, enum policies, N-1 tolerance, and RFC 8785."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from synapse_channel.core.aef_canonical import AefCanonicalizationError
from synapse_channel.core.waist_compatibility import (
    ContractIdentity,
    EnumPolicy,
    WaistCompatibilityError,
    WaistReaderSpec,
    canonicalize_waist_document,
    parse_contract_version,
    read_waist_document,
    validate_critical_field,
)

VECTORS_PATH = Path(__file__).parent / "fixtures" / "waist" / "compatibility_v1_vectors.json"


def _spec_from_fixture(data: dict[str, Any]) -> WaistReaderSpec:
    """Build a :class:`WaistReaderSpec` from the committed vector fixture."""
    raw = data["spec"]
    policies = {
        name: EnumPolicy(allowed=frozenset(cfg["allowed"]), fallback=cfg["fallback"])
        for name, cfg in raw["enum_policies"].items()
    }
    return WaistReaderSpec(
        contract_name=raw["contract_name"],
        major=raw["major"],
        known_fields=frozenset(raw["known_fields"]),
        required_fields=frozenset(raw["required_fields"]),
        enum_policies=policies,
    )


def test_committed_compatibility_vectors_pass_end_to_end() -> None:
    """Every valid, invalid, N-1, and RFC 8785 vector in the committed fixture holds."""
    fixture = json.loads(VECTORS_PATH.read_text(encoding="utf-8"))
    spec = _spec_from_fixture(fixture)

    for case in fixture["valid_cases"]:
        result = read_waist_document(case["document"], spec)
        assert list(result.ignored_unknown) == case["expected_ignored"], case["name"]
        assert result.enum_resolutions == case["expected_enums"], case["name"]

    for case in fixture["invalid_cases"]:
        with pytest.raises(WaistCompatibilityError) as exc_info:
            read_waist_document(case["document"], spec)
        assert case["error_contains"] in str(exc_info.value), case["name"]

    utf16_vec = fixture["canonical_utf16_vector"]
    assert canonicalize_waist_document(utf16_vec["input_json"]).hex() == utf16_vec["canonical_hex"]

    for bad in fixture["canonical_refusals"]:
        raw: str | bytes = (
            bytes.fromhex(bad["raw_hex"]) if "raw_hex" in bad else str(bad["raw_utf8"])
        )
        with pytest.raises(AefCanonicalizationError):
            canonicalize_waist_document(raw)


def test_parse_contract_version_and_reader_spec_edges() -> None:
    """Valid major/minor forms parse cleanly; malformed identities and specs are refused."""
    parsed = parse_contract_version("synapse.evidence-bundle.v2.10")
    assert parsed == ContractIdentity(name="synapse.evidence-bundle", major=2, minor=10)
    assert parsed.major_id == "synapse.evidence-bundle.v2"
    assert parse_contract_version("synapse.wire.v1").minor is None

    for bad in (123, "", "SYNAPSE.wire.v1", "synapse.wire.v0", "synapse.wire.v1.01", "wire"):
        with pytest.raises(WaistCompatibilityError):
            parse_contract_version(bad)

    with pytest.raises(WaistCompatibilityError, match="allowed values"):
        EnumPolicy(allowed=frozenset())
    with pytest.raises(WaistCompatibilityError, match="allowed values"):
        EnumPolicy(allowed=frozenset({""}))
    with pytest.raises(WaistCompatibilityError, match="fallback"):
        EnumPolicy(allowed=frozenset({"a"}), fallback="")

    with pytest.raises(WaistCompatibilityError, match="at least 1"):
        WaistReaderSpec(contract_name="synapse.wire", major=0, known_fields=frozenset({"a"}))
    with pytest.raises(WaistCompatibilityError, match="required_fields"):
        WaistReaderSpec(
            contract_name="synapse.wire",
            major=1,
            known_fields=frozenset({"a"}),
            required_fields=frozenset({"b"}),
        )


def test_read_waist_document_refuses_structural_and_enum_type_errors() -> None:
    """Non-objects, missing contract/required fields, and non-string enums fail closed."""
    spec = WaistReaderSpec(
        contract_name="synapse.wire",
        major=1,
        known_fields=frozenset({"kind"}),
        required_fields=frozenset({"kind"}),
        enum_policies={"kind": EnumPolicy(allowed=frozenset({"ping"}))},
    )
    with pytest.raises(WaistCompatibilityError, match="JSON object"):
        read_waist_document(["not", "an", "object"], spec)
    with pytest.raises(WaistCompatibilityError, match="missing required 'contract'"):
        read_waist_document({"kind": "ping"}, spec)
    with pytest.raises(WaistCompatibilityError, match="unexpected contract"):
        read_waist_document({"contract": "synapse.spend.v1", "kind": "ping"}, spec)
    with pytest.raises(WaistCompatibilityError, match="missing required field 'kind'"):
        read_waist_document({"contract": "synapse.wire.v1"}, spec)
    with pytest.raises(WaistCompatibilityError, match="non-empty string"):
        read_waist_document({"contract": "synapse.wire.v1", "kind": 7}, spec)
    with pytest.raises(WaistCompatibilityError, match="non-empty string"):
        read_waist_document({"contract": "synapse.wire.v1", "kind": ""}, spec)

    # Empty critical list and whitespace-padded critical elements.
    assert validate_critical_field({}) == ()
    assert validate_critical_field({"critical": []}) == ()
    with pytest.raises(WaistCompatibilityError, match="invalid entry"):
        validate_critical_field({"critical": [" padded "]})

    # Unknown critical field is refused; critical itself is never ignored.
    res = read_waist_document(
        {"contract": "synapse.wire.v1", "kind": "ping", "critical": ["kind", "critical"]},
        spec,
    )
    assert res.critical == ("kind", "critical")
    assert res.known["kind"] == "ping"
