# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — plain text of a styled pane capture, without the composer's own hint
"""Turn a styled ``tmux`` capture into the text that the pane rules read.

An empty composer shows a hint of the client, for example a suggested next prompt.
In plain text it looks like a draft of the owner, and a wake must never touch a
draft. The clients draw their hint in faint type and typed text in normal type, so
the capture keeps its styles until the hint has been told apart.
"""

from __future__ import annotations

import re

_CONTROL = re.compile(
    r"\x1b\[(?P<style>[0-9;:]*)m"
    r"|\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b[()][0-9A-Za-z]"
)
"""A style, another control sequence, a link or window text, or a character set."""

_COMPOSER = re.compile(r"(?m)^[ \t]*[›❯](?:[ \t\xa0]|$)")
"""The marker of a composer row, of an earlier turn or of a chosen answer."""

_COMPOSER_END = re.compile(r"\n[ \t]*(?:\n|─{20}|\Z)|\Z")
"""A blank row, a rule or the end of the screen closes the last composer, so one always follows."""

_NOT_A_HINT = re.compile(r"\[|\s*\d+[.)]")
"""Pasted content, which a client shows as ``[…]``, or a numbered answer."""


def _faint_after(style: str, faint: bool) -> bool:
    """Return whether text is faint once the parameters of one style were applied."""
    values = iter(style.split(";"))
    for value in values:
        if value in ("38", "48", "58"):
            # A colour takes the values that follow: 5 and an index, or 2 and three parts.
            for _ in range({"5": 1, "2": 3}.get(next(values, ""), 0)):
                next(values, "")
        elif value.lstrip("0") in ("", "22"):
            faint = False
        elif value.lstrip("0") == "2":
            faint = True
    return faint


def visible_screen(capture: str) -> str:
    """Return the text of a capture; an empty composer loses the client's hint.

    Parameters
    ----------
    capture : str
        Output of ``tmux capture-pane``, with or without styles (``-e``).

    Returns
    -------
    str
        The plain text. The text of the last composer is left out when every
        character of it is faint and it is neither pasted content nor a
        numbered answer. A single normal character keeps the whole text.
    """
    text: list[str] = []
    faint: list[bool] = []
    now = False
    position = 0
    for control in _CONTROL.finditer(capture):
        text.append(capture[position : control.start()])
        faint += [now] * (control.start() - position)
        position = control.end()
        if (style := control["style"]) is not None:
            now = _faint_after(style, now)
    text.append(capture[position:])
    faint += [now] * (len(capture) - position)
    screen = "".join(text)
    composers = list(_COMPOSER.finditer(screen))
    if not composers:
        return screen
    start = composers[-1].end()
    end = next(_COMPOSER_END.finditer(screen, start)).start()
    typed = any(
        not dim and not shown.isspace()
        for shown, dim in zip(screen[start:end], faint[start:end], strict=True)
    )
    if typed or _NOT_A_HINT.search(screen[start:end]):
        return screen
    return screen[:start] + screen[end:]
