# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — connection state that short-lived clients read and stop
"""Name the connection state of the hub client that one-shot callers use.

:class:`~synapse_channel.client.agent.SynapseAgent` keeps this state in its transport and
serves it through settable properties. The protocols therefore declare properties too: a
plain attribute satisfies them, and a type checker accepts the client itself.
"""

from __future__ import annotations

from abc import abstractmethod
from typing import Protocol


class StoppableConnection(Protocol):
    """A client whose connection loop runs until it is told to stop."""

    @property
    @abstractmethod
    def running(self) -> bool:
        """Whether the connection loop should keep reading."""

    @running.setter
    @abstractmethod
    def running(self, value: bool) -> None:
        """Stop or re-arm the connection loop."""


class ObservableConnection(StoppableConnection, Protocol):
    """A stoppable client that also reports why its last connection ended."""

    @property
    @abstractmethod
    def last_close_code(self) -> int | None:
        """Close code of the last ended connection; ``None`` before any close."""

    @last_close_code.setter
    @abstractmethod
    def last_close_code(self, value: int | None) -> None:
        """Record the close code of an ended connection."""

    @property
    @abstractmethod
    def last_close_reason(self) -> str:
        """Close reason of the last ended connection."""

    @last_close_reason.setter
    @abstractmethod
    def last_close_reason(self, value: str) -> None:
        """Record the close reason of an ended connection."""
