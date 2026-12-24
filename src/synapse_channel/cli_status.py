# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — one-line hub status for shell prompts and tmux status bars
"""A single glanceable line summarising the hub — built for prompts and status bars.

``synapse status`` answers the question a shell prompt or a tmux status bar asks
dozens of times a day: is the hub up, how many agents are live, and how contended
is it right now. It draws the live roster from the ``who`` snapshot (the authoritative
set of open connections, not the cumulative ``last_seen`` ledger) and the active
leases from the ``state`` snapshot, over a single connection, and prints one line.
The exit code doubles as the signal a prompt colours on: ``0`` reachable, ``1`` down.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from synapse_channel.cli_color import terminal_color_allowed
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.cli_query_transport import AgentFactory
from synapse_channel.client.agent import SynapseAgent, default_hub_uri
from synapse_channel.connect_failures import welcomed
from synapse_channel.core.clock_skew import format_clock_skew
from synapse_channel.core.mailbox_pending import format_pending_line, parse_pending_counts
from synapse_channel.core.protocol import MessageType
from synapse_channel.git.claim_check_config import read_claim_check_config
from synapse_channel.git.gitclaim import GitError, GitRunner, _default_git_runner
from synapse_channel.observed_peers import (
    ObservedPeerSnapshot,
    ObservedPeerSpec,
    fetch_observed_peers,
    network_observed_fetcher_factory,
    observed_claim_count,
    observed_max_abs_clock_skew,
    observed_max_lag,
    observed_peers_to_dict,
    parse_observed_peer,
    parse_observed_pin,
    resolve_observed_pins,
)
from synapse_channel.waiter_identity import split_roster


@dataclass(frozen=True)
class HubStatus:
    """The counts behind a status line: reachability plus live agents and leases.

    Attributes
    ----------
    reachable : bool
        Whether the welcome handshake completed within the readiness window.
    online : int, default=0
        Agents holding an open connection right now (excludes the status probe
        and ``-rx`` waiter sidecars — a wake listener is presence plumbing, not
        an agent, and counting sidecars let a 30-terminal workstation read as
        hundreds of agents).
    claims : int, default=0
        Active task leases on the hub.
    resources : int, default=0
        Live resource offers on the hub.
    waiters : int, default=0
        Wake-listener sidecars (``-rx``) holding open connections.
    roster_available : bool, default=True
        Whether ``online`` and ``waiters`` came from a valid roster reply.
    state_available : bool, default=True
        Whether ``claims`` and ``resources`` came from a valid state reply.
    mailbox_identity : str, default=""
        Identity whose pending mailbox was counted; empty when none.
    mailbox_pending : int, default=0
        Messages pending in that identity's mailbox.
    mailbox_pending_available : bool, default=False
        Whether the mailbox count could be read.
    observed_peers : tuple[ObservedPeerSnapshot, ...], default=()
        Status of each observed peer hub.
    """

    reachable: bool
    online: int = 0
    claims: int = 0
    resources: int = 0
    waiters: int = 0
    roster_available: bool = True
    state_available: bool = True
    mailbox_identity: str = ""
    mailbox_pending: int = 0
    mailbox_pending_available: bool = False
    observed_peers: tuple[ObservedPeerSnapshot, ...] = ()


def _count_word(count: int, singular: str) -> str:
    """Return ``"1 agent"`` or ``"3 agents"`` — singular for one, plural otherwise."""
    word = singular if count == 1 else f"{singular}s"
    return f"{count} {word}"


def render_status_line(status: HubStatus, *, plain: bool = False) -> str:
    """Build the one-line summary for ``status``.

    Agents and claims always appear — they are the two numbers a coordinating agent
    reads at a glance. Waiter sidecars and resources are appended only when at least
    one is live, so an unused feature never widens a status bar. ``plain`` drops
    every non-ASCII glyph for prompts and terminals that cannot render them.

    Parameters
    ----------
    status : HubStatus
        The counts to render.
    plain : bool, default=False
        When true, emit ASCII only (no ``●``/``○`` liveness glyph, no ``·`` divider).

    Returns
    -------
    str
        The status line, without a trailing newline.
    """
    if not status.reachable:
        return "synapse offline" if plain else "synapse ○ offline"
    segments: list[str] = []
    if status.roster_available:
        segments.append(_count_word(status.online, "agent"))
        if status.waiters:
            segments.append(_count_word(status.waiters, "waiter"))
    else:
        segments.append("roster unavailable")
    if status.state_available:
        segments.append(_count_word(status.claims, "claim"))
        if status.resources:
            segments.append(_count_word(status.resources, "resource"))
    else:
        segments.append("state unavailable")
    if status.mailbox_identity:
        if status.mailbox_pending_available:
            segments.append(format_pending_line(status.mailbox_identity, status.mailbox_pending))
        else:
            segments.append(f"mailbox pending unavailable for {status.mailbox_identity}")
    if status.observed_peers:
        observed_claims = observed_claim_count(status.observed_peers)
        segments.append(_count_word(len(status.observed_peers), "observed peer"))
        if observed_claims:
            segments.append(_count_word(observed_claims, "observed claim"))
        max_lag = observed_max_lag(status.observed_peers)
        if max_lag is not None:
            segments.append(f"max lag {max_lag}")
        max_skew = observed_max_abs_clock_skew(status.observed_peers)
        if max_skew is not None:
            segments.append(f"max skew {format_clock_skew(max_skew)}")
    if plain:
        return "synapse online " + " ".join(segments)
    return "synapse ● " + " · ".join(segments)


async def query_status(
    *,
    uri: str,
    name: str = "USER",
    agent_factory: AgentFactory = SynapseAgent,
    token: str | None = None,
    ready_timeout: float = 5.0,
    attempts: int = 50,
    observed_peers: tuple[ObservedPeerSpec, ...] = (),
    observed_token: str | None = None,
    observed_timeout: float = 10.0,
    observed_pins: dict[str, str] | None = None,
    mailbox_identity: str | None = None,
) -> HubStatus:
    """Connect once, request the roster and the state, and return the status counts.

    A ``<name>-status`` probe connection asks both questions so the caller's own
    identity keeps its real presence unchanged, and the probe is filtered back out
    of the roster so it never counts itself. If the hub cannot be reached the
    returned status is simply unreachable — the command turns that into the offline
    line and a non-zero exit rather than a diagnostic dump.

    Parameters
    ----------
    uri : str
        Hub endpoint to connect to.
    name : str, default="USER"
        Display name of the caller; the probe connects as ``<name>-status``.
    agent_factory : AgentFactory, default=SynapseAgent
        Factory for the client agent; injectable for testing.
    token : str | None, default=None
        Shared-secret token for a secured hub.
    ready_timeout : float, default=5.0
        Seconds to await the welcome handshake before treating the hub as down.
    attempts : int, default=50
        Poll attempts (50 ms each) for both snapshots to arrive. Defaults to ``50``.
    observed_peers : tuple[ObservedPeerSpec, ...], default=()
        Peer hubs whose observed state is counted beside the local one.
    observed_token : str | None, default=None
        Token presented to the observed peers; ``None`` presents none.
    observed_timeout : float, default=10.0
        Seconds allowed for each observed peer's read.
    observed_pins : dict[str, str] | None, default=None
        Certificate pins of the observed peers, keyed by peer.
    mailbox_identity : str | None, default=None
        Identity whose pending count is selected from the roster reply. ``None``
        uses ``name``; an empty string suppresses mailbox reporting when no exact
        identity can be resolved safely.

    Returns
    -------
    HubStatus
        Reachable with counts, or ``HubStatus(reachable=False)`` when the hub is down.
    """
    probe = f"{name}-status"
    seen: dict[str, dict[str, Any]] = {}

    async def collect(data: dict[str, Any]) -> None:
        kind = data.get("type")
        if kind in (MessageType.WHO_SNAPSHOT, MessageType.STATE_SNAPSHOT):
            seen[str(kind)] = data

    agent = agent_factory(probe, collect, uri=uri, verbose=False, token=token)
    conn_task = asyncio.create_task(agent.connect())
    try:
        if not await welcomed(agent, conn_task, timeout=ready_timeout):
            return HubStatus(
                reachable=False,
                roster_available=False,
                state_available=False,
            )
        await agent.request_who()
        await agent.request_state()
        for _ in range(attempts):
            if MessageType.WHO_SNAPSHOT in seen and MessageType.STATE_SNAPSHOT in seen:
                break
            await asyncio.sleep(0.05)
        observed = await fetch_observed_peers(
            observed_peers,
            fetcher_factory=network_observed_fetcher_factory(
                local_id=f"{name}-observed",
                token=observed_token,
                timeout=observed_timeout,
                pins=observed_pins,
            ),
        )
        return _tally(
            seen,
            probe=probe,
            identity=name if mailbox_identity is None else mailbox_identity,
            observed_peers=observed,
        )
    finally:
        agent.running = False
        conn_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await conn_task


def _tally(
    seen: dict[str, dict[str, Any]],
    *,
    probe: str,
    identity: str = "",
    observed_peers: tuple[ObservedPeerSnapshot, ...] = (),
) -> HubStatus:
    """Fold the collected ``who`` and ``state`` replies into a reachable ``HubStatus``."""
    who = seen.get(MessageType.WHO_SNAPSHOT, {})
    roster = who.get("online_agents", [])
    roster_available = MessageType.WHO_SNAPSHOT in seen and isinstance(roster, list)
    names = (
        [str(agent) for agent in roster if str(agent) != probe] if isinstance(roster, list) else []
    )
    agents, waiters = split_roster(names)
    state = seen.get(MessageType.STATE_SNAPSHOT, {})
    snapshot = state.get("snapshot", {})
    active_claims = snapshot.get("active_claims") if isinstance(snapshot, dict) else None
    resource_rows = snapshot.get("resources") if isinstance(snapshot, dict) else None
    state_available = isinstance(active_claims, (list, dict)) and (
        resource_rows is None or isinstance(resource_rows, (list, dict))
    )
    claims = _len_of(active_claims) if state_available else 0
    resources = _len_of(resource_rows) if state_available else 0
    pending_counts = parse_pending_counts(who.get("mailbox_pending"))
    return HubStatus(
        reachable=True,
        online=len(agents),
        claims=claims,
        resources=resources,
        waiters=len(waiters),
        roster_available=roster_available,
        state_available=state_available,
        mailbox_identity=identity,
        mailbox_pending=pending_counts.get(identity, 0) if pending_counts is not None else 0,
        mailbox_pending_available=pending_counts is not None,
        observed_peers=observed_peers,
    )


def _len_of(value: object) -> int:
    """Return ``len(value)`` for a sized reply field, or ``0`` when it is absent."""
    return len(value) if isinstance(value, (list, dict)) else 0


def status_to_json(status: HubStatus) -> dict[str, object]:
    """Return the status counts as a stable JSON-compatible object."""
    payload: dict[str, object] = {
        "reachable": status.reachable,
        "online": status.online,
        "claims": status.claims,
        "resources": status.resources,
        "waiters": status.waiters,
        "roster_available": status.roster_available,
        "state_available": status.state_available,
        "observed_peers": observed_peers_to_dict(status.observed_peers),
        "observed_claims": observed_claim_count(status.observed_peers),
        "observed_max_lag": observed_max_lag(status.observed_peers),
        "observed_max_clock_skew_seconds": observed_max_abs_clock_skew(status.observed_peers),
    }
    if status.mailbox_identity:
        payload.update(
            {
                "mailbox_identity": status.mailbox_identity,
                "mailbox_pending": status.mailbox_pending,
                "mailbox_pending_available": status.mailbox_pending_available,
            }
        )
    return payload


class _StatusStream(Protocol):
    """The write, flush, and TTY checks a status watch actually uses."""

    def write(self, text: str, /) -> int:
        """Append one chunk and return how many characters were accepted."""
        ...

    def flush(self) -> None:
        """Push any buffered text to the consumer."""
        ...

    def isatty(self) -> bool:
        """Return whether the consumer rewrites a single line in place."""
        ...


def _watch_rewrites_in_place(stream: _StatusStream, *, as_json: bool) -> bool:
    """Return whether one refresh replaces the previous line.

    A colour-capable terminal rewrites in place. A pipe, a non-empty
    ``NO_COLOR``, and ``TERM=dumb`` each append a plain line instead.
    """
    return terminal_color_allowed(stream.isatty()) and not as_json


def _watch_frame(status: HubStatus, *, as_json: bool, in_place: bool, plain: bool) -> str:
    """Return one refresh as NDJSON, an in-place rewrite, or an appended line."""
    if as_json:
        return json.dumps(status_to_json(status), sort_keys=True) + "\n"
    line = render_status_line(status, plain=plain)
    if in_place:
        return "\r\x1b[2K" + line
    return line + "\n"


async def watch_status(
    *,
    uri: str,
    name: str = "USER",
    token: str | None = None,
    ready_timeout: float = 5.0,
    interval: float = 2.0,
    count: int = 0,
    as_json: bool = False,
    plain: bool = False,
    agent_factory: AgentFactory = SynapseAgent,
    out: _StatusStream | None = None,
    observed_peers: tuple[ObservedPeerSpec, ...] = (),
    observed_token: str | None = None,
    observed_timeout: float = 10.0,
    observed_pins: dict[str, str] | None = None,
    mailbox_identity: str | None = None,
) -> int:
    """Refresh the status every ``interval`` seconds — a watch-style dashboard.

    Each refresh opens its own probe connection (exactly one :func:`query_status`
    call), so a hub restart between refreshes shows up as an honest offline line
    rather than a stale connection error. On a colour-capable TTY the line
    rewrites in place; a pipe, a non-empty ``NO_COLOR``, or ``TERM=dumb``
    appends one line per refresh so a consumer can stream it, and ``--json``
    emits one JSON object per line (NDJSON) either way. ``count``
    bounds the refreshes (``0`` runs until interrupted). The exit code reports
    the LAST observed state: ``0`` reachable, ``1`` down.

    Parameters
    ----------
    uri : str
        Hub endpoint to connect to.
    name : str, default="USER"
        Display name of the caller.
    token : str | None, default=None
        Shared-secret token of a secured hub; ``None`` for an open hub.
    ready_timeout : float, default=5.0
        Seconds to wait for the hub to become ready.
    interval : float, default=2.0
        Seconds between refreshes.
    count : int, default=0
        Refreshes to run; ``0`` means until interrupted.
    as_json : bool, default=False
        Emit NDJSON instead of the human line.
    plain : bool, default=False
        ASCII-only rendering for the human line.
    agent_factory : AgentFactory, default=SynapseAgent
        Factory for the probe agent; injectable for testing.
    out : _StatusStream | None, default=None
        Where each refresh is written. It accepts text, flushes, and reports
        whether it is a TTY. Defaults to ``sys.stdout``.
    observed_peers : tuple[ObservedPeerSpec, ...], default=()
        Peer hubs whose observed state is counted beside the local one.
    observed_token : str | None, default=None
        Token presented to the observed peers; ``None`` presents none.
    observed_timeout : float, default=10.0
        Seconds allowed for each observed peer's read.
    observed_pins : dict[str, str] | None, default=None
        Certificate pins of the observed peers, keyed by peer.
    mailbox_identity : str | None, default=None
        Exact identity whose mailbox count is rendered; forwarded to each
        :func:`query_status` refresh.

    Returns
    -------
    int
        ``0`` when the last refresh saw a reachable hub, ``1`` otherwise.
    """
    stream = sys.stdout if out is None else out
    in_place = _watch_rewrites_in_place(stream, as_json=as_json)
    status = HubStatus(reachable=False)
    refreshes = 0
    try:
        while True:
            status = await query_status(
                uri=uri,
                name=name,
                agent_factory=agent_factory,
                token=token,
                ready_timeout=ready_timeout,
                observed_peers=observed_peers,
                observed_token=observed_token,
                observed_timeout=observed_timeout,
                observed_pins=observed_pins,
                mailbox_identity=mailbox_identity,
            )
            stream.write(_watch_frame(status, as_json=as_json, in_place=in_place, plain=plain))
            stream.flush()
            refreshes += 1
            if count and refreshes >= count:
                break
            await asyncio.sleep(interval)
    finally:
        if in_place:
            stream.write("\n")
            stream.flush()
    return 0 if status.reachable else 1


_PLACEHOLDER_IDENTITIES = frozenset({"ME", "USER", "YOUR_IDENTITY"})


def resolve_status_identity(
    explicit_name: str | None,
    *,
    environment: Mapping[str, str] | None = None,
    runner: GitRunner = _default_git_runner,
) -> str:
    """Resolve an exact mailbox identity without trusting stray shell state."""
    if explicit_name is not None:
        name = explicit_name.strip()
        if not name:
            raise ValueError("synapse status: --name must not be blank")
        return name

    try:
        configured = read_claim_check_config("synapse.identity", runner=runner).strip()
    except GitError:
        configured = ""
    if configured and not any(
        segment in _PLACEHOLDER_IDENTITIES for segment in configured.split("/")
    ):
        return configured

    env = os.environ if environment is None else environment
    project = env.get("SYN_PROJECT", "").strip()
    identity = env.get("SYN_IDENTITY", "").strip()
    if (
        project
        and identity
        and (identity == project or identity.startswith(project + "/"))
        and not any(segment in _PLACEHOLDER_IDENTITIES for segment in identity.split("/"))
    ):
        return identity
    return ""


def _cmd_status(args: argparse.Namespace) -> int:
    """Dispatch ``status``: print the line, exit ``0`` if reachable else ``1``.

    With ``--watch`` the line refreshes every ``--interval`` seconds until
    ``--count`` refreshes ran or the operator interrupts; Ctrl-C is the normal
    way to stop a watch, so it exits ``0`` rather than tracing.
    """
    try:
        mailbox_identity = resolve_status_identity(args.name)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    probe_name = mailbox_identity or "STATUS"
    observed_specs = tuple(getattr(args, "observed_peers", ()))
    try:
        observed_pins = resolve_observed_pins(getattr(args, "observed_pins", ()), observed_specs)
    except ValueError as exc:
        print(f"synapse status: {exc}", file=sys.stderr)
        return 2
    if args.watch:
        if args.interval <= 0:
            print("--interval must be positive", file=sys.stderr)
            return 2
        try:
            return asyncio.run(
                watch_status(
                    uri=args.uri,
                    name=probe_name,
                    token=args.token,
                    ready_timeout=args.ready_timeout,
                    interval=args.interval,
                    count=args.count,
                    as_json=args.json,
                    plain=args.plain,
                    observed_peers=observed_specs,
                    observed_token=getattr(args, "observed_token", None),
                    observed_timeout=float(getattr(args, "observed_timeout", 10.0)),
                    observed_pins=observed_pins,
                    mailbox_identity=mailbox_identity,
                )
            )
        except KeyboardInterrupt:
            return 0
    status = asyncio.run(
        query_status(
            uri=args.uri,
            name=probe_name,
            token=args.token,
            ready_timeout=args.ready_timeout,
            observed_peers=observed_specs,
            observed_token=getattr(args, "observed_token", None),
            observed_timeout=float(getattr(args, "observed_timeout", 10.0)),
            observed_pins=observed_pins,
            mailbox_identity=mailbox_identity,
        )
    )
    if args.json:
        print(json.dumps(status_to_json(status), sort_keys=True))
    else:
        print(render_status_line(status, plain=args.plain))
    return 0 if status.reachable else 1


def add_parsers(subparsers: _SubParsers) -> None:
    """Register the ``status`` subparser."""
    status = subparsers.add_parser(
        "status",
        help="Print a one-line hub summary for shell prompts and tmux status bars.",
    )
    status.add_argument("--uri", default=default_hub_uri())
    status.add_argument(
        "--name",
        default=None,
        help=(
            "Exact mailbox identity; defaults to worktree synapse.identity, then an "
            "agreeing SYN_PROJECT/SYN_IDENTITY pair."
        ),
    )
    status.add_argument(
        "--plain",
        action="store_true",
        help="Emit ASCII only (no liveness glyph or divider) for plain prompts.",
    )
    status.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    status.add_argument(
        "--ready-timeout", type=float, default=5.0, help="Seconds to await hub readiness."
    )
    status.add_argument(
        "--json",
        action="store_true",
        help="Emit the counts as JSON for monitoring scripts instead of the line.",
    )
    status.add_argument(
        "--watch",
        action="store_true",
        help="Refresh the line every --interval seconds until interrupted (Ctrl-C).",
    )
    status.add_argument(
        "--interval",
        type=float,
        default=2.0,
        help="Seconds between --watch refreshes.",
    )
    status.add_argument(
        "--count",
        type=int,
        default=0,
        help="Stop after this many --watch refreshes (0 = until interrupted).",
    )
    status.add_argument(
        "--observed-peer",
        action="append",
        default=[],
        type=parse_observed_peer,
        dest="observed_peers",
        metavar="HUB=URI",
        help=("Fetch a peer hub's multi-hub event log and append observed@HUB advisory counts."),
    )
    status.add_argument(
        "--observed-token",
        default=None,
        help="Shared-secret token used for every --observed-peer pull.",
    )
    status.add_argument(
        "--observed-pin",
        action="append",
        default=[],
        type=parse_observed_pin,
        dest="observed_pins",
        metavar="HUB=sha256:HEX",
        help=(
            "Accept the named observed peer's wss:// certificate only by this SHA-256 "
            "pin (repeatable). The hub must also be named by --observed-peer."
        ),
    )
    status.add_argument(
        "--observed-timeout",
        type=float,
        default=10.0,
        help="Seconds to wait for each observed peer pull.",
    )
    status.set_defaults(func=_cmd_status)
