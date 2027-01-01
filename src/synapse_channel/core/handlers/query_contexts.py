# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — query contexts
"""Static dependencies of channel, feed, inbox, memory and snapshot queries."""

from __future__ import annotations

from abc import abstractmethod
from typing import TYPE_CHECKING, Protocol

from synapse_channel.core.handler_context import HandlerContext
from synapse_channel.core.message_forward_origin import ForwardOriginContext

if TYPE_CHECKING:
    from typing import Any

    from synapse_channel.core.capability import CapabilityRegistry
    from synapse_channel.core.channels import ChannelRegistry
    from synapse_channel.core.claim_holder_presence import ClaimHolderPresence
    from synapse_channel.core.dead_letters import DeadLetterLedger
    from synapse_channel.core.event_row_recovery import CorruptEventRow
    from synapse_channel.core.feed import FeedLedger
    from synapse_channel.core.hub_ledger_guard import FindingQuota
    from synapse_channel.core.ledger import Blackboard
    from synapse_channel.core.mailbox_pending import MailboxPendingTracker
    from synapse_channel.core.operator_relay_approval import RelayApprovalLedger


class ChannelsContext(HandlerContext, Protocol):
    """Capabilities consumed by channels handlers and their callees."""

    @property
    @abstractmethod
    def channels(self) -> ChannelRegistry:
        """Return the channels used by this handler family."""

    @property
    @abstractmethod
    def max_history(self) -> int:
        """Return the max history used by this handler family."""


class FeedContext(HandlerContext, Protocol):
    """Capabilities consumed by the feed handlers."""

    feed_ledger: FeedLedger
    """What this hub served each consumer, and the acks its journal holds."""

    @property
    @abstractmethod
    def stable_delivery_hub_id(self) -> str | None:
        """Return the operator's configured hub id, or ``None`` for a per-process one."""

    @abstractmethod
    def roles_of(self, name: str) -> tuple[str, ...]:
        """Return the roles ``name`` currently answers to (empty tuple if none)."""


class InboxContext(HandlerContext, Protocol):
    """Capabilities consumed by inbox handlers and their callees."""

    @abstractmethod
    def roles_of(self, name: str) -> tuple[str, ...]:
        """Return the roles ``name`` currently answers to (empty tuple if none)."""


class MemoryContext(HandlerContext, Protocol):
    """Capabilities consumed by memory handlers and their callees."""

    @property
    @abstractmethod
    def finding_quota(self) -> FindingQuota:
        """Return the finding quota used by this handler family."""


class PendingContext(HandlerContext, Protocol):
    """Native state, board and transport capabilities needed by recovery reads."""

    @property
    @abstractmethod
    def blackboard(self) -> Blackboard:
        """Return the indexed native task projection."""

    @property
    @abstractmethod
    def journal_corrupt_rows(self) -> tuple[CorruptEventRow, ...]:
        """Return retained evidence that startup projection recovery is incomplete."""


class SnapshotsContext(ForwardOriginContext, InboxContext, FeedContext, Protocol):
    """Capabilities consumed by snapshots handlers and their callees."""

    @property
    @abstractmethod
    def lock_check_session(self) -> str | None:
        """Return the session accepting local lock checks, if enabled."""

    @abstractmethod
    def permits_lock_check(self, sender: str, data: dict[str, Any]) -> bool:
        """Check local authority and the renewal permissions for the original paths."""

    @property
    @abstractmethod
    def journal_corrupt_rows(self) -> tuple[CorruptEventRow, ...]:
        """Return startup journal corruption markers for complete recovery reads."""

    @property
    @abstractmethod
    def agent_roles(self) -> dict[str, tuple[str, ...]]:
        """Return the agent roles used by this handler family."""

    @property
    @abstractmethod
    def blackboard(self) -> Blackboard:
        """Return the blackboard used by this handler family."""

    @property
    @abstractmethod
    def board_task_cap(self) -> int | None:
        """Return the board task cap used by this handler family."""

    @property
    @abstractmethod
    def capabilities(self) -> CapabilityRegistry:
        """Return the capabilities used by this handler family."""

    @property
    @abstractmethod
    def claim_holders(self) -> ClaimHolderPresence:
        """Return the claim holders used by this handler family."""

    @property
    @abstractmethod
    def config_epoch(self) -> str:
        """Return the config epoch used by this handler family."""

    @property
    @abstractmethod
    def connected_clients(self) -> set[Any]:
        """Return the connected clients used by this handler family."""

    @property
    @abstractmethod
    def dead_letters(self) -> DeadLetterLedger:
        """Return the dead letters used by this handler family."""

    @property
    @abstractmethod
    def mailbox_pending(self) -> MailboxPendingTracker:
        """Return the mailbox pending used by this handler family."""

    @abstractmethod
    def online_agents(self) -> list[str]:
        """Return the sorted names of currently registered agents."""

    @property
    @abstractmethod
    def relay_approvals(self) -> RelayApprovalLedger:
        """Return the relay approvals used by this handler family."""

    @abstractmethod
    def roster_liveness(self) -> dict[str, dict[str, Any]]:
        """Per-agent liveness annotation for the ``/who`` roster (handler surface).

        Thin wrapper over
        :meth:`~synapse_channel.core.hub_liveness.HubLivenessView.roster_liveness`, kept
        because the who-snapshot handler and tests call ``hub.roster_liveness``.
        """

    @abstractmethod
    def wake_capability_of(self, name: str) -> str:
        """Return the declared receiver wake capability for ``name``."""
