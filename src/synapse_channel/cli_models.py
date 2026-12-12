# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — show, verify and install a sourced model catalogue
"""Operator commands for offline model catalogue inspection and import."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from synapse_channel.cli_model_apply import add_apply_parser, add_resolve_parser
from synapse_channel.cli_model_budget import add_budget_parser
from synapse_channel.cli_model_routing import add_parsers as add_routing_parsers
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.participants.model_catalogue import CatalogueError, ModelCatalogue
from synapse_channel.participants.model_catalogue_adapters import merge_model_list
from synapse_channel.participants.model_catalogue_store import (
    default_model_catalogue_path,
    install_model_catalogue,
    load_model_catalogue,
    read_catalogue_json,
)


def _file(path: Path | None) -> Path:
    """Use an explicitly supplied path or the installed per-user path."""
    return path if path is not None else default_model_catalogue_path()


def _check_dates(catalogue: ModelCatalogue) -> None:
    """Refuse dates that cannot support a current routing quotation."""
    invalid = catalogue.invalid_dates(now=time.time())
    if invalid:
        examples = ", ".join(f"{row.provider}/{row.model}" for row in invalid[:5])
        raise CatalogueError(f"{len(invalid)} stale or future-dated quote(s): {examples}")


def _show(args: argparse.Namespace) -> int:
    """Print the catalogue, including source dates, for operator inspection."""
    catalogue = load_model_catalogue(_file(args.path))
    print(json.dumps(catalogue.to_payload(), indent=2))
    return 0


def _verify(args: argparse.Namespace) -> int:
    """Check schema and date validity without writing or making network requests."""
    catalogue = load_model_catalogue(_file(args.path))
    _check_dates(catalogue)
    print(f"Verified {len(catalogue.rows)} model quote(s)")
    return 0


def _import(args: argparse.Namespace) -> int:
    """Validate, merge optional capability evidence and replace the installed snapshot."""
    catalogue = load_model_catalogue(args.source)
    for adapter, path in args.model_list:
        catalogue = merge_model_list(catalogue, adapter, read_catalogue_json(Path(path)))
    _check_dates(catalogue)
    path = _file(args.destination)
    install_model_catalogue(path, catalogue)
    print(f"Imported {len(catalogue.rows)} model quote(s) into {path}")
    return 0


def _run(args: argparse.Namespace) -> int:
    """Print a bounded operator error and preserve the CLI failure code."""
    try:
        result: int = args.catalogue_command(args)
    except (CatalogueError, OSError) as error:
        print(f"synapse models catalog: {error}", file=sys.stderr)
        return 2
    return result


def add_parsers(group: _SubParsers) -> None:
    """Register the model catalogue subcommands."""
    models = group.add_parser("models", help="Work with sourced model evidence.")
    model_commands = models.add_subparsers(dest="models_command", required=True)
    add_budget_parser(model_commands)
    add_routing_parsers(model_commands)
    add_apply_parser(model_commands)
    add_resolve_parser(model_commands)
    catalog = model_commands.add_parser("catalog", help="Inspect or install dated model quotes.")
    commands = catalog.add_subparsers(dest="catalog_command", required=True)
    for verb, handler, help_text in (
        ("show", _show, "Print the catalogue as JSON."),
        ("verify", _verify, "Verify the catalogue schema and quote dates."),
    ):
        sub = commands.add_parser(verb, help=help_text)
        sub.add_argument("path", nargs="?", type=Path, help="Defaults to the installed catalogue.")
        sub.set_defaults(func=_run, catalogue_command=handler)
    import_parser = commands.add_parser("import", help="Install a complete catalogue snapshot.")
    import_parser.add_argument("source", type=Path, help="Local sourced catalogue JSON.")
    import_parser.add_argument(
        "--to", dest="destination", type=Path, help="Defaults to the installed catalogue."
    )
    import_parser.add_argument(
        "--model-list",
        nargs=2,
        action="append",
        default=[],
        metavar=("ADAPTER", "PATH"),
        help="Merge a saved result using the codex or anthropic adapter.",
    )
    import_parser.set_defaults(func=_run, catalogue_command=_import)
