# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — terminal-safe untrusted text rendering tests

from __future__ import annotations

import pytest

from synapse_channel.terminal_text import (
    shell_command_arg,
    shell_long_option,
    terminal_chat_line,
    terminal_text,
    unshown_characters,
)


def test_terminal_text_preserves_plain_unicode() -> None:
    assert terminal_text("Arcane: bezpečné ✓") == "Arcane: bezpečné ✓"


def test_terminal_text_exposes_terminal_and_format_controls() -> None:
    hostile = "line1\nline2\r\t\x1b]52;c;YQ==\x07\u202etrick"

    rendered = terminal_text(hostile)

    assert rendered == r"line1\nline2\r\t\x1b]52;c;YQ==\x07\u202etrick"
    assert not any(
        character in rendered for character in ("\n", "\r", "\t", "\x1b", "\x07", "\u202e")
    )


def test_the_characters_that_a_terminal_does_not_show_are_named_once_and_in_order() -> None:
    """The names cover what ``terminal_text`` escapes, and no letter that a reader can see."""
    assert unshown_characters("Arcane: bezpečné ✓ 漢字") == ()
    hidden = "a\u202eb\u200bc\x9bd\u202ee\n\ud800\U000e0041"
    names = ("U+000A", "U+009B", "U+200B", "U+202E", "U+D800", "U+E0041")
    assert unshown_characters(hidden) == names
    assert unshown_characters(terminal_text(hidden)) == ()


def test_a_line_or_paragraph_separator_starts_no_new_line() -> None:
    """``str.splitlines`` and some viewers break a line at both of them."""
    rendered = terminal_text("one\u2028two\u2029three")
    assert rendered == r"one\u2028two\u2029three"
    assert rendered.splitlines() == [rendered]


@pytest.mark.parametrize(
    "hidden",
    ["\u034f", "\u115f", "\u17b4", "\u180b", "\u2065", "\u2028", "\u2029", "\u3164"]
    + ["\ufe0f", "\uffa0", "\ufff0", "\U000e0000", "\U000e0100", "\U000e0fff"],
    ids=ascii,
)
def test_a_character_that_leaves_no_trace_on_a_screen_is_named(hidden: str) -> None:
    """Fillers and selectors are letters or marks to Unicode, and nobody sees them."""
    assert unshown_characters(f"a{hidden}b") == (f"U+{ord(hidden):04X}",)


def test_an_emoji_keeps_its_variation_selector() -> None:
    """A message is a text for people; only a text that is approved has to be exact."""
    assert terminal_text("done \u2714\ufe0f") == "done \u2714\ufe0f"


def test_terminal_chat_line_neutralises_sender_and_payload() -> None:
    assert terminal_chat_line("peer\x1b", "one\ntwo") == r"peer\x1b: one\ntwo"


def test_shell_command_arg_neutralises_controls_and_shell_metacharacters() -> None:
    assert shell_command_arg("$(touch injected)\x1b]0;fake\x07") == (
        r"'$(touch injected)\x1b]0;fake\x07'"
    )


def test_shell_long_option_binds_leading_dash_and_empty_values() -> None:
    assert shell_long_option("--name", "--help") == "--name=--help"
    assert shell_long_option("--name", "") == "--name=''"


@pytest.mark.parametrize("name", ["name", "--", "--name=value", "--bad option", "--bad_option"])
def test_shell_long_option_rejects_non_bare_long_options(name: str) -> None:
    with pytest.raises(ValueError, match="bare GNU-style long option"):
        shell_long_option(name, "value")
