# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — installed Pi dependency pin CLI regressions
"""Exercise archive identity, integrity and path refusal through the public CLI."""

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
from collections.abc import Mapping
from pathlib import Path

import pytest
from tools.sync_pi_dependency_pins import LIMIT

from hang_guard import HANG_GUARD_SECONDS
from https_site_support import Answer, PublicSites

SCRIPT = Path(__file__).resolve().parent.parent / "tools/sync_pi_dependency_pins.py"
RELATIVE = "node_modules/@earendil-works/pi-coding-agent/node_modules/"
VERSIONS = {
    "brace-expansion": "5.1.6",
    "cross-spawn": "7.1.2",
    "https-proxy-agent": "7.0.7",
    "minimatch": "11.0.33",
    "proxy-agent-negotiate": "1.1.1",
    "semver": "7.8.6",
    "undici": "8.14.1",
    "ws": "8.23.4",
    "pi-ai/agent-base": "9.0.1",
    "pi-ai/https-proxy-agent": "9.1.2",
}
SHRINKWRAPPED = {
    "brace-expansion": "5.0.9",
    "cross-spawn": "7.0.6",
    "https-proxy-agent": "7.0.6",
    "minimatch": "10.2.6",
    "proxy-agent-negotiate": "1.1.0",
    "semver": "7.8.5",
    "undici": "8.10.2",
    "ws": "8.21.0",
    "pi-ai/agent-base": "9.0.0",
    "pi-ai/https-proxy-agent": "9.1.0",
}


def _place(dependency: str) -> tuple[str, str]:
    """Return the package name of a pin and the folder in which the host keeps it."""
    holder, _, name = dependency.rpartition("/")
    inside = f"@earendil-works/{holder}/node_modules/" if holder else ""
    return name, RELATIVE + inside + name


def _fixture(
    root: Path,
    *,
    version: str | None = None,
    unsafe: str = "",
    dependency: str = "brace-expansion",
    content: bytes = b"export default 'reviewed';\n",
) -> tuple[Path, Path]:
    """Create a real registry-shaped archive and an existing installed package."""
    package, relative = _place(dependency)
    archive = root / "registry.tgz"
    with tarfile.open(archive, "w:gz") as bundle:
        for name, data in {
            "package/package.json": json.dumps(
                {"name": package, "version": version or VERSIONS[dependency]}
            ).encode(),
            "package/index.js": content,
        }.items():
            member = tarfile.TarInfo(name)
            member.size = len(data)
            bundle.addfile(member, io.BytesIO(data))
        if unsafe:
            paths = {
                "parent": "package/../../escape",
                "backslash": "package/folder\\..\\..\\escape",
                "drive": "package/C:/escape",
                "link": "package/link",
                "absolute": "/package/escape",
                "prefix": "foreign/escape",
                "duplicate": "package/index.js",
                "dotted-duplicate": "package/./index.js",
                "root-file": "package",
                "directory": "package/lib",
            }
            member = tarfile.TarInfo(paths[unsafe])
            if unsafe == "link":
                member.type = tarfile.SYMTYPE
                member.linkname = "../../outside"
            if unsafe == "directory":
                member.type = tarfile.DIRTYPE
            bundle.addfile(member)
    directory = root / "integrations/pi"
    target = directory / relative
    target.mkdir(parents=True)
    previous = SHRINKWRAPPED[dependency]
    (target / "package.json").write_text(json.dumps({"name": package, "version": previous}))
    (target / "index.js").write_bytes(b"original package bytes\n")
    (target.parent / "unrelated-package.txt").write_bytes(b"preserve\n")
    lock = {
        "packages": {
            relative: {
                "version": VERSIONS[dependency],
                "resolved": (
                    f"https://registry.npmjs.org/{package}/-/{package}-{VERSIONS[dependency]}.tgz"
                ),
                "integrity": "sha512-"
                + base64.b64encode(hashlib.sha512(archive.read_bytes()).digest()).decode(),
            }
        }
    }
    (directory / "package-lock.json").write_text(json.dumps(lock))
    return archive, target


