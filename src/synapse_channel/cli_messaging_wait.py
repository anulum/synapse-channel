# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — messaging CLI wait command
"""One-shot wake wait command for the ``synapse`` CLI."""

from __future__ import annotations

import argparse
import asyncio
import random
import sys
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any

from synapse_channel.cli_messaging_types import AgentFactory, JitterFunction
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.connect_failures import (
    WAITER_WELCOME_SECONDS,
    closed_after_ready,
    describe_attempt_failure,
    describe_connect_failure,
    is_name_conflict_close,
    is_name_owned_close,
    is_superseded_close,
    is_takeover_refused_close,
    registration_requires_change,
    welcomed,
)
from synapse_channel.core.protocol import MessageType, is_directed, loads_document, wakes
from synapse_channel.core.wake_capability import WAKE_PANE_BRIDGE, WAKE_PASSIVE
from synapse_channel.machine_identity import machine_identity_agent_kwargs
from synapse_channel.mailbox_cursor import read_waiter_cursor, save_cursor
from synapse_channel.owner_lease import lease_agent_kwargs, lease_path
from synapse_channel.parent_binding import bind_to_parent, parent_alive
from synapse_channel.shell_integration import has_active_tmux_provider
from synapse_channel.terminal_text import terminal_chat_line
from synapse_channel.waiter_identity import (
    legacy_project_scoped_terminal_sidecar,
    waiter_name,
    waiter_owner,
)
from synapse_channel.wake_observations import observe_wake
from synapse_channel.wake_staleness import message_age_seconds, stale_marker

UNREADABLE_CURSOR_EXIT_CODE = 7
"""Exit when the mailbox cursor file exists and cannot be read as a sequence."""

WaitRunner = Callable[..., Coroutine[Any, Any, int]]
WaitAttempt = Callable[[], Coroutine[Any, Any, int]]
SleepRunner = Callable[[float], Coroutine[Any, Any, None]]
AsyncRunner = Callable[[Coroutine[Any, Any, int]], int]

WAIT_RECONNECT_DELAY_SECONDS = 1.0
"""Delay between re-arm attempts after an established unbounded wait drops."""

WAIT_NAME_LIVE_EXIT_CODE = 6
"""Exit code of a wait without takeover whose name a live connection holds.

Without takeover the hub refuses an online name (``4009``) instead of evicting
its holder. The wait reports that verdict and holds nothing, so a fence that
must never displace a live seat can tell "live" apart from "unreachable".
"""


