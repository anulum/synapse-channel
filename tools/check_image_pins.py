# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — compare every pinned container image with what its tag names now
"""Find container images whose pinned digest was left behind by their tag.

Dependabot renews the images of the Dockerfiles in the folders it is told. It reads neither
an image that a workflow names nor a feature of the development container, so such a pin
stays for as long as nobody looks. This tool reads every ``name[:tag]@sha256:…`` in the
tracked files, except in Markdown, and asks the image's registry which digest the tag names
now and when the pinned image was built. A pin without a tag is compared with ``latest``.

A pin is refused when its tag has moved on and the pinned image is older than the allowed
age or carries no date. A pin that could not be read is refused as well. The age leaves room
for the monthly updates. The date is that of the ``linux/amd64`` image. The tool reads
manifests and image configurations, without credentials, and nothing else.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from tools.check_image_referrers import INDEX, MANIFEST, ReferrerError, Registry

ROOT = Path(__file__).resolve().parents[1]
DOCKER_HUB = "registry-1.docker.io"
DEFAULT_MAX_AGE_DAYS = 45
"""Age in days up to which a pin may stay behind its tag."""
_ACCEPT = ", ".join(
    (
        INDEX,
        "application/vnd.docker.distribution.manifest.list.v2+json",
        MANIFEST,
        "application/vnd.docker.distribution.manifest.v2+json",
    )
)
_PIN = re.compile(
    r"(?P<name>[a-z0-9][a-z0-9._-]*(?::\d+(?=/))?(?:/[a-z0-9][a-z0-9._-]*)*)"
    r"(?::(?P<tag>\w[\w.-]*))?@(?P<digest>sha256:[0-9a-f]{64})"
)


class ImagePinError(Exception):
    """Raised when the pins or an answer about one of them cannot be read."""


@dataclass(frozen=True, order=True)
class Pin:
    """One image as the repository names it.

    Attributes
    ----------
    name : str
        Image name, with the host of its registry when it is not Docker Hub.
    tag : str
        Tag beside the digest, or ``latest`` when the pin names none.
    digest : str
        Pinned digest, ``sha256:<hex>``.
    """

    name: str
    tag: str
    digest: str

    def registry(self) -> Registry:
        """Return the registry and repository that hold this image.

        Returns
        -------
        Registry
            Client without credentials. A host on the loopback interface is asked
            over ``http``, as container engines do; every other over ``https``.
        """
        host, _, path = self.name.partition("/")
        if not path or not ("." in host or ":" in host):
            return Registry(f"https://{DOCKER_HUB}", self.name if path else f"library/{self.name}")
        scheme = "http" if host.partition(":")[0] == "127.0.0.1" else "https"
        return Registry(f"{scheme}://{host}", path)


@dataclass(frozen=True)
class Finding:
    """What the registry says about one pin.

    Attributes
    ----------
    moved : bool
        Whether the tag names another digest now.
    built : dt.date | None
        Day on which the pinned image was built, or ``None`` when it does not say.
    """

    moved: bool
    built: dt.date | None

    def refused(self, today: dt.date, max_age_days: int) -> bool:
        """Return whether the pin was left behind for too long.

        Parameters
        ----------
        today : dt.date
            Day to measure the age against.
        max_age_days : int
            Age up to which a pin may stay behind its tag.

        Returns
        -------
        bool
            True for a pin whose tag moved on and whose image is older or has no date.
        """
        return self.moved and (self.built is None or (today - self.built).days > max_age_days)


def pinned_images(root: Path) -> dict[Pin, list[str]]:
    """Return every pinned image in the tracked files and the places that name it.

    An empty search is refused: it has not shown that the images are current.

    Parameters
    ----------
    root : Path
        Root of the Git repository.

    Returns
    -------
    dict[Pin, list[str]]
        Pins in name order, each with its ``path:line`` places.

    Raises
    ------
    ImagePinError
        When Git cannot search the repository, or no file pins an image.
    """
    command = ["git", "grep", "-nIE", "@sha256:[0-9a-f]{64}", "--", ":!*.md"]
    search = subprocess.run(command, cwd=root, capture_output=True, text=True, check=False)
    # 1 is the answer of a search that found nothing
    if search.returncode not in (0, 1):
        raise ImagePinError(f"git cannot search {root}: {search.stderr.strip()}")
    found: dict[Pin, list[str]] = {}
    for line in search.stdout.splitlines():
        path, number, text = line.split(":", 2)
        for match in _PIN.finditer(text):
            pin = Pin(match["name"], match["tag"] or "latest", match["digest"])
            found.setdefault(pin, []).append(f"{path}:{number}")
    if not found:
        raise ImagePinError(f"no pinned image in {root}")
    return dict(sorted(found.items()))


def _read(registry: Registry, path: str) -> tuple[str, dict[str, object]]:
    """Return the digest and the content of one JSON document of the registry."""
    status, body = registry.get(path, _ACCEPT)
    if status != 200:
        raise ImagePinError(f"the registry answered {status} for {path}")
    try:
        value = json.loads(body)
    except ValueError as error:
        raise ImagePinError(f"{path} is not JSON: {error}") from error
    if not isinstance(value, dict):
        raise ImagePinError(f"{path} is not a JSON object")
    return "sha256:" + hashlib.sha256(body).hexdigest(), value


def _digest_of(value: object) -> str | None:
    """Return the digest that a descriptor names, if it is one."""
    digest = value.get("digest") if isinstance(value, dict) else None
    return digest if isinstance(digest, str) else None


def _for_linux_amd64(entry: object) -> bool:
    """Return whether an entry of an image index is the ``linux/amd64`` image."""
    platform = entry.get("platform") if isinstance(entry, dict) else None
    return isinstance(platform, dict) and (
        (platform.get("os"), platform.get("architecture")) == ("linux", "amd64")
    )


def _built(registry: Registry, manifest: dict[str, object]) -> dt.date | None:
    """Return the day on which the image of a manifest or index was built."""
    entries = manifest.get("manifests")
    if isinstance(entries, list):
        chosen = next((_digest_of(entry) for entry in entries if _for_linux_amd64(entry)), None)
        if chosen is None:
            return None
        _, manifest = _read(registry, f"manifests/{chosen}")
    config = _digest_of(manifest.get("config"))
    if config is None:
        return None
    _, content = _read(registry, f"blobs/{config}")
    try:
        return dt.date.fromisoformat(str(content.get("created"))[:10])
    except ValueError:
        return None


def inspect(pin: Pin) -> Finding:
    """Ask the registry of one pin what its tag names and when the image was built.

    A registry that cannot be reached, or asks for something else than a token, ends in
    the ``ReferrerError`` of its client.

    Parameters
    ----------
    pin : Pin
        Image to look up.

    Returns
    -------
    Finding
        Whether the tag moved on, and the build date of the pinned image.

    Raises
    ------
    ImagePinError
        When the registry does not hold the image or its tag, or answers with something
        that is not a manifest.
    """
    registry = pin.registry()
    current, _ = _read(registry, f"manifests/{pin.tag}")
    actual, pinned = _read(registry, f"manifests/{pin.digest}")
    if actual != pin.digest:
        raise ImagePinError(f"the registry answered with {actual} for {pin.digest}")
    return Finding(current != pin.digest, _built(registry, pinned))


def main(argv: Sequence[str] | None = None) -> int:
    """Compare every pinned image of a repository with its registry.

    Parameters
    ----------
    argv : Sequence[str] | None, default=None
        Command-line arguments; ``sys.argv[1:]`` when not given.

    Returns
    -------
    int
        ``0`` when no pin was left behind, ``1`` when one was, could not be read, or
        when the repository names no image at all.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=ROOT, help="Root of the repository.")
    parser.add_argument(
        "--max-age-days",
        type=int,
        default=DEFAULT_MAX_AGE_DAYS,
        help="Age up to which a pin may stay behind its tag (default: %(default)s).",
    )
    args = parser.parse_args(argv)
    today = dt.datetime.now(dt.UTC).date()
    refused = 0
    try:
        pins = pinned_images(args.root)
    except ImagePinError as error:
        print(f"image pins: {error}", file=sys.stderr)
        return 1
    for pin, places in pins.items():
        try:
            finding = inspect(pin)
        except (ImagePinError, ReferrerError) as error:
            state, refuse = f"unread: {error}", True
        else:
            refuse = finding.refused(today, args.max_age_days)
            state = f"{'behind its tag' if finding.moved else 'current'}, built {finding.built}"
        refused += refuse
        verdict = "REFUSED" if refuse else "ok"
        print(f"{verdict:8}{pin.name}:{pin.tag}@{pin.digest[:19]} {state} ({', '.join(places)})")
    print(f"image pins: {len(pins)} images, {refused} refused")
    return 1 if refused else 0


if __name__ == "__main__":
    raise SystemExit(main())
