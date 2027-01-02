# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — acquisition of the lease that a supervised command needs
"""Claim one lease for ``synapse lock``, and recover a grant whose answer was lost.

A hub may grant a claim and the answer may still not arrive in time. A new request
would then be refused because of the caller's own lease, so a claim without a verdict is
repeated as the same request: the hub answers it with its original verdict. A recovered
grant describes the past, and only a renewal of the same epoch proves that the lease
still exists. When no verdict arrives at all, the outcome is uncertain, and the caller
learns how to free the lease that the hub may hold.
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from dataclasses import dataclass
from typing import Any

from synapse_channel.cli_lock_release import LockRelease, display_hub_uri
from synapse_channel.cli_lock_supervision import (
    claim_verdict_matches,
    connect_lock_owner,
    lease_duration,
    renew_lock,
)
from synapse_channel.client.agent_lifecycle import LOCAL_SIZE_REFUSAL
from synapse_channel.client.owner_registration import close_owner
from synapse_channel.connect_failures import explain_silent_outcome
from synapse_channel.core.protocol import SENDER_HUB, MessageType
from synapse_channel.terminal_text import terminal_text


@dataclass(frozen=True)
class LockScope:
    """What a lock covers.

    Attributes
    ----------
    worktree : str
        Worktree namespace of the claim.
    paths : list[str]
        File-scope paths; empty for a pure named mutex.
    path_identity : dict[str, object] | None
        Canonical identity of a file scope inside Git, or ``None``.
    """

    worktree: str
    paths: list[str]
    path_identity: dict[str, object] | None


@dataclass(frozen=True)
class ClaimPacing:
    """How long and how often an acquisition tries.

    Attributes
    ----------
    wait_timeout : float
        Seconds to keep retrying while another owner holds the lease.
    retry_interval : float
        Seconds between two claims.
    attempts : int
        Verdict polls per claim.
    poll_interval : float
        Seconds between two verdict polls.
    """

    wait_timeout: float
    retry_interval: float
    attempts: int
    poll_interval: float


@dataclass(frozen=True)
class AcquiredLease:
    """A lease that is confirmed and ready to be supervised.

    Attributes
    ----------
    session : str
        Renewal session of the hub that granted or last renewed it.
    duration : float
        Confirmed lease duration, in seconds.
    acquired_at : float
        Event-loop time at which the confirming request was sent.
    """

    session: str
    duration: float
    acquired_at: float


class LockAcquisition:
    """The claims one command sends until it has a lease, a refusal or no time left.

    Parameters
    ----------
    profile : LockRelease
        Identity, hub and task of the lease; it retains the granted epoch.
    scope : LockScope
        What the lease covers.
    pacing : ClaimPacing
        Retry limits.
    """

    def __init__(self, profile: LockRelease, scope: LockScope, pacing: ClaimPacing) -> None:
        self.profile, self.scope, self.pacing = profile, scope, pacing
        self.agent = profile.agent_factory(
            profile.name, self.collect, uri=profile.uri, verbose=False, token=profile.token
        )
        self.listener: asyncio.Task[None] | None = None
        self.outcome: dict[str, Any] = {}
        self.welcome: dict[str, Any] = {}
        self.request_id = self.session = ""
        self.repeated = False
        self.claimed_at = 0.0
        self.deadline: float | None = None

    async def collect(self, data: dict[str, Any]) -> None:
        """Collect this owner's claim verdict or an addressed hub refusal.

        Parameters
        ----------
        data : dict[str, Any]
            One frame from the hub.
        """
        profile = self.profile
        if data.get("type") == MessageType.WELCOME:
            self.welcome.update(data)
        if (
            data.get("type") == MessageType.ERROR
            and data.get("sender") == SENDER_HUB
            and data.get("target") == profile.name
        ):
            self.outcome["error"] = str(data.get("payload") or "hub refused the request")
            return
        if not claim_verdict_matches(
            data,
            hub_id=self.agent.hub_id,
            task_id=profile.task_id,
            request_id=self.request_id,
        ):
            return
        if data.get("type") == MessageType.CLAIM_GRANTED and data.get("owner") == profile.name:
            self.outcome["granted"] = True
            self.outcome["duration"] = lease_duration(data)
            epoch = data.get("epoch")
            if type(epoch) is int and epoch > 0:
                profile.initial_epoch = epoch
                profile.expected_hub_id = str(data.get("hub_id"))
                profile.expected_session = str(self.welcome.get("lock_renewal_session"))
        elif data.get("type") == MessageType.CLAIM_DENIED:
            self.outcome["denied"] = str(data.get("payload") or "held by another agent")

    async def acquire(self) -> AcquiredLease | int:
        """Claim the lease, waiting for another owner within the time allowed.

        Returns
        -------
        AcquiredLease | int
            The confirmed lease, or the exit status of a reported failure: ``1`` for a
            refusal, ``3`` when the hub may hold a lease it never confirmed.
        """
        while True:
            if not await self.claim():
                return self.uncertain() if self.repeated else 1
            if self.outcome.get("granted") and not self.outcome.get("error"):
                return await self.confirm()
            code = self.failure()
            if code is not None:
                return code
            await close_owner(self.agent, self.listener)
            self.listener = None
            await asyncio.sleep(self.pacing.retry_interval)

    async def claim(self) -> bool:
        """Send one claim and wait for its verdict, repeating a request that got none.

        Returns
        -------
        bool
            ``False`` when the hub did not accept the connection, which is reported.

        Raises
        ------
        asyncio.CancelledError
            If cancelled during the claim. The remaining polls may still
            identify a grant for release.
        """
        self.repeated = bool(self.request_id) and not self.outcome
        if not self.repeated:
            self.request_id = uuid.uuid4().hex
        connected = await connect_lock_owner(self.agent, self.profile, self.welcome)
        if connected is None:
            return False
        self.listener, self.session = connected
        loop = asyncio.get_running_loop()
        if self.deadline is None:
            self.deadline = loop.time() + self.pacing.wait_timeout
        self.outcome.clear()
        self.claimed_at = loop.time()
        listener = self.listener
        remaining = iter(range(self.pacing.attempts))

        async def receive() -> None:
            for _ in remaining:
                if self.outcome or listener.done():
                    break
                await asyncio.sleep(self.pacing.poll_interval)

        try:
            await self.agent.claim(
                self.profile.task_id,
                worktree=self.scope.worktree,
                paths=self.scope.paths,
                path_identity=self.scope.path_identity,
                local_renewal=True,
                idem_key=self.request_id,
            )
            await receive()
        except asyncio.CancelledError:
            # The hub may already have granted this request. Spend only the
            # remaining polls on its reply so finish_lock can release that
            # exact epoch. Never send a second claim or start the command.
            await receive()
            if not self.outcome:
                self.uncertain()
            raise
        return True

    def failure(self) -> int | None:
        """Report a claim that ends the acquisition without a lease.

        Returns
        -------
        int | None
            The exit status, or ``None`` when another claim may follow. A claim without a
            verdict is always repeated once, even without time to wait.
        """
        if self.outcome.get("error"):
            print(self.refusal(str(self.outcome["error"])))
            return self.uncertain() if self.repeated else 1
        if not self.outcome and self.listener is not None and self.listener.done():
            print(self.explained("hub connection closed"))
            # A hub that closes for size never read the claim, the only frame in flight.
            oversized = (
                self.agent.last_close_code == 1009
                and self.agent.last_close_reason != LOCAL_SIZE_REFUSAL
            )
            return 1 if oversized else self.uncertain()
        now = asyncio.get_running_loop().time()
        if self.pacing.wait_timeout > 0 and self.deadline is not None and now < self.deadline:
            return None
        if self.outcome:
            print(self.explained(str(self.outcome["denied"])))
            return 1
        if self.repeated:
            print(self.refusal("timed out"))
            return self.uncertain()
        return None

    async def confirm(self) -> AcquiredLease | int:
        """Turn the hub's grant into a lease that a command may start under.

        Task claims survive disconnection. The listener's websocket is torn down first, so
        that the command's Git hooks can use this same authenticated identity without a
        concurrent-name conflict.

        Returns
        -------
        AcquiredLease | int
            The lease, or the exit status of a grant that is malformed or, for a recovered
            grant, no longer held.
        """
        await close_owner(self.agent, self.listener)
        duration = self.outcome.get("duration")
        if self.profile.initial_epoch is None or duration is None:
            print("lock: malformed lease grant; no command started", file=sys.stderr)
            return 3
        if self.repeated:
            self.claimed_at = asyncio.get_running_loop().time()
            verdict = await renew_lock(self.profile, hub_id=self.agent.hub_id, session=self.session)
            if verdict.code:
                print(
                    f"lock: the recovered lease for '{self.profile.task_id}' was not confirmed "
                    f"({verdict.reason}); no command started",
                    file=sys.stderr,
                )
                return verdict.code
            assert verdict.duration is not None
            duration = verdict.duration
        return AcquiredLease(self.session, duration, self.claimed_at)

    def refusal(self, reason: str) -> str:
        """Return the line that names the lock and why it was not acquired.

        Parameters
        ----------
        reason : str
            The hub's reason or the kind of failure.

        Returns
        -------
        str
            The line to print.
        """
        return f"Could not acquire lock '{self.profile.task_id}': {terminal_text(reason)}"

    def explained(self, reason: str) -> str:
        """Return the refusal line, or the hub's close code when that is the real cause.

        Parameters
        ----------
        reason : str
            What to report when the hub sent no close code.

        Returns
        -------
        str
            The line to print.
        """
        return explain_silent_outcome(
            self.profile.name,
            display_hub_uri(self.profile.uri),
            close_code=self.agent.last_close_code,
            close_reason=self.agent.last_close_reason,
            fallback=self.refusal(reason),
        )

    def uncertain(self) -> int:
        """Name the lease that a sent but unanswered claim may hold.

        Returns
        -------
        int
            The exit status of an uncertain outcome, ``3``.
        """
        print(self.profile.unanswered_claim(), file=sys.stderr)
        return 3
