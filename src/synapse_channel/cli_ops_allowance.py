# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — allowance clock operation command
"""Expose the granted first-use allowance operation through the operations CLI."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from synapse_channel.cli_ops_qualification import json_file, trusted_keys
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.core.allowance_clock import ALLOWANCE_CLOCK_OPERATION, allowance_clock_request
from synapse_channel.core.entitlement_store import default_entitlement_store
from synapse_channel.operations.allowance_clock import ClockExecution, start_allowance_clock
from synapse_channel.operations.catalogue import Catalogue
from synapse_channel.operations.qualification_bundle import PROFILES
from synapse_channel.operations.runner import (
    OperationRunRefused,
    OperationTarget,
    RunProfile,
    plan_allowance_clock,
)


def _start(args: argparse.Namespace) -> int:
    """Plan the bound adapter and run it under the seat's current local grant."""
    from synapse_channel.cli_ops import default_catalogue_path, load_catalogue

    try:
        store = args.store or default_entitlement_store()
        request = allowance_clock_request(store, args.account, now=datetime.now(UTC))
        catalogue = load_catalogue(args.catalogue or default_catalogue_path())
        if not isinstance(catalogue, Catalogue):
            raise OperationRunRefused("the clock start needs a qualified operation catalogue")
        profile = RunProfile(
            args.profile,
            json_file(args.bundle) if args.bundle else None,
            trusted_keys(args.trust),
            tuple(args.require_environment),
        )
        target = OperationTarget(
            ALLOWANCE_CLOCK_OPERATION,
            request.binding.host,
            request.vendor,
            args.component,
            args.component_version,
            args.os,
            "cli",
            args.variant,
        )
        run = plan_allowance_clock(catalogue, target, request, profile=profile, clock=time.time)
        report = asyncio.run(
            start_allowance_clock(run, request, ClockExecution(store, args.grants, args.timeout))
        )
    except (OSError, ValueError) as exc:
        print(f"synapse ops start-allowance: refused: {exc}", file=sys.stderr)
        return 2
    print(
        json.dumps({**report.to_json(), "account": request.account, "seat": request.binding.seat})
    )
    return 0 if report.state == "confirmed_done" else 3


def add_parser(commands: _SubParsers) -> None:
    """Register the dedicated path for the first-use account operation."""
    start = commands.add_parser(
        "start-allowance", help="Apply one granted first-use allowance start on its bound seat."
    )
    start.add_argument("--account", required=True, help="Exact owner-local allowance account.")
    start.add_argument("--store", type=Path, help="Owner-local entitlement and allowance ledger.")
    start.add_argument(
        "--catalogue", type=Path, help="Operation catalogue with the qualified seat adapter."
    )
    for key in ("component", "component-version", "os"):
        start.add_argument(f"--{key}", required=True, help=f"Exact {key} of the qualified adapter.")
    start.add_argument("--variant", default="default", help="Exact catalogue row variant.")
    start.add_argument("--grants", type=Path, required=True, help="Local operator grants file.")
    start.add_argument("--profile", choices=sorted(PROFILES), required=True)
    start.add_argument("--bundle", type=Path, help="Signed production qualification bundle.")
    start.add_argument("--trust", type=Path, help="Trusted qualifier keys for production.")
    start.add_argument("--require-environment", action="append", default=[])
    start.add_argument(
        "--timeout", type=float, default=60.0, help="Reservation and submit deadline."
    )
    start.set_defaults(func=_start)
