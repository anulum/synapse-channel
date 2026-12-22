# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — write user units without losing what an operator changed
"""Write a systemd user unit and keep the text it replaces.

An operator may have changed an installed unit, for example added an option to
the hub's ``ExecStart``. Installing a unit again replaces that text. The former
text therefore stays beside the new one, and the installer names every option
that the new ``ExecStart`` lacks or sets to another value. Only the names are
printed, because a value can be a secret.

The copy is named after the digest of its content, so the same text is kept
once and no copy is ever overwritten. systemd ignores it: its name does not end
in a unit type.
"""

from __future__ import annotations

import os
import shlex
import stat
from hashlib import sha256
from pathlib import Path

from synapse_channel.terminal_text import terminal_text


def _start_options(text: str) -> dict[tuple[str, str], None]:
    """Return the options of every ``ExecStart`` in a unit text, in order."""
    options: dict[tuple[str, str], None] = {}
    for line in text.replace("\\\n", " ").splitlines():
        key, _, command = line.partition("=")
        if key.strip() != "ExecStart":
            continue
        try:
            words = shlex.split(command)
        except ValueError:
            words = command.split()
        for word, following in zip(words, [*words[1:], ""], strict=True):
            if word.startswith("--"):
                name, joined, value = word.partition("=")
                if not joined and not following.startswith("-"):
                    value = following
                options[name, value] = None
    return options


def lost_start_options(former: str, present: str) -> tuple[str, ...]:
    """Name the options a former unit text had and the present one lacks.

    Parameters
    ----------
    former : str
        Unit text that is being replaced.
    present : str
        Unit text that replaces it.

    Returns
    -------
    tuple[str, ...]
        Names in the order of the former ``ExecStart``, each once. An option
        that both texts have with different values is named too. ``--name value``
        and ``--name=value`` are the same option.
    """
    kept = _start_options(present)
    return tuple(
        dict.fromkeys(name for name, value in _start_options(former) if (name, value) not in kept)
    )


def keep_former_text(path: Path, former: bytes) -> Path:
    """Store a replaced unit text beside its unit and return the copy's path.

    Parameters
    ----------
    path : Path
        Installed unit that is about to be replaced.
    former : bytes
        Its present content.

    Returns
    -------
    Path
        The copy, readable by nobody who could not read the unit.
    """
    copy = path.with_name(f"{path.name}.before-{sha256(former).hexdigest()[:12]}")
    mode = stat.S_IMODE(path.stat().st_mode) & 0o666
    try:
        descriptor = os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    except FileExistsError:
        return copy
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(former)
    return copy


def write_unit(path: Path, body: str) -> list[str]:
    """Write one unit file and report what happened to a former one.

    Parameters
    ----------
    path : Path
        Unit file in an existing directory.
    body : str
        Text of the unit.

    Returns
    -------
    list[str]
        Lines for the operator: the written file, and for a replaced text the
        copy of it and the options that the new ``ExecStart`` lacks.
    """
    try:
        former = path.read_bytes()
    except FileNotFoundError:
        former = body.encode("utf-8")
    lines = [f"wrote {path}"]
    if former != body.encode("utf-8"):
        lines.append(f"kept the former text in {keep_former_text(path, former)}")
        lost = lost_start_options(former.decode("utf-8", errors="replace"), body)
        if lost:
            lines.append(
                f"attention: the former {path.name} had options that the new one lacks or sets "
                f"otherwise: {terminal_text(', '.join(lost))}; to keep them, add a drop-in with: "
                f"systemctl --user edit {path.name}"
            )
    path.write_text(body, encoding="utf-8")
    return lines
