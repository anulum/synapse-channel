# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — hub security CLI arguments
"""Register the hub's authentication, authorisation, and transport options."""

from __future__ import annotations

import argparse

from synapse_channel.cli_deprecated_options import (
    METRICS_QUERY_FLAG_REMOVAL_VERSION,
    DeprecatedMetricsQueryTokenAction,
)
from synapse_channel.cli_verdicts import add_policy_arguments
from synapse_channel.core.capability_card_trust import (
    DEFAULT_CAPABILITY_CARD_CLOCK_SKEW_SECONDS,
    DEFAULT_CAPABILITY_CARD_HISTORY_CAPACITY,
    DEFAULT_CAPABILITY_CARD_HISTORY_RETENTION_SECONDS,
)
from synapse_channel.core.hub import DEFAULT_AUTH_TIMEOUT
from synapse_channel.core.hub_defaults import DEFAULT_STOP_BOUND_SECONDS
from synapse_channel.core.identity_enrollments import (
    DEFAULT_ENROLLMENT_RATE,
    DEFAULT_ENROLLMENT_WINDOW_SECONDS,
)
from synapse_channel.core.message_auth import (
    DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS,
    MessageAuthCoverage,
)
from synapse_channel.token_set_admin import positive_days


def add_hub_approval_load_argument(hub: argparse.ArgumentParser) -> None:
    """Add the opt-in approval-load policy file to the hub parser."""
    hub.add_argument(
        "--approval-load-policy",
        default="",
        metavar="FILE",
        help="Owner-only JSON approval-load policy (schema synapse-approval-load-policy.v1): "
        "per-role and per-approver request rates, a minimum review time and a maximum batch "
        "size. Under it an approval request must name approver= or approver_role= when its "
        "project has a rule, and is refused over its rate; fast decisions and oversized "
        "batches are flagged for audit, never refused. Requires --db. Off by default.",
    )


def add_hub_message_auth_coverage_argument(hub: argparse.ArgumentParser) -> None:
    """Add ``--message-auth-coverage``: which frames ``--require-message-auth`` covers."""
    hub.add_argument(
        "--message-auth-coverage",
        choices=tuple(coverage.value for coverage in MessageAuthCoverage),
        default=MessageAuthCoverage.FULL.value,
        help="Which frames --require-message-auth requires to be signed. 'full' (the "
        "default) covers every mutating frame except heartbeat and peer-hub requests. "
        "'legacy' keeps the first tranche (claims, releases, task updates, handoffs, "
        "checkpoints, delivery-journal, attachment and resource frames) for clients "
        "that sign only those. Paranoid mode refuses 'legacy'.",
    )


def add_hub_admission_arguments(hub: argparse.ArgumentParser) -> None:
    """Add the security options and the verdict-gate options to the hub parser."""
    add_hub_security_arguments(hub)
    add_hub_message_auth_coverage_argument(hub)
    add_hub_approval_load_argument(hub)
    add_hub_mailbox_custodians_argument(hub)
    add_hub_service_grants_argument(hub)
    add_hub_token_set_argument(hub)
    add_hub_metrics_token_set_argument(hub)
    add_hub_message_auth_key_set_argument(hub)
    add_hub_frame_signature_argument(hub)
    add_policy_arguments(hub)
    add_hub_ladder_arguments(hub)


def _positive_seconds(value: str) -> float:
    """Parse a whole or fractional number of seconds above zero for ``--stop-bound``."""
    try:
        seconds = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not a number of seconds") from None
    if not 0 < seconds < float("inf"):
        raise argparse.ArgumentTypeError("the stop bound must be above zero and finite")
    return seconds


def add_hub_ladder_arguments(hub: argparse.ArgumentParser) -> None:
    """Add ``--ladder`` and ``--stop-bound``, the autonomy ladder's hub options."""
    hub.add_argument(
        "--ladder",
        choices=("on", "off"),
        default="off",
        help="Turn on the autonomy ladder's enforcement: refuse an automated approval of an "
        "operation at level A1 (checked again when the note is journalled), and record the hub's "
        "triggers with their step down to A1: an incorrect acceptance, an operation past its "
        "deadline unverified, a stop unsettled past --stop-bound. Off by default; without it the "
        "hub refuses no approval for its level and records no trigger of its own.",
    )
    hub.add_argument(
        "--stop-bound",
        type=_positive_seconds,
        default=DEFAULT_STOP_BOUND_SECONDS,
        metavar="SECONDS",
        help="Seconds a stop may stay at stop requested before the hub records a trigger and "
        "lowers the stopped scope to A1 (default 900).",
    )


