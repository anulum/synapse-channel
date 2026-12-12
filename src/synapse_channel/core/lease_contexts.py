# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — lease contexts
"""Static hub capabilities for claim holders, lease changes and release receipts."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from typing import Any, Protocol

    from synapse_channel.core.auth import TokenAuthenticator
    from synapse_channel.core.claim_holder_presence import ClaimHolderPresence
    from synapse_channel.core.durable_ingress import DurableIngressQuota
    from synapse_channel.core.event_row_recovery import CorruptEventRow
    from synapse_channel.core.handler_context import HandlerContext
    from synapse_channel.core.ledger import Blackboard
    from synapse_channel.core.multihub_serving import MultiHubServingPolicy
    from synapse_channel.core.namespace_ownership import NamespaceOwnership
    from synapse_channel.core.persistence import EventStore
    from synapse_channel.core.state import SynapseState

    class ClaimHolderContext(HandlerContext, Protocol):
        """Capabilities consumed by claim holder presence handlers and their callees."""

        @property
        def claim_holders(self) -> ClaimHolderPresence:
            """Return the claim holders used by this handler family."""
            ...

    class LeasingContext(ClaimHolderContext, Protocol):
        """Capabilities consumed by leasing handlers and their callees."""

        @property
        def agent_sockets(self) -> dict[str, Any]:
            """Return the agent sockets used by this handler family."""
            ...

        @property
        def blackboard(self) -> Blackboard:
            """Return the blackboard used by this handler family."""
            ...

        journal: EventStore | None
        clock: Callable[[], float]

        @property
        def require_fencing_epoch(self) -> bool:
            """Return the require fencing epoch used by this handler family."""
            ...

        state: SynapseState

        waits: dict[str, set[str]]

        def release_sidecar_is_narrowed(self, websocket: Any) -> bool:
            """Return whether a sidecar on this socket may release only its trigger."""
            ...

    class MultihubClaimContext(LeasingContext, Protocol):
        """Capabilities consumed by multihub claim handlers and their callees."""

        @property
        def journal_corrupt_rows(self) -> tuple[CorruptEventRow, ...]:
            """Return the journal corrupt rows used by this handler family."""
            ...

        @property
        def multihub_serving_policy(self) -> MultiHubServingPolicy | None:
            """Return the multihub serving policy used by this handler family."""
            ...

        @property
        def namespace_ownership(self) -> NamespaceOwnership | None:
            """Return the namespace ownership used by this handler family."""
            ...

        @property
        def observed_asserting_hubs(self) -> Callable[[str], Iterable[str]] | None:
            """Return the feed of hub ids observed asserting authority over a namespace."""
            ...

    class ReleaseReceiptBindingContext(HandlerContext, Protocol):
        """Capabilities consumed by release-receipt binding handlers."""

        @property
        def authenticator(self) -> TokenAuthenticator | None:
            """Return the hub authenticator, if configured."""
            ...

        @property
        def guard_evidence_quota(self) -> DurableIngressQuota:
            """Return the bounded evidence ingress quota shared by evidence verbs."""
            ...