def _run(
    root: Path,
    archive: Path | None,
    *,
    dependency: str = "brace-expansion",
    environment: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the operator's command with a local archive, or without one from the registry."""
    command = [sys.executable, str(SCRIPT), "--root", str(root), "--dependency", dependency]
    return subprocess.run(
        command if archive is None else [*command, "--archive", str(archive)],
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
        env=environment,
    )


@pytest.mark.parametrize("dependency", list(VERSIONS))
def test_cli_replaces_only_the_locked_package_and_is_idempotent(
    tmp_path: Path, dependency: str
) -> None:
    """Only the declared dependency changes and a repeated verification is stable."""
    archive, target = _fixture(tmp_path, dependency=dependency)
    before_lock = (tmp_path / "integrations/pi/package-lock.json").read_bytes()
    for _ in range(2):
        result = _run(tmp_path, archive, dependency=dependency)
        assert result.returncode == 0, result.stderr
        assert f"{_place(dependency)[0]} {VERSIONS[dependency]}" in result.stdout
        assert json.loads((target / "package.json").read_text())["version"] == VERSIONS[dependency]
        assert (target / "index.js").read_bytes() == b"export default 'reviewed';\n"
        assert (target.parent / "unrelated-package.txt").read_bytes() == b"preserve\n"
        assert (tmp_path / "integrations/pi/package-lock.json").read_bytes() == before_lock
        assert not list(target.parent.glob(".synapse-pin-*"))


def test_a_pin_of_one_holder_leaves_the_shared_copy_alone(tmp_path: Path) -> None:
    """Two copies of one package have pins of their own, and each changes only its own."""
    shared_archive, shared = _fixture(tmp_path, dependency="https-proxy-agent")
    (tmp_path / "other").mkdir()
    own_archive, own = _fixture(tmp_path / "other", dependency="pi-ai/https-proxy-agent")
    moved = tmp_path / own.relative_to(tmp_path / "other")
    moved.parent.mkdir(parents=True)
    own.rename(moved)
    lock = json.loads((tmp_path / "integrations/pi/package-lock.json").read_text())
    other = json.loads((tmp_path / "other/integrations/pi/package-lock.json").read_text())
    lock["packages"].update(other["packages"])
    (tmp_path / "integrations/pi/package-lock.json").write_text(json.dumps(lock))
    seen = []
    for dependency, archive in (
        ("pi-ai/https-proxy-agent", own_archive),
        ("https-proxy-agent", shared_archive),
    ):
        result = _run(tmp_path, archive, dependency=dependency)
        assert result.returncode == 0, result.stderr
        seen.append(
            [json.loads((copy / "package.json").read_text())["version"] for copy in (shared, moved)]
        )
    assert seen == [["7.0.6", "9.1.2"], ["7.0.7", "9.1.2"]]


def test_cli_installs_the_locked_bytes_of_the_registry_alone(tmp_path: Path) -> None:
    """The registry's archive is installed when it is the locked one, and refused otherwise."""
    archive, target = _fixture(tmp_path)
    name = f"brace-expansion-{VERSIONS['brace-expansion']}.tgz"
    address = f"https://registry.npmjs.org/brace-expansion/-/{name}"
    good = archive.read_bytes()
    refused = {
        "locked SHA-512": Answer(good + b"changed"),
        f"more than {LIMIT} bytes": Answer(b"x" * (LIMIT + 1)),
        "HTTP Error 404": Answer(status=404),
    }
    with PublicSites(tmp_path / "sites", {address: Answer()}) as sites:
        for reason, answer in refused.items():
            sites.answers[address] = answer
            result = _run(tmp_path, None, environment=sites.environment())
            assert result.returncode == 1
            assert reason in result.stderr
            assert (target / "index.js").read_bytes() == b"original package bytes\n"
        sites.answers[address] = Answer(good)
        result = _run(tmp_path, None, environment=sites.environment())
    assert result.returncode == 0, result.stderr
    assert (target / "index.js").read_bytes() == b"export default 'reviewed';\n"
    assert not list(target.parent.glob(".synapse-pin-*"))


def test_a_package_the_shrinkwrap_holds_back_is_refused(tmp_path: Path) -> None:
    """The whole check names an installed package that the lock has in another version."""
    lock_file = tmp_path / "integrations/pi/package-lock.json"
    lock: dict[str, dict[str, dict[str, str]]] = {"packages": {"": {"version": "1.0.0"}}}
    answers = {}
    for dependency in VERSIONS:
        archive, _ = _fixture(tmp_path, dependency=dependency)
        lock["packages"].update(json.loads(lock_file.read_text())["packages"])
        entry = lock["packages"][_place(dependency)[1]]
        answers[entry["resolved"]] = Answer(archive.read_bytes())
    lock["packages"][RELATIVE + "absent"] = {"version": "3.0.0"}
    lock["packages"][RELATIVE + "@scope/held"] = {"version": "2.0.1"}
    lock_file.write_text(json.dumps(lock))
    held = tmp_path / "integrations/pi" / RELATIVE / "@scope/held/package.json"
    held.parent.mkdir(parents=True)
    with PublicSites(tmp_path / "sites", answers) as sites:
        for version in ("2.0.0", "2.0.1"):
            held.write_text(json.dumps({"name": "@scope/held", "version": version}))
            result = _run(tmp_path, None, dependency="all", environment=sites.environment())
            assert (result.returncode, "@scope/held 2.0.0 instead of 2.0.1" in result.stderr) == (
                (1, True) if version == "2.0.0" else (0, False)
            )
    assert f"semver {VERSIONS['semver']}" in result.stdout


@pytest.mark.parametrize("unsafe", ["parent", "backslash", "drive", "link"])
def test_cli_refuses_unsafe_archives_before_changing_installed_bytes(
    tmp_path: Path, unsafe: str
) -> None:
    """An authenticated archive still cannot escape its package directory."""
    archive, target = _fixture(tmp_path, unsafe=unsafe)
    before = (target / "index.js").read_bytes()
    result = _run(tmp_path, archive)
    assert result.returncode == 1
    assert "unsafe path" in result.stderr
    assert (target / "index.js").read_bytes() == before
    assert not (tmp_path / "escape").exists()


def test_cli_refuses_wrong_archive_digest(tmp_path: Path) -> None:
    """Modified registry bytes cannot replace the existing package."""
    archive, target = _fixture(tmp_path)
    archive.write_bytes(archive.read_bytes() + b"changed")
    result = _run(tmp_path, archive)
    assert result.returncode == 1
    assert "locked SHA-512" in result.stderr
    assert (target / "index.js").read_bytes() == b"original package bytes\n"


def test_cli_refuses_another_package_version(tmp_path: Path) -> None:
    """A matching archive digest cannot conceal the wrong package identity."""
    archive, target = _fixture(tmp_path, version="5.0.11")
    result = _run(tmp_path, archive)
    assert result.returncode == 1
    assert "different package identity" in result.stderr
    assert json.loads((target / "package.json").read_text())["version"] == "5.0.9"


@pytest.mark.parametrize(
    ("unsafe", "diagnostic"),
    [
        ("absolute", "unexpected package path"),
        ("prefix", "unexpected package path"),
        ("duplicate", "two different copies"),
        ("dotted-duplicate", "two different copies"),
        ("root-file", "oversized or unnamed file"),
    ],
)
def test_cli_refuses_ambiguous_archive_paths_without_changing_a_package(
    tmp_path: Path, unsafe: str, diagnostic: str
) -> None:
    """Authenticated malformed tar names cannot overwrite or alias installed files."""
    archive, target = _fixture(tmp_path, unsafe=unsafe, dependency="undici")
    before = (target / "index.js").read_bytes()
    result = _run(tmp_path, archive, dependency="undici")
    assert result.returncode == 1 and diagnostic in result.stderr
    assert (target / "index.js").read_bytes() == before
    assert not list(target.parent.glob(".synapse-pin-*"))


@pytest.mark.parametrize("dependency", list(VERSIONS))
def test_cli_uses_a_separate_unpacked_budget_for_each_reviewed_dependency(
    tmp_path: Path, dependency: str
) -> None:
    """The larger Undici release fits its bound without widening the 2 MiB bounds."""
    content = b"x" * (2 * 1024 * 1024 + 65_536)
    archive, target = _fixture(tmp_path, dependency=dependency, content=content)
    result = _run(tmp_path, archive, dependency=dependency)
    if dependency == "undici":
        assert result.returncode == 0, result.stderr
        assert (target / "index.js").read_bytes() == content
    else:
        assert result.returncode == 1 and "oversized or unnamed file" in result.stderr
        assert (target / "index.js").read_bytes() == b"original package bytes\n"
    assert not list(target.parent.glob(".synapse-pin-*"))


@pytest.mark.parametrize("field", ["version", "resolved", "integrity-prefix", "integrity-length"])
def test_cli_refuses_unreviewed_lock_identity_or_integrity_before_installing(
    tmp_path: Path, field: str
) -> None:
    """A local lock mutation cannot change the reviewed registry identity or digest format."""
    archive, target = _fixture(tmp_path, dependency="undici")
    path = tmp_path / "integrations/pi/package-lock.json"
    lock = json.loads(path.read_text())
    entry = lock["packages"][RELATIVE + "undici"]
    if field in {"version", "resolved"}:
        entry[field] = "unreviewed"
    elif field == "integrity-prefix":
        entry["integrity"] = "sha256-" + "a" * 64
    else:
        entry["integrity"] = "sha512-" + base64.b64encode(b"too-short").decode()
    path.write_text(json.dumps(lock))
    before = (target / "index.js").read_bytes()
    result = _run(tmp_path, archive, dependency="undici")
    assert result.returncode == 1 and "Pi dependency pin refused:" in result.stderr
    assert (target / "index.js").read_bytes() == before


def test_cli_requires_an_explicit_dependency_for_a_single_archive(tmp_path: Path) -> None:
    """One offline archive cannot silently stand in for the complete reviewed dependency set."""
    archive, target = _fixture(tmp_path)
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(tmp_path), "--archive", str(archive)],
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    assert result.returncode == 2 and "one explicit --dependency" in result.stderr
    assert (target / "index.js").read_bytes() == b"original package bytes\n"


