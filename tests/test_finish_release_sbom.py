# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests for the release SBOM finisher
"""Exercise the release SBOM finisher on real files, and the runtime lock it describes."""

from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from tools.finish_release_sbom import (
    SbomError,
    finish,
    main,
    normalised,
    project_identity,
    serial_number,
)

ROOT = Path(__file__).resolve().parents[1]
LOCKS = ROOT / ".github" / "requirements"
PYPROJECT = '[project]\nname = "synapse-channel"\nversion = "1.2.3"\n'
SBOM: dict[str, Any] = {
    "bomFormat": "CycloneDX",
    "specVersion": "1.6",
    "metadata": {
        "component": {
            "bom-ref": "root-component",
            "name": "synapse-channel",
            "type": "library",
            "version": "1.2.3",
        }
    },
    "components": [
        {
            "name": "Typing_Extensions",
            "version": "4.16.0",
            "purl": "pkg:pypi/typing-extensions@4.16.0",
        },
        {"name": "websockets", "version": "17.4", "purl": "pkg:pypi/websockets@17.4"},
    ],
}


def _write(tmp_path: Path, sbom: object, pyproject: str = PYPROJECT) -> tuple[Path, Path]:
    """Write an SBOM and a project file, and return their paths."""
    (tmp_path / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    path = tmp_path / "sbom.cdx.json"
    path.write_text(json.dumps(sbom), encoding="utf-8")
    return path, tmp_path / "pyproject.toml"


def _run(path: Path, project: Path, repository: str = "anulum/synapse-channel") -> int:
    """Run the finisher's command line on the files."""
    return main([str(path), "--repository", repository, "--pyproject", str(project)])


def _pins(name: str) -> dict[str, str]:
    """Return a committed lock's pins by lower-case name."""
    text = (LOCKS / name).read_text(encoding="utf-8")
    return {m[1].lower(): m[2] for m in re.finditer(r"^([A-Za-z0-9._-]+)==(\S+)", text, re.M)}


def test_the_runtime_lock_resolves_like_the_development_lock() -> None:
    """The release SBOM's environment installs the versions the test suite runs with."""
    runtime, tested = _pins("requirements-base-runtime.txt"), _pins("requirements-dev.txt")
    assert runtime
    assert {name: tested.get(name) for name in runtime} == runtime


def test_the_root_gets_the_release_package_url(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The root names the PyPI release; every component keeps its own package URL."""
    path, project = _write(tmp_path, SBOM)
    assert _run(path, project, "Anulum/Synapse-Channel") == 0
    document = json.loads(path.read_text(encoding="utf-8"))
    root = document["metadata"]["component"]
    assert root["purl"] == "pkg:pypi/synapse-channel@1.2.3"
    assert root["externalReferences"] == [
        {"type": "vcs", "url": "https://github.com/Anulum/Synapse-Channel"}
    ]
    assert document["components"] == SBOM["components"]
    assert document["serialNumber"] == serial_number(root["purl"])
    assert re.fullmatch(r"urn:uuid:[0-9a-f-]{36}", document["serialNumber"])
    assert "synapse-channel 1.2.3: 2 component(s) identified" in capsys.readouterr().out


def test_the_command_runs_as_a_script(tmp_path: Path) -> None:
    """The tool is invoked by path in the release workflow."""
    path, project = _write(tmp_path, SBOM)
    done = subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools" / "finish_release_sbom.py"),
            str(path),
            "--repository",
            "anulum/synapse-channel",
            "--pyproject",
            str(project),
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr


def _variant(path: tuple[Any, ...], value: object) -> dict[str, Any]:
    """Return a copy of the SBOM with one member replaced."""
    document = copy.deepcopy(SBOM)
    target: Any = document
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return document


@pytest.mark.parametrize(
    ("document", "message"),
    [
        (_variant(("metadata",), "none"), "root component is not"),
        (_variant(("metadata", "component", "name"), "other"), "root component is not"),
        (_variant(("metadata", "component", "version"), "1.2.4"), "root component is not"),
        (_variant(("components",), []), "lists no component"),
        (_variant(("components",), ["x"]), "a component is not an object"),
        (
            _variant(("components", 1, "purl"), "pkg:pypi/websockets@17.5"),
            "'websockets' lacks the package URL pkg:pypi/websockets@17.4",
        ),
        (
            _variant(("components", 0, "purl"), None),
            "'Typing_Extensions' lacks the package URL",
        ),
    ],
    ids=[
        "no-metadata",
        "other-root",
        "other-version",
        "no-components",
        "component-not-object",
        "wrong-purl",
        "missing-purl",
    ],
)
def test_an_sbom_that_does_not_describe_the_release_is_refused(
    tmp_path: Path, document: dict[str, Any], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A wrong root or an unidentified component refuses, and the file is left as it was."""
    path, project = _write(tmp_path, document)
    before = path.read_bytes()
    assert _run(path, project) == 1
    assert message in capsys.readouterr().err
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("repository", "pyproject", "sbom_text", "message"),
    [
        ("anulum", PYPROJECT, None, "is not owner/name"),
        (
            "anulum/synapse-channel",
            "[project]\nname = 1\n",
            None,
            "no static [project] name and version",
        ),
        ("anulum/synapse-channel", "[tool.x]\n", None, "no static [project] name and version"),
        ("anulum/synapse-channel", "not = [toml\n", None, "cannot read"),
        ("anulum/synapse-channel", PYPROJECT, "[1, 2]", "is not a CycloneDX JSON document"),
        ("anulum/synapse-channel", PYPROJECT, "{not json", "Expecting property name"),
    ],
    ids=["bad-repository", "name-not-text", "no-project", "not-toml", "not-an-object", "not-json"],
)
def test_unreadable_inputs_are_refused(
    tmp_path: Path,
    repository: str,
    pyproject: str,
    sbom_text: str | None,
    message: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every input the finisher cannot rely on refuses with status 1."""
    path, project = _write(tmp_path, SBOM, pyproject)
    if sbom_text is not None:
        path.write_text(sbom_text, encoding="utf-8")
    assert _run(path, project, repository) == 1
    assert message in capsys.readouterr().err


def test_a_missing_sbom_is_refused(tmp_path: Path) -> None:
    _, project = _write(tmp_path, SBOM)
    assert _run(tmp_path / "absent.json", project) == 1


def test_names_are_normalised_as_package_urls_name_them() -> None:
    assert normalised("Synapse__Channel..Core") == "synapse-channel-core"


def test_the_project_identity_is_read_from_pyproject(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    assert project_identity(tmp_path / "pyproject.toml") == ("synapse-channel", "1.2.3")
    with pytest.raises(SbomError, match="cannot read"):
        project_identity(tmp_path / "absent.toml")


def test_finish_changes_only_the_root(tmp_path: Path) -> None:
    document = copy.deepcopy(SBOM)
    finished = finish(document, "synapse-channel", "1.2.3", "anulum/synapse-channel")
    kept = {"metadata", "serialNumber"}
    assert {key: value for key, value in finished.items() if key not in kept} == {
        key: value for key, value in SBOM.items() if key not in kept
    }
