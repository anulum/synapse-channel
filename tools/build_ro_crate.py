# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — research object descriptions of the benchmarks and of a release
"""Describe the published benchmarks and the files of a release as RO-Crate 1.3.

An RO-Crate is a directory or a set of web files with one JSON-LD document that says
what each file is, where it comes from and how it may be used, so that a repository or
a script can read it without knowing this project. Two are written here:

- ``benchmarks/ro-crate-metadata.json`` describes every benchmark script and every
  result kept beside it, and names the script that made each result;
- ``synapse-channel-vX.Y.Z-ro-crate-metadata.json`` describes the files of one release
  under their download addresses. The release build writes it before ``SHA256SUMS``,
  which covers it like every other file.

Both state the size and the SHA-256 digest of each file. Without ``--date`` the command
for the benchmarks changes nothing and fails when the document no longer fits.

Usage::

    python -m tools.build_ro_crate benchmarks --date 2026-12-23
    python -m tools.build_ro_crate benchmarks
    python -m tools.build_ro_crate release --version X.Y.Z --repository OWNER/NAME \\
        --timestamp ISO_TIME --directory release-artifact
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import sys
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
DOCUMENT = "ro-crate-metadata.json"
CONTEXT = "https://w3id.org/ro/crate/1.3/context"
SPECIFICATION = "https://w3id.org/ro/crate/1.3"

OTHER_SCRIPTS: Mapping[str, str | None] = {
    "a2a_event_snapshots.json": None,
    "frame_signature_key_set_benchmark.json": "frame_signature_benchmark.py",
}
"""Results whose script has another name; ``None`` when no script was kept."""
REPEATED = "repeated"
"""The folder of the results that ``repeated_runs.py`` made from several runs of a script."""

RELEASE_FILES: Mapping[str, tuple[str, str]] = {
    ".whl": ("application/zip", "The package as a Python wheel."),
    ".tar.gz": ("application/gzip", "The package as a source distribution."),
    "-sbom.cdx.json": (
        "application/vnd.cyclonedx+json",
        "CycloneDX 1.6 bill of materials of the environment the wheel installs into.",
    ),
    "-vex.cdx.json": (
        "application/vnd.cyclonedx+json",
        "CycloneDX 1.6 VEX document: how known vulnerabilities concern this release.",
    ),
    "-cle.json": (
        "application/json",
        "ECMA-428 lifecycle document: the release and the end of support of earlier ones.",
    ),
}
"""The ending, media type and meaning of each file that every release has exactly once."""
_ADVISORY = re.compile(r"synapse-channel-ghsa-[a-z0-9-]+\.json")
_VERSION = re.compile(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}")
_REPOSITORY = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")

Entity = dict[str, object]

_CONTACT: Entity = {
    "@id": "mailto:protoscience@anulum.li",
    "@type": "ContactPoint",
    "name": "ANULUM support",
    "contactType": "technical support",
    "email": "protoscience@anulum.li",
}
_PUBLISHER: Entity = {
    "@id": "https://www.anulum.li",
    "@type": "Organization",
    "name": "ANULUM CH & LI",
    "url": "https://www.anulum.li",
    "contactPoint": {"@id": _CONTACT["@id"]},
}
_AUTHOR: Entity = {
    "@id": "https://orcid.org/0009-0009-3560-0851",
    "@type": "Person",
    "name": "Miroslav Šotek",
    "affiliation": {"@id": _PUBLISHER["@id"]},
}
_LICENCE: Entity = {
    "@id": "https://spdx.org/licenses/AGPL-3.0-or-later",
    "@type": "CreativeWork",
    "name": "GNU Affero General Public License v3.0 or later",
    "description": "Free use under the terms of the AGPL; a commercial licence is available.",
}
_SHARED = (_LICENCE, _AUTHOR, _PUBLISHER, _CONTACT)
_PYTHON: Entity = {
    "@id": "https://www.python.org/",
    "@type": "ComputerLanguage",
    "name": "Python",
    "version": "3.11",
    "url": "https://www.python.org/",
}
"""The language of the scripts, with the oldest version that the project supports."""


class CrateError(Exception):
    """The files cannot be described, or the kept description no longer fits them."""


def _reference(entity: Mapping[str, object]) -> dict[str, object]:
    """Return the link to an entity of the same document."""
    return {"@id": entity["@id"]}


def _references(entities: Sequence[Entity]) -> object:
    """Return the links to some entities; a single one stands alone, as the standard asks."""
    links = [_reference(entity) for entity in entities]
    return links[0] if len(links) == 1 else links


def _file(path: Path, identifier: str, media_type: str, description: str) -> Entity:
    """Return the entity of one file with its size and its digest."""
    data = path.read_bytes()
    return {
        "@id": identifier,
        "@type": "File",
        "name": path.name,
        "description": description,
        "encodingFormat": media_type,
        "contentSize": str(len(data)),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def _crate(
    root: Mapping[str, object], parts: Sequence[Entity], context: Iterable[Entity]
) -> dict[str, object]:
    """Return the document of a crate from its root, its files and what they refer to."""
    dataset = {
        "@id": root["@id"],
        "@type": "Dataset",
        **root,
        "license": _reference(_LICENCE),
        "author": _reference(_AUTHOR),
        "publisher": _reference(_PUBLISHER),
        "hasPart": _references(parts),
    }
    descriptor = {
        "@id": DOCUMENT,
        "@type": "CreativeWork",
        "conformsTo": {"@id": SPECIFICATION},
        "about": _reference(dataset),
    }
    return {
        "@context": CONTEXT,
        "@graph": [descriptor, dataset, *parts, *context, *_SHARED],
    }


def _purpose(script: Path) -> str:
    """Return the first paragraph of a script's docstring on one line."""
    try:
        text = ast.get_docstring(ast.parse(script.read_text(encoding="utf-8")))
    except (SyntaxError, UnicodeDecodeError) as error:
        raise CrateError(f"cannot parse {script}: {error}") from error
    if not text:
        raise CrateError(f"{script} has no docstring that says what it measures")
    return " ".join(text.partition("\n\n")[0].split())


