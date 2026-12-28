# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests for the release's security advisories (CSAF 2.0)
"""Build advisories from registers on disk and check them against the published schemas."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from tools.build_release_csaf import (
    IMPACTS,
    SSVC_TABLE,
    CsafError,
    Schemas,
    Ssvc,
    csaf_filename,
    cvss3_score,
    main,
    read_register,
    severity,
    ssvc_decision,
)

ROOT = Path(__file__).resolve().parents[1]
SCHEMAS = ROOT / "vendor" / "csaf-2.0"
REGISTER = ROOT / ".github" / "security-advisories.json"
DOCUMENT = "synapse-channel-ghsa-2345-6789-cfgh.json"
V4 = "CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:N/VA:N/SC:N/SI:N/SA:N"
# The digests of the files as OASIS and FIRST publish them.
PUBLISHED = {
    "csaf_json_schema.json": "29c114b35b0a30831f1674f2ab8b3ed9b2890cfeaa63b924ac6ed9d70ef44262",
    "cvss-v3.0.json": "b2b587e5dfa6d9a4be89e25cb593df04f14e7ffbe8fe5b167ceee17b6097d919",
    "cvss-v3.1.json": "77ff3df106e4588e2bb5c9cf0237f962c62d35c5002443c4bf7cc7ca16ee171f",
    "cvss-v4.0.json": "04040e0917f5b9162e529ca9cac8d69e42ec80b0cd2e2cdcbc004fe391f8c92c",
}


def _advisory(**changes: object) -> dict[str, object]:
    """Return an entry of the register, invented for these tests."""
    return {
        "id": "GHSA-2345-6789-cfgh",
        "cve": None,
        "title": "An invented fault for the tests",
        "description": "A reader without a token could read a private message.",
        "cwe": {"id": "CWE-862", "name": "Missing Authorization"},
        "introduced": "0.90.0",
        "fixed": "0.99.82",
        "cvss_v3": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N",
        "cvss_v4": {"vector": V4, "score": 8.7},
        "cvss_v4_threat": None,
        "ssvc": {
            "exploitation": "none",
            "automatable": "yes",
            "technical_impact": "partial",
            "mission_wellbeing": "medium",
        },
        "workaround": None,
        "acknowledgments": [],
    } | changes


def _exploited(**changes: object) -> dict[str, object]:
    """Return an entry with active exploitation, a CVE, a workaround and a reporter."""
    ssvc = {
        "exploitation": "active",
        "automatable": "yes",
        "technical_impact": "total",
        "mission_wellbeing": "high",
    }
    entry: dict[str, object] = {
        "cve": "CVE-2026-12345",
        "cvss_v4_threat": {"vector": f"{V4}/E:A", "score": 8.7},
        "ssvc": ssvc,
        "workaround": "Bind the hub to the loopback address.",
        "acknowledgments": ["A. Reporter"],
    }
    return _advisory(**(entry | changes))


def _arguments(folder: Path, *advisories: object, **options: str) -> list[str]:
    """Write a register into ``folder`` and return the command line for release 0.99.82."""
    register = folder / "register.json"
    register.write_text(json.dumps({"advisories": advisories}), encoding="utf-8")
    values = {
        "version": "0.99.82",
        "register": str(register),
        "schemas": str(SCHEMAS),
        "package": "synapse-channel",
        "repository": "anulum/synapse-channel",
        "timestamp": "2026-12-30T11:00:00+01:00",
        "output": str(folder),
    } | options
    return [item for name, value in values.items() for item in (f"--{name}", value)]


def _document(folder: Path) -> dict[str, Any]:
    """Return the decoded advisory that the tool wrote into ``folder``."""
    document: dict[str, Any] = json.loads((folder / DOCUMENT).read_text(encoding="utf-8"))
    return document


@pytest.mark.parametrize("name", sorted(PUBLISHED))
def test_the_schemas_are_the_published_files(name: str) -> None:
    """Every schema is byte for byte the file of its publisher."""
    assert hashlib.sha256((SCHEMAS / name).read_bytes()).hexdigest() == PUBLISHED[name]
    assert {path.name for path in SCHEMAS.glob("*.json")} == set(PUBLISHED)


def test_the_committed_register_is_valid() -> None:
    """The register of the repository passes every check that a release makes."""
    assert isinstance(read_register(REGISTER, Schemas(SCHEMAS)), list)


def test_the_fixing_release_writes_a_valid_document(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The document names its versions, its scores, its decision and its own address."""
    assert main(_arguments(tmp_path, _advisory())) == 0
    assert "0.99.82: 1 advisory document(s) written" in capsys.readouterr().out
    written = _document(tmp_path)
    document = written["document"]
    assert document["category"] == "csaf_security_advisory"
    assert document["tracking"]["id"] == "SYNAPSE-CHANNEL-GHSA-2345-6789-cfgh"
    assert document["tracking"]["initial_release_date"] == "2026-12-30T10:00:00Z"
    assert document["references"][0]["url"] == (
        f"https://github.com/anulum/synapse-channel/releases/download/v0.99.82/{DOCUMENT}"
    )
    affected, fixed = written["product_tree"]["branches"][0]["branches"][0]["branches"]
    assert affected["name"] == "vers:pypi/>=0.90.0|<0.99.82"
    assert fixed["product"]["product_identification_helper"] == {
        "purl": "pkg:pypi/synapse-channel@0.99.82"
    }
    (entry,) = written["vulnerabilities"]
    assert entry["scores"][0]["cvss_v3"]["baseScore"] == 7.5
    assert entry["scores"][0]["cvss_v3"]["baseSeverity"] == "HIGH"
    assert entry["notes"][1]["text"] == f"CVSS-B 8.7 (HIGH): {V4}"
    assert entry["notes"][2]["text"].startswith("Track (exploitation: none; automatable: yes;")
    assert [remedy["category"] for remedy in entry["remediations"]] == ["vendor_fix"]
    assert not {"cve", "acknowledgments"} & set(entry)


