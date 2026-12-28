# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — single argparse introspection adapter for CLI assembly and completions
"""Read registered options and subparsers from an :class:`argparse.ArgumentParser`.

Python's :mod:`argparse` keeps its action registry (``parser._actions``) and
subparser choice help records (``action._choices_actions``) private, with no
public accessor for enumerating them. This module is the single adapter
permitted to touch those standard-library internals; :mod:`synapse_channel.cli`
and :mod:`synapse_channel.cli_completions` inspect parsers exclusively through
the functions below. Besides reading, it can withdraw subcommands added after
a snapshot, so a plugin that fails half-way through registering leaves no
command without a handler behind.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator
from dataclasses import dataclass

from synapse_channel.cli_parser_types import SubParsers as _SubParsers

__all__ = [
    "SubparserEntry",
    "SubparserSnapshot",
    "nested_parsers",
    "parser_long_options",
    "parser_option_strings",
    "parser_subparsers",
    "restore_subparsers",
    "snapshot_subparsers",
]


@dataclass(frozen=True)
class SubparserEntry:
    """One subcommand parser attached to a parent parser, with its help summary.

    Attributes
    ----------
    name : str
        Subcommand name as typed on the command line.
    summary : str
        One-line help string declared on ``add_parser(..., help=...)``, or ``""``
        when no help text was supplied.
    parser : argparse.ArgumentParser
        The child parser registered for ``name``.
    """

    name: str
    summary: str
    parser: argparse.ArgumentParser


@dataclass(frozen=True)
class SubparserSnapshot:
    """The subcommands of one subparser group at one moment.

    Attributes
    ----------
    names : frozenset[str]
        Every name the group accepted, aliases included.
    help_entries : int
        How many help records the group listed.
    """

    names: frozenset[str]
    help_entries: int


def snapshot_subparsers(
    action: _SubParsers,
) -> SubparserSnapshot:
    """Record the subcommands ``action`` holds now, for :func:`restore_subparsers`.

    Parameters
    ----------
    action : _SubParsers
        The subparser group about to be extended.

    Returns
    -------
    SubparserSnapshot
        The accepted names and the number of help records.
    """
    return SubparserSnapshot(frozenset(action.choices), len(action._choices_actions))


def restore_subparsers(action: _SubParsers, snapshot: SubparserSnapshot) -> None:
    """Withdraw every subcommand ``action`` gained after ``snapshot`` was taken.

    Names and aliases added since then stop being accepted, and their help
    records leave the listing, so ``--help`` and parsing look as they did at
    the snapshot. Subcommands present at the snapshot are kept unchanged.

    Parameters
    ----------
    action : _SubParsers
        The subparser group to restore.
    snapshot : SubparserSnapshot
        What :func:`snapshot_subparsers` recorded for the same ``action``.
    """
    for name in set(action.choices) - snapshot.names:
        del action.choices[name]
    del action._choices_actions[snapshot.help_entries :]


def nested_parsers(parser: argparse.ArgumentParser) -> Iterator[argparse.ArgumentParser]:
    """Yield the parser of every subcommand below ``parser``, at any depth.

    A command comes before its own subcommands. One that is registered under several
    names comes once for each name.

    Parameters
    ----------
    parser : argparse.ArgumentParser
        The parser to start from; it is not yielded itself.

    Yields
    ------
    argparse.ArgumentParser
        One parser for each registered name.
    """
    for entry in parser_subparsers(parser):
        yield entry.parser
        yield from nested_parsers(entry.parser)


def parser_option_strings(parser: argparse.ArgumentParser) -> frozenset[str]:
    """Return every option string declared directly on ``parser``.

    Parameters
    ----------
    parser : argparse.ArgumentParser
        Parser whose registered actions are inspected.

    Returns
    -------
    frozenset[str]
        All short and long option flags (for example ``{"-h", "--help", "--token"}``)
        currently registered on ``parser``.
    """
    return frozenset(opt for action in parser._actions for opt in action.option_strings)


def parser_long_options(parser: argparse.ArgumentParser) -> tuple[str, ...]:
    """Return unique long option strings (``--flag``) on ``parser`` in registration order.

    Parameters
    ----------
    parser : argparse.ArgumentParser
        Parser whose non-subparser actions are inspected.

    Returns
    -------
    tuple[str, ...]
        Deduplicated long option flags preserving first-seen registration order.
    """
    options: list[str] = []
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            continue
        options.extend(opt for opt in action.option_strings if opt.startswith("--"))
    return tuple(dict.fromkeys(options))


def parser_subparsers(parser: argparse.ArgumentParser) -> tuple[SubparserEntry, ...]:
    """Return every subcommand parser attached to ``parser`` in registration order.

    Parameters
    ----------
    parser : argparse.ArgumentParser
        Parent parser whose subparser groups are inspected.

    Returns
    -------
    tuple[SubparserEntry, ...]
        One entry per registered subcommand with its help summary and child parser.
    """
    entries: list[SubparserEntry] = []
    for action in parser._actions:
        if not isinstance(action, argparse._SubParsersAction):
            continue
        helps = {choice.dest: str(choice.help or "") for choice in action._choices_actions}
        for sub_name, sub_parser in action.choices.items():
            entries.append(
                SubparserEntry(
                    name=sub_name,
                    summary=helps.get(sub_name, ""),
                    parser=sub_parser,
                )
            )
    return tuple(entries)
