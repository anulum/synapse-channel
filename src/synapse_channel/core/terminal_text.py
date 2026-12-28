# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — kernel-safe rendering for untrusted terminal text
"""Render untrusted protocol fields without terminal control sequences."""

from __future__ import annotations

import re
import shlex
import unicodedata
from pathlib import Path

from synapse_channel.core.identifiers import MAX_SENDER_LENGTH

_UNSHOWN = frozenset({"Cc", "Cf", "Cs", "Zl", "Zp"})
"""Unicode categories a terminal acts on or does not show.

They are control, format, surrogate, line separator and paragraph separator.
"""

_IGNORABLE = frozenset(
    {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2065, 0x3164, 0xFFA0}
    | {*range(0x180B, 0x1810), *range(0xFE00, 0xFE10), *range(0xFFF0, 0xFFF9)}
    | {*range(0xE0000, 0xE1000)}
)
"""What Unicode calls ignorable by default outside those categories.

A screen shows nothing for them: fillers, joiners and variation selectors. They are
listed by number, so the answer is the same with every version of the Unicode tables.
"""


def unshown_characters(value: object) -> tuple[str, ...]:
    """Name the characters of ``value`` that a terminal acts on or does not show.

    A reader who judges a text on a screen sees another text than its bytes say when it
    holds one of them. The names have the form ``U+202E``, each once and in order.
    Letters that merely look alike are not found.
    """
    found = {
        ord(each)
        for each in str(value)
        if unicodedata.category(each) in _UNSHOWN or ord(each) in _IGNORABLE
    }
    return tuple(f"U+{codepoint:04X}" for codepoint in sorted(found))


def terminal_text(value: object) -> str:
    """Return ``value`` as one line with every control made visible.

    Chat payloads, identities, and hub result details cross an untrusted wire
    boundary. Printing them verbatim would let ANSI, OSC, carriage-return, bidi,
    or newline controls alter terminal state or impersonate adjacent output.
    Normal text remains unchanged; controls, line and paragraph separators and
    Unicode format/surrogate code points render as explicit escape notation. A
    variation selector stays, because it belongs to many emoji.
    """
    rendered: list[str] = []
    for character in str(value):
        codepoint = ord(character)
        category = unicodedata.category(character)
        if character == "\n":
            rendered.append(r"\n")
        elif character == "\r":
            rendered.append(r"\r")
        elif character == "\t":
            rendered.append(r"\t")
        elif category in _UNSHOWN:
            width = 2 if codepoint <= 0xFF else (4 if codepoint <= 0xFFFF else 8)
            prefix = "x" if width == 2 else ("u" if width == 4 else "U")
            rendered.append(f"\\{prefix}{codepoint:0{width}x}")
        else:
            rendered.append(character)
    return "".join(rendered)


def terminal_name(name: str) -> str:
    """Return a claimed name for one line, cut where a valid name has to end.

    The hub logs a name that it refuses and names it in its answer; one frame may
    carry a name of many hundred thousand characters.
    """
    if len(name) <= MAX_SENDER_LENGTH:
        return terminal_text(name)
    return f"{terminal_text(name[:MAX_SENDER_LENGTH])}… ({len(name)} characters)"


def terminal_chat_line(sender: object, payload: object) -> str:
    """Return one terminal-safe ``sender: payload`` line."""
    return f"{terminal_text(sender)}: {terminal_text(payload)}"


def shell_command_arg(value: object) -> str:
    """Return one terminal-safe, POSIX-shell-safe command argument.

    This helper prevents shell metacharacter expansion in copyable operator
    commands. Callers must still close the receiving command's option parser:
    use :func:`shell_long_option` for long-option values or an explicit ``--``
    before positional arguments that may start with a dash.

    Paths are rendered with forward slashes so the same copyable command is
    valid for POSIX shells even when the validating process runs on Windows.
    """
    if isinstance(value, Path):
        text = value.as_posix()
    else:
        text = terminal_text(value)
    return shlex.quote(text)


def shell_long_option(name: str, value: object) -> str:
    """Return a copyable ``--long-option=value`` shell word.

    Binding the value with ``=`` prevents a leading dash in the value from
    being reinterpreted as a separate option by the receiving CLI.

    Parameters
    ----------
    name : str
        Bare GNU-style long option, such as ``--uri``.
    value : object
        Value, quoted for the shell.

    Returns
    -------
    str
        The quoted ``--name=value`` word.

    Raises
    ------
    ValueError
        If ``name`` is not a bare GNU-style long option.
    """
    if re.fullmatch(r"--[A-Za-z0-9][A-Za-z0-9-]*", name) is None:
        raise ValueError("name must be a bare GNU-style long option")
    return f"{name}={shell_command_arg(value)}"


__all__ = [
    "shell_command_arg",
    "shell_long_option",
    "terminal_chat_line",
    "terminal_text",
]
