# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests for the release VEX document
"""Exercise the VEX builder on real SBOM, audit and analysis files."""

from __future__ import annotations

import copy
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tools.build_release_vex import Analysis, VexError, build_vex, main, read_analyses

ROOT = Path(__file__).resolve().parents[1]
SERIAL = "urn:uuid:308e71c1-88e2-5fe5-9635-0f9017b41bc4"
SBOM: dict[str, Any] = {
    "bomFormat": "CycloneDX",
    "specVersion": "1.6",
    "serialNumber": SERIAL,
    "version": 1,
    "metadata": {
        "component": {
            "bom-ref": "root-component",
            "name": "synapse-channel",
            "version": "1.2.3",
            "type": "library",
            "purl": "pkg:pypi/synapse-channel@1.2.3",
        }
    },
    "components": [
        {"bom-ref": "urllib3==1.26.0", "name": "urllib3", "version": "1.26.0"},
        {"bom-ref": "Web_Sockets==17.4", "name": "Web_Sockets", "version": "17.4"},
    ],
}
VULN = {
    "id": "PYSEC-2021-108",
    "aliases": ["GHSA-q2q7-5pp4-w6pg", "CVE-2021-33503"],
    "fix_versions": ["1.26.5"],
    "description": "Catastrophic backtracking in URL authority parsing.",
}
CLEAN = {
    "dependencies": [
        {"name": "urllib3", "version": "1.26.0", "vulns": []},
        {"name": "web-sockets", "version": "17.4", "vulns": []},
    ],
    "fixes": [],
}
AFFECTED = {
    "dependencies": [
        {"name": "urllib3", "version": "1.26.0", "vulns": [VULN]},
        {"name": "web-sockets", "version": "17.4", "vulns": []},
    ],
    "fixes": [],
}
ANALYSIS = {
    "id": "CVE-2021-33503",
    "component": "urllib3",
    "state": "not_affected",
    "justification": "code_not_reachable",
    "detail": "Synapse Channel never parses an untrusted URL authority with urllib3.",
}
MOMENT = datetime(2026, 12, 17, 13, 0, tzinfo=UTC)


def _files(tmp_path: Path, audit: object, analyses: object, sbom: object = SBOM) -> dict[str, Path]:
    """Write the three inputs and return their paths and the output path."""
    paths = {name: tmp_path / f"{name}.json" for name in ("sbom", "audit", "analyses")}
    for name, value in (("sbom", sbom), ("audit", audit), ("analyses", analyses)):
        paths[name].write_text(json.dumps(value), encoding="utf-8")
    paths["output"] = tmp_path / "vex.cdx.json"
    return paths


def _run(paths: dict[str, Path], timestamp: str = "2026-12-17T14:00:00+01:00") -> int:
    """Run the builder's command line."""
    return main(
        [
            "--sbom",
            str(paths["sbom"]),
            "--audit",
            str(paths["audit"]),
            "--analyses",
            str(paths["analyses"]),
            "--timestamp",
            timestamp,
            "--output",
            str(paths["output"]),
        ]
    )


def test_a_clean_release_has_an_empty_vulnerability_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """No reported vulnerability gives a valid VEX with no statement, tied to the SBOM."""
    paths = _files(tmp_path, CLEAN, {"analyses": []})
    assert _run(paths) == 0
    document = json.loads(paths["output"].read_text(encoding="utf-8"))
    assert document["vulnerabilities"] == []
    assert document["metadata"]["timestamp"] == "2026-12-17T13:00:00Z"
    assert document["metadata"]["component"]["purl"] == SBOM["metadata"]["component"]["purl"]
    assert {"name": "synapse-channel:vex:audited-components", "value": "2"} in document["metadata"][
        "properties"
    ]
    assert document["serialNumber"].startswith("urn:uuid:")
    assert document["serialNumber"] != SERIAL
    assert "0 vulnerability statement(s)" in capsys.readouterr().out


