# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the release's lifecycle document (ECMA-428 CLE)
"""Write the release's lifecycle document in the Common Lifecycle Enumeration (ECMA-428).

``SECURITY.md`` sets the support policy: the latest release receives security
fixes, and older releases are not maintained, so every earlier release is out of
support from the day its successor is released. A release carries a CLE 1.0.0
document that states this for machines:

- a ``released`` event for the version, effective at the release commit's time;
- when an earlier release exists among the tags reachable from the release, an
  ``endOfSupport`` event for every version below it (``vers:semver/<X.Y.Z``),
  effective at the same moment, under the ``current-release`` support
  definition, which links to ``SECURITY.md``.

The component is ``pkg:pypi/<name>``, the PyPI project that ships every
release; its versions are the semantic versions the release tags carry after
``v``. Events are ordered by ``id``, newest first, as the standard requires.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

CLE_SCHEMA = "https://tc54.org/schemas/cle/cle-1.0.0.schema.json"
SUPPORT_ID = "current-release"
_VERSION = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
_REPOSITORY = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")
_PACKAGE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


class CleError(Exception):
    """The release cannot be described: a malformed version, package, repository or time."""


def previous_release(version: str, tags: Sequence[str]) -> str | None:
    """Return the newest release below ``version`` among the release tags.

    Parameters
    ----------
    version : str
        The released semantic version, ``X.Y.Z``.
    tags : Sequence[str]
        The tags reachable from the release; ``vX.Y.Z`` tags are releases, and
        every other tag is ignored.

    Returns
    -------
    str | None
        The highest ``X.Y.Z`` below ``version``, or ``None`` when there is none.

    Examples
    --------
    >>> previous_release("0.15.1", ["v0.14.0", "v0.15.0", "v0.15.1", "nightly"])
    '0.15.0'
    """
    key = tuple(map(int, version.split(".")))
    below = [
        tuple(map(int, tag[1:].split(".")))
        for tag in tags
        if tag.startswith("v") and _VERSION.fullmatch(tag[1:])
    ]
    candidates = sorted(value for value in below if value < key)
    return ".".join(map(str, candidates[-1])) if candidates else None


def build_cle(
    version: str, previous: str | None, package: str, repository: str, moment: datetime
) -> dict[str, object]:
    """Return the CLE document of one release.

    Parameters
    ----------
    version : str
        The released semantic version, ``X.Y.Z``.
    previous : str | None
        The newest earlier release, or ``None`` for the first release.
    package : str
        The PyPI project's normalised name.
    repository : str
        The GitHub repository as ``owner/name``, whose ``SECURITY.md`` states the
        support policy.
    moment : datetime
        The release commit's time, timezone-aware.

    Returns
    -------
    dict[str, object]
        The CLE 1.0.0 document.

    Raises
    ------
    CleError
        When a version is not ``X.Y.Z``, the earlier version is not below the
        release, the package name is not normalised, the repository is not
        ``owner/name``, or the time has no zone.
    """
    for value in (version, previous):
        if value is not None and _VERSION.fullmatch(value) is None:
            raise CleError(f"version {value!r} is not X.Y.Z")
    if previous is not None and tuple(map(int, previous.split("."))) >= tuple(
        map(int, version.split("."))
    ):
        raise CleError(f"the earlier release {previous} is not below {version}")
    if _PACKAGE.fullmatch(package) is None:
        raise CleError(f"package {package!r} is not a normalised PyPI name")
    if _REPOSITORY.fullmatch(repository) is None:
        raise CleError(f"repository {repository!r} is not owner/name")
    if moment.tzinfo is None:
        raise CleError("the release time has no time zone")
    when = moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    events: list[dict[str, object]] = [
        {"id": 1, "type": "released", "effective": when, "published": when, "version": version}
    ]
    if previous is not None:
        events.insert(
            0,
            {
                "id": 2,
                "type": "endOfSupport",
                "effective": when,
                "published": when,
                "versions": [{"range": f"vers:semver/<{version}"}],
                "supportId": SUPPORT_ID,
            },
        )
    return {
        "$schema": CLE_SCHEMA,
        "identifier": f"pkg:pypi/{package}",
        "updatedAt": when,
        "definitions": {
            "support": [
                {
                    "id": SUPPORT_ID,
                    "description": (
                        "The latest release receives security fixes; older releases are "
                        "not maintained, so every earlier release is out of support from "
                        "the day its successor is released."
                    ),
                    "url": f"https://github.com/{repository}/blob/main/SECURITY.md",
                }
            ]
        },
        "events": events,
    }


def main(argv: Sequence[str] | None = None) -> int:
    """Write the CLE document named on the command line, and return the exit status.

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
    parser.add_argument("--version", required=True, help="the released version, X.Y.Z")
    parser.add_argument(
        "--tag", action="append", default=[], help="a tag reachable from the release; repeatable"
    )
    parser.add_argument("--package", required=True, help="the PyPI project's normalised name")
    parser.add_argument("--repository", required=True, help="the GitHub repository, owner/name")
    parser.add_argument("--timestamp", required=True, help="the release commit's ISO 8601 time")
    parser.add_argument("--output", type=Path, required=True, help="where to write the document")
    args = parser.parse_args(argv)
    try:
        if _VERSION.fullmatch(args.version) is None:
            raise CleError(f"version {args.version!r} is not X.Y.Z")
        document = build_cle(
            args.version,
            previous_release(args.version, args.tag),
            args.package,
            args.repository,
            datetime.fromisoformat(args.timestamp),
        )
    except (ValueError, CleError) as error:
        print(f"release-cle: refused: {error}", file=sys.stderr)
        return 1
    output: Path = args.output
    output.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    events = document["events"]
    count = len(events) if isinstance(events, list) else 0
    print(f"release-cle: {args.version}: {count} lifecycle event(s) written to {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