def test_cli_replaces_an_unexpected_installed_symlink_without_following_it(tmp_path: Path) -> None:
    """A verified file set cannot conceal an additional installed link to foreign bytes."""
    archive, target = _fixture(tmp_path, dependency="undici")
    first = _run(tmp_path, archive, dependency="undici")
    assert first.returncode == 0, first.stderr
    outside = tmp_path / "foreign"
    outside.mkdir()
    (outside / "sentinel").write_bytes(b"foreign bytes preserved")
    os.symlink(outside, target / "unexpected-link", target_is_directory=True)
    result = _run(tmp_path, archive, dependency="undici")
    assert result.returncode == 0, result.stderr
    assert not (target / "unexpected-link").exists()
    assert (outside / "sentinel").read_bytes() == b"foreign bytes preserved"
    assert (target / "index.js").read_bytes() == b"export default 'reviewed';\n"


def test_cli_accepts_one_file_named_twice_with_the_same_bytes(tmp_path: Path) -> None:
    """An entry point that the archive repeats as ``./index.js`` is no second file."""
    archive, target = _fixture(
        tmp_path, dependency="https-proxy-agent", unsafe="dotted-duplicate", content=b""
    )
    result = _run(tmp_path, archive, dependency="https-proxy-agent")
    assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in target.iterdir()) == ["index.js", "package.json"]
    assert (target / "index.js").read_bytes() == b""


