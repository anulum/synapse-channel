# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — delivery and connection gate composition
"""Build delivery services and gates against one explicit client graph."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from synapse_channel.core.agent_liveness import RecipientLiveness
from synapse_channel.core.dead_letters import DEFAULT_DEAD_LETTER_MAX_AGE_SECONDS, DeadLetterLedger
from synapse_channel.core.frame_signature_gate import FrameSignatureGate
from synapse_channel.core.frame_signing import FrameSigningSessions
from synapse_channel.core.hub_broadcast import HubBroadcaster
from synapse_channel.core.hub_component_callbacks import HubComponentCallbacks
from synapse_channel.core.hub_component_clients import HubClientComponents
from synapse_channel.core.hub_component_lifetime import HubLifetimeComponents
from synapse_channel.core.hub_component_routing import HubRoutingComponents
from synapse_channel.core.hub_component_security import HubSecurityComponents
from synapse_channel.core.hub_config import HubConfig
from synapse_channel.core.hub_connection import HubConnection
from synapse_channel.core.hub_frame_gates import HubFrameGates
from synapse_channel.core.hub_identity_gate import HubIdentityGate
from synapse_channel.core.hub_ingress import HubIngress
from synapse_channel.core.hub_relay import RelayMirror
from synapse_channel.core.mailbox_handover import HandoverLedger
from synapse_channel.core.mailbox_pending import MailboxPendingTracker
from synapse_channel.core.message_auth_key_watch import message_auth_key_watch_for
from synapse_channel.core.metrics_token_watch import metrics_token_watch_for
from synapse_channel.core.operation_records import OperationLedger
from synapse_channel.core.operator_relay_forwarding import OperatorRelayForwarding
from synapse_channel.core.pending_receipts import PendingReceipts
from synapse_channel.core.token_audit import token_audit_for
from synapse_channel.core.token_sessions import token_sessions_for


@dataclass(frozen=True, kw_only=True)
class HubDeliveryComponents:
    """One hub's delivery bookkeeping and broadcaster."""

    dead_letters: DeadLetterLedger
    pending_receipts: PendingReceipts
    mailbox_pending: MailboxPendingTracker
    mailbox_handovers: HandoverLedger
    operation_records: OperationLedger
    relay: RelayMirror
    broadcaster: HubBroadcaster


@dataclass(frozen=True, kw_only=True)
class HubGateComponents:
    """Ingress, identity, connection and forwarding gates sharing the graph."""

    ingress: HubIngress
    identity: HubIdentityGate
    connection: HubConnection
    frames: HubFrameGates
    relay_forwarding: OperatorRelayForwarding
    frame_signing: FrameSigningSessions
    frame_signature_gate: FrameSignatureGate


def build_delivery(
    config: HubConfig,
    clients: HubClientComponents,
    lifetime: HubLifetimeComponents,
    callbacks: HubComponentCallbacks,
) -> HubDeliveryComponents:
    """Build delivery services without invoking the deferred transport callbacks."""
    relay = RelayMirror(lifetime.relay_log, config.relay_max_lines)
    return HubDeliveryComponents(
        dead_letters=DeadLetterLedger(max_age_seconds=DEFAULT_DEAD_LETTER_MAX_AGE_SECONDS),
        pending_receipts=PendingReceipts(),
        mailbox_pending=MailboxPendingTracker(config.journal),
        mailbox_handovers=HandoverLedger(config.journal),
        operation_records=OperationLedger(config.journal),
        relay=relay,
        broadcaster=HubBroadcaster(
            clients.clients, relay, system=callbacks.system, online_agents=callbacks.online_agents
        ),
    )


def build_connection(
    config: HubConfig,
    clients: HubClientComponents,
    reactions: RecipientLiveness,
    callbacks: HubComponentCallbacks,
) -> HubConnection:
    """Wire runtime connection cleanup to the target and its actual registries."""
    return HubConnection(
        clients.clients,
        clients.capabilities,
        authenticator=config.auth.authenticator,
        auth_timeout=config.auth.auth_timeout,
        rate_limiter=config.rate_limiter,
        handle_message=callbacks.handle_message,
        send_json=callbacks.send_json,
        system=callbacks.system,
        online_agents=callbacks.online_agents,
        broadcast_presence=callbacks.broadcast_presence,
        drop_waits=callbacks.drop_waits,
        forget_liveness=reactions.forget,
        abort_uploads=config.attachment_store.abort_sender if config.attachment_store else None,
        agent_left=callbacks.agent_left,
    )


def build_frame_gates(
    config: HubConfig,
    clients: HubClientComponents,
    security: HubSecurityComponents,
    routing: HubRoutingComponents,
    hub_id: str,
    callbacks: HubComponentCallbacks,
) -> HubFrameGates:
    """Share replay protection, counters and peer inputs with the frame gates."""
    return HubFrameGates(
        signed_message_types=security.signed_message_types,
        per_message_auth_keys=security.message_keys,
        message_replay=security.message_replay,
        signed_event_trust_bundle=config.auth.signed_event_trust_bundle,
        require_acl=config.auth.require_acl,
        acl_policy=config.auth.acl_policy,
        namespace_ownership=config.multihub.namespace_ownership,
        observed_asserting_hubs=config.multihub.observed_asserting_hubs,
        claim_peers=routing.claim_peers,
        claim_forwarder=config.multihub.claim_forwarder,
        counters=clients.counters,
        hub_id=hub_id,
        send_json=callbacks.send_json,
        system=callbacks.system,
    )


