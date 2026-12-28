# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the release's security advisories (CSAF 2.0)
"""Write every security advisory that a release fixes as a CSAF 2.0 document.

``.github/security-advisories.json`` is the reviewed register of the advisories
for the package itself. A release writes one document of the profile
``csaf_security_advisory`` for each entry whose ``fixed`` version is the
release, and none when no entry names it. The register holds what a person has
to state. The tool derives the rest:

- the CVSS v3.1 base score, from the vector with FIRST's equations;
- the SSVC decision, from the four decision points with CISA's table;
- the file name, from the tracking identifier with the rule of section 5.1.

The CVSS v4.0 score is stated in the register, because its calculation needs
FIRST's lookup table; the schema checks its vector, its range and its severity.
CSAF 2.0 has no field for CVSS v4.0 and SSVC, so both stand in the notes.

The register and every document are checked against the published schemas in
``vendor/csaf-2.0``. Nothing is read from the network, so a release
that fixes a vulnerability does not depend on another host.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, TypedDict, cast

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

CSAF_SCHEMA = "https://docs.oasis-open.org/csaf/csaf/v2.0/csaf_json_schema.json"
CVSS_SCHEMA = "https://www.first.org/cvss/cvss-v{version}.json"
# FIRST names its own dialect in the v4.0 schema: the vocabularies of Draft 2020-12.
CVSS_DIALECT = "https://www.first.org/cvss/meta.json"
CVSS_VERSIONS = ("3.0", "3.1", "4.0")
PRODUCT = "SYNAPSE CHANNEL"
AFFECTED, FIXED = "affected", "fixed"
_VERSION = r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
_CVSS3 = r"CVSS:3\.1/AV:[NALP]/AC:[LH]/PR:[NLH]/UI:[NR]/S:[UC]/C:[HLN]/I:[HLN]/A:[HLN]"
_TEXT = {"type": "string", "pattern": r"\S"}

# CISA's coordinator table 2.0.3 (CERTCC/SSVC, data/csv/cisa): exploitation, automatable and
# technical impact give the decision for a low, a medium and a high mission and well-being impact.
SSVC_TABLE = {
    ("none", "no", "partial"): ("Track", "Track", "Track"),
    ("none", "no", "total"): ("Track", "Track", "Track*"),
    ("none", "yes", "partial"): ("Track", "Track", "Attend"),
    ("none", "yes", "total"): ("Track", "Track", "Attend"),
    ("public poc", "no", "partial"): ("Track", "Track", "Track*"),
    ("public poc", "no", "total"): ("Track", "Track*", "Attend"),
    ("public poc", "yes", "partial"): ("Track", "Track", "Attend"),
    ("public poc", "yes", "total"): ("Track", "Track*", "Attend"),
    ("active", "no", "partial"): ("Track", "Track", "Attend"),
    ("active", "no", "total"): ("Track", "Attend", "Act"),
    ("active", "yes", "partial"): ("Attend", "Attend", "Act"),
    ("active", "yes", "total"): ("Attend", "Act", "Act"),
}
IMPACTS = ("low", "medium", "high")

# The metric values of FIRST's CVSS v3.1 specification, section 7.4.
_CVSS3_VALUES = {
    "AV": {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2},
    "AC": {"L": 0.77, "H": 0.44},
    "UI": {"N": 0.85, "R": 0.62},
    "CIA": {"H": 0.56, "L": 0.22, "N": 0.0},
    "PR:U": {"N": 0.85, "L": 0.62, "H": 0.27},
    "PR:C": {"N": 0.85, "L": 0.68, "H": 0.5},
}


class CsafError(Exception):
    """The register or a document made from it is refused."""


class Cvss4(TypedDict):
    """One CVSS v4.0 vector and the score that FIRST's calculator gives for it."""

    vector: str
    score: float


class Cwe(TypedDict):
    """One weakness of the Common Weakness Enumeration."""

    id: str
    name: str


class Ssvc(TypedDict):
    """The four decision points of CISA's SSVC tree."""

    exploitation: str
    automatable: str
    technical_impact: str
    mission_wellbeing: str


class Advisory(TypedDict):
    """One entry of the register; the schema of the register describes each field."""

    id: str
    cve: str | None
    title: str
    description: str
    cwe: Cwe
    introduced: str
    fixed: str
    cvss_v3: str
    cvss_v4: Cvss4
    cvss_v4_threat: Cvss4 | None
    ssvc: Ssvc
    workaround: str | None
    acknowledgments: list[str]


