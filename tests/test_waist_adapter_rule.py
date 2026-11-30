# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the narrow-waist adapter-rule CI checker
"""Verify committed waist schemas pass and external protocol pins fail across all keywords."""

from __future__ import annotations

import datetime as dt
import json
import runpy
import sys
from pathlib import Path
from typing import Any

import pytest
from tools.check_waist_adapter_rule import (
    JSON_SCHEMA_2020_12,
    REQUIRED_WAIST_CONTRACTS,
    adapter_manifest_violations,
    check_waist_schemas,
    inspect_schema_document,
    load_adapter_manifest,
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


_REVISION_DATES = (
    "2024-11-05",
    "2025-03-26",
    "2025-06-18",
    "2025-11-25",
    "2026-07-28",
)
_DIGEST = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"


def test_generic_iso_dates_and_schema_date_format_are_not_protocol_pins() -> None:
    """A generic calendar date, including a schema date format, is not a protocol pin."""
    doc = _base_schema()
    doc["properties"]["noted_on"] = {"type": "string", "const": "2026-01-15"}
    doc["properties"]["opened_on"] = {"type": "string", "default": "2020-01-01"}
    doc["properties"]["when"] = {"type": "string", "format": "date"}
    doc["properties"]["shape"] = {"type": "string", "pattern": "^1996-05-01$"}
    doc["properties"]["empty"] = {"default": {}}
    doc["properties"]["count"] = {"const": 1}
    assert inspect_schema_document(Path("dates.schema.json"), doc) == []


@pytest.mark.parametrize("keyword", ["const", "enum", "default"])
@pytest.mark.parametrize("revision", _REVISION_DATES)
def test_protocol_revision_dates_are_refused(keyword: str, revision: str) -> None:
    """Each known protocol revision date is refused in const, enum, and default."""
    value: object = [revision] if keyword == "enum" else revision
    doc = _base_schema()
    doc["properties"]["adapter_ref"] = {"type": "string", keyword: value}
    violations = inspect_schema_document(Path("revision.schema.json"), doc)
    assert len(violations) == 1
    assert "external protocol date version" in violations[0].render()


@pytest.mark.parametrize(
    ("keyword", "bad_value", "expected_label"),
    [
        ("const", "gen_ai.request.model", "gen_ai"),
        ("enum", ["wimse-token"], "WIMSE"),
        ("default", "cedar-policy", "Cedar"),
        ("pattern", "gen_ai.", "gen_ai"),
    ],
)
def test_gen_ai_wimse_and_cedar_are_refused(
    keyword: str,
    bad_value: object,
    expected_label: str,
) -> None:
    """gen_ai names, WIMSE, and Cedar are refused in the inspected schema keywords."""
    doc = _base_schema()
    doc["properties"]["adapter_ref"] = {"type": "string", keyword: bad_value}
    violations = inspect_schema_document(Path("external.schema.json"), doc)
    assert len(violations) == 1
    assert expected_label in violations[0].render()


def _manifest(**overrides: object) -> dict[str, object]:
    """Return one complete adapter manifest, with ``overrides`` applied."""
    document: dict[str, object] = {
        "name": "mcp-adapter",
        "external_protocol": "MCP",
        "external_version": "2026-07-28",
        "verified_at": "2026-07-28",
        "verification_source": "https://example.com/spec",
        "verification_digest": _DIGEST,
    }
    document.update(overrides)
    return document


def test_a_verified_adapter_manifest_is_accepted(tmp_path: Path) -> None:
    """A complete manifest is accepted from a table and from a TOML file."""
    assert adapter_manifest_violations(Path("adapter.toml"), _manifest()) == []
    quoted = tmp_path / "quoted.toml"
    quoted.write_text(
        "\n".join(
            [
                'name = "mcp-adapter"',
                'external_protocol = "MCP"',
                'external_version = "2026-07-28"',
                'verified_at = "2026-07-28"',
                'verification_source = "https://example.com/spec"',
                f'verification_digest = "sha256:{_DIGEST}"',
            ]
        ),
        encoding="utf-8",
    )
    dated = tmp_path / "dated.toml"
    dated.write_text(
        "\n".join(
            [
                'name = "mcp-adapter"',
                'external_protocol = "MCP"',
                'external_version = "2026-07-28"',
                "verified_at = 2026-07-28",
                'verification_source = "https://example.com/spec"',
                f'verification_digest = "{_DIGEST}"',
            ]
        ),
        encoding="utf-8",
    )
    assert load_adapter_manifest(quoted) == []
    assert load_adapter_manifest(dated) == []


def test_a_manifest_without_verification_fields_is_refused(tmp_path: Path) -> None:
    """Missing verification fields refuse the manifest before any other use."""
    incomplete = {key: value for key, value in _manifest().items() if key != "verified_at"}
    violations = adapter_manifest_violations(Path("adapter.toml"), incomplete)
    assert len(violations) == 1
    assert "verified_at" in violations[0].reason
    bare = tmp_path / "bare.toml"
    bare.write_text(
        "\n".join(
            [
                'name = "mcp-adapter"',
                'external_protocol = "MCP"',
                'external_version = "2026-07-28"',
                'verification_source = "https://example.com/spec"',
            ]
        ),
        encoding="utf-8",
    )
    loaded = load_adapter_manifest(bare)
    assert loaded
    assert "verified_at" in loaded[0].reason
    assert "verification_digest" in loaded[0].reason


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"verified_at": "2026-02-31"}, "ISO-8601"),
        ({"verified_at": dt.datetime(2026, 7, 28, 0, 0, 0)}, "ISO-8601"),
        ({"verified_at": 20260728}, "ISO-8601"),
        ({"verification_source": "http://example.com/spec"}, "https"),
        ({"verification_source": "https://"}, "https"),
        ({"verification_digest": _DIGEST.upper()}, "64 lowercase hex"),
        ({"verification_digest": _DIGEST[:-1]}, "64 lowercase hex"),
        ({"name": ""}, "name must be a non-empty string"),
        ({"name": 1}, "name must be a non-empty string"),
        ({"external_protocol": "MCP\n"}, "external_protocol must be a non-empty string"),
        ({"external_version": "   "}, "external_version must be a non-empty string"),
    ],
)
def test_malformed_manifest_fields_are_refused(overrides: dict[str, object], expected: str) -> None:
    """Each malformed manifest field is refused on its own."""
    violations = adapter_manifest_violations(Path("adapter.toml"), _manifest(**overrides))
    assert len(violations) == 1
    assert expected in violations[0].reason


