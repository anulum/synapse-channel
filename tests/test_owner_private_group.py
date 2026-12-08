# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — group write passes only for a provable owner private group
"""Hold ``core.owner_private_group`` to every condition of the private-group rule.

The user database is replaced per test, so the result does not depend on the
host's accounts: a CI runner's primary group is shared, while a stock Ubuntu
desktop user has a private group. Files and directories are real. The ACL
check is faked where a case is about something else, so the cases hold on
POSIX hosts without extended attributes too; one case writes a real POSIX ACL
where the platform can.
"""

from __future__ import annotations

import errno
import os
import stat
import struct
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from _platform_caps import requires_posix_mode_bits
from synapse_channel.core.owner_private_group import write_bits_refusal

if TYPE_CHECKING:
    import grp
    import pwd

pytestmark = requires_posix_mode_bits
OWNER = "alice"
POSIX_ACL = "system.posix_acl_access"
Install = Callable[..., None]


def _uid() -> int:
    return os.geteuid()


def _account(name: str, uid: int, gid: int) -> pwd.struct_passwd:
    import pwd

    return pwd.struct_passwd((name, "x", uid, gid, "", "/home/" + name, "/bin/sh"))


def _absent(target: object, name: str, **_options: object) -> bytes:
    raise OSError(errno.ENODATA, "no data")


@pytest.fixture
def no_acl(monkeypatch: pytest.MonkeyPatch) -> None:
    """Report no extended ACL, whether or not the platform has extended attributes."""
    monkeypatch.setattr(os, "getxattr", _absent, raising=False)


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch) -> Install:
    """Return an installer of a user database in which ``gid`` is the owner's private group."""
    import grp
    import pwd

    uid = _uid()

    def install(
        gid: int,
        *,
        owner_gid: int | None = None,
        group_name: str = OWNER,
        members: tuple[str, ...] = (),
        others: tuple[tuple[str, int, int], ...] = (),
        missing: str = "",
    ) -> None:
        owner = _account(OWNER, uid, gid if owner_gid is None else owner_gid)
        extra = [_account(name, uid + offset, other_gid) for name, offset, other_gid in others]

        def getpwuid(requested: int) -> pwd.struct_passwd:
            if missing == "owner" or requested != uid:
                raise KeyError(requested)
            return owner

        def getgrgid(requested: int) -> grp.struct_group:
            if missing == "group":
                raise KeyError(requested)
            return grp.struct_group((group_name, "x", requested, list(members)))

        monkeypatch.setattr(pwd, "getpwuid", getpwuid)
        monkeypatch.setattr(grp, "getgrgid", getgrgid)
        monkeypatch.setattr(pwd, "getpwall", lambda: [owner, *extra])

    return install


@pytest.fixture
def shared_file(tmp_path: Path) -> Iterator[Path]:
    """Yield a regular file owned by the test user with mode 0664."""
    path = tmp_path / "file"
    path.write_bytes(b"x")
    path.chmod(0o664)
    yield path


def _refusal(path: Path) -> str | None:
    return write_bits_refusal(path.lstat(), path, expected_uid=_uid())


def _posix_acl_granting_write_to(uid: int) -> bytes:
    """Return a POSIX ACL (version 2) whose extra user entry and mask allow rwx."""
    undefined = 0xFFFFFFFF
    entries = [(0x01, 7, undefined), (0x02, 7, uid), (0x04, 7, undefined)]
    entries += [(0x10, 7, undefined), (0x20, 5, undefined)]
    return struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *entry) for entry in entries)


