# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — complete the release SBOM and identify every component
"""Complete the release SBOM's root component and hold every component to its package URL.

``build-release.yml`` builds the release SBOM with ``cyclonedx-py environment``
from an environment that holds only the built wheel and its hash-locked runtime
dependencies, with the project as the root component read from
``pyproject.toml``. cyclonedx gives that root no package URL. This tool:

- refuses an SBOM whose root component is not the project at its version;
- refuses any component whose package URL is not ``pkg:pypi/<name>@<version>``
  for its own normalised name and version, so every shipped dependency is
  identified;
- names the root ``pkg:pypi/<name>@<version>``, the PyPI release that ships it,
  and adds the GitHub repository as its VCS reference;
- gives the SBOM the serial number ``serial_number`` derives from that package
  URL, the same for every build of one release, so the release's VEX document
  can refer to its components;
- writes the SBOM back in place.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import tomllib
import uuid
from collections.abc import Sequence
from pathlib import Path

_REPOSITORY = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")


class SbomError(Exception):
    """The SBOM or the project metadata cannot be read, or does not describe the release."""


def normalised(name: str) -> str:
    """Return a Python package name as a ``pkg:pypi`` package URL names it.

    Parameters
    ----------
    name : str
        The distribution name.

    Returns
    -------
    str
        The name in lower case, with runs of ``-``, ``_`` and ``.`` as one ``-``.

    Examples
    --------
    >>> normalised("Synapse_Channel.Core")
    'synapse-channel-core'
    """
    return re.sub(r"[-_.]+", "-", name).lower()


def serial_number(purl: str) -> str:
    """Return the SBOM serial number of a release, derived from its package URL.

    Parameters
    ----------
    purl : str
        The release's package URL.

    Returns
    -------
    str
        ``urn:uuid:`` and the name-based (version 5) UUID of the package URL, the
        same for every build of the release and distinct between releases.

    Examples
    --------
    >>> serial_number("pkg:pypi/a@1") == serial_number("pkg:pypi/a@1")
    True
    >>> serial_number("pkg:pypi/a@1") == serial_number("pkg:pypi/a@2")
    False
    """
    return f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, purl)}"


def project_identity(pyproject: Path) -> tuple[str, str]:
    """Return the project's name and version from ``pyproject.toml``.

    Parameters
    ----------
    pyproject : Path
        The project's ``pyproject.toml``.

    Returns
    -------
    tuple[str, str]
        The ``[project]`` name and version.

    Raises
    ------
    SbomError
        When the file cannot be read or parsed, or names no static name and version.
    """
    try:
        project = tomllib.loads(pyproject.read_text(encoding="utf-8")).get("project")
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise SbomError(f"cannot read {pyproject}: {error}") from error
    name = project.get("name") if isinstance(project, dict) else None
    version = project.get("version") if isinstance(project, dict) else None
    if not isinstance(name, str) or not isinstance(version, str):
        raise SbomError(f"{pyproject} has no static [project] name and version")
    return name, version


def finish(sbom: dict[str, object], name: str, version: str, repository: str) -> dict[str, object]:
    """Return the SBOM with the release's root package URL, after checking every component.

    Parameters
    ----------
    sbom : dict[str, object]
        The CycloneDX JSON document cyclonedx-py wrote.
    name : str
        The project's distribution name.
    version : str
        The project's version.
    repository : str
        The GitHub repository as ``owner/name``.

    Returns
    -------
    dict[str, object]
        The same document, its root component carrying the release's package URL
        and the repository's VCS reference, with the release's serial number.

    Raises
    ------
    SbomError
        When the repository is not ``owner/name``, the root is not the project at
        its version, there is no component, or a component's package URL does not
        name it.
    """
    if not _REPOSITORY.fullmatch(repository):
        raise SbomError(f"repository {repository!r} is not owner/name")
    metadata = sbom.get("metadata")
    root = metadata.get("component") if isinstance(metadata, dict) else None
    if (
        not isinstance(root, dict)
        or normalised(str(root.get("name", ""))) != normalised(name)
        or root.get("version") != version
    ):
        raise SbomError(f"the SBOM's root component is not {name} {version}")
    components = sbom.get("components")
    if not isinstance(components, list) or not components:
        raise SbomError("the SBOM lists no component")
    for component in components:
        if not isinstance(component, dict):
            raise SbomError("a component is not an object")
        expected = (
            f"pkg:pypi/{normalised(str(component.get('name', '')))}@{component.get('version')}"
        )
        if component.get("purl") != expected:
            raise SbomError(f"component {component.get('name')!r} lacks the package URL {expected}")
    root["purl"] = f"pkg:pypi/{normalised(name)}@{version}"
    root["externalReferences"] = [{"type": "vcs", "url": f"https://github.com/{repository}"}]
    sbom["serialNumber"] = serial_number(str(root["purl"]))
    return sbom


def main(argv: Sequence[str] | None = None) -> int:
    """Finish the SBOM named on the command line, and return the exit status.

    Parameters
    ----------
    argv : Sequence[str] | None, default=None
        The command-line arguments, or ``None`` for ``sys.argv``.

    Returns
    -------
    int
        0 when the SBOM was finished, 1 when it was refused.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("sbom", type=Path, help="the CycloneDX JSON SBOM, rewritten in place")
    parser.add_argument("--repository", required=True, help="the GitHub repository, owner/name")
    parser.add_argument(
        "--pyproject", type=Path, default=Path("pyproject.toml"), help="the project metadata"
    )
    args = parser.parse_args(argv)
    path: Path = args.sbom
    try:
        name, version = project_identity(args.pyproject)
        document = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            raise SbomError(f"{path} is not a CycloneDX JSON document")
        finished = finish(document, name, version, args.repository)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, SbomError) as error:
        print(f"release-sbom: refused: {error}", file=sys.stderr)
        return 1
    path.write_text(json.dumps(finished, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    components = finished["components"]
    count = len(components) if isinstance(components, list) else 0
    print(f"release-sbom: {name} {version}: {count} component(s) identified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
