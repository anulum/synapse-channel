# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests of the check for image findings that nobody has assessed
"""The check reads reports in the shape of grype 0.124.0 and judges each serious finding."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from tools.check_image_findings import main

PERL = "pkg:deb/debian/perl-base"


def _match(name: str, severity: str, package: str = "perl-base") -> dict[str, Any]:
    address = f"pkg:deb/debian/{package}@5.40.1-6?arch=amd64&distro=debian-13"
    return {
        "vulnerability": {"id": name, "severity": severity, "fix": {"state": "not-fixed"}},
        "artifact": {"name": package, "version": "5.40.1-6", "type": "deb", "purl": address},
    }


def _report(
    path: Path, open_ones: Sequence[dict[str, Any]], aside: Sequence[dict[str, Any]] | None = None
) -> str:
    document: dict[str, Any] = {
        "matches": list(open_ones),
        "descriptor": {"name": "grype", "version": "0.124.0"},
    }
    if aside is not None:
        document["ignoredMatches"] = list(aside)
    path.write_text(json.dumps(document), encoding="utf-8")
    return str(path)


def _vex(path: Path, product: str = PERL, **statuses: str) -> str:
    statements = [
        {
            "vulnerability": {"name": name.replace("_", "-")},
            "status": status,
            "products": [{"@id": "pkg:generic/other"}, {"@id": product}],
        }
        for name, status in statuses.items()
    ]
    path.write_text(json.dumps({"statements": statements}), encoding="utf-8")
    return str(path)


def test_a_serious_finding_without_an_assessment_is_a_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A high one warns, names all its packages once, and fails only before a release."""
    report = _report(
        tmp_path / "image.json",
        [
            _match("CVE-2026-2", "High", "mount"),
            _match("CVE-2026-2", "High", "login"),
            _match("CVE-2026-2", "High", "login"),
            _match("CVE-2026-3", "Medium"),
        ],
    )
    vex = _vex(tmp_path / "vex.json", CVE_2026_9="not_affected")
    summary = tmp_path / "summary.md"
    summary.write_text("# before\n", encoding="utf-8")

    assert main([report, "--vex", vex, "--summary", str(summary)]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "::warning title=Image finding without an assessment::"
        "CVE-2026-2 (High): login 5.40.1-6, mount 5.40.1-6",
        "image findings: 1 not assessed, 0 known to concern the image, "
        "1 statement(s) without a finding",
    ]
    assert summary.read_text(encoding="utf-8") == (
        "# before\n"
        "### Serious findings that nobody has assessed\n\n"
        "- CVE-2026-2 (High): login 5.40.1-6, mount 5.40.1-6\n\n"
        "### Statements about a vulnerability that the scan no longer finds\n\n"
        "- CVE-2026-9\n"
    )
    assert main([report, "--vex", vex, "--strict"]) == 1


def test_a_critical_finding_without_an_assessment_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The finding may stand in any of the reports, and critical ones come first."""
    first = _report(tmp_path / "image.json", [_match("CVE-2026-1", "High")])
    second = _report(tmp_path / "libraries.json", [_match("CVE-2026-2", "Critical", "sqlite")])
    vex = _vex(tmp_path / "vex.json", CVE_2026_1="affected")

    assert main([first, second, "--vex", vex]) == 1
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].endswith("::CVE-2026-2 (Critical): sqlite 5.40.1-6")
    assert lines[1].startswith("image findings: 1 not assessed, 1 known to concern the image, 0 ")


def test_an_assessed_finding_passes_and_an_affected_one_stays_listed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """What grype set aside counts as found; what concerns the image is named in the summary."""
    report = _report(
        tmp_path / "image.json",
        [_match("CVE-2026-1", "Critical")],
        aside=[_match("CVE-2026-2", "Critical")],
    )
    vex = _vex(tmp_path / "vex.json", CVE_2026_1="affected", CVE_2026_2="not_affected")
    summary = tmp_path / "summary.md"

    assert main([report, "--vex", vex, "--strict", "--summary", str(summary)]) == 0
    assert capsys.readouterr().out == (
        "image findings: 0 not assessed, 1 known to concern the image, "
        "0 statement(s) without a finding\n"
    )
    assert summary.read_text(encoding="utf-8") == (
        "### Serious findings that concern the image\n\n"
        "- CVE-2026-1 (Critical): perl-base 5.40.1-6\n"
    )


def test_a_statement_about_other_packages_assesses_nothing_here(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The library of a wheel stays open when only the Debian package was assessed."""
    report = _report(
        tmp_path / "libraries.json",
        [_match("CVE-2026-1", "Critical", "sqlite")],
        aside=[_match("CVE-2026-1", "Critical", "libsqlite3-0")],
    )
    vex = _vex(tmp_path / "vex.json", "pkg:deb/debian/libsqlite3-0", CVE_2026_1="not_affected")
    assert main([report, "--vex", vex]) == 1
    assert capsys.readouterr().out.endswith(
        "image findings: 1 not assessed, 0 known to concern the image, "
        "0 statement(s) without a finding\n"
    )


