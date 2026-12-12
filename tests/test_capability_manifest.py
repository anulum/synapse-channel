# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the README capability-manifest tool

from __future__ import annotations

import ast
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
from syrupy.assertion import SnapshotAssertion

_PATH = Path(__file__).resolve().parents[1] / "tools" / "capability_manifest.py"
_SPEC = importlib.util.spec_from_file_location("capability_manifest", _PATH)
assert _SPEC is not None and _SPEC.loader is not None
cap = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(cap)


def _write_manifest_repo(root: Path) -> None:
    (root / "src" / "synapse_channel" / "core").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "benchmarks").mkdir()
    (root / "docs").mkdir()
    (root / "pyproject.toml").write_text(
        '[project]\nversion = "1.2.3"\n[project.optional-dependencies]\ndev = []\n',
        encoding="utf-8",
    )
    (root / "src" / "synapse_channel" / "__init__.py").write_text(
        '__all__ = ["Thing"]\n',
        encoding="utf-8",
    )
    (root / "src" / "synapse_channel" / "module.py").write_text(
        "class Thing:\n    pass\n",
        encoding="utf-8",
    )
    (root / "src" / "synapse_channel" / "cli.py").write_text(
        'subparsers.add_parser("run")\n',
        encoding="utf-8",
    )
    (root / "src" / "synapse_channel" / "core" / "protocol.py").write_text(
        'class MessageType:\n    CHAT = "chat"\n',
        encoding="utf-8",
    )
    (root / "tests" / "test_sample.py").write_text(
        "def test_sample():\n    assert True\n",
        encoding="utf-8",
    )
    (root / "benchmarks" / "sample_benchmark.py").write_text(
        "def run():\n    return None\n",
        encoding="utf-8",
    )
    (root / "docs" / "usage.md").write_text("# Usage\n", encoding="utf-8")
    (root / "README.md").write_text(
        "before\n"
        f"{cap.load_config()['readme']['marker_start']}\n"
        "stale\n"
        f"{cap.load_config()['readme']['marker_end']}\n"
        "after\n",
        encoding="utf-8",
    )


def test_load_config_has_sections() -> None:
    config = cap.load_config()
    assert config["project_label"] == "SYNAPSE CHANNEL"
    assert {"paths", "readme", "labels"} <= set(config)


def test_collect_metrics_structure() -> None:
    config = cap.load_config()
    metrics = cap.collect_metrics(cap.REPO_ROOT, config)
    assert set(metrics) == set(cap.METRIC_ORDER)
    assert isinstance(metrics["version"], str)
    for key in cap.METRIC_ORDER:
        if key != "version":
            assert isinstance(metrics[key], int)
            assert metrics[key] >= 1


def test_render_block_contains_markers_and_labels() -> None:
    config = cap.load_config()
    metrics = cap.collect_metrics(cap.REPO_ROOT, config)
    block = cap.render_block(metrics, config)
    assert config["readme"]["marker_start"] in block
    assert config["readme"]["marker_end"] in block
    assert "capability inventory" in block
    for label in config["labels"].values():
        assert label in block


def test_inject_replaces_region() -> None:
    text = "before\n<!--S-->\nold\n<!--E-->\nafter"
    out = cap.inject(text, "<!--S-->\nnew\n<!--E-->", "<!--S-->", "<!--E-->")
    assert "old" not in out
    assert "new" in out
    assert out.startswith("before")
    assert out.endswith("after")


def test_inject_missing_markers_raises() -> None:
    with pytest.raises(ValueError, match="markers"):
        cap.inject("no markers here", "x", "<!--S-->", "<!--E-->")


def test_extract_region_missing_raises() -> None:
    with pytest.raises(ValueError, match="markers"):
        cap._extract_region("nothing here", "<!--S-->", "<!--E-->")


def test_check_is_up_to_date() -> None:
    config = cap.load_config()
    assert cap.check(cap.REPO_ROOT, config) is True


