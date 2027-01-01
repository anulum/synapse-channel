# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — long-running command lease supervision
"""Renew only the original live lease and stop the owned command on loss or uncertainty."""

from __future__ import annotations

import asyncio
import sys
import uuid
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack, suppress
from typing import Any, NamedTuple

from synapse_channel.cli_lock_release import LockRelease, display_hub_uri
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.lease_ownership import claim_continues
from synapse_channel.client.owner_registration import (
    LockCheck,
    advertises_lock_checks,
    close_owner,
    register_owner,
)
from synapse_channel.connect_failures import describe_connect_failure
from synapse_channel.core.numeric_coercion import safe_float
from synapse_channel.core.protocol import SENDER_HUB, MessageType

STOP_ALLOWANCE = 5.0


def claim_verdict_matches(
    data: dict[str, Any],
    *,
    hub_id: str,
    task_id: str,
    request_id: str,
) -> bool:
    """Bind an acquisition verdict to this hub, task and fresh request."""
    return bool(request_id) and (
        data.get("sender") == SENDER_HUB
        and data.get("hub_id") == hub_id
        and data.get("task_id") == task_id
        and data.get("claim_request_id") == request_id
    )


async def connect_lock_owner(
    agent: SynapseAgent,
    profile: LockRelease,
    welcome: dict[str, Any],
) -> tuple[asyncio.Task[None], str] | None:
    """Bind a fresh profile and negotiate this connection's supervision support."""
    welcome.clear()
    listener = await register_owner(agent, profile.ready_timeout)
    if listener is None:
        print(
            describe_connect_failure(
                profile.name,
                display_hub_uri(profile.uri),
                close_code=agent.last_close_code,
                close_reason=agent.last_close_reason,
            )
        )
        return None
    session = welcome.get("lock_renewal_session")
    if isinstance(session, str) and len(session) == 32:
        profile.lock_check_v1 = advertises_lock_checks(welcome, agent.hub_id, session)
        return listener, session
    await close_owner(agent, listener)
    print("lock: hub does not support fenced renewal; no command started", file=sys.stderr)
    return None


def lease_duration(data: dict[str, Any]) -> float | None:
    """Return a finite lease duration admitting the command's termination allowance."""
    value = data.get("lease_duration_seconds")
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    duration = safe_float(value, default=None, allow_bool=False)
    if duration is not None and duration > STOP_ALLOWANCE:
        return duration
    return None


def _renewal_reply(
    data: dict[str, Any],
    profile: LockRelease,
    hub_id: str,
    renewal_id: str,
) -> bool:
    """Match only an addressed refusal or this owner's exact renewal grant."""
    return (
        data.get("sender") == SENDER_HUB
        and data.get("hub_id") == hub_id
        and data.get("task_id") == profile.task_id
        and data.get("renewal_id") == renewal_id
        and (
            (data.get("type") == MessageType.CLAIM_GRANTED and data.get("owner") == profile.name)
            or (data.get("type") == MessageType.CLAIM_DENIED and data.get("target") == profile.name)
        )
    )


class RenewalVerdict(NamedTuple):
    """What one attempt to check or renew a lease has shown.

    Attributes
    ----------
    code : int
        Zero for a confirmed lease, one for a lost one, three for an unknown one.
    duration : float | None
        Renewed lease duration in seconds, ``None`` without a renewal.
    reason : str
        Why the lease is lost or unknown, in a few words; empty when renewed.
    connected : bool, default=True
        Whether the hub accepted the connection of this attempt. Without one no
        question or renewal was sent, so the last confirmed lease still stands.
    """

    code: int
    duration: float | None
    reason: str
    connected: bool = True


def _initial_epoch(profile: LockRelease) -> int | None:
    """Accept only the positive integer used by acquisition, including on public entry."""
    epoch = profile.initial_epoch
    return epoch if type(epoch) is int and epoch > 0 else None


