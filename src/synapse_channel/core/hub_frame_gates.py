# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — authorise a frame through per-message-auth, ACL, and ownership gates
"""Frame-authorisation gates for the routing hub.

:class:`HubFrameGates` owns the checks a parsed, sender-resolved frame must pass
before the hub routes it: verifying required per-message authentication (an HMAC
frame signature or an Ed25519 signed-event signature), authorising a mutating frame
against the ACL, and routing a claim by namespace ownership — granting locally,
forwarding to the owning peer hub and relaying its verdict, or refusing fail-closed
with the owner named. Each gate returns whether the frame may proceed and, on a
refusal, sends the denial itself.

Routing is deliberately *not* here: dispatch stays on the hub because a handler is
called with the hub as its first argument, so keeping it on the hub avoids handing
this collaborator a back-reference. The gates instead take the hub's per-socket send
and system-message factory as injected callbacks and capture their policy inputs
(the auth keys and trust bundle, the ACL policy, the ownership map, the claim-peer
routes, and this hub's id) at construction, since the hub never mutates them after
``__init__`` — the same callback-injection
:class:`~synapse_channel.core.hub_broadcast.HubBroadcaster` uses. Denials are logged
through a logger named ``synapse.hub`` so their records stay under the hub's log
namespace.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Any

from synapse_channel.core.acl import AclPolicy
from synapse_channel.core.acl_enforcement import authorise_frame, project_of
from synapse_channel.core.hub_counters import HubCounters
from synapse_channel.core.message_auth import (
    FULL_COVERAGE_MISSING_HINT,
    LEGACY_SIGNED_MESSAGE_TYPES,
    EventSignatureTrustBundle,
    MessageAuthKey,
    MessageReplayCache,
    SignedEventVerificationResult,
    VerificationResult,
    verify_event_signature,
    verify_frame,
)
from synapse_channel.core.message_auth_key_set import MessageAuthKeySet
from synapse_channel.core.multihub_claim_forwarding import ClaimForwarding
from synapse_channel.core.multihub_claim_transport import ClaimForwarder, ClaimForwardPeer
from synapse_channel.core.namespace_ownership import (
    NamespaceOwnership,
    OwnershipDecision,
    OwnershipOutcome,
)
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.release_confirmation import (
    log_release_refusal,
    release_error_correlation,
)

logger = logging.getLogger("synapse.hub")


class HubFrameGates:
    """Authorise a frame through the per-message-auth, ACL, and ownership gates.

    Parameters
    ----------
    signed_message_types : frozenset[str]
        The frame types that must carry valid per-message authentication before they
        may mutate state: :func:`~synapse_channel.core.message_auth.signed_message_types`
        of the hub's coverage, or empty when per-message authentication is off.
    per_message_auth_keys : Mapping[str, MessageAuthKey]
        HMAC keys accepted for opt-in per-message authentication, keyed by key id.
        A rotating key set is told of every frame it verifies.
    message_replay : MessageReplayCache
        The shared replay cache that rejects a re-sent signed frame; the same
        instance the hub holds, so freshness and nonce state survive across gates.
    signed_event_trust_bundle : EventSignatureTrustBundle | None
        Ed25519 trust bundle accepted as the signed-event verification path; ``None``
        leaves HMAC frame authentication as the only enforcing path.
    require_acl : bool
        Whether the ACL is enforced. With enforcement off (or no policy) every frame
        is allowed through the ACL gate.
    acl_policy : AclPolicy | None
        The policy a mutating frame is authorised against when enforcement is on.
    namespace_ownership : NamespaceOwnership | None
        The single-authoritative-hub map that routes claims by namespace ownership;
        ``None`` lets this hub grant claims in every namespace (single-hub behaviour).
    observed_asserting_hubs : Callable[[str], Iterable[str]] | None
        Runtime feed of hub ids observed asserting authority over a namespace, so a
        partition refuses every grant until it is re-established; ``None`` supplies no
        assertions and ownership resolves from the static map alone.
    claim_peers : dict[str, ClaimForwardPeer] | None
        How to reach each owning hub to forward a claim it owns, keyed by owning hub
        id; ``None`` forwards nothing and a remote-owned claim is refused with the
        owner named.
    claim_forwarder : ClaimForwarder
        The seam that forwards a claim to an owning hub over the network.
    counters : HubCounters
        Shared live hub counters, incremented for forwarded-claim attempts and outcomes.
    hub_id : str
        This hub's stable id, stamped as the forwarding hub's local id on a forwarded
        claim.
    send_json : Callable[[Any, dict[str, Any]], Awaitable[None]]
        The hub's per-socket send (``hub.send_json``), used to deliver each denial.
    system : Callable[..., dict[str, Any]]
        The hub's system-message factory (``hub.system``), used to stamp each denial
        with the hub id.
    """

    def __init__(
        self,
        *,
        signed_message_types: frozenset[str],
        per_message_auth_keys: Mapping[str, MessageAuthKey],
        message_replay: MessageReplayCache,
        signed_event_trust_bundle: EventSignatureTrustBundle | None,
        require_acl: bool,
        acl_policy: AclPolicy | None,
        namespace_ownership: NamespaceOwnership | None,
        observed_asserting_hubs: Callable[[str], Iterable[str]] | None,
        claim_peers: dict[str, ClaimForwardPeer] | None,
        claim_forwarder: ClaimForwarder,
        counters: HubCounters,
        hub_id: str,
        send_json: Callable[[Any, dict[str, Any]], Awaitable[None]],
        system: Callable[..., dict[str, Any]],
    ) -> None:
        self._signed_types = signed_message_types
        self._per_message_auth_keys = per_message_auth_keys
        self._message_replay = message_replay
        self._signed_event_trust_bundle = signed_event_trust_bundle
        self._require_acl = require_acl
        self._acl_policy = acl_policy
        self._namespace_ownership = namespace_ownership
        self._observed_asserting_hubs_feed = observed_asserting_hubs
        self._claim_forwarding = ClaimForwarding(
            claim_peers=claim_peers,
            claim_forwarder=claim_forwarder,
            counters=counters,
            hub_id=hub_id,
            send_json=send_json,
            system=system,
        )
        self._send_json = send_json
        self._system = system

    async def verify_per_message_auth(
        self, sender: str, msg_type: str, data: dict[str, Any], websocket: Any
    ) -> bool:
        """Verify required per-message authentication before mutating state."""
        if msg_type not in self._signed_types:
            return True
        now = time.time()
        if "auth" in data:
            result: VerificationResult | SignedEventVerificationResult = verify_frame(
                data,
                keys=self._per_message_auth_keys,
                replay_cache=self._message_replay,
                now=now,
                required_sender=sender,
            )
            if result is VerificationResult.OK:
                if isinstance(self._per_message_auth_keys, MessageAuthKeySet):
                    self._per_message_auth_keys.admitted(str(data["auth"].get("kid")), sender)
                return True
        elif "signature" in data and self._signed_event_trust_bundle is not None:
            result = verify_event_signature(
                data,
                trust_bundle=self._signed_event_trust_bundle,
                now=now,
                required_sender=sender,
            )
            if result is SignedEventVerificationResult.VALID:
                return True
        else:
            result = VerificationResult.MISSING
        detail = result.value
        if result is VerificationResult.MISSING and msg_type not in LEGACY_SIGNED_MESSAGE_TYPES:
            detail = f"{detail} ({FULL_COVERAGE_MISSING_HINT})"
        log_release_refusal(data, sender, f"per-message authentication failed: {detail}")
        await self._send_json(
            websocket,
            self._system(
                f"per-message authentication failed: {detail}",
                msg_type=MessageType.ERROR,
                target=sender,
                verification_result=result.value,
                **release_error_correlation(data),
            ),
        )
        return False

    async def authorise_acl(
        self, sender: str, msg_type: str, data: dict[str, Any], websocket: Any
    ) -> bool:
        """Authorise a mutating frame against the ACL when enforcement is on.

        Returns ``True`` when enforcement is off, no policy is configured, or the
        frame is allowed (including ungated verbs). A denied frame is refused with
        an error naming the rule reason and is not routed.
        """
        if not self._require_acl or self._acl_policy is None:
            return True
        denial = authorise_frame(
            sender=sender, msg_type=msg_type, data=data, policy=self._acl_policy
        )
        if denial is None:
            return True
        logger.warning(
            "ACL denied %s for %s on %s:%s (%s)",
            msg_type,
            sender,
            denial.target.kind,
            denial.target.value,
            denial.reason,
        )
        log_release_refusal(data, sender, f"access denied: {denial.reason}")
        await self._send_json(
            websocket,
            self._system(
                f"access denied: {denial.permission} on {denial.target.kind}:{denial.target.value}",
                msg_type=MessageType.ERROR,
                target=sender,
                acl_decision=denial.decision,
                acl_reason=denial.reason,
                **release_error_correlation(data),
            ),
        )
        return False

    def _claim_authority(self, namespace: str) -> OwnershipDecision | None:
        """Resolve current assertions once, retaining the single-hub default."""
        if self._namespace_ownership is None:
            return None
        return self._namespace_ownership.resolve(
            namespace, asserting_hubs=self.observed_asserting_hubs(namespace)
        )

    def permits_lock_check(self, sender: str, data: dict[str, Any]) -> bool:
        """Check the exact claim scope without forwarding or broadcasting a refusal."""
        if self._require_acl and (
            self._acl_policy is None
            or authorise_frame(
                sender=sender, msg_type=MessageType.CLAIM, data=data, policy=self._acl_policy
            )
            is not None
        ):
            return False
        decision = self._claim_authority(project_of(sender))
        return decision is None or decision.grants_locally

    async def authorise_claim_ownership(
        self, sender: str, msg_type: str, data: dict[str, Any], websocket: Any
    ) -> bool:
        """Route a claim by namespace ownership: grant locally, forward to the owner, or refuse.

        Claims are mutual exclusion and are routed by namespace ownership, never merged: a hub
        grants claims only for the namespaces it owns, so two hubs never grant the same scope.
        When a :class:`~synapse_channel.core.namespace_ownership.NamespaceOwnership` map is
        configured, a claim whose namespace — derived from the sender identity exactly as the
        ACL derives it — this hub owns runs the local grant path. A namespace a named peer owns is
        forwarded to that peer when a ``ClaimForwardPeer`` route is configured, and the peer's
        verdict is relayed to the claimant; without a route, or when the owner is unreachable,
        ungoverned, or contested, the claim is refused fail-closed with the owning hub named so
        the caller can route it itself. With no map
        configured the hub owns every namespace it is asked about, preserving single-hub behaviour.

        Parameters
        ----------
        sender : str
            Claimant; its project is the claim's namespace.
        msg_type : str
            Frame type; only claims are routed.
        data : dict[str, Any]
            Claim frame.
        websocket : Any
            Connection the claim arrived on.

        Returns
        -------
        bool
            ``True`` when the claim may be routed to the local grant path; ``False`` when it was
            handled here — forwarded and its verdict relayed, or refused (a
            :data:`~synapse_channel.core.protocol.MessageType.CLAIM_DENIED` was sent).
        """
        if msg_type != MessageType.CLAIM:
            return True
        namespace = project_of(sender)
        decision = self._claim_authority(namespace)
        if decision is None or decision.grants_locally:
            return True
        task_id = str(data.get("task_id") or data.get("payload") or "").strip()
        if data.get("local_renewal") or "renew_epoch" in data:
            await self._send_json(
                websocket,
                self._system(
                    "Supervised leases require a direct connection to the owning hub.",
                    msg_type=MessageType.CLAIM_DENIED,
                    target=sender,
                    task_id=task_id,
                    owner_hub_id=decision.owner_hub_id,
                    reason_code="RENEWAL_REQUIRES_OWNER_HUB",
                    renewal_id=str(data.get("renewal_id") or ""),
                    claim_request_id=str(data.get("idem_key") or ""),
                ),
            )
            return False
        if decision.outcome is OwnershipOutcome.REMOTE and await self._claim_forwarding.forward(
            sender, namespace, task_id, data, decision.owner_hub_id or "", websocket
        ):
            return False
        logger.warning(
            "Claim refused for %s: namespace %r is %s (owner %s)",
            sender,
            namespace,
            decision.outcome.value,
            decision.owner_hub_id,
        )
        await self._send_json(
            websocket,
            self._system(
                f"claim refused: this hub does not own namespace {namespace!r} "
                f"({decision.outcome.value})",
                msg_type=MessageType.CLAIM_DENIED,
                target=sender,
                task_id=task_id,
                namespace=namespace,
                ownership=decision.outcome.value,
                owner_hub_id=decision.owner_hub_id,
            ),
        )
        return False

    def observed_asserting_hubs(self, namespace: str) -> tuple[str, ...]:
        """Return the hub ids observed asserting authority over ``namespace``, or empty.

        Reads the optional runtime feed configured on the hub; with none configured the
        ownership resolution sees no assertions and decides from its static map alone.
        """
        if self._observed_asserting_hubs_feed is None:
            return ()
        return tuple(self._observed_asserting_hubs_feed(namespace))