def test_write_json(tmp_path: Path) -> None:
    config = cap.load_config()
    config["paths"]["json_output"] = "manifest.json"
    metrics = cap.collect_metrics(cap.REPO_ROOT, config)
    out = cap.write_json(tmp_path, config, metrics)
    assert out.exists()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["project"] == "SYNAPSE CHANNEL"
    assert set(data["metrics"]) == set(cap.METRIC_ORDER)


def test_main_check_returns_zero() -> None:
    assert cap.main(["--check"]) == 0


def test_main_update_branch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], snapshot: SnapshotAssertion
) -> None:
    """Approve the full public inventory and its placement between existing README lines."""
    _write_manifest_repo(tmp_path)
    assert cap.main(["--update"], root=tmp_path) == 0
    assert "updated" in capsys.readouterr().out
    readme = (tmp_path / "README.md").read_text(encoding="utf-8")
    assert "capability inventory" in readme
    manifest = tmp_path / "docs" / "_generated" / "capability_manifest.json"
    assert manifest.exists()
    assert snapshot == {
        "README.md": readme.split("\n"),
        "capability_manifest.json": manifest.read_text(encoding="utf-8").split("\n"),
    }
    assert cap.main(["--check"], root=tmp_path) == 0


def test_main_check_stale_returns_one(tmp_path: Path) -> None:
    _write_manifest_repo(tmp_path)
    assert cap.main(["--check"], root=tmp_path) == 1


