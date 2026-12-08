# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the CodeMeta record says what the citation and the package say
"""Keep ``codemeta.json`` a CodeMeta 2.0 record that agrees with its sources.

``CITATION.cff`` is the source for the author, the DOI, the licence, the
repository, the URL and the keywords; ``pyproject.toml`` for the version, the
description and the supported Python. A field that drifts from its source fails
here, so the record never says something the citation or the package does not.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent


def _codemeta() -> dict[str, Any]:
    record: dict[str, Any] = json.loads((ROOT / "codemeta.json").read_text(encoding="utf-8"))
    return record


def _citation_field(name: str) -> str:
    text = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    match = re.search(rf'^{name}:\s*"?([^"\n]+?)"?\s*$', text, re.MULTILINE)
    assert match is not None, name
    return match.group(1)


def _citation_keywords() -> list[str]:
    text = (ROOT / "CITATION.cff").read_text(encoding="utf-8")
    block = text.split("\nkeywords:\n", 1)[1]
    keywords: list[str] = []
    for line in block.splitlines():
        if line.startswith("  - "):
            keywords.append(line[4:].strip().strip('"'))
        elif line.strip() and not line.startswith(" "):
            break
    return keywords


def _project() -> dict[str, Any]:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project: dict[str, Any] = data["project"]
    return project


def test_the_record_is_a_codemeta_2_software_record() -> None:
    record = _codemeta()
    assert record["@context"] == "https://doi.org/10.5063/schema/codemeta-2.0"
    assert record["@type"] == "SoftwareSourceCode"
    assert record["name"] == "SYNAPSE CHANNEL"
    assert _citation_field("title").startswith(record["name"] + ":")


def test_the_record_agrees_with_the_citation() -> None:
    record = _codemeta()
    assert record["identifier"] == "https://doi.org/" + _citation_field("doi")
    assert record["license"] == "https://spdx.org/licenses/" + _citation_field("license")
    assert record["codeRepository"] == _citation_field("repository-code")
    assert record["url"] == _citation_field("url")
    assert record["keywords"] == _citation_keywords()
    (author,) = record["author"]
    assert author["@id"] == _citation_field("    orcid")
    assert (author["givenName"], author["familyName"]) == (
        _citation_field("    given-names"),
        _citation_field("  - family-names"),
    )


def test_the_record_agrees_with_the_package() -> None:
    record = _codemeta()
    project = _project()
    assert record["version"] == project["version"]
    assert record["description"] == project["description"]
    assert record["softwareRequirements"] == ["Python " + project["requires-python"]]
