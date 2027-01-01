#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — verify installed Pi dependency bytes after shrinkwrap replay
"""Restore reviewed Pi dependency bytes after the vendor shrinkwrap is replayed."""

from __future__ import annotations

import argparse
import base64
import gzip
import hashlib
import io
import json
import os
import shutil
import sys
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.https_fetch import read_https

LIMIT = 2 * 1024 * 1024
MAX_MEMBERS = 1024


@dataclass(frozen=True)
class DependencyPin:
    """Identify a reviewed registry artifact and its bounded installed contents.

    Parameters
    ----------
    name : str
        Reviewed npm package name, selected from the source-controlled pins.
    version : str
        Exact reviewed package version.
    unpacked_limit : int
        Maximum aggregate regular-file bytes, separate from tar metadata.
    inside : str, optional
        Package of the host that holds its own copy; empty for the copy that
        the whole host shares.
    """

    name: str
    version: str
    unpacked_limit: int
    inside: str = ""

    @property
    def tarball(self) -> str:
        """Return the fixed registry HTTPS URL for this exact release."""
        return f"https://registry.npmjs.org/{self.name}/-/{self.name}-{self.version}.tgz"

    @property
    def relative(self) -> str:
        """Return the admitted vendor's nested dependency location."""
        holders = ("@earendil-works/pi-coding-agent", self.inside, self.name)
        return "/".join(f"node_modules/{holder}" for holder in holders if holder)


PINS = {
    "brace-expansion": DependencyPin("brace-expansion", "5.1.6", LIMIT),
    "cross-spawn": DependencyPin("cross-spawn", "7.1.2", LIMIT),
    "https-proxy-agent": DependencyPin("https-proxy-agent", "7.0.7", LIMIT),
    "minimatch": DependencyPin("minimatch", "11.0.33", LIMIT),
    "proxy-agent-negotiate": DependencyPin("proxy-agent-negotiate", "1.1.1", LIMIT),
    "semver": DependencyPin("semver", "7.8.6", LIMIT),
    "undici": DependencyPin("undici", "8.14.1", 4 * 1024 * 1024),
    "ws": DependencyPin("ws", "8.23.4", LIMIT),
    "pi-ai/agent-base": DependencyPin("agent-base", "9.0.1", LIMIT, "@earendil-works/pi-ai"),
    "pi-ai/https-proxy-agent": DependencyPin(
        "https-proxy-agent", "9.1.2", LIMIT, "@earendil-works/pi-ai"
    ),
}


def _member_path(member: tarfile.TarInfo) -> Path | None:
    """Refuse escaping or special archive entries before interpreting their bytes."""
    path = PurePosixPath(member.name)
    if path.is_absolute() or not path.parts or path.parts[0] != "package":
        raise ValueError("Pi dependency archive has an unexpected package path")
    if (
        ".." in path.parts
        or "\\" in member.name
        or ":" in member.name
        or not (member.isfile() or member.isdir())
    ):
        raise ValueError("Pi dependency archive contains a link or unsafe path")
    if member.isdir():
        return None
    return Path(*path.parts[1:])


def _archive_files(payload: bytes, pin: DependencyPin) -> dict[Path, bytes]:
    """Read an authenticated package within member-count and total unpacked bounds.

    An archive may name one file twice, as npm does for a package whose entry point is
    written ``./dist/index.js``. Two copies with the same bytes leave nothing to choose;
    two different ones are refused.
    """
    expanded_limit = pin.unpacked_limit + MAX_MEMBERS * 1024
    with gzip.GzipFile(fileobj=io.BytesIO(payload)) as compressed:
        expanded = compressed.read(expanded_limit + 1)
    if len(expanded) > expanded_limit:
        raise ValueError("Pi dependency archive exceeds the expanded archive limit")
    files: dict[Path, bytes] = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(expanded), mode="r:") as bundle:
        for index, member in enumerate(bundle, 1):
            if index > MAX_MEMBERS:
                raise ValueError("Pi dependency archive exceeds the member limit")
            relative = _member_path(member)
            if relative is None:
                continue
            if relative == Path(".") or member.size > pin.unpacked_limit:
                raise ValueError("Pi dependency archive has an oversized or unnamed file")
            member_file = bundle.extractfile(member)
            if member_file is None:
                raise ValueError("Pi dependency archive file cannot be read")
            with member_file:
                data = member_file.read(pin.unpacked_limit + 1)
            if files.setdefault(relative, data) != data:
                raise ValueError("Pi dependency archive has two different copies of a file")
            total += len(data)
            if total > pin.unpacked_limit:
                raise ValueError("Pi dependency archive exceeds the unpacked byte limit")
    manifest = json.loads(files[Path("package.json")])
    if (
        not isinstance(manifest, dict)
        or manifest.get("name") != pin.name
        or manifest.get("version") != pin.version
    ):
        raise ValueError("Pi dependency archive has a different package identity")
    return files


def _replace_directory(target: Path, files: dict[Path, bytes]) -> None:
    """Replace one package, retaining its backup if a concurrent change blocks rollback."""
    directory = Path(tempfile.mkdtemp(prefix=".synapse-pin-", dir=target.parent))
    staging = directory / "replacement"
    original = directory / "original"
    replaced = False
    try:
        staging.mkdir()
        for name, data in files.items():
            destination = staging / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
        os.rename(target, original)
        try:
            os.rename(staging, target)
        except BaseException:
            os.rename(original, target)
            raise
        replaced = True
    finally:
        if replaced or not original.exists():
            shutil.rmtree(directory)