def _scripts_of(result: Path) -> list[str]:
    """Return the names of the scripts that made a result, the one that was started first."""
    script = OTHER_SCRIPTS.get(result.name, f"{result.stem}.py")
    if script is None:
        return []
    return ["repeated_runs.py", script] if result.parent.name == REPEATED else [script]


def benchmarks_crate(directory: Path, published: str) -> dict[str, object]:
    """Return the description of the benchmark scripts and of their kept results.

    Parameters
    ----------
    directory : Path
        The folder with the scripts and, under ``results``, what they wrote.
    published : str
        The day of this state, ``YYYY-MM-DD``.

    Returns
    -------
    dict[str, object]
        The RO-Crate metadata document.

    Raises
    ------
    CrateError
        When a script does not say what it measures, a result has no script and is not
        listed in :data:`OTHER_SCRIPTS`, or there is no result at all.
    """
    scripts: dict[str, Entity] = {}
    for path in sorted(directory.glob("*.py")):
        entity = _file(path, path.name, "text/x-python", _purpose(path))
        language = {"programmingLanguage": _reference(_PYTHON)}
        scripts[path.name] = entity | {"@type": ["File", "SoftwareSourceCode"]} | language
    results: list[Entity] = []
    runs: list[Entity] = []
    for path in sorted((directory / "results").rglob("*.json")):
        place, names = path.relative_to(directory).as_posix(), _scripts_of(path)
        if missing := [name for name in names if name not in scripts]:
            raise CrateError(f"{place} has no script {missing[0]}; name it in OTHER_SCRIPTS")
        origin = f"Result of {' with '.join(names)}." if names else "Result without a kept script."
        results.append(_file(path, place, "application/json", origin))
        if names:
            runs.append(
                {
                    "@id": f"#run-{place.removeprefix('results/').removesuffix('.json')}",
                    "@type": "CreateAction",
                    "name": f"The run that wrote {place}",
                    "instrument": _references([scripts[name] for name in names]),
                    "result": _reference(results[-1]),
                }
            )
    if not results:
        raise CrateError(f"{directory} holds no results")
    root = {
        "@id": "./",
        "name": "SYNAPSE CHANNEL benchmarks and their results",
        "description": (
            "The benchmark scripts of SYNAPSE CHANNEL and the results kept from them. A result "
            "holds for the host and the load that it names, and it can come from an earlier state "
            "of its script than the one described here. docs/benchmarks.md explains the methods "
            "and the limits."
        ),
        "datePublished": published,
        "mentions": _references(runs),
    }
    return _crate(root, [*scripts.values(), *results], [*runs, _PYTHON])


def _release_name(version: str) -> str:
    """Return the name under which a release carries its description."""
    return f"synapse-channel-v{version}-{DOCUMENT}"


