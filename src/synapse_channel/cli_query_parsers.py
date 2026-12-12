# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — argparse registration for read-only hub query commands
"""Parser registration for read-only hub query CLI subcommands."""

from __future__ import annotations

import argparse

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.cli_query_commands import (
    _cmd_approvals,
    _cmd_board,
    _cmd_dead_letters,
    _cmd_health,
    _cmd_manifest,
    _cmd_state,
    _cmd_who,
)
from synapse_channel.client.agent import default_hub_uri
from synapse_channel.observed_peers import parse_observed_peer, parse_observed_pin


def _add_observed_peer_flags(parser: argparse.ArgumentParser) -> None:
    """Add opt-in advisory observed-peer flags to an operator surface."""
    parser.add_argument(
        "--observed-peer",
        action="append",
        default=[],
        type=parse_observed_peer,
        dest="observed_peers",
        metavar="HUB=URI",
        help=(
            "Fetch a peer hub's multi-hub event log and render its folded state as "
            "observed@HUB advisory data. Repeat for multiple peers."
        ),
    )
    parser.add_argument(
        "--observed-pin",
        action="append",
        default=[],
        type=parse_observed_pin,
        dest="observed_pins",
        metavar="HUB=sha256:HEX",
        help=(
            "Accept the named observed peer's wss:// certificate only by this SHA-256 "
            "pin (repeatable; self-signed or private-CA peers, no CA needed). The hub "
            "must also be named by --observed-peer."
        ),
    )
    parser.add_argument(
        "--observed-token",
        default=None,
        help="Shared-secret token used for every --observed-peer pull.",
    )
    parser.add_argument(
        "--observed-timeout",
        type=float,
        default=10.0,
        help="Seconds to wait for each observed peer pull.",
    )


def add_parsers(subparsers: _SubParsers) -> None:
    """Register the read-only query subparsers.

    ``who``, ``health``, ``state``, ``dead-letters``, ``approvals``, ``board``,
    and ``manifest``.
    """
    who = subparsers.add_parser(
        "who", help="List the agents currently online (optionally one project's)."
    )
    who.add_argument("--uri", default=default_hub_uri())
    who.add_argument("--name", default="USER")
    who.add_argument(
        "--project",
        default=None,
        help="Show only agents in this project (matches 'project' or 'project/...').",
    )
    who.add_argument(
        "--me",
        action="store_true",
        help="Show this identity's presence and -rx waiter status instead of the full roster.",
    )
    who.add_argument(
        "--all-mailbox-pending",
        "--all",
        dest="all_mailbox_pending",
        action="store_true",
        help="Show every positive mailbox-pending identity instead of the default top 20.",
    )
    who.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    who.add_argument(
        "--hub",
        default=None,
        metavar="HUB_ID",
        help="Show the roster of this message peer of the connected hub instead; its seats "
        "are listed as seat@HUB_ID, limited to namespaces the peer lets this hub address.",
    )
    who.add_argument(
        "--ready-timeout", type=float, default=5.0, help="Seconds to await hub readiness."
    )
    _add_observed_peer_flags(who)
    who.set_defaults(func=_cmd_who)

    health = subparsers.add_parser("health", help="Probe the hub; exit 0 if reachable, 1 if not.")
    health.add_argument("--uri", default=default_hub_uri())
    health.add_argument("--name", default="HEALTH")
    health.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    health.add_argument(
        "--ready-timeout", type=float, default=5.0, help="Seconds to await hub readiness."
    )
    health.add_argument(
        "--identity-key-file",
        default=None,
        metavar="FILE",
        help="Ed25519 identity key (owner-only PEM) that signs the probe's registration, "
        "for a hub started with --require-identity-binding; enrol it for --name.",
    )
    health.add_argument(
        "--identity-key-id",
        default="",
        metavar="KEY_ID",
        help="Key id the hub's --identity-trust bundle records for --identity-key-file.",
    )
    health.set_defaults(func=_cmd_health)

    state = subparsers.add_parser(
        "state", help="Print active claims and their checkpoints (a resume view)."
    )
    state.add_argument("--uri", default=default_hub_uri())
    state.add_argument("--name", default="USER")
    state.add_argument(
        "--owner",
        default=None,
        help="Show only claims owned by this name or project (matches 'owner' or 'owner/...').",
    )
    state.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    state.add_argument(
        "--ready-timeout", type=float, default=5.0, help="Seconds to await hub readiness."
    )
    _add_observed_peer_flags(state)
    state.set_defaults(func=_cmd_state)

    dead_letters = subparsers.add_parser(
        "dead-letters",
        help="Print directed messages the hub delivered to no live connection.",
    )
    dead_letters.add_argument("--uri", default=default_hub_uri())
    dead_letters.add_argument("--name", default="USER")
    dead_letters.add_argument(
        "--token", default=None, help="Shared-secret token for a secured hub."
    )
    dead_letters.add_argument(
        "--ready-timeout", type=float, default=5.0, help="Seconds to await hub readiness."
    )
    dead_letters.set_defaults(func=_cmd_dead_letters)

    approvals = subparsers.add_parser(
        "approvals",
        help="Print relays awaiting a second operator under the two-person quorum.",
    )
    approvals.add_argument("--uri", default=default_hub_uri())
    approvals.add_argument("--name", default="USER")
    approvals.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    approvals.add_argument(
        "--ready-timeout", type=float, default=5.0, help="Seconds to await hub readiness."
    )
    approvals.set_defaults(func=_cmd_approvals)

    board = subparsers.add_parser("board", help="Print the hub's shared task/progress board.")
    board.add_argument("--uri", default=default_hub_uri())
    board.add_argument("--name", default="USER")
    board.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    board.add_argument(
        "--ready-timeout", type=float, default=5.0, help="Seconds to await hub readiness."
    )
    board.set_defaults(func=_cmd_board)

    manifest = subparsers.add_parser("manifest", help="Print the capability manifest of agents.")
    manifest.add_argument("--uri", default=default_hub_uri())
    manifest.add_argument("--name", default="USER")
    manifest.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    manifest.add_argument(
        "--ready-timeout", type=float, default=5.0, help="Seconds to await hub readiness."
    )
    manifest.set_defaults(func=_cmd_manifest)
