# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — post one progress note and wait for the hub's answer
"""Post one record of a command onto the shared ledger and say what the hub answered.

The hub refuses a note privately: an approval that its verdict gate does not pass,
a record of a seat without authority, a seat without the right to post. A command
that does not wait for the answer reports success for a decision that nobody
recorded, so ``synapse approval``, ``synapse verdict`` and ``synapse accounting
record`` all post through :func:`post_ledger_note`.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import sys
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from typing import Any

from websockets.exceptions import ConnectionClosed

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.connect_failures import closed_after_ready, describe_connect_failure, welcomed
from synapse_channel.core.outbound_send import DEFAULT_RECEIPT_TIMEOUT
from synapse_channel.core.protocol import MessageType
from synapse_channel.terminal_text import terminal_text
from synapse_channel.waiter_identity import waiter_owner


def add_answer_timeout(parser: argparse.ArgumentParser) -> None:
    """Add the option that bounds the wait for the hub's answer.

    Parameters
    ----------
    parser : argparse.ArgumentParser
        Parser of a command that posts one note.
    """
    parser.add_argument(
        "--answer-timeout",
        type=float,
        default=DEFAULT_RECEIPT_TIMEOUT,
        help="Seconds to await the hub's answer.",
    )


@dataclass(frozen=True)
class SentNote:
    """One note as the hub records it.

    Attributes
    ----------
    task_id : str
        Task or subject that the note belongs to, without outer white space.
    author : str
        Seat that posts the note.
    kind : str
        Kind of the note.
    text : str
        Body of the note.
    """

    task_id: str
    author: str
    kind: str
    text: str

    def confirmed_by(self, frame: Mapping[str, Any]) -> bool:
        """Return whether ``frame`` is the hub's broadcast of this very note.

        Parameters
        ----------
        frame : Mapping[str, Any]
            A frame from the hub.

        Returns
        -------
        bool
            Whether the hub recorded a note with this task, author, kind and body. The same
            words of another seat, or on another task, are another note.
        """
        note = frame.get("note") or {}
        same = all(note.get(name) == value for name, value in asdict(self).items())
        return frame.get("type") == MessageType.LEDGER_PROGRESS_POSTED and same


async def _answer_or_reason(
    answer: asyncio.Future[tuple[bool, str]],
    connection: asyncio.Task[None],
    timeout: float,
    look_up: str,
) -> tuple[bool, str]:
    """Return the hub's answer, or why none came; no answer is not a refusal."""
    ends: set[asyncio.Future[Any]] = {answer, connection}
    await asyncio.wait(ends, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
    if answer.done():
        return answer.result()
    missing = (
        "the connection ended without an answer from the hub"
        if connection.done()
        else f"no answer from the hub within {timeout:g} s"
    )
    return False, f"{missing}; it may have recorded the note, so read '{look_up}' before you repeat"


async def post_ledger_note(
    *,
    uri: str,
    name: str,
    task_id: str,
    kind: str,
    text: str,
    token: str | None,
    ready_timeout: float,
    answer_timeout: float,
    look_up: str,
) -> int:
    """Post one note and wait for the hub to append or refuse it.

    Only the hub's broadcast of this very note, after it was sent, counts as recorded:
    another seat may post the same words at the same moment.

    Parameters
    ----------
    uri : str
        Hub URI.
    name : str
        Acting seat; the suffix of a waiter is taken off.
    task_id : str
        Task or subject that the note belongs to.
    kind : str
        Kind of the note.
    text : str
        Body of the note.
    token : str | None
        Shared-secret token of a secured hub.
    ready_timeout : float
        Seconds to await the hub's welcome.
    answer_timeout : float
        Seconds to await its answer.
    look_up : str
        Command that shows the note, named when no answer came.

    Returns
    -------
    int
        ``0`` when the hub recorded the note, else ``1`` with the reason on stderr.
    """
    sender = waiter_owner(name)
    sent = SentNote(task_id.strip(), sender, kind, text)
    posted = asyncio.Event()
    answer: asyncio.Future[tuple[bool, str]] = asyncio.get_running_loop().create_future()

    async def collect(data: dict[str, Any]) -> None:
        if answer.done() or not posted.is_set():
            return
        if data.get("type") == MessageType.ERROR:
            answer.set_result((False, str(data.get("payload") or "refused")))
        elif sent.confirmed_by(data):
            answer.set_result((True, "recorded"))

    agent = SynapseAgent(sender, collect, uri=uri, verbose=False, token=token)
    connection = asyncio.create_task(agent.connect())
    try:
        if not await welcomed(agent, connection, timeout=ready_timeout) or await closed_after_ready(
            agent, timeout=ready_timeout
        ):
            why = describe_connect_failure(
                sender, uri, close_code=agent.last_close_code, close_reason=agent.last_close_reason
            )
            print(why, file=sys.stderr)
            return 1
        posted.set()
        with contextlib.suppress(ConnectionClosed, OSError):
            await agent.post_progress(task_id, text, kind=kind)
        recorded, detail = await _answer_or_reason(answer, connection, answer_timeout, look_up)
        print(terminal_text(detail), file=sys.stdout if recorded else sys.stderr)
        return 0 if recorded else 1
    finally:
        agent.running = False
        connection.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await connection
