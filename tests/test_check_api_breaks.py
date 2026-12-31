# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — a public API break lands only when the changelog declares it
"""Hold ``tools/check_api_breaks.py`` to its declaration rule and its fail-closed paths.

Each case builds a small Git repository with a package under ``src/``, commits a
base, changes the package, and runs the gate against the base: an undeclared
break fails, a break named whole in a changed or removed news fragment, or under
Changed or Removed of ``[Unreleased]`` or of the version in preparation, passes, and
a base, package or fragment that cannot be read refuses with status 2.
"""

from __future__ import annotations

import importlib.metadata
import os
import re
import subprocess
import tarfile
from pathlib import Path

import pytest
import yaml
from tools import check_api_breaks as gate

ROOT = Path(__file__).resolve().parents[1]
BASE_SOURCE = "def f(a, b=1):\n    return a\n\n\ndef g():\n    return 0\n"
CHANGED_SOURCE = "def f(a, b=2):\n    return a\n\n\ndef g():\n    return 0\n"
_GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def _git(root: Path, *arguments: str) -> str:
    """Run Git in ``root`` with a fixed identity and return its output."""
    done = subprocess.run(
        ["git", "-C", str(root), *arguments],
        capture_output=True,
        check=True,
        text=True,
        env={**os.environ, **_GIT_ENV},
    )
    return done.stdout.strip()


def _repository(tmp_path: Path, changelog: str, source: str = CHANGED_SOURCE) -> tuple[Path, str]:
    """Commit ``pkg`` at :data:`BASE_SOURCE` on ``main``; then write ``source`` and ``changelog``.

    Returns the repository root and the base commit id.
    """
    root = tmp_path / "repo"
    package = root / "src" / "pkg"
    package.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "mod.py").write_text(BASE_SOURCE, encoding="utf-8")
    (root / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    base = _git(root, "rev-parse", "HEAD")
    (package / "mod.py").write_text(source, encoding="utf-8")
    (root / "CHANGELOG.md").write_text(changelog, encoding="utf-8")
    return root, base


def _run(root: Path, base: str, default_branch: str = "main") -> int:
    """Run the gate on ``pkg`` and return its exit status."""
    return gate.check(root, base, default_branch, "pkg", "src")


def _lock(tmp_path: Path, content: str) -> Path:
    """Write a requirements file and return its path."""
    path = tmp_path / "lock.txt"
    path.write_text(content, encoding="utf-8")
    return path


def _unreleased(section: str, entry: str) -> str:
    """Return a changelog whose ``[Unreleased]`` has ``entry`` under ``### section``."""
    return f"# Changelog\n\n## [Unreleased]\n\n### {section}\n\n- {entry}\n\n## [0.1.0]\n"


def test_the_exit_statuses_are_the_documented_ones() -> None:
    """CI reads 0, 1 and 2; a refused comparison must never look like success."""
    assert (gate.EXIT_DECLARED, gate.EXIT_UNDECLARED, gate.EXIT_REFUSED) == (0, 1, 2)


def test_declaring_text_keeps_only_unreleased_changed_and_removed() -> None:
    changelog = (
        "# Changelog\n## [Unreleased]\n### Added\n- added\n### Changed\n- changed\n"
        "### Fixed\n- fixed\n### Removed\n- removed\n## [0.1.0]\n### Changed\n- released\n"
    )
    assert gate.declaring_text(changelog) == "- changed\n- removed"
    assert gate.declaring_text("# Changelog\n## [0.1.0]\n### Changed\n- old\n") == ""


def test_only_the_first_unreleased_section_declares() -> None:
    changelog = (
        "# Changelog\n## [Unreleased]\n### Changed\n- top\n## [0.1.0]\n"
        "## [Unreleased]\n### Changed\n- stray copy\n"
    )
    assert gate.declaring_text(changelog) == "- top"


def test_a_version_is_found_by_its_whole_name() -> None:
    changelog = (
        "# Changelog\n## [0.2.0]\n### Changed\n- newer\n## [0.2.0-rc1]\n### Changed\n- trial\n"
        "## [0.1.10]\n### Changed\n- tenth\n## [0.1.1]\n### Changed\n- older\n"
    )
    assert gate.declaring_text(changelog, "0.1.1") == "- older"
    assert gate.declaring_text(changelog, "0.2.0-rc1") == "- trial"


@pytest.mark.parametrize(
    ("path", "text", "declared"),
    [
        ("pkg.mod.f", "`pkg.mod.f` changed.", True),
        ("pkg.mod.f", "pkg.mod.f now takes b=2.", True),
        ("pkg.mod.f", "Changed `pkg.mod`.", False),
        ("pkg.mod", "Changed `pkg.mod.f`.", False),
        ("pkg.mod.f", "Changed `pkg.mod.fun`.", False),
        ("pkg.mod.f", "Changed `xpkg.mod.f`.", False),
        ("pkg.mod.f", "Changed `other.pkg.mod.f`.", False),
    ],
    ids=["backticked", "sentence-end", "module", "member", "longer", "prefixed", "dotted"],
)
def test_a_path_is_declared_only_whole(path: str, text: str, declared: bool) -> None:
    assert gate.is_declared(path, text) is declared


def test_an_undeclared_break_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root, base = _repository(tmp_path, "# Changelog\n\n## [Unreleased]\n")
    assert _run(root, base) == gate.EXIT_UNDECLARED
    out = capsys.readouterr()
    assert "undeclared: pkg.mod.f: Parameter default was changed" in out.out
    assert "name each undeclared path" in out.err


@pytest.mark.parametrize("section", ["Changed", "Removed"])
def test_a_break_declared_under_changed_or_removed_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], section: str
) -> None:
    root, base = _repository(tmp_path, _unreleased(section, "`pkg.mod.f` defaults b to 2."))
    assert _run(root, base) == gate.EXIT_DECLARED
    assert "  declared: pkg.mod.f: " in capsys.readouterr().out


