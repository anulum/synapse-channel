# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — qualified seat reservation for an allowance start
"""Use a qualified seat adapter's reservation to admit one fixed allowance request."""

from __future__ import annotations

import asyncio
import json
import os
import signal
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from typing import Protocol

from synapse_channel.core.allowance_clock import AllowanceClockRefused, AllowanceClockRequest
from synapse_channel.operations.runner import RunPlan

_LINE_LIMIT = 4096
ApplyClockRequest = Callable[[], Awaitable[None]]


class ClockTransport(Protocol):
    """Hold the bound seat idle from the readiness reply through one submit."""

    def __call__(
        self, run: RunPlan, request: AllowanceClockRequest, /
    ) -> AbstractAsyncContextManager[ApplyClockRequest]:
        """Admit only the exact account and seat with an exclusive turn reservation."""
        ...


async def read_seat_adapter(process: asyncio.subprocess.Process) -> object:
    """Decode one bounded response from the qualified seat adapter."""
    stream = process.stdout
    assert stream is not None
    try:
        return json.loads(await stream.readline())
    except (ValueError, RecursionError):
        raise AllowanceClockRefused("the seat adapter response was invalid") from None


async def _apply(process: asyncio.subprocess.Process, operation_id: str) -> None:
    writer = process.stdin
    assert writer is not None
    writer.write(b'{"action":"apply"}\n')
    await writer.drain()
    writer.close()
    if await read_seat_adapter(process) != {"status": "submitted", "operation_id": operation_id}:
        raise AllowanceClockRefused("the seat did not confirm a submission")
    if await process.wait() != 0:
        raise AllowanceClockRefused("the seat did not complete its confirmation")


async def _stop(process: asyncio.subprocess.Process) -> None:
    writer, stream = process.stdin, process.stdout
    assert writer is not None and stream is not None
    writer.close()
    if process.returncode is None:
        with suppress(ProcessLookupError):
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
    while await stream.read(_LINE_LIMIT):
        pass
    await process.wait()


@asynccontextmanager
async def reserve_seat_adapter(
    argv: Sequence[str], expected: Mapping[str, object]
) -> AsyncIterator[asyncio.subprocess.Process]:
    """Hold an adapter process whose readiness confirms the exact reservation."""
    process = await asyncio.create_subprocess_exec(
        *argv,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        limit=_LINE_LIMIT,
        start_new_session=os.name == "posix",
    )
    try:
        ready = await read_seat_adapter(process)
        if ready != {"status": "ready", **expected}:
            raise AllowanceClockRefused("the exact bound seat did not reserve an idle turn")
        yield process
    finally:
        with suppress(TimeoutError):
            async with asyncio.timeout(2):
                await _stop(process)


@asynccontextmanager
async def reserve_clock_seat(
    run: RunPlan, request: AllowanceClockRequest
) -> AsyncIterator[ApplyClockRequest]:
    """Hold a qualified seat adapter until the caller records and applies its attempt."""
    async with reserve_seat_adapter(run.argv, request.arguments()) as process:

        async def apply() -> None:
            await _apply(process, request.operation_id)

        yield apply
