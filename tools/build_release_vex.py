# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the release's VEX document
"""Write the release's VEX document from its SBOM, a dependency audit and reviewed analyses.

A release carries a VEX document beside its SBOM: a CycloneDX 1.6 VEX
document that says, for every known vulnerability of a shipped component, whether
the release is affected. CycloneDX is used rather than OpenVEX because a VEX
document with no vulnerability is valid there, and that is the usual state of a
release.

The inputs are the finished release SBOM, the pip-audit JSON report of the
runtime lock it describes, and ``.github/vex-analyses.json``, the reviewed
analyses. The document is refused, so the release stops, when:

- the audit does not cover exactly the SBOM's components, by name and version;
- a reported vulnerability of a component has no analysis, or more than one;
- an analysis matches no reported vulnerability, so a stale one cannot linger;
- an analysis's state is not one a release may ship with (``not_affected``,
  ``false_positive``, ``resolved`` or ``resolved_with_pedigree``), or a
  ``not_affected`` analysis lacks a CycloneDX justification, or its detail is
  empty.

Each vulnerability refers to its component in the SBOM by BOM-Link,
``urn:cdx:<serial>/<version>#<bom-ref>``, and names its aliases.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

SHIPPABLE_STATES = frozenset(
    {"not_affected", "false_positive", "resolved", "resolved_with_pedigree"}
)
"""The analysis states a release may ship with."""
JUSTIFICATIONS = frozenset(
    {
        "code_not_present",
        "code_not_reachable",
        "requires_configuration",
        "requires_dependency",
        "requires_environment",
        "protected_by_compiler",
        "protected_at_runtime",
        "protected_at_perimeter",
        "protected_by_mitigating_control",
    }
)
"""The CycloneDX 1.6 justifications of a ``not_affected`` analysis."""
_SERIAL = re.compile(r"urn:uuid:[0-9a-f-]{36}")


class VexError(Exception):
    """An input cannot be read, or the release cannot be described truthfully."""


@dataclass(frozen=True)
class Analysis:
    """One reviewed analysis of a vulnerability in one shipped component.

    Attributes
    ----------
    vulnerability : str
        The advisory identifier, or any of its aliases.
    component : str
        The component's normalised name.
    state : str
        The CycloneDX analysis state.
    justification : str | None
        The CycloneDX justification, required for ``not_affected``.
    detail : str
        Why the state holds for this release.
    """

    vulnerability: str
    component: str
    state: str
    justification: str | None
    detail: str


def _normalised(name: str) -> str:
    """Return a distribution name as package URLs and pip-audit compare it."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _json(path: Path) -> object:
    """Return the decoded JSON at ``path``.

    Parameters
    ----------
    path : Path
        The file to read.

    Returns
    -------
    object
        The decoded document.

    Raises
    ------
    VexError
        When the file cannot be read or is not JSON.
    """
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise VexError(f"cannot read {path}: {error}") from error


def read_analyses(document: object) -> list[Analysis]:
    """Return the reviewed analyses, each checked for a shippable state.

    Parameters
    ----------
    document : object
        The decoded ``.github/vex-analyses.json``.

    Returns
    -------
    list[Analysis]
        The analyses, in file order.

    Raises
    ------
    VexError
        When the document is not ``{"analyses": [...]}`` or an analysis is
        malformed or not shippable.
    """
    entries = document.get("analyses") if isinstance(document, dict) else None
    if not isinstance(entries, list):
        raise VexError('the analyses file must be {"analyses": [...]}')
    analyses: list[Analysis] = []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) - {
            "id",
            "component",
            "state",
            "justification",
            "detail",
        }:
            raise VexError("each analysis has only id, component, state, justification, detail")
        values = [entry.get(key) for key in ("id", "component", "state", "detail")]
        if not all(isinstance(value, str) and value.strip() for value in values):
            raise VexError("an analysis needs a non-empty id, component, state and detail")
        identifier, component, state, detail = (str(value) for value in values)
        justification = entry.get("justification")
        if state not in SHIPPABLE_STATES:
            raise VexError(f"{identifier}: a release cannot ship in state {state!r}")
        if (state == "not_affected") != (justification is not None) or (
            justification is not None and justification not in JUSTIFICATIONS
        ):
            raise VexError(
                f"{identifier}: not_affected, and only it, takes a CycloneDX justification"
            )
        analyses.append(
            Analysis(identifier, _normalised(component), state, justification, detail.strip())
        )
    return analyses