def test_no_group_or_other_write_bit_is_safe_without_any_lookup(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_bytes(b"x")
    path.chmod(0o644)
    assert _refusal(path) is None


@pytest.mark.parametrize("mode", [0o666, 0o777, 0o646])
def test_other_write_is_refused_even_for_a_private_group(
    shared_file: Path, database: Install, no_acl: None, mode: int
) -> None:
    database(shared_file.lstat().st_gid)
    shared_file.chmod(mode)
    assert _refusal(shared_file) == "writable by others"


def test_a_group_writable_path_of_another_user_is_refused(
    shared_file: Path, database: Install, no_acl: None
) -> None:
    info = shared_file.lstat()
    database(info.st_gid)
    refusal = write_bits_refusal(info, shared_file, expected_uid=_uid() + 1)
    assert refusal == "group-writable and owned by another user"


@pytest.mark.parametrize("bit", [stat.S_ISUID, stat.S_ISGID])
def test_a_set_id_file_is_refused(
    shared_file: Path, database: Install, no_acl: None, bit: int
) -> None:
    database(shared_file.lstat().st_gid)
    shared_file.chmod(0o664 | bit)
    assert _refusal(shared_file) == "group-writable with a set-id bit"


def test_a_private_group_file_and_directory_are_accepted(
    tmp_path: Path, shared_file: Path, database: Install, no_acl: None
) -> None:
    database(shared_file.lstat().st_gid)
    directory = tmp_path / "directory"
    directory.mkdir()
    directory.chmod(0o775)
    assert _refusal(shared_file) is None
    assert _refusal(directory) is None


def test_an_open_descriptor_is_checked_the_same_way(
    tmp_path: Path, database: Install, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "directory"
    directory.mkdir()
    directory.chmod(0o775)
    database(directory.lstat().st_gid)
    seen: list[tuple[object, dict[str, object]]] = []

    def getxattr(target: object, name: str, **options: object) -> bytes:
        seen.append((target, options))
        raise OSError(errno.ENODATA, "no data")

    monkeypatch.setattr(os, "getxattr", getxattr, raising=False)
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        assert write_bits_refusal(os.fstat(descriptor), descriptor, expected_uid=_uid()) is None
    finally:
        os.close(descriptor)
    assert seen == [(descriptor, {}), (descriptor, {})]


def test_a_path_is_read_without_following_its_final_link(
    shared_file: Path, database: Install, monkeypatch: pytest.MonkeyPatch
) -> None:
    database(shared_file.lstat().st_gid)
    seen: list[dict[str, object]] = []

    def getxattr(target: object, name: str, **options: object) -> bytes:
        seen.append(options)
        raise OSError(errno.ENODATA, "no data")

    monkeypatch.setattr(os, "getxattr", getxattr, raising=False)
    assert _refusal(shared_file) is None
    assert seen == [{"follow_symlinks": False}, {"follow_symlinks": False}]


@pytest.mark.parametrize(
    ("options", "reason"),
    [
        ({"owner_gid": -1}, "group other than the owner's private group"),
        ({"group_name": "staff"}, "group other than the owner's private group"),
        ({"members": ("bob",)}, "group with other members"),
        ({"members": (OWNER, "bob")}, "group with other members"),
        ({"missing": "owner"}, "owner or group is unknown"),
        ({"missing": "group"}, "owner or group is unknown"),
    ],
    ids=["not-primary", "group-name", "other-member", "owner-and-other", "no-owner", "no-group"],
)
def test_the_group_must_provably_be_the_owners_alone(
    shared_file: Path, database: Install, no_acl: None, options: dict[str, object], reason: str
) -> None:
    database(shared_file.lstat().st_gid, **options)
    refusal = _refusal(shared_file)
    assert refusal is not None and reason in refusal


@pytest.mark.parametrize("members", [(), (OWNER,)], ids=["no-members", "owner-listed"])
def test_an_empty_group_or_one_listing_only_its_owner_is_accepted(
    shared_file: Path, database: Install, no_acl: None, members: tuple[str, ...]
) -> None:
    database(shared_file.lstat().st_gid, members=members, others=(("bob", 1, -2),))
    assert _refusal(shared_file) is None


def test_another_account_with_the_same_primary_group_is_refused(
    shared_file: Path, database: Install, no_acl: None
) -> None:
    gid = shared_file.lstat().st_gid
    database(gid, others=(("bob", 1, gid),))
    assert _refusal(shared_file) == (
        "group-writable by a group that is another account's primary group"
    )


def test_an_unavailable_user_database_is_refused(
    shared_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "pwd", None)
    assert _refusal(shared_file) == "group-writable and the user database is unavailable"


def test_a_real_posix_acl_granting_another_user_write_is_refused(
    shared_file: Path, database: Install
) -> None:
    database(shared_file.lstat().st_gid)
    if not hasattr(os, "setxattr"):
        # Without extended attributes the rule cannot see an ACL and refuses group write.
        assert _refusal(shared_file) == "group-writable and extended ACLs cannot be checked here"
        return
    os.setxattr(shared_file, POSIX_ACL, _posix_acl_granting_write_to(_uid() + 1))
    assert stat.S_IMODE(shared_file.lstat().st_mode) & 0o070 == 0o070
    assert _refusal(shared_file) == "group-writable with an extended ACL"


def test_an_nfs4_acl_is_refused(
    shared_file: Path, database: Install, monkeypatch: pytest.MonkeyPatch
) -> None:
    database(shared_file.lstat().st_gid)

    def getxattr(target: object, name: str, **_options: object) -> bytes:
        if name == POSIX_ACL:
            raise OSError(errno.ENODATA, "no data")
        return b"acl"

    monkeypatch.setattr(os, "getxattr", getxattr, raising=False)
    assert _refusal(shared_file) == "group-writable with an extended ACL"


@pytest.mark.parametrize("code", [errno.EOPNOTSUPP, errno.ENOTSUP, errno.ENODATA])
def test_a_filesystem_without_acls_is_accepted(
    shared_file: Path, database: Install, monkeypatch: pytest.MonkeyPatch, code: int
) -> None:
    database(shared_file.lstat().st_gid)

    def getxattr(target: object, name: str, **_options: object) -> bytes:
        raise OSError(code, "absent")

    monkeypatch.setattr(os, "getxattr", getxattr, raising=False)
    assert _refusal(shared_file) is None


def test_an_unreadable_acl_attribute_is_refused(
    shared_file: Path, database: Install, monkeypatch: pytest.MonkeyPatch
) -> None:
    database(shared_file.lstat().st_gid)

    def getxattr(target: object, name: str, **_options: object) -> bytes:
        raise OSError(errno.EACCES, "denied")

    monkeypatch.setattr(os, "getxattr", getxattr, raising=False)
    assert _refusal(shared_file) == (
        "group-writable and its system.posix_acl_access attribute cannot be read"
    )


def test_a_platform_without_extended_attributes_is_refused(
    shared_file: Path, database: Install, monkeypatch: pytest.MonkeyPatch
) -> None:
    database(shared_file.lstat().st_gid)
    monkeypatch.delattr(os, "getxattr", raising=False)
    assert _refusal(shared_file) == "group-writable and extended ACLs cannot be checked here"
