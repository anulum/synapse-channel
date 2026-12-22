# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — owner-controlled adapter file snapshots

import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core.secure_path import apply_owner_only_file, assert_owner_only_file_path
from synapse_channel.opencode_adapter_files import (
    OpenCodeAdapterFileError,
    read_text_snapshot,
    remove_snapshot,
    write_text_snapshot,
)


def _write_private(path: Path, value: str | bytes) -> None:
    if isinstance(value, bytes):
        path.write_bytes(value)
    else:
        path.write_text(value)
    if os.name == "nt":
        apply_owner_only_file(path)
        return
    os.chmod(path, 0o600)


def _grant_everyone_read(path: Path) -> None:
    """Give Everyone a read ACE. chmod does not edit a Windows DACL."""
    subprocess.run(
        ["icacls", os.fspath(path), "/grant", "*S-1-1-0:(R)"],
        check=True,
        capture_output=True,
    )


def _assert_owner_only(path: Path, *, mode: int) -> None:
    if os.name == "nt":
        assert_owner_only_file_path(path, purpose="adapter file")
        return
    assert path.stat().st_mode & 0o777 == mode


def test_snapshot_keeps_crlf_and_a_ctrl_z_byte(tmp_path: Path) -> None:
    """A CRLF pair and a Ctrl-Z byte stay in the snapshot as stored."""
    path = tmp_path / "config.json"
    _write_private(path, b"a\r\nb\x1ac")
    assert read_text_snapshot(path).text == "a\r\nb\x1ac"


