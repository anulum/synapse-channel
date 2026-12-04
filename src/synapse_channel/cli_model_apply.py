# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — local seat model apply command
"""Expose the owner-local seat model operation with a safe default transport."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import sqlite3
import sys
from pathlib import Path

from synapse_channel.cli_model_routing import add_request_arguments, routing_decision_inputs
from synapse_channel.core.entitlement_store import default_entitlement_store
from synapse_channel.operations.seat_model_apply import (
    ModelApplyContext,
    apply_to_seat,
    resolve_unknown_apply,
)
from synapse_channel.operations.seat_model_journal import SeatModelJournal
from synapse_channel.operations.seat_model_policy import (
    InvalidSeatReferenceError,
    ModelApplyRequest,
)
from synapse_channel.participants.model_catalogue_store import default_model_catalogue_path
from synapse_channel.participants.routing_policy import RoutingError


def _caller(subject: str | None) -> tuple[str, tuple[str, ...]]:
    identity = os.environ.get("SYN_IDENTITY", "")
    if identity and subject not in (None, identity):
        raise ValueError("the grant subject disagrees with the caller identity")
    selected = identity if subject is None else subject
    if not selected.strip():
        raise ValueError("model apply needs a caller subject")
    return selected, (socket.gethostname(), identity, identity.rsplit("/", 1)[-1])


def _journal(path: Path | None) -> SeatModelJournal:
    local = default_entitlement_store().parent.parent
    return SeatModelJournal(path or local / "seat-model-events")


def _apply(args: argparse.Namespace) -> int:
    """Check private policy and report only a stable state, digest and reason."""
    try:
        subject, names = _caller(args.subject)
        request = ModelApplyRequest(
            args.seat, args.class_id, args.author_vendor, args.risk, args.escalation_ref
        )
        local = default_entitlement_store().parent.parent
        ledger = args.store or default_entitlement_store()
        context = ModelApplyContext(
            subject=subject,
            grants=args.grants,
            ledger=ledger,
            pins=args.pins or default_model_catalogue_path().parent / "seat-pins.json",
            escalations=local / "model-escalations",
            journal=_journal(args.journal_directory),
            read_decision=lambda now: routing_decision_inputs(args, now=now),
            registry_names=names,
            timeout=args.timeout,
        )
        result = asyncio.run(apply_to_seat(request, context))
    except (RoutingError, InvalidSeatReferenceError) as error:
        print(f"synapse models apply: {error}", file=sys.stderr)
        return 2
    except (OSError, ValueError, sqlite3.Error):
        print("synapse models apply: invalid or unavailable owner inputs", file=sys.stderr)
        return 2
    print(json.dumps(result.to_payload()))
    if result.state == "refused":
        return 2
    return 0 if result.state == "applied" and result.verification != "mismatch" else 3


def add_apply_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the distinct granted apply verb for an owner-named seat."""
    command = commands.add_parser("apply", help="Apply a granted model choice to an idle seat.")
    add_request_arguments(command)
    command.add_argument("--seat", required=True, help="Opaque owner-assigned seat reference.")
    command.add_argument("--grants", type=Path, required=True, help="Private operator grants file.")
    command.add_argument(
        "--subject", help="Caller subject. Defaults to the local Synapse identity."
    )
    command.add_argument("--pins", type=Path, help="Private seat model pins file.")
    command.add_argument("--escalation-ref", help="Exact owner-local escalation event reference.")
    command.add_argument("--journal-directory", type=Path, help="Owner-local model apply journal.")
    command.add_argument(
        "--timeout", type=float, default=60, help="Reservation and apply deadline."
    )
    command.set_defaults(func=_apply)


def _resolve(args: argparse.Namespace) -> int:
    """Record an explicit owner's observation and keep earlier digests unreplayable."""
    try:
        subject, names = _caller(args.subject)
        resolved = resolve_unknown_apply(
            args.seat,
            args.digest,
            args.resolution,
            subject=subject,
            grants=args.grants,
            ledger=args.store or default_entitlement_store(),
            journal=_journal(args.journal_directory),
            registry_names=names,
        )
    except (OSError, ValueError, sqlite3.Error):
        print(
            "synapse models resolve-unknown: invalid or unavailable owner inputs", file=sys.stderr
        )
        return 2
    print(json.dumps({"resolved": resolved}))
    return 0 if resolved else 2


def add_resolve_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register explicit operator acknowledgement of one unknown result."""
    command = commands.add_parser(
        "resolve-unknown", help="Record an operator's inspection of an unknown model change."
    )
    command.add_argument("--seat", required=True, help="Opaque owner-assigned seat reference.")
    command.add_argument("--digest", required=True, help="Exact digest of the unknown result.")
    command.add_argument("--resolution", required=True, choices=("applied", "not_applied"))
    command.add_argument("--grants", required=True, type=Path, help="Private operator grants file.")
    command.add_argument(
        "--subject", help="Operator subject. Defaults to the local Synapse identity."
    )
    command.add_argument("--store", type=Path, help="Owner-local allowance ledger.")
    command.add_argument("--journal-directory", type=Path, help="Owner-local model apply journal.")
    command.set_defaults(func=_resolve)