def release_crate(
    directory: Path, version: str, repository: str, moment: datetime
) -> dict[str, object]:
    """Return the description of the files of one release under their download addresses.

    Parameters
    ----------
    directory : Path
        The folder that holds the files of the release and nothing else.
    version : str
        The released version, ``X.Y.Z``.
    repository : str
        The GitHub repository, ``owner/name``.
    moment : datetime
        The time of the release commit, with its time zone.

    Returns
    -------
    dict[str, object]
        The RO-Crate metadata document, detached because its files are on the web.

    Raises
    ------
    CrateError
        When the version, the repository or the time is malformed, a file of
        :data:`RELEASE_FILES` is missing or there twice, or a file is unknown.
    """
    if _VERSION.fullmatch(version) is None:
        raise CrateError(f"version {version!r} is not X.Y.Z")
    if _REPOSITORY.fullmatch(repository) is None:
        raise CrateError(f"repository {repository!r} is not owner/name")
    if moment.tzinfo is None:
        raise CrateError("the release time has no time zone")
    published = moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    base = f"https://github.com/{repository}/releases"
    # The digests are written once more after this document, so they cannot be part of it.
    left_out = {"SHA256SUMS", _release_name(version)}
    files = sorted(path for path in directory.iterdir() if path.name not in left_out)
    known: dict[Path, tuple[str, str]] = {
        path: ("application/json", "CSAF 2.0 security advisory for a fixed vulnerability.")
        for path in files
        if _ADVISORY.fullmatch(path.name)
    }
    for ending, meaning in RELEASE_FILES.items():
        found = [path for path in files if path.name.endswith(ending)]
        if len(found) != 1:
            raise CrateError(f"the release has {len(found)} files *{ending} instead of one")
        known[found[0]] = meaning
    if unknown := [path.name for path in files if path not in known]:
        raise CrateError(f"the release has a file without a description: {unknown[0]}")
    parts = [
        _file(path, f"{base}/download/v{version}/{quote(path.name)}", *known[path])
        | {"sdDatePublished": published}
        for path in files
    ]
    root = {
        "@id": f"{base}/tag/v{version}",
        "name": f"SYNAPSE CHANNEL v{version}",
        "description": (
            f"The files of release v{version}: the package, its bill of materials and what is "
            "known about its vulnerabilities and its support. SHA256SUMS covers them and this "
            "document. The container image has its own release manifest."
        ),
        "datePublished": published,
        "version": version,
    }
    return _crate(root, parts, [])


def _text(document: Mapping[str, object]) -> str:
    """Return a document as it is written to its file."""
    return json.dumps(document, indent=2, ensure_ascii=False) + "\n"


def _kept_date(path: Path) -> str:
    """Return the day that the kept description of the benchmarks states."""
    try:
        for entity in json.loads(path.read_text(encoding="utf-8"))["@graph"]:
            if entity["@id"] == "./":
                return str(entity["datePublished"])
    except (OSError, ValueError, LookupError, TypeError) as error:
        raise CrateError(f"cannot read {path}: {error!r}") from error
    raise CrateError(f"{path} has no root entity")


def _benchmarks(directory: Path, day: date | None) -> str:
    """Write the description of the benchmarks, or check it when no day is given."""
    path = directory / DOCUMENT
    if day is not None:
        document = benchmarks_crate(directory, day.isoformat())
        path.write_text(_text(document), encoding="utf-8")
        return f"{path} written"
    if path.read_text(encoding="utf-8") != _text(benchmarks_crate(directory, _kept_date(path))):
        raise CrateError(
            f"{path} does not fit the scripts and results; "
            "run python -m tools.build_ro_crate benchmarks --date YYYY-MM-DD"
        )
    return f"{path} fits the scripts and results"


def _release(directory: Path, version: str, repository: str, timestamp: str) -> str:
    """Write the description of a release beside the files that it describes."""
    document = release_crate(directory, version, repository, datetime.fromisoformat(timestamp))
    path = directory / _release_name(version)
    path.write_text(_text(document), encoding="utf-8")
    return f"{path} written"


def main(argv: Sequence[str] | None = None) -> int:
    """Write or check the description named on the command line.

    Parameters
    ----------
    argv : Sequence[str] | None, default=None
        The command-line arguments, or ``None`` for ``sys.argv``.

    Returns
    -------
    int
        0 when the description was written or fits, 1 when it was refused.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    benchmarks = commands.add_parser("benchmarks", help="the benchmark scripts and results")
    benchmarks.add_argument("--directory", type=Path, default=ROOT / "benchmarks")
    benchmarks.add_argument("--date", type=date.fromisoformat, help="write it with this day")
    release = commands.add_parser("release", help="the files of a release")
    release.add_argument("--directory", type=Path, required=True, help="the release's files")
    release.add_argument("--version", required=True, help="the released version, X.Y.Z")
    release.add_argument("--repository", required=True, help="the GitHub repository, owner/name")
    release.add_argument("--timestamp", required=True, help="the release commit's ISO 8601 time")
    args = parser.parse_args(argv)
    try:
        if args.command == "benchmarks":
            done = _benchmarks(args.directory, args.date)
        else:
            done = _release(args.directory, args.version, args.repository, args.timestamp)
    except (OSError, ValueError, CrateError) as error:
        print(f"ro-crate: refused: {error}", file=sys.stderr)
        return 1
    print(f"ro-crate: {done}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
