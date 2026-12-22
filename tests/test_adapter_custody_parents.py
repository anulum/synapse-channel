# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — adapter installation and recovery boundaries
"""Exercise POSIX filesystem collisions with real installers and private journals."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from native_access_support import expose, still_exposed
from synapse_channel.adapter_custody import manage_adapter
from synapse_channel.adapter_custody_files import AdapterCustodyError, validate_target
from synapse_channel.adapter_custody_store import CustodyStore
from synapse_channel.adapters import render_block, tool_for
from synapse_channel.cli import main
from synapse_channel.core.secure_path import SecurePathError


def test_missing_root_preview_install_and_list(tmp_path: Path) -> None:
    """A preview leaves the nearest existing parent untouched until installation."""
    home = tmp_path / "new" / "home"
    args = ["codex", "--home", str(home)]
    assert main(["adapters", "install", *args, "--dry-run"]) == 0
    assert list(tmp_path.iterdir()) == []
    assert main(["adapters", "install", *args]) == 0
    assert main(["adapters", "list", *args]) == 0
    assert (home / ".codex" / "synapse.md").is_file()
    assert main(["adapters", "uninstall", *args]) == 0


def test_owner_and_system_boundaries(tmp_path: Path) -> None:
    """A system-owned ancestor cannot stand in for the caller's missing root."""
    target = validate_target(tmp_path, "owned/adapter.md", create=True)
    assert target == tmp_path.resolve() / "owned/adapter.md"
    assert target.parent.is_dir() and not target.exists()
    target.write_bytes(b"owner")
    with pytest.raises(AdapterCustodyError, match="not a regular directory"):
        validate_target(tmp_path, "owned/adapter.md/nested/file", create=True)
    assert target.read_bytes() == b"owner"
    for parent in tmp_path.resolve().parents:
        if hasattr(os, "geteuid") and parent.stat().st_uid != os.geteuid():
            with pytest.raises(AdapterCustodyError, match="not owner-controlled"):
                validate_target(parent, "adapter.md", create=False)


def test_no_creation_below_linked_existing_grandparent(tmp_path: Path) -> None:
    """An owned descendant must not hide the link above it during creation."""
    destination = tmp_path / "outside"
    existing = destination / "existing"
    existing.mkdir(mode=0o700, parents=True)
    (tmp_path / "linked").symlink_to(destination, target_is_directory=True)
    with pytest.raises(AdapterCustodyError, match="symbolic link"):
        validate_target(tmp_path, "linked/existing/new/adapter.md", create=True)
    assert list(existing.iterdir()) == []


def test_concurrent_parent_link_stops_creation(tmp_path: Path) -> None:
    """Create a real link at the mkdir boundary in a disposable Python process."""
    destination = tmp_path / "outside"
    destination.mkdir(mode=0o700)
    program = """
import sys
from pathlib import Path
from synapse_channel.adapter_custody_files import AdapterCustodyError, validate_target

home = Path(sys.argv[1]).resolve()
parent = home / "first"
def collide(event, args):
    if event == "os.mkdir" and Path(args[0]) == parent:
        parent.symlink_to(home / "outside", target_is_directory=True)
sys.addaudithook(collide)
try:
    validate_target(home, "first/second/file", create=True)
except AdapterCustodyError as error:
    assert "symbolic link" in str(error)
else:
    raise AssertionError("accepted a linked parent")
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    assert (tmp_path / "first").is_symlink()
    assert list(destination.iterdir()) == []
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("kind", ["file", "readable", "dangling"])
def test_preview_and_recovery_preserve_uncertain_state(tmp_path: Path, kind: str) -> None:
    """Refuse exposed directories and unrecorded links without repairing them."""
    tool = tool_for("codex")
    block = render_block(tool, identity="owner/agent", hub_uri="ws://localhost:8876")
    target = tmp_path.resolve() / tool.target
    directory = target.parent / ".synapse.md.synapse-custody"
    if kind == "file":
        target.parent.mkdir(mode=0o700)
        directory.write_bytes(b"owner")
    else:
        manage_adapter(tool, root=tmp_path, action="install", block=block)
        if kind == "readable":
            expose(directory, 0o755)
        else:
            (directory / "replacement").symlink_to(tmp_path / "absent")
    for preview in (True, False):
        # NT refuses an exposed directory through the DACL check's own secure-path error.
        with pytest.raises(
            (AdapterCustodyError, SecurePathError),
            match="custody directory|recovery|inspection|owner-only",
        ):
            manage_adapter(tool, root=tmp_path, action="recover", dry_run=preview)
        if kind == "file":
            assert directory.read_bytes() == b"owner"
            assert not target.exists()
        else:
            assert target.read_bytes() == block.encode()
            if kind == "readable":
                assert still_exposed(directory, 0o755)
            else:
                assert (directory / "replacement").is_symlink()


@pytest.mark.parametrize("edit", ["target", "rewrite", "substitute"])
def test_changes_during_staging_preserve_pending_intent(tmp_path: Path, edit: str) -> None:
    """Interleave ordinary file edits with real publication and inspect recovery."""
    program = """
