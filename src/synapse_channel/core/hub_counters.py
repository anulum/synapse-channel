# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — monotonic operational counters the hub increments in-path
"""Monotonic counters for the hub's operational decisions.

The live gauges (:func:`~synapse_channel.core.metrics.collect_hub_metrics`)
answer *how things are*; these counters answer *what the hub has decided
since start* — claims granted and denied, releases, directed versus broadcast
chat, authentication failures, rate-limit rejections, federation denials,
forwarded claims, and waiter takeovers with their quarantines. Each increment
is a single integer addition at the decision site, so the live message path pays nothing
measurable and a scrape reads plain attributes with no I/O.

Honest scope: counters reset with the process (Prometheus expects that of a
``counter``; ``rate()`` and ``increase()`` handle restarts), they are *not*
persisted to the journal, and they count decisions, not intents — a denied
claim that the client retries and wins counts once as denied and once as
granted, which is exactly what happened.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class HubCounters:
    """Monotonic decision counters, incremented at the hub's decision sites.

    Attributes
    ----------
    claims_granted : int, default=0
        Claim requests answered ``CLAIM_GRANTED``, including grants a hub
        applied for a forwarded (multi-hub) claim.
    claims_denied : int, default=0
        Claim requests answered ``CLAIM_DENIED``.
    releases_granted : int, default=0
        Releases answered ``RELEASE_GRANTED``.
    claims_released_abandoned : int, default=0
        Claims released because their holder stayed offline past the lease window.
    chat_duplicates_suppressed : int, default=0
        Retried chats (same sender and ``client_msg_id``) answered with the first copy.
    chat_client_id_conflicts : int, default=0
        Chats refused because their ``client_msg_id`` already named a different message.
    chat_directed : int, default=0
        Chat frames addressed to a specific name, list, or glob.
    chat_broadcast : int, default=0
        Chat frames addressed to everyone (``all`` or blank target).
    auth_failures : int, default=0
        Frames refused by required per-message authentication.
    rate_limited : int, default=0
        Frames refused by the per-sender rate limiter.
    durable_ingress_refused : int, default=0
        Chat frames refused by the per-principal durable-ingress quota
        (events or serialized chat-frame bytes inside the sliding window).
    federation_denied : int, default=0
        Frames refused by the federation gate (peered key without a
        resolvable single peer, scope mismatch, or unverified signature).
    forwarded_claims : int, default=0
        Claim requests actually forwarded to an owning peer hub.
    forwarded_claims_granted : int, default=0
        Forwarded claim requests answered with a valid owner grant.
    forwarded_claims_denied : int, default=0
        Forwarded claim requests answered with an owner denial or malformed grant.
    forwarded_claim_timeouts : int, default=0
        Forwarded claim requests refused because the owning peer did not answer before timeout.
    takeovers : int, default=0
        Waiter takeover requests accepted (an existing binding evicted).
    takeover_quarantines : int, default=0
        Takeover oscillations that entered quarantine (counted at entry).
    atomic_operations_inserted : int, default=0
        Atomic operations admitted for the first time.
    atomic_operations_replayed : int, default=0
        Atomic operations answered from their stored result.
    atomic_operations_conflicts : int, default=0
        Atomic operations refused as conflicting with a stored one.
    operation_outbox_pending : int, default=0
        Operation outbox entries still waiting to be sent.
    """

    claims_granted: int = 0
    claims_denied: int = 0
    releases_granted: int = 0
    claims_released_abandoned: int = 0
    chat_duplicates_suppressed: int = 0
    chat_client_id_conflicts: int = 0
    chat_directed: int = 0
    chat_broadcast: int = 0
    auth_failures: int = 0
    rate_limited: int = 0
    durable_ingress_refused: int = 0
    federation_denied: int = 0
    forwarded_claims: int = 0
    forwarded_claims_granted: int = 0
    forwarded_claims_denied: int = 0
    forwarded_claim_timeouts: int = 0
    takeovers: int = 0
    takeover_quarantines: int = 0
    atomic_operations_inserted: int = 0
    atomic_operations_replayed: int = 0
    atomic_operations_conflicts: int = 0
    operation_outbox_pending: int = 0