@pytest.mark.parametrize(
    "changelog",
    [
        _unreleased("Added", "`pkg.mod.f` defaults b to 2."),
        _unreleased("Fixed", "`pkg.mod.f` defaults b to 2."),
        _unreleased("Changed", "`pkg.mod` changed."),
        "# Changelog\n\n## [Unreleased]\n\n## [0.1.0]\n\n### Changed\n\n- `pkg.mod.f`\n",
    ],
    ids=["added", "fixed", "module-only", "released-version"],
)
def test_a_declaration_elsewhere_does_not_count(tmp_path: Path, changelog: str) -> None:
    root, base = _repository(tmp_path, changelog)
    assert _run(root, base) == gate.EXIT_UNDECLARED


def _preparing(section: str = "Changed", former: str = "nothing") -> str:
    """Return a changelog that prepares 0.2.0 with the break of ``f`` under ``### section``."""
    return (
        "# Changelog\n\n## [Unreleased]\n\n"
        f"## [0.2.0] - 2026-12-27\n\n### {section}\n\n- `pkg.mod.f` defaults b to 2.\n\n"
        f"## [0.1.0] - 2026-01-01\n\n### Changed\n\n- {former}\n"
    )


@pytest.mark.parametrize("section", ["Changed", "Removed"])
def test_a_break_declared_in_the_version_in_preparation_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], section: str
) -> None:
    """The release commit moved the fragment into the section of a version without a tag."""
    root, base = _repository(tmp_path, _preparing(section))
    _git(root, "tag", "v0.1.0")
    assert _run(root, base) == gate.EXIT_DECLARED
    assert "  declared: pkg.mod.f: " in capsys.readouterr().out


@pytest.mark.parametrize(
    ("changelog", "tags"),
    [
        (_preparing(), ["v0.1.0", "v0.2.0"]),
        (_preparing(), []),
        (_preparing("Fixed"), ["v0.1.0"]),
        (_preparing("Fixed", "`pkg.mod.f` defaults b to 2."), ["v0.1.0"]),
        ("# Changelog\n\n## [0.2.0]\n\n### Changed\n\n- `pkg.mod.f`\n", []),
    ],
    ids=["released", "no-tags-in-the-clone", "fixed", "in-the-version-before", "only-version"],
)
def test_a_version_that_may_be_released_declares_nothing(
    tmp_path: Path, changelog: str, tags: list[str]
) -> None:
    """A tag ends the preparation, and a clone without tags proves none."""
    root, base = _repository(tmp_path, changelog)
    for tag in tags:
        _git(root, "tag", tag)
    assert _run(root, base) == gate.EXIT_UNDECLARED


