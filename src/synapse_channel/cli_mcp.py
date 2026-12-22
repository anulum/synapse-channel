# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Model Context Protocol bridge CLI command (mcp)
"""The Model-Context-Protocol bridge ``synapse`` subcommand.

``mcp`` defaults to stdio and exposes the hub's coordination verbs
to configured compatible MCP clients, bridging stdio to a live hub. It depends on the
optional ``mcp`` extra and on the stdio bridge in :mod:`synapse_channel.mcp`, so
it is kept apart from the in-process hub-client command flows;
:func:`add_parsers` registers its subparser on the top-level CLI.
The explicit ``streamable-http`` transport delegates to the private HTTPS
profile with operator-provisioned subjects and native hub identities.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Callable, Sequence

from synapse_channel.cli_mcp_http import add_http_arguments, run_http
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.client.agent import default_hub_uri
from synapse_channel.core.secret_files import SecretFileError, read_secret_file
from synapse_channel.mcp.native_session import (
    NATIVE_CLIENTS,
    NativeSessionError,
    native_stdio_session,
)
from synapse_channel.mcp.onboarding import (
    McpIdentityResolution,
    resolve_mcp_identity,
    suffixed_seat_identity,
)
from synapse_channel.mcp.server import DEFAULT_REQUEST_TIMEOUT, serve_stdio

CliDispatcher = Callable[[list[str] | None], int]
"""Top-level CLI dispatcher used by the dedicated registry entry point."""


def _run_stdio(args: argparse.Namespace, identity: McpIdentityResolution) -> int:
    """Load the credential, bind native names and own the complete stdio lifetime."""
    token_file = getattr(args, "token_file", None)
    if args.token is not None and token_file is not None:
        print("synapse mcp: use either --token or --token-file", file=sys.stderr)
        return 2
    token = (
        read_secret_file(token_file, flag="--token-file") if token_file is not None else args.token
    )
    running = identity.name
    try:
        with native_stdio_session(
            identity.name,
            tuple(getattr(args, "role", None) or ()),
            getattr(args, "native_client", None),
        ) as (name, roles):
            running = name
            print(
                f"[{name}] MCP bridge identity resolved from {identity.source}",
                file=sys.stderr,
            )
            return asyncio.run(
                serve_stdio(
                    uri=args.uri,
                    name=name,
                    token=token,
                    request_timeout=(
                        DEFAULT_REQUEST_TIMEOUT
                        if args.request_timeout is None
                        else args.request_timeout
                    ),
                    ready_timeout=args.ready_timeout,
                    roles=roles,
                    inbox_feed=getattr(args, "inbox_feed", None),
                    inbox_cursor=getattr(args, "inbox_cursor", None),
                )
            )
    except KeyboardInterrupt:
        print(f"\n[{running}] MCP server stopped.")
        return 0


def _stdio_identity(args: argparse.Namespace) -> McpIdentityResolution:
    """Resolve the stdio bridge name from ``--name``, ``--native-client`` and ``--name-suffix``.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed command line carrying ``--name``, ``--native-client`` and
        ``--name-suffix``.

    Returns
    -------
    McpIdentityResolution
        The resolved bridge identity and how it was chosen.

    Raises
    ------
    ValueError
        If the options conflict or the name cannot be resolved safely.
    """
    name = getattr(args, "name", None)
    native_client = getattr(args, "native_client", None)
    suffix = getattr(args, "name_suffix", None)
    if suffix is not None and (name is not None or native_client is not None):
        raise ValueError(
            "synapse mcp: --name-suffix cannot be combined with --name or --native-client"
        )
    if native_client and not name:
        raise ValueError("synapse mcp: --native-client requires an explicit --name prefix")
    if suffix is None:
        return resolve_mcp_identity(name)
    return suffixed_seat_identity(resolve_mcp_identity(None), suffix)


def _cmd_mcp(args: argparse.Namespace) -> int:
    """Run the Model Context Protocol server over stdio, bridged to the hub.

    Exposes the hub's coordination verbs to a configured compatible MCP client.
    Requires the optional
    ``mcp`` extra; a missing extra is reported with the install hint and exit ``1``.
    """
    if getattr(args, "transport", "stdio") == "streamable-http":
        for option, flag in (
            ("native_client", "--native-client"),
            ("name_suffix", "--name-suffix"),
        ):
            if getattr(args, option, None) is not None:
                print(f"synapse mcp: {flag} requires stdio transport", file=sys.stderr)
                return 2
        return run_http(args)
    if any(
        getattr(args, option, None)
        for option in (
            "project",
            "http_auth_file",
            "tls_cert_file",
            "tls_key_file",
            "http_allowed_host",
            "http_allowed_origin",
        )
    ):
        print(
            "synapse mcp: HTTPS provisioning requires --transport streamable-http",
            file=sys.stderr,
        )
        return 2
    try:
        identity = _stdio_identity(args)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if identity.note:
        print(f"[{identity.name}] note: {identity.note}", file=sys.stderr)
    try:
        return _run_stdio(args, identity)
    except (RuntimeError, SecretFileError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except NativeSessionError as exc:
        print(str(exc), file=sys.stderr)
        return 2


def _add_identity_options(mcp: argparse.ArgumentParser) -> None:
    """Register how the bridge chooses its hub name."""
    mcp.add_argument(
        "--name",
        default=None,
        help=(
            "Exact hub identity. Without it, use an agreeing SYN_PROJECT/SYN_IDENTITY; "
            "otherwise resolve <git-project>/mcp."
        ),
    )
    mcp.add_argument(
        "--native-client",
        choices=NATIVE_CLIENTS,
        default=None,
        help=(
            "Bind explicit --name and --role prefixes to the native session UUID; "
            "requires the client's own session variable (Grok: GROK_SESSION_ID, "
            "Claude Code: CLAUDE_CODE_SESSION_ID) and refuses a duplicate local bridge."
        ),
    )
    mcp.add_argument(
        "--name-suffix",
        default=None,
        help=(
            "Register as <SYN_IDENTITY>-<suffix>, from an agreeing SYN_PROJECT/SYN_IDENTITY "
            "that the client forwards (Codex: env_vars); refused with --name or --native-client."
        ),
    )


def add_parsers(subparsers: _SubParsers) -> None:
    """Register the ``mcp`` subparser on the top-level CLI."""
    mcp = subparsers.add_parser(
        "mcp",
        help="Run an MCP server over stdio or private HTTPS (needs the [mcp] extra).",
    )
    mcp.add_argument("--uri", default=default_hub_uri())
    _add_identity_options(mcp)
    mcp.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    mcp.add_argument(
        "--token-file",
        default=None,
        help="Owner-only shared-secret token file path; keeps the token out of argv.",
    )
    mcp.add_argument(
        "--role",
        action="append",
        default=None,
        help="Full <project>/<role> identity this bridge answers to (repeatable).",
    )
    mcp.add_argument(
        "--inbox-feed",
        default=None,
        help="Local durable relay feed for synapse_inbox (default: $SYN_HOME/feed.ndjson).",
    )
    mcp.add_argument(
        "--inbox-cursor",
        default=None,
        help="Owner-local byte cursor for synapse_inbox (default: per resolved identity).",
    )
    mcp.add_argument(
        "--request-timeout",
        type=float,
        default=None,
        help="Seconds to await a hub reply before reporting no response "
        "(default: 5 on stdio, 15 over HTTP).",
    )
    mcp.add_argument(
        "--ready-timeout",
        type=float,
        default=5.0,
        help="Seconds to wait for the hub handshake before reporting it unreachable.",
    )
    add_http_arguments(mcp)
    mcp.set_defaults(func=_cmd_mcp)


def main(
    argv: Sequence[str] | None = None,
    *,
    dispatcher: CliDispatcher | None = None,
) -> int:
    """Run the MCP face through the dedicated ``synapse-channel`` entry point.

    Parameters
    ----------
    argv : Sequence[str] | None, default=None
        MCP arguments, defaulting to ``sys.argv[1:]``.
    dispatcher : CliDispatcher | None, default=None
        Top-level Synapse dispatcher. Imported lazily when omitted to avoid a
        parser-registration cycle.

    Returns
    -------
    int
        Exit code from ``synapse mcp``.
    """
    if dispatcher is None:
        from synapse_channel import cli

        dispatcher = cli.main
    arguments = list(sys.argv[1:] if argv is None else argv)
    return dispatcher(["mcp", *arguments])
