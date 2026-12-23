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
write that fails part-way leaves no file behind. An existing file is never replaced.
"""

from __future__ import annotations

import os
from pathlib import Path

from synapse_channel.core.secure_path import open_new_owner_only_file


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