async def _check_lock(
    profile: LockRelease, sockets: AsyncExitStack, *, hub_id: str, session: str
) -> RenewalVerdict:
    """Use the fresh binding request as this tick's only ownership check."""
    epoch = _initial_epoch(profile)
    if epoch is None:
        return RenewalVerdict(3, None, "missing initial ownership epoch")
    check = LockCheck(hub_id, session, profile.task_id, epoch, profile.renewal_paths)
    agent = profile.agent_factory(
        profile.name, profile.collect, uri=profile.uri, verbose=False, token=profile.token
    )
    listener = await register_owner(
        agent, min(profile.ready_timeout, profile.reply_timeout), check=check
    )
    sockets.push_async_callback(close_owner, agent, listener)
    if listener is None or check.held is None:
        return RenewalVerdict(
            3,
            None,
            "the hub did not confirm the lock in its original session",
            connected=check.state != "new",
        )
    if not check.held:
        return RenewalVerdict(1, None, "the hub refused the lock check")
    return RenewalVerdict(0, None, "")


async def renew_lock(profile: LockRelease, *, hub_id: str, session: str) -> RenewalVerdict:
    """Return a correlated renewal verdict without ever issuing a fresh acquisition.

    The same authenticated name is bound briefly, without takeover. A restarted
    hub has a different welcome session and is refused before mutation. A renewal
    that was sent and has no clear answer is never retried; the supervisor stops
    its command instead.

    Parameters
    ----------
    profile : LockRelease
        Original authenticated identity and pinned lease generation.
    hub_id : str
        Id of the hub that granted the lease; another hub is refused.
    session : str
        Renewal session the granting hub advertised in its welcome.

    Returns
    -------
    RenewalVerdict
        The exit code with the renewed duration or the reason, and whether the
        hub accepted the connection at all.
    """
    async with AsyncExitStack() as sockets:
        return await _renew_lock(profile, sockets, hub_id=hub_id, session=session)


async def _renew_lock(
    profile: LockRelease, sockets: AsyncExitStack, *, hub_id: str, session: str
) -> RenewalVerdict:
    """Register retirement with the caller before awaiting a renewal verdict."""
    epoch = _initial_epoch(profile)
    if epoch is None:
        return RenewalVerdict(3, None, "missing initial ownership epoch")
    welcome: dict[str, Any] = {}

    async def collect(data: dict[str, Any]) -> None:
        """Record the welcome and deliver only this exchange's correlated reply."""
        if data.get("type") == MessageType.WELCOME:
            welcome.update(data)
        await profile.collect(data)

    agent = profile.agent_factory(
        profile.name, collect, uri=profile.uri, verbose=False, token=profile.token
    )
    listener = await profile.register_owner(agent)
    if listener is None:
        return RenewalVerdict(
            3, None, "the hub did not accept the renewal connection", connected=False
        )
    sockets.push_async_callback(close_owner, agent, listener)
    if agent.hub_id != hub_id or welcome.get("lock_renewal_session") != session:
        return RenewalVerdict(3, None, "the hub restarted or is not the hub that granted the lease")
    if profile.lock_check_v1 and not advertises_lock_checks(welcome, hub_id, session):
        return RenewalVerdict(3, None, "the hub withdrew lock checks")
    renewal_id = uuid.uuid4().hex
    reply = await profile.exchange(
        lambda data: _renewal_reply(data, profile, hub_id, renewal_id),
        lambda: agent.send_message(
            MessageType.CLAIM,
            target="System",
            payload=profile.task_id,
            task_id=profile.task_id,
            renew_epoch=epoch,
            renewal_id=renewal_id,
            idem_key=renewal_id,
            paths=list(profile.renewal_paths),
        ),
    )
    if reply is None:
        return RenewalVerdict(3, None, "the hub sent no renewal answer")
    if reply.get("type") == MessageType.CLAIM_DENIED:
        return RenewalVerdict(1, None, "the hub refused the renewal")
    duration = lease_duration(reply)
    if not claim_continues(reply, profile.name, epoch) or duration is None:
        return RenewalVerdict(3, None, "the hub's renewal answer did not continue this lease")
    return RenewalVerdict(0, duration, "")