def test_a_manifest_that_is_not_a_table_or_toml_is_refused(tmp_path: Path) -> None:
    """A list, unreadable path, and invalid TOML are refused before field checks."""
    assert adapter_manifest_violations(Path("adapter.toml"), ["not-a-table"])
    missing = tmp_path / "missing.toml"
    assert "cannot read" in load_adapter_manifest(missing)[0].reason
    broken = tmp_path / "broken.toml"
    broken.write_text("= not toml", encoding="utf-8")
    assert "cannot parse TOML" in load_adapter_manifest(broken)[0].reason
    directory = tmp_path / "dir.toml"
    directory.mkdir()
    assert "cannot read" in load_adapter_manifest(directory)[0].reason


def test_manifest_cli_reports_a_bad_manifest_and_accepts_a_good_one(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The checker CLI refuses a manifest without verification and accepts a complete one."""
    bad = tmp_path / "bad.toml"
    bad.write_text('name = "mcp-adapter"\n', encoding="utf-8")
    assert main(["--schemas-dir", str(WAIST_DIR), "--manifest", str(bad)]) == 1
    assert "FAIL" in capsys.readouterr().err
    good = tmp_path / "good.toml"
    good.write_text(
        "\n".join(
            [
                'name = "mcp-adapter"',
                'external_protocol = "MCP"',
                'external_version = "2026-07-28"',
                'verified_at = "2026-07-28"',
                'verification_source = "https://example.com/spec"',
                f'verification_digest = "{_DIGEST}"',
            ]
        ),
        encoding="utf-8",
    )
    assert main(["--schemas-dir", str(WAIST_DIR), "--manifest", str(good)]) == 0
    assert "PASS" in capsys.readouterr().out


def test_the_checker_can_be_run_as_a_program(monkeypatch: pytest.MonkeyPatch) -> None:
    """Running the checker file as a program checks the repository schemas."""
    script = REPO_ROOT / "tools" / "check_waist_adapter_rule.py"
    monkeypatch.setattr(sys, "argv", [str(script)])
    with pytest.raises(SystemExit) as caught:
        runpy.run_path(str(script), run_name="__main__")
    assert caught.value.code == 0
