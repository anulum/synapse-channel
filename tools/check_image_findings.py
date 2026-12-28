# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — list the serious findings of the container image that nobody has assessed
"""List the serious findings of an image scan that nobody has assessed.

The scan that fails the container job reports only vulnerabilities with a repair. A serious one
without a repair stays silent there, although somebody has to look at it and say whether it
concerns the program. This check reads complete reports of grype, written as JSON with the
image's OpenVEX document applied::

    python tools/check_image_findings.py --vex .github/container-vex.openvex.json \\
        --summary summary.md image.json libraries.json

A finding of high or critical severity is assessed when the document names it for that package:
grype then sets aside what is ``not_affected`` or ``fixed``, and this check lists what is
``affected`` apart. A statement that names other packages alone leaves the finding open, whatever
its status is. Each finding left open is a warning, and a critical one ends with 1. With
``--strict``, as before a release, every one of them does. A report that cannot be read, or that
another program wrote, ends with 2: it proves nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SERIOUS = ("Critical", "High")


class ReportError(ValueError):
    """A report or the OpenVEX document cannot be used."""


@dataclass(frozen=True)
class Statement:
    """What the OpenVEX document says of one vulnerability in the packages that it names."""

    name: str
    status: str
    products: tuple[str, ...]

    def concerns(self, match: Mapping[str, Any]) -> bool:
        """Return whether ``match`` is this vulnerability in one of these packages.

        A product names a package by its address: with every detail, with the version alone, or
        without a version and then in each one.
        """
        address = str((match.get("artifact") or {}).get("purl"))
        written = {address, address.partition("?")[0], address.partition("@")[0]}
        return match["vulnerability"]["id"] == self.name and not written.isdisjoint(self.products)


@dataclass(frozen=True)
class Finding:
    """One serious vulnerability and the packages of the image that it was found in."""

    name: str
    severity: str
    packages: tuple[str, ...]


def _load(path: Path) -> dict[str, Any]:
    """Return the JSON object in ``path``."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ReportError(f"{path.name}: cannot be read: {exc}") from exc
    if not isinstance(document, dict):
        raise ReportError(f"{path.name}: is no JSON object")
    return document


def read_report(path: Path) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """Return the open matches of one grype report and all that it found.

    Parameters
    ----------
    path : Path
        Report written with ``--output json``.

    Returns
    -------
    tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]
        The matches that no statement set aside, and every match in the report, also those that
        were set aside.

    Raises
    ------
    ReportError
        When the file is no report of grype.
    """
    document = _load(path)
    descriptor = document.get("descriptor")
    matches = document.get("matches")
    if not isinstance(descriptor, dict) or descriptor.get("name") != "grype":
        raise ReportError(f"{path.name}: is no report of grype")
    if not isinstance(matches, list):
        raise ReportError(f"{path.name}: has no list of matches")
    found = [*matches, *(document.get("ignoredMatches") or [])]
    if not all(
        isinstance(match, dict)
        and isinstance(match.get("vulnerability"), dict)
        and "id" in match["vulnerability"]
        for match in found
    ):
        raise ReportError(f"{path.name}: has a match without a vulnerability")
    return matches, found


def serious_findings(matches: Iterable[Mapping[str, Any]]) -> list[Finding]:
    """Return the high and critical vulnerabilities among ``matches``, critical ones first."""
    packages: dict[tuple[str, str], set[str]] = {}
    for match in matches:
        vulnerability = match["vulnerability"]
        severity = str(vulnerability.get("severity"))
        if severity in SERIOUS:
            artifact = match.get("artifact") or {}
            packages.setdefault((severity, str(vulnerability["id"])), set()).add(
                f"{artifact.get('name')} {artifact.get('version')}"
            )
    return [
        Finding(name, severity, tuple(sorted(found)))
        for (severity, name), found in sorted(packages.items())
    ]


def read_statements(path: Path) -> list[Statement]:
    """Return the statements of the OpenVEX document in ``path``."""
    statements = _load(path).get("statements")
    if not isinstance(statements, list) or not statements:
        raise ReportError(f"{path.name}: has no statements")
    try:
        return [
            Statement(
                str(entry["vulnerability"]["name"]),
                str(entry["status"]),
                tuple(str(product["@id"]) for product in entry["products"]),
            )
            for entry in statements
        ]
    except (KeyError, TypeError) as exc:
        raise ReportError(
            f"{path.name}: has a statement without a name, a status or a package"
        ) from exc


def _judged(
    matches: Iterable[Mapping[str, Any]], statements: Sequence[Statement]
) -> tuple[list[Finding], list[Finding]]:
    """Return the serious findings that a statement calls ``affected``, and all the others."""
    affected = [statement for statement in statements if statement.status == "affected"]
    known: list[Mapping[str, Any]] = []
    unknown: list[Mapping[str, Any]] = []
    for match in matches:
        concerned = any(statement.concerns(match) for statement in affected)
        (known if concerned else unknown).append(match)
    return serious_findings(known), serious_findings(unknown)


def _section(title: str, lines: Sequence[str]) -> list[str]:
    """Return one Markdown section, or nothing for an empty one."""
    return [f"### {title}", "", *(f"- {line}" for line in lines), ""] if lines else []


def _described(findings: Iterable[Finding]) -> list[str]:
    return [f"{entry.name} ({entry.severity}): {', '.join(entry.packages)}" for entry in findings]


def main(argv: Sequence[str] | None = None) -> int:
    """List the serious findings that nobody has assessed and return the exit code."""
    parser = argparse.ArgumentParser(description="List image findings that nobody has assessed.")
    parser.add_argument("reports", nargs="+", type=Path, help="grype reports in JSON")
    parser.add_argument("--vex", required=True, type=Path, help="the image's OpenVEX document")
    parser.add_argument("--summary", type=Path, help="Markdown file to append the lists to")
    parser.add_argument("--strict", action="store_true", help="fail on a high finding as well")
    arguments = parser.parse_args(argv)
    try:
        statements = read_statements(arguments.vex)
        read = [read_report(path) for path in arguments.reports]
    except ReportError as exc:
        print(f"image findings: {exc}", file=sys.stderr)
        return 2
    known, unknown = _judged((match for matches, _found in read for match in matches), statements)
    found = [match for _matches, found in read for match in found]
    unused = sorted(
        statement.name for statement in statements if not any(map(statement.concerns, found))
    )
    lines = [
        *_section("Serious findings that nobody has assessed", _described(unknown)),
        *_section("Serious findings that concern the image", _described(known)),
        *_section("Statements about a vulnerability that the scan no longer finds", unused),
    ]
    if arguments.summary is not None:
        with arguments.summary.open("a", encoding="utf-8") as summary:
            summary.write("\n".join(lines))
    for line in _described(unknown):
        print(f"::warning title=Image finding without an assessment::{line}")
    print(
        f"image findings: {len(unknown)} not assessed, {len(known)} known to concern the image, "
        f"{len(unused)} statement(s) without a finding"
    )
    failing = SERIOUS if arguments.strict else SERIOUS[:1]
    return 1 if any(entry.severity in failing for entry in unknown) else 0


if __name__ == "__main__":
    sys.exit(main())
