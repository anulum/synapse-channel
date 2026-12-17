# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — group write accepted only for the owner's own private group
"""Decide whether a path's write bits let anyone but its owner write to it.

Ubuntu and Debian give each user a private group named after the user, whose
only member is that user, and the default umask 0002. A directory such a user
creates is 0775 and a file 0664: group-writable, but the group holds nobody
else. The checks of a user's own existing directories and non-secret files
accept that case and no other.

A group-writable path passes only when all of these hold: it is not writable by
others; it belongs to the expected user; a regular file carries no set-id bit;
its group is the owner's primary group, named as the owner, with no other
member; no other account has that group as its primary group; and no extended
ACL (POSIX or NFSv4) is attached, since an ACL mask reuses the group bits and
could grant another user write. Whatever the user database or the ACL check
cannot prove is refused.

The account check enumerates the user database with ``pwd.getpwall``. A
directory service that does not enumerate cannot be proven this way, and its
shared groups normally fail the name check. A platform without
``os.getxattr`` is refused. Paths Synapse creates itself, secrets and
protected-write roots never use this rule; they stay owner-only.
"""

from __future__ import annotations

import errno
import os
import stat

__all__ = ["ACL_ATTRIBUTES", "UNSAFE_WRITE_BITS", "write_bits_refusal"]

UNSAFE_WRITE_BITS = 0o022
"""The group and other write bits."""
ACL_ATTRIBUTES = ("system.posix_acl_access", "system.nfs4_acl")
"""Extended attributes that carry an access ACL on Linux."""
_ABSENT_ATTRIBUTE = frozenset({errno.ENODATA, errno.EOPNOTSUPP, errno.ENOTSUP})


def write_bits_refusal(
    info: os.stat_result, target: int | str | os.PathLike[str], *, expected_uid: int
) -> str | None:
    """Return why the path's write bits let someone other than its owner write, or ``None``.

    Parameters
    ----------
    info : os.stat_result
        The path's status, taken without following a final symbolic link.
    target : int | str | os.PathLike[str]
        An open descriptor of the same object, or its path. A path is read
        without following a final symbolic link.
    expected_uid : int
        The user who must own a group-writable path.

    Returns
    -------
    str | None
        ``None`` when no write bit is set for group or others, or when the only
        such bit is the group's and the group is provably the owner's private
        group; otherwise the reason for the refusal.

    Examples
    --------
    >>> import os
    >>> info = os.stat_result((0o100644, 0, 0, 1, 1000, 1000, 0, 0, 0, 0))
    >>> write_bits_refusal(info, "unused", expected_uid=1000) is None
    True
    >>> world = os.stat_result((0o100666, 0, 0, 1, 1000, 1000, 0, 0, 0, 0))
    >>> write_bits_refusal(world, "unused", expected_uid=1000)
    'writable by others'
    >>> foreign = os.stat_result((0o100664, 0, 0, 1, 1001, 1001, 0, 0, 0, 0))
    >>> write_bits_refusal(foreign, "unused", expected_uid=1000)
    'group-writable and owned by another user'
    """
    mode = stat.S_IMODE(info.st_mode)
    if not mode & UNSAFE_WRITE_BITS:
        return None
    if mode & stat.S_IWOTH:
        return "writable by others"
    if info.st_uid != expected_uid:
        return "group-writable and owned by another user"
    if stat.S_ISREG(info.st_mode) and mode & (stat.S_ISUID | stat.S_ISGID):
        return "group-writable with a set-id bit"
    return _private_group_refusal(info.st_gid, expected_uid) or _acl_refusal(target)


def _private_group_refusal(gid: int, uid: int) -> str | None:
    """Return why ``gid`` is not ``uid``'s private group, or ``None`` when it provably is."""
    try:
        import grp
        import pwd
    except ImportError:
        return "group-writable and the user database is unavailable"
    try:
        owner = pwd.getpwuid(uid)
        group = grp.getgrgid(gid)
        accounts = pwd.getpwall()
    except (KeyError, OSError):
        return "group-writable and its owner or group is unknown"
    if gid != owner.pw_gid or not owner.pw_name or group.gr_name != owner.pw_name:
        return "group-writable by a group other than the owner's private group"
    if any(member != owner.pw_name for member in group.gr_mem):
        return "group-writable by a group with other members"
    if any(account.pw_uid != uid and account.pw_gid == gid for account in accounts):
        return "group-writable by a group that is another account's primary group"
    return None


def _acl_refusal(target: int | str | os.PathLike[str]) -> str | None:
    """Return why an extended ACL may grant write, or ``None`` when none is attached."""
    getxattr = getattr(os, "getxattr", None)
    if getxattr is None:
        return "group-writable and extended ACLs cannot be checked here"
    for name in ACL_ATTRIBUTES:
        try:
            if isinstance(target, int):
                getxattr(target, name)
            else:
                getxattr(target, name, follow_symlinks=False)
        except OSError as error:
            if error.errno in _ABSENT_ATTRIBUTE:
                continue
            return f"group-writable and its {name} attribute cannot be read"
        return "group-writable with an extended ACL"
    return None
