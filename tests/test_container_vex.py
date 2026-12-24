# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the container image's OpenVEX document stays well formed and true
"""Keep the container image's OpenVEX assessments well formed and true.

``.github/container-vex.openvex.json`` tells grype which CPython findings in the image
do not affect it. A ``not_affected`` statement with the justification
``vulnerable_code_not_in_execute_path`` is only true while nothing the image runs
imports the vulnerable module, so these tests read the real source of
``synapse_channel`` and of every runtime dependency the image installs, and fail the
moment one of them starts to import a module a statement names.
"""

from __future__ import annotations

import ast
import importlib.metadata
import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
VEX = ROOT / ".github" / "container-vex.openvex.json"
CONTAINER_LOCK = ROOT / ".github" / "requirements" / "requirements-container.txt"
JUSTIFICATIONS = {
    "component_not_present",
    "vulnerable_code_not_present",
    "vulnerable_code_not_in_execute_path",
    "vulnerable_code_cannot_be_controlled_by_adversary",
    "inline_mitigations_already_exist",
}

# What each not_affected statement claims nothing in the image uses: modules that must
# not be imported, and attribute names that must not be referenced.
UNUSED: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "CVE-2026-107784": (frozenset({"tarfile"}), frozenset()),
    "CVE-2026-115559": (frozenset({"imaplib"}), frozenset()),
    "CVE-2026-115791": (frozenset({"tarfile", "zipfile"}), frozenset()),
    "CVE-2026-16052": (frozenset({"http.cookies"}), frozenset()),
    "CVE-2026-19552": (frozenset(), frozenset({"get_server_certificate"})),
}


def _document() -> dict[str, Any]:
    document = json.loads(VEX.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def _runtime_distributions() -> list[str]:
    """Return the distribution names the container's runtime lock installs."""
    names = re.findall(r"^([A-Za-z0-9_.-]+)==", CONTAINER_LOCK.read_text(encoding="utf-8"), re.M)
    assert names, "the container runtime lock lists no pinned distribution"
    return names


def _python_sources() -> Iterator[Path]:
    """Yield the image's Python sources: synapse_channel and its runtime dependencies."""
    yield from (ROOT / "src" / "synapse_channel").rglob("*.py")
    for name in _runtime_distributions():
        try:
            distribution = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:
            # The image is Linux; the dev lock installs some of its closure (sqlcipher3)
            # only there, and the Linux lanes check the whole closure.
            assert sys.platform != "linux", f"{name} is in the image but not installed here"
            continue
        for entry in distribution.files or ():
            if entry.suffix == ".py":
                yield Path(str(distribution.locate_file(entry)))


def _references(source: Path) -> tuple[set[str], set[str]]:
    """Return the modules a file imports and the attribute and names it references."""
    tree = ast.parse(source.read_text(encoding="utf-8", errors="replace"), filename=str(source))
    modules: set[str] = set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.Name):
            names.add(node.id)
    return modules, names


def test_the_document_is_well_formed_openvex() -> None:
    """Every statement names one CVE, the image's CPython and a valid status."""
    document = _document()
    assert document["@context"] == "https://openvex.dev/ns/v0.2.0"
    assert document["@id"].endswith("/.github/container-vex.openvex.json")
    assert isinstance(document["version"], int) and document["version"] >= 1
    for statement in document["statements"]:
        assert re.fullmatch(r"CVE-\d{4}-\d{4,}", statement["vulnerability"]["name"])
        assert [product["@id"] for product in statement["products"]] == [
            "pkg:generic/python@3.15.3"
        ]
        if statement["status"] == "not_affected":
            assert statement["justification"] in JUSTIFICATIONS
            assert statement["impact_statement"].strip()
        elif statement["status"] == "fixed":
            assert statement["status_notes"].startswith("CPython 3.15.3 ")
            assert "justification" not in statement
        else:
            assert statement["status"] == "affected"
            assert statement["action_statement"].strip()
            assert "justification" not in statement
    names = [statement["vulnerability"]["name"] for statement in document["statements"]]
    assert len(names) == len(set(names))


def test_every_not_affected_statement_names_what_nothing_uses() -> None:
    """The guarded list and the document's not_affected statements are the same set."""
    not_affected = {
        statement["vulnerability"]["name"]
        for statement in _document()["statements"]
        if statement["status"] == "not_affected"
    }
    assert not_affected == set(UNUSED)


def test_nothing_the_image_runs_uses_a_module_marked_not_affected() -> None:
    """synapse_channel and its runtime dependencies import none of the named modules."""
    found: list[str] = []
    sources = list(_python_sources())
    assert any("websockets" in str(path) for path in sources)
    for source in sources:
        modules, names = _references(source)
        for cve, (unused_modules, unused_names) in UNUSED.items():
            for module in unused_modules:
                if any(name == module or name.startswith(module + ".") for name in modules):
                    found.append(f"{cve}: {source} imports {module}")
            for name in unused_names & names:
                found.append(f"{cve}: {source} references {name}")
    assert found == []


def test_the_reference_check_sees_an_import_and_an_attribute(tmp_path: Path) -> None:
    """The scanner reports a planted import and attribute use, so a clean result means clean."""
    planted = tmp_path / "planted.py"
    planted.write_text(
        "import tarfile\nfrom http import cookies\nimport ssl\n"
        "ssl.get_server_certificate(('h', 1))\n",
        encoding="utf-8",
    )
    modules, names = _references(planted)
    assert {"tarfile", "http", "http.cookies", "ssl"} <= modules
    assert "get_server_certificate" in names