def add_hub_frame_signature_argument(hub: argparse.ArgumentParser) -> None:
    """Add ``--require-signed-frames`` and ``--require-identity-proof``."""
    hub.add_argument(
        "--require-identity-proof",
        action="store_true",
        help="Refuse a registration that proves no identity key. Without operator identity "
        "binding the hub pins each name to the first key that proves it; this also refuses a "
        "name that presents no proof, so every connection is bound to a key. Current synapse "
        "clients prove the machine identity on their own. Off by default.",
    )
    hub.add_argument(
        "--require-signed-frames",
        action="store_true",
        help="Require every state-changing frame after registration to carry an Ed25519 "
        "signature by the identity key that proved the connection, bound to this hub, the "
        "connection's session nonce and a growing sequence. A connection that registers "
        "without a verified identity signature is refused. Off by default.",
    )


def add_hub_metrics_token_set_argument(hub: argparse.ArgumentParser) -> None:
    """Add ``--metrics-token-set``, the rotatable bearer source for ``/metrics``."""
    hub.add_argument(
        "--metrics-token-set",
        default=None,
        metavar="PATH",
        help="Guard /metrics and /health with an owner-only JSON token set (the "
        "--token-set format: digests, validity windows; entries must not name "
        "agents). The hub re-reads it when it changes, so the metrics bearer "
        "rotates without a restart. Cannot be combined with --metrics-token or "
        "--metrics-token-file.",
    )


def add_hub_message_auth_key_set_argument(hub: argparse.ArgumentParser) -> None:
    """Add ``--message-auth-key-set``, the rotatable source of per-message keys."""
    hub.add_argument(
        "--message-auth-key-set",
        default=None,
        metavar="PATH",
        help="Read per-message HMAC keys from an owner-only JSON key set whose entries "
        "name an owner-only secret_file, their senders and an optional not_before/"
        "not_after window. The hub re-reads it when the set or a secret file changes, "
        "so keys rotate without a restart; a key past its not_after is refused "
        "'expired'. Cannot be combined with --message-auth-key or "
        "--message-auth-key-file.",
    )


def add_hub_service_grants_argument(hub: argparse.ArgumentParser) -> None:
    """Add the operator's file of the programs that may answer for a prefix."""
    hub.add_argument(
        "--service-grants",
        default=None,
        metavar="FILE",
        help=(
            "Owner-only file of the programs that may answer service.call for a prefix, each "
            "with its public key; read again after every change. Without it no prefix is granted."
        ),
    )


def add_hub_token_set_argument(hub: argparse.ArgumentParser) -> None:
    """Add ``--token-set``, the identified and rotatable connect-token source."""
    hub.add_argument(
        "--token-set",
        default=None,
        help=(
            "Owner-only JSON token set: several identified tokens, each stored as a "
            "digest with an optional validity window and agent names. The hub "
            "re-reads it when it changes, so tokens rotate without a restart. "
            "Cannot be combined with --token, --token-file or SYNAPSE_TOKEN."
        ),
    )
    hub.add_argument(
        "--require-token-expiry",
        action="store_true",
        help=(
            "With --token-set: admit no connection with a token that has no not_after. "
            "The set is still applied, so a retire always takes effect."
        ),
    )
    hub.add_argument(
        "--max-token-days",
        type=positive_days,
        default=None,
        metavar="DAYS",
        help=(
            "With --token-set: admit no connection with a token that stays valid for "
            "more than DAYS days from the moment of the connection, or never ends. "
            "The set is still applied, so a retire always takes effect."
        ),
    )
    hub.add_argument(
        "--token-expiry-closes-sessions",
        action="store_true",
        help=(
            "With --token-set: close a session with code 4401 when the token that "
            "admitted it expires or is retired. By default expiry and retirement "
            "refuse new connections only and open sessions stay connected."
        ),
    )


