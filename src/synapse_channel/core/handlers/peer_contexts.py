# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — peer contexts
"""Static capabilities used by attachment, federation and multihub handlers."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Protocol

    from synapse_channel.core.acl import AclPolicy
    from synapse_channel.core.attachment_serving import AttachmentServingPolicy
    from synapse_channel.core.attachment_store import AttachmentStore
    from synapse_channel.core.handler_context import HandlerContext
    from synapse_channel.core.multihub_serving import MultiHubServingPolicy
    from synapse_channel.core.role_grants import RoleGrants

    class AttachmentPeerContext(HandlerContext, Protocol):
        """Capabilities consumed by attachment peer handlers and their callees."""

        @property
        def attachment_serving_policy(self) -> AttachmentServingPolicy | None:
            """Return the attachment serving policy used by this handler family."""
            ...

        @property
        def attachment_store(self) -> AttachmentStore | None:
            """Return the attachment store used by this handler family."""
            ...

        @property
        def multihub_serving_policy(self) -> MultiHubServingPolicy | None:
            """Return the multihub serving policy used by this handler family."""
            ...

    class AttachmentsContext(HandlerContext, Protocol):
        """Capabilities consumed by attachments handlers and their callees."""

        @property
        def acl_policy(self) -> AclPolicy | None:
            """Return the acl policy used by this handler family."""
            ...

        @property
        def attachment_store(self) -> AttachmentStore | None:
            """Return the attachment store used by this handler family."""
            ...

        @property
        def role_grants(self) -> RoleGrants | None:
            """Return the role grants used by this handler family."""
            ...

    class FederationOfferContext(HandlerContext, Protocol):
        """Capabilities consumed by federation offer handlers and their callees."""

        @property
        def federation_offer_path(self) -> Path | None:
            """Return the federation offer path used by this handler family."""
            ...

    class MultihubContext(HandlerContext, Protocol):
        """Capabilities consumed by multihub handlers and their callees."""

        @property
        def multihub_serving_policy(self) -> MultiHubServingPolicy | None:
            """Return the multihub serving policy used by this handler family."""
            ...
