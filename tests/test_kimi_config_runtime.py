# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — Kimi configuration transactions on a real filesystem
"""Check snapshot binding, publication and cleanup with real files and CLI calls."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.cli import main
from synapse_channel.kimi_hook_config_file import (
    MAX_KIMI_CONFIG_BYTES,
    KimiHookConfigFileError,
    read_config_snapshot,
    remove_config_snapshot,
    resolve_kimi_config_path,
    write_config_snapshot,
)


def test_snapshot_cannot_move_to_another_target_or_redirected_directory(tmp_path: Path) -> None:
    """An observation of absence grants no permission to write at a different path."""
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir(mode=0o700)
    second.mkdir(mode=0o700)
    alias = tmp_path / "selected"
    alias.symlink_to(first, target_is_directory=True)
    selected = alias / "config.toml"
    missing = read_config_snapshot(selected)
    with pytest.raises(KimiHookConfigFileError, match="different target"):
        write_config_snapshot(second / "nested" / "config.toml", "x=2", missing)
    alias.unlink()
    alias.symlink_to(second, target_is_directory=True)
    with pytest.raises(KimiHookConfigFileError, match="different target"):
        write_config_snapshot(selected, "x=3", missing)
    assert not list(first.iterdir()) and not list(second.iterdir())
    original = first / "config.toml"
    original.write_bytes(b"x=4")
    with pytest.raises(KimiHookConfigFileError, match="different target"):
        remove_config_snapshot(selected, read_config_snapshot(original))
    assert original.read_bytes() == b"x=4"


@pytest.mark.parametrize("entry", ["parent", "file", "link"])
def test_cli_preserves_shared_or_replaceable_files(tmp_path: Path, entry: str) -> None:
    """Refuse a hard-linked file and directories or files writable by others."""
    parent = tmp_path / "config"
    parent.mkdir(mode=0o700)
    target = parent / "config.toml"
    target.write_bytes(b'x="original"\r\n')
    if entry == "link":
        (tmp_path / "second.toml").hardlink_to(target)
    elif entry == "parent":
        parent.chmod(0o777)
    else:
        target.chmod(0o666)
    before = target.stat()
    assert (
        main(
            [
                "adapters",
                "kimi-claim-hook",
                "--install-config",
                "--identity",
                "proj/seat",
                "--kimi-config",
                str(target),
            ]
        )
        == 2
    )
    assert target.stat() == before
    assert target.read_bytes() == b'x="original"\r\n'
    assert list(parent.iterdir()) == [target]


def test_foreign_fixture_refuses_before_open() -> None:
    """The standard native ownership fixture is rejected at the leaf itself."""
    target = Path(os.environ["SYNAPSE_TEST_FOREIGN_OWNER_FILE"])
    before = target.lstat()
    assert stat.S_ISREG(before.st_mode) and before.st_uid != os.geteuid()
    assert target.parent.stat().st_uid == os.geteuid()
    with pytest.raises(KimiHookConfigFileError, match="owned by the current user"):
        read_config_snapshot(target)
    assert target.lstat() == before


def test_unreadable_directory_reports_sync_failure_after_replacement(tmp_path: Path) -> None:
    """A metadata flush failure must distinguish a published edit from a refusal."""
    parent = tmp_path / "write-only"
    parent.mkdir(mode=0o700)
    path = parent / "config.toml"
    missing = read_config_snapshot(path)
    parent.chmod(0o300)
    try:
        with pytest.raises(KimiHookConfigFileError, match="changed.*sync"):
            write_config_snapshot(path, "x=1", missing)
        assert path.read_bytes() == b"x=1"
        with pytest.raises(KimiHookConfigFileError, match="changed.*sync"):
            remove_config_snapshot(path, read_config_snapshot(path))
        assert not path.exists()
    finally:
        parent.chmod(0o700)
    assert not list(parent.iterdir())


class EditDuringPublication:
    """Schedule a real file operation once during a child process transaction."""

    __cantrace__ = True

    def __init__(self, target: Path, mode: str) -> None:
        """Track the path allocated by the installer and the competing operation."""
        self.target = target
        self.mode = mode
        self.temporary: Path | None = None
        self.changed = False

    def __call__(self, event: str, args: tuple[Any, ...]) -> None:
        """Interleave an ordinary rename, unlink or write with the actual editor."""
        if self.changed:
            return
        if self.mode == "parent" and event == "os.mkdir" and args[0] == str(self.target):
            self.changed = True
            self.target.symlink_to(self.target.with_name("outside"), target_is_directory=True)
        if event == "tempfile.mkstemp":
            self.temporary = Path(args[0])
        if self.mode == "open" and event == "open" and args[0] == str(self.target):
            self.changed = True
            replacement = self.target.with_suffix(".next")
            replacement.write_bytes(b"x=5")
            replacement.replace(self.target)
        if self.temporary is not None:
            if self.mode == "late":
                if event == "open" and args[0] == str(self.target):
                    self.changed = True
                    self.change_stage(self.temporary)
            elif event == "os.chmod":
                self.changed = True
                self.change_stage(self.temporary)

    def change_stage(self, stage: Path) -> None:
        """Move the stage aside, remove it or update the destination in place."""
        if self.mode == "owner":
            self.target.write_bytes(b"x=2")
        elif self.mode == "missing":
            stage.unlink()
        elif self.mode == "rewrite":
            stage.write_bytes(b"x=6")
        else:
            stage.rename(stage.with_suffix(".saved"))
            stage.write_bytes(b"x=7")
            if self.mode == "conflict":
                self.target.write_bytes(b"x=8")


def exercise_edit(target: Path, mode: str) -> None:
    """Drive the public snapshot API under an isolated child audit hook."""
    if mode == "parent":
        parent = target.parent / "new"
        destination = target.parent / "outside"
        destination.mkdir(mode=0o700)
        nested = parent / "below" / target.name
        missing = read_config_snapshot(nested)
        sys.addaudithook(EditDuringPublication(parent, mode))
        with pytest.raises(KimiHookConfigFileError, match="parent"):
            write_config_snapshot(nested, "x=4", missing)
        assert parent.is_symlink()
        assert not list(destination.iterdir())
        return
    target.write_bytes(b"x=1")
    operation = EditDuringPublication(target, mode)
    sys.addaudithook(operation)
    with pytest.raises(KimiHookConfigFileError, match="changed"):
        snapshot = read_config_snapshot(target)
        write_config_snapshot(target, "x=3", snapshot)
    assert operation.changed
    expected = {"owner": b"x=2", "open": b"x=5", "conflict": b"x=8"}
    assert target.read_bytes() == expected.get(mode, b"x=1")
    if mode in {"swapped", "conflict", "late"}:
        assert operation.temporary is not None
        assert operation.temporary.read_bytes() == b"x=7"
    else:
        assert list(target.parent.iterdir()) == [target]


@pytest.mark.parametrize(
    "mode", ["owner", "open", "missing", "rewrite", "swapped", "conflict", "late", "parent"]
)
def test_publication_never_replaces_or_cleans_other_files(tmp_path: Path, mode: str) -> None:
    """Preserve owner edits and decline to publish an altered temporary file."""
    program = (
        "import sys; sys.path.insert(0, sys.argv[1]); from pathlib import Path; "
        "from test_kimi_config_runtime import exercise_edit; "
        "exercise_edit(Path(sys.argv[2]), sys.argv[3])"
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            program,
            str(Path(__file__).resolve().parent),
            str(tmp_path.resolve() / "config.toml"),
            mode,
        ],
        text=True,
        capture_output=True,
        check=False,
        timeout=HANG_GUARD_SECONDS,
    )
    assert result.returncode == 0, result.stderr


def test_replaced_parent_refuses_absent_snapshot(tmp_path: Path) -> None:
    """A replacement at the same directory name cannot inherit a snapshot."""
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    target = resolve_kimi_config_path(None, home=home, environ={})
    assert target == home / ".kimi-code" / "config.toml"
    snapshot = read_config_snapshot(target)
    home.rename(tmp_path / "saved")
    home.mkdir(mode=0o700)
    with pytest.raises(KimiHookConfigFileError, match="parent changed"):
        write_config_snapshot(target, "x=3", snapshot)
    assert list(home.iterdir()) == []


def test_write_limits_and_owner_changes(tmp_path: Path) -> None:
    """Measure the UTF-8 byte bound and preserve the exact bytes and mode on refusal."""
    path = tmp_path / "project" / "nested" / "config.toml"
    content = "ž" * (MAX_KIMI_CONFIG_BYTES // 2)
    missing = read_config_snapshot(path)
    remove_config_snapshot(path, missing)
    with pytest.raises(KimiHookConfigFileError, match="Updated Kimi"):
        write_config_snapshot(path, content + "x", missing)
    assert list(tmp_path.iterdir()) == []
    write_config_snapshot(path, content, missing)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.parent.parent.stat().st_mode) == 0o700
    assert read_config_snapshot(path).text == content
    with pytest.raises(KimiHookConfigFileError, match="appeared"):
        write_config_snapshot(path, "", missing)
    path.chmod(0o640)
    data = 'model = "čas"\r\n'
    write_config_snapshot(path, data, read_config_snapshot(path))
    snapshot = read_config_snapshot(path)
    assert snapshot.text == data and snapshot.mode == 0o640
    assert path.read_bytes() == data.encode()
    path.unlink()
    with pytest.raises(KimiHookConfigFileError, match="disappeared"):
        write_config_snapshot(path, data, snapshot)
    assert not path.exists()


def test_read_rejects_invalid_inputs(tmp_path: Path) -> None:
    """Directory, link, oversize and undecodable inputs never become editable data."""
    path = tmp_path / "config.toml"
    with pytest.raises(KimiHookConfigFileError, match="regular file"):
        read_config_snapshot(Path(tmp_path.anchor))
    path.write_bytes(b"a" * (MAX_KIMI_CONFIG_BYTES + 1))
    with pytest.raises(KimiHookConfigFileError, match="automatic-edit limit"):
        read_config_snapshot(path)
    path.write_bytes(b"\xff")
    with pytest.raises(KimiHookConfigFileError, match="UTF-8"):
        read_config_snapshot(path)
    link = tmp_path / "redirect"
    link.symlink_to(path)
    with pytest.raises(KimiHookConfigFileError, match="regular file"):
        read_config_snapshot(link)
    assert path.read_bytes() == b"\xff"


@pytest.mark.parametrize("existing", [False, True])
def test_hook_cli_lifecycle(tmp_path: Path, existing: bool) -> None:
    """An update replaces exactly one block, and a second removal is harmless."""
    root = tmp_path / "config"
    path = resolve_kimi_config_path(None, environ={"KIMI_CODE_HOME": str(root)})
    assert path == root / "config.toml"
    base = ["adapters", "kimi-claim-hook", "--kimi-config", str(path)]
    add = [*base, "--install-config", "--identity"]
    remove = [*base, "--uninstall-config"]
    assert main(remove) == 0
    assert not root.exists()
    original = 'model = "žltá"\n'.encode()
    if existing:
        root.mkdir(mode=0o700)
        path.write_bytes(original)
        path.chmod(0o640)
    assert main([*add, "team/one"]) == 0
    first = path.stat()
    assert main([*add, "team/one"]) == 0
    second = path.stat()
    assert os.path.samestat(first, second)
    assert (first.st_mtime_ns, first.st_ctime_ns, first.st_mode, first.st_size) == (
        second.st_mtime_ns,
        second.st_ctime_ns,
        second.st_mode,
        second.st_size,
    )
    assert main([*add, "team/two"]) == 0
    content = path.read_text(encoding="utf-8")
    assert "team/two" in content and "team/one" not in content
    assert content.count("synapse-channel:kimi-hook:begin") == 1
    assert main(remove) == 0
    assert main(remove) == 0
    if existing:
        assert path.read_bytes() == original
        assert stat.S_IMODE(path.stat().st_mode) == 0o640
    else:
        assert not path.exists()


def test_a_private_child_does_not_hide_a_new_shared_parent(tmp_path: Path) -> None:
    """Recheck every component created since the snapshot before using its child."""
    first = tmp_path / "project"
    path = first / "config" / "config.toml"
    missing = read_config_snapshot(path)
    first.mkdir(mode=0o700)
    path.parent.mkdir(mode=0o700)
    first.chmod(0o777)
    try:
        with pytest.raises(KimiHookConfigFileError, match="parent"):
            write_config_snapshot(path, "x=1", missing)
        assert not list(path.parent.iterdir())
    finally:
        first.chmod(0o700)
