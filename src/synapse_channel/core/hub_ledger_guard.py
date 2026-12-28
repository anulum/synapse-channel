# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — at-most-once, finding-quota, and message-id bookkeeping
"""Idempotency, durable-finding quota, and message-id bookkeeping for the hub.

:class:`HubLedgerGuard` owns the hub's three "ledger" concerns: the strictly
increasing per-hub message id, the at-most-once idempotency cache (so a retried
mutation replays its original response instead of re-applying), and the per-agent
durable-finding quota. It is seeded from a durable-log replay on construction so the
guarantees survive a restart, and it journals each remembered response when a log is
attached. The cache and a duplicate-replay helper are exposed so the hub keeps only
thin wrappers over the handler-facing names.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from synapse_channel.core.atomic_operations import (
    OperationRecord,
    canonical_request_digest,
    idempotency_conflict_response,
)
from synapse_channel.core.handlers import VERBS
from synapse_channel.core.idempotency import IdempotencyCache
from synapse_channel.core.journal import record_idempotency
from synapse_channel.core.protocol import SENDER_HUB, MessageType
from synapse_channel.core.release_confirmation import log_release_refusal
from synapse_channel.core.utf8_text import utf8_size

if TYPE_CHECKING:
    from synapse_channel.core.persistence import EventStore


_MUTATING_TYPES = frozenset(request for request, spec in VERBS.items() if spec.replay_protected)
"""Handler-declared request types eligible for idempotent replay protection."""


def _unusable_request(data: dict[str, Any], reason: str) -> dict[str, Any]:
    """Return the error for a keyed request that the hub can neither store nor compare."""
    return {
        "sender": SENDER_HUB,
        "target": str(data.get("sender") or ""),
        "type": MessageType.ERROR,
        "payload": reason,
        "error_code": "invalid_idempotency_request",
    }


@dataclass
class FindingQuota:
    """Copyable per-agent admission state for durable findings."""

    max_per_agent: int
    counts: dict[str, int]

    def reserve(self, agent: str) -> tuple[bool, str]:
        """Reserve one slot for ``agent`` without exceeding the configured cap."""
        owner = agent.strip()
        admitted = self.counts.get(owner, 0)
        if admitted >= self.max_per_agent:
            return (
                False,
                f"Agent '{owner}' has reached the {self.max_per_agent} durable-finding quota.",
            )
        self.counts[owner] = admitted + 1
        return True, f"Agent '{owner}' finding admitted."

    def publish_from(self, other: FindingQuota) -> None:
        """Replace live counts from a durably committed private candidate."""
        self.counts = dict(other.counts)


class HubLedgerGuard:
    """Own the hub's message-id, idempotency cache, and finding quota.

    Parameters
    ----------
    max_findings_per_agent : int
        The durable-finding ceiling a single agent may admit before rejection.
    journal : EventStore | None
        When set, each remembered response is appended to the durable log so the
        at-most-once guarantee survives a restart.
    message_seq : int, default=0
        The message sequence to resume from (a replay's high-water mark, or ``0``).
    finding_counts : Mapping[str, int] | None, default=None
        Per-agent finding tallies to resume from after a replay.
    idempotency_seed : Iterable[tuple[str, dict[str, Any]] | OperationRecord], default=()
        Reconstructed idempotency entries, oldest first, to seed the bounded cache.
    """

    def __init__(
        self,
        *,
        max_findings_per_agent: int,
        journal: EventStore | None,
        message_seq: int = 0,
        finding_counts: Mapping[str, int] | None = None,
        idempotency_seed: Iterable[tuple[str, dict[str, Any]] | OperationRecord] = (),
    ) -> None:
        self._journal = journal
        self._message_seq = message_seq
        self._finding_quota = FindingQuota(
            max_per_agent=max_findings_per_agent,
            counts=dict(finding_counts or {}),
        )
        self._cache = IdempotencyCache()
        for entry in idempotency_seed:
            if isinstance(entry, OperationRecord):
                self._cache.put(
                    entry.key,
                    entry.response,
                    request_digest=entry.request_digest,
                )
            else:
                key, response = entry
                self._cache.put(key, response)

    @property
    def idempotency(self) -> IdempotencyCache:
        """Return the live at-most-once cache (so the hub can alias it)."""
        return self._cache

    @property
    def finding_quota(self) -> FindingQuota:
        """Return the copyable finding-quota subject used by memory handlers."""
        return self._finding_quota

    @property
    def message_seq(self) -> int:
        """Return the current message sequence high-water mark."""
        return self._message_seq

    def next_msg_id(self) -> int:
        """Return a strictly increasing per-hub message sequence number."""
        self._message_seq += 1
        return self._message_seq

    @staticmethod
    def idempotency_key(data: dict[str, Any]) -> str:
        """Return a sender/type-namespaced idempotency key, or an empty string.

        The client-supplied ``idem_key`` alone is not safe to key the cache on: a
        malicious or merely buggy agent that reuses another agent's key would have
        its mutation silently suppressed and be answered with a replay of the
        first agent's response — cross-agent mutation suppression plus a grant-data
        leak. Namespace the raw key by the (already authorised) sender and the
        message type, so one agent's key can never collide with another's, and a
        ``claim`` can never collide with a ``release`` that reuses the same key.
        The ``NUL`` separator cannot appear in a normal identity or type token, so
        the three segments never run together. Empty when no key was supplied, so
        an unkeyed mutation is never deduplicated.

        The replay guard runs only after the sender has been authorised
        (``hub.py`` authorises and resolves the identity before checking for a
        duplicate), so ``data["sender"]`` here is the bound identity, not a raw
        unverified claim.
        """
        raw = str(data.get("idem_key") or "")
        if not raw:
            return ""
        sender = str(data.get("sender") or "").strip()
        msg_type = str(data.get("type") or "").strip().lower()
        return f"{sender}\x00{msg_type}\x00{raw}"

    def remember(self, data: dict[str, Any], response: dict[str, Any]) -> None:
        """Cache the response of an applied mutation under its idempotency key.

        The cache is also journalled when a durable log is attached, so the
        at-most-once guarantee survives a hub restart (a retried mutation replays
        the original response rather than re-applying).
        """
        key = self.idempotency_key(data)
        if key:
            self._cache.put(key, response)
            if self._journal is not None:
                record_idempotency(self._journal, key, response)

    def lookup_operation(self, key: str) -> OperationRecord | None:
        """Return a cached or durable operation record for the actor's second check."""
        cached = self._cache.get_record(key)
        if cached is not None:
            return cached
        if self._journal is None:
            return None
        stored = self._journal.get_operation(key)
        if stored is None:
            return None
        record = OperationRecord(
            key=stored.operation_key,
            request_digest=stored.request_digest,
            response=stored.response,
        )
        self.remember_operation(record)
        return record

    def remember_operation(self, record: OperationRecord) -> None:
        """Seed one final digest-aware result into the process-local cache."""
        self._cache.put(
            record.key,
            record.response,
            request_digest=record.request_digest,
        )

    def reserve_finding_slot(self, agent: str) -> tuple[bool, str]:
        """Reserve one durable-finding quota slot for ``agent``.

        Parameters
        ----------
        agent : str
            Hub-authenticated agent name that authored the finding.

        Returns
        -------
        tuple[bool, str]
            ``(True, message)`` when the slot was reserved, otherwise
            ``(False, reason)`` when the agent already reached the configured
            durable-finding quota.
        """
        return self._finding_quota.reserve(agent)

    async def maybe_replay_duplicate(
        self,
        msg_type: str,
        data: dict[str, Any],
        websocket: Any,
        send_json: Callable[[Any, dict[str, Any]], Awaitable[None]],
        record_outcome: Callable[[str], None] | None = None,
    ) -> bool:
        """Replay the cached response for a duplicate mutation, if any.

        Parameters
        ----------
        msg_type : str
            The inbound message type.
        data : dict[str, Any]
            The decoded message.
        websocket : Any
            The sender's socket.
        send_json : Callable[[Any, dict[str, Any]], Awaitable[None]]
            The hub's per-socket send, used to re-send the original response.
        record_outcome : Callable[[str], None] | None, default=None
            Records ``conflict`` or ``replayed``; ``None`` records nothing.

        Returns
        -------
        bool
            ``True`` when the message was a recognised duplicate of an already
            applied mutation and its original response was re-sent to the sender;
            ``False`` when the message should be processed normally.
        """
        if msg_type not in _MUTATING_TYPES:
            return False
        key = self.idempotency_key(data)
        if not key:
            return False
        if utf8_size(key) is None:
            log_release_refusal(data, str(data.get("sender") or ""), "idem_key is no UTF-8 text")
            reason = "idem_key must be text that UTF-8 can write."
            await send_json(websocket, _unusable_request(data, reason))
            return True
        cached = self.lookup_operation(key)
        if cached is None:
            return False
        try:
            digest = canonical_request_digest(data)
        except (TypeError, ValueError):
            log_release_refusal(data, str(data.get("sender") or ""), "not strict canonical JSON")
            reason = "Request cannot be represented as strict canonical JSON."
            await send_json(websocket, _unusable_request(data, reason))
            return True
        if cached.request_digest is not None and cached.request_digest != digest:
            log_release_refusal(data, str(data.get("sender") or ""), "idempotency conflict")
            await send_json(
                websocket,
                idempotency_conflict_response(
                    sender=str(data.get("sender") or ""),
                    reference=cached.response,
                ),
            )
            if record_outcome is not None:
                record_outcome("conflict")
            return True
        await send_json(websocket, cached.response)
        if record_outcome is not None:
            record_outcome("replayed")
        return True
