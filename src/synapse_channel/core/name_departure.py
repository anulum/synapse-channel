# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the wait for an ended connection to give up its name
"""Let a claim on a name wait until the ended connection that holds it has left.

A connection can end while the hub still works through its last frames: a
heartbeat waits for the journal, and the name stays bound until that is done.
A client that connects again in this time would meet its own old connection and
be told that somebody else holds the name. It waits here instead.

The name is not handed over earlier. The last frames of the old connection were
sent before the first one of the new, so they are handled first and none is lost.

Only an end that the hub itself has seen counts. A connection that is slow to answer
keeps its name, and so does one whose unread frames fill its queue: the hub stops
reading it and learns of its end later. A claim is refused then, as it was before.
"""

from __future__ import annotations

import asyncio
from typing import Any, TypeAlias

from websockets.protocol import State

DEPARTURE_STEP_SECONDS = 0.1
"""How long one step of the wait lasts at most."""
DEPARTURE_STEPS = 50
"""How many steps a claim waits before it is answered as if the holder were live.

Together about five seconds: less than the ten a client waits for its registration.
The wait counts steps, not seconds. When the whole hub stands still for half a minute,
that uses up one step, and the old connection still has the others to leave in.
"""


Departures: TypeAlias = dict[Any, "asyncio.Future[None]"]
"""The ended connections that claims wait for."""


def has_ended(websocket: Any) -> bool:
    """Return whether the transport says that a connection is closing or closed."""
    return getattr(websocket, "state", State.OPEN) in {State.CLOSING, State.CLOSED}


async def holder_left(
    departures: Departures,
    holder: Any,
    *,
    step: float = DEPARTURE_STEP_SECONDS,
    steps: int = DEPARTURE_STEPS,
) -> bool:
    """Wait until ``holder`` has given up its name.

    Parameters
    ----------
    departures : Departures
        The departures that claims wait for.
    holder : Any
        The ended connection that still holds the name.
    step : float, default=DEPARTURE_STEP_SECONDS
        Longest duration of one step, in seconds.
    steps : int, default=DEPARTURE_STEPS
        Number of steps the wait may take.

    Returns
    -------
    bool
        Whether the holder gave up its name in time.
    """
    departure = departures.get(holder)
    if departure is None:
        departure = departures[holder] = asyncio.get_running_loop().create_future()
    for _ in range(steps):
        if departure.done():
            break
        await asyncio.wait({departure}, timeout=step)
    return departure.done()


def settle_departure(departures: Departures, holder: Any) -> None:
    """Answer the claims that wait for ``holder``.

    Parameters
    ----------
    departures : Departures
        The departures that claims wait for.
    holder : Any
        The connection that no longer holds its name.
    """
    departure = departures.pop(holder, None)
    if departure is not None:
        departure.set_result(None)
