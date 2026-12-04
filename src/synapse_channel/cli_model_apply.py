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
from synapse_channel.operations.seat_model_apply import ModelApplyContext, apply_to_seat
from synapse_channel.operations.seat_model_journal import SeatModelJournal
from synapse_channel.operations.seat_model_policy import (
    InvalidSeatReferenceError,
    ModelApplyRequest,
)
from synapse_channel.participants.model_catalogue_store import default_model_catalogue_path
from synapse_channel.participants.routing_policy import RoutingError


def _apply(args: argparse.Namespace) -> int:
    """Check private policy and report only a stable state, digest and reason."""
    identity = os.environ.get("SYN_IDENTITY", "")
    try:
        if identity and args.subject not in (None, identity):
            raise ValueError("the grant subject disagrees with the caller identity")
        request = ModelApplyRequest(
            args.seat, args.class_id, args.author_vendor, args.risk, args.escalation_ref
        )
        local = default_entitlement_store().parent.parent
        ledger = args.store or default_entitlement_store()
        context = ModelApplyContext(
            subject=args.subject or identity,
            grants=args.grants,
            ledger=ledger,
            pins=args.pins or default_model_catalogue_path().parent / "seat-pins.json",
            escalations=local / "model-escalations",
            journal=SeatModelJournal(args.journal_directory or local / "seat-model-events"),
            read_decision=lambda now: routing_decision_inputs(args, now=now),
            registry_names=(socket.gethostname(), identity, identity.rsplit("/", 1)[-1]),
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
