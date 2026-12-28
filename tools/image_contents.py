# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — say what the container image holds that a scan of its packages does not show
"""Read two things from inside the container image that a vulnerability scan cannot tell.

The file runs on the interpreter of the image and needs nothing beside it::

    docker run --rm --network none --user 0 \\
        --volume "$PWD/tools/image_contents.py:/image_contents.py:ro" \\
        --entrypoint python synapse-channel:scan -I /image_contents.py libraries

``libraries`` prints a CycloneDX document that names the SQLite and the OpenSSL compiled into the
wheels ``sqlcipher3`` and ``cryptography``. A scanner lists packages, and these two are none, so it
passes over them; given this document it judges them by name and version.

``claims`` compares the files of the image with what ``.github/container-vex.openvex.json`` says
about them: which Perl modules and commands are absent, that no file can raise the rights of its
caller, that no user may mount anything, that there is no locale but ``C.utf8``, that no
compiled library but those of apt needs ``libstdc++`` or ``libacl``, and that the program loads
neither. It names every difference and exits with 1. A file or a folder that it cannot read counts
as one, so it runs as the administrator of the image.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import stat
import sys
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

ABSENT_PERL_MODULES = (
    "Archive/Tar.pm",
    "CPAN/Meta/YAML.pm",
    "Module/Load.pm",
    "Pod/Text.pm",
)
ABSENT_COMMANDS = ("chacl", "getfacl", "setfacl", "sqlite3", "tmux")
COMMAND_FOLDERS = ("bin", "sbin", "usr/bin", "usr/sbin", "usr/local/bin", "usr/local/sbin")
COMPILED_MODULES = (
    "_cffi_backend",
    "_hashlib",
    "_sqlite3",
    "_ssl",
    "cryptography.hazmat.bindings._rust",
    "sqlcipher3.dbapi2",
    "synapse_channel.cli",
    "websockets.speedups",
)
UNUSED_LIBRARIES = ("libacl.so", "libstdc++.so")
LIBRARIES_OF_APT = ("libapt-pkg.so", "libapt-private.so")
ONLY_LOCALE = "C.utf8"
_OPENSSL = re.compile(r"OpenSSL (\d+\.\d+\.\d+)")


def bundled_libraries() -> dict[str, list[tuple[str, str]]]:
    """Return, for each wheel that carries libraries of its own, their names and versions."""
    dbapi2 = importlib.import_module("sqlcipher3.dbapi2")
    connection = dbapi2.connect(":memory:")
    try:
        connection.execute("PRAGMA key = 'the provider is named only once a key is set'")
        provider = str(connection.execute("PRAGMA cipher_provider_version").fetchone()[0])
    finally:
        connection.close()
    backend = importlib.import_module("cryptography.hazmat.backends.openssl.backend").backend
    return {
        "sqlcipher3": [
            ("openssl", openssl_version(provider)),
            ("sqlite", str(dbapi2.sqlite_version)),
        ],
        "cryptography": [("openssl", openssl_version(backend.openssl_version_text()))],
    }


def openssl_version(text: str) -> str:
    """Return the version in a text such as ``OpenSSL 3.5.10 1 Dec 2026``, or refuse the text."""
    found = _OPENSSL.match(text)
    if found is None:
        raise ValueError(f"not a version of OpenSSL: {text!r}")
    return found.group(1)


def library_document(libraries: dict[str, list[tuple[str, str]]]) -> dict[str, object]:
    """Return the CycloneDX document that lets a scanner judge ``libraries``."""
    components = [
        {
            "type": "library",
            "bom-ref": f"{wheel}/{name}",
            "name": name,
            "version": version,
            "description": f"compiled into the wheel {wheel}",
            "cpe": f"cpe:2.3:a:{name}:{name}:{version}:*:*:*:*:*:*:*",
            "purl": f"pkg:generic/{name}@{version}",
        }
        for wheel, contents in sorted(libraries.items())
        for name, version in contents
    ]
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "version": 1,
        "metadata": {"component": {"type": "container", "name": "synapse-channel"}},
        "components": components,
    }


def _files(root: Path, unread: Callable[[OSError], None]) -> Iterator[Path]:
    """Yield the regular files on the file system of ``root``, and report what stays unread."""
    device = root.stat().st_dev
    for folder, folders, names in os.walk(root, onerror=unread):
        here = Path(folder)
        folders[:] = [name for name in folders if (here / name).lstat().st_dev == device]
        for name in names:
            if stat.S_ISREG((here / name).lstat().st_mode):
                yield here / name


def _unused_library_in(path: Path) -> str | None:
    """Return the first unused library that the compiled library ``path`` needs, or nothing.

    An ELF file keeps the name of each library it needs as a text that ends with a zero byte and
    follows another one.
    """
    if ".so" not in path.name or path.name.startswith(UNUSED_LIBRARIES + LIBRARIES_OF_APT):
        return None
    content = path.read_bytes()
    if not content.startswith(b"\x7fELF"):
        return None
    return next((name for name in UNUSED_LIBRARIES if b"\0" + name.encode() in content), None)


def _contradictions_of(path: Path) -> Iterator[str]:
    """Yield what one regular file of the image has that the assessments say no file has."""
    if path.as_posix().endswith(tuple(f"/{module}" for module in ABSENT_PERL_MODULES)):
        yield "a Perl module that the image is said not to hold"
    if path.lstat().st_mode & (stat.S_ISUID | stat.S_ISGID):
        yield "raises the rights of its caller"
    try:
        needed = _unused_library_in(path)
    except OSError:
        yield "cannot be read, so nobody knows what it needs"
    else:
        if needed is not None:
            yield f"needs {needed}, which only apt is said to load"


def broken_file_claims(root: Path) -> list[str]:
    """Return one line for each file under ``root`` that contradicts an assessment."""
    broken: list[str] = []

    def unread(error: OSError) -> None:
        name = Path(error.filename).relative_to(root).as_posix()
        broken.append(f"{name}: cannot be read, so nothing is known about its files")

    for path in _files(root, unread):
        name = path.relative_to(root).as_posix()
        broken.extend(f"{name}: {said}" for said in _contradictions_of(path))
    for folder in COMMAND_FOLDERS:
        for command in ABSENT_COMMANDS:
            if (root / folder / command).exists():
                broken.append(f"{folder}/{command}: a command that the image is said not to hold")
    mounts = root / "etc" / "fstab"
    for line in mounts.read_text(encoding="utf-8").splitlines() if mounts.exists() else ():
        if line.strip() and not line.lstrip().startswith("#"):
            broken.append(f"etc/fstab: names a mount: {line.strip()}")
    locales = root / "usr" / "lib" / "locale"
    for entry in sorted(locales.iterdir()) if locales.exists() else ():
        if entry.name != ONLY_LOCALE:
            broken.append(f"usr/lib/locale/{entry.name}: a locale other than {ONLY_LOCALE}")
    return broken


def broken_library_claims(memory_map: str) -> list[str]:
    """Return one line for each library in ``memory_map`` that the program is said not to load."""
    loaded = {fields[5] for fields in map(str.split, memory_map.splitlines()) if len(fields) > 5}
    return [
        f"{path}: a library that the program is said not to load"
        for path in sorted(loaded)
        if Path(path).name.startswith(UNUSED_LIBRARIES)
    ]


def _program_memory_map() -> str:
    """Load every compiled module of the program and return the process's memory map."""
    for module in COMPILED_MODULES:
        importlib.import_module(module)
    return Path("/proc/self/maps").read_text(encoding="utf-8")


def main(argv: Sequence[str] | None = None) -> int:
    """Print the libraries inside the wheels, or check what the assessments say of the image."""
    parser = argparse.ArgumentParser(description="Read what a scan of the image does not show.")
    parser.add_argument("what", choices=("libraries", "claims"))
    parser.add_argument("--root", type=Path, default=Path("/"), help="the image's root folder")
    arguments = parser.parse_args(argv)
    if arguments.what == "libraries":
        print(json.dumps(library_document(bundled_libraries()), indent=2))
        return 0
    broken = broken_file_claims(arguments.root) + broken_library_claims(_program_memory_map())
    for line in broken:
        print(line)
    print(f"image contents: {len(broken)} contradiction(s) of the assessments")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
