# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the narrow-waist adapter-rule CI checker
"""Verify committed waist schemas pass and external protocol pins fail across all keywords."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from tools.check_waist_adapter_rule import (
    JSON_SCHEMA_2020_12,
    REQUIRED_WAIST_CONTRACTS,
    check_waist_schemas,
    inspect_schema_document,
    main,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
WAIST_DIR = REPO_ROOT / "docs" / "contracts" / "waist"


def _base_schema() -> dict[str, Any]:
    """Return a minimal valid waist schema for negative-fixture mutations."""
    return {
        "$schema": JSON_SCHEMA_2020_12,
        "type": "object",
        "properties": {
            "contract": {"const": "synapse.wire.v1"},
            "critical": {"type": "array", "items": {"type": "string"}},
            "adapter_ref": {"type": "string"},
        },
    }


def test_repository_waist_schemas_pass_adapter_rule_and_cli(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """All seven repository waist schemas exist and pass the adapter-rule CLI check."""
    assert check_waist_schemas(WAIST_DIR) == []
    assert main(["--schemas-dir", str(WAIST_DIR)]) == 0
    assert "PASS" in capsys.readouterr().out
    present = {path.name.removesuffix(".schema.json") for path in WAIST_DIR.glob("*.schema.json")}
    assert set(REQUIRED_WAIST_CONTRACTS).issubset(present)


@pytest.mark.parametrize(
    ("keyword", "bad_value", "expected_label"),
    [
        ("const", "mcp/2026-07-28", "MCP"),
        ("enum", ["ok", "a2a-v1.0"], "A2A"),
        ("pattern", "^ag-ui-2026-03-01$", "AG-UI"),
        ("default", "a2ui-v0.8", "A2UI"),
        ("const", "spiffe://cluster.local/ns/default", "SPIFFE"),
        ("default", {"spec": "rfc-8693"}, "RFC 8693"),
        ("enum", ["openlineage-2.0"], "OpenLineage"),
        ("pattern", "^cloudevents-1\\.0$", "CloudEvents"),
        ("default", "focus-1.2", "FOCUS"),
        ("const", "2026-07-28", "external protocol date version"),
    ],
)
def test_external_protocol_versions_are_refused_in_every_inspected_keyword(
    keyword: str,
    bad_value: object,
    expected_label: str,
) -> None:
    """Every forbidden external protocol version in const/enum/pattern/default is refused."""
    doc = _base_schema()
    doc["properties"]["adapter_ref"] = {"type": "string", keyword: bad_value}
    violations = inspect_schema_document(Path("test.schema.json"), doc)
    assert len(violations) == 1
    rendered = violations[0].render()
    assert keyword in rendered
    assert expected_label in rendered


def test_adapter_rule_handles_nested_lists_missing_files_and_invalid_schemas(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Structural schema errors, nested allOf arrays, missing dirs, and CLI exit 1 are covered."""
    missing = tmp_path / "missing"
    assert len(check_waist_schemas(missing)) == 1
    assert main(["--schemas-dir", str(missing)]) == 1
    assert "FAIL" in capsys.readouterr().err

    # Non-object, wrong $schema, missing contract/critical, nested list node.
    assert len(inspect_schema_document(Path("bad.json"), ["not-an-object"])) == 1
    wrong_meta = _base_schema()
    wrong_meta["$schema"] = "http://json-schema.org/draft-07/schema#"
    del wrong_meta["properties"]["critical"]
    wrong_meta["allOf"] = [{"properties": {"ext": {"const": "mcp-2.0"}}}, 42]
    violations = inspect_schema_document(Path("bad.json"), wrong_meta)
    assert len(violations) == 3

    # Directory with missing required contracts and invalid JSON file.
    partial = tmp_path / "partial"
    partial.mkdir()
    (partial / "broken.schema.json").write_text("{not-json", encoding="utf-8")
    (partial / "synapse.wire.v1.schema.json").write_text(
        json.dumps(_base_schema()), encoding="utf-8"
    )
    partial_violations = check_waist_schemas(partial)
    assert any("cannot parse JSON" in v.reason for v in partial_violations)
    assert any("missing required waist contract schema" in v.reason for v in partial_violations)
    assert check_waist_schemas(partial, require_all_contracts=False) != []