def add_hub_mailbox_custodians_argument(hub: argparse.ArgumentParser) -> None:
    """Add the custodian map that decides who may hand over or close a mailbox."""
    hub.add_argument(
        "--mailbox-custodians",
        default="",
        metavar="FILE",
        help="JSON object naming who may hand over or close a mailbox nobody collects: "
        "keys are a name, a project or '*', values are custodian names; the name's own "
        "entry wins, then its project's, then '*'. A missing file names no custodian; a "
        "malformed file refuses startup. The name itself and an operator granted "
        "mailbox-handover by --acl-policy may act without a custodian entry.",
    )


def add_hub_security_arguments(hub: argparse.ArgumentParser) -> None:
    """Add security-profile and security-material options to the hub parser.

    Parameters
    ----------
    hub : argparse.ArgumentParser
        Production ``synapse hub`` parser receiving the options.
    """
    hub.add_argument(
        "--tls-certfile",
        default=None,
        help="PEM certificate chain for native WSS; requires --tls-keyfile.",
    )
    hub.add_argument(
        "--tls-keyfile",
        default=None,
        help="PEM private key for native WSS; requires --tls-certfile.",
    )
    hub.add_argument(
        "--multihub-client-certfile",
        default=None,
        metavar="FILE",
        help="Owner-only PEM client certificate chain presented by this hub to pinned "
        "multi-hub watch, claim, and relay peers; requires --multihub-client-keyfile.",
    )
    hub.add_argument(
        "--multihub-client-keyfile",
        default=None,
        metavar="FILE",
        help="Owner-only PEM private key paired with --multihub-client-certfile.",
    )
    hub.add_argument(
        "--paranoid",
        action="store_true",
        help="Require a strict local hub profile and print missing hardening hooks.",
    )
    hub.add_argument(
        "--team-secure",
        action="store_true",
        help="Multi-seat trust profile: require a connect token, identity binding "
        "(--identity-trust), role-claim grants (--role-grants), and private directed "
        "messages. Lighter than --paranoid (no TLS/ACL/HMAC mandate); combine both "
        "when a multi-seat hub is also network-exposed. Fails closed if material is "
        "missing; prints recommended next hardening steps on stderr.",
    )
    hub.add_argument(
        "--secure",
        action="store_true",
        help="Strict multi-seat production umbrella: compose --team-secure and --paranoid, then "
        "bound per-agent (100/s), per-host (500/s), and per-host connection (10) flood limits. "
        "Requires a token, --db, --identity-trust, --role-grants, a --message-auth-key, "
        "--acl-policy, and --tls-certfile/--tls-keyfile (plus --metrics-token, "
        "--metrics-token-file or --metrics-token-set when --metrics is on); fails closed listing "
        "all missing material at once. A stricter positive limit is kept; a limit above a preset "
        "ceiling is refused. Prints one consolidated report.",
    )
    hub.add_argument(
        "--token",
        default=None,
        help="Require this shared-secret token from connecting agents (off by default).",
    )
    hub.add_argument(
        "--metrics",
        action="store_true",
        help="Also serve HTTP GET /metrics (Prometheus) and /health on the same port.",
    )
    hub.add_argument(
        "--auth-timeout",
        type=float,
        default=DEFAULT_AUTH_TIMEOUT,
        help="On a secured hub (--token), seconds to wait for an authenticated first "
        "frame before closing the socket (no welcome/roster until then).",
    )
    hub.add_argument(
        "--metrics-token",
        default=None,
        help="Require this token (Authorization: Bearer) for /metrics and /health, so "
        "an exposed endpoint does not leak metadata (off by default).",
    )
    hub.add_argument(
        "--metrics-token-file",
        default=None,
        metavar="PATH",
        help="Read the metrics bearer token from this owner-only (chmod 600) file "
        "instead of --metrics-token; prefer it for a real secret — an argv value "
        "is visible to anyone running `ps`. An explicit --metrics-token wins.",
    )
    hub.add_argument(
        "--metrics-query-token-ok",
        action=DeprecatedMetricsQueryTokenAction,
        default=False,
        help="Deprecated: also accept the metrics token as a ?token= query parameter "
        f"until {METRICS_QUERY_FLAG_REMOVAL_VERSION} (off by default; a query token can "
        "leak into logs, history, "
        "and proxy records). "
        "Loopback-only: binding a non-loopback host with this set is refused unless "
        "--insecure-off-loopback is also passed.",
    )
    hub.add_argument(
        "--message-auth-key",
        action="append",
        default=[],
        metavar="KEY_ID:SECRET:SENDER[,SENDER...]",
        help="Enable a sender-bound per-message HMAC key for signed mutating frames; "
        "repeat for rotation. Off by default.",
    )
    hub.add_argument(
        "--message-auth-key-file",
        default=None,
        metavar="PATH",
        help="Read KEY_ID:SECRET:SENDER[,SENDER...] entries (one per line, # comments "
        "allowed) from this owner-only (chmod 600) file; prefer it for real secrets — "
        "an argv value is visible to anyone running `ps`. Entries merge with any "
        "--message-auth-key values for rotation.",
    )
    hub.add_argument(
        "--require-message-auth",
        action="store_true",
        help="Require signed per-message authentication on mutating frames when "
        "--message-auth-key is configured. Off by default for compatibility.",
    )
    hub.add_argument(
        "--message-auth-window-seconds",
        type=float,
        default=DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS,
        help="Timestamp window accepted for per-message authentication frames.",
    )
    hub.add_argument(
        "--message-auth-replay-capacity",
        type=int,
        default=4096,
        help="Maximum live nonce entries retained for replay detection in the "
        "process-local cache and optional durable ledger.",
    )
    hub.add_argument(
        "--message-auth-replay-db",
        default=None,
        metavar="PATH",
        help="Crash-durable authenticated-frame nonce ledger. With "
        "--require-message-auth and --db, defaults to <DB>.message-auth.db. "
        "An explicit path is required for a durable in-memory hub.",
    )
    hub.add_argument(
        "--message-auth-sequence-floor-mode",
        choices=("off", "compat", "strict"),
        default="off",
        help="Durable per-key/sender sequence policy. 'off' persists nonces only; "
        "'compat' records a high-water mark without rejecting lower fresh nonces; "
        "'strict' rejects sequence values at or below the durable floor (clock-derived "
        "client sequences pass after a restart; a clock set back is refused). "
        "--secure and --team-secure turn 'off' into 'compat' when a durable ledger exists.",
    )
    hub.add_argument(
        "--acl-policy",
        default="",
        metavar="FILE",
        help="Deny-by-default ACL policy JSON to authorise mutating frames. "
        "Loaded but not enforced unless --require-acl is set.",
    )
    hub.add_argument(
        "--require-acl",
        action="store_true",
        help="Reject mutating frames the sender's identity is not allowed to send by "
        "--acl-policy. Off by default; read/query verbs and a missing policy still pass. "
        "Namespace authorisation is only as strong as the sender binding, so pair this "
        "with --token and --require-message-auth on an exposed hub.",
    )
    hub.add_argument(
        "--role-grants",
        default="",
        metavar="FILE",
        help="Deny-by-default role-grant store JSON (written by `synapse role`) naming "
        "which identities may claim which roles. Loaded but not enforced unless "
        "--require-role-claim is set.",
    )
    hub.add_argument(
        "--require-role-claim",
        action="store_true",
        help="Bind a heartbeat's declared role only when --role-grants authorises the "
        "identity for it; an unauthorised role is dropped instead of squatted. Off by "
        "default, so an open hub binds declared roles unchanged. The gate keys off the "
        "self-reported identity, so pair this with --token and --require-message-auth on "
        "an exposed hub.",
    )
    hub.add_argument(
        "--require-fencing-epoch",
        action="store_true",
        help="Refuse a task update, release, handoff or checkpoint that does not carry "
        "the lease epoch from its claim_granted frame, so a writer holding a superseded "
        "lease is always checked. Off by default; the shipped client sends the epoch of "
        "its own grants automatically.",
    )
    hub.add_argument(
        "--identity-trust",
        default="",
        metavar="FILE",
        help="Identity trust bundle JSON (Ed25519 public keys bound to audit subjects) "
        "used to verify a socket's signed registration. Separate key material from "
        "federation and signed-event trust. Enforced only with --require-identity-binding.",
    )
    hub.add_argument(
        "--require-identity-binding",
        action="store_true",
        help="Require a socket's first frame to carry a valid identity signature verified "
        "against --identity-trust before the name binds; an unproven socket is refused and "
        "closed. Off by default, so an open hub is unchanged. Requires --identity-trust.",
    )
    hub.add_argument(
        "--identity-enrollments",
        default="",
        metavar="FILE",
        help="Hub-owned, owner-only store of identity keys enrolled online with "
        "'synapse identity enroll', layered on --identity-trust (which is never rewritten "
        "and stays authoritative for its names). Enables the enrolment verb; requires "
        "--identity-trust and --db, and every change is audited in the journal. An "
        "operator also needs the identity-enroll ACL grant, the "
        "<project>/identity-enroller role grant and the name's namespace in "
        "--identity-enrollment-namespace. Off by default.",
    )
    hub.add_argument(
        "--identity-enrollment-namespace",
        action="append",
        default=[],
        metavar="PROJECT",
        help="Project namespace online enrolment may add names to (repeatable). None by "
        "default, so enabling --identity-enrollments alone enrols nothing.",
    )
    hub.add_argument(
        "--identity-enrollment-rate",
        type=int,
        default=DEFAULT_ENROLLMENT_RATE,
        metavar="N",
        help=f"Enrolment changes one operator may make per window "
        f"(default {DEFAULT_ENROLLMENT_RATE}).",
    )
    hub.add_argument(
        "--identity-enrollment-window",
        type=float,
        default=DEFAULT_ENROLLMENT_WINDOW_SECONDS,
        metavar="SECONDS",
        help=f"Window for --identity-enrollment-rate, in seconds "
        f"(default {DEFAULT_ENROLLMENT_WINDOW_SECONDS:g}).",
    )
    hub.add_argument(
        "--capability-card-trust",
        default="",
        metavar="FILE",
        help="Separate Ed25519 trust bundle for advisory signed capability cards. "
        "Unsigned and failed cards remain visible with an explicit verification result.",
    )
    hub.add_argument(
        "--capability-card-history-db",
        default="",
        metavar="FILE",
        help="Optional owner-only SQLite database that preserves signed-card replay and "
        "downgrade history across hub restarts. Requires --capability-card-trust; it does "
        "not enable admission enforcement.",
    )
    hub.add_argument(
        "--capability-card-clock-skew-seconds",
        type=float,
        default=DEFAULT_CAPABILITY_CARD_CLOCK_SKEW_SECONDS,
        metavar="SECONDS",
        help="Clock skew tolerated when checking signed-card validity windows.",
    )
    hub.add_argument(
        "--capability-card-history-capacity",
        type=int,
        default=DEFAULT_CAPABILITY_CARD_HISTORY_CAPACITY,
        metavar="N",
        help="Bounded agent/key histories retained for card replay and downgrade checks.",
    )
    hub.add_argument(
        "--capability-card-history-retention-seconds",
        type=float,
        default=DEFAULT_CAPABILITY_CARD_HISTORY_RETENTION_SECONDS,
        metavar="SECONDS",
        help="How long expired signed-card history remains for replay detection.",
    )
    hub.add_argument(
        "--private-directed-messages",
        action="store_true",
        help="Narrow live fan-out of a directed message to its recipients, their waiter "
        "sidecars, and any identity granted the observe verb. This flag does that "
        "narrowing only. It does not isolate tenants on one hub; separate hubs are "
        "required for tenant isolation (docs/invariant-conformance.md). The relay "
        "log and the journal still retain every message.",
    )
    hub.add_argument(
        "--bridge-exposed",
        action="store_true",
        help="Declare that an A2A and/or MCP bridge is knowingly reachable alongside "
        "this hub (separate process or co-located). Off by default. When set, flood "
        "auto-enable treats the hub as bridge-exposed even on loopback, "
        "because bridge traffic can flood the hub without a connect token. Operators "
        "running a2a-serve/mcp against this hub should pass this flag.",
    )
    hub.add_argument(
        "--expect-multi-seat",
        action="store_true",
        help="Declare that more than one agent seat is expected on this hub. Off by "
        "default. Flood auto-enable also infers multi-seat from team-secure/secure, "
        "identity-trust, role-grants, private-directed-messages, and role/identity "
        "require flags; use this when those are absent but multi-seat is intended.",
    )
