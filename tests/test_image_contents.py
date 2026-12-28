# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests of the look into the container image
"""The tool runs as in the image, on the real interpreter, over small trees of real files."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from tools.image_contents import (
    ABSENT_COMMANDS,
    ABSENT_PERL_MODULES,
    broken_file_claims,
    broken_library_claims,
    openssl_version,
)

from _platform_caps import requires_linux, requires_posix_mode_bits
from hang_guard import HANG_GUARD_SECONDS

TOOL = Path(__file__).resolve().parents[1] / "tools" / "image_contents.py"


def _run(*arguments: str) -> subprocess.CompletedProcess[str]:
    """Run the tool as the workflow does: alone, on an isolated interpreter."""
    return subprocess.run(
        [sys.executable, "-I", str(TOOL), *arguments],
        capture_output=True,
        text=True,
        check=False,
        timeout=HANG_GUARD_SECONDS,
    )


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """Return a tree that keeps every claim, with neighbours that must not be reported."""
    for name in (
        "etc/fstab",
        "usr/bin/perl",
        "usr/bin/mount",
        "usr/lib/locale/C.utf8/LC_CTYPE",
        "usr/lib/perl-base/Load.pm",
        "usr/lib/perl-base/Archive-Tar.pm",
        "usr/share/doc/sqlite3",
    ):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("# a comment\n\n", encoding="utf-8")
    for name, needs in (
        ("libapt-pkg.so.7.0.0", "libstdc++.so.6"),
        ("libstdc++.so.6.0.33", "libstdc++.so.6"),
        ("libother.so.1", "libc.so.6"),
        ("tar", "libacl.so.1"),
    ):
        (tmp_path / "usr/lib" / name).write_bytes(b"\x7fELF\0" + needs.encode() + b"\0")
    (tmp_path / "usr/lib/libtext.so").write_text("GROUP ( \0libstdc++.so )\n", encoding="utf-8")
    return tmp_path


def _file(root: Path, name: str, text: str = "") -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_a_tree_that_keeps_every_claim_is_silent(root: Path) -> None:
    """Neither a similar name, a comment in fstab nor a library of apt is a contradiction."""
    assert broken_file_claims(root) == []


def test_a_tree_without_fstab_and_locales_is_silent(tmp_path: Path) -> None:
    """An image without the two files keeps the claims as well."""
    assert broken_file_claims(tmp_path) == []


@pytest.mark.parametrize(
    ("name", "text", "said"),
    [
        *(
            (f"usr/share/perl5/{module}", "", "a Perl module that the image is said not to hold")
            for module in ABSENT_PERL_MODULES
        ),
        *(
            (f"usr/bin/{command}", "", "a command that the image is said not to hold")
            for command in ABSENT_COMMANDS
        ),
        ("etc/fstab", "/a /b none bind,user 0 0\n", "names a mount: /a /b none bind,user 0 0"),
        ("usr/lib/locale/yi_US/LC_CTYPE", "", "a locale other than C.utf8"),
        ("usr/lib/locale/C.CP1255/LC_CTYPE", "", "a locale other than C.utf8"),
        ("usr/local/lib/_new.so", "\x7fELF\0libacl.so.1\0", "needs libacl.so, which only apt is"),
        ("opt/x/libnew.so.2", "\x7fELF\0libstdc++.so.6\0", "needs libstdc++.so, which only apt"),
    ],
)
def test_a_file_that_contradicts_an_assessment_is_named(
    root: Path, name: str, text: str, said: str
) -> None:
    """Each planted file gives exactly one line."""
    _file(root, name, text)
    (line,) = broken_file_claims(root)
    assert said in line
    assert name.startswith(line.split(":")[0])


@requires_posix_mode_bits
@pytest.mark.parametrize("mode", [0o4755, 0o2755])
def test_a_program_that_raises_rights_is_named(root: Path, mode: int) -> None:
    """Either bit is enough."""
    (root / "usr/bin/mount").chmod(mode)
    assert broken_file_claims(root) == ["usr/bin/mount: raises the rights of its caller"]


@requires_posix_mode_bits
def test_a_folder_that_cannot_be_read_is_named(root: Path) -> None:
    """What the tool did not see is no proof that a file is absent."""
    hidden = _file(root, "root/hidden/Module/Load.pm").parents[1]
    hidden.chmod(0)
    try:
        (line,) = broken_file_claims(root)
    finally:
        hidden.chmod(0o700)
    assert line in {
        "root/hidden: cannot be read, so nothing is known about its files",
        # The administrator of a machine reads the folder all the same.
        "root/hidden/Module/Load.pm: a Perl module that the image is said not to hold",
    }


@requires_posix_mode_bits
def test_a_library_that_cannot_be_read_is_named(root: Path) -> None:
    """The administrator of a machine reads it all the same and finds what it needs."""
    library = root / "usr/lib/_hidden.so"
    library.write_bytes(b"\x7fELF\0libacl.so.1\0")
    library.chmod(0)
    (line,) = broken_file_claims(root)
    assert line in {
        "usr/lib/_hidden.so: cannot be read, so nobody knows what it needs",
        "usr/lib/_hidden.so: needs libacl.so, which only apt is said to load",
    }


def test_a_loaded_library_is_named_once() -> None:
    """A map names a library for each of its parts, and some parts have no file."""
    memory_map = (
        "7f00-7f01 r--p 00000000 08:01 11 /usr/lib/libstdc++.so.6.0.33\n"
        "7f01-7f02 r-xp 00001000 08:01 11 /usr/lib/libstdc++.so.6.0.33\n"
        "7f02-7f03 rw-p 00000000 00:00 0\n"
        "7f03-7f04 r--p 00000000 08:01 12 /usr/lib/libc.so.6\n"
    )
    assert broken_library_claims(memory_map) == [
        "/usr/lib/libstdc++.so.6.0.33: a library that the program is said not to load"
    ]


@requires_linux
def test_the_wheels_of_this_machine_are_named_with_their_libraries() -> None:
    """The document has one component for each library, with the names a scanner looks for."""
    completed = _run("libraries")
    assert completed.returncode == 0, completed.stderr
    document = json.loads(completed.stdout)
    assert (document["bomFormat"], document["specVersion"]) == ("CycloneDX", "1.6")
    components = {entry["bom-ref"]: entry for entry in document["components"]}
    assert set(components) == {"cryptography/openssl", "sqlcipher3/openssl", "sqlcipher3/sqlite"}
    for entry in components.values():
        name, version = entry["name"], entry["version"]
        assert re.fullmatch(r"\d+\.\d+\.\d+", version)
        assert entry["purl"] == f"pkg:generic/{name}@{version}"
        assert entry["cpe"] == f"cpe:2.3:a:{name}:{name}:{version}:*:*:*:*:*:*:*"


@requires_linux
@pytest.mark.parametrize(
    ("change", "code", "count"),
    [
        (lambda root: None, 0, 0),
        (lambda root: _file(root, "usr/bin/sqlite3"), 1, 1),
    ],
)
def test_the_command_loads_the_program_and_counts_the_contradictions(
    root: Path, change: Callable[[Path], object], code: int, count: int
) -> None:
    """It ends with 1 when the tree contradicts a statement, and says how often."""
    change(root)
    completed = _run("claims", "--root", str(root))
    assert completed.returncode == code, completed.stderr
    last = completed.stdout.splitlines()[-1]
    assert last == f"image contents: {count} contradiction(s) of the assessments"


def test_a_version_that_cannot_be_read_is_refused() -> None:
    """A changed wording ends the tool and gives no wrong version."""
    assert openssl_version("OpenSSL 3.5.10 1 Dec 2026") == "3.5.10"
    with pytest.raises(ValueError, match=re.escape("not a version of OpenSSL: 'LibreSSL 4.1.0'")):
        openssl_version("LibreSSL 4.1.0")