import os
import sys
from pathlib import Path
from synapse_channel.adapter_custody import manage_adapter
from synapse_channel.adapter_custody_files import AdapterCustodyError
from synapse_channel.adapters import render_block, tool_for

home = Path(sys.argv[1]).resolve()
edit = sys.argv[2]
tool = tool_for("codex")
block = render_block(tool, identity="owner/agent", hub_uri="ws://localhost:8876")
target = home / tool.target
stage = target.parent / ".synapse.md.synapse-custody" / "replacement"
refused = []
def change_file(event, args):
    if event == "os.chmod" and stage.exists():
        if edit == "target":
            target.write_bytes(b"owner")
        elif edit == "rewrite":
            stage.write_bytes(b"other")
        else:
            try:
                stage.rename(stage.with_name("original"))
            except PermissionError:
                # NT refuses to rename a file that the writer still holds open.
                if os.name != "nt":
                    raise
                refused.append(event)
                return
            stage.write_bytes(block.encode())
sys.addaudithook(change_file)
try:
    manage_adapter(tool, root=home, action="install", block=block)
except AdapterCustodyError as error:
    assert "changed" in str(error)
else:
    if not refused:
        raise AssertionError("overwrote a concurrent change")
    assert target.read_bytes() == block.encode()
    assert not stage.exists()
    sys.exit(3)
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(tmp_path), edit],
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    if os.name == "nt" and edit == "substitute":
        # The sharing mode of the open stage keeps another process from replacing it at all.
        assert result.returncode == 3, result.stderr
        return
    assert result.returncode == 0, result.stderr
    tool = tool_for("codex")
    target = tmp_path.resolve() / tool.target
    directory = target.parent / ".synapse.md.synapse-custody"
    stage = directory / "replacement"
    with CustodyStore(directory / "custody.sqlite3", target, readonly=True) as store:
        owned, pending = store.load()
        assert owned is None and pending is not None and pending.before is None
        assert pending.after == render_block(
            tool, identity="owner/agent", hub_uri="ws://localhost:8876"
        )
    if edit == "target":
        with pytest.raises(AdapterCustodyError, match="conflicts"):
            manage_adapter(tool, root=tmp_path, action="recover")
        assert target.read_bytes() == b"owner"
        assert stage.read_bytes() == pending.after.encode()
    else:
        assert not target.exists()
        assert stage.read_bytes() == (b"other" if edit == "rewrite" else pending.after.encode())
        assert manage_adapter(tool, root=tmp_path, action="recover") == "recovered"
        assert not stage.exists()
        assert not target.exists()


@pytest.mark.parametrize("action", ["list", "install", "uninstall", "recover"])
def test_unknown_tool_never_creates_state(
    tmp_path: Path, action: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """An invalid catalogue key refuses the entire selection before any operation."""
    assert main(["adapters", action, "codex", "unknown", "--home", str(tmp_path)]) == 2
    assert "unknown tool" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("action", ["install", "uninstall"])
def test_hook_requires_kimi_before_any_change(tmp_path: Path, action: str) -> None:
    """A mismatched hook option never creates a Codex adapter or journal."""
    assert main(["adapters", action, "codex", "--home", str(tmp_path), "--with-hook"]) == 2
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("original", [b"", b'model = "local"\n'])
def test_kimi_hook_round_trip_with_private_journal(tmp_path: Path, original: bytes) -> None:
    """Repeated installs and removals preserve separate provider configuration."""
    config = tmp_path / ".kimi-code" / "config.toml"
    if original:
        config.parent.mkdir(mode=0o700)
        config.write_bytes(original)
    args = ["kimi", "--home", str(tmp_path), "--with-hook"]
    install = ["adapters", "install", *args, "--synapse-bin", sys.executable]
    assert main([*install, "--dry-run"]) == 0
    assert config.read_bytes() == original if original else not config.exists()
    assert main(install) == 0
    installed = config.read_bytes()
    assert b"synapse-channel:kimi-hook:begin" in installed
    assert main(install) == 0
    assert config.read_bytes() == installed
    assert main(["adapters", "recover", "kimi", "--home", str(tmp_path)]) == 0
    for _ in range(2):
        assert main(["adapters", "uninstall", *args]) == 0
        if original:
            assert config.read_bytes() == original
        else:
            assert not config.exists()


def test_automatic_selection_writes_only_detected_adapter(tmp_path: Path) -> None:
    """With no binaries on PATH, only an existing provider directory selects a tool."""
    home = tmp_path / "home"
    project = tmp_path / "project"
    command = [
        sys.executable,
        "-c",
        "import sys; from synapse_channel.cli import main; sys.exit(main(sys.argv[1:]))",
        "adapters",
        "install",
        "--home",
        str(home),
        "--project",
        str(project),
    ]
    for detected in (False, True):
        if detected:
            (home / ".codex").mkdir(mode=0o700, parents=True)
        result = subprocess.run(
            command,
            env={**os.environ, "PATH": str(tmp_path)},
            capture_output=True,
            text=True,
            timeout=HANG_GUARD_SECONDS,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        assert not project.exists()
        if detected:
            assert (home / ".codex" / "synapse.md").is_file()
            assert list(home.iterdir()) == [home / ".codex"]
        else:
            assert "no tools detected" in result.stdout
            assert not home.exists()