def test_a_reviewed_vulnerability_is_stated_with_its_aliases(tmp_path: Path) -> None:
    """An analysis matched by an alias states the vulnerability against its SBOM component."""
    paths = _files(tmp_path, AFFECTED, {"analyses": [ANALYSIS]})
    assert _run(paths) == 0
    (statement,) = json.loads(paths["output"].read_text(encoding="utf-8"))["vulnerabilities"]
    assert statement["id"] == "PYSEC-2021-108"
    assert [reference["id"] for reference in statement["references"]] == [
        "CVE-2021-33503",
        "GHSA-q2q7-5pp4-w6pg",
    ]
    assert statement["affects"] == [
        {"ref": "urn:cdx:308e71c1-88e2-5fe5-9635-0f9017b41bc4/1#urllib3==1.26.0"}
    ]
    assert statement["analysis"] == {
        "state": "not_affected",
        "detail": ANALYSIS["detail"],
        "justification": "code_not_reachable",
    }


def test_a_resolved_analysis_carries_no_justification(tmp_path: Path) -> None:
    resolved = {key: value for key, value in ANALYSIS.items() if key != "justification"}
    resolved["state"] = "resolved"
    paths = _files(tmp_path, AFFECTED, {"analyses": [resolved]})
    assert _run(paths) == 0
    (statement,) = json.loads(paths["output"].read_text(encoding="utf-8"))["vulnerabilities"]
    assert statement["analysis"] == {"state": "resolved", "detail": ANALYSIS["detail"]}


