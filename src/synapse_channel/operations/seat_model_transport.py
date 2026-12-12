# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — qualified transport for a seat model change
"""Describe and reserve a qualified adapter without installing a live default."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from typing import Literal, Protocol

from synapse_channel.operations.allowance_clock_transport import (
    read_seat_adapter,
    reserve_seat_adapter,
)
from synapse_channel.operations.seat_model_policy import BoundSeat, SeatModel

Lifecycle = Literal["pre-start", "between-turns"]
Readback = Literal["verified", "mismatch", "unverified"]
ApplyModel = Callable[[], Awaitable[Readback]]


@dataclass(frozen=True)
class SeatState:
    """Adapter-observed lifecycle, readiness and prior model for the bound seat."""

    lifecycle: Lifecycle
    idle: bool
    model: SeatModel | None = None


class SeatModelTransport(Protocol):
    """Keep the exact bound seat idle through one controlled model change."""

    @property
    def lifecycles(self) -> frozenset[Lifecycle]:
        """Return the lifecycles this transport is qualified to reserve."""

    def observe(self, binding: BoundSeat) -> SeatState | None:
        """Return the currently observed state without submitting a command."""

    def reserve(
        self, binding: BoundSeat, state: SeatState, target: SeatModel, /
    ) -> AbstractAsyncContextManager[ApplyModel]:
        """Offer one apply while holding the seat's exclusive turn reservation."""


async def _apply(
    process: asyncio.subprocess.Process, target: SeatModel, account_id: str
) -> Readback:
    """Apply one model choice and compare the adapter-observed model and account."""
    writer = process.stdin
    if writer is None:
        raise ValueError("the seat adapter input is unavailable")
    writer.write(json.dumps({"action": "apply", "to": target.to_payload()}).encode() + b"\n")
    await writer.drain()
    writer.close()
    response = await read_seat_adapter(process)
    if (
        not isinstance(response, dict)
        or response.keys() != {"status", "observed"}
        or response["status"] != "applied"
        or await process.wait() != 0
    ):
        raise ValueError("the seat adapter did not confirm its change")
    observed = response["observed"]
    if observed is None:
        return "unverified"
    if (
        not isinstance(observed, dict)
        or observed.keys() != {"provider", "model", "effort", "account_id"}
        or not all(isinstance(value, str) for value in observed.values())
    ):
        raise ValueError("the seat adapter returned an invalid read-back")
    expected = {**target.to_payload(), "account_id": account_id}
    return "verified" if observed == expected else "mismatch"


@dataclass(frozen=True, init=False)
class QualifiedSeatModelAdapter:
    """Reuse the allowance-clock reservation handshake with an admitted argv."""

    lifecycles: frozenset[Lifecycle]
    _observer: Callable[[BoundSeat], SeatState | None]
    argv: Callable[[BoundSeat, SeatState, SeatModel], Sequence[str]]

    def __init__(
        self,
        lifecycles: frozenset[Lifecycle],
        observe: Callable[[BoundSeat], SeatState | None],
        argv: Callable[[BoundSeat, SeatState, SeatModel], Sequence[str]],
    ) -> None:
        """Keep the constructor callback positional while supporting observe(binding=...)."""
        object.__setattr__(self, "lifecycles", lifecycles)
        object.__setattr__(self, "_observer", observe)
        object.__setattr__(self, "argv", argv)

    def observe(self, binding: BoundSeat) -> SeatState | None:
        """Read the current state through the supplied observer without reserving the seat."""
        return self._observer(binding)

    @asynccontextmanager
    async def reserve(
        self, binding: BoundSeat, state: SeatState, target: SeatModel, /
    ) -> AsyncIterator[ApplyModel]:
        """Confirm the exact host, seat, account, lifecycle and requested model."""
        expected = {
            "seat": binding.identity,
            "host": binding.host,
            "account_id": binding.account_id,
            "lifecycle": state.lifecycle,
            "to": target.to_payload(),
        }
        async with reserve_seat_adapter(self.argv(binding, state, target), expected) as process:

            async def apply() -> Readback:
                return await _apply(process, target, binding.account_id)

            yield apply
