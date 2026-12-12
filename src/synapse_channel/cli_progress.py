# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — execution progress command
"""Record a progress beat and judge one claim's stall."""

from __future__ import annotations

import argparse
from pathlib import Path

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.core.execution_progress import (
    ProgressLifetime,
    ProgressRefused,
    apply_beat,
    apply_sweep,
    load_lifetime,
    save_lifetime,
)
from synapse_channel.core.persistence import EventStore


def _sidecar(database: str) -> Path:
    """Return the volatile progress sidecar for one journal."""
    return Path(f"{database}.execution-progress.json")


def _book(args: argparse.Namespace) -> tuple[EventStore, ProgressLifetime]:
    """Open the journal and its progress lifetime."""
    store = EventStore(args.db)
    started = args.now if args.started_at is None else args.started_at
    book = load_lifetime(_sidecar(args.db), started_at=float(started))
    return store, book


def _cmd_progress(args: argparse.Namespace) -> int:
    """Dispatch one progress beat or one stall judgement.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed ``progress`` command.

    Returns
    -------
    int
        ``0`` when the beat or judgement is accepted, ``1`` when it is refused.
    """
    store, book = _book(args)
    try:
        if args.progress_command == "sweep":
            try:
                action = apply_sweep(
                    store,
                    book,
                    args.task,
                    float(args.now),
                    ttl=args.ttl,
                    on_stall=args.on_stall,
                    owner=args.owner,
                )
            except ProgressRefused as exc:
                print(f"synapse progress: {exc}")
                return 1
            print(action)
        else:
            try:
                outcome = apply_beat(store, book, args.task, int(args.step), float(args.now))
            except ProgressRefused as exc:
                print(f"synapse progress: {exc}")
                return 1
            print(outcome)
        save_lifetime(_sidecar(args.db), book)
        return 0
    finally:
        store.close()


def add_parsers(subparsers: _SubParsers) -> None:
    """Register ``synapse progress beat`` and ``synapse progress sweep``.

    Parameters
    ----------
    subparsers : argparse action
        The root subparser collection.
    """
    command = subparsers.add_parser(
        "progress",
        help="Record execution progress and judge a stalled claim.",
    )
    children = command.add_subparsers(dest="progress_command", required=True)
    beat = children.add_parser("beat", help="Accept one progress step.")
    sweep = children.add_parser("sweep", help="Judge whether one claim has stalled.")
    for parser in (beat, sweep):
        parser.add_argument(
            "--db", required=True, help="Hub journal the transitions are written to."
        )
        parser.add_argument("--task", required=True, help="Claim the beat or judgement names.")
        parser.add_argument("--now", type=float, required=True, help="Hub clock instant.")
        parser.add_argument(
            "--started-at",
            type=float,
            default=None,
            help="Lifetime start, used only when the progress sidecar does not exist yet.",
        )
        parser.set_defaults(func=_cmd_progress)
    beat.add_argument("--step", type=int, required=True, help="Strictly increasing step.")
    sweep.add_argument("--owner", required=True, help="Agent that holds the claim.")
    sweep.add_argument(
        "--ttl", type=int, default=None, help="Progress TTL. Omit to leave the claim unjudged."
    )
    sweep.add_argument(
        "--on-stall",
        default=None,
        help="notify or release. Omit for the default, notify.",
    )