def build_identity_gate(
    config: HubConfig,
    security: HubSecurityComponents,
    callbacks: HubComponentCallbacks,
    *,
    first_pinned: Callable[[str, Any], None] = lambda name, websocket: None,
    belongs_to_another: Callable[[str, dict[str, Any], Any], bool] = lambda *claim: False,
) -> HubIdentityGate:
    """Build the registration identity gate; the proof requirement is read live."""
    return HubIdentityGate(
        require_identity_binding=config.auth.require_identity_binding,
        identity_trust_bundle=security.identity_trust,
        send_json=callbacks.send_json,
        system=callbacks.system,
        pin_store=security.pins,
        require_identity_proof=lambda: bool(
            getattr(callbacks.owner, "require_identity_proof", False)
        ),
        first_pinned=first_pinned,
        belongs_to_another=belongs_to_another,
    )


def build_ingress(
    config: HubConfig,
    clients: HubClientComponents,
    callbacks: HubComponentCallbacks,
    *,
    audit: Any,
    sessions: Any,
    secret_watches: tuple[Any, ...],
) -> HubIngress:
    """Build the admission ingress. The roster lives on it, not on the registry."""
    return HubIngress(
        clients.clients,
        authenticator=config.auth.authenticator,
        enable_metrics=config.metrics.enable_metrics,
        metrics_token=config.metrics.metrics_token,
        metrics_query_token_ok=config.metrics.metrics_query_token_ok,
        insecure_off_loopback=config.auth.insecure_off_loopback,
        send_json=callbacks.send_json,
        system=callbacks.system,
        token_audit=audit,
        token_sessions=sessions,
        metrics_token_set=config.metrics.metrics_token_set,
        secret_watches=secret_watches,
    )


def _set_welcome_fields(
    connection: HubConnection,
    frame_signature_gate: FrameSignatureGate,
    callbacks: HubComponentCallbacks,
) -> None:
    """Advertise the hub's current directed-chat privacy setting at registration."""

    def welcome_fields(websocket: Any) -> dict[str, Any]:
        return {
            **frame_signature_gate.welcome_fields(websocket),
            **(
                {"lock_check_v1": True}
                if getattr(callbacks.owner, "lock_check_session", None)
                else {}
            ),
            "private_directed_messages": bool(
                getattr(callbacks.owner, "private_directed_messages", False)
            ),
        }

    connection.set_welcome_fields(welcome_fields)


def _sessions_until_close(connection: HubConnection, tokens: Any) -> FrameSigningSessions:
    """Return the table of signing keys; it and the token sessions lose a closed connection."""
    if tokens is not None:
        connection.add_close_listener(tokens.closed)
    signing = FrameSigningSessions()
    connection.add_close_listener(signing.forget)
    return signing


def build_gates(
    config: HubConfig,
    clients: HubClientComponents,
    security: HubSecurityComponents,
    routing: HubRoutingComponents,
    reactions: RecipientLiveness,
    hub_id: str,
    callbacks: HubComponentCallbacks,
) -> HubGateComponents:
    """Construct all admission gates without an implicit hub dependency."""
    audit = token_audit_for(config.auth.authenticator, config.journal)
    metrics_watch = metrics_token_watch_for(config.metrics.metrics_token_set, config.journal)
    key_watch = message_auth_key_watch_for(config.auth.per_message_auth_keys, config.journal)
    secret_watches = tuple(watch for watch in (metrics_watch, key_watch) if watch is not None)
    sessions = token_sessions_for(config.auth.authenticator, audit)
    connection = build_connection(config, clients, reactions, callbacks)
    frame_signing = _sessions_until_close(connection, sessions)
    identity = build_identity_gate(
        config,
        security,
        callbacks,
        first_pinned=clients.clients.settle_first_key,
        belongs_to_another=clients.clients.belongs_to_another,
    )
    counters = clients.counters

    def count_refusal() -> None:
        counters.auth_failures += 1

    frame_signature_gate = FrameSignatureGate(
        sessions=frame_signing,
        hub_id=hub_id,
        enabled=lambda: bool(getattr(callbacks.owner, "require_signed_frames", False)),
        bundle=lambda: identity.trust_bundle,
        pins=security.pins,
        send_json=callbacks.send_json,
        system=callbacks.system,
        close_socket=clients.clients.close_socket,
        count_refusal=count_refusal,
    )

    _set_welcome_fields(connection, frame_signature_gate, callbacks)
    ingress = build_ingress(
        config,
        clients,
        callbacks,
        audit=audit,
        sessions=sessions,
        secret_watches=secret_watches,
    )
    connection.add_close_listener(ingress.forget_owner_bound)
    return HubGateComponents(
        ingress=ingress,
        identity=identity,
        connection=connection,
        frames=build_frame_gates(config, clients, security, routing, hub_id, callbacks),
        relay_forwarding=OperatorRelayForwarding(
            namespace_ownership=config.multihub.namespace_ownership,
            relay_peers=routing.relay_peers,
            relay_forwarder=config.multihub.relay_forwarder,
            observed_asserting_hubs=config.multihub.observed_asserting_hubs,
            hub_id=hub_id,
            journal=config.journal,
            send_json=callbacks.send_json,
            system=callbacks.system,
            acl_policy=config.auth.acl_policy,
        ),
        frame_signing=frame_signing,
        frame_signature_gate=frame_signature_gate,
    )