@pytest.mark.parametrize(
    ("tags", "branch", "expected"),
    [([], "v0.1.0", gate.EXIT_UNDECLARED), (["v0.1.0"], "v0.2.0", gate.EXIT_DECLARED)],
    ids=["the-version-before", "the-version-in-preparation"],
)
def test_a_branch_named_like_a_version_is_no_release(
    tmp_path: Path, tags: list[str], branch: str, expected: int
) -> None:
    """Only a tag releases a version, whatever else carries its name."""
    root, base = _repository(tmp_path, _preparing())
    for tag in tags:
        _git(root, "tag", tag)
    _git(root, "branch", branch)
    assert _run(root, base) == expected


def _fragment(root: Path, name: str, text: str | bytes) -> None:
    """Write one news fragment into the working tree's ``changelog.d``."""
    directory = root / gate.FRAGMENTS
    directory.mkdir(exist_ok=True)
    if isinstance(text, bytes):
        (directory / name).write_bytes(text)
    else:
        (directory / name).write_text(text, encoding="utf-8")


@pytest.mark.parametrize("kind", ["changed", "removed"])
def test_a_break_declared_in_a_changed_or_removed_fragment_passes(
    tmp_path: Path, kind: str
) -> None:
    """An unreleased news fragment of a declaring type declares the break."""
    root, base = _repository(tmp_path, "# Changelog\n\n## [Unreleased]\n")
    _fragment(root, f"+default.{kind}.md", "`pkg.mod.f` defaults b to 2.\n")
    assert _run(root, base) == gate.EXIT_DECLARED


def test_a_fragment_of_another_type_does_not_declare(tmp_path: Path) -> None:
    """Only changed and removed fragments count, as only those sections do."""
    root, base = _repository(tmp_path, "# Changelog\n\n## [Unreleased]\n")
    _fragment(root, "+default.added.md", "`pkg.mod.f` defaults b to 2.\n")
    (root / gate.FRAGMENTS / "+nested.changed.md").mkdir()
    assert _run(root, base) == gate.EXIT_UNDECLARED


def test_fragment_text_of_a_missing_directory_is_empty(tmp_path: Path) -> None:
    """A repository without a fragment directory declares nothing through fragments."""
    assert gate.fragment_text(tmp_path / "changelog.d") == ""


