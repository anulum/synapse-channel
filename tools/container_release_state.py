# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — say whether a release still needs its container image
"""Say whether a release still needs its container image, before anything is built.

``release.yml`` starts ``docker.yml`` for every release. A second start for the same tag
would build the same image, sign and attest it once more, and then fail on the evidence
that the release already holds, because a new signature never equals the first one. This
tool looks at the release first and answers with one of two states:

- ``new``: the release holds none of the container files, so the image is to be published;
- ``complete``: the release holds all of them, and the tag in the registry still names the
  digest of the release's manifest. There is nothing left to do.

Everything else ends with an error. A release with only some of the files comes from a run
that broke off while it attached them. No later run can complete it, because the files of
two runs do not belong together, so a person has to decide. A tag in the registry that
names another image than the manifest is no longer the released image.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Collection, Sequence
from pathlib import Path

from tools.check_image_referrers import IMAGE_TYPES, ReferrerError, Registry

FILES = (
    "container-SHA256SUMS",
    "container-release-manifest.json",
    "image-provenance.sigstore.json",
    "image-referrers.json",
    "image-sbom.sigstore.json",
    "image-vex.openvex.json",
    "image.spdx.json",
)
"""Endings of the container files of a release, each behind ``synapse-channel-<tag>-``."""
MANIFEST_FILE = "container-release-manifest.json"
_TAG = re.compile(r"v[0-9]+\.[0-9]+\.[0-9]+(?:[.-][0-9A-Za-z.-]+)?")
_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


class ReleaseStateError(Exception):
    """Raised when a release neither needs its image nor holds it completely."""


def _recorded_digest(manifest: Path, tag: str) -> str:
    """Return the image digest that the release's manifest records for the tag."""
    try:
        document = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ReleaseStateError(f"the release's manifest cannot be read: {error}") from error
    image = document.get("image") if isinstance(document, dict) else None
    if not isinstance(image, dict) or image.get("tag") != tag:
        raise ReleaseStateError(f"the release's manifest is not about {tag}")
    digest = image.get("digest")
    if not isinstance(digest, str) or _DIGEST.fullmatch(digest) is None:
        raise ReleaseStateError("the release's manifest records no sha256 digest of the image")
    return digest


def _published_digest(registry: Registry, tag: str) -> str:
    """Return the digest of the image that the tag names in the registry."""
    status, body = registry.get(f"manifests/{tag}", IMAGE_TYPES)
    if status != 200:
        raise ReleaseStateError(f"the registry answered {status} for {registry.repository}:{tag}")
    return "sha256:" + hashlib.sha256(body).hexdigest()


def release_state(tag: str, assets: Collection[str], manifest: Path, registry: Registry) -> str:
    """Return whether the image of a release is still to be published.

    Parameters
    ----------
    tag : str
        Release tag, such as ``v1.2.3``.
    assets : Collection[str]
        Names of all files that the release holds.
    manifest : Path
        Where the release's container manifest was saved. It is read only when the release
        holds all container files.
    registry : Registry
        The image's registry and repository.

    Returns
    -------
    str
        ``"new"`` or ``"complete"``.

    Raises
    ------
    ReleaseStateError
        When the tag is malformed, some container files are missing, the manifest cannot be
        used, or the registry's tag names another image.
    ReferrerError
        When the registry cannot be reached.
    """
    if _TAG.fullmatch(tag) is None:
        raise ReleaseStateError(f"--tag must be vX.Y.Z, got {tag!r}")
    missing = [name for name in FILES if f"synapse-channel-{tag}-{name}" not in assets]
    if len(missing) == len(FILES):
        return "new"
    if missing:
        raise ReleaseStateError(
            f"release {tag} holds {len(FILES) - len(missing)} of its {len(FILES)} container "
            f"files and lacks {', '.join(missing)}; another run would sign the image anew and "
            "cannot complete the files of the first one"
        )
    recorded = _recorded_digest(manifest, tag)
    published = _published_digest(registry, tag)
    if recorded != published:
        raise ReleaseStateError(
            f"release {tag} records the image {recorded}, but {registry.repository}:{tag} "
            f"names {published} in the registry"
        )
    return "complete"


def main(argv: Sequence[str] | None = None) -> int:
    """Print the state of one release and append it to a step's output file.

    Parameters
    ----------
    argv : Sequence[str] | None, default=None
        Command-line arguments; ``sys.argv[1:]`` when not given.

    Returns
    -------
    int
        ``0`` when the state is ``new`` or ``complete``, ``1`` otherwise.
    """
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--tag", required=True, help="Release tag, vX.Y.Z.")
    parser.add_argument(
        "--assets", type=Path, required=True, help="File with the release's file names, one a line."
    )
    parser.add_argument(
        "--manifest", type=Path, required=True, help="The release's container manifest, if any."
    )
    parser.add_argument("--registry", required=True, help="Registry base URL.")
    parser.add_argument("--repository", required=True, help="Repository, e.g. owner/name.")
    parser.add_argument("--output", type=Path, required=True, help="Append state=<state> here.")
    args = parser.parse_args(argv)
    try:
        assets = args.assets.read_text(encoding="utf-8").splitlines()
        state = release_state(
            args.tag, assets, args.manifest, Registry(args.registry, args.repository)
        )
    except (OSError, ReferrerError, ReleaseStateError) as error:
        print(f"container release: {error}", file=sys.stderr)
        return 1
    with args.output.open("a", encoding="utf-8") as output:
        output.write(f"state={state}\n")
    meaning = {
        "new": "holds no container file yet; the image is to be published",
        "complete": "already holds its image and all container files; nothing is left to do",
    }
    print(f"release {args.tag} {meaning[state]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