def test_new_file_round_trip_is_atomic_and_private(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "config.json"
    snapshot = read_text_snapshot(path)
    write_text_snapshot(path, "{}\n", snapshot)
    assert path.read_text() == "{}\n"
    _assert_owner_only(path, mode=0o600)
    captured = read_text_snapshot(path)
    remove_snapshot(path, captured)
    assert not path.exists()


def test_concurrent_change_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    _write_private(path, "one")
    snapshot = read_text_snapshot(path)
    _write_private(path, "two")
    with pytest.raises(OpenCodeAdapterFileError, match="changed concurrently"):
        write_text_snapshot(path, "three", snapshot)


def test_same_size_rewrite_is_refused_even_when_stat_metadata_collides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Simulate a filesystem where a same-size rewrite lands in one mtime/ctime
    # tick: freeze the stat fingerprint so it can no longer tell the two writes
    # apart. Only the content digest can catch "one" -> "two" (same length),
    # which is exactly the TOCTOU the reviewer reproduced on their hardware.
    from synapse_channel import opencode_adapter_files as module

    path = tmp_path / "config.json"
    _write_private(path, "one")
    frozen = module._fingerprint(os.stat(path))
    monkeypatch.setattr(module, "_fingerprint", lambda _info: frozen)
    snapshot = read_text_snapshot(path)
    _write_private(path, "two")  # same size; metadata frozen-identical
    with pytest.raises(OpenCodeAdapterFileError, match="changed concurrently"):
        write_text_snapshot(path, "three", snapshot)


def test_leaf_symlink_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "target"
    _write_private(target, "x")
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(OpenCodeAdapterFileError, match="regular file"):
        read_text_snapshot(link)


def test_oversized_and_non_utf8_files_are_refused(tmp_path: Path) -> None:
    path = tmp_path / "bad"
    _write_private(path, b"x" * 20)
    with pytest.raises(OpenCodeAdapterFileError, match="exceeds"):
        read_text_snapshot(path, limit=10)
    _write_private(path, b"\xff")
    with pytest.raises(OpenCodeAdapterFileError, match="not UTF-8"):
        read_text_snapshot(path)


def test_safe_existing_mode_is_preserved_and_writable_mode_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "config"
    _write_private(path, "old")
    if os.name == "nt":
        snapshot = read_text_snapshot(path)
        write_text_snapshot(path, "new", snapshot)
        _assert_owner_only(path, mode=0o600)
    else:
        os.chmod(path, 0o640)
        snapshot = read_text_snapshot(path)
        write_text_snapshot(path, "new", snapshot)
        assert path.stat().st_mode & 0o777 == 0o640

    unsafe = tmp_path / "unsafe"
    _write_private(unsafe, "owned marker")
    if os.name == "nt":
        _grant_everyone_read(unsafe)
        refused = "not owner-only"
    else:
        os.chmod(unsafe, 0o666)
        refused = "writable by group or others"
    with pytest.raises(OpenCodeAdapterFileError, match=refused):
        read_text_snapshot(unsafe)


def test_appeared_disappeared_and_oversized_write_are_refused(tmp_path: Path) -> None:
    appeared = tmp_path / "appeared"
    missing = read_text_snapshot(appeared)
    _write_private(appeared, "now here")
    with pytest.raises(OpenCodeAdapterFileError, match="appeared concurrently"):
        write_text_snapshot(appeared, "new", missing)

    disappeared = tmp_path / "disappeared"
    _write_private(disappeared, "old")
    captured = read_text_snapshot(disappeared)
    disappeared.unlink()
    with pytest.raises(OpenCodeAdapterFileError, match="disappeared"):
        remove_snapshot(disappeared, captured)

    with pytest.raises(OpenCodeAdapterFileError, match="too large"):
        large = tmp_path / "large"
        write_text_snapshot(large, "x" * 1_048_577, read_text_snapshot(large))


def test_parent_symlink_and_wrong_owner_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    linked = tmp_path / "linked"
    linked.symlink_to(real, target_is_directory=True)
    path = linked / "new"
    with pytest.raises(OpenCodeAdapterFileError, match="parent is unsafe"):
        write_text_snapshot(path, "x", read_text_snapshot(path))

    writable_parent = tmp_path / "writable"
    writable_parent.mkdir(mode=0o700)
    if os.name == "nt":
        loose = writable_parent / "plugin.js"
        loose.write_text("x", encoding="utf-8")
        _grant_everyone_read(loose)
        with pytest.raises(OpenCodeAdapterFileError, match="not owner-only"):
            read_text_snapshot(loose)
    else:
        os.chmod(writable_parent, 0o777)
        with pytest.raises(OpenCodeAdapterFileError, match="writable by group or others"):
            read_text_snapshot(writable_parent / "plugin.js")

    if hasattr(os, "getuid"):
        owned = tmp_path / "owned"
        _write_private(owned, "x")
        monkeypatch.setattr(os, "getuid", lambda: owned.stat().st_uid + 1)
        with pytest.raises(OpenCodeAdapterFileError, match="not owned"):
            read_text_snapshot(owned)


def test_remove_missing_snapshot_is_noop(tmp_path: Path) -> None:
    path = tmp_path / "missing"
    remove_snapshot(path, read_text_snapshot(path))
    assert not path.exists()


def test_write_and_remove_under_a_parent_without_read_permission(tmp_path: Path) -> None:
    """Publish and remove safely when the parent permits only writing and traversal."""
    parent = tmp_path / "private"
    parent.mkdir(mode=0o700)
    path = parent / "config.json"
    _write_private(path, "original configuration")
    snapshot = read_text_snapshot(path)
    parent.chmod(0o300)
    try:
        write_text_snapshot(path, "updated configuration", snapshot)
        assert path.read_text() == "updated configuration"
        _assert_owner_only(path, mode=0o600)
        remove_snapshot(path, read_text_snapshot(path))
        assert not path.exists()
    finally:
        parent.chmod(0o700)
    assert list(parent.iterdir()) == []


def test_owned_configuration_is_read_and_a_foreign_posix_leaf_is_refused(tmp_path: Path) -> None:
    """Read actual owner data and reject a foreign POSIX leaf before opening it."""
    owned = tmp_path / "owned.json"
    owned.write_text("owned configuration")
    apply_owner_only_file(owned)
    assert read_text_snapshot(owned).text == "owned configuration"

    if hasattr(os, "getuid"):
        configured = os.environ.get("SYNAPSE_TEST_FOREIGN_OWNER_FILE")
        assert configured, "Provide the native foreign-owner fixture described in CONTRIBUTING.md"
        foreign = Path(configured)
        before = foreign.lstat()
        parent = foreign.parent.stat()
        assert stat.S_ISREG(before.st_mode) and before.st_uid != os.getuid()
        assert parent.st_uid == os.getuid() and not parent.st_mode & 0o022
        with pytest.raises(OpenCodeAdapterFileError) as failure:
            read_text_snapshot(foreign)
        assert str(failure.value) == f"OpenCode adapter path is not owned by this user: {foreign}"
        assert foreign.lstat() == before


@pytest.mark.parametrize("boundary", ["open", "tempfile.mkstemp"])
def test_real_replacement_between_snapshot_and_publication_is_refused(
    tmp_path: Path, boundary: str
) -> None:
    """An audit barrier schedules a real rename; it never substitutes syscall results."""
    path = tmp_path / "config.json"
    replacement = tmp_path / "replacement.json"
    _write_private(path, "original")
    _write_private(replacement, "owner edit")
    program = r"""
import sys
from pathlib import Path
from synapse_channel.opencode_adapter_files import (
    OpenCodeAdapterFileError, read_text_snapshot, write_text_snapshot,
)
path, replacement = map(Path, sys.argv[1:3])
boundary = sys.argv[3]
snapshot = read_text_snapshot(path)
armed = True
def move_at_boundary(event, args):
    global armed
    if armed and event == boundary and (boundary != "open" or args[0] == str(path)):
        armed = False
        replacement.replace(path)
sys.addaudithook(move_at_boundary)
try:
    if boundary == "open":
        read_text_snapshot(path)
    else:
        write_text_snapshot(path, "adapter edit", snapshot)
except OpenCodeAdapterFileError as exc:
    reason = "changed while opening" if boundary == "open" else "changed concurrently"
    assert reason in str(exc)
else:
    raise AssertionError("the concurrent owner replacement was overwritten")
assert not armed
assert path.read_text() == "owner edit"
assert list(path.parent.glob(".config.json.*")) == []
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(path), str(replacement), boundary],
        capture_output=True,
        text=True,
        check=False,
        timeout=HANG_GUARD_SECONDS,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert path.read_text() == "owner edit"


def test_concurrently_created_parent_preserves_the_owners_existing_file(tmp_path: Path) -> None:
    """A real mkdir collision accepts a private directory without replacing its contents."""
    path = tmp_path / "parent" / "config.json"
    program = r"""
import sys
from pathlib import Path
from synapse_channel.opencode_adapter_files import read_text_snapshot, write_text_snapshot

path = Path(sys.argv[1])
snapshot = read_text_snapshot(path)
armed = True
def create_at_boundary(event, args):
    global armed
    if armed and event == "os.mkdir" and Path(args[0]) == path.parent:
        armed = False
        path.parent.mkdir(mode=0o700)
        (path.parent / "owner.txt").write_text("retain owner content")
sys.addaudithook(create_at_boundary)
write_text_snapshot(path, "adapter configuration", snapshot)
assert not armed
assert path.read_text() == "adapter configuration"
assert (path.parent / "owner.txt").read_text() == "retain owner content"
assert sorted(item.name for item in path.parent.iterdir()) == ["config.json", "owner.txt"]
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(path)],
        capture_output=True,
        text=True,
        check=False,
        timeout=HANG_GUARD_SECONDS,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert read_text_snapshot(path).text == "adapter configuration"
    assert (path.parent / "owner.txt").read_text() == "retain owner content"
