# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — periodic release of claims whose holders stayed offline
"""Sweep abandoned claims on the same lifetime as the dark-seat monitor.

Interactive claim handlers keep calling :func:`release_abandoned_claims` with no
cap. This sibling releases at most 32 claims per tick, longest offline first, and
still selects the forwarding peer for a forwarded claim.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import TYPE_CHECKING

from synapse_channel.core.claim_holder_presence import (
    AbandonedRelease,
    liveness_subject,
    release_abandoned_claims,
)
from synapse_channel.core.dark_seat import (
    DEFAULT_DARK_SEAT_POLL_SECONDS,
    MIN_DARK_SEAT_POLL_SECONDS,
)

if TYPE_CHECKING:
    from synapse_channel.core.claim_holder_presence import ClaimHolderContext

SWEEP_MAX_RELEASES = 32
"""Most abandoned claims one tick of this sweep releases."""


class AbandonedClaimSweep:
    """Release abandoned claims while the hub server is up."""

    def __init__(
        self,
        hub: ClaimHolderContext,
        *,
        poll_seconds: float = DEFAULT_DARK_SEAT_POLL_SECONDS,
    ) -> None:
        self._hub = hub
        self._poll_seconds = max(float(poll_seconds), MIN_DARK_SEAT_POLL_SECONDS)

    async def check(self) -> list[AbandonedRelease]:
        """Release at most one capped batch and return what this tick released."""
        return await release_abandoned_claims(
            self._hub,
            max_releases=SWEEP_MAX_RELEASES,
            subject=liveness_subject,
        )

    async def run(self, stop: asyncio.Event) -> None:
        """Check until ``stop`` is set, sleeping interruptibly between ticks."""
        while not stop.is_set():
            await self.check()
            try:
                await asyncio.wait_for(stop.wait(), timeout=self._poll_seconds)
            except TimeoutError:
                continue

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        """Run the sweep for the lifetime of an enclosing hub server context."""
        stop = asyncio.Event()
        task = asyncio.create_task(self.run(stop), name="synapse-abandoned-claim-sweep")
        try:
            yield
        finally:
            stop.set()
            await task


@asynccontextmanager
async def combine_running(
    first: Callable[[], AbstractAsyncContextManager[None]],
    second: Callable[[], AbstractAsyncContextManager[None]],
) -> AsyncIterator[None]:
    """Enter two background services for one hub lifetime."""
    async with first(), second():
        yield
