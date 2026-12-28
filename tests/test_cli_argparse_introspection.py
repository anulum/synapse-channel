# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — argparse introspection adapter regressions
"""Pin option and subparser introspection on real :class:`argparse.ArgumentParser` trees."""

from __future__ import annotations

import argparse

import pytest

from synapse_channel.cli_argparse_introspection import (
    SubparserEntry,
    SubparserSnapshot,
    nested_parsers,
    parser_long_options,
    parser_option_strings,
    parser_subparsers,
    restore_subparsers,
    snapshot_subparsers,
)


def test_parser_option_strings_collects_short_and_long_flags() -> None:
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("-t", "--token")
    parser.add_argument("positional")
    assert {"-h", "--help", "-t", "--token"} == parser_option_strings(parser)


def test_parser_long_options_preserves_order_and_deduplicates_without_subparsers() -> None:
    parser = argparse.ArgumentParser(prog="tool", conflict_handler="resolve")
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--uri")
    parser.add_argument("--verbose", action="store_true")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("ping", help="Ping the hub.")
    assert parser_long_options(parser) == ("--help", "--uri", "--verbose")


def test_parser_subparsers_returns_entries_with_help_summaries_and_blank_fallback() -> None:
    parser = argparse.ArgumentParser(prog="tool")
    parser.add_argument("--flag", action="store_true")
    assert parser_subparsers(parser) == ()

    sub = parser.add_subparsers(dest="cmd")
    first = sub.add_parser("alpha", help="Run alpha.")
    second = sub.add_parser("beta")
    entries = parser_subparsers(parser)
    assert entries == (
        SubparserEntry(name="alpha", summary="Run alpha.", parser=first),
        SubparserEntry(name="beta", summary="", parser=second),
    )


def test_nested_parsers_reach_every_depth_and_repeat_a_parser_for_each_name() -> None:
    parser = argparse.ArgumentParser(prog="tool")
    assert list(nested_parsers(parser)) == []
    outer = parser.add_subparsers(dest="cmd").add_parser("outer", aliases=["o"])
    middle = outer.add_subparsers(dest="sub").add_parser("middle")
    inner = middle.add_subparsers(dest="leaf").add_parser("inner")
    assert list(nested_parsers(parser)) == [outer, middle, inner] * 2


def test_restore_withdraws_only_what_was_added_after_the_snapshot() -> None:
    parser = argparse.ArgumentParser(prog="tool")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("ping", help="Ping the hub.")
    snapshot = snapshot_subparsers(sub)
    assert snapshot == SubparserSnapshot(frozenset({"ping"}), 1)
    sub.add_parser("work", aliases=["w"], help="Half-registered plugin command.")
    sub.add_parser("extra")
    assert set(sub.choices) == {"ping", "work", "w", "extra"}

    restore_subparsers(sub, snapshot)

    assert set(sub.choices) == {"ping"}
    assert [entry.name for entry in parser_subparsers(parser)] == ["ping"]
    assert "work" not in parser.format_help()
    assert parser.parse_args(["ping"]).cmd == "ping"
    with pytest.raises(SystemExit) as refused:
        parser.parse_args(["work"])
    assert refused.value.code == 2


def test_restore_with_nothing_added_changes_nothing() -> None:
    parser = argparse.ArgumentParser(prog="tool")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("ping", help="Ping the hub.")
    before = parser.format_help()
    restore_subparsers(sub, snapshot_subparsers(sub))
    assert parser.format_help() == before
    assert set(sub.choices) == {"ping"}
