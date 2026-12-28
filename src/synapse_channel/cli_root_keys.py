# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — `synapse identity role-key` and `synapse identity root`
"""``synapse identity role-key`` and ``synapse identity root``.

``role-key`` makes the key of one role on the machine that uses it, and writes a
request for a certificate. ``root plan`` turns the requests into a plan and prints
its digest. ``root create`` makes the owner's root key for the approved plan, and
``root certify`` signs later certificates, or a longer list of revoked keys, with
two shares of it. ``root check`` says which root key two shares give. None of these
commands talks to a hub; see :mod:`synapse_channel.core.root_ceremony`.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.core.hybrid_keys import ROLE_DAYS, read_document
from synapse_channel.core.role_keys import RoleRequest, create_role_key, read_request
from synapse_channel.core.root_ceremony import (
    MAX_ROOT_DAYS,
    RootCeremonyError,
    approved_plan,
    certify,
    obstacles,
    perform,
    plan,
    plan_digest,
    plan_more,
    restore,
)
from synapse_channel.core.root_revocations import longer_list
from synapse_channel.terminal_text import terminal_text


def _role_key(args: argparse.Namespace) -> None:
    folder = Path(args.out)
    stem = create_role_key(
        folder, args.role, args.epoch, scope=args.scope, days=args.days, trial=args.trial
    )
    print(f"made {stem}")
    print(f"take a copy of {terminal_text(folder / 'request.json')} to the ceremony")
    print("the keys stay here; bundle.json is public, for whoever checks a signature")


def _plan_more(
    args: argparse.Namespace, start: datetime
) -> tuple[list[RoleRequest], dict[str, object]]:
    statement = read_document(Path(args.root))
    requests = [
        read_request(Path(file), trial=statement.get("dry_run") is True) for file in args.request
    ]
    longer = None
    if args.revoke and args.revocations:
        current = read_document(Path(args.revocations))
        revoked = [(stem, reason) for stem, reason in args.revoke]
        longer = longer_list(current, statement, revoked, start=start)
    elif args.revoke or args.revocations:
        raise RootCeremonyError("give the current list and at least one key to revoke")
    return requests, plan_more(statement, requests, start=start, revocations=longer)


def _show_revocations(document: dict[str, object]) -> None:
    listed = document.get("revocations")
    if isinstance(listed, dict):
        print(f"entries in the list of revoked keys: {len(listed['entries'])}")
        for entry in listed["entries"]:
            print(f"revoked {entry['revoked_stem']}: {terminal_text(entry['reason'])}")


def _plan(args: argparse.Namespace) -> None:
    start = args.start or datetime.now(UTC).replace(microsecond=0)
    if args.root is not None:
        requests, document = _plan_more(args, start)
    elif args.revoke or args.revocations:
        raise RootCeremonyError("a new root key starts with an empty list")
    else:
        requests = [read_request(Path(file), trial=args.trial) for file in args.request]
        document = plan(requests, epoch=args.epoch, start=start, days=args.days, trial=args.trial)
    with Path(args.out).open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(document, indent=2) + "\n")
    print("rehearsal, no verifier will trust it" if document["trial"] else "live plan")
    for request in sorted(requests, key=lambda request: request.stem):
        print(f"certificate for {request.stem}, {request.scope}, {request.days} days")
    _show_revocations(document)
    print(f"approve {plan_digest(document)}")


def _refuse_unfit_machine(media: list[Path], *, trial: bool) -> None:
    found = [] if trial else obstacles(media)
    if found:
        raise RootCeremonyError("; ".join(found))


def _create(args: argparse.Namespace) -> None:
    planned = approved_plan(Path(args.plan), args.approve)
    public, shares = Path(args.public), [Path(folder) for folder in args.share]
    if len(shares) != 3:
        raise RootCeremonyError("name three folders for the shares")
    _refuse_unfit_machine([public, *shares], trial=planned["trial"] is True)
    print(f"made {perform(planned, public=public, shares=shares)}")


def _certify(args: argparse.Namespace) -> None:
    planned = approved_plan(Path(args.plan), args.approve)
    public, shares = Path(args.public), _two(args.share)
    media = [public, *(file.parent for file in shares)]
    _refuse_unfit_machine(media, trial=planned["trial"] is True)
    print(f"signed with {certify(planned, public=public, shares=shares)}")


def _check(args: argparse.Namespace) -> None:
    first, second = _two(args.share)
    trial = read_document(first).get("trial") is True
    _refuse_unfit_machine([first.parent, second.parent], trial=trial)
    print(f"the shares give {restore(first, second, trial=trial).stem}")


def _two(files: list[str]) -> list[Path]:
    if len(files) != 2:
        raise RootCeremonyError("name the files of two shares")
    return [Path(file) for file in files]


def _moment(text: str) -> datetime:
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def run_key_command(args: argparse.Namespace) -> int:
    """Run the chosen command and turn every refusal into one line and status 2.

    Parameters
    ----------
    args : argparse.Namespace
        The parsed command line; its ``action`` does the work.

    Returns
    -------
    int
        ``0``, or ``2`` when the action refused.
    """
    action: Callable[[argparse.Namespace], None] = args.action
    try:
        action(args)
    except ImportError:
        print("Hybrid keys need cryptography with ML-DSA and OpenSSL 3.5 or later.")
        return 2
    except (ValueError, OSError) as error:
        print(f"refused: {terminal_text(error)}")
        return 2
    return 0


def add_root_key_parsers(nested: _SubParsers) -> None:
    """Register ``synapse identity role-key`` and ``synapse identity root``.

    Parameters
    ----------
    nested : _SubParsers
        The ``identity`` group's subparsers.
    """
    role = nested.add_parser("role-key", help="Make the hybrid key of one role and its request.")
    role.add_argument("--role", required=True, choices=sorted(ROLE_DAYS))
    role.add_argument("--epoch", type=int, default=1, help="Generation of the key (default: 1).")
    role.add_argument("--scope", required=True, help="'*', GROUP/* or GROUP/project.")
    role.add_argument("--days", type=int, help="Days to ask for (default: the most of the role).")
    role.add_argument("--out", required=True, metavar="DIR", help="New folder for the key.")
    role.add_argument("--trial", action="store_true", help="Make a key for a rehearsal.")
    role.set_defaults(func=run_key_command, action=_role_key)

    group = nested.add_parser("root", help="Make and use the owner's root key, offline.")
    commands = group.add_subparsers(dest="root_command", required=True)

    planned = commands.add_parser("plan", help="Write a plan and print the digest to approve.")
    planned.add_argument("--request", action="append", default=[], metavar="FILE")
    planned.add_argument("--root", metavar="FILE", help="Statement of an existing root key.")
    planned.add_argument("--revocations", metavar="FILE", help="The signed list in force.")
    planned.add_argument(
        "--revoke",
        action="append",
        default=[],
        nargs=2,
        metavar=("KEY", "REASON"),
        help="Full name of a role key to revoke, and why; may be repeated.",
    )
    planned.add_argument("--epoch", type=int, default=1, help="Generation of a new root key.")
    planned.add_argument(
        "--days", type=int, default=MAX_ROOT_DAYS, help="Validity of a new root key."
    )
    planned.add_argument("--start", type=_moment, help="UTC, as 2027-01-31T12:00:00Z (now).")
    planned.add_argument("--trial", action="store_true", help="Plan a rehearsal.")
    planned.add_argument("--out", required=True, metavar="FILE", help="New file for the plan.")
    planned.set_defaults(func=run_key_command, action=_plan)

    for name, action, share, help_text in (
        ("create", _create, "DIR", "Make the root key of an approved plan."),
        ("certify", _certify, "FILE", "Sign an approved plan with two shares."),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("--plan", required=True, metavar="FILE")
        command.add_argument("--approve", required=True, metavar="DIGEST")
        command.add_argument("--public", required=True, metavar="DIR", help="For the public files.")
        command.add_argument("--share", required=True, action="append", metavar=share)
        command.set_defaults(func=run_key_command, action=action)

    check = commands.add_parser("check", help="Say which root key two shares give.")
    check.add_argument("--share", required=True, action="append", metavar="FILE")
    check.set_defaults(func=run_key_command, action=_check)
