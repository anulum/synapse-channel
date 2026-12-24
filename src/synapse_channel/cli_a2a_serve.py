# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — A2A bridge serve CLI command
"""Agent2Agent bridge startup command for the ``synapse`` CLI."""

from __future__ import annotations

import argparse
import asyncio
import math
import ssl
import sys
from collections.abc import Callable
from typing import Any

from synapse_channel.a2a import agent_card_from_manifest
from synapse_channel.a2a_bind_exposure import a2a_bind_problems, a2a_endpoint_scheme_warnings
from synapse_channel.a2a_conformance_backend import ConformanceA2ABridge
from synapse_channel.a2a_credentials import resolve_a2a_token
from synapse_channel.a2a_http import serve_a2a_http
from synapse_channel.a2a_http_protocol import endpoint_authorities, normalise_origin
from synapse_channel.a2a_server import A2ABridge, SynapseAgentRuntime
from synapse_channel.a2a_store import A2ATaskStore
from synapse_channel.a2a_task_flow import exact_project_seat
from synapse_channel.cli_a2a_types import (
    AsyncRunner,
    BridgeFactory,
    CardBuilder,
    ManifestFetcher,
    RuntimeFactory,
    ServerRunner,
    StoreFactory,
)
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.connect_failures import welcomed
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.secret_files import SecretFileError
from synapse_channel.core.tls import (
    HubTLSConfigError,
    build_mutual_tls_server_ssl_context,
    build_server_ssl_context,
)


async def _fetch_manifest(
    *,
    uri: str,
    name: str,
    token: str | None,
    agent_factory: Any = SynapseAgent,
    ready_timeout: float = 5.0,
    attempts: int = 50,
    poll_interval: float = 0.05,
) -> list[dict[str, Any]] | None:
    """Fetch one manifest snapshot for bridge startup."""
    results: list[list[dict[str, Any]]] = []

    async def collect(data: dict[str, Any]) -> None:
        if data.get("type") == MessageType.MANIFEST_SNAPSHOT:
            manifest = data.get("manifest", [])
            if isinstance(manifest, list):
                results.append([card for card in manifest if isinstance(card, dict)])

    agent = agent_factory(name, collect, uri=uri, verbose=False, token=token)
    conn_task = asyncio.create_task(agent.connect())
    try:
        if not await welcomed(agent, conn_task, timeout=ready_timeout):
            return None
        await agent.request_manifest()
        for _ in range(attempts):
            if results:
                break
            await asyncio.sleep(poll_interval)
        return results[-1] if results else []
    finally:
        agent.running = False
        conn_task.cancel()


async def _a2a_inbound_handler(bridge_ref: dict[str, Any], data: dict[str, Any]) -> None:
    """Forward inbound SYNAPSE frames to the bridge for A2A task correlation."""
    bridge = bridge_ref.get("bridge")
    if bridge is not None:
        bridge.handle_synapse_frame(data)


def _profile_bridge_factory(
    args: argparse.Namespace, bridge_factory: BridgeFactory
) -> BridgeFactory:
    """Return the bridge class chosen once at start.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed ``a2a-serve`` arguments.
    bridge_factory : BridgeFactory
        Production bridge factory.

    Returns
    -------
    BridgeFactory
        ``bridge_factory`` for real work, or the separate conformance bridge when
        ``--conformance-backend`` was given; the latter is announced on stderr.
    """
    if not getattr(args, "conformance_backend", False):
        return bridge_factory
    print(
        f"[{args.name}] WARNING: conformance backend enabled; TCK scenario requests "
        "receive canned answers and are not forwarded into SYNAPSE.",
        file=sys.stderr,
    )
    return ConformanceA2ABridge


def _report_bind_problems(
    name: str,
    problems: list[str],
    *,
    insecure_off_loopback: bool,
) -> int:
    """Print bind problems and return 2 when they still refuse startup."""
    if not problems:
        return 0
    if not insecure_off_loopback:
        joined = "; ".join(problems)
        print(f"[{name}] Refusing to bind A2A bridge: {joined}.", file=sys.stderr)
        return 2
    for problem in problems:
        print(f"[{name}] WARNING: {problem}.", file=sys.stderr)
    return 0


def _handoff_target_error(name: str, target: str, allow: list[str] | None) -> str | None:
    """Return a startup refusal when the hand-off seat or allow-list is unusable."""
    if not exact_project_seat(target):
        return (
            f"[{name}] Refusing to start: --target must be one exact PROJECT/seat. "
            "all, a glob, a peer address, an empty name, and any other shape do not "
            "start. Set --target to one seat, for example PROJECT/seat."
        )
    for entry in allow or ():
        if exact_project_seat(entry):
            continue
        return (
            f"[{name}] Refusing to start: --target-allow {entry!r} is not one exact "
            "PROJECT/seat. all, a glob, a peer address and an empty name are never members."
        )
    return None


