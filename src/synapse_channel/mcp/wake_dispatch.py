# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — bounded owned webhook attempt lifecycle
"""Own one subprocess through startup, DNS, HTTP, cancellation and final reap."""

from __future__ import annotations

import asyncio
import sys
from dataclasses import dataclass
from typing import Literal, cast

from synapse_channel.core.finite_numbers import finite_number
from synapse_channel.core.process_launch import DEVNULL, PIPE, spawn_async
from synapse_channel.mcp.wake_http import MAX_WAKE_INPUT_BYTES, WakeEndpoint, WakeHttpRequest
from synapse_channel.mcp.wake_pointer import WakeAttempt, WakeLedgerError

WAKE_ATTEMPT_SECONDS = 8.0
"""Overall attempt bound, below the ledger's ten-second lease."""

_REACH_REQUEST_SECONDS = 30.0
"""Time allowed to reach the HTTP call. It is not the request deadline."""


@dataclass(frozen=True)
class WakeHttpResult:
    """Separate retry, permanent refusal and asynchronous HTTP acceptance.

    A 3xx is a permanent refusal. The receiver's address needs the operator;
    retrying the same URL repeats the same answer.
    """

    outcome: Literal["accepted", "retry", "rejected"]
    http_status: int


def _result(status: int) -> WakeHttpResult:
    """Classify bounded transport status without claiming a business outcome.

    ``accepted`` is a 2xx transport acceptance. ``retry`` is status 0, 408,
    425, 429 or any 5xx: the same URL may be tried again. ``rejected`` is
    permanent. A 3xx, including 301, 302 and 303 that the sender recorded
    after refusing to follow them, is rejected. Every other final status is
    rejected too.
    """
    if 200 <= status <= 299:
        return WakeHttpResult("accepted", status)
    if 300 <= status <= 399:
        return WakeHttpResult("rejected", status)
    if status == 0 or status in {408, 425, 429} or status >= 500:
        return WakeHttpResult("retry", status)
    return WakeHttpResult("rejected", status)


async def _owned_attempt(raw: bytes, timeout: float) -> int:
    """Keep the input pipe open and always kill/reap the exact spawned child."""
    process = await spawn_async(
        (sys.executable, "-m", "synapse_channel.mcp.wake_http"),
        stdin=PIPE,
        stdout=PIPE,
        stderr=DEVNULL,
        limit=256,
    )
    try:
        writer = cast(asyncio.StreamWriter, process.stdin)
        reader = cast(asyncio.StreamReader, process.stdout)
        writer.write(raw)
        await writer.drain()
        if await reader.readline() != b".\n":
            return 0
        status = int(await asyncio.wait_for(reader.readline(), timeout))
        await process.wait()
        return status if status == 0 or 100 <= status <= 599 else 0
    finally:
        cast(asyncio.StreamWriter, process.stdin).close()
        if process.returncode is None:
            process.kill()
        await process.wait()


async def deliver_pointer(
    endpoint: WakeEndpoint, attempt: WakeAttempt, *, timeout: float = WAKE_ATTEMPT_SECONDS
) -> WakeHttpResult:
    """Deliver immutable ledger bytes with a deadline covering DNS and HTTP.

    Parameters
    ----------
    endpoint : WakeEndpoint
        Fixed operator profile, never taken from an incoming HTTP tool call.
    attempt : WakeAttempt
        Already committed delivery and local attempt fence.
    timeout : float, default=WAKE_ATTEMPT_SECONDS
        Positive finite bound of at most eight seconds, measured from the
        moment the HTTP request opens, not from process startup.

    Returns
    -------
    WakeHttpResult
        Safe transport classification and status. Timeout or unavailable child
        is retryable. A 3xx, including a refused 301, 302 or 303, is rejected:
        the receiver's address needs the operator, and retrying the same URL
        repeats the same answer. Cancellation propagates after the owned child
        is reaped.

    Raises
    ------
    WakeLedgerError
        For invalid limits or malformed local pointer bytes, before spawning.
    """
    if finite_number(timeout) is None or not 0 < timeout <= 8:
        raise WakeLedgerError("invalid wake attempt deadline")
    try:
        request = WakeHttpRequest(
            endpoint=endpoint, delivery_id=attempt.delivery_id, body=attempt.body.decode("ascii")
        )
        raw = request.model_dump_json().encode() + b"\n"
        if len(raw) > MAX_WAKE_INPUT_BYTES:
            raise ValueError("wake attempt input exceeds bound")
    except (ValueError, UnicodeError):
        raise WakeLedgerError("invalid wake attempt input") from None
    try:
        # ``timeout`` starts when the child reports that the request is opening.
        status = await asyncio.wait_for(
            _owned_attempt(raw, timeout),
            timeout + _REACH_REQUEST_SECONDS,
        )
        return _result(status)
    except (TimeoutError, OSError, ValueError):
        return WakeHttpResult("retry", 0)
