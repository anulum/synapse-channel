# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — one advisory lock, held and refused, on this host
"""The public advisory lock holds one file and refuses a second taker."""

from __future__ import annotations

import errno
import inspect
import os
import stat
import sys
from pathlib import Path
from typing import Any

import pytest

import synapse_channel.advisory_lock as advisory_lock
from synapse_channel.advisory_lock import locked
from synapse_channel.core.secure_path import (
    SecurePathError,
    assert_owner_only_dir_path,
    assert_owner_only_file_path,
)


def test_two_shared_holders_overlap_on_posix_and_exclude_each_other_on_windows(
    tmp_path: Path,
) -> None:
    """Two shared holders overlap on POSIX; Windows takes its exclusive byte lock for both.

    An exclusive lock on POSIX would refuse the second holder. On Windows the
    module's documented contract is that readers still exclude one another.
    """
    path = tmp_path / "nest" / "lock"

    with locked(path, blocking=False, purpose="advisory lock test", shared=True) as first:
        assert first is True
        with locked(path, blocking=False, purpose="advisory lock test", shared=True) as second:
            assert second is (sys.platform != "win32")


def test_an_exclusive_request_is_refused_while_a_shared_lock_is_held(tmp_path: Path) -> None:
    """A shared holder refuses an exclusive request, on POSIX and on Windows."""
    path = tmp_path / "nest" / "lock"

    with locked(path, blocking=False, purpose="advisory lock test", shared=True) as shared:
        assert shared is True
        with locked(path, blocking=False, purpose="advisory lock test") as exclusive:
            assert exclusive is False


def test_a_shared_request_is_refused_while_an_exclusive_lock_is_held(tmp_path: Path) -> None:
    """An exclusive holder refuses a shared request, on POSIX and on Windows."""
    path = tmp_path / "nest" / "lock"

    with locked(path, blocking=False, purpose="advisory lock test") as exclusive:
        assert exclusive is True
        with locked(path, blocking=False, purpose="advisory lock test", shared=True) as shared:
            assert shared is False


def test_a_second_taker_does_not_hold_the_lock(tmp_path: Path) -> None:
    """One holder excludes another, and the file can be held again after release."""
    path = tmp_path / "nest" / "lock"

    with locked(path, blocking=False, purpose="advisory lock test") as held:
        assert held is True
        with locked(path, blocking=False, purpose="advisory lock test") as other:
            assert other is False

    with locked(path, blocking=False, purpose="advisory lock test") as again:
        assert again is True


def _hold(path: Path) -> int:
    """Open ``path`` so unlink can proceed while this descriptor stays open."""
    return advisory_lock._open_lock(path, removable=True)


def _replace(path: Path) -> int:
    """Return a descriptor for ``path``, then replace or drop that name.

    POSIX can create the replacement while the old descriptor lives. Windows
    keeps the name delete-pending until the last handle closes, and that
    create is access denied.
    """
    stale = _hold(path)
    os.unlink(path)
    try:
        replacement = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0), 0o600)
    except PermissionError:
        return stale
    os.close(replacement)
    return stale


def test_a_stale_inode_does_not_own_the_replaced_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A descriptor opened before unlink must not count as the owner of the new file."""
    path = tmp_path / "nest" / "lock"
    path.parent.mkdir()
    path.write_bytes(b"")
    stale = _replace(path)
    calls = {"n": 0}
    real_open = advisory_lock._open_lock

    def opener(target: Path, *, removable: bool) -> int:
        calls["n"] += 1
        if calls["n"] == 1:
            return stale
        return real_open(target, removable=removable)

    monkeypatch.setattr(advisory_lock, "_open_lock", opener)
    with locked(path, blocking=False, purpose="advisory lock test", removable=True) as held:
        assert held is True
        with locked(path, blocking=False, purpose="advisory lock test", removable=True) as other:
            assert other is False


def test_a_missing_path_after_open_is_opened_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An unlinked name is not owned; the next open creates the file and holds it."""
    path = tmp_path / "nest" / "lock"
    path.parent.mkdir()
    path.write_bytes(b"")
    stale = _hold(path)
    os.unlink(path)
    calls = {"n": 0}
    real_open = advisory_lock._open_lock

    def opener(target: Path, *, removable: bool) -> int:
        calls["n"] += 1
        if calls["n"] == 1:
            return stale
        return real_open(target, removable=removable)

    monkeypatch.setattr(advisory_lock, "_open_lock", opener)
    with locked(path, blocking=False, purpose="advisory lock test", removable=True) as held:
        assert held is True
        assert path.is_file()
        with locked(path, blocking=False, purpose="advisory lock test", removable=True) as other:
            assert other is False


