# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — coordination contexts
"""Static hub capabilities for planning, resource allocation and policy decisions."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from typing import Protocol

    from synapse_channel.core.acl import AclPolicy
    from synapse_channel.core.approval_load import ApprovalLoad
    from synapse_channel.core.auth import TokenAuthenticator
    from synapse_channel.core.capability import CapabilityRegistry
    from synapse_channel.core.durable_ingress import DurableIngressQuota
    from synapse_channel.core.handler_context import HandlerContext
    from synapse_channel.core.ledger import Blackboard
    from synapse_channel.core.multihub_serving import MultiHubServingPolicy
    from synapse_channel.core.namespace_ownership import NamespaceOwnership
    from synapse_channel.core.operation_records import OperationLedger
    from synapse_channel.core.operator_relay_approval import RelayApprovalLedger
    from synapse_channel.core.role_grants import RoleGrants
    from synapse_channel.core.spend_ledger import SpendLedger
    from synapse_channel.core.verdict_hub import VerdictHubPolicy

    class GuardEvidenceContext(HandlerContext, Protocol):
        """Capabilities consumed by guard evidence handlers and their callees."""

        @property
        def authenticator(self) -> TokenAuthenticator | None:
            """Return the authenticator used by this handler family."""
            ...

        @property
        def guard_evidence_quota(self) -> DurableIngressQuota:
            """Return the guard evidence quota used by this handler family."""
            ...

    class GuardrailContext(HandlerContext, Protocol):
        """Read the hub ACL in addition to the shared journal and transport."""

        @property
        def acl_policy(self) -> AclPolicy | None:
            """Return the policy granting an identity permission to record."""
            ...

    class OfferingsContext(HandlerContext, Protocol):
        """Capabilities consumed by offerings handlers and their callees."""

        @property
        def capabilities(self) -> CapabilityRegistry:
            """Return the capabilities used by this handler family."""
            ...

    class OperatorRelayContext(HandlerContext, Protocol):
        """Capabilities consumed by operator relay handlers and their callees."""

        @property
        def multihub_serving_policy(self) -> MultiHubServingPolicy | None:
            """Return the multihub serving policy used by this handler family."""
            ...

        @property
        def namespace_ownership(self) -> NamespaceOwnership | None:
            """Return the namespace ownership used by this handler family."""
            ...

        @property
        def relay_approvals(self) -> RelayApprovalLedger:
            """Return the relay approvals used by this handler family."""
            ...

        @property
        def require_relay_reason(self) -> bool:
            """Return the require relay reason used by this handler family."""
            ...

        @property
        def require_two_person_relay(self) -> bool:
            """Return the require two person relay used by this handler family."""
            ...

        @property
        def observed_asserting_hubs(self) -> Callable[[str], Iterable[str]] | None:
            """Return the feed of hub ids observed asserting authority over a namespace."""
            ...

    class PlanningContext(HandlerContext, Protocol):
        """Capabilities consumed by planning handlers and their callees."""

        @property
        def verdict_policy(self) -> VerdictHubPolicy:
            """Return this hub's verdict and correction policy."""
            ...

        @property
        def operation_records(self) -> OperationLedger:
            """Return the declared operations, their attempts and the stops."""
            ...

        @property
        def role_grants(self) -> RoleGrants | None:
            """Return the hub's role grants, which tell a person from an automated role."""
            ...

        @property
        def blackboard(self) -> Blackboard:
            """Return the blackboard used by this handler family."""
            ...

        @property
        def ladder_enabled(self) -> bool:
            """Return whether ``--ladder`` refuses an automated approval at A1."""
            ...

        @property
        def approval_load(self) -> ApprovalLoad | None:
            """Return the hub's approval-load state, or ``None`` with no policy declared."""
            ...

    class SpendContext(HandlerContext, Protocol):
        """Capabilities consumed by spend handlers and their callees."""

        @property
        def multihub_serving_policy(self) -> MultiHubServingPolicy | None:
            """Return the multihub serving policy used by this handler family."""
            ...

        @property
        def spend_ledger(self) -> SpendLedger | None:
            """Return the spend ledger used by this handler family."""
            ...

    class VerdictAdmissionContext(HandlerContext, Protocol):
        """Capabilities the verdict admission helpers consume."""

        @property
        def verdict_policy(self) -> VerdictHubPolicy:
            """Return this hub's verdict and correction policy."""
            ...

        @property
        def operation_records(self) -> OperationLedger:
            """Return the declared operations, their attempts and the stops."""
            ...

        @property
        def role_grants(self) -> RoleGrants | None:
            """Return the hub's role grants, which tell a person from an automated role."""
            ...

        @property
        def ladder_enabled(self) -> bool:
            """Return whether ``--ladder`` refuses an automated approval at A1."""
            ...
