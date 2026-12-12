# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — messaging contexts
"""Static dependencies of message delivery, forwarding and mailbox handover."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping
    from typing import Any, Protocol

    from synapse_channel.core.acl import AclPolicy
    from synapse_channel.core.auth import TokenAuthenticator
    from synapse_channel.core.channels import ChannelRegistry
    from synapse_channel.core.chat_dedupe import ChatDedupe
    from synapse_channel.core.dead_letter_forwarding import DeadLetterForwarder
    from synapse_channel.core.dead_letters import DeadLetterLedger
    from synapse_channel.core.durable_ingress import DurableIngressQuota
    from synapse_channel.core.event_row_recovery import CorruptEventRow
    from synapse_channel.core.handler_context import HandlerContext
    from synapse_channel.core.mailbox_handover import HandoverLedger
    from synapse_channel.core.mailbox_pending import MailboxPendingTracker
    from synapse_channel.core.message_forward_origin import ForwardOriginContext
    from synapse_channel.core.multihub_serving import MultiHubServingPolicy
    from synapse_channel.core.namespace_ownership import NamespaceOwnership
    from synapse_channel.core.operator_relay_transport import OperatorRelayPeer
    from synapse_channel.core.pending_receipts import PendingReceipts

    class DeadLetterEscalation(Protocol):
        """The existing escalation callback bound to this routing hub."""

        async def __call__(self, *, target: str, count: int, sender: str) -> None:
            """Publish the already counted blackhole signal after chat fanout."""
            ...

    class DeadLetterForwardingContext(HandlerContext, Protocol):
        """Capabilities consumed by dead letter forwarding handlers and their callees."""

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

    class DeliveryFeedbackContext(HandlerContext, Protocol):
        """Capabilities consumed by delivery feedback handlers and their callees."""

        @property
        def pending_receipts(self) -> PendingReceipts:
            """Return the pending receipts used by this handler family."""
            ...

        def wake_capability_of(self, name: str) -> str:
            """Return the declared receiver wake capability for ``name``."""
            ...

    class DeliveryModesContext(ForwardOriginContext, Protocol):
        """Capabilities consumed by delivery modes handlers and their callees."""

        @property
        def acl_policy(self) -> AclPolicy | None:
            """Return the acl policy used by this handler family."""
            ...

        @property
        def authenticator(self) -> TokenAuthenticator | None:
            """Return the authenticator used by this handler family."""
            ...

        @property
        def stable_delivery_hub_id(self) -> str | None:
            """Return the stable delivery hub id used by this handler family."""
            ...

    class MessagingContext(DeliveryFeedbackContext, ForwardOriginContext, Protocol):
        """Capabilities consumed by messaging handlers and their callees."""

        @property
        def acl_policy(self) -> AclPolicy | None:
            """Return the acl policy used by this handler family."""
            ...

        async def broadcast_directed(
            self, data: dict[str, Any], *, names: Iterable[str], sender_socket: Any
        ) -> frozenset[str]:
            """Return successful writes to recipients and granted observers only."""
            ...

        @property
        def channels(self) -> ChannelRegistry:
            """Return the channels used by this handler family."""
            ...

        @property
        def chat_dedupe(self) -> ChatDedupe:
            """Return the chat dedupe used by this handler family."""
            ...

        @property
        def dead_letter_escalation_threshold(self) -> int:
            """Return the dead letter escalation threshold used by this handler family."""
            ...

        @property
        def dead_letter_forwarder(self) -> DeadLetterForwarder | None:
            """Return the dead letter forwarder used by this handler family."""
            ...

        @property
        def dead_letters(self) -> DeadLetterLedger:
            """Return the dead letters used by this handler family."""
            ...

        @property
        def durable_ingress_quota(self) -> DurableIngressQuota | None:
            """Return the durable ingress quota used by this handler family."""
            ...

        @property
        def mailbox_pending(self) -> MailboxPendingTracker:
            """Return the mailbox pending used by this handler family."""
            ...

        async def mirror_to_relay(self, data: dict[str, Any]) -> None:
            """Mirror one broadcast to the lite relay log via :class:`RelayMirror`.

            Handler surface: the chat handler mirrors a channel-scoped message it
            fans out itself; the append, lite encoding, and bounded trimming live in
            :class:`~synapse_channel.core.hub_relay.RelayMirror`.
            """
            ...

        @property
        def namespace_ownership(self) -> NamespaceOwnership | None:
            """Return the namespace ownership used by this handler family."""
            ...

        def next_msg_id(self) -> int:
            """Return a strictly increasing per-hub message sequence number."""
            ...

        @property
        def observed_asserting_hubs(self) -> Callable[[str], Iterable[str]] | None:
            """Return the observed asserting hubs used by this handler family."""
            ...

        def observing_identities(self, target: str) -> tuple[str, ...]:
            """Return connected identities the ACL policy grants ``observe`` on ``target``.

            Under directed-message routing an observer (a live monitor or auditor) still
            receives a directed message it is not a party to only when it holds an
            ``observe`` grant. With no ACL policy configured there are no observers, so
            directed routing narrows to the recipients alone; the grant is scoped to the
            observer's own namespace, so an operator designates observers without opening
            the traffic to everyone.
            """
            ...

        def online_agents(self) -> list[str]:
            """Return the sorted names of currently registered agents."""
            ...

        def permitted_role_claims(self, name: str, roles: tuple[str, ...]) -> tuple[str, ...]:
            """Return the subset of declared ``roles`` ``name`` is permitted to bind.

            With role-claim enforcement off — the default open/loopback posture — every
            declared role is permitted, so a single-user dev hub binds roles exactly as
            before. With ``--require-role-claim`` on, a role is kept when either:

            - the role-grant store (``synapse role`` / ``--role-grants``) authorises
            ``name`` for it, or
            - the loaded ACL policy grants ``role-claim`` on target kind ``role`` for
            that role value (namespace-scoped like every other ACL rule).

            An unauthorised role is dropped and logged as a squatting attempt rather
            than dropping the socket. Enforcement with no store and no matching ACL
            rule denies the claim (fail closed). The gate keys off the self-reported
            ``name``, so pair it with a connect token and identity binding to be a real
            boundary.
            """
            ...

        def recipients_without_live_waiter(self, recipients: Iterable[str]) -> tuple[str, ...]:
            """Present recipients with no proof of liveness — the ones to warn about.

            Thin wrapper over
            :meth:`~synapse_channel.core.hub_liveness.HubLivenessView.recipients_without_live_waiter`,
            kept because the chat handler and tests call ``hub.recipients_without_live_waiter``.
            """
            ...

        @property
        def relay_peers(self) -> dict[str, OperatorRelayPeer] | None:
            """Return the relay peers used by this handler family."""
            ...

        def roles_of(self, name: str) -> tuple[str, ...]:
            """Return the roles ``name`` currently answers to (empty tuple if none)."""
            ...

        def set_agent_roles(self, name: str, roles: tuple[str, ...]) -> None:
            """Bind the roles an agent answers to, as declared on its registration heartbeat."""
            ...

        def set_wake_capability(self, name: str, capability: str) -> None:
            """Bind the receiver wake capability declared on an identity's registration."""
            ...

        @property
        def warn_stale_recipients(self) -> bool:
            """Return the warn stale recipients used by this handler family."""
            ...

    class MailboxHandoverContext(MessagingContext, Protocol):
        """Capabilities consumed by the mailbox handover handler."""

        @property
        def mailbox_custodians(self) -> Mapping[str, str] | None:
            """Return the validated custodian entries, or ``None`` when the hub has none."""
            ...

        @property
        def mailbox_handovers(self) -> HandoverLedger:
            """Return the idempotency keys of journalled handovers."""
            ...

    class MessageForwardContext(MessagingContext, DeliveryModesContext, Protocol):
        """Capabilities consumed by message forward handlers and their callees."""

        @property
        def journal_corrupt_rows(self) -> tuple[CorruptEventRow, ...]:
            """Return the journal corrupt rows used by this handler family."""
            ...

        @property
        def multihub_serving_policy(self) -> MultiHubServingPolicy | None:
            """Return the multihub serving policy used by this handler family."""
            ...