def test_a_name_that_never_matches_is_not_acquired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A few replaced inodes end as not acquired, and the new file stays free."""
    path = tmp_path / "nest" / "lock"
    path.parent.mkdir()
    path.write_bytes(b"")
    stale = _replace(path)

    def opener(target: Path, *, removable: bool) -> int:
        del target, removable
        return os.dup(stale)

    monkeypatch.setattr(advisory_lock, "_open_lock", opener)
    with locked(path, blocking=False, purpose="advisory lock test", removable=True) as held:
        assert held is False
    os.close(stale)
    monkeypatch.undo()
    with locked(path, blocking=False, purpose="advisory lock test", removable=True) as again:
        assert again is True


def test_an_open_error_that_is_not_a_moved_name_is_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A disk error while opening is not reported as a lock someone else holds."""

    def opener(target: Path, *, removable: bool) -> int:
        del target, removable
        raise OSError(errno.EIO, "disk")

    monkeypatch.setattr(advisory_lock, "_open_lock", opener)
    path = tmp_path / "nest" / "lock"
    with pytest.raises(OSError, match="disk"):
        with locked(path, blocking=False, purpose="advisory lock test", removable=True):
            pass
    assert advisory_lock._delete_pending(OSError(errno.EACCES, "posix"), path) is False


def test_windows_access_denied_while_pending_is_not_acquired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``ERROR_ACCESS_DENIED`` on a pending name is a moved name, not unavailable.

    On this Windows host an unlink of a delete-shared file removes the name,
    so the next ``OPEN_ALWAYS`` creates a new file. The denial itself is what
    a pending name returns; the opener raises it and the lock is not acquired.
    """
    if sys.platform != "win32":
        return

    def opener(target: Path, *, removable: bool) -> int:
        del removable
        raise OSError(5, "Access is denied", str(target), 5)

    monkeypatch.setattr(advisory_lock, "_open_lock", opener)
    path = tmp_path / "nest" / "lock"
    with locked(path, blocking=False, purpose="advisory lock test", removable=True) as acquired:
        assert acquired is False


def test_a_lock_error_other_than_contention_is_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A descriptor the platform cannot lock is an error, never a lock someone else holds.

    The platform's own primitive fails: the C runtime byte lock on Windows,
    ``flock`` elsewhere.
    """

    def broken(*args: Any) -> None:
        del args
        raise OSError(errno.EBADF, "Bad file descriptor")

    primitive = "msvcrt.locking" if sys.platform == "win32" else "fcntl.flock"
    monkeypatch.setattr(f"synapse_channel.advisory_lock.{primitive}", broken)
    with pytest.raises(OSError) as raised:
        with locked(tmp_path / "nest" / "lock", blocking=False, purpose="advisory lock test"):
            pass
    assert raised.value.errno == errno.EBADF


def test_a_directory_at_a_removable_lock_name_is_refused(tmp_path: Path) -> None:
    """A directory is never taken as the lock file.

    On Windows the delete-sharing open of a directory is denied, and a name
    that can still be stated is no pending deletion, so the denial is raised
    rather than read as a moved name. Elsewhere the open refuses a directory.
    """
    path = tmp_path / "nest" / "lock"
    # The first lock makes the owner-only parent; then a directory takes the lock's name.
    with locked(tmp_path / "nest" / "first", blocking=False, purpose="advisory lock test"):
        pass
    path.mkdir()
    expected = PermissionError if sys.platform == "win32" else IsADirectoryError
    with pytest.raises(expected):
        with locked(path, blocking=False, purpose="advisory lock test", removable=True):
            pass
    assert path.is_dir()


