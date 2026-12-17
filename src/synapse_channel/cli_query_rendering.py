# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — read-only CLI query output rendering
"""Stdout renderers for read-only hub query snapshots."""

from __future__ import annotations

import time
from typing import Any

from synapse_channel.cli_mailbox_pending import render_mailbox_pending
from synapse_channel.core.agent_liveness import deaf_mark
from synapse_channel.core.clock_skew import format_clock_skew
from synapse_channel.core.mailbox_pending import format_pending_line
from synapse_channel.core.wake_capability import WAKE_UNKNOWN, wake_capability_label
from synapse_channel.observed_peers import ObservedPeerSnapshot
from synapse_channel.terminal_text import shell_long_option, terminal_text
from synapse_channel.waiter_identity import (
    pane_waiter_name,
    presence_holders,
    split_roster,
    waiter_name,
    waiter_owner,
)


def _liveness_suffix(info: dict[str, Any]) -> str:
    """Return the deaf marker for one agent's liveness record, or empty if proven live.

    A proven-live agent — one with an armed ``-rx`` waiter or a recent reaction — gets
    no marker, so the roster stays quiet and only the "online but deaf" agents stand
    out. A stale agent is flagged with how long it has been silent, or that no reaction
    has ever been seen from it.
    """
    mark = deaf_mark(info)
    return f"  ({mark})" if mark else ""


def _wake_capability_suffix(name: str, capabilities: dict[str, str] | None) -> str:
    """Return the wake-capability marker for one roster entry."""
    if not capabilities:
        return ""
    capability = capabilities.get(name, WAKE_UNKNOWN)
    if capability == WAKE_UNKNOWN:
        return ""
    return f"  ({wake_capability_label(capability)})"


def _split_presence(
    agents: list[str], wake_capabilities: dict[str, str] | None
) -> tuple[list[str], list[str]]:
    """Split roster agents into agents and presence holders, each sorted as given."""
    holders = sorted(presence_holders(agents, wake_capabilities))
    return [agent_name for agent_name in agents if agent_name not in holders], holders


def _presence_count(holders: list[str]) -> str:
    """Return the roster headline's presence-holder count, empty when there are none."""
    return f" · {len(holders)} presence holders" if holders else ""


def _print_presence_holders(holders: list[str]) -> None:
    """Print the presence holders' own section: names only, never a deaf mark."""
    if holders:
        print(f"Presence holders ({len(holders)}):")
        for holder in holders:
            print(f"  {terminal_text(holder)}")


def _render_who(
    roster: list[str],
    *,
    project: str | None = None,
    liveness: dict[str, dict[str, Any]] | None = None,
    wake_capabilities: dict[str, str] | None = None,
    mailbox_pending: dict[str, int] | None = None,
    show_mailbox_pending: bool = False,
    show_all_mailbox_pending: bool = False,
    observed_peers: tuple[ObservedPeerSnapshot, ...] = (),
) -> None:
    """Render an online roster split into agents and waiter sidecars.

    Every name in the roster holds a live socket, but only the non-``-rx``
    identities are agents someone acts as — a wake-listener sidecar is presence
    plumbing. Counting the two apart keeps the headline honest: a workstation
    with 30 terminals must never read as 200 agents. The optional ``project``
    filter applies to both sections.

    When the hub reports per-agent liveness (only under ``--warn-stale-recipients``),
    an agent that is present but not proven wake-capable is marked ``(deaf …)`` so a
    connected-but-deaf terminal is told apart from a live one, and a trailing
    ``Unarmed`` line names the present agents that have no live ``-rx`` waiter — the
    ones an operator should re-arm before they go quiet. Without that data the roster
    renders exactly as before. Owners represented only by receiver sockets are listed
    separately as reachable seats, so ``0 agents`` cannot be mistaken for ``0 seats``.
    Presence holders (names that declared ``passive`` and are not waiters, such as a
    ``synapse-presence@`` unit) are neither agents nor deaf: they get their own
    section and count, and stay out of ``Unarmed``.
    """
    names = roster
    if project:
        prefix = f"{project}/"
        names = [name for name in names if name == project or name.startswith(prefix)]
    everyone, waiters = split_roster(names)
    agents, holders = _split_presence(everyone, wake_capabilities)
    reachable_seats = sorted({waiter_owner(waiter) for waiter in waiters} - set(agents))
    scope = f" in {terminal_text(project)}" if project else ""
    counts = f"{len(agents)} agents · {len(waiters)} waiters{_presence_count(holders)}"
    print(f"Online{scope} ({counts}):")
    if reachable_seats:
        print(
            f"Reachable seats via waiters ({len(reachable_seats)}): "
            + ", ".join(terminal_text(name) for name in reachable_seats)
        )
    marks = liveness or {}
    for agent_name in agents:
        capability = _wake_capability_suffix(agent_name, wake_capabilities)
        liveness_mark = _liveness_suffix(marks[agent_name]) if agent_name in marks else ""
        print(f"  {terminal_text(agent_name)}{capability}{liveness_mark}")
    if waiters:
        print(f"Waiters ({len(waiters)}):")
        for waiter in waiters:
            print(f"  {terminal_text(waiter)}{_wake_capability_suffix(waiter, wake_capabilities)}")
    _print_presence_holders(holders)
    unarmed = [
        agent_name
        for agent_name in agents
        if marks.get(agent_name, {}).get("has_live_waiter") is False
    ]
    if unarmed:
        print(
            "Unarmed (present, no live waiter): "
            + ", ".join(terminal_text(agent_name) for agent_name in unarmed)
        )
    if show_mailbox_pending:
        render_mailbox_pending(
            mailbox_pending,
            project=project,
            show_all=show_all_mailbox_pending,
        )
    _render_observed_peers(observed_peers, project=project)


