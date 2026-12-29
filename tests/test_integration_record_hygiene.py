# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — public integration records name a role, not a seat
"""Public integration records stay free of vendor-prefixed seat identifiers."""

from __future__ import annotations

import json
import re
import sys
from datetime import date
from pathlib import Path

import pytest
from tools.vendor_discovery import load_inputs
from tools.vendor_watch import load_matrix

ROOT = Path(__file__).resolve().parents[1]
ROLE = "SYNAPSE-CHANNEL/integration-review"
# A product slug such as claude-code is not a seat. A seat continues past that word.
_SEAT = re.compile(r"(?:claude|codex|gemini|grok)-(?!code(?:\b|[^A-Za-z0-9_]))[A-Za-z0-9][\w.-]*")


def _fields(value: object) -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"review_owner", "migration_decision"} and isinstance(item, str):
                found.append(item)
            else:
                found.extend(_fields(item))
    elif isinstance(value, list):
        for item in value:
            found.extend(_fields(item))
    return found


def _integration_records() -> list[Path]:
    """Return the repository's own JSON records under ``integrations/``.

    CI installs each host's npm package into ``integrations/<host>/node_modules``, and
    those third-party files (some of them JSON with comments) are not records.
    """
    root = ROOT / "integrations"
    return sorted(
        path for path in root.rglob("*.json") if "node_modules" not in path.relative_to(root).parts
    )


def test_integration_records_skip_installed_host_packages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A host package installed under ``node_modules`` is not read as an integration record."""
    records = tmp_path / "integrations"
    (records / "pi" / "node_modules" / "pkg").mkdir(parents=True)
    (records / "pi" / "node_modules" / "pkg" / "tsconfig.json").write_text("{\n  // comment\n}\n")
    (records / "pi" / "record.json").write_text("{}")
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)
    assert _integration_records() == [records / "pi" / "record.json"]


def test_integration_records_name_a_role_and_keep_exact_versions() -> None:
    """Validate each review date and preserve the exact integration acceptance evidence."""
    discovery = ROOT / "integrations/vendor-discovery"
    sources, _ = load_inputs(discovery / "sources.json", discovery / "catalog.json")
    matrix = load_matrix(ROOT / "integrations/vendor-watch/compatibility.json")
    for record in (sources, matrix):
        assert record["review_owner"] == ROLE
        reviewed_at = record["reviewed_at"]
        assert date.fromisoformat(reviewed_at).isoformat() == reviewed_at

    leaks = [
        field
        for path in _integration_records()
        for field in _fields(json.loads(path.read_text()))
        if _SEAT.search(field)
    ]
    assert leaks == []

    notes = " ".join(
        row["migration_decision"]
        for row in matrix["surfaces"].values()
        if isinstance(row.get("migration_decision"), str)
    )
    assert "2.1.327" in notes
    assert "0.169.1" in notes
    assert "1.19.6" in notes
    assert "1.7.0" in notes

    for name, version in (
        ("claude-code", "2.1.337"),
        ("codex-cli", "0.174.0"),
        ("gemini-cli", "0.72.0"),
        ("opencode", "2.4.5"),
        ("pi", "1.8.0"),
        ("pi", "1.10.0"),
        ("claude-code", "2.1.346"),
        ("codex-cli", "0.177.3"),
        ("gemini-cli", "0.73.0"),
        ("opencode", "2.5.1"),
        ("claude-code", "2.1.353"),
        ("codex-cli", "0.179.0"),
        ("gemini-cli", "0.74.1"),
        ("opencode", "2.6.6"),
        ("claude-code", "2.1.358"),
        ("codex-cli", "0.180.0"),
        ("opencode", "2.6.7"),
        ("pi", "1.12.0"),
        ("opencode", "2.7.0"),
    ):
        assert version in matrix["surfaces"][name]["migration_decision"]

    catalog = (ROOT / "docs/integration-catalog.md").read_text()
    assert "true only for the exact version" in catalog
    assert "A newer patch stays unaccepted" in catalog
    assert "allow-unverified" not in catalog

    label_test = (ROOT / "tests/test_terminal_label_tmux.py").read_text()
    assert re.search(r"AGENTIC/claude-", label_test) is None
    assert 'owner="PROJECT/worker-a"' in label_test
