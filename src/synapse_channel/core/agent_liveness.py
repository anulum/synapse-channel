# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — recipient liveness: distinguish a reacting agent from a deaf one
"""Recipient liveness — tell a *reacting* agent apart from a *connected-but-deaf* one.

Presence is not liveness. A socket can stay in the roster — keepalive heartbeats
flowing, ``/who`` showing it online — while the agent behind it never reacts to a
directed message, because the terminal driving it is not being woken. The sender
sees a reachable recipient and waits on a reply that never comes.

:class:`RecipientLiveness` records the last moment an agent produced a *genuine
reaction* — any frame that is not a keepalive heartbeat — and its registration
moment as a grace seed, so a freshly connected agent is given a window to prove
itself before it is judged. An agent whose last reaction is older than that window
is *stale*: present, but not proven wake-capable. A hub pairs this with a second,
independent proof — a live ``-rx`` waiter sidecar — before it warns a sender, so an
armed-but-idle agent (which is genuinely reachable, just quiet) is not flagged.

The store is written only while stale-recipient liveness policy is enabled. It is
enabled by default so a zero-configuration sender sees a present-but-deaf recipient
and a stale socket cannot produce a positive delivery receipt. An operator can
explicitly disable the warning and delivery gate together for compatibility.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

DEFAULT_WARN_STALE_RECIPIENTS = True
"""Whether a bare hub reports and gates recipients that are not proven live."""

DEFAULT_RECIPIENT_LIVENESS_WINDOW = 90.0
"""Seconds an agent may go without a genuine reaction before it is judged stale.

Long enough that a just-connected agent, or one legitimately quiet between turns,
is not flagged the instant it registers; short enough that an agent deaf for
minutes is surfaced to the next sender rather than discovered by hand hours later.
"""

DEFAULT_WAITER_LIVENESS_WINDOW = 20.0
"""Seconds a waiter's ``-rx`` sidecar may go silent before it stops vouching for its agent.

An armed waiter's connection sends a keepalive every few seconds (its client's
heartbeat loop), so a live waiter refreshes the hub's last-seen for its ``-rx``
socket continuously. A window a few keepalives wide (≈ the hub's ping-reap) lets a
single missed keepalive slide without flapping, while a socket that has gone quiet —
a hung or exiting waiter process still holding the socket before the transport reaps
it — stops counting as a live waiter rather than falsely vouching for its agent.
"""

WAITER_SUFFIX = "-rx"
PANE_WAITER_SUFFIX = "-pane-rx"
"""Suffixes of the receive-only wake-listener sidecars.

A durable mailbox listener connects as ``<identity>-rx``; a provider pane bridge
connects as ``<identity>-pane-rx``. Either fresh socket is independent evidence that
``<identity>`` is armed to be woken, so a hub treats its presence as liveness even
when the identity itself has not reacted within the window. These constants live in
``core`` so routing, authorization, and feature-layer roster views share one contract.
"""


def format_reaction_age(seconds: float) -> str:
    """Render an elapsed-since-last-reaction duration coarsely (``~4m``, ``~2h``)."""
    if seconds < 60:
        return f"~{int(seconds)}s"
    if seconds < 3600:
        return f"~{int(seconds // 60)}m"
    return f"~{int(seconds // 3600)}h"


def deaf_mark(info: Mapping[str, Any]) -> str:
    """Return the hub's word for a present agent that is not proven live, else ``""``.

    ``info`` is one entry of the ``who`` snapshot's ``agent_liveness``. A proven-live
    agent (a live waiter, or a reaction within the window) has no mark. Otherwise the
    mark is ``deaf`` with how long the agent has been silent (``deaf ~4m``), or
    ``deaf — no reaction seen`` when the hub has seen none. ``synapse who`` and the
    dashboard print the same words.
    """
    if info.get("proven_live"):
        return ""
    age = info.get("last_reaction_age")
    if age is None:
        return "deaf — no reaction seen"
    return f"deaf {format_reaction_age(float(age))}"


def waiter_owner(name: str) -> str:
    """Return the logical owner of either receiver sidecar, else ``name`` unchanged.

    A release sidecar, and a waiter hanging off one, is not evidence that the
    seat is online. ``<seat>-release-rx`` therefore stays itself.
    """
    if name.endswith("-release"):
        return name
    if name.endswith(PANE_WAITER_SUFFIX) and len(name) > len(PANE_WAITER_SUFFIX):
        owner = name[: -len(PANE_WAITER_SUFFIX)]
    elif name.endswith(WAITER_SUFFIX) and len(name) > len(WAITER_SUFFIX):
        owner = name[: -len(WAITER_SUFFIX)]
    else:
        return name
    if owner.endswith("-release"):
        return name
    return owner


def waiter_sidecar_names(owner: str) -> tuple[str, str]:
    """Return the durable-mailbox and pane-bridge connection names for ``owner``."""
    return f"{owner}{WAITER_SUFFIX}", f"{owner}{PANE_WAITER_SUFFIX}"


class RecipientLiveness:
    """Track the last genuine reaction of each agent, to spot a present-but-deaf one.

    Parameters
    ----------
    window_seconds : float, default=DEFAULT_RECIPIENT_LIVENESS_WINDOW
        How long after its last reaction an agent stays judged live. Clamped to a
        non-negative value; a window of ``0`` makes every agent stale the instant
        after it reacts, which is only useful in tests.
    """

    def __init__(self, *, window_seconds: float = DEFAULT_RECIPIENT_LIVENESS_WINDOW) -> None:
        self._window = max(float(window_seconds), 0.0)
        self._last_reaction: dict[str, float] = {}

    @property
    def window_seconds(self) -> float:
        """The staleness window in seconds (non-negative)."""
        return self._window

    def touch(self, name: str, now: float) -> None:
        """Record that ``name`` produced a genuine reaction (or registered) at ``now``.

        Called both when an agent first registers — seeding the grace window so a
        fresh connection is not immediately judged deaf — and on every subsequent
        non-heartbeat frame, which is a genuine reaction that proves the agent acted.
        A keepalive heartbeat is deliberately never passed here: it proves the socket
        is open, not that the agent behind it is awake.
        """
        self._last_reaction[name] = now

    def forget(self, name: str) -> None:
        """Drop ``name``'s reaction record when its socket disconnects.

        Keeps the store bounded to currently connected identities; a stale entry for
        a departed name would never cause a false warning (only online recipients are
        ever checked) but is dropped for hygiene, the way the hub forgets an agent's
        capabilities and rate-limit bucket on the same disconnect.
        """
        self._last_reaction.pop(name, None)

    def last_reaction_at(self, name: str) -> float | None:
        """Return when ``name`` last reacted, or ``None`` if it has no record."""
        return self._last_reaction.get(name)

    def is_stale(self, name: str, now: float) -> bool:
        """Return whether ``name`` has not reacted within the window as of ``now``.

        An agent with no record at all is stale (unknown is not proven live). An
        agent whose last reaction is within the window is live; one older than the
        window is stale. A clock that appears to move backwards (``now`` before the
        recorded reaction) yields a non-positive age, which is never stale.
        """
        last = self._last_reaction.get(name)
        if last is None:
            return True
        return now - last > self._window
