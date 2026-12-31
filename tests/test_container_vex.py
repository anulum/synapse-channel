# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the container image's OpenVEX document stays well formed and true
"""Keep the container image's OpenVEX assessments well formed and true.

``.github/container-vex.openvex.json`` tells grype which findings in the image do not
affect it: those of CPython, of the Debian packages, and of the libraries compiled into
the wheels. A ``not_affected`` statement is only true while nothing the image runs uses
the vulnerable code, so these tests read the real source of ``synapse_channel`` and of
every runtime dependency the image installs, and fail the moment one of them starts to
use what a statement names. What only the image itself can show, such as a file that is
absent, is compared there by ``tools/image_contents.py`` in the ``docker`` workflow.
"""

from __future__ import annotations

import ast
import importlib.metadata
import json
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tools import image_contents

ROOT = Path(__file__).resolve().parents[1]
VEX = ROOT / ".github" / "container-vex.openvex.json"
CONTAINER_LOCK = ROOT / ".github" / "requirements" / "requirements-container.txt"
JUSTIFICATIONS = {
    "component_not_present",
    "vulnerable_code_not_present",
    "vulnerable_code_not_in_execute_path",
    "vulnerable_code_cannot_be_controlled_by_adversary",
    "inline_mitigations_already_exist",
}

# What each not_affected statement claims nothing in the image uses: modules that must
# not be imported, and attribute names that must not be referenced.
UNUSED: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    "CVE-2026-107784": (frozenset({"tarfile"}), frozenset()),
    "CVE-2026-115559": (frozenset({"imaplib"}), frozenset()),
    "CVE-2026-115791": (frozenset({"tarfile", "zipfile"}), frozenset()),
    "CVE-2026-16052": (frozenset({"http.cookies"}), frozenset()),
    "CVE-2026-19552": (frozenset(), frozenset({"get_server_certificate"})),
    "CVE-2026-119379": (frozenset(), frozenset({"enable_load_extension", "load_extension"})),
    "CVE-2026-120664": (frozenset(), frozenset({"set_verify", "set_info_callback"})),
    "CVE-2026-72896": (frozenset(), frozenset({"AESCCM"})),
    "CVE-2026-107495": (frozenset(), frozenset({"AESCCM"})),
    "CVE-2026-146837": (frozenset(), frozenset({"catopen"})),
}

# A library offers the name in this one file, which is no use of it.
OFFERED_IN = {"AESCCM": "cryptography/hazmat/primitives/ciphers/aead.py"}

# What the program's own text must not hold: words of SQL that reach a full-text index, and
# commands that it never starts. ``cryptography`` names its backend ``openssl``, and the program
# has a subcommand ``install``, so neither the dependencies nor that command are looked at.
# ``mount`` is also a noun, so it counts only where a shell would start it or behind a path.
UNUSED_SQL = {
    cve: ("fts3", "fts4", "fts5", "virtual table")
    for cve in (
        "CVE-2026-119373",
        "CVE-2026-119374",
        "CVE-2026-154739",
        "CVE-2026-154740",
        "CVE-2026-159452",
    )
}
_ACL_COMMANDS = ("cp", "mv", "sed", "tar", "useradd", "usermod")
_CPP_COMMANDS = ("apt", "apt-cache", "apt-cdrom", "apt-config", "apt-get", "apt-mark")
UNUSED_COMMANDS = {
    "CVE-2025-69720": ("infocmp",),
    "CVE-2026-54369": _ACL_COMMANDS,
    "CVE-2026-54370": _ACL_COMMANDS,
    "CVE-2026-76642": ("mount", "umount"),
    "CVE-2026-78408": ("nsenter",),
    "CVE-2026-78409": ("mount", "umount"),
    "CVE-2026-78410": ("mount", "umount"),
    "CVE-2026-95619": _CPP_COMMANDS,
    "CVE-2026-102010": _CPP_COMMANDS,
    "CVE-2026-120664": ("openssl",),
    "CVE-2026-72896": ("openssl",),
    "CVE-2026-107495": ("openssl",),
}
_NOUN = "mount"
_STARTED_NOUN = re.compile(rf"(?:^|[;&|({{`]|\b(?:sudo|exec|env)\s)\s*{_NOUN}(?![\w-])")

# Two lines of shell name such a command, and neither runs in the image: a hook for tmux moves its
# own log, and the lines for a person's shell read a file. The statements say so, and the image is
# compared for having no tmux.
STARTED_OUTSIDE_THE_IMAGE = {
    "shell_integration.py": [
        "CVE-2026-54369: names the command 'sed'",
        "CVE-2026-54370: names the command 'sed'",
    ],
    "terminal_label_tmux.py": [
        "CVE-2026-54369: names the command 'mv'",
        "CVE-2026-54370: names the command 'mv'",
    ],
}