def test_an_exploited_fault_states_its_threat_its_way_around_and_its_reporter(
    tmp_path: Path,
) -> None:
    """The fields that an entry may leave out reach the document when they are given."""
    assert main(_arguments(tmp_path, _exploited())) == 0
    (entry,) = _document(tmp_path)["vulnerabilities"]
    assert entry["cve"] == "CVE-2026-12345"
    assert entry["notes"][1]["text"].splitlines()[1] == f"CVSS-BT 8.7 (HIGH): {V4}/E:A"
    assert entry["notes"][2]["text"].startswith("Act (exploitation: active;")
    assert entry["remediations"][1]["details"] == "Bind the hub to the loopback address."
    assert entry["acknowledgments"] == [{"names": ["A. Reporter"]}]


def test_another_release_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """An advisory belongs to the release that fixes it, not to every later one."""
    assert main(_arguments(tmp_path, _advisory(), version="0.99.83")) == 0
    assert "0.99.83: 0 advisory document(s) written" in capsys.readouterr().out
    assert [path.name for path in tmp_path.iterdir()] == ["register.json"]


@pytest.mark.parametrize(
    ("entry", "message"),
    [
        (_advisory(cve="CVE-26-1"), r"\$\.advisories\[0\]\.cve"),
        (_advisory(cvss_v3="CVSS:3.1/AV:N"), r"\$\.advisories\[0\]\.cvss_v3"),
        (_advisory(severity="low"), "Additional properties are not allowed"),
        (_advisory(title=" "), r"\$\.advisories\[0\]\.title"),
        (_advisory(introduced="0.99.82"), "introduced in or after the release that fixes it"),
        (_advisory(introduced="0.100.0"), "introduced in or after the release that fixes it"),
        (_exploited(cvss_v4_threat=None), "needs the threat-adjusted score"),
        (
            _advisory(cvss_v4_threat={"vector": f"{V4}/E:A", "score": 8.7}),
            "needs the threat-adjusted score",
        ),
        (
            _exploited(cvss_v4_threat={"vector": "CVSS:4.0/E:A", "score": 8.7}),
            "does not extend the base",
        ),
        (
            _advisory(cvss_v4={"vector": f"{V4}/XX:Y", "score": 8.7}),
            r"CVSS v4\.0: \$\.vectorString",
        ),
        (_advisory(cvss_v4={"vector": V4, "score": 10.5}), r"cvss_v4\.score: 10\.5 is greater"),
        (_advisory(cvss_v4={"vector": V4, "score": 8.75}), "a CVSS score has one decimal place"),
    ],
)
def test_a_wrong_entry_is_refused(tmp_path: Path, entry: dict[str, object], message: str) -> None:
    """Each fault is named with its place, and nothing is accepted in part."""
    register = tmp_path / "register.json"
    register.write_text(json.dumps({"advisories": [entry]}), encoding="utf-8")
    with pytest.raises(CsafError, match=message):
        read_register(register, Schemas(SCHEMAS))


def test_every_score_with_one_decimal_place_is_accepted(tmp_path: Path) -> None:
    """The step of 0.1 in the published schema refuses no score that the calculator gives."""
    register = tmp_path / "register.json"
    schemas = Schemas(SCHEMAS)
    for tenths in range(101):
        entry = _advisory(cvss_v4={"vector": V4, "score": tenths / 10})
        register.write_text(json.dumps({"advisories": [entry]}), encoding="utf-8")
        assert read_register(register, schemas) == [entry]