def _failing_after_create(path: Path, step: str, monkeypatch: pytest.MonkeyPatch) -> int:
    """Make the open of a new removable lock fail at ``step``; return the errno to expect.

    On Windows the file is created first, then made owner-only (``mode``),
    then turned into a C runtime descriptor (``descriptor``); either failure
    must close the new handle. Elsewhere one ``open`` creates the file with
    its mode, so that open is what fails.
    """
    if sys.platform == "win32":
        if step == "mode":
            real_chmod = os.chmod

            def refusing(target: Any, mode: int, *args: Any, **kwargs: Any) -> None:
                if Path(target) == path:
                    raise PermissionError(errno.EACCES, "Access is denied", str(target))
                real_chmod(target, mode, *args, **kwargs)

            monkeypatch.setattr(os, "chmod", refusing)
            return errno.EACCES

        def full(handle: int, flags: int) -> int:
            del handle, flags
            raise OSError(errno.EMFILE, "Too many open files")

        monkeypatch.setattr("msvcrt.open_osfhandle", full)
        return errno.EMFILE
    real_open = os.open

    def opening(target: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if Path(target) == path:
            raise OSError(errno.EMFILE, "Too many open files", str(target))
        return real_open(target, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", opening)
    return errno.EMFILE


@pytest.mark.parametrize("step", ["mode", "descriptor"])
def test_a_removable_lock_whose_open_fails_leaves_the_name_usable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """The failure is raised, and nothing of the failed open holds the name afterwards.

    A delete-sharing handle left open on Windows would keep the removed name
    pending, so the lock could not be taken again.
    """
    path = tmp_path / "nest" / "lock"
    with locked(tmp_path / "nest" / "first", blocking=False, purpose="advisory lock test"):
        pass
    expected = _failing_after_create(path, step, monkeypatch)
    with pytest.raises(OSError) as raised:
        with locked(path, blocking=False, purpose="advisory lock test", removable=True):
            pass
    monkeypatch.undo()
    assert raised.value.errno == expected
    path.unlink(missing_ok=True)
    with locked(path, blocking=False, purpose="advisory lock test", removable=True) as again:
        assert again is True


def test_default_private_parent_is_true_and_enforces_owner_only_parent(tmp_path: Path) -> None:
    """Omitting ``private_parent`` keeps the strict owner-only parent directory floor."""
    parameter = inspect.signature(locked).parameters["private_parent"]
    assert parameter.default is True

    parent = tmp_path / "loose-parent"
    parent.mkdir()
    if os.name == "posix":
        os.chmod(parent, 0o755)
        assert stat.S_IMODE(parent.stat().st_mode) == 0o755

    with locked(parent / "lock", blocking=False, purpose="advisory lock test") as held:
        assert held is True

    if os.name == "posix":
        assert stat.S_IMODE(parent.stat().st_mode) == 0o700
    else:
        assert_owner_only_dir_path(parent, purpose="advisory lock test")


def test_private_parent_false_preserves_parent_mode_and_excludes_second_taker(
    tmp_path: Path,
) -> None:
    """``private_parent=False`` keeps a 0755 parent untouched and still locks owner-only."""
    parent = tmp_path / "shared-parent"
    parent.mkdir()
    if os.name == "posix":
        os.chmod(parent, 0o755)
    lock_path = parent / "events.db.writer.lock"

    with locked(
        lock_path,
        blocking=False,
        purpose="hub event store writer lock",
        private_parent=False,
    ) as first:
        assert first is True
        with locked(
            lock_path,
            blocking=False,
            purpose="hub event store writer lock",
            private_parent=False,
        ) as second:
            assert second is False
        assert_owner_only_file_path(lock_path, purpose="hub event store writer lock")
        if os.name == "posix":
            assert stat.S_IMODE(parent.stat().st_mode) == 0o755
            assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600

    with locked(
        lock_path,
        blocking=False,
        purpose="hub event store writer lock",
        private_parent=False,
    ) as reacquired:
        assert reacquired is True

    nested_lock = tmp_path / "fresh-parent" / "nested" / "events.db.writer.lock"
    with locked(
        nested_lock,
        blocking=False,
        purpose="hub event store writer lock",
        private_parent=False,
    ) as created:
        assert created is True
        assert_owner_only_file_path(nested_lock, purpose="hub event store writer lock")


def test_private_parent_false_refuses_loose_foreign_symlink_and_fifo_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``private_parent=False`` refuses pre-created loose, foreign, symlink, or FIFO locks."""
    if os.name != "posix":
        return

    loose = tmp_path / "loose.writer.lock"
    loose.write_bytes(b"")
    os.chmod(loose, 0o666)
    with pytest.raises(SecurePathError, match="accessible by other users"):
        with locked(
            loose,
            blocking=False,
            purpose="hub event store writer lock",
            private_parent=False,
        ):
            pass

    owned = tmp_path / "foreign.writer.lock"
    owned.write_bytes(b"")
    os.chmod(owned, 0o600)
    foreign_uid = owned.stat().st_uid + 1
    monkeypatch.setattr("synapse_channel.core.secure_path.os.geteuid", lambda: foreign_uid)
    with pytest.raises(SecurePathError, match="not owned by the effective user"):
        with locked(
            owned,
            blocking=False,
            purpose="hub event store writer lock",
            private_parent=False,
        ):
            pass
    monkeypatch.undo()

    sentinel = tmp_path / "sentinel.txt"
    sentinel.write_text("untouched", encoding="utf-8")
    os.chmod(sentinel, 0o600)
    symlink_lock = tmp_path / "link.writer.lock"
    symlink_lock.symlink_to(sentinel)
    with pytest.raises(OSError):
        with locked(
            symlink_lock,
            blocking=False,
            purpose="hub event store writer lock",
            private_parent=False,
        ):
            pass
    assert sentinel.read_text(encoding="utf-8") == "untouched"

    fifo_lock = tmp_path / "fifo.writer.lock"
    os.mkfifo(fifo_lock, 0o600)
    with pytest.raises(SecurePathError, match="not a regular file"):
        with locked(
            fifo_lock,
            blocking=False,
            purpose="hub event store writer lock",
            private_parent=False,
        ):
            pass
