# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — process CLI parser registration
"""Parser registration for long-running process commands."""

from __future__ import annotations

import argparse
import math

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.cli_processes_hub import _cmd_hub
from synapse_channel.cli_processes_security_args import add_hub_admission_arguments
from synapse_channel.cli_processes_supervisor import _cmd_supervisor
from synapse_channel.cli_processes_team import _cmd_team
from synapse_channel.cli_processes_worker import _cmd_worker
from synapse_channel.client.agent import default_hub_uri
from synapse_channel.client.llm_worker import DEFAULT_OLLAMA_BASE_URL
from synapse_channel.client.supervisor import (
    DEFAULT_HISTORY_MULTIPLIER,
    DEFAULT_IDLE_SECONDS,
    DEFAULT_INTERVAL_SECONDS,
    DEFAULT_MIN_HISTORY_SAMPLES,
    DEFAULT_MIN_PREDICTIVE_IDLE_SECONDS,
)
from synapse_channel.core.agent_liveness import (
    DEFAULT_RECIPIENT_LIVENESS_WINDOW,
    DEFAULT_WAITER_LIVENESS_WINDOW,
    DEFAULT_WARN_STALE_RECIPIENTS,
)
from synapse_channel.core.capability_card_signing import (
    DEFAULT_CAPABILITY_CARD_LIFETIME_SECONDS,
)
from synapse_channel.core.hub import (
    DEFAULT_COMPACT_HINT_THRESHOLD,
    DEFAULT_HOST,
    DEFAULT_MAX_CLIENTS,
    DEFAULT_MAX_CONNECTIONS_PER_HOST,
    DEFAULT_MAX_FINDINGS_PER_AGENT,
    DEFAULT_MAX_HISTORY,
    DEFAULT_MAX_MSG_BYTES,
    DEFAULT_PORT,
    DEFAULT_RELAY_MAX_LINES,
    DEFAULT_SHUTDOWN_CLOSE_TIMEOUT,
    DEFAULT_TAKEOVER_COOLDOWN,
)
from synapse_channel.core.ledger import (
    DEFAULT_MAX_PROGRESS,
    DEFAULT_MAX_PROGRESS_PER_AUTHOR,
    DEFAULT_MAX_PROGRESS_PER_TASK,
)
from synapse_channel.core.logging_setup import (
    DEFAULT_LOG_FORMAT,
    DEFAULT_LOG_LEVEL,
    LOG_FORMATS,
    LOG_LEVELS,
)
from synapse_channel.core.merkle_checkpoint import DEFAULT_CHECKPOINT_INTERVAL
from synapse_channel.core.name_ownership import DEFAULT_LEASE_OFFLINE_TTL
from synapse_channel.core.scoping import MAX_DECLARED_PATHS
from synapse_channel.core.state import MAX_CLAIMS_PER_AGENT, MAX_OFFERS_PER_AGENT


def _finite_limit(value: str) -> float:
    """Parse a rate or burst limit as a finite, non-negative float for argparse.

    ``nan`` would silently disable the limiter downstream (``nan > 0`` is false)
    while looking configured, and ``inf`` would configure an unbounded token
    bucket, so both are rejected at the argument boundary for every hub run —
    not only under a hardening preset.
    """
    try:
        parsed = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{value!r} is not a number") from exc
    if not math.isfinite(parsed) or parsed < 0:
        raise argparse.ArgumentTypeError(f"{value!r} must be a finite non-negative number")
    return parsed


def _non_negative_int(value: str) -> int:
    """Parse an integer limit whose zero value disables the policy."""
    try:
        parsed = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"{value!r} is not an integer") from exc
    if parsed < 0:
        raise argparse.ArgumentTypeError(f"{value!r} must be a non-negative integer")
    return parsed


def _positive_finite(value: str) -> float:
    """Parse a strictly positive finite cadence."""
    parsed = _finite_limit(value)
    if parsed == 0:
        raise argparse.ArgumentTypeError(f"{value!r} must be greater than zero")
    return parsed