def test_a_fragment_that_is_not_utf8_refuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unreadable declaration fails closed, never as an undeclared or declared break."""
    root, base = _repository(tmp_path, "# Changelog\n\n## [Unreleased]\n")
    _fragment(root, "+default.changed.md", b"\xff\xfe")
    assert _run(root, base) == gate.EXIT_REFUSED
    assert "api-breaks: refused:" in capsys.readouterr().err


def test_a_removed_object_must_be_declared_by_its_own_path(tmp_path: Path) -> None:
    removed = "def f(a, b=1):\n    return a\n"
    root, base = _repository(tmp_path, _unreleased("Removed", "`pkg.mod.f`."), removed)
    assert _run(root, base) == gate.EXIT_UNDECLARED
    root, base = _repository(tmp_path / "again", _unreleased("Removed", "`pkg.mod.g`."), removed)
    assert _run(root, base) == gate.EXIT_DECLARED


def test_no_break_passes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root, base = _repository(tmp_path, "# Changelog\n", BASE_SOURCE)
    assert _run(root, base) == gate.EXIT_DECLARED
    assert ": 0 break(s)" in capsys.readouterr().out


def test_an_all_zero_base_is_anchored_at_the_merge_base(tmp_path: Path) -> None:
    root, _ = _repository(tmp_path, "# Changelog\n\n## [Unreleased]\n")
    _git(root, "checkout", "-q", "-b", "feature")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "change")
    assert _run(root, "0" * 40) == gate.EXIT_UNDECLARED


def test_an_all_zero_base_without_a_merge_base_refuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, _ = _repository(tmp_path, "# Changelog\n")
    _git(root, "checkout", "-q", "--orphan", "unrelated")
    _git(root, "commit", "-q", "-m", "unrelated")
    _git(root, "checkout", "-q", "main")
    assert _run(root, "0" * 40, default_branch="unrelated") == gate.EXIT_REFUSED
    assert "has no merge base with unrelated" in capsys.readouterr().err


@pytest.mark.parametrize("base", ["", "f" * 40, "no-such-ref"], ids=["empty", "absent", "name"])
def test_a_base_that_does_not_resolve_refuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], base: str
) -> None:
    root, _ = _repository(tmp_path, "# Changelog\n")
    assert _run(root, base) == gate.EXIT_REFUSED
    assert "api-breaks: refused:" in capsys.readouterr().err


def test_a_package_griffe_cannot_load_refuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, base = _repository(tmp_path, "# Changelog\n")
    assert gate.check(root, base, "main", "absent_package", "src") == gate.EXIT_REFUSED
    assert "griffe could not compare absent_package" in capsys.readouterr().err


def test_a_base_without_the_source_directory_refuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root, base = _repository(tmp_path, "# Changelog\n")
    assert gate.check(root, base, "main", "pkg", "lib") == gate.EXIT_REFUSED
    assert "git archive" in capsys.readouterr().err


@pytest.mark.parametrize(
    "failure",
    [tarfile.ReadError("truncated"), tarfile.FilterError("outside")],
    ids=["read", "filter"],
)
def test_an_unreadable_base_archive_refuses(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    failure: tarfile.TarError,
) -> None:
    root, base = _repository(tmp_path, "# Changelog\n")

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise failure

    monkeypatch.setattr(tarfile.TarFile, "extractall", refuse)
    assert _run(root, base) == gate.EXIT_REFUSED
    assert "is unreadable" in capsys.readouterr().err


def test_a_missing_changelog_refuses(tmp_path: Path) -> None:
    root, base = _repository(tmp_path, "# Changelog\n")
    (root / "CHANGELOG.md").unlink()
    assert _run(root, base) == gate.EXIT_REFUSED


def test_main_reads_the_command_line(tmp_path: Path) -> None:
    root, base = _repository(tmp_path, "# Changelog\n\n## [Unreleased]\n")
    lock = _lock(tmp_path, f"griffelib=={importlib.metadata.version('griffelib')} \\\n")
    argv = ["--base", base, "--default-branch", "main", "--package", "pkg", "--lock", str(lock)]
    assert gate.main([*argv, "--search", "src", "--root", str(root)]) == gate.EXIT_UNDECLARED


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        ("griffelib==0.0.1 \\\n", "0.0.1 is locked"),
        ("not-griffelib==2.5.0 \\\n", "pins no griffelib"),
        (None, "the lock cannot be read"),
    ],
    ids=["another", "none", "missing"],
)
def test_a_griffe_that_the_lock_does_not_name_refuses(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str | None, reason: str
) -> None:
    root, base = _repository(tmp_path, "# Changelog\n", BASE_SOURCE)
    lock = tmp_path / "lock.txt" if content is None else _lock(tmp_path, content)
    argv = ["--base", base, "--package", "pkg", "--root", str(root), "--lock", str(lock)]
    assert gate.main(argv) == gate.EXIT_REFUSED
    shown = capsys.readouterr()
    assert (reason in shown.err, shown.out) == (True, "")


def test_the_lint_job_runs_the_gate_against_the_push_base() -> None:
    workflow = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text("utf-8"))
    steps = {step.get("name"): step for step in workflow["jobs"]["lint"]["steps"]}
    step = steps["Public API breaks are declared in the changelog"]
    assert step["env"] == {
        "EVENT_NAME": "${{ github.event_name }}",
        "PUSH_BEFORE": "${{ github.event.before }}",
    }
    assert step["run"].splitlines() == [
        'if [ "$EVENT_NAME" = "push" ]; then base="$PUSH_BEFORE"; else base="HEAD^"; fi',
        'python tools/check_api_breaks.py --base "$base" --default-branch origin/main',
    ]
    checkout = next(s for s in workflow["jobs"]["lint"]["steps"] if "checkout" in s.get("uses", ""))
    assert checkout["with"]["fetch-depth"] == 0  # the whole history, and the tags with it


def test_griffe_is_hash_locked_in_the_lint_environment() -> None:
    lock = (ROOT / ".github" / "requirements" / "requirements-dev.txt").read_text("utf-8")
    assert re.search(r"^griffelib==\d+\.\d+\.\d+ \\\n    --hash=sha256:[0-9a-f]{64}", lock, re.M)