def _components(sbom: object) -> tuple[str, dict[str, object], dict[tuple[str, str], str]]:
    """Return the SBOM's BOM-Link prefix, its root, and each component's reference.

    Parameters
    ----------
    sbom : object
        The decoded release SBOM.

    Returns
    -------
    tuple[str, dict[str, object], dict[tuple[str, str], str]]
        ``urn:cdx:<serial>/<version>``, the root component, and the bom-ref of
        each component by normalised name and version.

    Raises
    ------
    VexError
        When the SBOM has no release serial number, no root with a package URL,
        or a component without a name, version and bom-ref.
    """
    if not isinstance(sbom, dict):
        raise VexError("the SBOM is not a CycloneDX JSON document")
    serial, version = sbom.get("serialNumber"), sbom.get("version")
    metadata = sbom.get("metadata")
    root = metadata.get("component") if isinstance(metadata, dict) else None
    components = sbom.get("components")
    if (
        not isinstance(serial, str)
        or not _SERIAL.fullmatch(serial)
        or type(version) is not int
        or not isinstance(root, dict)
        or not isinstance(root.get("purl"), str)
        or not isinstance(components, list)
    ):
        raise VexError("the SBOM is not a finished release SBOM; run finish_release_sbom.py")
    refs: dict[tuple[str, str], str] = {}
    for component in components:
        fields = [
            component.get(key) if isinstance(component, dict) else None
            for key in ("name", "version", "bom-ref")
        ]
        if not all(isinstance(value, str) for value in fields):
            raise VexError("every SBOM component needs a name, a version and a bom-ref")
        name, release, ref = (str(value) for value in fields)
        refs[(_normalised(name), release)] = ref
    return f"urn:cdx:{serial.removeprefix('urn:uuid:')}/{version}", root, refs


def _audited(audit: object) -> dict[tuple[str, str], list[Mapping[str, object]]]:
    """Return each audited dependency's vulnerabilities by normalised name and version.

    Parameters
    ----------
    audit : object
        The decoded pip-audit JSON report.

    Returns
    -------
    dict[tuple[str, str], list[Mapping[str, object]]]
        The reported vulnerabilities of every audited dependency.

    Raises
    ------
    VexError
        When the report is not a pip-audit JSON report.
    """
    dependencies = audit.get("dependencies") if isinstance(audit, dict) else None
    if not isinstance(dependencies, list):
        raise VexError("the audit is not a pip-audit JSON report")
    found: dict[tuple[str, str], list[Mapping[str, object]]] = {}
    for dependency in dependencies:
        if not isinstance(dependency, dict):
            raise VexError("the audit is not a pip-audit JSON report")
        name, version, vulns = (dependency.get(key) for key in ("name", "version", "vulns"))
        if (
            not isinstance(name, str)
            or not isinstance(version, str)
            or not isinstance(vulns, list)
            or not all(isinstance(vuln, dict) and isinstance(vuln.get("id"), str) for vuln in vulns)
        ):
            raise VexError(f"the audit's entry for {name!r} is malformed")
        found[(_normalised(name), version)] = vulns
    return found


def _statement(
    vuln: Mapping[str, object],
    name: str,
    version: str,
    analyses: Sequence[Analysis],
    affects: str,
) -> tuple[int, dict[str, object]]:
    """Return the one analysis that covers a reported vulnerability, and its VEX statement.

    Parameters
    ----------
    vuln : Mapping[str, object]
        One vulnerability of the pip-audit report, with its ``id`` and aliases.
    name : str
        The affected component's normalised name.
    version : str
        The affected component's version.
    analyses : Sequence[Analysis]
        The reviewed analyses.
    affects : str
        The component's BOM-Link in the release SBOM.

    Returns
    -------
    tuple[int, dict[str, object]]
        The index of the analysis used and the CycloneDX vulnerability statement.

    Raises
    ------
    VexError
        When not exactly one analysis covers the vulnerability by its id or an alias.
    """
    identifier = str(vuln["id"])
    raw_aliases = vuln.get("aliases")
    aliases = sorted(str(alias) for alias in raw_aliases) if isinstance(raw_aliases, list) else []
    names = {identifier, *aliases}
    matched = [
        index
        for index, item in enumerate(analyses)
        if item.component == name and item.vulnerability in names
    ]
    if len(matched) != 1:
        raise VexError(f"{identifier} in {name} {version} needs exactly one reviewed analysis")
    item = analyses[matched[0]]
    analysis: dict[str, object] = {"state": item.state, "detail": item.detail}
    if item.justification is not None:
        analysis["justification"] = item.justification
    return matched[0], {
        "bom-ref": f"{identifier}@{name}=={version}",
        "id": identifier,
        "source": {"name": "OSV", "url": f"https://osv.dev/vulnerability/{identifier}"},
        "references": [
            {
                "id": alias,
                "source": {"name": "OSV", "url": f"https://osv.dev/vulnerability/{alias}"},
            }
            for alias in aliases
        ],
        "affects": [{"ref": affects}],
        "analysis": analysis,
    }


