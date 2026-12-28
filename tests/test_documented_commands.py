# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — commands and options that the pages, the program and the cockpit name
"""Hold every named command against the parser, and every option against the pages.

A page, a message of the program or a button of the cockpit that names a command
which does not exist sends its reader to a usage error. These tests read each
example and each command in code quotes and look its words up in the parser.
"""

from __future__ import annotations

import argparse
import re
import shlex
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

import pytest

from synapse_channel.cli import allowlisted_plugin_commands, build_parser
from synapse_channel.ergonomics import VERBS
from synapse_channel.ergonomics import build_parser as build_short_parser

ROOT = Path(__file__).resolve().parents[1]
PROPOSED = frozenset(
    {
        "synapse doctor --paranoid",
        "synapse a2a-serve --paranoid --a2a-token-file ~/.config/synapse/a2a-token",
    }
)
"""Commands that ``docs/paranoid-mode.md`` calls future ones."""

_PAGES = (
    "*.md",
    "docs/**/*.md",
    "benchmarks/*.md",
    "clients/*/README.md",
    "deploy/**/*.md",
    "examples/**/*.md",
    "integrations/**/*.md",
)
_SOURCES = (
    "src/synapse_channel/**/*.py",
    "clients/cockpit/src/**/*.ts*",
    "deploy/**/*.service",
    "integrations/**/*.yml",
)
_RUN = re.compile(r"^\$? ?(?:[A-Z_]+=\S+ )*(?:sudo |env |exec )?((?:synapse|syn) .*)$")
_QUOTED = re.compile(r"(``?)((?:synapse|syn) [^`]{2,200}?)\1")
_CONTINUED = re.compile(r"\s*\n\s*(?:#|//|\*)?\s*")
_END = frozenset({"|", "&&", ";", "||", ">", ">>", "<", "2>&1", "&", "--"})
_ROW = re.compile(
    r"^\| `(?P<command>[a-z0-9 -]+)` \| `(?P<option>--[\w-]+)` \| (?P<default>[^|]+) \|"
)


@dataclass(frozen=True)
class Command:
    """One command of the parser: its options with their actions, and its subcommands."""

    options: dict[str, argparse.Action] = field(default_factory=dict)
    subcommands: dict[str, Command] = field(default_factory=dict)


def _command(parser: argparse.ArgumentParser) -> Command:
    """Read one parser and everything below it."""
    command = Command()
    for action in parser._actions:
        command.options.update(dict.fromkeys(action.option_strings, action))
        if isinstance(action, argparse._SubParsersAction):
            command.subcommands.update({name: _command(p) for name, p in action.choices.items()})
    return command


@cache
def _programs() -> dict[str, Command]:
    """Return the two programs, with a bare entry for what parses its own words.

    A command of an extension is bare whether or not the extension is installed: its own
    package describes its options, and the result does not depend on the environment.
    """
    synapse = _command(build_parser())
    synapse.subcommands.update({name: Command() for name in allowlisted_plugin_commands()})
    syn = _command(build_short_parser())
    syn.subcommands.update({verb: Command() for verb in VERBS})
    return {"synapse": synapse, "syn": syn}


def _words(text: str) -> list[str]:
    """Split one command as a shell does, up to the first operator."""
    try:
        words = shlex.split(text, comments=True)
    except ValueError:
        return []
    end = next((place for place, word in enumerate(words) if word in _END), len(words))
    return words[:end]


def _wrong(text: str) -> str:
    """Name the first word of a command that the parser does not know, or nothing."""
    words = _words(text)
    if not words:
        return ""
    command, known = _programs()[words[0]], dict(_programs()[words[0]].options)
    rest = iter(words[1:])
    for word in rest:
        if re.match(r"-{1,2}[a-zA-Z]", word):
            for option in word.split("=")[0].rstrip(".,;:)").split("|"):
                if option not in known:
                    return option
            if known[option].nargs is None and "=" not in word:
                next(rest, None)
        elif command.subcommands:
            name = word.rstrip(".,;:)")
            if name not in command.subcommands:
                return name if re.fullmatch(r"[a-z][a-z0-9-]*[a-z0-9]", name) else ""
            command = command.subcommands[name]
            if not command.options:
                return ""
            known.update(command.options)
    return ""


def _files(patterns: tuple[str, ...]) -> Iterator[Path]:
    """Yield the files of the repository that match, without installed packages."""
    for pattern in patterns:
        yield from (path for path in sorted(ROOT.glob(pattern)) if "node_modules" not in path.parts)


