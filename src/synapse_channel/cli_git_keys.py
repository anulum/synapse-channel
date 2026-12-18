# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — `synapse identity git-key`: issue, list, end and publish seat git signing keys
"""``synapse identity git-key`` — the git commit signing keys Synapse issues to seats.

``issue`` writes a fresh Ed25519 key in OpenSSH format to an owner-only file, records
its public half in a registry and prints the line to register on GitHub as a signing
key. ``allowed-signers`` writes git's ``allowed_signers`` file from the registry, which
a repository commits and names in ``gpg.ssh.allowedSignersFile``. ``retire`` ends a key
at rotation (earlier signatures stay valid), ``revoke`` ends it after a compromise (it
leaves ``allowed_signers``), and ``list`` prints the registry. None of these commands
talks to a hub or to GitHub; see :mod:`synapse_channel.core.git_signing_keys`.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.core.git_signing_keys import (
    RETIRED,
    REVOKED,
    GitSigningKeyError,
    end_key,
    issue_key,
    load_registry,
    write_allowed_signers,
)
from synapse_channel.terminal_text import terminal_text


def _cmd_issue(args: argparse.Namespace) -> int:
    """Issue a key and print the public line to register on GitHub.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed ``issue`` arguments.

    Returns
    -------
    int
        ``0`` when the key was issued, ``2`` when it was refused.
    """
    try:
        key = issue_key(
            args.registry,
            seat=args.seat,
            key_id=args.key_id,
            private_out=args.private_out,
            principal=args.principal,
            valid_days=args.valid_days,
        )
    except GitSigningKeyError as exc:
        print(f"git-key issue error: {terminal_text(exc)}")
        return 2
    print(
        f"wrote git signing key {terminal_text(key.key_id)} for {terminal_text(key.seat)} "
        f"to {terminal_text(args.private_out)} and recorded it in {terminal_text(args.registry)}."
    )
    print("Register this public key on GitHub as a signing key, then regenerate allowed_signers:")
    print(key.public_key)
    return 0


def _cmd_end(args: argparse.Namespace) -> int:
    """Retire or revoke a key.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed ``retire`` or ``revoke`` arguments; ``end_state`` names the end.

    Returns
    -------
    int
        ``0`` when the key was ended, ``2`` when it was refused.
    """
    try:
        key = end_key(args.registry, args.key_id, state=args.end_state)
    except GitSigningKeyError as exc:
        print(f"git-key {args.git_key_command} error: {terminal_text(exc)}")
        return 2
    print(
        f"{terminal_text(key.key_id)} is {key.state}; regenerate allowed_signers "
        "and commit it wherever it is used."
    )
    return 0


def _cmd_allowed_signers(args: argparse.Namespace) -> int:
    """Write git's ``allowed_signers`` file from the registry.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed ``allowed-signers`` arguments.

    Returns
    -------
    int
        ``0`` when the file was written, ``2`` when the registry or file was refused.
    """
    try:
        text = write_allowed_signers(args.out, load_registry(args.registry))
    except GitSigningKeyError as exc:
        print(f"git-key allowed-signers error: {terminal_text(exc)}")
        return 2
    count = sum(1 for line in text.splitlines() if line and not line.startswith("#"))
    print(f"wrote {count} signer line(s) to {terminal_text(args.out)}")
    return 0


def _cmd_list(args: argparse.Namespace) -> int:
    """Print the registry's keys, without any private material.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed ``list`` arguments.

    Returns
    -------
    int
        ``0`` when the registry was read, ``2`` when it was refused.
    """
    try:
        keys = load_registry(args.registry)
    except GitSigningKeyError as exc:
        print(f"git-key list error: {terminal_text(exc)}")
        return 2
    if args.json:
        print(json.dumps([asdict(key) for key in keys], indent=2, sort_keys=True))
        return 0
    for key in keys:
        print(
            f"{terminal_text(key.key_id)} seat={terminal_text(key.seat)} "
            f"principal={terminal_text(key.principal)} state={key.state}"
        )
    return 0


def add_git_key_parser(nested: _SubParsers) -> None:
    """Register ``synapse identity git-key`` and its commands.

    Parameters
    ----------
    nested : _SubParsers
        The ``identity`` group's subparsers.
    """
    group = nested.add_parser(
        "git-key", help="Issue, list, end and publish the git commit signing keys of seats."
    )
    commands = group.add_subparsers(dest="git_key_command", required=True)
    registry_help = "Git signing key registry (JSON, owner-only)."

    issue = commands.add_parser("issue", help="Issue a fresh signing key to a seat.")
    issue.add_argument("--registry", required=True, metavar="FILE", help=registry_help)
    issue.add_argument("--seat", required=True, help="Seat the key is issued to (GROUP/vendor-id).")
    issue.add_argument("--key-id", required=True, help="Unique name of the key in the registry.")
    issue.add_argument(
        "--private-out",
        required=True,
        metavar="FILE",
        help="Where to write the private key (OpenSSH format, owner-only; never overwritten).",
    )
    issue.add_argument(
        "--principal", default=None, help="Signer name in allowed_signers (default: the seat)."
    )
    issue.add_argument(
        "--valid-days", type=int, default=None, help="Days the key stays valid (default: no end)."
    )
    issue.set_defaults(func=_cmd_issue)

    for name, state, help_text in (
        ("retire", RETIRED, "Retire a key at rotation; what it signed before stays valid."),
        ("revoke", REVOKED, "Revoke a compromised key; it leaves allowed_signers."),
    ):
        end = commands.add_parser(name, help=help_text)
        end.add_argument("--registry", required=True, metavar="FILE", help=registry_help)
        end.add_argument("--key-id", required=True, help="The key to end.")
        end.set_defaults(func=_cmd_end, end_state=state)

    signers = commands.add_parser(
        "allowed-signers", help="Write git's allowed_signers file from the registry."
    )
    signers.add_argument("--registry", required=True, metavar="FILE", help=registry_help)
    signers.add_argument("--out", required=True, metavar="FILE", help="allowed_signers to write.")
    signers.set_defaults(func=_cmd_allowed_signers)

    listing = commands.add_parser("list", help="Print the registry's keys.")
    listing.add_argument("--registry", required=True, metavar="FILE", help=registry_help)
    listing.add_argument("--json", action="store_true", help="Emit the keys as JSON.")
    listing.set_defaults(func=_cmd_list)