def test_cli_accepts_directory_records_and_empty_regular_files(tmp_path: Path) -> None:
    """Valid tar directories do not become files or require executable content."""
    archive, target = _fixture(tmp_path, dependency="undici", unsafe="directory", content=b"")
    result = _run(tmp_path, archive, dependency="undici")
    assert result.returncode == 0, result.stderr
    assert (target / "index.js").read_bytes() == b""
    assert json.loads((target / "package.json").read_text())["version"] == VERSIONS["undici"]


@pytest.mark.parametrize("bound", ["compressed", "expanded", "member-count", "unpacked"])
def test_cli_bounds_authenticated_archive_work_before_installing(
    tmp_path: Path, bound: str
) -> None:
    """A matching digest does not authorize unbounded decompression, members or bytes."""
    archive, target = _fixture(tmp_path, dependency="undici")
    if bound == "compressed":
        archive.write_bytes(os.urandom(2 * 1024 * 1024 + 1))
    elif bound == "expanded":
        archive.write_bytes(
            gzip.compress(gzip.decompress(archive.read_bytes()) + b"\0" * 6_291_456)
        )
    else:
        with tarfile.open(archive, "w:gz") as bundle:
            manifest = json.dumps({"name": "undici", "version": VERSIONS["undici"]}).encode()
            member = tarfile.TarInfo("package/package.json")
            member.size = len(manifest)
            bundle.addfile(member, io.BytesIO(manifest))
            for index in range(1025 if bound == "member-count" else 2):
                member = tarfile.TarInfo(f"package/item-{index}")
                if bound == "member-count":
                    member.type = tarfile.DIRTYPE
                    bundle.addfile(member)
                else:
                    content = b"x" * (2 * 1024 * 1024 + 65_536)
                    member.size = len(content)
                    bundle.addfile(member, io.BytesIO(content))
    path = tmp_path / "integrations/pi/package-lock.json"
    lock = json.loads(path.read_text())
    lock["packages"][RELATIVE + "undici"]["integrity"] = (
        "sha512-" + base64.b64encode(hashlib.sha512(archive.read_bytes()).digest()).decode()
    )
    path.write_text(json.dumps(lock))
    result = _run(tmp_path, archive, dependency="undici")
    assert result.returncode == 1 and "Pi dependency pin refused:" in result.stderr
    diagnostic = {
        "compressed": "locked SHA-512",
        "expanded": "expanded archive limit",
        "member-count": "member limit",
        "unpacked": "unpacked byte limit",
    }[bound]
    assert diagnostic in result.stderr
    assert (target / "index.js").read_bytes() == b"original package bytes\n"
    assert not list(target.parent.glob(".synapse-pin-*"))