def _refuse_unusable_handoff(args: argparse.Namespace) -> bool:
    """Print a startup refusal when the configured seat cannot be stored."""
    message = _handoff_target_error(
        str(args.name),
        str(args.target),
        getattr(args, "target_allow", None),
    )
    if message is None:
        return False
    print(message, file=sys.stderr)
    return True


def _cmd_a2a_serve(
    args: argparse.Namespace,
    *,
    async_runner: AsyncRunner[Any] = asyncio.run,
    manifest_fetcher: ManifestFetcher = _fetch_manifest,
    card_builder: CardBuilder = agent_card_from_manifest,
    agent_factory: Callable[..., SynapseAgent] = SynapseAgent,
    runtime_factory: RuntimeFactory = SynapseAgentRuntime,
    bridge_factory: BridgeFactory = A2ABridge,
    store_factory: StoreFactory = A2ATaskStore,
    server_runner: ServerRunner = serve_a2a_http,
    grpc_server_starter: Callable[..., tuple[Any, Any]] | None = None,
) -> int:
    """Dispatch the ``a2a-serve`` subcommand."""
    try:
        a2a_token = resolve_a2a_token(
            getattr(args, "a2a_token", None),
            getattr(args, "a2a_token_file", None),
        )
    except SecretFileError as exc:
        print(f"[{args.name}] Cannot read A2A bearer file: {exc}.", file=sys.stderr)
        return 2
    try:
        allowed_origins = tuple(
            normalise_origin(origin) for origin in (getattr(args, "allow_origin", None) or ())
        )
        allowed_authorities = endpoint_authorities(args.endpoint_url)
    except ValueError as exc:
        print(f"[{args.name}] Invalid A2A browser boundary: {exc}.", file=sys.stderr)
        return 2
    if args.bearer_auth and not a2a_token:
        print(
            f"[{args.name}] --a2a-token or --a2a-token-file is required when "
            "--bearer-auth is enabled.",
            file=sys.stderr,
        )
        return 2
    client_ca = getattr(args, "mtls_client_ca_file", None)
    ssl_context: ssl.SSLContext | None
    try:
        if client_ca:
            ssl_context = build_mutual_tls_server_ssl_context(
                certfile=getattr(args, "tls_certfile", None),
                keyfile=getattr(args, "tls_keyfile", None),
                client_ca_file=client_ca,
            )
        else:
            ssl_context = build_server_ssl_context(
                certfile=getattr(args, "tls_certfile", None),
                keyfile=getattr(args, "tls_keyfile", None),
            )
    except HubTLSConfigError as exc:
        print(f"[{args.name}] A2A TLS configuration error: {exc}.", file=sys.stderr)
        return 2
    tls_active = ssl_context is not None
    # Native TLS (--tls-certfile/--tls-keyfile) clears the plaintext-bearer refuse.
    # Operators who terminate TLS at a reverse proxy should still bind the bridge
    # on loopback; --insecure-off-loopback acknowledges residual cleartext risk.
    bind_problems = a2a_bind_problems(
        args.host,
        bearer_auth=bool(args.bearer_auth),
        tls_active=tls_active,
    )
    if _report_bind_problems(
        args.name,
        bind_problems,
        insecure_off_loopback=bool(args.insecure_off_loopback),
    ):
        return 2
    for warning in a2a_endpoint_scheme_warnings(
        args.endpoint_url,
        tls_active=tls_active,
    ):
        print(f"[{args.name}] WARNING: {warning}.", file=sys.stderr)
    max_concurrent = int(getattr(args, "max_concurrent_requests", 32))
    read_timeout = float(getattr(args, "request_read_timeout", 30.0))
    if max_concurrent < 1:
        print(
            f"[{args.name}] --max-concurrent-requests must be >= 1.",
            file=sys.stderr,
        )
        return 2
    if not math.isfinite(read_timeout) or read_timeout <= 0.0:
        print(
            f"[{args.name}] --request-read-timeout must be finite and > 0.",
            file=sys.stderr,
        )
        return 2
    if _refuse_unusable_handoff(args):
        return 2
    manifest = async_runner(
        manifest_fetcher(uri=args.uri, name=f"{args.name}-manifest", token=args.token)
    )
    if manifest is None:
        print(f"[{args.name}] Could not reach hub at {args.uri}.", file=sys.stderr)
        return 1
    agent_card = card_builder(
        manifest,
        endpoint_url=args.endpoint_url,
        name=args.bridge_name,
        description=args.description
        or "Local-first A2A bridge for SYNAPSE coordination and capability discovery.",
        documentation_url=args.documentation_url,
        bearer_auth=args.bearer_auth,
    )
    capabilities = agent_card.setdefault("capabilities", {})
    if isinstance(capabilities, dict):
        capabilities["streaming"] = True
        capabilities["pushNotifications"] = True
        capabilities["extendedAgentCard"] = bool(args.bearer_auth)
    bridge_ref: dict[str, Any] = {"bridge": None}

    async def _handler(data: dict[str, Any]) -> None:
        await _a2a_inbound_handler(bridge_ref, data)

    agent = agent_factory(args.name, _handler, uri=args.uri, verbose=False, token=args.token)
    runtime = runtime_factory(agent)
    if isinstance(runtime, SynapseAgentRuntime):
        runtime.operation_timeout_seconds = read_timeout
    if not runtime.start():
        print(f"[{args.name}] Could not establish persistent hub connection.", file=sys.stderr)
        runtime.stop()
        return 1
    bridge = _profile_bridge_factory(args, bridge_factory)(
        agent=agent,
        agent_card=agent_card,
        target=args.target,
        store=store_factory(storage_path=args.state_file),
        submit=runtime.run,
        auth_token=a2a_token if args.bearer_auth else None,
        allowed_origins=allowed_origins,
        allowed_authorities=allowed_authorities,
        task_timeout_seconds=args.task_timeout,
        subscribe_wait_seconds=args.subscribe_timeout,
        target_allow=tuple(getattr(args, "target_allow", None) or ()),
    )
    bridge_ref["bridge"] = bridge
    scheme = "https" if tls_active else "http"
    grpc_port = getattr(args, "grpc_port", None)
    grpc_server = None
    if grpc_port is not None:
        try:
            from synapse_channel.a2a_grpc import (
                DEFAULT_MAX_GRPC_MESSAGE_BYTES,
                SERVICE_NAME,
                A2AGrpcPolicy,
                build_grpc_server_credentials,
                start_grpc_in_background,
            )

            grpc_host = args.host
            grpc_credentials = (
                build_grpc_server_credentials(
                    certfile=args.tls_certfile,
                    keyfile=args.tls_keyfile,
                    client_ca_file=client_ca,
                )
                if tls_active
                else None
            )
            grpc_policy = A2AGrpcPolicy(
                bearer_token=bridge.auth_token,
                max_receive_message_bytes=DEFAULT_MAX_GRPC_MESSAGE_BYTES,
                max_send_message_bytes=DEFAULT_MAX_GRPC_MESSAGE_BYTES,
                max_concurrent_rpcs=max_concurrent,
                max_rpc_seconds=read_timeout,
            )
            starter = grpc_server_starter or start_grpc_in_background
            grpc_server, _grpc_thread = starter(
                bridge,
                host=grpc_host,
                port=int(grpc_port),
                server_credentials=grpc_credentials,
                policy=grpc_policy,
            )
            grpc_scheme = "grpcs" if grpc_credentials is not None else "grpc"
            interfaces = agent_card.setdefault("supportedInterfaces", [])
            if isinstance(interfaces, list):
                interfaces.append(
                    {
                        "url": f"{grpc_scheme}://{grpc_host}:{int(grpc_port)}",
                        "protocolBinding": "GRPC",
                        "protocolVersion": "1.0",
                        "service": SERVICE_NAME,
                    }
                )
            print(
                f"[{args.name}] A2A gRPC binding on "
                f"{grpc_scheme}://{grpc_host}:{int(grpc_port)} ({SERVICE_NAME}; "
                f"bearer={'required' if bridge.auth_token else 'off'}; "
                f"max-rpcs={max_concurrent}; deadline={read_timeout:g}s)"
            )
        except (OSError, RuntimeError, ValueError) as exc:
            print(f"[{args.name}] A2A gRPC unavailable: {exc}.", file=sys.stderr)
            runtime.stop()
            return 2
    try:
        mtls_note = " (mTLS client-CA required)" if client_ca else ""
        print(
            f"[{args.name}] A2A bridge listening on {scheme}://{args.host}:{args.port}{mtls_note}"
        )
        server_runner(
            bridge=bridge,
            host=args.host,
            port=args.port,
            max_concurrent_requests=max_concurrent,
            request_read_timeout_seconds=read_timeout,
            ssl_context=ssl_context,
        )
    except KeyboardInterrupt:
        print(f"\n[{args.name}] A2A bridge stopped by user.")
    finally:
        if grpc_server is not None:
            grpc_server.stop(grace=None)
        runtime.stop()
    return 0