def _render_who_me(
    roster: list[str],
    *,
    name: str,
    mailbox_pending: dict[str, int] | None = None,
    show_mailbox_pending: bool = False,
) -> None:
    """Render one identity's presence and wake-loop status from a roster snapshot.

    Parameters
    ----------
    roster : list[str]
        Online identities reported by the hub.
    name : str
        Identity being inspected. The query connection must use a different
        connection name so this report does not create the presence it describes.
    mailbox_pending : dict[str, int] | None, default=None
        Pending mailbox counts by identity; ``None`` when not fetched.
    show_mailbox_pending : bool, default=False
        Print the identity's pending mailbox line.
    """
    agents = set(roster)
    mailbox_waiter = waiter_name(name)
    pane_waiter = pane_waiter_name(name)
    live_waiter = next(
        (candidate for candidate in (mailbox_waiter, pane_waiter) if candidate in agents),
        None,
    )
    presence = "online" if name in agents else "missing"
    waiter_state = "online" if live_waiter is not None else "missing"
    displayed_waiter = live_waiter or mailbox_waiter
    print(f"Me: {terminal_text(name)}")
    print(f"  presence: {presence}")
    print(f"  waiter: {waiter_state} ({terminal_text(displayed_waiter)})")
    print("  note: presence is not a wake loop; the waiter is what wakes quiet terminals.")
    if show_mailbox_pending:
        if mailbox_pending is None:
            print("  mailbox pending: unavailable (hub has no durable projection)")
        else:
            print(f"  {terminal_text(format_pending_line(name, mailbox_pending.get(name, 0)))}")


def _render_state(
    snapshot: dict[str, Any],
    *,
    owner: str | None = None,
    observed_peers: tuple[ObservedPeerSnapshot, ...] = (),
) -> None:
    """Render live claims and checkpoints, optionally filtered to one owner namespace.

    A claim whose holder is disconnected is marked ``holder-offline=<seconds>``; the hub
    releases it once that reaches its lease window.
    """
    claims = list(snapshot.get("active_claims", []))
    if owner:
        prefix = f"{owner}/"
        claims = [
            claim
            for claim in claims
            if claim.get("owner") == owner or str(claim.get("owner", "")).startswith(prefix)
        ]
    print(f"Active claims ({len(claims)}):")
    for claim in claims:
        paths = ", ".join(terminal_text(path) for path in claim.get("paths", [])) or "-"
        checkpoint = terminal_text(claim.get("checkpoint") or "-")
        git = claim.get("git")
        git_suffix = (
            f" git={terminal_text(git['branch'])}->{terminal_text(git['base'])}" if git else ""
        )
        away = claim.get("holder_offline_seconds")
        offline_suffix = (
            f" holder-offline={away:.0f}s"
            if isinstance(away, (int, float)) and not isinstance(away, bool)
            else ""
        )
        print(
            f"  {terminal_text(claim.get('task_id'))} "
            f"[{terminal_text(claim.get('status'))}] "
            f"owner={terminal_text(claim.get('owner'))} paths={paths} "
            f"checkpoint={checkpoint}{git_suffix}{offline_suffix}"
        )
    _render_observed_claims(observed_peers, owner=owner)


def _render_observed_peers(
    peers: tuple[ObservedPeerSnapshot, ...], *, project: str | None = None
) -> None:
    """Render advisory peer rows for ``who``."""
    if not peers:
        return
    print(f"Observed peers ({len(peers)}; advisory, not local authority):")
    for peer in peers:
        if not peer.reachable:
            print(
                f"  observed@{terminal_text(peer.hub_id)} unreachable: "
                f"{terminal_text(peer.error or 'fetch failed')}"
            )
            continue
        agents = [
            agent
            for agent in peer.observed_agents
            if project is None or agent == project or agent.startswith(f"{project}/")
        ]
        lag = "unknown" if peer.lag is None else str(peer.lag)
        skew = (
            ""
            if peer.clock_skew_seconds is None
            else f" skew={format_clock_skew(peer.clock_skew_seconds)}"
        )
        agent_text = (
            ", ".join(terminal_text(agent) for agent in agents)
            if agents
            else "no observed claim owners"
        )
        print(
            f"  observed@{terminal_text(peer.hub_id)} online "
            f"cursor={peer.cursor} lag={lag}{skew}: {agent_text}"
        )