# What the statement says of the image, as ``tools/image_contents.py`` compares it there.
SEEN_IN_THE_IMAGE = {
    "CVE-2026-9538": ("Archive/Tar.pm",),
    "CVE-2026-54369": ("libacl.so", "setfacl", "getfacl", "chacl", "tmux"),
    "CVE-2026-54370": ("libacl.so", "setfacl", "getfacl", "chacl", "tmux"),
    "CVE-2026-82560": ("Pod/Text.pm",),
    "CVE-2026-95619": ("libstdc++.so",),
    "CVE-2026-102010": ("libstdc++.so",),
    "CVE-2026-119586": ("sqlite3",),
    "CVE-2026-146838": ("C.utf8",),
    "CVE-2026-148636": ("CPAN/Meta/YAML.pm",),
    "CVE-2026-151128": ("Module/Load.pm",),
    "CVE-2026-151129": ("Module/Load.pm",),
}


def _document() -> dict[str, Any]:
    document = json.loads(VEX.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def _runtime_distributions() -> list[str]:
    """Return the distribution names the container's runtime lock installs."""
    names = re.findall(r"^([A-Za-z0-9_.-]+)==", CONTAINER_LOCK.read_text(encoding="utf-8"), re.M)
    assert names, "the container runtime lock lists no pinned distribution"
    return names


def _python_sources() -> Iterator[Path]:
    """Yield the image's Python sources: synapse_channel and its runtime dependencies."""
    yield from (ROOT / "src" / "synapse_channel").rglob("*.py")
    for name in _runtime_distributions():
        try:
            distribution = importlib.metadata.distribution(name)
        except importlib.metadata.PackageNotFoundError:
            # The image is Linux; the dev lock installs some of its closure (sqlcipher3)
            # only there, and the Linux lanes check the whole closure.
            assert sys.platform != "linux", f"{name} is in the image but not installed here"
            continue
        for entry in distribution.files or ():
            if entry.suffix == ".py":
                yield Path(str(distribution.locate_file(entry)))


def _references(source: Path) -> tuple[set[str], set[str]]:
    """Return the modules a file imports and the attribute and names it references."""
    tree = ast.parse(source.read_text(encoding="utf-8", errors="replace"), filename=str(source))
    modules: set[str] = set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            modules.add(node.module)
            modules.update(f"{node.module}.{alias.name}" for alias in node.names)
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.Name):
            names.add(node.id)
    return modules, names


def test_the_document_is_well_formed_openvex() -> None:
    """Every statement names one CVE, packages of the image and a valid status."""
    document = _document()
    assert document["@context"] == "https://openvex.dev/ns/v0.2.0"
    assert document["@id"].endswith("/.github/container-vex.openvex.json")
    assert isinstance(document["version"], int) and document["version"] >= 1
    for statement in document["statements"]:
        assert re.fullmatch(r"CVE-\d{4}-\d{4,}", statement["vulnerability"]["name"])
        products = [product["@id"] for product in statement["products"]]
        assert products == ["pkg:generic/python@3.15.3"] or all(
            re.fullmatch(
                r"pkg:deb/debian/(?:[a-z0-9.-]|%2B)+|pkg:generic/(openssl|sqlite)", product
            )
            for product in products
        )
        assert products
        assert len(products) == len(set(products))
        if statement["status"] == "not_affected":
            assert statement["justification"] in JUSTIFICATIONS
            assert statement["impact_statement"].strip()
        elif statement["status"] == "fixed":
            assert statement["status_notes"].startswith("CPython 3.15.3 ")
            assert "justification" not in statement
        else:
            assert statement["status"] == "affected"
            assert statement["action_statement"].strip()
            assert "justification" not in statement
    names = [statement["vulnerability"]["name"] for statement in document["statements"]]
    assert len(names) == len(set(names))


def test_every_not_affected_statement_names_what_nothing_uses() -> None:
    """The guarded lists and the document's not_affected statements are the same set."""
    not_affected = {
        statement["vulnerability"]["name"]
        for statement in _document()["statements"]
        if statement["status"] == "not_affected"
    }
    assert not_affected == {*UNUSED, *UNUSED_SQL, *UNUSED_COMMANDS, *SEEN_IN_THE_IMAGE}


def test_what_a_statement_says_of_the_image_is_compared_there() -> None:
    """The tool that looks into the image looks for each file and library that is named."""
    compared = {
        *image_contents.ABSENT_PERL_MODULES,
        *image_contents.ABSENT_COMMANDS,
        *image_contents.UNUSED_LIBRARIES,
        image_contents.ONLY_LOCALE,
    }
    named = {name for names in SEEN_IN_THE_IMAGE.values() for name in names}
    assert named == compared


def _texts(source: Path) -> tuple[set[str], set[str]]:
    """Return every text constant of a file, and those among them that are no description."""
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    described = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    texts = [
        (node.value, id(node) in described)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]
    return {text for text, _ in texts}, {text for text, description in texts if not description}