def _installed_files_match(target: Path, files: dict[Path, bytes]) -> bool:
    """Require exact ordinary installed files without accepting hidden links or devices."""
    entries = list(target.rglob("*"))
    ordinary = all(not path.is_symlink() and (path.is_file() or path.is_dir()) for path in entries)
    installed = {path.relative_to(target) for path in entries if path.is_file()}
    return (
        ordinary
        and installed == set(files)
        and all((target / name).read_bytes() == data for name, data in files.items())
    )


def _locked_sha512(root: Path, pin: DependencyPin) -> bytes:
    """Read the reviewed lock digest for one installed Pi dependency."""
    lock = json.loads((root / "integrations/pi/package-lock.json").read_text())
    entry = lock["packages"][pin.relative]
    if entry["version"] != pin.version or entry["resolved"] != pin.tarball:
        raise ValueError(f"Pi {pin.name} pin requires a reviewed version and registry URL")
    integrity = entry["integrity"]
    if not isinstance(integrity, str) or not integrity.startswith("sha512-"):
        raise ValueError("Pi dependency pin is missing SHA-512 integrity")
    expected = base64.b64decode(integrity[7:], validate=True)
    if len(expected) != 64:
        raise ValueError("Pi dependency pin has malformed SHA-512 integrity")
    return expected


def _read_pinned_archive(pin: DependencyPin, archive: Path | None, expected: bytes) -> bytes:
    """Load a local or registry archive and require the locked SHA-512 digest."""
    if archive is None:
        # The URL is a fixed HTTPS registry URL; bytes must match the reviewed lock.
        payload = read_https(pin.tarball, limit=LIMIT, timeout=30)
    else:
        with archive.open("rb") as source:
            payload = source.read(LIMIT + 1)
    if len(payload) > LIMIT or hashlib.sha512(payload).digest() != expected:
        raise ValueError("Pi dependency archive does not match the locked SHA-512 digest")
    return payload


def _require_installed_package(target: Path) -> None:
    """Refuse a missing, linked, or escaped installed package directory."""
    if not target.is_dir() or target.is_symlink() or target.parent.resolve() != target.parent:
        raise ValueError("Pi dependency target must be an installed ordinary package directory")


def synchronize(
    root: Path, archive: Path | None = None, *, dependency: str = "brace-expansion"
) -> None:
    """Verify one reviewed dependency and replace only its installed directory.

    The Python entry defaults to the original brace-expansion contract. The
    operator CLI verifies every reviewed dependency unless one is selected.
    Verify while Pi and other installers are stopped. Publication uses two
    renames, so the target can be temporarily absent. A blocked rollback
    retains the original beneath its ``.synapse-pin-`` recovery directory.

    Parameters
    ----------
    root : Path
        Repository root containing the Pi lock and installed dependency tree.
    archive : Path or None, optional
        Local registry archive verified against the lock, or a registry fetch.
    dependency : str, optional
        Reviewed dependency name; defaults to the original brace-expansion pin.

    Raises
    ------
    ValueError
        The reviewed identity, digest, archive bounds or installed path is invalid.
    KeyError
        The dependency or its required lock entry is absent.
    OSError
        Reading or replacement fails. A blocked rollback preserves its backup.
    """
    pin = PINS[dependency]
    root = root.resolve()
    expected = _locked_sha512(root, pin)
    payload = _read_pinned_archive(pin, archive, expected)
    files = _archive_files(payload, pin)
    target = root / "integrations/pi" / pin.relative
    _require_installed_package(target)
    if _installed_files_match(target, files):
        return
    _replace_directory(target, files)


def _versions_beside_the_lock(root: Path) -> list[str]:
    """Name every installed package whose version differs from its outer lock entry.

    The vendor's shrinkwrap can install another version than the lock names, and
    npm does not say so. Such a package needs a pin of its own.
    """
    directory = root / "integrations/pi"
    lock = json.loads((directory / "package-lock.json").read_text(encoding="utf-8"))
    different = []
    for relative, entry in lock["packages"].items():
        manifest = directory / relative / "package.json"
        if not relative or not manifest.is_file():
            continue
        installed = json.loads(manifest.read_text(encoding="utf-8")).get("version")
        if installed != entry.get("version"):
            name = relative.rpartition("node_modules/")[2]
            different.append(f"{name} {installed} instead of {entry.get('version')}")
    return different


def main() -> int:
    """Check installed bytes after npm ci, refusing unreviewed archive inputs."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--archive", type=Path, help="Use a digest-verified local registry archive")
    parser.add_argument("--dependency", choices=["all", *PINS], default="all")
    args = parser.parse_args()
    if args.archive is not None and args.dependency == "all":
        parser.error("--archive requires one explicit --dependency")
    selected = list(PINS) if args.dependency == "all" else [args.dependency]
    try:
        for dependency in selected:
            synchronize(args.root, args.archive, dependency=dependency)
        if args.dependency == "all" and (different := _versions_beside_the_lock(args.root)):
            raise ValueError(f"installed packages differ from the lock: {', '.join(different)}")
    except (OSError, ValueError, KeyError, tarfile.TarError) as error:
        print(f"Pi dependency pin refused: {error}", file=sys.stderr)
        return 1
    verified = ", ".join(f"{PINS[name].name} {PINS[name].version}" for name in selected)
    print(f"Pi installed dependency bytes verified: {verified}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