def _add_logging_args(parser: argparse.ArgumentParser) -> None:
    """Add the shared ``--log-format`` / ``--log-level`` options to a daemon parser."""
    parser.add_argument(
        "--log-format",
        choices=list(LOG_FORMATS),
        default=DEFAULT_LOG_FORMAT,
        help="Log output format: human-readable text or line-delimited JSON.",
    )
    parser.add_argument(
        "--log-level",
        choices=list(LOG_LEVELS),
        default=DEFAULT_LOG_LEVEL,
        help="Minimum level emitted to the log stream.",
    )


def _add_worker_model_args(parser: argparse.ArgumentParser) -> None:
    """Add the worker's provider, model, endpoint and paid-spend arguments."""
    parser.add_argument(
        "--provider",
        choices=[
            "ollama",
            "rule",
            "tiered",
            "openai",
            "deepseek",
            "openrouter",
            "qwen",
            "mistral",
            "anthropic",
            "google",
            "xai",
            "moonshot",
        ],
        default="ollama",
    )
    parser.add_argument("--model", default="llama3")
    parser.add_argument(
        "--heavy-model", default="", help="Model for the heavy tier when --provider tiered."
    )
    parser.add_argument("--base-url", default=DEFAULT_OLLAMA_BASE_URL)
    parser.add_argument(
        "--local-endpoints",
        default=None,
        metavar="FILE",
        help="Owner-only list of the base URLs the ollama and tiered providers may reach "
        "(synapse-local-endpoints.v1); default: $XDG_CONFIG_HOME/synapse/local-endpoints.json, "
        "or only the local Ollama default when that file is absent.",
    )
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    parser.add_argument("--allow-paid-api", action="store_true")
    parser.add_argument("--paid-budget-usd", type=float, default=None)
    parser.add_argument("--price-quote-file", default=None)


def _add_memory_feed_args(hub: argparse.ArgumentParser) -> None:
    """Register how a memory consumer follows the hub: the relay log and the forward feed."""
    hub.add_argument(
        "--relay-log",
        default=None,
        help="Mirror every broadcast to this lite NDJSON log for file-based observers.",
    )
    hub.add_argument(
        "--relay-max-lines",
        type=int,
        default=DEFAULT_RELAY_MAX_LINES,
        help="Upper bound on the relay log before it is trimmed.",
    )
    hub.add_argument(
        "--feed-chat-marker",
        action="append",
        default=None,
        metavar="TEXT",
        help="A marker whose undirected, untagged chat the forward feed serves as "
        "chat_marker (repeatable; replaces the defaults Finding: and Decision:). At most "
        "16, each printable text of up to 64 characters without surrounding whitespace.",
    )


def _add_peer_token_file(hub: argparse.ArgumentParser, stem: str) -> None:
    """Add ``--<stem>-token-file``, the rotating file form of ``--<stem>-token``.

    Parameters
    ----------
    hub : argparse.ArgumentParser
        The ``synapse hub`` parser.
    stem : str
        The peer kind's option stem, such as ``claim-peer`` or ``multihub-watch``.
    """
    hub.add_argument(
        f"--{stem}-token-file",
        default=None,
        metavar="PATH",
        help=f"Read the {stem} token from this owner-only (chmod 600) file at every connection "
        "attempt, so replacing the file rotates it without a restart; an argv value is visible "
        f"to anyone running `ps`. An explicit --{stem}-token wins and does not rotate.",
    )


def _add_hub_journal_args(hub: argparse.ArgumentParser) -> None:
    """Add the durable journal path, the external witness directory, and the journal's cell.

    Parameters
    ----------
    hub : argparse.ArgumentParser
        The ``synapse hub`` parser.
    """
    hub.add_argument(
        "--db",
        default=None,
        help="Path to a durable event-log database; enables crash-safe persistence.",
    )
    hub.add_argument(
        "--witness",
        default=None,
        metavar="DIR",
        help=(
            "External witness directory. A reachable receipt for this journal that is "
            "strictly newer than the local head refuses startup. An unreachable witness "
            "allows startup, journals witness_unreachable, and raises an attention item."
        ),
    )
    hub.add_argument(
        "--cell",
        default=None,
        metavar="ID",
        help=(
            "Cell written once, when this command creates the journal. "
            "Peers only with the same cell. Omit it and the journal stays unassigned."
        ),
    )


