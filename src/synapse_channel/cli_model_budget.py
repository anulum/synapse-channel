# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — report local allowance readings without recording ledger events
"""Expose the read-only models budget command."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import socket
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.core.allowance_fingerprint import (
    AllowanceFingerprintError,
    default_fingerprint_key_path,
    read_fingerprint_key,
)
from synapse_channel.participants.allowance import (
    READERS,
    AllowanceIdentity,
    Reader,
    cli_version,
    snapshot,
    utc_instant,
)
from synapse_channel.participants.allowance_adapters import allowance_windows
from synapse_channel.participants.allowance_identity import sign_in_fingerprint
from synapse_channel.participants.allowance_read import ALLOWANCE_INPUT_LIMIT, read_live_allowance


def _captured_bytes(path: str) -> bytes:
    """Read a bounded explicit capture from stdin or a named input file."""
    if path == "-":
        data = sys.stdin.buffer.read(ALLOWANCE_INPUT_LIMIT + 1)
    else:
        with Path(path).open("rb") as source:
            data = source.read(ALLOWANCE_INPUT_LIMIT + 1)
    if len(data) > ALLOWANCE_INPUT_LIMIT:
        raise ValueError("allowance capture exceeds 1 MiB")
    return data


def _observation_time(args: argparse.Namespace) -> datetime:
    """Require original UTC capture time or take current UTC for a live read."""
    now = datetime.now(UTC)
    if args.input is None:
        if args.observed_at is not None or args.cli_version is not None:
            raise ValueError("--observed-at and --cli-version are only for captures")
        return now
    time = utc_instant(args.observed_at)
    if time is None or time > now:
        raise ValueError("capture requires --observed-at with a valid past or present UTC instant")
    return time


def _cmd_budget(args: argparse.Namespace) -> int:
    """Print a normalised snapshot or report an invalid operator argument."""
    reader = cast(Reader, args.reader)
    try:
        if not math.isfinite(args.timeout) or not 0 < args.timeout <= 60:
            raise ValueError("timeout must be greater than zero and at most 60 seconds")
        identity = AllowanceIdentity(args.account, args.seat, args.host, _observation_time(args))
        if args.input is None:
            version, windows, reason = asyncio.run(
                read_live_allowance(reader, timeout=args.timeout)
            )
        else:
            version = cli_version(args.cli_version or "")
            if version is None or version != args.cli_version:
                raise ValueError("capture requires --cli-version with an exact version token")
            windows = allowance_windows(reader, _captured_bytes(args.input))
            reason = "no_quota_data"
        key = read_fingerprint_key(Path(args.fingerprint_key))
        fingerprint, fingerprint_reason = asyncio.run(
            sign_in_fingerprint(reader, key, timeout=args.timeout)
        )
    except AllowanceFingerprintError as error:
        print(f"synapse models budget: {error}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as error:
        # Do not print a native exception that can include a private capture path.
        message = str(error) if isinstance(error, ValueError) else "could not read the capture"
        print(f"synapse models budget: {message}", file=sys.stderr)
        return 2
    document = snapshot(
        reader,
        identity,
        version,
        windows,
        reason=reason,
        fingerprint=fingerprint,
        fingerprint_reason=fingerprint_reason or "identity_unavailable",
    )
    print(json.dumps(document, indent=2))
    return 0


def add_budget_parser(commands: _SubParsers) -> None:
    """Register the models budget subcommand with explicit account provenance."""
    command = commands.add_parser("budget", help="Read a native model allowance snapshot.")
    command.add_argument("reader", choices=READERS)
    command.add_argument("--account", required=True, help="Local account label, not an e-mail.")
    command.add_argument("--seat", default=os.environ.get("SYN_IDENTITY", ""))
    command.add_argument("--host", default=socket.gethostname())
    command.add_argument("--input", help="Captured vendor response file or '-' for stdin.")
    command.add_argument("--observed-at", help="Original capture time as an ISO UTC timestamp.")
    command.add_argument("--cli-version", help="Version token recorded with the capture.")
    command.add_argument(
        "--timeout", type=float, default=15.0, help="Live read timeout in seconds."
    )
    command.add_argument(
        "--fingerprint-key",
        default=str(default_fingerprint_key_path()),
        help="Owner key that fingerprints the signed-in vendor account (default: per-user key).",
    )
    command.set_defaults(func=_cmd_budget)