def _commands(text: str) -> set[str]:
    """Return the name of every program that ``text`` may start, alone or in a line of shell."""
    words = set(re.split(r"[\s;&|(){}<>`$\"'=,:]+", text))
    named = {word.rpartition("/")[2] for word in words} - {_NOUN}
    if _STARTED_NOUN.search(text) or any(word.endswith(f"/{_NOUN}") for word in words):
        named.add(_NOUN)
    return named


def _forbidden(source: Path) -> list[str]:
    """Return one line for each text that a statement says the program does not hold."""
    texts, active = _texts(source)
    lowered = [text.lower() for text in texts]
    started = set().union(*map(_commands, active))
    return [
        *(
            f"{cve}: a text holds {word!r}"
            for cve, words in UNUSED_SQL.items()
            for word in words
            if any(word in text for text in lowered)
        ),
        *(
            f"{cve}: names the command {command!r}"
            for cve, commands in UNUSED_COMMANDS.items()
            for command in commands
            if command in started
        ),
    ]


def test_the_program_names_no_full_text_index_and_no_command_marked_unused() -> None:
    """No text of ``synapse_channel`` reaches FTS5 or starts a command that a statement excludes."""
    package = ROOT / "src" / "synapse_channel"
    found = {
        path.relative_to(package).as_posix(): _forbidden(path) for path in package.rglob("*.py")
    }
    assert len(found) > 1
    assert {name: lines for name, lines in found.items() if lines} == STARTED_OUTSIDE_THE_IMAGE


def test_the_text_check_sees_an_index(tmp_path: Path) -> None:
    """A planted index is reported, so a clean result means clean."""
    planted = tmp_path / "planted.py"
    planted.write_text("SQL = 'CREATE VIRTUAL TABLE x USING Fts5(body)'\n", encoding="utf-8")
    assert {line.split(":")[0] for line in _forbidden(planted)} == {*UNUSED_SQL}


@pytest.mark.parametrize(
    ("source", "command"),
    [
        ("['nsenter', '-t', '1']", "nsenter"),
        ("['/usr/bin/nsenter', '-t', '1']", "nsenter"),
        ("'infocmp -x'", "infocmp"),
        ("'cp -a /a /b'", "cp"),
        ("'test -d /a && /bin/tar xf /b'", "tar"),
        ("f'{first}; openssl version'", "openssl"),
        ("'$(apt-cdrom ident)'", "apt-cdrom"),
        ("['mount', '/dev/sda1']", "mount"),
        ("['/usr/bin/mount', '-a']", "mount"),
        ("'true; mount -a'", "mount"),
        ("'sudo mount -a'", "mount"),
        ("'umount /mnt'", "umount"),
    ],
)
def test_the_text_check_sees_a_command(tmp_path: Path, source: str, command: str) -> None:
    """A name alone, a path and a line of shell are seen."""
    planted = tmp_path / "planted.py"
    planted.write_text(f"first = 'x'\nCOMMAND = {source}\n", encoding="utf-8")
    assert {line.split(": ")[1] for line in _forbidden(planted)} == {
        f"names the command {command!r}"
    }


def test_the_text_check_passes_over_a_description_and_a_noun(tmp_path: Path) -> None:
    """A docstring starts nothing, and neither does a message about a mount."""
    planted = tmp_path / "planted.py"
    planted.write_text(
        '"""Run cp and tar."""\nTEXT = ("invalid mount path", "mount-point", "/proc/mounts")\n',
        encoding="utf-8",
    )
    assert _forbidden(planted) == []


def test_nothing_the_image_runs_uses_a_module_marked_not_affected() -> None:
    """synapse_channel and its runtime dependencies import none of the named modules."""
    found: list[str] = []
    offered: set[str] = set()
    sources = list(_python_sources())
    assert any("websockets" in str(path) for path in sources)
    for source in sources:
        modules, names = _references(source)
        for cve, (unused_modules, unused_names) in UNUSED.items():
            for module in unused_modules:
                if any(name == module or name.startswith(module + ".") for name in modules):
                    found.append(f"{cve}: {source} imports {module}")
            for name in unused_names & names:
                if name in OFFERED_IN and source.as_posix().endswith(f"/{OFFERED_IN[name]}"):
                    offered.add(name)
                else:
                    found.append(f"{cve}: {source} references {name}")
    assert found == []
    assert offered == set(OFFERED_IN), "a library no longer offers a name where the table says"


def test_the_reference_check_sees_an_import_and_an_attribute(tmp_path: Path) -> None:
    """The scanner reports a planted import and attribute use, so a clean result means clean."""
    planted = tmp_path / "planted.py"
    planted.write_text(
        "import tarfile\nfrom http import cookies\nimport ssl\n"
        "ssl.get_server_certificate(('h', 1))\n",
        encoding="utf-8",
    )
    modules, names = _references(planted)
    assert {"tarfile", "http", "http.cookies", "ssl"} <= modules
    assert "get_server_certificate" in names
