# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — create a new owner-only output file, never replacing one
"""Write a report or a secret to a new owner-only file.

Several commands write a signed or evidential document to ``--out``, and others a
key or a token. They share one rule: the file is created new and for this account
alone before its first byte is written, the content is flushed and synced, and a
write that fails part-way leaves no file behind. An existing file is never replaced,
except by :func:`replace_owner_only_text` and :func:`replace_owner_only`, for a file that
is written again. A process that is killed while it replaces a file leaves the unfinished
one behind; :func:`remove_unfinished_beside` takes such files away later.
"""

from __future__ import annotations

import contextlib
import os
import re
import secrets
import stat
from collections.abc import Iterable
from pathlib import Path

from synapse_channel.core.private_file import open_private_file
from synapse_channel.core.secure_path import open_new_owner_only_file

UNFINISHED_AFTER_SECONDS = 86_400.0
"""Age from which an unfinished file has no writer any more: one day."""

_STAGED_NAME = re.compile(r"\.private-[0-9a-f]{16}\.tmp")


def write_new_owner_only_text(path: str | Path, text: str, *, secret: bool = False) -> None:
    """Create ``path`` as a new owner-only UTF-8 file holding ``text``.

    An existing file raises :class:`FileExistsError` and is left untouched. A file
    that cannot be written raises :class:`OSError`, and nothing of it stays.

    Parameters
    ----------
    path : str | Path
        File to create; ``~`` is expanded and an existing file is refused.
    text : str
        Text to write.
    secret : bool, default=False
        Refuse a file system that cannot restrict the file to this account.
    """
    file = Path(path).expanduser()
    file.parent.mkdir(parents=True, exist_ok=True)
    _fill(file, text, strict=secret)


def replace_owner_only_text(path: str | Path, text: str) -> None:
    """Write ``text`` to ``path`` whole, for this account alone, in place of a former file.

    The text goes to a new file beside ``path``, closed to other accounts before its
    first byte, and takes the name at the end. A reader sees the former file or the
    whole new one. A failure leaves the former file as it was, and nothing else.

    Parameters
    ----------
    path : str | Path
        File to write; missing folders are created. A link is replaced, not followed.
    text : str
        Text to write as UTF-8, with its line ends as they are.
    """
    replace_owner_only(path, (text.encode("utf-8"),))


def replace_owner_only(path: str | Path, parts: Iterable[bytes]) -> None:
    """Write ``parts`` one after the other as :func:`replace_owner_only_text` writes a text.

    A file that is too large to hold in memory is written this way.

    Parameters
    ----------
    path : str | Path
        File to write; missing folders are created. A link is replaced, not followed.
    parts : Iterable[bytes]
        Content in order. An iterator may read the former file; it is used up before the
        new file takes the name.

    Raises
    ------
    BaseException
        What stopped the writing, once the unfinished file is gone.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    # The name is short and does not contain the target's, which may use the whole length.
    staged = target.parent / f".private-{secrets.token_hex(8)}.tmp"
    descriptor = open_private_file(staged)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.writelines(parts)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(staged, target)
    except BaseException:
        staged.unlink(missing_ok=True)
        raise


def remove_unfinished_beside(target: Path, *, now: float) -> list[Path]:
    """Remove the files that a killed writer of ``target`` left in its folder.

    A file goes when its name is one that this module gives, or the one that releases up
    to 0.99.81 gave beside ``target`` (its name, eight characters and ``.tmp``), it is a
    regular file of the account that owns ``target``, and nobody wrote to it for
    :data:`UNFINISHED_AFTER_SECONDS`. Such a file was never finished, so nothing refers
    to it. What the system does not show or let go stays, the search goes on with the
    next one, and no error leaves this function.

    Parameters
    ----------
    target : Path
        File whose folder is searched, without its subfolders.
    now : float
        Present time in seconds since the epoch.

    Returns
    -------
    list[Path]
        The removed files in the order of their names.
    """
    former = re.compile(re.escape(target.name) + r"\.[a-z0-9_]{8}\.tmp")
    removed: list[Path] = []
    with contextlib.suppress(OSError):
        owner = target.stat().st_uid
        for file in sorted(target.parent.iterdir()):
            if not (_STAGED_NAME.fullmatch(file.name) or former.fullmatch(file.name)):
                continue
            with contextlib.suppress(OSError):
                found = file.lstat()
                idle = now - found.st_mtime >= UNFINISHED_AFTER_SECONDS
                if idle and stat.S_ISREG(found.st_mode) and found.st_uid == owner:
                    file.unlink()
                    removed.append(file)
    return removed


def write_new_secret(path: Path, secret: str | bytes) -> None:
    """Create ``path`` for this account alone and write ``secret`` into it.

    The file is closed to other accounts before the first byte is written. On
    Windows a file that is closed afterwards could be opened in between by every
    account that may read the folder. Errors are those of
    :func:`write_new_owner_only_text`.

    Parameters
    ----------
    path : Path
        File to create in an existing folder.
    secret : str | bytes
        Key or token to write; text is written as UTF-8.
    """
    _fill(path, secret, strict=True)


def _fill(file: Path, content: str | bytes, *, strict: bool) -> None:
    """Create ``file`` and write ``content``, or leave no file."""
    descriptor = open_new_owner_only_file(file, strict=strict)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content if isinstance(content, bytes) else content.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        file.unlink(missing_ok=True)
        raise
