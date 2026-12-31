# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — what a sender says it needs from the receiver of a message
"""Read what the sender of a message says it needs from the receiver.

``synapse send --expect-ack`` marks a request that needs a reply, and
``synapse send --notice`` a message that expects nothing. A message with neither
mark says nothing about it. The text of a message is never read for an answer: a
sentence that only tells something can still matter.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from enum import StrEnum
from typing import Any, Final

from synapse_channel.core.protocol import PRIORITY_SENDERS

ACK_FIELD: Final = "ack_requested"
"""Field of a chat message whose sender waits for a reply."""

NOTICE_FIELD: Final = "notice"
"""Field of a chat message whose sender expects nothing from the receiver."""

PRIORITY_FIELD: Final = "priority"
"""Field of a chat message that wakes waiters which skip routine broadcasts."""


class SenderExpects(StrEnum):
    """What a sender can say that it needs from the receiver of a message."""

    REPLY = "reply"
    NOTHING = "nothing"

    @property
    def field(self) -> str:
        """Return the field of the chat message that says so."""
        return ACK_FIELD if self is SenderExpects.REPLY else NOTICE_FIELD


class WakeMark(StrEnum):
    """What one message says about the attention it needs."""

    NOTICE = "notice"
    ASKS = "asks"
    PRIORITY = "priority"
    LEAD = "lead"
    CONTRADICTORY = "contradictory"
    MALFORMED = "malformed"
    UNMARKED = "unmarked"


def wake_mark(message: Mapping[str, Any]) -> WakeMark:
    """Return what the sender of ``message`` says it needs.

    Parameters
    ----------
    message : Mapping[str, Any]
        A chat frame as the hub delivers it.

    Returns
    -------
    WakeMark
        :attr:`WakeMark.NOTICE` only for a message that is marked as a notice and as
        nothing else, from a sender whose messages carry no authority of their own. A
        field that is no truth value is :attr:`WakeMark.MALFORMED`, never a notice.
    """
    marks = [message.get(name, False) for name in (NOTICE_FIELD, ACK_FIELD, PRIORITY_FIELD)]
    if not all(isinstance(mark, bool) for mark in marks):
        return WakeMark.MALFORMED
    notice, asks, priority = marks
    if notice and (asks or priority):
        return WakeMark.CONTRADICTORY
    if str(message.get("sender", "")).partition("/")[0] in PRIORITY_SENDERS:
        return WakeMark.LEAD
    if priority:
        return WakeMark.PRIORITY
    if asks:
        return WakeMark.ASKS
    return WakeMark.NOTICE if notice else WakeMark.UNMARKED


def only_notices(marks: Iterable[WakeMark]) -> bool:
    """Return whether a wake held notices and nothing else.

    Parameters
    ----------
    marks : Iterable[WakeMark]
        The marks of every message of one wake.

    Returns
    -------
    bool
        ``False`` for a wake without a message and as soon as one message is not a
        plain notice.
    """
    found = set(marks)
    return found == {WakeMark.NOTICE}