@pytest.mark.parametrize(
    ("advisories", "options", "message"),
    [
        ([_advisory(), _advisory()], {}, "an advisory occurs twice"),
        ([_advisory()], {"version": "v0.99.82"}, "version 'v0.99.82' is not X.Y.Z"),
        ([_advisory()], {"timestamp": "2026-12-30T11:00:00"}, "has no time zone"),
        ([_advisory()], {"timestamp": "yesterday"}, "yesterday"),
        ([_advisory()], {"schemas": "no-such-folder"}, "no-such-folder"),
        # The published schema knows six digits at most; the register leaves that to it.
        (
            [_advisory(cwe={"id": "CWE-1234567", "name": "Unknown"})],
            {},
            r"GHSA-2345-6789-cfgh: CSAF 2.0: $.vulnerabilities[0].cwe.id",
        ),
        # An entry of another release stops this one too: the register is one record.
        (
            [_advisory(), _advisory(id="GHSA-cfgh-6789-2345", fixed="0.89.0")],
            {},
            "introduced in or after",
        ),
    ],
)
def test_a_refused_release_writes_nothing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    advisories: list[object],
    options: dict[str, str],
    message: str,
) -> None:
    """The tool ends with status 1 and leaves no document behind."""
    assert main(_arguments(tmp_path, *advisories, **options)) == 1
    assert message in capsys.readouterr().err
    assert not (tmp_path / DOCUMENT).exists()


@pytest.mark.parametrize(
    ("vector", "score"),
    [
        ("AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", 9.8),
        ("AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H", 10.0),
        ("AV:N/AC:L/PR:L/UI:N/S:C/C:L/I:L/A:N", 6.4),
        ("AV:N/AC:H/PR:N/UI:R/S:U/C:L/I:N/A:N", 3.1),
        ("AV:P/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", 6.8),
        ("AV:L/AC:L/PR:H/UI:N/S:C/C:H/I:H/A:H", 8.2),
        ("AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:N", 0.0),
        ("AV:N/AC:L/PR:N/UI:N/S:C/C:N/I:N/A:N", 0.0),
    ],
)
def test_the_base_score_follows_the_specification(vector: str, score: float) -> None:
    """Both scopes, the rounding, the upper limit and a fault without an impact."""
    assert cvss3_score(f"CVSS:3.1/{vector}") == score


def test_a_vector_with_a_missing_metric_has_no_score() -> None:
    """An incomplete vector is an error, not a low score."""
    with pytest.raises(CsafError, match=r"is not a CVSS v3\.1 base vector"):
        cvss3_score("CVSS:3.1/AV:N/AC:L")


def test_the_severity_changes_exactly_at_its_limits() -> None:
    """The names of both CVSS versions, on each side of every limit."""
    scores = (0.0, 0.1, 3.9, 4.0, 6.9, 7.0, 8.9, 9.0, 10.0)
    names = ["NONE", "LOW", "LOW", "MEDIUM", "MEDIUM", "HIGH", "HIGH", "CRITICAL", "CRITICAL"]
    assert [severity(score) for score in scores] == names


def test_a_worse_decision_point_never_lowers_the_decision() -> None:
    """The table has every combination, and each step of one point keeps or raises it."""
    order = ("Track", "Track*", "Attend", "Act")
    scales = (("none", "public poc", "active"), ("no", "yes"), ("partial", "total"), IMPACTS)

    def rank(case: tuple[str, ...]) -> int:
        exploitation, automatable, technical, mission = case
        points: Ssvc = {
            "exploitation": exploitation,
            "automatable": automatable,
            "technical_impact": technical,
            "mission_wellbeing": mission,
        }
        return order.index(ssvc_decision(points))

    assert len(SSVC_TABLE) == 12
    for case in ((*row, mission) for row in SSVC_TABLE for mission in IMPACTS):
        for place, scale in enumerate(scales):
            for worse in scale[scale.index(case[place]) + 1 :]:
                assert rank(case) <= rank((*case[:place], worse, *case[place + 1 :]))


@pytest.mark.parametrize(
    ("identifier", "name"),
    [
        ("cisco-sa-20190513-secureboot", "cisco-sa-20190513-secureboot.json"),
        ("Example Company - 2019-YH3234", "example_company_-_2019-yh3234.json"),
        ("Notice 2019:0024", "notice_2019_0024.json"),
        ("2022_#01-A", "2022_01-a.json"),
    ],
)
def test_the_file_name_follows_the_standard(identifier: str, name: str) -> None:
    """Examples of section 5.1 of CSAF 2.0, and one of our own with a colon."""
    assert csaf_filename(identifier) == name


def test_the_command_runs_as_a_script(tmp_path: Path) -> None:
    """The release build calls the file itself, from the root of the repository."""
    command = [sys.executable, str(ROOT / "tools" / "build_release_csaf.py")]
    completed = subprocess.run(
        [*command, *_arguments(tmp_path, _advisory())],
        capture_output=True,
        text=True,
        check=False,
        cwd=ROOT,
    )
    assert (completed.returncode, completed.stderr) == (0, "")
    assert (tmp_path / DOCUMENT).is_file()