def _deadline_reason(reason: str, refused: int) -> str:
    """Add the number of refused connections since the last renewal to a stop reason."""
    return f"{reason}; connections the hub did not accept: {refused}" if refused else reason


def _next_tick(previous: float, duration: float) -> float:
    """Count registration, exchange and retirement inside the supervision interval."""
    return previous + min(5.0, duration / 3.0)


async def _wait_until(sockets: AsyncExitStack, wake: float) -> None:
    """Spend idle time closing the previous socket without shifting the next tick."""
    loop = asyncio.get_running_loop()
    with suppress(TimeoutError):
        async with asyncio.timeout(wake - loop.time()):
            await sockets.aclose()
    await asyncio.sleep(max(0.0, wake - loop.time()))


async def _observe_lease(
    profile: LockRelease,
    sockets: AsyncExitStack,
    *,
    hub_id: str,
    session: str,
    check: bool,
    remaining: float,
    refused: int = 0,
) -> RenewalVerdict:
    """Bound one question or fenced renewal by the last confirmed lease."""
    action = _check_lock if check else _renew_lock
    try:
        return await asyncio.wait_for(
            action(profile, sockets, hub_id=hub_id, session=session), remaining
        )
    except TimeoutError:
        reason = _deadline_reason("no renewal answer before the lease deadline", refused)
        return RenewalVerdict(3, None, reason)
    except OSError as exc:
        return RenewalVerdict(3, None, f"the renewal connection failed ({type(exc).__name__})")


async def _keep_lease(
    profile: LockRelease,
    sockets: AsyncExitStack,
    *,
    hub_id: str,
    session: str,
    duration: float,
    acquired_at: float,
    previous: float,
) -> tuple[int, str]:
    """Check the lease until it is lost or unknown, and return the exit code and reason.

    Only a confirmed extension moves the stop deadline. For long leases
    with negotiated checks, keep the five-second ticks even if an
    extension falls between them. Older hubs and terms up to sixty
    seconds keep the previous renewal cadence.

    A connection that the hub did not accept is tried again until the deadline of the
    last confirmed lease: nothing was sent, and a hub that keeps its journal gives the
    lock to nobody else before that lease ends. A restarted hub shows itself on the first
    connection it accepts. Every other uncertain outcome is final.
    """
    loop = asyncio.get_running_loop()
    allowance = duration
    deadline = acquired_at + allowance - STOP_ALLOWANCE
    refused = 0
    while True:
        next_tick = _next_tick(previous, allowance)
        due = acquired_at + allowance / 3.0
        checks = profile.lock_check_v1 and allowance > 60.0
        wake = min(next_tick, due) if checks and not refused else next_tick
        await _wait_until(sockets, min(wake, deadline))
        started = loop.time()
        remaining = deadline - started
        if remaining <= 0:
            return 3, _deadline_reason(
                "the renewal deadline passed before a renewal could start", refused
            )
        # For a 66-second lease the renewal at 22 must not push the check
        # at 25 out to 27. A refused connection also consumes its tick.
        if started >= next_tick:
            previous = started
        verdict = await _observe_lease(
            profile,
            sockets,
            hub_id=hub_id,
            session=session,
            check=checks and started < due,
            remaining=remaining,
            refused=refused,
        )
        if not verdict.connected:
            refused += 1
            continue
        if verdict.code:
            return verdict.code, verdict.reason
        refused = 0
        if verdict.duration is not None:
            acquired_at = started
            allowance = verdict.duration
            deadline = acquired_at + allowance - STOP_ALLOWANCE