@pytest.mark.parametrize("collision", [False, True])
def test_public_replacement_restores_or_retains_original_after_real_rename_failure(
    tmp_path: Path, collision: bool
) -> None:
    """Real interrupted publication never deletes the only original package copy."""
    archive, target = _fixture(tmp_path, dependency="undici")
    worker = r"""
import importlib.util
import json
import os
import sys
from pathlib import Path
from types import FrameType

script, root_text, archive_text, collision_text = sys.argv[1:]
root = Path(root_text)
archive = Path(archive_text)
collision = collision_text == "True"
spec = importlib.util.spec_from_file_location("reviewed_pi_pins", script)
assert spec is not None and spec.loader is not None
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
target = root / "integrations/pi/node_modules/@earendil-works/pi-coding-agent/node_modules/undici"
changed = False


def observe(frame: FrameType, event: str, argument: object) -> None:
    "Interrupt the actual completed rename before the next publication operation."
    global changed
    if changed or event != "c_return" or argument is not os.rename:
        return
    if (
        frame.f_globals.get("__name__") != "reviewed_pi_pins"
        or frame.f_code.co_name != "_replace_directory"
    ):
        return
    original = frame.f_locals["original"]
    assert isinstance(original, Path)
    if not original.exists() or target.exists():
        return
    changed = True
    if collision:
        target.mkdir()
        (target / "successor").write_bytes(b"preserve successor")
    else:
        os.rename(frame.f_locals["staging"], root / "interrupted-staging")


sys.setprofile(observe)
try:
    try:
        module.synchronize(root, archive, dependency="undici")
    except OSError:
        refused = True
    else:
        refused = False
finally:
    sys.setprofile(None)
print(json.dumps({"changed": changed, "refused": refused}))
"""
    result = subprocess.run(
        [sys.executable, "-c", worker, str(SCRIPT), str(tmp_path), str(archive), str(collision)],
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"changed": True, "refused": True}
    directories = list(target.parent.glob(".synapse-pin-*"))
    if collision:
        assert (target / "successor").read_bytes() == b"preserve successor"
        assert len(directories) == 1
        assert (directories[0] / "original/index.js").read_bytes() == b"original package bytes\n"
    else:
        assert (target / "index.js").read_bytes() == b"original package bytes\n"
        assert directories == []


@pytest.mark.parametrize("kind", ["missing", "regular-file", "directory-symlink", "parent-symlink"])
def test_cli_refuses_a_non_directory_installation_target(tmp_path: Path, kind: str) -> None:
    """A reviewed archive cannot replace a foreign leaf or traverse a linked package parent."""
    archive, target = _fixture(tmp_path, dependency="undici")
    original = target.with_name("preserved-original")
    target.rename(original)
    if kind == "regular-file":
        target.write_bytes(b"foreign leaf preserved")
    elif kind == "directory-symlink":
        target.symlink_to(original, target_is_directory=True)
    elif kind == "parent-symlink":
        target.parent.rename(target.parent.with_name("preserved-parent"))
        target.parent.symlink_to(
            target.parent.with_name("preserved-parent"), target_is_directory=True
        )
        original = target.parent / "preserved-original"
        original.rename(target)
    result = _run(tmp_path, archive, dependency="undici")
    assert result.returncode == 1 and "installed ordinary package directory" in result.stderr
    preserved = target if kind == "parent-symlink" else original
    assert (preserved / "index.js").read_bytes() == b"original package bytes\n"
    if kind == "regular-file":
        assert target.read_bytes() == b"foreign leaf preserved"
    elif kind == "directory-symlink":
        assert target.is_symlink() and target.resolve() == original
    elif kind == "missing":
        assert not target.exists()
    else:
        assert target.parent.is_symlink()
    assert not list(target.parent.glob(".synapse-pin-*"))
