# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — machine-readable setup document contract tests

from __future__ import annotations

import json
from typing import get_args

import pytest

from synapse_channel.setup_contract import (
    SETUP_SCHEMA_VERSION,
    SetupCheck,
    SetupCommand,
    SetupRequirement,
    canonical_json,
    setup_error_document,
    setup_schema,
    validated_setup_generation,
    validated_setup_target,
)


def test_contract_records_project_to_exact_fields() -> None:
    requirement = SetupRequirement("hub", "Hub answers.", True, "probe", "Start hub.")
    check = SetupCheck("hub", "pass", True, {"uri": "ws://localhost:8876"}, "Hub answers.")

    assert requirement.as_dict() == {
        "id": "hub",
        "description": "Hub answers.",
        "required": True,
        "evidence_source": "probe",
        "remedy": "Start hub.",
    }
    assert check.as_dict()["status"] == "pass"


def test_canonical_json_is_compact_sorted_and_unicode_safe() -> None:
    document = {"z": "Šotek", "a": 1}
    assert canonical_json(document) == '{"a":1,"z":"Šotek"}'
    assert json.loads(canonical_json(document)) == document


def test_packaged_schema_is_a_valid_draft_2020_12_schema() -> None:
    jsonschema = pytest.importorskip("jsonschema")
    schema = setup_schema()
    validator = jsonschema.validators.validator_for(schema)
    validator.check_schema(schema)
    schema_id = schema["$id"]
    assert isinstance(schema_id, str)
    assert schema_id.endswith("synapse-setup-v1.schema.json")


@pytest.mark.parametrize("command", get_args(SetupCommand))
def test_unknown_profile_error_is_stable_and_schema_valid(command: SetupCommand) -> None:
    """Preserve the requested command and profile in each schema-valid error."""
    jsonschema = pytest.importorskip("jsonschema")
    document = setup_error_document(
        command=command,
        profile="future-profile",
        code="unknown_profile",
    )

    jsonschema.validate(document, setup_schema())
    assert document["schema_version"] == SETUP_SCHEMA_VERSION
    assert document["command"] == command
    assert document["profile"] == "future-profile"
    assert document["code"] == "unknown_profile"
    assert "future-profile" not in str(document["message"])


def test_setup_target_accepts_only_bounded_credential_free_values() -> None:
    target = {
        "uri": "wss://localhost:8876/synapse",
        "project": "DEMO",
        "identity": "DEMO/codex-one",
    }
    assert validated_setup_target(target) == target

    for invalid in (
        None,
        {**target, "extra": "no"},
        {**target, "uri": ""},
        {**target, "uri": "https://localhost"},
        {**target, "uri": "ws://user:secret@localhost"},
        {**target, "uri": "ws://localhost?token=secret"},
        {**target, "uri": "ws://localhost:99999"},
        {**target, "project": "bad project"},
        {**target, "identity": "bad\nidentity"},
    ):
        with pytest.raises(ValueError):
            validated_setup_target(invalid)


def test_setup_generation_requires_exact_bounded_absolute_execution_facts() -> None:
    generation = {
        "package_version": "0.99.24",
        "python_executable": "/usr/bin/python3",
        "synapse_executable": "/usr/bin/synapse",
        "platform_system": "Linux",
        "service_manager_executable": "/usr/bin/systemctl",
    }
    assert validated_setup_generation(generation) == generation
    assert (
        validated_setup_generation(
            {**generation, "synapse_executable": "", "service_manager_executable": ""}
        )["synapse_executable"]
        == ""
    )

    for invalid in (
        None,
        {**generation, "extra": "no"},
        {**generation, "package_version": 1},
        {**generation, "package_version": ""},
        {**generation, "platform_system": "bad\nplatform"},
        {**generation, "python_executable": "relative/python"},
        {**generation, "synapse_executable": "x" * 4097},
    ):
        with pytest.raises(ValueError, match="generation"):
            validated_setup_generation(invalid)