@pytest.mark.parametrize(
    ("product", "code"),
    [
        (PERL, 0),
        (f"{PERL}@5.40.1-6", 0),
        (f"{PERL}@5.40.1-6?arch=amd64&distro=debian-13", 0),
        (f"{PERL}@5.40.1", 1),
        (f"{PERL}@5.40.1-7", 1),
        (f"{PERL}@5.40.1-6?arch=arm64&distro=debian-13", 1),
        ("pkg:deb/debian/perl", 1),
        ("pkg:generic/perl-base", 1),
    ],
)
def test_a_statement_that_affects_one_package_says_nothing_of_another(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], product: str, code: int
) -> None:
    """The same vulnerability in another package or version stays open and fails."""
    report = _report(tmp_path / "image.json", [_match("CVE-2026-1", "Critical")])
    vex = _vex(tmp_path / "vex.json", product, CVE_2026_1="affected")
    assert main([report, "--vex", vex]) == code
    assert capsys.readouterr().out.endswith(
        f"image findings: {code} not assessed, {1 - code} known to concern the image, "
        f"{code} statement(s) without a finding\n"
    )


@pytest.mark.parametrize("status", ["not_affected", "fixed", "under_investigation"])
def test_a_finding_that_the_scan_should_have_set_aside_stays_open(
    tmp_path: Path, status: str
) -> None:
    """Then the scan ran without the document, or nobody has finished the assessment."""
    report = _report(tmp_path / "image.json", [_match("CVE-2026-1", "Critical")])
    assert main([report, "--vex", _vex(tmp_path / "vex.json", CVE_2026_1=status)]) == 1


def test_one_vulnerability_is_listed_for_each_kind_of_package(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A package that nobody assessed is not hidden behind one that is known, or the reverse."""
    nameless = _match("CVE-2026-1", "Critical", "nameless")
    del nameless["artifact"]["purl"]
    report = _report(
        tmp_path / "image.json",
        [_match("CVE-2026-1", "Critical"), _match("CVE-2026-1", "Critical", "openssl"), nameless],
    )
    vex = _vex(tmp_path / "vex.json", CVE_2026_1="affected")
    assert main([report, "--vex", vex]) == 1
    assert capsys.readouterr().out.splitlines() == [
        "::warning title=Image finding without an assessment::"
        "CVE-2026-1 (Critical): nameless 5.40.1-6, openssl 5.40.1-6",
        "image findings: 1 not assessed, 1 known to concern the image, "
        "0 statement(s) without a finding",
    ]


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (None, "cannot be read"),
        (b"{", "cannot be read"),
        (b"\xff", "cannot be read"),
        (b"[]", "is no JSON object"),
        (b'{"matches": []}', "is no report of grype"),
        (b'{"matches": [], "descriptor": {"name": "syft"}}', "is no report of grype"),
        (b'{"descriptor": {"name": "grype"}}', "has no list of matches"),
        (b'{"matches": [{}], "descriptor": {"name": "grype"}}', "a match without a vulnerability"),
        (b'{"matches": [1], "descriptor": {"name": "grype"}}', "a match without a vulnerability"),
        (
            b'{"matches": [{"vulnerability": {}}], "descriptor": {"name": "grype"}}',
            "a match without a vulnerability",
        ),
    ],
)
def test_a_report_that_proves_nothing_ends_with_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: bytes | None, reason: str
) -> None:
    """A missing, broken or foreign report is no clean one."""
    report = tmp_path / "image.json"
    if content is not None:
        report.write_bytes(content)
    assert main([str(report), "--vex", _vex(tmp_path / "vex.json", CVE_2026_1="affected")]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("image findings: image.json: ")
    assert reason in captured.err


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("{}", "has no statements"),
        ('{"statements": []}', "has no statements"),
        ('{"statements": [{"status": "affected"}]}', "a statement without a name, a status or a"),
        (
            '{"statements": [{"status": "affected", "vulnerability": {"name": "CVE-2026-1"}}]}',
            "a statement without a name, a status or a package",
        ),
    ],
)
def test_a_document_without_statements_ends_with_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str, reason: str
) -> None:
    """Without the assessments nothing can be said about a finding."""
    vex = tmp_path / "vex.json"
    vex.write_text(content, encoding="utf-8")
    assert main([_report(tmp_path / "image.json", []), "--vex", str(vex)]) == 2
    assert reason in capsys.readouterr().err
