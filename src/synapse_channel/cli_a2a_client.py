# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — outbound a2a-client CLI
"""CLI for the outbound A2A HTTP(S) client against a second peer."""

from __future__ import annotations

import argparse
import sys

from synapse_channel.a2a_client import A2AClientError, A2AOutboundClient
from synapse_channel.a2a_credentials import A2APlaintextBearerError, resolve_a2a_token
from synapse_channel.a2a_outbound_response import (
    A2AReceiptWriteError,
    serialize_a2a_receipt,
    write_a2a_receipt,
)
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.core.secret_files import SecretFileError


def _cmd_a2a_client(args: argparse.Namespace) -> int:
    """Discover, send, and get against ``--endpoint-url``."""
    try:
        token = resolve_a2a_token(
            getattr(args, "a2a_token", None),
            getattr(args, "a2a_token_file", None),
        )
        client = A2AOutboundClient(
            args.endpoint_url,
            token=token,
            timeout=float(args.timeout),
            ca_file=args.ca_file,
            tls_insecure=bool(args.tls_insecure),
            allow_insecure_http=bool(getattr(args, "a2a_allow_insecure_http", False)),
        )
        receipt = client.discover_send_get(args.message)
    except (SecretFileError, A2APlaintextBearerError) as exc:
        print(f"a2a-client: {exc}", file=sys.stderr)
        return 2
    except (ValueError, A2AClientError, OSError) as exc:
        print(f"a2a-client: {exc}", file=sys.stderr)
        return 1
    try:
        if args.output:
            path = write_a2a_receipt(args.output, receipt)
            print(f"wrote outbound receipt: {path}")
        else:
            print(serialize_a2a_receipt(receipt), end="")
    except A2AReceiptWriteError as exc:
        print(f"a2a-client: {exc}", file=sys.stderr)
        return 1
    if not receipt.get("task_id") and "message" not in (receipt.get("send_response") or {}):
        return 1
    return 0


def add_parsers(subparsers: _SubParsers) -> None:
    """Register ``a2a-client``."""
    cmd = subparsers.add_parser(
        "a2a-client",
        help=(
            "Outbound A2A HTTP(S) client: discover Agent Card, message:send, and GET task "
            "against a second peer endpoint."
        ),
    )
    cmd.add_argument(
        "--endpoint-url",
        required=True,
        help="Absolute http:// or https:// URL of the peer A2A bridge.",
    )
    cmd.add_argument(
        "--a2a-token",
        default=None,
        help="Bearer token when the peer requires auth (process-visible; prefer the file form).",
    )
    cmd.add_argument(
        "--a2a-token-file",
        default=None,
        metavar="PATH",
        help=(
            "Read the A2A bearer from this owner-only file. An explicit "
            "--a2a-token wins without opening the file."
        ),
    )
    cmd.add_argument(
        "--a2a-allow-insecure-http",
        action="store_true",
        help=(
            "Explicitly allow a bearer over plaintext HTTP outside a literal "
            "loopback IP; accepts cleartext credential risk."
        ),
    )
    cmd.add_argument(
        "--message",
        default="synapse outbound a2a probe",
        help="Text part sent via POST /message:send.",
    )
    cmd.add_argument("--timeout", type=float, default=10.0)
    cmd.add_argument("--ca-file", default=None, help="PEM CA for HTTPS peer verification.")
    cmd.add_argument(
        "--tls-insecure",
        action="store_true",
        help="Skip HTTPS certificate verification (local self-signed only).",
    )
    cmd.add_argument("--output", default=None, help="Write receipt JSON to this path.")
    cmd.set_defaults(func=_cmd_a2a_client)