@pytest.mark.parametrize(
    "damage",
    ["missing", "directory", "malformed", "metric", "schema", "project", "invalid-utf8"],
)
def test_main_check_rejects_json_drift(
    tmp_path: Path, damage: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """A current README cannot conceal a damaged machine-readable companion."""
    _write_manifest_repo(tmp_path)
    assert cap.main(["--update"], root=tmp_path) == 0
    assert cap.main(["--check"], root=tmp_path) == 0
    manifest = tmp_path / "docs" / "_generated" / "capability_manifest.json"
    readme = (tmp_path / "README.md").read_bytes()
    if damage == "missing":
        manifest.unlink()
    elif damage == "directory":
        manifest.unlink()
        manifest.mkdir()
    elif damage == "malformed":
        manifest.write_text("{", encoding="utf-8")
    elif damage == "invalid-utf8":
        manifest.write_bytes(b"\xff")
    else:
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        if damage == "metric":
            payload["metrics"]["tests"] += 1
        elif damage == "schema":
            payload["schema_version"] = "stale"
        else:
            payload["project"] = "different project"
        manifest.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    damaged = manifest.read_bytes() if manifest.is_file() else None
    capsys.readouterr()
    assert cap.main(["--check"], root=tmp_path) == 1
    assert "stale" in capsys.readouterr().err
    assert (tmp_path / "README.md").read_bytes() == readme
    assert (manifest.read_bytes() if manifest.is_file() else None) == damaged
    if damage == "directory":
        assert manifest.is_dir()
        manifest.rmdir()
    assert cap.main(["--update"], root=tmp_path) == 0
    assert cap.main(["--check"], root=tmp_path) == 0


def test_count_all_exports_zero_without_all(tmp_path: Path) -> None:
    module = tmp_path / "m.py"
    module.write_text("x = 1\n", encoding="utf-8")
    assert cap._count_all_exports(module) == 0


def test_count_message_types_zero_without_class(tmp_path: Path) -> None:
    module = tmp_path / "p.py"
    module.write_text("y = 2\n", encoding="utf-8")
    assert cap._count_message_types(module) == 0


def test_count_workflows_zero_when_absent(tmp_path: Path) -> None:
    assert cap._count_workflows(tmp_path / "missing") == 0


def test_count_tests_uses_tracked_files_when_available(tmp_path: Path) -> None:
    tests_root = tmp_path / "tests"
    tests_root.mkdir()
    tracked = tests_root / "test_tracked.py"
    tracked.write_text("def test_tracked():\n    assert True\n", encoding="utf-8")
    (tests_root / "test_untracked.py").write_text(
        "def test_untracked():\n    assert True\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(tmp_path), "init"], check=True, capture_output=True)
    subprocess.run(
        ["git", "-C", str(tmp_path), "add", "tests/test_tracked.py"],
        check=True,
        capture_output=True,
    )

    assert cap._count_tests(tests_root) == 1


def test_update_is_idempotent_when_current(tmp_path: Path) -> None:
    """A second update of a current snapshot changes neither generated file.

    It runs on a scratch repository: ``update`` always writes, so calling it on
    the checkout would rewrite tracked files whenever the snapshot is stale.
    ``test_check_is_up_to_date`` covers the checkout itself.
    """
    _write_manifest_repo(tmp_path)
    config = cap.load_config()
    readme = tmp_path / config["readme"]["path"]
    manifest = tmp_path / str(config["paths"]["json_output"])
    cap.update(tmp_path, config)
    assert cap.check(tmp_path, config) is True
    before = (readme.read_bytes(), manifest.read_bytes())
    metrics = cap.update(tmp_path, config)
    assert (readme.read_bytes(), manifest.read_bytes()) == before
    assert metrics["version"] == "1.2.3"


def test_the_suite_never_writes_the_checkout_snapshot() -> None:
    """No test in this module can regenerate the snapshot of the checkout.

    Every ``cap.update`` call names a root other than ``cap.REPO_ROOT``, and
    every ``cap.main`` call that passes ``--update`` names its ``root``; the
    default root of ``main`` is the checkout.
    """
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    writers = []
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "cap"
        ):
            continue
        if node.func.attr == "update":
            root = node.args[0] if node.args else None
            writes_checkout = isinstance(root, ast.Attribute) and root.attr == "REPO_ROOT"
        elif node.func.attr == "main":
            argv = ast.unparse(node.args[0]) if node.args else ""
            named_root = any(keyword.arg == "root" for keyword in node.keywords)
            writes_checkout = "--update" in argv and not named_root
        else:
            continue
        writers.append((node.lineno, writes_checkout))
    assert writers, "the guard found no update or main calls to inspect"
    assert [line for line, writes in writers if writes] == []


def test_git_env_strips_inherited_git_overrides(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every Git hook override is removed so ``-C <dir>`` alone decides the repo."""
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX"):
        monkeypatch.setenv(key, "/somewhere/else")
    monkeypatch.setenv("PATH", "/usr/bin")  # an unrelated var must survive

    env = cap._git_env()

    assert "GIT_DIR" not in env
    assert "GIT_WORK_TREE" not in env
    assert "GIT_INDEX_FILE" not in env
    assert "GIT_PREFIX" not in env
    assert env["PATH"] == "/usr/bin"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


def test_git_tracked_py_files_ignores_inherited_git_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hook's leaked GIT_DIR/GIT_WORK_TREE must not misdirect the tracked-file scan.

    ``git push`` runs its hooks with ``GIT_DIR`` set; a subprocess ``git -C <dir>``
    then resolves the hook's repository instead of ``<dir>``, so ``git ls-files``
    returns paths for the wrong worktree — from a linked worktree, a misdirected
    phantom path that crashes the manifest read. The scan must strip those overrides.
    """
    scanned = tmp_path / "scanned"
    scanned.mkdir()
    _write_manifest_repo(scanned)
    _git(scanned, "init", "-q")
    _git(scanned, "add", "-A")
    _git(scanned, "commit", "-qm", "init")

    leaked = tmp_path / "leaked"
    leaked.mkdir()
    _git(leaked, "init", "-q")

    # Emulate the pre-push hook context: an unrelated repository's Git env is inherited.
    monkeypatch.setenv("GIT_DIR", str(leaked / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(leaked))

    tracked = cap._git_tracked_py_files(scanned / "src" / "synapse_channel")

    names = {path.name for path in tracked}
    assert {"module.py", "cli.py", "__init__.py"} <= names
    assert all("src/synapse_channel" in path.as_posix() for path in tracked)


def test_the_snapshot_counts_tracked_tests_despite_inherited_git_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A hook's leaked GIT_DIR/GIT_WORK_TREE must not misdirect the snapshot's test count.

    ``git push`` and ``git commit`` run their hooks with another repository's Git
    environment possibly inherited. ``git -C <repo> ls-files`` then lists that
    repository's tests; joined to the scanned root they name files that do not exist,
    and the update fails. The test scan strips those overrides as the module scan does.
    """
    scanned = tmp_path / "scanned"
    scanned.mkdir()
    _write_manifest_repo(scanned)
    _git(scanned, "init", "-q")
    _git(scanned, "add", "-A")
    _git(scanned, "commit", "-qm", "init")

    leaked = tmp_path / "leaked"
    (leaked / "tests").mkdir(parents=True)
    (leaked / "tests" / "test_leaked.py").write_text(
        "def test_one():\n    assert True\n\n\ndef test_two():\n    assert True\n",
        encoding="utf-8",
    )
    _git(leaked, "init", "-q")
    _git(leaked, "add", "-A")
    _git(leaked, "commit", "-qm", "init")

    monkeypatch.setenv("GIT_DIR", str(leaked / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(leaked))

    assert cap.main(["--update"], root=scanned) == 0
    manifest = scanned / "docs" / "_generated" / "capability_manifest.json"
    assert json.loads(manifest.read_text(encoding="utf-8"))["metrics"]["tests"] == 1
    assert cap.main(["--check"], root=scanned) == 0


def _committed_manifest_repo_with_untracked_files(root: Path) -> None:
    """Commit the scratch manifest tree, then add one untracked module and one untracked test."""
    _write_manifest_repo(root)
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")
    (root / "src" / "synapse_channel" / "untracked.py").write_text(
        "class Extra:\n    pass\n", encoding="utf-8"
    )
    (root / "tests" / "test_untracked.py").write_text(
        "def test_extra():\n    assert True\n", encoding="utf-8"
    )


def _counts(metrics: dict[str, object]) -> tuple[object, object, object]:
    return metrics["package_modules"], metrics["classes"], metrics["tests"]


def test_the_snapshot_counts_files_on_disk_without_a_git_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without ``git`` on PATH the snapshot falls back from tracked files to files on disk."""
    _committed_manifest_repo_with_untracked_files(tmp_path)
    config = cap.load_config()
    assert _counts(cap.collect_metrics(tmp_path, config)) == (3, 2, 1)
    no_git = tmp_path / "no-git-bin"
    no_git.mkdir()
    monkeypatch.setenv("PATH", str(no_git))

    assert _counts(cap.collect_metrics(tmp_path, config)) == (4, 3, 2)


def test_the_snapshot_counts_files_on_disk_when_the_work_tree_is_configured_elsewhere(
    tmp_path: Path,
) -> None:
    """A repository whose ``core.worktree`` lies elsewhere does not list the scanned package."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _committed_manifest_repo_with_untracked_files(repo)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _git(repo, "config", "core.worktree", str(elsewhere))

    metrics = cap.collect_metrics(repo, cap.load_config())

    assert (metrics["package_modules"], metrics["classes"]) == (4, 3)


def test_the_snapshot_counts_files_on_disk_when_the_index_cannot_be_read(tmp_path: Path) -> None:
    """A damaged Git index makes the tracked listing fail; the files on disk are counted."""
    _committed_manifest_repo_with_untracked_files(tmp_path)
    (tmp_path / ".git" / "index").write_bytes(b"not an index")

    assert _counts(cap.collect_metrics(tmp_path, cap.load_config())) == (4, 3, 2)


def test_the_script_entry_point_checks_the_checkout() -> None:
    """The pre-commit hook's command, run as a script, finds the checkout's snapshot current."""
    result = subprocess.run(
        [sys.executable, str(_PATH), "--check"],
        capture_output=True,
        text=True,
        check=False,
        timeout=300,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == "capability snapshot is up to date\n"


def test_snapshot_lists_the_public_federation_capability_exports() -> None:
    """Check the generated inventory against the runtime modules it names."""
    from importlib import import_module

    config = cap.load_config()
    payload = json.loads((cap.REPO_ROOT / config["paths"]["json_output"]).read_text())
    packages = payload["federation_api_modules"]
    assert len(packages) == 12
    assert sum(map(len, packages.values())) == 120
    for name, exports in packages.items():
        assert import_module(name).__all__ == exports
