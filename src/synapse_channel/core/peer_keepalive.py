# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a silent peer is gone, a hub that stood still is not its fault
"""Close a connection whose peer no longer answers, whatever the hub itself was doing.

The hub pings each connection and closes one that does not answer in time. A plain time
limit also runs while the whole hub stands still, for example because its disk does not
answer. When the hub goes on, the limit is over before it has read the answers that
arrived in the meantime, and it closes healthy clients.

The wait therefore counts steps, not seconds. A standstill of any length uses up one step,
and the answers are read in the others. While the hub runs, the steps last as long as the
time limit.

**Invariant:** the hub closes a silent connection only after it has looked for the answer
:data:`ANSWER_STEPS` times, and it handles nothing that arrives there afterwards.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any

from websockets.exceptions import ConnectionClosed
from websockets.frames import CloseCode

logger = logging.getLogger("synapse.hub")

ANSWER_STEPS = 15
"""How many times the hub looks for the answer to one ping."""


async def _is_answered(answer: asyncio.Future[Any], timeout: float) -> bool:
    """Look for the answer to a ping, in equal steps of ``timeout``."""
    for _step in range(ANSWER_STEPS):
        done, _ = await asyncio.wait({answer}, timeout=timeout / ANSWER_STEPS)
        if done:
            await answer
            return True
    return False


async def _watch(websocket: Any, interval: float, timeout: float) -> None:
    """Ping the peer until the connection ends; close it when an answer is missing."""
    with suppress(ConnectionClosed):
        while True:
            await asyncio.sleep(interval)
            if not await _is_answered(await websocket.ping(), timeout):
                logger.info("Closing a connection that left a ping unanswered for %g s.", timeout)
                # ``close`` would still hand over what the peer sends until it has answered.
                # A claim of a client that is given up must not be granted any more.
                async with websocket.send_context():
                    websocket.protocol.fail(CloseCode.INTERNAL_ERROR, "keepalive ping timeout")


@asynccontextmanager
async def watched_peer(websocket: Any, *, interval: float, timeout: float) -> AsyncIterator[None]:
    """Watch the peer of one connection for as long as the block runs.

    Parameters
    ----------
    websocket : Any
        The open connection.
    interval : float
        Seconds between the answer to one ping and the next ping.
    timeout : float
        Seconds in which a ping must be answered while the hub runs.

    Yields
    ------
    None
        The block that serves the connection.
    """
    watch = asyncio.create_task(_watch(websocket, interval, timeout))
    try:
        yield
    finally:
        watch.cancel()
        await asyncio.wait({watch})
        if not watch.cancelled():
            watch.result()