async def supervise_locked_command(
    command: list[str],
    runner: Callable[[list[str]], Awaitable[int]],
    profile: LockRelease,
    *,
    hub_id: str,
    session: str,
    duration: float,
    acquired_at: float,
) -> int:
    """Join the child before cleanup, preserving child failures and reporting lease loss.

    Parameters
    ----------
    command : list[str]
        Owned executable and its arguments.
    runner : Callable[[list[str]], Awaitable[int]]
        Cancellation-safe subprocess runner that returns the exit status.
    profile : LockRelease
        Original authenticated identity and pinned lease generation.
    hub_id : str
        Id of the hub that granted the lease.
    session : str
        Renewal session the granting hub advertised.
    duration : float
        Confirmed lease duration, in seconds.
    acquired_at : float
        Conservative event-loop time at which the acquisition was requested.

    Returns
    -------
    int
        Normal child status, one for explicit ownership loss, three for uncertainty.
    """
    if _initial_epoch(profile) is None:
        print("lock: missing initial ownership epoch; no command started", file=sys.stderr)
        return 3
    loop = asyncio.get_running_loop()
    previous = acquired_at
    now = loop.time()
    deadline = acquired_at + duration - STOP_ALLOWANCE
    if _next_tick(acquired_at, duration) <= now < deadline:
        # A slow grant may still be valid. Ask once and retire this binding
        # before a child (including a Git hook) can use the same identity.
        async with AsyncExitStack() as pending:
            verdict = await _observe_lease(
                profile,
                pending,
                hub_id=hub_id,
                session=session,
                check=profile.lock_check_v1,
                remaining=deadline - now,
            )
        if verdict.code:
            print(f"lock: {verdict.reason}; no command started", file=sys.stderr)
            return verdict.code
        previous = now
        if verdict.duration is not None:
            acquired_at, duration = now, verdict.duration
            deadline = acquired_at + duration - STOP_ALLOWANCE
    if loop.time() >= deadline:
        print(
            "lock: acquired lease has insufficient remaining lifetime; no command started",
            file=sys.stderr,
        )
        return 3
    sockets = AsyncExitStack()
    child = asyncio.ensure_future(runner(command))
    watcher = asyncio.create_task(
        _keep_lease(
            profile,
            sockets,
            hub_id=hub_id,
            session=session,
            duration=duration,
            acquired_at=acquired_at,
            previous=previous,
        )
    )

    return await _join_owned(profile.task_id, child, watcher, sockets)


async def _join_owned(
    task_id: str,
    child: asyncio.Future[int],
    watcher: asyncio.Task[tuple[int, str]],
    sockets: AsyncExitStack,
) -> int:
    """Stop the child on a lease verdict and drain the last connection after it."""

    async def retire() -> None:
        """Let the watcher finish registering cleanup before draining the last socket."""
        await asyncio.gather(watcher, return_exceptions=True)
        await sockets.aclose()

    try:
        done, _ = await asyncio.wait((child, watcher), return_when=asyncio.FIRST_COMPLETED)
        if watcher in done:
            code, reason = watcher.result()
            print(
                f"lock: lease {'lost' if code == 1 else 'unknown'} for {task_id!r} "
                f"({reason}); stopping the owned command",
                file=sys.stderr,
            )
            return child.result() or code if child.done() else code
        return child.result()
    finally:
        child.cancel()
        watcher.cancel()
        # A verdict stops the process first. Never hold it open while the
        # peer acknowledges CLOSE. Join both lifetimes before release.
        cleanup = asyncio.gather(child, retire(), return_exceptions=True)
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                continue


async def finish_lock(
    agent: SynapseAgent,
    listener: asyncio.Task[None] | None,
    release: LockRelease | None,
    child_code: int | None,
) -> int:
    """Join socket and bounded release cleanup despite repeated caller cancellation."""
    cleanup_code = 0

    async def teardown() -> None:
        """Join the original socket before a fresh profile settles the retained intent."""
        nonlocal cleanup_code
        await close_owner(agent, listener)
        if release is not None:
            cleanup_code = await release.run()

    interrupted = False
    while True:
        cleanup = asyncio.create_task(teardown())
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                interrupted = True
        if cleanup.cancelled():
            interrupted = True
            continue
        cleanup.result()
        break
    if cleanup_code and release is not None:
        print(release.diagnostic(cleanup_code, child_code), file=sys.stderr)
    if interrupted:
        raise asyncio.CancelledError
    return cleanup_code