def _examples(text: str) -> Iterator[str]:
    """Yield the commands that stand at the start of a line in a fenced block."""
    for block in re.findall(r"^ *```[^\n]*\n(.*?)^ *```", text, re.M | re.S):
        for line in block.replace("\\\n", " ").splitlines():
            if found := _RUN.match(line.strip()):
                yield found[1]


def _quoted(text: str) -> Iterator[str]:
    """Yield the commands that stand in code quotes."""
    for found in _QUOTED.finditer(text):
        yield _CONTINUED.sub(" ", found[2])


def _pages() -> dict[str, str]:
    """Return the text of every page except the history of releases."""
    return {
        str(path.relative_to(ROOT)): path.read_text(encoding="utf-8")
        for path in _files(_PAGES)
        if path.name != "CHANGELOG.md"
    }


def test_every_command_on_a_page_exists() -> None:
    wrong = [
        f"{page}: {word!r} in {command}"
        for page, text in _pages().items()
        for command in (*_examples(text), *_quoted(text))
        if command not in PROPOSED and (word := _wrong(command))
    ]
    assert not wrong, "\n".join(wrong)


def test_every_command_that_the_program_names_exists() -> None:
    wrong = [
        f"{path.relative_to(ROOT)}: {word!r} in {command}"
        for path in _files(_SOURCES)
        for command in _quoted(path.read_text(encoding="utf-8"))
        if (word := _wrong(command))
    ]
    assert not wrong, "\n".join(wrong)


def test_a_proposed_command_is_still_proposed() -> None:
    page = (ROOT / "docs" / "paranoid-mode.md").read_text(encoding="utf-8")
    assert set(_examples(page)) >= PROPOSED
    assert {_wrong(command) for command in PROPOSED} == {"--paranoid"}


@pytest.mark.parametrize(
    ("command", "word"),
    [
        ("synapse ops redeploy", "redeploy"),
        ("synapse event-query --kind error", "--kind"),
        ("synapse --token-file ./tok a2a-serve", "--token-file"),
        ("synapse approvals decide --name 'me' --subject sha256:0", "--subject"),
        ("synapse causality --health", "--health"),
        ("synapse locks", "locks"),
        ("synapse approval decide --approve|--deny", "--deny"),
        ("synapse hub --port 8876 --db ./synapse.db  # a comment --nothing", ""),
        ("synapse send --name me all 'text' && synapse nothing", ""),
        ("syn who --me", ""),
        ("syn nothing", "nothing"),
        ("synapse <command> --help", ""),
        ("synapse identity keygen … --trust FILE", ""),
        ("synapse send 'half a quote", ""),
    ],
)
def test_the_first_unknown_word_is_named(command: str, word: str) -> None:
    assert _wrong(command) == word


def _every_option(command: Command, path: str = "") -> Iterator[tuple[str, str, argparse.Action]]:
    """Yield command, option and action for each long option that the help shows."""
    for option, action in command.options.items():
        if option.startswith("--") and action.help is not argparse.SUPPRESS:
            yield path.strip(), option, action
    for name, below in command.subcommands.items():
        yield from _every_option(below, f"{path} {name}")


def test_every_option_is_explained_on_a_page() -> None:
    named = set(re.findall(r"(?<![\w-])--[a-z][\w-]*", "\n".join(_pages().values())))
    missing = {
        f"{name} {path} {option}"
        for name, program in _programs().items()
        for path, option, _ in _every_option(program)
        if option not in named and option.replace("--no-", "--", 1) not in named
    }
    assert not missing, "\n".join(sorted(missing))


def _shown(action: argparse.Action) -> str:
    """Return the cell that the table of options gives for one default."""
    value = action.default
    if isinstance(action, argparse.BooleanOptionalAction):
        return "on" if value else "off"
    if action.nargs == 0:
        return "off"
    if value in (None, "", []):
        return "`none`"
    return f"`{int(value)}`" if isinstance(value, float) and value.is_integer() else f"`{value}`"


def test_the_table_of_further_options_states_the_defaults_of_the_parser() -> None:
    page = (ROOT / "docs" / "cli.md").read_text(encoding="utf-8")
    table = page.split("\n## Further options\n")[1]
    actions = {(p, o): action for p, o, action in _every_option(_programs()["synapse"])}
    rows = [found for line in table.splitlines() if (found := _ROW.match(line))]
    assert len(rows) == table.count("\n| `")
    for row in rows:
        assert row["default"] == _shown(actions[row["command"], row["option"]]), row[0]
