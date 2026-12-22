# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — OpenCode adapter directory custody
"""Exercise the adapter's public file operations and CLI in real directory trees."""

from __future__ import annotations

import json
import subprocess
import sys
from contextlib import chdir
from pathlib import Path

import pytest

from cli_e2e_helpers import run_cli
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.opencode_adapter_files import (
    OpenCodeAdapterFileError,
    read_text_snapshot,
    remove_snapshot,
    write_text_snapshot,
)


def test_concurrent_parent_link_never_receives_a_child(tmp_path: Path) -> None:
    """Schedule a genuine directory collision before mkdir and inspect both trees."""
    destination = tmp_path / "outside"
    destination.mkdir(mode=0o700)
    config = tmp_path / "project" / "plugins" / "guard.js"
    program = r"""
import sys
from contextlib import chdir
from pathlib import Path
from synapse_channel.opencode_adapter_files import (
    OpenCodeAdapterFileError, read_text_snapshot, write_text_snapshot,
)

path, destination = map(Path, sys.argv[1:])
parent = path.parent.parent
missing = read_text_snapshot(path)
def install_link(event, args):
    if event == "os.mkdir" and Path(args[0]) == parent:
        parent.symlink_to(destination, target_is_directory=True)
sys.addaudithook(install_link)
try:
    write_text_snapshot(path, "guard", missing)
except OpenCodeAdapterFileError as error:
    assert "parent is unsafe" in str(error)
else:
    raise AssertionError("accepted a linked directory during creation")
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(config), str(destination)],
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    assert (tmp_path / "project").is_symlink()
    assert list(destination.iterdir()) == []
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("present", [False, True])
def test_mutation_status_refuses_linked_plugin_without_configuration(
    tmp_path: Path, present: bool
) -> None:
    """A missing config must not make governance trust a plugin through a link."""
    outside = tmp_path / "outside"
    plugins = outside / "plugins"
    plugins.mkdir(parents=True, mode=0o700)
    leaf = plugins / "synapse-claim-guard.js"
    if present:
        write_text_snapshot(leaf, "export default {}", read_text_snapshot(leaf))
    (tmp_path / ".opencode").symlink_to(outside, target_is_directory=True)
    report = run_cli(
        "adapters",
        "mutation-status",
        "--project",
        str(tmp_path),
        "--home",
        str(tmp_path / "home"),
        "--json",
        cwd=tmp_path,
    )
    assert report.returncode == 0, report.output
    providers = json.loads(report.stdout)["providers"]
    item = next(p for p in providers if p["provider"] == "opencode")
    assert item["configuration_state"] == "invalid"
    assert "parent is unsafe" in item["configuration_detail"]
    assert leaf.exists() == present
    if present:
        assert leaf.read_text() == "export default {}"


def test_selected_boundary_survives_creation_and_refuses_retargeting(tmp_path: Path) -> None:
    """Create a missing global tree and keep both absent and present snapshots confined."""
    root = tmp_path / "config" / "xdg"
    path = root / "opencode" / "plugins" / "guard.js"
    outside = tmp_path / "other.js"
    missing = read_text_snapshot(path, root=root)
    assert not root.exists()
    with pytest.raises(OpenCodeAdapterFileError, match="different target"):
        write_text_snapshot(outside, "wrong", missing)
    assert not outside.exists()
    with pytest.raises(OpenCodeAdapterFileError, match="outside its root"):
        read_text_snapshot(outside, root=root)
    with pytest.raises(OpenCodeAdapterFileError, match="outside its root"):
        read_text_snapshot(root / ".." / "outside", root=root)
    write_text_snapshot(path, "owned", missing)
    captured = read_text_snapshot(path, root=root)
    assert captured.text == "owned"
    real = root / "original"
    parent = root / "opencode"
    parent.rename(real)
    parent.symlink_to(real, target_is_directory=True)
    with pytest.raises(OpenCodeAdapterFileError, match="parent is unsafe"):
        read_text_snapshot(path, root=root)
    with pytest.raises(OpenCodeAdapterFileError, match="parent is unsafe"):
        write_text_snapshot(path, "changed", captured)
    with pytest.raises(OpenCodeAdapterFileError, match="parent is unsafe"):
        remove_snapshot(path, captured)
    assert (real / "plugins" / "guard.js").read_text() == "owned"


def test_global_lifecycle_uses_resolved_configuration_root(tmp_path: Path) -> None:
    """Permit a user-selected alias and create the managed descendants beneath its target."""
    selected = tmp_path / "config"
    selected.mkdir(mode=0o700)
    alias = tmp_path / "alias"
    alias.symlink_to(selected, target_is_directory=True)
    args = ("--scope", "global", "--config-root", str(alias))
    command = ("adapters", "opencode")
    installed = run_cli(
        *command, "install", *args, "--identity", "repo/opencode", "--synapse-bin", sys.executable
    )
    assert installed.returncode == 0, installed.output
    assert (selected / "opencode" / "opencode.json").is_file()
    status = run_cli(*command, "status", *args)
    assert status.returncode == 0, status.output
    assert "plugin: installed" in status.stdout
    removed = run_cli(*command, "uninstall", *args)
    assert removed.returncode == 0, removed.output
    assert not (selected / "opencode" / "opencode.json").exists()
    assert list((selected / "opencode" / "plugins").iterdir()) == []


def test_relative_snapshot_stays_in_the_selected_working_directory(tmp_path: Path) -> None:
    """A change of working directory must not relocate a pending publication."""
    other = tmp_path / "other"
    other.mkdir(mode=0o700)
    relative = Path("opencode.json")
    with chdir(tmp_path):
        pending = read_text_snapshot(relative, root=Path("."))
        with chdir(other), pytest.raises(OpenCodeAdapterFileError, match="different target"):
            write_text_snapshot(relative, "misdirected", pending)
        write_text_snapshot(relative, "owned", pending)
        current = read_text_snapshot(relative)
        assert current.text == "owned"
        remove_snapshot(relative, current)
    assert not (tmp_path / relative).exists()
    assert list(other.iterdir()) == []


def test_replaced_temporary_is_neither_published_nor_removed(tmp_path: Path) -> None:
    """Keep the existing config and leave a concurrent writer's file untouched."""
    path = tmp_path / "opencode.json"
    write_text_snapshot(path, "original", read_text_snapshot(path))
    program = r"""
import sys
from pathlib import Path
from synapse_channel.opencode_adapter_files import (
    OpenCodeAdapterFileError, read_text_snapshot, write_text_snapshot,
)
path = Path(sys.argv[1])
snapshot = read_text_snapshot(path)
staged = None
def preserve_owner_edit(event, args):
    global staged
    if event == "tempfile.mkstemp":
        staged = Path(args[0])
    elif event == "open" and staged is not None and args[0] == str(path):
        temporary, staged = staged, None
        temporary.rename(path.with_name("saved"))
        temporary.write_text("owner edit")
sys.addaudithook(preserve_owner_edit)
try:
    write_text_snapshot(path, "updated", snapshot)
except OpenCodeAdapterFileError as error:
    assert "temporary" in str(error)
else:
    raise AssertionError("the owner edit became the published adapter file")
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(path)],
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    assert path.read_text() == "original"
    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "saved").read_text() == "updated"
    (kept,) = tmp_path.glob(".opencode.json.*")
    assert kept.read_text() == "owner edit"