def _load_dispatch_card(path: Path) -> dict[str, Any] | None:
    """Load and validate a JSON dispatch card for persistent registration.

    Returns advertise keyword arguments (``description``/``skills``/
    ``task_classes``/``model``/``dispatchable``) or ``None`` after printing the
    reason the file is unusable. A bad card must never take the waiter dark —
    the caller continues unregistered either way.
    """
    try:
        raw = loads_document(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(
            f"capability card {path}: unreadable or invalid JSON ({exc}); continuing unregistered."
        )
        return None
    if not isinstance(raw, dict):
        print(f"capability card {path}: top level must be a JSON object; continuing unregistered.")
        return None
    kwargs: dict[str, Any] = {}
    description = raw.get("description")
    if description is not None:
        if not isinstance(description, str):
            print(
                f"capability card {path}: 'description' must be a string; continuing unregistered."
            )
            return None
        kwargs["description"] = description
    for key in ("skills", "task_classes"):
        value = raw.get(key)
        if value is not None:
            if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
                print(
                    f"capability card {path}: '{key}' must be a list of strings; "
                    "continuing unregistered."
                )
                return None
            kwargs[key] = value
    model = raw.get("model")
    if model is not None:
        if not isinstance(model, str):
            print(f"capability card {path}: 'model' must be a string; continuing unregistered.")
            return None
        kwargs["model"] = model
    dispatchable = raw.get("dispatchable")
    if dispatchable is not None:
        if not isinstance(dispatchable, bool):
            print(
                f"capability card {path}: 'dispatchable' must be a boolean; "
                "continuing unregistered."
            )
            return None
        kwargs["dispatchable"] = dispatchable
    return kwargs


def _matches_waiter(
    data: dict[str, Any],
    *,
    name: str,
    for_name: str,
    directed_only: bool,
    roles: tuple[str, ...],
    wake_capability: str,
) -> bool:
    """Return whether one frame wakes this waiter.

    The SAME predicate gates the wake collection and the agent's mailbox
    cursor advance, so the two can never drift: a frame this waiter will
    not surface is never consumed from the mailbox either.

    A pane bridge is stricter than a passive waiter.  Its successful wake
    becomes text submitted to an interactive provider, so a priority or
    CEO broadcast must remain durable inbox traffic instead of consuming a
    provider turn in every open terminal.  Exact identity, role, and group
    targets still wake the pane immediately.
    """
    sender = str(data.get("sender", ""))
    target = str(data.get("target", "all"))
    pane_bridge_directed = (
        wake_capability == WAKE_PANE_BRIDGE
        and directed_only
        and is_directed(target, for_name, roles)
    )
    return (
        data.get("type") == MessageType.CHAT
        and sender != name
        and sender != for_name  # ignore our own sends (the agent sends as for_name)
        and (
            pane_bridge_directed
            if wake_capability == WAKE_PANE_BRIDGE and directed_only
            else wakes(
                target,
                for_name,
                directed_only=directed_only,
                sender=sender,
                priority=bool(data.get("priority")),
                roles=roles,
            )
        )
    )


BURST_QUIET_SECONDS = 0.05
"""Silence that ends a delivery burst: a frame arriving sooner joins the same wake."""

BURST_LIMIT_SECONDS = 0.5
"""Longest a wake waits for a burst to fall quiet before surfacing what it holds."""


async def _settle_burst(
    received: list[dict[str, Any]], connection: asyncio.Task[Any]
) -> list[dict[str, Any]]:
    """Let a delivery burst fall quiet, then snapshot it for one wake.

    A replay or relayed burst can straddle a poll tick. Surfacing at the first
    frame would then split the burst across wakes, and the persisted mailbox
    cursor, which covers the highest surfaced sequence, could run ahead of a
    lower frame of the same burst that the operator was not yet shown. The wake
    therefore waits for :data:`BURST_QUIET_SECONDS` without a new frame, never
    longer than :data:`BURST_LIMIT_SECONDS`, and stops at once if the
    connection ends.

    The cursor still relies on in-order delivery per connection, which the hub
    provides; frames that have not arrived when the snapshot is taken are not
    known here. The snapshot is taken before any later await, so a frame
    arriving during the broadcast jitter sleep joins the next wake.

    Parameters
    ----------
    received : list[dict[str, Any]]
        Frames collected so far, appended to by the connection callback.
    connection : asyncio.Task[Any]
        The waiter's connection task.

    Returns
    -------
    list[dict[str, Any]]
        The frames to surface in this wake, in arrival order.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + BURST_LIMIT_SECONDS
    collected = len(received)
    while loop.time() < deadline and not connection.done():
        await asyncio.sleep(BURST_QUIET_SECONDS)
        if len(received) == collected:
            break
        collected = len(received)
    return list(received)


async def _surface(
    messages: list[dict[str, Any]], *, wake_jitter: float, jitter_func: JitterFunction
) -> None:
    """Print every message of one wake, spread out when it reaches many waiters.

    A broadcast wakes many terminals at the same instant; the random delay keeps
    their agents from all re-invoking (and hitting the provider API) at once and
    being rate-limited. A message to one name has no herd, so it is printed now.

    Every collected frame is printed, in arrival order. A replay burst can deliver
    a whole backlog inside one poll window; printing only one frame while the
    persisted cursor moved past all of them would lose the rest. A replayed message
    that is old carries its age up front, so it never looks like a live wake.

    Parameters
    ----------
    messages : list[dict[str, Any]]
        The frames of the wake, never empty.
    wake_jitter : float
        Longest delay in seconds; ``0`` disables it.
    jitter_func : JitterFunction
        Picks the delay between two bounds.
    """
    target = str(messages[-1].get("target", "all")).strip()
    reaches_many = target in ("", "all") or "*" in target or "," in target
    if reaches_many and wake_jitter > 0:
        await asyncio.sleep(jitter_func(0.0, wake_jitter))
    for message in messages:
        marker = stale_marker(message_age_seconds(message))
        print(marker + terminal_chat_line(message.get("sender"), message.get("payload")))


REGISTERED_PREFIX = "synapse-wait: registered "
"""Start of the line a wait without takeover writes to standard error once its name is held."""


def registered_line(name: str) -> str:
    """Return the whole line that says ``name`` is held by a wait without takeover.

    A bridge that must not take its name over drops that guard only on this
    exact line for the name it expects: a refusal, a usage error or a message
    never prints it.
    """
    return f"{REGISTERED_PREFIX}{name}"


async def _ready_and_held(
    agent: SynapseAgent,
    connection: asyncio.Task[None],
    name: str,
    timeout: float,
    *,
    takeover: bool,
) -> bool:
    """Return whether the connection is ready and, without takeover, its name is held.

    Without a takeover the hub can refuse the name after its welcome, so the
    name counts as held only once the hub has answered a roster request
    (:func:`~synapse_channel.connect_failures.closed_after_ready`). Then the
    wait writes :func:`registered_line` to standard error, flushed, once.
    """
    if not await welcomed(agent, connection, timeout=timeout):
        return False
    if takeover:
        return True
    if await closed_after_ready(agent, timeout=timeout):
        return False
    print(registered_line(name), file=sys.stderr, flush=True)
    return True


def _handshake_refusal_code(agent: SynapseAgent, *, takeover: bool) -> int:
    """Return the wait exit code for a registration the hub refused.

    Parameters
    ----------
    agent : SynapseAgent
        The waiter's agent, whose last close code and reason name the refusal.
    takeover : bool
        Whether the connection asked to take its name over.

    Returns
    -------
    int
        ``4`` when the hub refused a takeover or an ownership lease refused the
        name (yield), ``5`` when the name or identity proof cannot register
        (stop), ``6`` when a wait without takeover met a live holder of its
        name, and ``1`` when no registration refusal was recognised.
    """
    code, reason = agent.last_close_code, agent.last_close_reason
    if is_takeover_refused_close(code, reason):
        # Another live connection holds this name and the hub is protecting
        # it; retrying the takeover would only feed the oscillation
        # quarantine. Yield the identity.
        return 4
    if is_name_owned_close(code, reason):
        # An ownership lease held by another identity refused this claim.
        # Without the lease token a retry can never succeed; yield instead of
        # hammering the refusal.
        return 4
    if not takeover and is_name_conflict_close(code, reason):
        # Asked for no takeover and a live connection holds the name: report
        # it as live, never as an unreachable hub.
        return WAIT_NAME_LIVE_EXIT_CODE
    if registration_requires_change(code, reason):
        return 5
    return 1


def _closed_connection_code(
    agent: SynapseAgent, *, name: str, uri: str, takeover: bool = True
) -> int:
    """Return the wait exit code for a connection that closed without a message.

    Parameters
    ----------
    agent : SynapseAgent
        The waiter's agent, whose last close code and reason name the cause.
    name : str
        Connection name, used in the printed explanation.
    uri : str
        Hub address, used in the printed explanation.
    takeover : bool, default=True
        Whether this connection asked to take its name over. A connection
        that did not ask reads a name conflict that lands after the welcome
        as the name being live.

    Returns
    -------
    int
        ``4`` when a newer waiter superseded this one or the hub refused a
        takeover or ownership claim (yield), ``5`` when the name cannot
        register as asked: a refused identity proof or binding, an invalid or
        reserved name, or a name conflict despite takeover (stop), ``6`` when a
        wait without takeover met a live holder of its name, and ``3`` for any
        other dropped connection (re-arm).
    """
    if is_superseded_close(agent.last_close_code, agent.last_close_reason):
        # A newer waiter took this name over. The newcomer is the
        # legitimate holder (it just proved it is alive); re-arming with
        # a takeover of our own would evict it and the two waiters would
        # steal the identity from each other indefinitely.
        print(f"[{name}] superseded by a newer waiter; yielding.")
        return 4
    # The hub can refuse registration after its welcome. Use the same
    # terminal verdict as a refusal that arrived before readiness.
    refusal_code = _handshake_refusal_code(agent, takeover=takeover)
    if refusal_code != 1:
        print(
            describe_connect_failure(
                name, uri, close_code=agent.last_close_code, close_reason=agent.last_close_reason
            )
        )
        return refusal_code
    # The connection dropped without a message. Exit so the caller re-arms,
    # rather than looping forever on a dead socket — a timeout=0 waiter that
    # silently stayed up after a hub restart is exactly how an agent goes dark.
    print(f"[{name}] connection to {uri} closed; re-arm the waiter.")
    return 3


def _resume_point(
    *,
    mailbox: bool,
    mailbox_cursor_path: Path | None,
    mailbox_since: int | None,
) -> tuple[int, bool, bool]:
    """Return the resume sequence, whether the file is missing, and a refusal.

    Parameters
    ----------
    mailbox : bool
        Whether this wait replays a mailbox.
    mailbox_cursor_path : Path | None
        Cursor file. ``None`` keeps the whole-window resume.
    mailbox_since : int | None
        Explicit sequence, when the caller passed one.

    Returns
    -------
    tuple[int, bool, bool]
        Sequence to declare, whether the hub should anchor a missing file, and
        whether the file is unreadable.
    """
    if not mailbox or mailbox_cursor_path is None:
        return 0, False, False
    if mailbox_since is not None:
        return max(0, mailbox_since), False, False
    state = read_waiter_cursor(mailbox_cursor_path)
    if state.unreadable:
        return 0, False, True
    if state.seq is None:
        return 0, True, False
    return state.seq, False, False


def _highest_seq(frames: list[dict[str, Any]], floor: int) -> int:
    """Return the higher of ``floor`` and the largest integer sequence in ``frames``.

    Parameters
    ----------
    frames : list[dict[str, Any]]
        Surfaced chat frames.
    floor : int
        Resume point that must not move backwards.

    Returns
    -------
    int
        The persisted sequence.
    """
    highest = floor
    for frame in frames:
        seq = frame.get("seq")
        if isinstance(seq, int) and not isinstance(seq, bool) and seq > highest:
            highest = seq
    return highest


def _pending_before(data: dict[str, Any]) -> int:
    """Return the anchor frame's earlier-mail count, or zero when it is unusable.

    Parameters
    ----------
    data : dict[str, Any]
        One hub frame.

    Returns
    -------
    int
        A non-negative count. A missing, boolean, or negative field is zero.
    """
    raw = data.get("mailbox_pending_before")
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return 0
    return raw


def _earlier_mail_clause(pending: int, name: str) -> str:
    """Return the clause that names mail addressed to this identity.

    Parameters
    ----------
    pending : int
        Messages addressed to ``name`` that are still pending before the anchor.
    name : str
        Identity the waiter is armed for.

    Returns
    -------
    str
        The count and how to replay it, or the statement that none is waiting.
    """
    if pending == 1:
        return f"1 earlier message addressed to {name}: syn-wait --since 0 replays them"
    if pending > 1:
        return f"{pending} earlier messages addressed to {name}: syn-wait --since 0 replays them"
    return f"no earlier mail addressed to {name}"


def _note_anchor(
    data: dict[str, Any],
    surfaced_seq: list[int],
    announced: list[bool],
    *,
    cursor_absent: bool,
    for_name: str,
) -> None:
    """Remember a first-arm anchor and say once what it left unread.

    Parameters
    ----------
    data : dict[str, Any]
        One hub frame.
    surfaced_seq : list[int]
        Mutable resume point. The anchor raises it and never lowers it.
    announced : list[bool]
        Mutable one-shot flag for the anchor line.
    cursor_absent : bool
        Whether this wait started without a cursor file.
    for_name : str
        Identity whose earlier mail the line names.
    """
    anchor = data.get("mailbox_anchor")
    if isinstance(anchor, bool) or not isinstance(anchor, int) or anchor < 0:
        return
    if anchor > surfaced_seq[0]:
        surfaced_seq[0] = anchor
    if cursor_absent and not announced[0]:
        announced[0] = True
        clause = _earlier_mail_clause(_pending_before(data), for_name)
        print(f"mailbox cursor starts at {anchor}; {clause}")


async def _wait(
    *,
    uri: str,
    name: str,
    for_name: str,
    timeout: float,
    directed_only: bool = False,
    roles: tuple[str, ...] = (),
    wake_jitter: float = 0.0,
    agent_factory: AgentFactory = SynapseAgent,
    jitter_func: JitterFunction = random.uniform,
    token: str | None = None,
    ready_timeout: float = WAITER_WELCOME_SECONDS,
    poll_interval: float = 0.1,
    mailbox: bool = False,
    mailbox_cursor_path: Path | None = None,
    mailbox_since: int | None = None,
    wake_capability: str = WAKE_PASSIVE,
    owner_lease_path: Path | None = None,
    identity_key_path: str | None = None,
    identity_key_id: str = "",
    capability_card_path: Path | None = None,
    capability_refresh_seconds: float = 21_600.0,
    parent_pid: int | None = None,
    takeover: bool = True,
) -> int:
    """Block until one message addressed to ``for_name`` arrives, print it, and exit.

    This is the wake primitive: an agent runs it as a background task and the
    moment a message lands the command exits, which re-invokes the agent. The
    connection holds presence while it waits.

    Parameters
    ----------
    uri : str
        Hub endpoint to connect to.
    name : str
        Identity to connect as. Keep it distinct from the sender name, so a
        waiter and a one-shot ``send`` for the same project never clash.
    for_name : str
        Whose messages to wake on; a chat matches when its target addresses
        ``for_name`` — one agent, a group glob (``quantum/*``), or a broadcast.
    timeout : float
        Seconds to wait; ``0`` waits indefinitely.
    directed_only : bool, default=False
        When ``True``, wake only on messages that name ``for_name`` (or a group it
        is in), not on broadcasts — broadcasts are left for a later ``syn-inbox``.
    roles : tuple[str, ...], default=()
        Full ``<project>/<role>`` names this waiter also answers to, so a message
        addressed to a role it holds wakes it as if addressed by name. Empty by
        default.
    wake_jitter : float, default=0.0
        Seconds of random delay added before exiting on a *broadcast* wake (a
        message to ``all`` or a glob/list that reaches many waiters). A broadcast
        wakes every terminal at once; without jitter their agents all re-invoke in
        the same instant and the provider rate-limits the burst. Jitter spreads the
        wakes over ``[0, wake_jitter]`` so each reacts but not simultaneously. A
        one-to-one directed message wakes immediately (no herd). ``0`` disables it.
    agent_factory : AgentFactory, default=SynapseAgent
        Factory for the client agent; injectable for testing.
    jitter_func : JitterFunction, default=random.uniform
        Function used to compute broadcast wake jitter.
    token : str | None, default=None
        Shared-secret token for a secured hub.
    ready_timeout : float, default=WAITER_WELCOME_SECONDS
        Seconds to wait for the hub's welcome while the connection attempt goes on.
    poll_interval : float, default=0.1
        Seconds to wait between wake checks.
    mailbox : bool, default=False
        When ``True``, the waiter runs in mailbox mode: it declares ``for_name`` as
        the identity to replay for, so a directed message that arrived while it was
        disconnected (a reconnect or re-arm gap) is replayed on connect and wakes it,
        instead of sitting unread until an unrelated wake. Off by default.
    mailbox_cursor_path : Path | None, default=None
        File holding the ``since_seq`` cursor to resume the mailbox from, read on
        entry and rewritten from the agent's advanced cursor on exit. Persisting it
        across re-arms is what stops each fresh waiter process from being replayed —
        and waking on — the whole retained backlog again. A missing file anchors at
        the hub tip. ``None`` disables persistence (the mailbox replays the whole
        window each connect).
    mailbox_since : int | None, default=None
        Explicit ``--since`` sequence. It overrides the file, including ``0`` for
        the retained window. ``None`` reads the file.
    wake_capability : str, default=WAKE_PASSIVE
        Receiver capability declared to the hub. A bare wait socket defaults to
        ``passive`` because receiving a frame does not prove an agent pane was woken.
    owner_lease_path : Path | None, default=None
        File holding this connection name's hub ownership-lease token (see
        :mod:`synapse_channel.owner_lease`). When set, the waiter opts into the
        hub's ownership lease: it presents the stored token so a re-arm re-takes
        its own name, and persists a freshly granted one, so a stranger cannot
        squat the waiter identity in a re-arm gap. ``None`` disables lease
        participation (classic first-come semantics).
    identity_key_path : str | None, default=None
        PEM file of the Ed25519 identity key signing the registration — for the
        production waiter, the auto-provisioned machine key
        (:mod:`synapse_channel.machine_identity`), so a first-use hub pins the
        waiter name to this machine. ``None`` registers unsigned.
    identity_key_id : str, default=""
        Key id carried in the registration signature envelope.
    capability_card_path : Path | None, default=None
        JSON dispatch card re-registered for ``for_name`` on every (re)connect
        (persistent advertise), so automated dispatch can discover this seat
        across reconnects and hub restarts. An unreadable or malformed card is
        reported and the wait continues unregistered — registration is
        best-effort and must never silence the waiter.
    capability_refresh_seconds : float, default=21_600.0
        Re-advertise the card at this interval while the wait blocks (default
        21,600 seconds = 6 hours), so a healthy long-lived waiter never lets
        its 24-hour registration lapse. ``0`` disables periodic refresh.
    parent_pid : int | None, default=None
        Process that started this wait (a pane bridge). The wait stops with it:
        on Linux the kernel sends ``SIGTERM`` when that process exits, and on
        every platform the wait ends with ``2`` within one poll interval once its
        parent changes. ``None`` (the default) binds to nothing.
    takeover : bool, default=True
        Whether the connection may take its name over from an earlier holder
        (the default, so a re-arm evicts its own ghost). ``False`` registers
        only a free name: a live holder is never displaced, and the wait ends
        with ``6`` instead.

    Returns
    -------
    int
        ``0`` when a message arrived, ``1`` when the hub was unreachable, ``2`` on
        timeout with nothing received, ``3`` when the connection dropped while
        waiting (so the caller knows to re-arm rather than treat it as a timeout),
        ``4`` when a newer connection took the name over or an ownership lease
        held by another identity refused the claim (the caller must *yield*),
        ``5`` when the identity pin or binding refused this key (the caller
        must stop and surface the governed recovery path, never re-arm), and
        ``6`` when a wait without takeover met a live holder of its name, and
        ``7`` when the cursor file is unreadable.
    """
    received: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    since_seq, cursor_absent, refused = _resume_point(
        mailbox=mailbox,
        mailbox_cursor_path=mailbox_cursor_path,
        mailbox_since=mailbox_since,
    )
    if refused:
        print(
            f"mailbox cursor is unreadable: {mailbox_cursor_path}; "
            "pass --since <seq> or replace the file"
        )
        return UNREADABLE_CURSOR_EXIT_CODE

    def matches(data: dict[str, Any]) -> bool:
        """Bind one target predicate for collection and mailbox advancement."""
        return _matches_waiter(
            data,
            name=name,
            for_name=for_name,
            directed_only=directed_only,
            roles=roles,
            wake_capability=wake_capability,
        )

    async def collect(data: dict[str, Any]) -> None:
        """Collect each durable mailbox event once within its connected hub."""
        _note_anchor(data, surfaced_seq, announced, cursor_absent=cursor_absent, for_name=for_name)
        if matches(data):
            seq = data.get("seq")
            if mailbox and isinstance(seq, int) and not isinstance(seq, bool) and seq > 0:
                event = (agent.hub_id, seq)
                if event in seen:
                    return
                seen.add(event)
            received.append(data)

    if not bind_to_parent(parent_pid):
        return 2  # the bridge exited before this wait started; never register for it
    # A re-arm takes over ``<name>-rx`` unless takeover is off. A missing file
    # does not send sequence 0, and an anchor never moves the resume point back.
    surfaced_seq = [since_seq]
    announced = [False]
    agent = agent_factory(
        name,
        collect,
        uri=uri,
        verbose=False,
        token=token,
        takeover=takeover,
        roles=roles,
        mailbox=mailbox,
        mailbox_since_seq=-1 if cursor_absent else since_seq,
        mailbox_for=for_name if mailbox else "",
        mailbox_advance=matches,
        wake_capability=wake_capability,
        identity_key_path=identity_key_path,
        identity_key_id=identity_key_id,
        **lease_agent_kwargs(owner_lease_path),
    )
    conn_task = asyncio.create_task(agent.connect(open_timeout=ready_timeout))
    try:
        if not await _ready_and_held(agent, conn_task, name, ready_timeout, takeover=takeover):
            print(describe_attempt_failure(name, uri, agent, ready_timeout=ready_timeout))
            return _handshake_refusal_code(agent, takeover=takeover)
        card_kwargs = (
            _load_dispatch_card(capability_card_path) if capability_card_path is not None else None
        )
        last_advertise = 0.0

        async def _refresh_registration() -> None:
            """Best-effort persistent (re)advertise; never darkens the waiter."""
            nonlocal last_advertise
            if card_kwargs is None:
                return
            try:
                await agent.advertise(agent=for_name, persist=True, **card_kwargs)
            except Exception as exc:  # a dark waiter is worse than a lost registration
                print(f"[{name}] capability card advertise failed ({exc}); continuing.")
            last_advertise = asyncio.get_event_loop().time()

        await _refresh_registration()
        loop = asyncio.get_event_loop()
        deadline = loop.time() + timeout
        while not received and (timeout <= 0 or loop.time() < deadline):
            if conn_task.done() or not parent_alive(parent_pid):
                break  # the socket closed, or the bridge that started this wait is gone
            if (
                capability_card_path is not None
                and capability_refresh_seconds > 0
                and loop.time() - last_advertise >= capability_refresh_seconds
            ):
                await _refresh_registration()
            await asyncio.sleep(poll_interval)
        if received:
            to_surface = await _settle_burst(received, conn_task)
            await _surface(to_surface, wake_jitter=wake_jitter, jitter_func=jitter_func)
            surfaced_seq[0] = _highest_seq(to_surface, surfaced_seq[0])
            observe_wake(
                to_surface,
                waiter=for_name,
                connection=name,
                capability=wake_capability,
                hub_id=agent.hub_id,
            )
            return 0
        if conn_task.done():
            return _closed_connection_code(agent, name=name, uri=uri, takeover=takeover)
        return 2
    finally:
        agent.running = False
        conn_task.cancel()
        await asyncio.gather(conn_task, return_exceptions=True)
        if mailbox and mailbox_cursor_path is not None:
            # Persist a resume point covering exactly what this waiter SURFACED,
            # never merely what its socket saw: a matching frame that arrived too
            # late to be printed stays before the cursor and is replayed to the
            # next arm instead of being silently consumed.
            save_cursor(mailbox_cursor_path, surfaced_seq[0])


async def _run_wait_with_reconnect(
    attempt: WaitAttempt,
    *,
    timeout: float,
    sleep_runner: SleepRunner = asyncio.sleep,
) -> int:
    """Keep an unbounded CLI wait alive after its established socket drops.

    An initial connection failure retains the one-shot failure contract. Once
    an established wait reports a dropped socket (code 3), temporary reconnect
    failures are retried until a wake or a terminal identity verdict arrives.
    Finite waits remain single-attempt operations so their deadline cannot be
    silently extended.
    """
    code = await attempt()
    if timeout > 0 or code != 3:
        return code
    while True:
        await sleep_runner(WAIT_RECONNECT_DELAY_SECONDS)
        code = await attempt()
        if code not in (1, 3):
            return code


def _wait_arguments(
    args: argparse.Namespace, *, connect_name: str, for_name: str, roles: tuple[str, ...]
) -> dict[str, Any]:
    """Return the keyword arguments of one wait attempt for the parsed ``args``.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed ``wait`` arguments.
    connect_name : str
        Connection name, already suffixed with ``-rx`` when it equals ``for_name``.
    for_name : str
        Identity whose messages wake this waiter.
    roles : tuple[str, ...]
        Extra ``<project>/<role>`` names the waiter answers to.

    Returns
    -------
    dict[str, Any]
        Arguments for the wait runner. ``parent_pid`` is present only when
        ``--exit-with-parent`` was given, and ``takeover`` only when
        ``--no-takeover`` was given, so runners that predate them keep working.
    """
    machine = machine_identity_agent_kwargs()
    card = getattr(args, "capability_card", None)
    arguments: dict[str, Any] = {
        "uri": args.uri,
        "name": connect_name,
        "for_name": for_name,
        "timeout": args.timeout,
        "directed_only": args.directed_only,
        "roles": roles,
        "wake_jitter": args.wake_jitter,
        "token": args.token,
        "ready_timeout": args.ready_timeout,
        "wake_capability": getattr(args, "wake_capability", WAKE_PASSIVE),
        "owner_lease_path": lease_path(connect_name),
        "identity_key_path": machine.get("identity_key_path"),
        "identity_key_id": str(machine.get("identity_key_id", "")),
        "capability_card_path": Path(card) if card else None,
        "capability_refresh_seconds": float(getattr(args, "capability_refresh_seconds", 21_600.0)),
    }
    parent_pid = getattr(args, "exit_with_parent", None)
    if parent_pid is not None:
        arguments["parent_pid"] = parent_pid
    if getattr(args, "no_takeover", False):
        arguments["takeover"] = False
    return arguments


def _cmd_wait(
    args: argparse.Namespace,
    *,
    wait_runner: WaitRunner = _wait,
    sleep_runner: SleepRunner = asyncio.sleep,
    async_runner: AsyncRunner = asyncio.run,
) -> int:
    """Dispatch the ``wait`` subcommand.

    The waiter connects only to *receive*, so its connection name must never be the
    bare identity it waits for — otherwise it holds that name and the agent's own
    sends (which use the same identity) are refused with a name conflict. When the
    two would coincide, the connection name is suffixed with ``-rx``.
    """
    for_name = args.for_name or args.name
    connect_name = args.name if args.name != for_name else waiter_name(args.name)
    roles = tuple(r.strip() for r in (getattr(args, "role", None) or ()) if r.strip())
    legacy_terminal = legacy_project_scoped_terminal_sidecar(connect_name, for_name)
    if legacy_terminal is not None:
        print(
            f"[{connect_name}] legacy broad project wait for {for_name} would wake "
            f"on every project message; re-run for exact identity {legacy_terminal} instead."
        )
        return 0
    provider_identities = (for_name, waiter_owner(connect_name))
    wake_capability = getattr(args, "wake_capability", WAKE_PASSIVE)

    # Provider-aware early yield for stable session identity inheritance.
    # When a tmux provider (worker-session + agent-tmux wait) is active for the
    # identity (or SYN_TMUX_PROVIDER=1 explicitly set for the session), that
    # provider owns the long-lived ``-pane-rx`` bridge. Plain passive waits add
    # no independent durability and are not needed (the provider injects the
    # wake prompt; the inner agent reads its inbox). Yield immediately. The
    # permanent mailbox arm follows its separate ``-rx`` path through cli_arm
    # and is deliberately allowed to coexist.
    #
    # Critical exception: the pane_bridge wait *is* that provider. worker-session
    # writes the provider pidfile for agent-tmux, then agent-tmux runs
    # ``synapse wait --wake-capability pane_bridge``. If this early-yield also
    # fired for pane_bridge, wait would return 0 immediately, agent-tmux would
    # treat that as a real wake, inject forever, and burn the agent pane.
    # Do not yield the bridge to itself.
    if wake_capability != WAKE_PANE_BRIDGE:
        # has_active_tmux_provider is identity-scoped: the SYN_TMUX_PROVIDER
        # session flag counts only for the session's own $SYN_IDENTITY, so an
        # explicitly named wait for a different seat is never suppressed here.
        live_provider_identity = next(
            (identity for identity in provider_identities if has_active_tmux_provider(identity)),
            None,
        )
        if live_provider_identity is not None:
            print(
                f"[{connect_name}] provider-backed session for {live_provider_identity}; "
                "agent-tmux wait is the canonical long-lived listener. "
                "Yielding plain passive to preserve identity inheritance for the session."
            )
            return 0

    wait_kwargs = _wait_arguments(args, connect_name=connect_name, for_name=for_name, roles=roles)

    def attempt() -> Coroutine[Any, Any, int]:
        return wait_runner(**wait_kwargs)

    return async_runner(
        _run_wait_with_reconnect(
            attempt,
            timeout=args.timeout,
            sleep_runner=sleep_runner,
        )
    )
