# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — A2A CLI parser registration
"""Parser registration for Agent2Agent bridge commands."""

from __future__ import annotations

import argparse

from synapse_channel.cli_a2a_card import _cmd_a2a_card
from synapse_channel.cli_a2a_client import add_parsers as add_client_parsers
from synapse_channel.cli_a2a_interop import add_parsers as add_interop_parsers
from synapse_channel.cli_a2a_serve import _cmd_a2a_serve
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.client.agent import default_hub_uri


def _add_handoff_target_arguments(serve: argparse.ArgumentParser) -> None:
    """Register the seat the bridge hands work to, and the optional allow-list."""
    serve.add_argument(
        "--target",
        default="all",
        help=(
            "SYNAPSE seat this bridge hands work to, as one exact PROJECT/seat. "
            "The historical default all does not start. Caller metadata is ignored "
            "unless that exact seat is also given with --target-allow."
        ),
    )
    serve.add_argument(
        "--target-allow",
        action="append",
        default=None,
        metavar="PROJECT/SEAT",
        help=(
            "Let caller metadata select this exact PROJECT/seat instead of --target. "
            "Repeat for several seats. all, a glob, a peer address and an empty name "
            "are refused at startup."
        ),
    )


def add_parsers(subparsers: _SubParsers) -> None:
    """Register A2A bridge subcommands."""
    add_interop_parsers(subparsers)
    add_client_parsers(subparsers)
    card = subparsers.add_parser(
        "a2a-card",
        help="Print an A2A Agent Card projected from the live SYNAPSE capability manifest.",
    )
    card.add_argument("--uri", default=default_hub_uri())
    card.add_argument("--name", default="A2A-BRIDGE")
    card.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    card.add_argument(
        "--endpoint-url",
        required=True,
        help="Absolute URL of the A2A bridge endpoint advertised in the Agent Card.",
    )
    card.add_argument("--bridge-name", default="SYNAPSE CHANNEL")
    card.add_argument("--description", default=None)
    card.add_argument(
        "--documentation-url",
        default="https://anulum.github.io/synapse-channel",
    )
    card.add_argument(
        "--bearer-auth",
        action="store_true",
        help="Declare HTTP Bearer authentication for the advertised A2A endpoint.",
    )
    card.set_defaults(func=_cmd_a2a_card)

    serve = subparsers.add_parser(
        "a2a-serve",
        help="Run the stdlib HTTP+JSON A2A bridge for discovery, messages, and tasks.",
    )
    serve.add_argument("--uri", default=default_hub_uri())
    serve.add_argument("--name", default="A2A-BRIDGE")
    serve.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8877)
    serve.add_argument(
        "--endpoint-url",
        required=True,
        help="Absolute URL of this A2A bridge endpoint as clients will reach it.",
    )
    _add_handoff_target_arguments(serve)
    serve.add_argument("--bridge-name", default="SYNAPSE CHANNEL")
    serve.add_argument("--description", default=None)
    serve.add_argument(
        "--documentation-url",
        default="https://anulum.github.io/synapse-channel",
    )
    serve.add_argument(
        "--bearer-auth",
        action="store_true",
        help="Declare HTTP Bearer authentication for the advertised A2A endpoint.",
    )
    serve.add_argument(
        "--a2a-token",
        default=None,
        help=(
            "Bearer token required by protected A2A bridge routes (process-visible; "
            "prefer --a2a-token-file)."
        ),
    )
    serve.add_argument(
        "--a2a-token-file",
        default=None,
        metavar="PATH",
        help=(
            "Read the A2A bearer from this owner-only file. An explicit "
            "--a2a-token wins without opening the file."
        ),
    )
    serve.add_argument(
        "--allow-origin",
        action="append",
        default=None,
        metavar="ORIGIN",
        help="Permit browser requests from this exact concrete Origin "
        "(scheme://host[:port]); repeat to allow several. Opaque 'null' origins are "
        "refused. Every request must use the exact Host authority advertised by "
        "--endpoint-url. Without this option, requests carrying Origin are refused; "
        "origin-less clients remain allowed through the Host boundary.",
    )
    serve.add_argument(
        "--tls-certfile",
        default=None,
        help="PEM certificate chain for native HTTPS on the A2A edge; requires --tls-keyfile.",
    )
    serve.add_argument(
        "--tls-keyfile",
        default=None,
        help="PEM private key for native HTTPS on the A2A edge; requires --tls-certfile.",
    )
    serve.add_argument(
        "--mtls-client-ca-file",
        default=None,
        help=(
            "PEM CA bundle used to require and verify client certificates on the "
            "native HTTPS A2A edge (mutual TLS). Requires --tls-certfile/--tls-keyfile."
        ),
    )
    serve.add_argument(
        "--grpc-port",
        type=int,
        default=None,
        help=(
            "When set, also serve the optional A2A gRPC binding (SendMessage/GetTask) "
            "on this TCP port (requires grpcio / synapse-channel[a2a-grpc]). "
            "Default-off; when enabled it uses the selected A2A bearer and native "
            "TLS/mTLS files, the HTTP request concurrency ceiling, a 1 MiB message "
            "ceiling, bounded JSON parsing, stable errors, and requires each call "
            "deadline not to exceed --request-read-timeout."
        ),
    )
    serve.add_argument(
        "--insecure-off-loopback",
        action="store_true",
        help=(
            "Allow a non-loopback A2A bind without bearer authentication, or "
            "with bearer authentication over plaintext HTTP. Default refuses "
            "both postures; prefer --tls-certfile/--tls-keyfile off loopback. "
            "Use only on a trusted private network."
        ),
    )
    serve.add_argument(
        "--state-file",
        default=None,
        help=(
            "Optional JSON state file for persisted A2A tasks, push configs, "
            "and durable lifecycle event history for stream replay after restart."
        ),
    )
    serve.add_argument(
        "--task-timeout",
        type=float,
        default=300.0,
        help="Seconds before an open A2A task is marked failed while awaiting a SYNAPSE reply.",
    )
    serve.add_argument(
        "--subscribe-timeout",
        type=float,
        default=0.0,
        help="Seconds a task subscription waits for one queued lifecycle update.",
    )
    serve.add_argument(
        "--max-concurrent-requests",
        type=int,
        default=32,
        help=(
            "Hard ceiling on concurrent in-flight A2A HTTP requests "
            "(default 32). Extra connections receive 503 immediately."
        ),
    )
    serve.add_argument(
        "--request-read-timeout",
        type=float,
        default=30.0,
        help=(
            "Wall-clock seconds allowed to finish reading one HTTP request body "
            "(default 30). Incomplete or stalled bodies receive 408. Also the "
            "maximum required deadline for one optional gRPC call."
        ),
    )
    _register_serve_profile(serve)


def _register_serve_profile(serve: argparse.ArgumentParser) -> None:
    """Register the start-time bridge profile and bind the serve command.

    Parameters
    ----------
    serve : argparse.ArgumentParser
        The ``a2a-serve`` subparser.
    """
    serve.add_argument(
        "--conformance-backend",
        action="store_true",
        help=(
            "Answer official A2A TCK residual scenarios with canned Messages and "
            "completed Tasks instead of forwarding them into SYNAPSE. For a "
            "conformance run only; never enable it on a bridge that serves real work."
        ),
    )
    serve.set_defaults(func=_cmd_a2a_serve)