def _record(properties: Mapping[str, object]) -> dict[str, object]:
    """Return the schema of an object that has exactly ``properties``."""
    return {
        "type": "object",
        "additionalProperties": False,
        "required": list(properties),
        "properties": dict(properties),
    }


def _matches(pattern: str) -> dict[str, object]:
    """Return the schema of a text that ``pattern`` describes from end to end."""
    return {"type": "string", "pattern": f"^(?:{pattern})$"}


def _optional(schema: Mapping[str, object]) -> dict[str, object]:
    """Return ``schema`` extended by null, for a field that states its absence."""
    return {"oneOf": [dict(schema), {"type": "null"}]}


_CVSS4_RECORD = _record({"vector": _TEXT, "score": {"type": "number", "minimum": 0, "maximum": 10}})
REGISTER_SCHEMA = _record(
    {
        "advisories": {
            "type": "array",
            "items": _record(
                {
                    "id": _matches("GHSA(?:-[23456789cfghjmpqrvwx]{4}){3}"),
                    "cve": _optional(_matches("CVE-[0-9]{4}-[0-9]{4,}")),
                    "title": _TEXT,
                    "description": _TEXT,
                    "cwe": _record({"id": _matches("CWE-[1-9][0-9]*"), "name": _TEXT}),
                    "introduced": _matches(_VERSION),
                    "fixed": _matches(_VERSION),
                    "cvss_v3": _matches(_CVSS3),
                    "cvss_v4": _CVSS4_RECORD,
                    "cvss_v4_threat": _optional(_CVSS4_RECORD),
                    "ssvc": _record(
                        {
                            "exploitation": {"enum": ["none", "public poc", "active"]},
                            "automatable": {"enum": ["no", "yes"]},
                            "technical_impact": {"enum": ["partial", "total"]},
                            "mission_wellbeing": {"enum": list(IMPACTS)},
                        }
                    ),
                    "workaround": _optional(_TEXT),
                    "acknowledgments": {"type": "array", "items": _TEXT, "uniqueItems": True},
                }
            ),
        }
    }
)


def _resource(path: Path) -> Resource[Any]:
    """Return a published schema with the draft of JSON Schema that it follows.

    Its limits stay decimal numbers: as a binary fraction, 2.3 is no multiple of 0.1.
    """
    contents = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
    if contents["$schema"] == CVSS_DIALECT:
        return DRAFT202012.create_resource(contents)
    return Resource.from_contents(contents)


class Schemas:
    """The published CSAF and CVSS schemas, read from one folder.

    Parameters
    ----------
    folder : Path
        The folder that holds ``csaf_json_schema.json`` and ``cvss-v*.json``.
    """

    def __init__(self, folder: Path) -> None:
        """Read the schemas under the addresses by which they refer to each other."""
        files = {CVSS_SCHEMA.format(version=v): f"cvss-v{v}.json" for v in CVSS_VERSIONS}
        files[CSAF_SCHEMA] = "csaf_json_schema.json"
        self._registry: Registry[Any] = Registry().with_resources(
            (address, _resource(folder / name)) for address, name in files.items()
        )

    def require(self, schema: Mapping[str, object] | str, value: object, subject: str) -> None:
        """Refuse ``value`` when it does not satisfy a schema.

        Parameters
        ----------
        schema : Mapping[str, object] | str
            A schema, or the address of a published one.
        value : object
            The decoded JSON value.
        subject : str
            What the value is, for the message.

        Raises
        ------
        CsafError
            Naming every place that does not satisfy the schema.
        """
        rule = {"$ref": schema} if isinstance(schema, str) else schema
        validator = Draft202012Validator(rule, registry=self._registry)
        problems = [f"{error.json_path}: {error.message}" for error in validator.iter_errors(value)]
        if problems:
            raise CsafError(f"{subject}: {'; '.join(sorted(problems))}")


def _numbers(version: str) -> tuple[int, ...]:
    """Return the three numbers of ``X.Y.Z`` in the order that compares versions."""
    return tuple(map(int, version.split(".")))


