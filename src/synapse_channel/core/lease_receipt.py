# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the answers that say a lease token has arrived
"""Learn whether the token of a new name lease reached the client.

The hub mints a lease in the step that binds a name, and sends the token afterwards. A
process that is killed before it has stored the token sends no close frame, and the hub
learns of its end only later. The name would then stay locked for the offline window
although nobody has the token, not even the next start of the same command.

The hub therefore pings the client after the token, twice in turn. The first answer says
that the token has arrived. A client answers the second ping only after it went on, so one
that stores the token in the step that reads it has stored it by then. When the
connection breaks off before that, the lease ends with it, and the name is as free as it
was before the claim. A client that did store the token loses nothing: its next claim gets
a new one.

**Invariant:** a new lease outlives its first connection only when the client answered
both pings, showed the token, or closed the connection itself.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from typing import Any, TypeAlias

from websockets.exceptions import ConnectionClosed
from websockets.frames import CloseCode

ANSWERS = 2
"""How many pings in turn a client answers before its token counts as stored."""

Receipts: TypeAlias = set[asyncio.Task[None]]
"""The questions that are still open. The event loop itself keeps no hold on a task."""


async def _ask(websocket: Any, confirm: Callable[[], None]) -> None:
    """Ping the client in turn; confirm the lease when it has answered each time."""
    with suppress(ConnectionClosed):
        for _answer in range(ANSWERS):
            await (await websocket.ping())
        confirm()


def ask_for_receipt(receipts: Receipts, websocket: Any, confirm: Callable[[], None]) -> None:
    """Start asking the client that was just sent its token, without waiting for it.

    Parameters
    ----------
    receipts : Receipts
        The open questions. This one leaves the set when it is over.
    websocket : Any
        The connection that the token was sent to.
    confirm : Callable[[], None]
        Called once the client has answered. It is not called when the connection ends
        before that.
    """
    question = asyncio.create_task(_ask(websocket, confirm))
    receipts.add(question)
    question.add_done_callback(receipts.discard)


def broke_off(websocket: Any) -> bool:
    """Return whether a connection ended without a close frame from its client."""
    return bool(getattr(websocket, "close_code", None) == CloseCode.ABNORMAL_CLOSURE)
