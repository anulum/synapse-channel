# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — identity contexts
"""Static access to identity pins, enrollments, entitlement adverts and approvals."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path
    from typing import Protocol

    from synapse_channel.core.acl import AclPolicy
    from synapse_channel.core.approval_load import ApprovalLoad
    from synapse_channel.core.handler_context import HandlerContext
    from synapse_channel.core.hub_liveness import HubLivenessView
    from synapse_channel.core.identity_enrollments import EnrollmentRateLimiter
    from synapse_channel.core.identity_pins import IdentityPinStore
    from synapse_channel.core.message_auth import EventSignatureKey, EventSignatureTrustBundle
    from synapse_channel.core.role_grants import RoleGrants

    class ApprovalLoadContext(HandlerContext, Protocol):
        """Capabilities the approval-load admission consumes."""

        @property
        def approval_load(self) -> ApprovalLoad | None:
            """Return the hub's approval-load state, or ``None`` with no policy declared."""
            ...

        @property
        def role_grants(self) -> RoleGrants | None:
            """Return the hub's role grants, which tell which roles an approver holds."""
            ...

    class EntitlementAdvertsContext(HandlerContext, Protocol):
        """Capabilities consumed by entitlement adverts handlers and their callees."""

        @property
        def acl_policy(self) -> AclPolicy | None:
            """Return the acl policy used by this handler family."""
            ...

        @property
        def identity_pins(self) -> IdentityPinStore:
            """Return the identity pins used by this handler family."""
            ...

        @property
        def require_identity_binding(self) -> bool:
            """Return the require identity binding used by this handler family."""
            ...

    class IdentityEnrollmentsContext(HandlerContext, Protocol):
        """Capabilities consumed by identity enrollments handlers and their callees."""

        @property
        def acl_policy(self) -> AclPolicy | None:
            """Return the acl policy used by this handler family."""
            ...

        @property
        def clock(self) -> Callable[[], float]:
            """Return the clock used by this handler family."""
            ...

        @property
        def enrolled_identity_keys(self) -> dict[str, EventSignatureKey]:
            """Return the enrolled identity keys used by this handler family."""
            ...

        @property
        def enrollment_rate(self) -> EnrollmentRateLimiter:
            """Return the enrollment rate used by this handler family."""
            ...

        @property
        def identity_enrollment_namespaces(self) -> frozenset[str]:
            """Return the identity enrollment namespaces used by this handler family."""
            ...

        @property
        def identity_enrollment_path(self) -> Path | None:
            """Return the identity enrollment path used by this handler family."""
            ...

        @property
        def identity_pins(self) -> IdentityPinStore:
            """Return the identity pins used by this handler family."""
            ...

        def replace_enrolled_identity_keys(self, enrolled: dict[str, EventSignatureKey]) -> None:
            """Make ``enrolled`` the hub's online-enrolled identity keys (handler surface).

            The single place where an enrolment, rotation or revocation takes effect
            in memory. Three things must agree afterwards: the enrolled keys, the
            effective trust bundle (the operator's static bundle merged with them),
            and the bundle the identity gate verifies later registrations against.
            The caller has already written the audit record and persisted the store.

            Parameters
            ----------
            enrolled : dict[str, EventSignatureKey]
                Every enrolled key by key id, revoked ones included.

            Raises
            ------
            ValueError
                When the hub has no static identity trust bundle to merge with.
            IdentityEnrollmentError
                When the merge is refused; nothing has changed in that case.
            """
            ...

        async def recheck_frame_signers(self) -> int:
            """Close every signing connection whose key is no longer trusted (handler surface).

            Returns
            -------
            int
                The number of connections closed.
            """
            ...

        @property
        def require_identity_binding(self) -> bool:
            """Return the require identity binding used by this handler family."""
            ...

        @property
        def role_grants(self) -> RoleGrants | None:
            """Return the role grants used by this handler family."""
            ...

        @property
        def static_identity_trust(self) -> EventSignatureTrustBundle | None:
            """Return the static identity trust used by this handler family."""
            ...

    class IdentityPinsContext(HandlerContext, Protocol):
        """Capabilities consumed by identity pins handlers and their callees."""

        @property
        def acl_policy(self) -> AclPolicy | None:
            """Return the acl policy used by this handler family."""
            ...

        @property
        def identity_pins(self) -> IdentityPinStore:
            """Return the identity pins used by this handler family."""
            ...

        @property
        def liveness(self) -> HubLivenessView:
            """Return the liveness used by this handler family."""
            ...

        @property
        def require_identity_binding(self) -> bool:
            """Return the require identity binding used by this handler family."""
            ...
