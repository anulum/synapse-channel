# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a suggested prompt is no draft, and a draft is never taken for one
"""The styled captures follow rows that the real clients drew in tmux 3.6."""

from __future__ import annotations

import pytest

from synapse_channel.agent_pane_capture import visible_screen
from synapse_channel.agent_pane_state import pane_state

_RULE = "─" * 60
_FAINT = "\x1b[2m"
_END = "\x1b[0m"


def _claude(composer: str) -> str:
    """A ``claude`` screen: a finished turn, the box and a coloured status row."""
    return (
        "❯ an earlier question\n\n✻ Cooked for 3s\n\n"
        f"\x1b[38;2;136;136;136m{_RULE}\n\x1b[39m❯\xa0{composer}\n"
        f"\x1b[38;2;136;136;136m{_RULE}{_END}\n"
        "  \x1b[38;5;110mproject \x1b[38;5;240m│ \x1b[38;5;109mhub ✓\x1b[39m\n"
    )


def _codex(composer: str) -> str:
    """A ``codex`` screen: an answer, the composer on its background and the footer."""
    return (
        f"  Done.\n\n\x1b[1m›{_END}\x1b[38;2;179;177;173m\x1b[48;2;39;42;48m {composer}   \n\n"
        "\x1b[39m\x1b[49m  Model medium\x1b[38;2;122;122;122m · Context 80% left\n"
    )


_SCREENS = {"claude": _claude, "codex": _codex}


@pytest.mark.parametrize("provider", list(_SCREENS))
@pytest.mark.parametrize(
    ("composer", "state"),
    [
        ("", "idle"),
        (f"{_FAINT}yes, go on with the next part{_END}", "idle"),
        (f"{_FAINT}yes, go on\n  with the next part{_END}", "idle"),
        (f"\x1b[02;38;5;2myes, go on{_END}", "idle"),
        # Typed text, wholly or in part, is the owner's draft.
        ("yes, go on", "unknown"),
        (f"/comp{_FAINT}act{_END}", "unknown"),
        (f"{_FAINT}yes, {_END}go on", "unknown"),
        (f"{_FAINT}yes, \x1b[22mgo on", "unknown"),
        (f"{_FAINT}yes, \x1b[mgo on", "unknown"),
        # The 2 of a colour is no style of its own.
        ("\x1b[38;2;10;20;30mgo on", "unknown"),
        ("\x1b[48;5;2mgo on", "unknown"),
        # A client may draw pasted content and a chosen answer in faint type.
        (f"{_FAINT}[Pasted text #1 +20 lines]{_END}", "unknown"),
        (f"{_FAINT}2. No{_END}", "blocked"),
    ],
)
def test_only_a_wholly_faint_hint_leaves_the_composer_empty(
    provider: str, composer: str, state: str
) -> None:
    assert pane_state(provider, visible_screen(_SCREENS[provider](composer))) == state


def test_faint_text_outside_the_last_composer_stays() -> None:
    busy = f"❯ earlier\n{_FAINT}✻ Thinking…{_END}\n{_RULE}\n❯ \n{_RULE}\n{_FAINT}esc to interrupt"
    shown = visible_screen(busy)
    assert shown == f"❯ earlier\n✻ Thinking…\n{_RULE}\n❯ \n{_RULE}\nesc to interrupt"
    assert pane_state("claude", shown) == "blocked"


def test_every_other_control_sequence_is_removed() -> None:
    link = "\x1b]8;;https://example.com/a\x1b\\label\x1b]8;;\x07"
    assert visible_screen(f"\x1b[?25l\x1b(B{link}\x1b[2K \x1b[1;31mred\x1b[m") == "label red"


@pytest.mark.parametrize(
    "plain", ["", "no composer at all\n", "› draft", "❯\n", "❯ one\n\n❯ two\n"]
)
def test_a_plain_capture_is_returned_unchanged(plain: str) -> None:
    assert visible_screen(plain) == plain