def _round_up(value: float) -> float:
    """Return the smallest number with one decimal that is not below ``value``.

    Appendix A of the CVSS v3.1 specification gives this form, which does not
    depend on how a language stores a decimal fraction.
    """
    scaled = round(value * 100_000)
    return scaled / 100_000 if scaled % 10_000 == 0 else (scaled // 10_000 + 1) / 10


def cvss3_score(vector: str) -> float:
    """Return the base score of a CVSS v3.1 vector.

    Parameters
    ----------
    vector : str
        The eight base metrics, in the order of the specification.

    Returns
    -------
    float
        The base score, from 0.0 to 10.0.

    Raises
    ------
    CsafError
        When the text is not such a vector.

    Examples
    --------
    >>> cvss3_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H")
    9.8
    """
    if re.fullmatch(_CVSS3, vector) is None:
        raise CsafError(f"{vector!r} is not a CVSS v3.1 base vector")
    metrics = dict(part.split(":") for part in vector.split("/")[1:])
    kept = 1.0
    for name in ("C", "I", "A"):
        kept *= 1 - _CVSS3_VALUES["CIA"][metrics[name]]
    loss = 1 - kept
    changed = metrics["S"] == "C"
    impact = 7.52 * (loss - 0.029) - 3.25 * (loss - 0.02) ** 15 if changed else 6.42 * loss
    if impact <= 0:
        return 0.0
    ease = 8.22 * _CVSS3_VALUES[f"PR:{metrics['S']}"][metrics["PR"]]
    for name in ("AV", "AC", "UI"):
        ease *= _CVSS3_VALUES[name][metrics[name]]
    return _round_up(min((impact + ease) * (1.08 if changed else 1.0), 10.0))


def severity(score: float) -> str:
    """Return the name that CVSS v3.1 and v4.0 give to a score.

    Parameters
    ----------
    score : float
        A score from 0.0 to 10.0.

    Returns
    -------
    str
        ``NONE``, ``LOW``, ``MEDIUM``, ``HIGH`` or ``CRITICAL``.

    Examples
    --------
    >>> severity(6.9), severity(7.0)
    ('MEDIUM', 'HIGH')
    """
    names = ((9.0, "CRITICAL"), (7.0, "HIGH"), (4.0, "MEDIUM"), (0.1, "LOW"), (-math.inf, "NONE"))
    return next(name for floor, name in names if score >= floor)


def ssvc_decision(points: Ssvc) -> str:
    """Return the decision of CISA's SSVC table.

    Parameters
    ----------
    points : Ssvc
        The four decision points.

    Returns
    -------
    str
        ``Track``, ``Track*``, ``Attend`` or ``Act``.
    """
    row = SSVC_TABLE[points["exploitation"], points["automatable"], points["technical_impact"]]
    return row[IMPACTS.index(points["mission_wellbeing"])]


def tracking_id(advisory: Advisory) -> str:
    """Return the tracking identifier of an advisory's document."""
    return f"{PRODUCT.replace(' ', '-')}-{advisory['id']}"


def csaf_filename(identifier: str) -> str:
    """Return the file name that section 5.1 of CSAF 2.0 gives to an identifier.

    Parameters
    ----------
    identifier : str
        The tracking identifier.

    Returns
    -------
    str
        The name, with its extension.

    Examples
    --------
    >>> csaf_filename("2022_#01-A")
    '2022_01-a.json'
    """
    return re.sub(r"[^+\-a-z0-9]+", "_", identifier.lower()) + ".json"


def _cvss4_text(label: str, entry: Cvss4) -> str:
    """Return one line with a CVSS v4.0 score, its severity and its vector."""
    return f"{label} {entry['score']:.1f} ({severity(entry['score'])}): {entry['vector']}"


def _notes(advisory: Advisory) -> list[dict[str, str]]:
    """Return the notes of the vulnerability: its description, CVSS v4.0 and SSVC."""
    lines = [_cvss4_text("CVSS-B", advisory["cvss_v4"])]
    if advisory["cvss_v4_threat"] is not None:
        lines.append(_cvss4_text("CVSS-BT", advisory["cvss_v4_threat"]))
    points = advisory["ssvc"]
    decision = (
        f"{ssvc_decision(points)} (exploitation: {points['exploitation']}; automatable: "
        f"{points['automatable']}; technical impact: {points['technical_impact']}; mission and "
        f"well-being: {points['mission_wellbeing']})"
    )
    return [
        {"category": "description", "title": "Description", "text": advisory["description"]},
        {"category": "other", "title": "CVSS v4.0", "text": "\n".join(lines)},
        {"category": "other", "title": "SSVC decision (CISA)", "text": decision},
    ]


def _product_tree(advisory: Advisory, package: str) -> dict[str, object]:
    """Return the affected range and the fixed version as products."""
    span = f"vers:pypi/>={advisory['introduced']}|<{advisory['fixed']}"
    fixed = f"pkg:pypi/{package}@{advisory['fixed']}"
    versions = [
        {
            "category": "product_version_range",
            "name": span,
            "product": {"name": f"{PRODUCT} {span}", "product_id": AFFECTED},
        },
        {
            "category": "product_version",
            "name": advisory["fixed"],
            "product": {
                "name": f"{PRODUCT} {advisory['fixed']}",
                "product_id": FIXED,
                "product_identification_helper": {"purl": fixed},
            },
        },
    ]
    product = {"category": "product_name", "name": PRODUCT, "branches": versions}
    return {"branches": [{"category": "vendor", "name": "ANULUM", "branches": [product]}]}


def _vulnerability(advisory: Advisory, release: str) -> dict[str, object]:
    """Return the vulnerability with its score, its status and its remedies."""
    score = cvss3_score(advisory["cvss_v3"])
    remedies = [
        {
            "category": "vendor_fix",
            "details": f"Upgrade to {PRODUCT} {advisory['fixed']} or later.",
            "product_ids": [AFFECTED],
            "url": release,
        }
    ]
    if advisory["workaround"] is not None:
        remedies.append(
            {
                "category": "workaround",
                "details": advisory["workaround"],
                "product_ids": [AFFECTED],
            }
        )
    entry: dict[str, object] = {
        "title": advisory["title"],
        "ids": [{"system_name": "GitHub Security Advisory", "text": advisory["id"]}],
        "cwe": dict(advisory["cwe"]),
        "notes": _notes(advisory),
        "product_status": {"known_affected": [AFFECTED], "fixed": [FIXED]},
        "remediations": remedies,
        "scores": [
            {
                "cvss_v3": {
                    "version": "3.1",
                    "vectorString": advisory["cvss_v3"],
                    "baseScore": score,
                    "baseSeverity": severity(score),
                },
                "products": [AFFECTED],
            }
        ],
        "threats": [
            {
                "category": "exploit_status",
                "details": f"Exploitation: {advisory['ssvc']['exploitation']}",
                "product_ids": [AFFECTED],
            }
        ],
    }
    if advisory["cve"] is not None:
        entry["cve"] = advisory["cve"]
    if advisory["acknowledgments"]:
        entry["acknowledgments"] = [{"names": advisory["acknowledgments"]}]
    return entry


def build_csaf(
    advisory: Advisory, package: str, repository: str, moment: datetime
) -> dict[str, object]:
    """Return the CSAF 2.0 document of one advisory.

    Parameters
    ----------
    advisory : Advisory
        A checked entry of the register.
    package : str
        The PyPI project's normalised name.
    repository : str
        The GitHub repository as ``owner/name``.
    moment : datetime
        The release commit's time, with a time zone.

    Returns
    -------
    dict[str, object]
        The document.
    """
    when = moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    identifier = tracking_id(advisory)
    base = f"https://github.com/{repository}"
    tag = f"v{advisory['fixed']}"
    return {
        "document": {
            "category": "csaf_security_advisory",
            "csaf_version": "2.0",
            "distribution": {"tlp": {"label": "WHITE"}},
            "lang": "en",
            "notes": [{"category": "summary", "title": "Summary", "text": advisory["title"]}],
            "publisher": {
                "category": "vendor",
                "name": "ANULUM",
                "namespace": "https://www.anulum.li",
                "contact_details": "protoscience@anulum.li",
            },
            "references": [
                {
                    "category": "self",
                    "summary": "This document",
                    "url": f"{base}/releases/download/{tag}/{csaf_filename(identifier)}",
                },
                {
                    "category": "external",
                    "summary": "The advisory at GitHub",
                    "url": f"{base}/security/advisories/{advisory['id']}",
                },
            ],
            "title": f"{PRODUCT}: {advisory['title']}",
            "tracking": {
                "id": identifier,
                "status": "final",
                "version": "1",
                "initial_release_date": when,
                "current_release_date": when,
                "revision_history": [
                    {"number": "1", "date": when, "summary": f"Published with {package} {tag}."}
                ],
                "generator": {
                    "engine": {"name": "build_release_csaf", "version": advisory["fixed"]}
                },
            },
        },
        "product_tree": _product_tree(advisory, package),
        "vulnerabilities": [_vulnerability(advisory, f"{base}/releases/tag/{tag}")],
    }


def _require_consistent(advisory: Advisory, schemas: Schemas) -> None:
    """Refuse an entry whose fields contradict each other."""
    if _numbers(advisory["introduced"]) >= _numbers(advisory["fixed"]):
        raise CsafError(f"{advisory['id']}: it is introduced in or after the release that fixes it")
    threat = advisory["cvss_v4_threat"]
    if (threat is not None) != (advisory["ssvc"]["exploitation"] == "active"):
        raise CsafError(
            f"{advisory['id']}: active exploitation, and only that, needs the threat-adjusted score"
        )
    if threat is not None and not threat["vector"].startswith(advisory["cvss_v4"]["vector"] + "/"):
        raise CsafError(f"{advisory['id']}: the threat-adjusted vector does not extend the base")
    for entry in (advisory["cvss_v4"], threat):
        if entry is not None:
            if round(entry["score"], 1) != entry["score"]:
                raise CsafError(f"{advisory['id']}: a CVSS score has one decimal place")
            stated = {
                "version": "4.0",
                "vectorString": entry["vector"],
                "baseScore": Decimal(str(entry["score"])),
                "baseSeverity": severity(entry["score"]),
            }
            schemas.require(
                CVSS_SCHEMA.format(version="4.0"), stated, f"{advisory['id']}: CVSS v4.0"
            )


def read_register(path: Path, schemas: Schemas) -> list[Advisory]:
    """Return the entries of the register after every check.

    Parameters
    ----------
    path : Path
        The register, ``.github/security-advisories.json``.
    schemas : Schemas
        The published schemas.

    Returns
    -------
    list[Advisory]
        All entries, also those that another release fixes.

    Raises
    ------
    CsafError
        When an entry is malformed, contradicts itself or occurs twice.
    """
    document = json.loads(path.read_text(encoding="utf-8"))
    schemas.require(REGISTER_SCHEMA, document, path.name)
    advisories = cast("list[Advisory]", document["advisories"])
    names = [advisory["id"] for advisory in advisories]
    if len(set(names)) != len(names):
        raise CsafError(f"{path.name}: an advisory occurs twice")
    for advisory in advisories:
        _require_consistent(advisory, schemas)
    return advisories


def main(argv: Sequence[str] | None = None) -> int:
    """Write the documents of one release, and return the exit status.

    Parameters
    ----------
    argv : Sequence[str] | None, default=None
        The command-line arguments, or ``None`` for ``sys.argv``.

    Returns
    -------
    int
        0 when every document was written, 1 when the register was refused.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", required=True, help="the released version, X.Y.Z")
    parser.add_argument("--register", type=Path, required=True, help="the reviewed register")
    parser.add_argument("--schemas", type=Path, required=True, help="the folder of the schemas")
    parser.add_argument("--package", required=True, help="the PyPI project's normalised name")
    parser.add_argument("--repository", required=True, help="the GitHub repository, owner/name")
    parser.add_argument("--timestamp", required=True, help="the release commit's ISO 8601 time")
    parser.add_argument("--output", type=Path, required=True, help="the folder for the documents")
    args = parser.parse_args(argv)
    documents: dict[str, dict[str, object]] = {}
    try:
        if re.fullmatch(_VERSION, args.version) is None:
            raise CsafError(f"version {args.version!r} is not X.Y.Z")
        moment = datetime.fromisoformat(args.timestamp)
        if moment.tzinfo is None:
            raise CsafError("the release time has no time zone")
        schemas = Schemas(args.schemas)
        # Every entry becomes a document that is checked; only those of this release are written.
        for advisory in read_register(args.register, schemas):
            document = build_csaf(advisory, args.package, args.repository, moment)
            schemas.require(CSAF_SCHEMA, document, f"{advisory['id']}: CSAF 2.0")
            if advisory["fixed"] == args.version:
                documents[csaf_filename(tracking_id(advisory))] = document
    except (OSError, ValueError, CsafError) as error:
        print(f"release-csaf: refused: {error}", file=sys.stderr)
        return 1
    for name, document in documents.items():
        text = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
        (args.output / name).write_text(text, encoding="utf-8")
    print(f"release-csaf: {args.version}: {len(documents)} advisory document(s) written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