def build_vex(
    sbom: object, audit: object, analyses: Sequence[Analysis], timestamp: datetime
) -> dict[str, object]:
    """Return the release's VEX document.

    Parameters
    ----------
    sbom : object
        The decoded, finished release SBOM.
    audit : object
        The decoded pip-audit JSON report of the runtime lock.
    analyses : Sequence[Analysis]
        The reviewed analyses.
    timestamp : datetime
        The release commit's time, timezone-aware.

    Returns
    -------
    dict[str, object]
        The CycloneDX 1.6 VEX document.

    Raises
    ------
    VexError
        When the audit does not cover exactly the SBOM's components, a reported
        vulnerability lacks exactly one analysis, or an analysis is stale.
    """
    link, root, refs = _components(sbom)
    audited = _audited(audit)
    if set(audited) != set(refs):
        raise VexError("the audit does not cover exactly the SBOM's components")
    used: set[int] = set()
    vulnerabilities: list[dict[str, object]] = []
    for (name, version), vulns in sorted(audited.items()):
        for vuln in vulns:
            index, statement = _statement(
                vuln, name, version, analyses, f"{link}#{refs[(name, version)]}"
            )
            used.add(index)
            vulnerabilities.append(statement)
    stale = [item.vulnerability for index, item in enumerate(analyses) if index not in used]
    if stale:
        raise VexError(f"analyses match no reported vulnerability: {', '.join(stale)}")
    purl = str(root["purl"])
    return {
        "$schema": "http://cyclonedx.org/schema/bom-1.6.schema.json",
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "serialNumber": f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, purl + '#vex')}",
        "version": 1,
        "metadata": {
            "timestamp": timestamp.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "component": {
                key: root[key]
                for key in ("bom-ref", "name", "version", "type", "purl")
                if key in root
            },
            "properties": [
                {"name": "synapse-channel:vex:sbom", "value": link},
                {"name": "synapse-channel:vex:audited-components", "value": str(len(refs))},
            ],
        },
        "vulnerabilities": vulnerabilities,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Write the VEX document named on the command line, and return the exit status.

    Parameters
    ----------
    argv : Sequence[str] | None, default=None
        The command-line arguments, or ``None`` for ``sys.argv``.

    Returns
    -------
    int
        0 when the document was written, 1 when it was refused.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sbom", type=Path, required=True, help="the finished release SBOM")
    parser.add_argument("--audit", type=Path, required=True, help="pip-audit's JSON report")
    parser.add_argument("--analyses", type=Path, required=True, help="the reviewed analyses")
    parser.add_argument("--timestamp", required=True, help="the release commit's ISO 8601 time")
    parser.add_argument("--output", type=Path, required=True, help="where to write the VEX")
    args = parser.parse_args(argv)
    try:
        moment = datetime.fromisoformat(args.timestamp)
        if moment.tzinfo is None:
            raise VexError(f"timestamp {args.timestamp!r} has no time zone")
        document = build_vex(
            _json(args.sbom), _json(args.audit), read_analyses(_json(args.analyses)), moment
        )
    except (ValueError, VexError) as error:
        print(f"release-vex: refused: {error}", file=sys.stderr)
        return 1
    output: Path = args.output
    output.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    statements = document["vulnerabilities"]
    count = len(statements) if isinstance(statements, list) else 0
    print(f"release-vex: {count} vulnerability statement(s) written to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