def test_the_command_runs_as_a_script(tmp_path: Path) -> None:
    """The release workflow runs the builder by path."""
    paths = _files(tmp_path, CLEAN, {"analyses": []})
    command = [sys.executable, str(ROOT / "tools" / "build_release_vex.py")]
    for name in ("sbom", "audit", "analyses", "output"):
        command += [f"--{name}", str(paths[name])]
    done = subprocess.run(
        [*command, "--timestamp", "2026-12-17T13:00:00Z"],
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize(
    ("audit", "analyses", "message"),
    [
        (AFFECTED, {"analyses": []}, "PYSEC-2021-108 in urllib3 1.26.0 needs exactly one"),
        (
            AFFECTED,
            {"analyses": [ANALYSIS, dict(ANALYSIS, id="GHSA-q2q7-5pp4-w6pg")]},
            "needs exactly one reviewed analysis",
        ),
        (CLEAN, {"analyses": [ANALYSIS]}, "analyses match no reported vulnerability"),
        (
            AFFECTED,
            {"analyses": [dict(ANALYSIS, component="web-sockets")]},
            "needs exactly one reviewed analysis",
        ),
        (
            {"dependencies": [{"name": "urllib3", "version": "1.26.0", "vulns": []}]},
            {"analyses": []},
            "does not cover exactly the SBOM's components",
        ),
        (
            {
                "dependencies": [
                    *CLEAN["dependencies"],
                    {"name": "extra", "version": "1", "vulns": []},
                ]
            },
            {"analyses": []},
            "does not cover exactly the SBOM's components",
        ),
        ({"fixes": []}, {"analyses": []}, "not a pip-audit JSON report"),
        ({"dependencies": ["x"]}, {"analyses": []}, "not a pip-audit JSON report"),
        (
            {"dependencies": [{"name": "urllib3", "version": "1.26.0", "vulns": [{"x": 1}]}]},
            {"analyses": []},
            "entry for 'urllib3' is malformed",
        ),
    ],
    ids=[
        "unreviewed",
        "two-analyses",
        "stale",
        "other-component",
        "audit-misses-a-component",
        "audit-has-an-extra",
        "no-dependencies",
        "dependency-not-object",
        "vuln-without-id",
    ],
)
def test_a_release_that_cannot_be_described_truthfully_is_refused(
    tmp_path: Path,
    audit: object,
    analyses: object,
    message: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every gap between the audit, the analyses and the SBOM stops the release."""
    paths = _files(tmp_path, audit, analyses)
    assert _run(paths) == 1
    assert message in capsys.readouterr().err
    assert not paths["output"].exists()


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ([], "must be {"),
        ({"analyses": ["x"]}, "has only id, component, state"),
        ({"analyses": [dict(ANALYSIS, extra=1)]}, "has only id, component, state"),
        ({"analyses": [dict(ANALYSIS, detail=" ")]}, "needs a non-empty id"),
        ({"analyses": [dict(ANALYSIS, state="exploitable")]}, "cannot ship in state"),
        ({"analyses": [dict(ANALYSIS, state="in_triage")]}, "cannot ship in state"),
        ({"analyses": [dict(ANALYSIS, justification="because")]}, "takes a CycloneDX"),
        (
            {"analyses": [{k: v for k, v in ANALYSIS.items() if k != "justification"}]},
            "takes a CycloneDX",
        ),
        ({"analyses": [dict(ANALYSIS, state="resolved")]}, "takes a CycloneDX"),
    ],
    ids=[
        "not-a-mapping",
        "entry-not-object",
        "extra-field",
        "empty-detail",
        "exploitable",
        "in-triage",
        "unknown-justification",
        "not-affected-without-justification",
        "resolved-with-justification",
    ],
)
def test_a_malformed_or_unshippable_analysis_is_refused(document: object, message: str) -> None:
    with pytest.raises(VexError, match=message.replace("{", r"\{")):
        read_analyses(document)


def _sbom_variant(path: tuple[Any, ...], value: object) -> dict[str, Any]:
    document = copy.deepcopy(SBOM)
    target: Any = document
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    return document


@pytest.mark.parametrize(
    ("sbom", "message"),
    [
        ([], "not a CycloneDX JSON document"),
        (_sbom_variant(("serialNumber",), "x"), "not a finished release SBOM"),
        (_sbom_variant(("version",), "1"), "not a finished release SBOM"),
        (_sbom_variant(("metadata",), None), "not a finished release SBOM"),
        (_sbom_variant(("metadata", "component", "purl"), None), "not a finished release SBOM"),
        (_sbom_variant(("components",), None), "not a finished release SBOM"),
        (_sbom_variant(("components", 0), "x"), "needs a name, a version and a bom-ref"),
        (_sbom_variant(("components", 1, "bom-ref"), 7), "needs a name, a version and a bom-ref"),
    ],
    ids=[
        "not-an-object",
        "bad-serial",
        "version-not-int",
        "no-metadata",
        "root-without-purl",
        "no-components",
        "component-not-object",
        "component-without-ref",
    ],
)
def test_an_unfinished_sbom_is_refused(sbom: object, message: str) -> None:
    with pytest.raises(VexError, match=message):
        build_vex(sbom, CLEAN, [], MOMENT)


@pytest.mark.parametrize(
    ("timestamp", "message"),
    [("2026-12-17T13:00:00", "has no time zone"), ("yesterday", "Invalid isoformat")],
    ids=["naive", "not-iso"],
)
def test_a_timestamp_without_a_zone_is_refused(
    tmp_path: Path, timestamp: str, message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    paths = _files(tmp_path, CLEAN, {"analyses": []})
    assert _run(paths, timestamp) == 1
    assert message in capsys.readouterr().err


def test_an_unreadable_input_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    paths = _files(tmp_path, CLEAN, {"analyses": []})
    paths["audit"].write_text("{not json", encoding="utf-8")
    assert _run(paths) == 1
    assert "cannot read" in capsys.readouterr().err


def test_the_committed_analyses_are_well_formed() -> None:
    """The reviewed analyses the repository ships with parse, and every one is shippable."""
    document = json.loads((ROOT / ".github" / "vex-analyses.json").read_text(encoding="utf-8"))
    assert all(isinstance(item, Analysis) for item in read_analyses(document))