def _render_observed_claims(
    peers: tuple[ObservedPeerSnapshot, ...], *, owner: str | None = None
) -> None:
    """Render advisory observed claims after the local state view."""
    if not peers:
        return
    rows: list[str] = []
    for peer in peers:
        if not peer.reachable:
            rows.append(
                f"  observed@{terminal_text(peer.hub_id)} unreachable: "
                f"{terminal_text(peer.error or 'fetch failed')}"
            )
            continue
        for observed in peer.state.observed_claims.values():
            claim = dict(observed.claim)
            claim_owner = str(claim.get("owner", ""))
            if owner and claim_owner != owner and not claim_owner.startswith(f"{owner}/"):
                continue
            paths = ", ".join(terminal_text(path) for path in claim.get("paths", []) or []) or "-"
            rows.append(
                f"  {terminal_text(observed.task_id)} "
                f"[observed@{terminal_text(peer.hub_id)}] "
                f"owner={terminal_text(claim_owner or '-')} paths={paths}"
            )
    print(f"Observed claims ({len(rows)}; advisory, never local grants):")
    for row in rows:
        print(row)


def _render_dead_letters(snapshot: dict[str, Any]) -> None:
    """Render the hub's dead-letter ledger — directed chats that reached nobody.

    The ledger already rides in the state snapshot for the dashboard and the
    cockpit; this brings the same blackhole list to a terminal operator, worst
    first, with the exact one-line remedy the doctor's addressee check emits.
    An empty ledger is stated plainly, not left as silence a reader must guess.
    """
    entries = list(snapshot.get("dead_letters", []))
    if not entries:
        print("Dead letters: none — every recent directed message reached a live connection.")
        return
    print(f"Dead letters ({len(entries)}: directed messages the hub delivered to nobody live):")
    for entry in entries:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(entry.get("last_ts", 0.0))))
        print(
            f"  {terminal_text(entry.get('target'))}  count={entry.get('count')} "
            f"from={terminal_text(entry.get('last_sender'))}  last={when}"
        )
    print(
        f"  drain a name's backlog: syn inbox {shell_long_option('--as', entries[0].get('target'))}"
    )


def _render_approvals(snapshot: dict[str, Any]) -> None:
    """Render the relays awaiting a second operator — the two-person quorum's pending set.

    The two-person approval ledger is per-hub live state with no other query
    surface, so an enforced quorum was otherwise invisible to an operator. It
    rides in the same state snapshot the dashboard and cockpit read; this brings
    the pending set to a terminal, oldest first, naming each pending action and
    the first requester a second, different operator must join to reach quorum,
    with the exact remedy. An empty ledger is stated plainly, not left as silence.
    """
    entries = list(snapshot.get("pending_relay_approvals", []))
    if not entries:
        print("Pending approvals: none — no relay is awaiting a second operator.")
        return
    print(f"Pending approvals ({len(entries)}: relays awaiting a second, different operator):")
    for entry in entries:
        print(
            f"  {terminal_text(entry.get('action'))} on "
            f"{terminal_text(entry.get('namespace'))}/"
            f"{terminal_text(entry.get('task_id'))}  requested by "
            f"{terminal_text(entry.get('requester'))}  awaiting a different operator"
        )
    print(
        "  approve: a second, different operator re-issues the same "
        "`synapse federation relay` on the owning hub"
    )


def _print_board(board: dict[str, Any]) -> None:
    """Render a blackboard snapshot as readable lines on stdout."""
    tasks = board.get("tasks", [])
    ready = board.get("ready", [])
    progress = board.get("progress", [])
    print(f"Tasks ({len(tasks)}):")
    for task in tasks:
        deps = ", ".join(terminal_text(dep) for dep in task.get("depends_on", []))
        suffix = f"  (deps: {deps})" if deps else ""
        print(
            f"  [{terminal_text(task.get('status'))}] "
            f"{terminal_text(task.get('task_id'))} — "
            f"{terminal_text(task.get('title'))}{suffix}"
        )
    print(
        "Ready: " + (", ".join(terminal_text(task_id) for task_id in ready) if ready else "(none)")
    )
    if progress:
        print("Recent progress:")
        for note in progress[-10:]:
            task_id = note.get("task_id") or "-"
            print(
                f"  {terminal_text(note.get('author'))} "
                f"[{terminal_text(note.get('kind'))}] "
                f"{terminal_text(task_id)}: {terminal_text(note.get('text'))}"
            )


def _print_manifest(manifest: list[dict[str, Any]]) -> None:
    """Render a capability manifest as readable lines on stdout."""
    print(f"Agents ({len(manifest)}):")
    for card in manifest:
        classes = ", ".join(terminal_text(item) for item in card.get("task_classes", [])) or "none"
        model = terminal_text(card.get("model") or "-")
        description = terminal_text(card.get("description", ""))
        contracts = card.get("contracts")
        suffix = (
            f" (contracts: {len(contracts)})" if isinstance(contracts, list) and contracts else ""
        )
        verification = card.get("verification")
        result = (
            str(verification.get("result") or "missing_signature")
            if isinstance(verification, dict)
            else "missing_signature"
        )
        print(
            f"  {terminal_text(card.get('agent'))} [{classes}] model={model} "
            f"verify={terminal_text(result)}: "
            f"{description}{suffix}"
        )