def _add_hub_ownership_args(hub: argparse.ArgumentParser) -> None:
    """Keep name ownership, takeover and lease supervision controls together."""
    hub.add_argument(
        "--takeover-cooldown",
        type=float,
        default=DEFAULT_TAKEOVER_COOLDOWN,
        help="Seconds a name is protected from a second takeover, to blunt an eviction storm.",
    )
    hub.add_argument(
        "--identity-pins",
        help="JSON file persisting trust-on-first-use name-to-key identity pins; "
        "defaults beside a custom --db, or to ~/synapse/identity-pins.json for the "
        "conventional/no-db hub; an empty string keeps pins in memory only.",
    )
    hub.add_argument(
        "--enable-lock-checks",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Let local lock holders check ownership without renewing on every tick "
        "when the lease exceeds 60 seconds (off by default).",
    )
    hub.add_argument(
        "--lease-offline-ttl",
        type=float,
        default=DEFAULT_LEASE_OFFLINE_TTL,
        help="Seconds a name ownership lease outlives its holder disconnect before the "
        "name returns to first-come-first-owned; 0 ends the lease at disconnect.",
    )


def add_parsers(subparsers: _SubParsers) -> None:
    """Register the ``hub``, ``worker``, ``team``, and ``supervisor`` subparsers."""
    hub = subparsers.add_parser("hub", help="Run the coordination hub.")
    _add_logging_args(hub)
    hub.add_argument("--host", default=DEFAULT_HOST)
    hub.add_argument("--port", type=int, default=DEFAULT_PORT)
    _add_hub_journal_args(hub)
    hub.add_argument(
        "--attachment-recipient-policy",
        default=None,
        metavar="FILE",
        help=(
            "Owner-only recipient hub/scope/digest/expiry grants, reloaded on every peer read; "
            "requires --attachment-root and --multihub-serving-policy."
        ),
    )
    hub.add_argument(
        "--attachment-root",
        default=None,
        help=(
            "Enable private local scoped attachments under an owner-only directory; "
            "requires bound identity, durable signed frames, ACL, role grants, token, and --db."
        ),
    )
    hub.add_argument(
        "--db-key-file",
        default=None,
        help=(
            "Owner-only 32-byte key file for SQLCipher page encryption of --db "
            "(requires synapse-channel[sqlcipher]; generate with synapse encrypt-key generate)."
        ),
    )
    hub.add_argument(
        "--aef-signing-key",
        default=None,
        help=(
            "Owner-only Ed25519 private key from 'synapse merkle keygen'. Enables the "
            "native AEF v0.1 outbox route and requires both --db and --hub-id."
        ),
    )
    hub.add_argument(
        "--aef-drain-interval",
        type=_positive_finite,
        default=1.0,
        metavar="SECONDS",
        help="Positive polling cadence for the dedicated AEF outbox worker (default: 1).",
    )
    hub.add_argument(
        "--rate",
        type=_finite_limit,
        default=0.0,
        help="Per-agent sustained message rate (msgs/sec); 0 disables rate limiting.",
    )
    hub.add_argument(
        "--burst",
        type=_finite_limit,
        default=20.0,
        help="Per-agent burst allowance for --rate.",
    )
    hub.add_argument(
        "--host-rate",
        type=_finite_limit,
        default=0.0,
        help="Per-host sustained frame rate (frames/sec, heartbeats included); 0 disables it.",
    )
    hub.add_argument(
        "--host-burst",
        type=_finite_limit,
        default=40.0,
        help="Per-host burst allowance for --host-rate.",
    )
    hub.add_argument(
        "--durable-ingress-events",
        type=_non_negative_int,
        default=0,
        help=(
            "Max accepted chat events per principal inside --durable-ingress-window; "
            "0 keeps the default of 100. The quota is on unless --no-durable-ingress-quota."
        ),
    )
    hub.add_argument(
        "--durable-ingress-bytes",
        type=_non_negative_int,
        default=0,
        help=(
            "Max accepted serialized chat-frame bytes per principal inside the window; "
            "0 keeps the default of 1 MiB."
        ),
    )
    hub.add_argument(
        "--no-durable-ingress-quota",
        action="store_true",
        help=(
            "Turn off the durable-ingress chat quota, which is on by default "
            "(100 chats and 1 MiB per principal per minute). Refused with --secure."
        ),
    )
    hub.add_argument(
        "--durable-ingress-window",
        type=_finite_limit,
        default=60.0,
        help="Sliding window seconds for durable-ingress event/frame-byte quotas.",
    )
    hub.add_argument(
        "--max-history",
        type=int,
        default=DEFAULT_MAX_HISTORY,
        help="Maximum chat messages retained in memory.",
    )
    hub.add_argument(
        "--max-progress",
        type=int,
        default=DEFAULT_MAX_PROGRESS,
        help="Maximum blackboard progress notes retained in memory.",
    )
    hub.add_argument(
        "--max-progress-per-author",
        type=int,
        default=DEFAULT_MAX_PROGRESS_PER_AUTHOR,
        help="Maximum blackboard progress notes retained per author.",
    )
    hub.add_argument(
        "--max-progress-per-task",
        type=int,
        default=DEFAULT_MAX_PROGRESS_PER_TASK,
        help="Maximum blackboard progress notes retained per task id.",
    )
    hub.add_argument(
        "--board-task-cap",
        type=int,
        default=None,
        metavar="N",
        help=(
            "Bound the tasks served per board snapshot: live tasks kept ahead of "
            "terminal ones, newest updated first, and the reply carries "
            "total_tasks/truncated so consumers see the bound. Default serves the "
            "full board; set it when a long-running fleet's board outgrows a "
            "websocket frame."
        ),
    )
    hub.add_argument(
        "--max-findings-per-agent",
        type=int,
        default=DEFAULT_MAX_FINDINGS_PER_AGENT,
        help="Maximum durable findings one agent may admit before private rejection.",
    )
    _add_memory_feed_args(hub)
    hub.add_argument(
        "--max-clients",
        type=int,
        default=DEFAULT_MAX_CLIENTS,
        help="Maximum simultaneous connections before further connects are refused.",
    )
    hub.add_argument(
        "--max-unauth-clients",
        type=int,
        default=None,
        help="On a secured hub, the most sockets allowed mid-authentication at once "
        "(default: same as --max-clients), bounding an authentication-stall burst.",
    )
    hub.add_argument(
        "--max-connections-per-host",
        type=int,
        default=DEFAULT_MAX_CONNECTIONS_PER_HOST,
        help=(
            "Maximum simultaneous sockets admitted from one remote host "
            f"(default {DEFAULT_MAX_CONNECTIONS_PER_HOST}); 0 disables the "
            "per-host connection-count cap."
        ),
    )
    hub.add_argument(
        "--max-msg-kb",
        type=int,
        default=DEFAULT_MAX_MSG_BYTES // 1024,
        help="Largest accepted inbound message in KiB; a larger frame is rejected.",
    )
    hub.add_argument(
        "--max-claims-per-agent",
        type=int,
        default=MAX_CLAIMS_PER_AGENT,
        help="Most live claims one agent may hold before further claims are refused.",
    )
    hub.add_argument(
        "--max-offers-per-agent",
        type=int,
        default=MAX_OFFERS_PER_AGENT,
        help="Most live resource offers one agent may register before new offers are refused.",
    )
    hub.add_argument(
        "--max-paths-per-claim",
        type=int,
        default=MAX_DECLARED_PATHS,
        help="Most distinct paths one claim may declare before its scope widens to the worktree.",
    )
    hub.add_argument(
        "--compact-hint-threshold",
        type=int,
        default=DEFAULT_COMPACT_HINT_THRESHOLD,
        help="Event-log record count past which the hub hints at running `synapse compact`.",
    )
    _add_hub_ownership_args(hub)
    hub.add_argument(
        "--row-mac-key-file",
        default=None,
        metavar="FILE",
        help="With --db, the owner-only key that authenticates every event row "
        "(default DB.rowmac.key, created on first start); rows that fail it are "
        "quarantined on replay and the hub refuses mutations.",
    )
    hub.add_argument(
        "--checkpoint-interval",
        type=_positive_finite,
        default=DEFAULT_CHECKPOINT_INTERVAL,
        metavar="SECONDS",
        help="With --db, anchor the live log to its anti-rollback checkpoint this often "
        f"(default {DEFAULT_CHECKPOINT_INTERVAL:g}). Writes newer than the last anchor could "
        "be cut undetected after a crash; a clean shutdown anchors at once.",
    )
    hub.add_argument(
        "--shutdown-close-timeout",
        type=float,
        default=DEFAULT_SHUTDOWN_CLOSE_TIMEOUT,
        help="Seconds active WebSocket close handshakes may delay hub shutdown.",
    )
    add_hub_admission_arguments(hub)
    hub.add_argument(
        "--warn-stale-recipients",
        action=argparse.BooleanOptionalAction,
        default=DEFAULT_WARN_STALE_RECIPIENTS,
        help="Warn a sender when a directed recipient is present but not proven wake-capable — "
        "no armed -rx waiter sidecar and no genuine reaction within "
        "--recipient-liveness-window seconds. Such a stale-only match is dead-lettered and "
        "returns no_live_recipient instead of a positive receipt. Enabled by default; use "
        "--no-warn-stale-recipients for the legacy socket-presence compatibility behaviour.",
    )
    hub.add_argument(
        "--recipient-liveness-window",
        type=float,
        default=DEFAULT_RECIPIENT_LIVENESS_WINDOW,
        metavar="SECONDS",
        help="How long after its last genuine reaction a recipient stays judged live for the "
        "warning and delivery gate. A just-connected or briefly quiet agent is inside the "
        f"window and never flagged. Defaults to {DEFAULT_RECIPIENT_LIVENESS_WINDOW:g}s.",
    )
    hub.add_argument(
        "--waiter-liveness-window",
        type=float,
        default=DEFAULT_WAITER_LIVENESS_WINDOW,
        metavar="SECONDS",
        help="How long a waiter's -rx sidecar may go silent (no keepalive) before it stops "
        "counting as a live waiter for the warning and delivery gate, so a hung waiter no "
        f"longer vouches for its agent. Defaults to {DEFAULT_WAITER_LIVENESS_WINDOW:g}s.",
    )
    hub.add_argument(
        "--federation-store",
        default="",
        metavar="FILE",
        help="Compose operator-confirmed peer domains from this federation store "
        "(written by `synapse federation import`) into the live frame authorisation. "
        "Off by default; a cross-domain frame is honoured only with --require-message-auth, "
        "which binds its authority.",
    )
    hub.add_argument(
        "--federation-offer",
        default="",
        metavar="FILE",
        help="Serve this domain's own federation-bundle material (a peer-bundle JSON, "
        "authored with `synapse federation offer`) to a peer operator's "
        "`synapse federation fetch`. Off by default; the fetched material stays "
        "untrusted until the fetching operator compares fingerprints out-of-band "
        "and imports it explicitly.",
    )
    hub.add_argument(
        "--federation-observe-only",
        action="store_true",
        help="Declare the federation store is loaded for diagnostics and deny-closed "
        "refusal only, never to honour a cross-domain frame. Required to start when the "
        "store grants cross-domain scope without --require-message-auth; contradicts "
        "--require-message-auth.",
    )
    hub.add_argument(
        "--multihub-serving-policy",
        default="",
        metavar="FILE",
        help="Versioned deny-by-default policy configuring multi-hub serving grants, "
        "the audited federation store, and the required client CA. Requires native "
        "--tls-certfile/--tls-keyfile; ordinary clients may connect without a client "
        "certificate, while multi-hub requests still refuse without an authorised one.",
    )
    hub.add_argument(
        "--spend-ledger",
        default="",
        metavar="FILE",
        help="Owner-only spend ledger that makes this hub the owner of shared pools "
        "Peers authorised by --multihub-serving-policy may reserve, settle and "
        "query; pools are configured locally with `synapse spend configure`. Requires "
        "--hub-id and --multihub-serving-policy.",
    )
    hub.add_argument(
        "--hub-id",
        default=None,
        metavar="ID",
        help="Stable hub id (default: a generated syn-<hex>). Required by "
        "--namespace-owner, whose ownership map compares owners against this id.",
    )
    hub.add_argument(
        "--namespace-owner",
        action="append",
        default=[],
        metavar="NS=HUB_ID",
        help="Declare the single authoritative owning hub of a namespace (repeatable). "
        "Deny-by-default claim routing: a namespace absent from the map is ungoverned "
        "and grants nothing; a namespace owned by another hub is refused with the "
        "owner named. Requires --hub-id.",
    )
    hub.add_argument(
        "--multihub-watch",
        action="append",
        default=[],
        metavar="PEER=URI",
        help="Poll this named peer hub's event log and feed the observed asserting-owner "
        "view into partition detection (repeatable). Naming a peer here IS the operator "
        "confirmation for an always-on outbound connection. Requires --namespace-owner; "
        "a failed poll keeps the last successful observation (refusing side).",
    )
    hub.add_argument(
        "--multihub-watch-interval",
        type=float,
        default=30.0,
        metavar="SECONDS",
        help="Seconds between watch poll rounds (floor 1.0).",
    )
    hub.add_argument(
        "--peer-identity-key",
        default=None,
        metavar="FILE",
        help="Owner-only Ed25519 identity key (PEM) that signs this hub's first frame to "
        "every multi-hub peer: watch pulls, forwarded claims and messages, operator relays "
        "and dead-letter forwards. A peer that requires identity binding then admits this "
        "hub without a client certificate, for example behind a TLS-terminating proxy. "
        "Enrol the key on each peer for this hub's --hub-id. Needs --peer-identity-key-id.",
    )
    hub.add_argument(
        "--peer-identity-key-id",
        default=None,
        metavar="KEY_ID",
        help="Key id the peers' identity trust bundles know --peer-identity-key by.",
    )
    hub.add_argument(
        "--multihub-watch-token",
        default=None,
        metavar="TOKEN",
        help="Authentication token sent to secured watch peers.",
    )
    _add_peer_token_file(hub, "multihub-watch")
    hub.add_argument(
        "--multihub-watch-pin",
        action="append",
        default=[],
        metavar="PEER=sha256:HEX",
        help="Accept the named watch peer's wss:// certificate only by this SHA-256 pin "
        "(repeatable; self-signed or private-CA peers, no CA needed). The peer must "
        "also be named by --multihub-watch.",
    )
    hub.add_argument(
        "--claim-peer",
        action="append",
        default=[],
        metavar="HUB_ID=URI",
        help="Route a claim this hub does not own to its owning hub over this connection "
        "(repeatable). The key is the owning hub id from --namespace-owner; a "
        "remote-owned claim with a matching route is forwarded to the owner and the "
        "verdict relayed, while an owner with no route stays refused with the owner "
        "named (fail-closed, opt-in). Requires --namespace-owner.",
    )
    hub.add_argument(
        "--claim-peer-token",
        default=None,
        metavar="TOKEN",
        help="Authentication token sent on forwarded claims to secured owning hubs "
        "(applies to every --claim-peer route).",
    )
    _add_peer_token_file(hub, "claim-peer")
    hub.add_argument(
        "--claim-peer-pin",
        action="append",
        default=[],
        metavar="HUB_ID=sha256:HEX",
        help="Pin the named claim owner's live WSS certificate (repeatable). Required for "
        "every claim route when --multihub-client-certfile is configured.",
    )
    hub.add_argument(
        "--relay-peer",
        action="append",
        default=[],
        metavar="HUB_ID=URI",
        help="Route operator relays and dead-letter pointers to this owning hub (repeatable). "
        "Requires --namespace-owner and is deliberately independent of claim routes.",
    )
    hub.add_argument(
        "--relay-peer-token",
        default=None,
        metavar="TOKEN",
        help="Authentication token sent to every configured relay peer.",
    )
    _add_peer_token_file(hub, "relay-peer")
    hub.add_argument(
        "--relay-peer-pin",
        action="append",
        default=[],
        metavar="HUB_ID=sha256:HEX",
        help="Pin the named relay owner's live WSS certificate (repeatable). Required for "
        "every relay route when --multihub-client-certfile is configured.",
    )
    hub.add_argument(
        "--message-peer",
        action="append",
        default=[],
        metavar="HUB_ID=URI",
        help="Forward chats and delivery requests addressed to PROJECT/seat@HUB_ID to this "
        "peer hub (repeatable). A target on an unlisted hub is refused. The peer accepts "
        "forwards only for namespaces its --multihub-serving-policy grants this hub.",
    )
    hub.add_argument(
        "--message-peer-token",
        default=None,
        metavar="TOKEN",
        help="Connect token sent to every --message-peer that gates its first frame.",
    )
    _add_peer_token_file(hub, "message-peer")
    hub.add_argument(
        "--message-peer-pin",
        action="append",
        default=[],
        metavar="HUB_ID=sha256:HEX",
        help="Pin the named message peer's live WSS certificate (repeatable). Required for "
        "every message peer when --multihub-client-certfile is configured.",
    )
    hub.add_argument(
        "--message-forward-ttl",
        type=float,
        default=86_400.0,
        metavar="SECONDS",
        help="Retry an unanswered forwarded chat for this long before it expires "
        "(default 86400; minimum 1).",
    )
    hub.add_argument(
        "--require-relay-reason",
        action="store_true",
        help="Refuse governed operator relays that do not carry an auditable reason.",
    )
    hub.add_argument(
        "--require-two-person-relay",
        action="store_true",
        help="Hold an authorised relay until a second trust-domain principal approves it.",
    )
    hub.add_argument(
        "--insecure-off-loopback",
        action="store_true",
        help="Bind a non-loopback host even without a token (and metrics token), or "
        "with a token but over plaintext ws:// without native TLS; by default such "
        "an exposed bind is refused rather than only warned about.",
    )
    hub.add_argument(
        "--insecure-plaintext-at-rest",
        action="store_true",
        help="Bind a non-loopback host with a plaintext --db event store; by default "
        "an exposed hub refuses a plaintext durable store (encrypt it with "
        "--db-key-file). Loopback binds and encrypted stores are unaffected.",
    )
    hub.add_argument(
        "--insecure-unbound-identity",
        action="store_true",
        help="Start an off-loopback or declared multi-seat hub without provisioned "
        "identity (--identity-trust with --require-identity-binding); by default such "
        "a hub refuses to start, because any token holder could register as any seat.",
    )
    hub.add_argument(
        "--allow-origin",
        action="append",
        default=[],
        metavar="ORIGIN",
        help="Admit browser WebSocket handshakes from this exact concrete Origin "
        "(scheme://host[:port]); repeat to allow several. Opaque 'null' and wildcards "
        "are refused. Without this list every Origin-bearing browser handshake is "
        "rejected; native clients without Origin still require a trusted Host.",
    )
    hub.add_argument(
        "--advertised-host",
        default=None,
        metavar="HOST[:PORT]",
        help="Trusted Host authority clients use when the bind is not loopback "
        "(or behind a reverse proxy). Required for fail-closed Host checks on "
        "0.0.0.0/:: binds; never invents a wildcard trust.",
    )
    hub.set_defaults(func=_cmd_hub)

    worker = subparsers.add_parser("worker", help="Run an on-channel model worker.")
    _add_logging_args(worker)
    worker.add_argument("--name", default="FAST")
    worker.add_argument(
        "--prefix",
        default="",
        help="Namespace prepended to --name to form the worker's identity, e.g. "
        "'remanentia/' so the same role runs per project without a name clash.",
    )
    worker.add_argument("--uri", default=default_hub_uri())
    _add_worker_model_args(worker)
    worker.add_argument("--max-context", type=int, default=8)
    worker.add_argument("--reply-target-mode", choices=["all", "sender"], default="all")
    worker.add_argument("--min-reply-interval", type=float, default=0.7)
    worker.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    worker.add_argument(
        "--task-class",
        action="append",
        default=None,
        help="Routing class to advertise (repeatable); defaults to 'chat'.",
    )
    worker.add_argument(
        "--capability-card-key",
        default=None,
        metavar="FILE",
        help="Owner-only Ed25519 PEM used to sign this worker's capability card.",
    )
    worker.add_argument(
        "--capability-card-key-id",
        default="",
        metavar="ID",
        help="Public id of --capability-card-key in the hub card-trust bundle.",
    )
    worker.add_argument(
        "--capability-card-project",
        default="",
        metavar="PROJECT",
        help="Optional assertion of the worker name prefix before '/'; must match it.",
    )
    worker.add_argument(
        "--capability-card-lifetime-seconds",
        type=float,
        default=DEFAULT_CAPABILITY_CARD_LIFETIME_SECONDS,
        metavar="SECONDS",
        help="Signed-card lifetime; defaults to the live capability TTL.",
    )
    worker.set_defaults(func=_cmd_worker)

    team = subparsers.add_parser("team", help="Launch a hub plus local workers.")
    team.add_argument("--port", type=int, default=DEFAULT_PORT)
    team.add_argument("--no-workers", action="store_true")
    team.add_argument("--fast-model", default=None)
    team.add_argument("--reason-model", default=None)
    team.add_argument(
        "--prefix",
        default="",
        help="Namespace prepended to every worker name (e.g. 'remanentia/'), so a "
        "team can run per project without clashing with another project's roster.",
    )
    team.set_defaults(func=_cmd_team)

    supervisor = subparsers.add_parser(
        "supervisor", help="Run an LLM-free supervisor that re-offers stalled tasks."
    )
    supervisor.add_argument("--uri", default=default_hub_uri())
    supervisor.add_argument("--name", default="SUPERVISOR")
    supervisor.add_argument("--idle-seconds", type=float, default=DEFAULT_IDLE_SECONDS)
    supervisor.add_argument(
        "--no-predictive-stall",
        action="store_false",
        dest="predictive_stall",
        help="Disable completed-task history when deciding whether in-progress work stalled.",
    )
    supervisor.add_argument(
        "--history-multiplier",
        type=float,
        default=DEFAULT_HISTORY_MULTIPLIER,
        help="Multiplier applied to the median historical activity gap.",
    )
    supervisor.add_argument(
        "--min-history-samples",
        type=int,
        default=DEFAULT_MIN_HISTORY_SAMPLES,
        help="Minimum historical activity gaps required before predictive stall detection is used.",
    )
    supervisor.add_argument(
        "--min-predictive-idle-seconds",
        type=float,
        default=DEFAULT_MIN_PREDICTIVE_IDLE_SECONDS,
        help="Floor below which predictive stall detection never re-offers a task.",
    )
    supervisor.add_argument("--interval", type=float, default=DEFAULT_INTERVAL_SECONDS)
    supervisor.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    supervisor.add_argument(
        "--ready-timeout", type=float, default=5.0, help="Seconds to await hub readiness."
    )
    supervisor.set_defaults(func=_cmd_supervisor)
