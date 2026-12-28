# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — per-message authentication primitives
"""Per-message HMAC authentication for mutating Synapse frames."""

from __future__ import annotations

import base64
import copy
import hmac
import json
import logging
import math
import time
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from typing import Any

from synapse_channel.core.aef_domain import AEF_LEGACY_EVENT_DOMAIN, aef_signature_preimage
from synapse_channel.core.identity_namespace import project_of
from synapse_channel.core.member_text import MemberText
from synapse_channel.core.message_auth_durable import (
    DurableAdmitResult,
    DurableReplayLedger,
    SequenceFloorMode,
)
from synapse_channel.core.protocol import RESOURCE_TYPE_ALIASES, MessageType
from synapse_channel.core.replay_clock import ReplayClock

_LOG = logging.getLogger(__name__)

CRYPTOGRAPHY_AVAILABLE: bool
"""Whether the optional security extra (``cryptography``) can be imported.

Without it the module still imports; Ed25519 signing and verification raise
``ImportError`` when used, as :meth:`EventSignatureKey.verifier` does.
"""

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
        Ed25519PublicKey,
    )
except ImportError:  # the optional security extra is not installed
    CRYPTOGRAPHY_AVAILABLE = False
else:
    CRYPTOGRAPHY_AVAILABLE = True

AUTH_ALGORITHM = "hmac-sha256"
"""Authentication algorithm value carried in signed frame metadata."""

EVENT_SIGNATURE_ALGORITHM = "ed25519"
"""Event signature algorithm value carried in signed event metadata."""

LEGACY_EVENT_SIGNATURE_VERSION = 1
"""Historical bare-canonical event-signature envelope version."""

EVENT_SIGNATURE_VERSION = 2
"""Domain-separated event-signature envelope version emitted by new signers."""

DEFAULT_MESSAGE_AUTH_WINDOW_SECONDS = 10.0
"""Default signed-frame past timestamp window in seconds."""

DEFAULT_MESSAGE_AUTH_FUTURE_SKEW_SECONDS = 1.0
"""Default signed-frame future clock-skew allowance in seconds."""

LEGACY_SIGNED_MESSAGE_TYPES = (
    frozenset(
        {
            MessageType.CLAIM,
            MessageType.RELEASE,
            MessageType.TASK_UPDATE,
            MessageType.HANDOFF,
            MessageType.CHECKPOINT,
            MessageType.DELIVERY_REQUEST,
            MessageType.DELIVERY_BOUNDARY,
            MessageType.DELIVERY_ACK,
            MessageType.DELIVERY_OUTCOME,
            MessageType.DELIVERY_CANCEL,
            MessageType.ATTACHMENT_BEGIN,
            MessageType.ATTACHMENT_CHUNK,
            MessageType.ATTACHMENT_COMMIT,
            MessageType.ATTACHMENT_ABORT,
            MessageType.ATTACHMENT_INFO,
            MessageType.ATTACHMENT_READ,
            MessageType.ATTACHMENT_REF,
            MessageType.ATTACHMENT_GC,
        }
    )
    | RESOURCE_TYPE_ALIASES
)
"""The first per-message-authentication tranche, which ``--message-auth-coverage legacy`` keeps.

Claims, releases, task updates, handoffs, checkpoints, the delivery-journal frames, the
attachment frames and the resource offers. Clients that predate full coverage sign only these.
"""

MESSAGE_AUTH_EXEMPT_TYPES = frozenset(
    {
        MessageType.HEARTBEAT,
        MessageType.MULTIHUB_CLAIM_REQUEST,
        MessageType.MULTIHUB_MESSAGE_FORWARD,
        MessageType.ATTACHMENT_PEER_REQUEST,
    }
)
"""Mutating frame types that per-message authentication never covers.

``heartbeat`` is the connect frame; identity proof and identity binding cover its sender. The
peer-hub requests are authenticated by verified peer trust, not by a client key.
"""

DEFAULT_SIGNED_MESSAGE_TYPES = LEGACY_SIGNED_MESSAGE_TYPES | frozenset(
    {
        MessageType.ACK,
        MessageType.ADVERTISE,
        MessageType.CHANNEL_CREATE,
        MessageType.CHANNEL_INVITE,
        MessageType.CHANNEL_JOIN,
        MessageType.CHANNEL_LEAVE,
        MessageType.CHAT,
        MessageType.DEAD_LETTER_FORWARDING,
        MessageType.DELIVERY_STATUS_REQUEST,
        MessageType.ENTITLEMENT_ADVERT,
        MessageType.FEED_ACK,
        MessageType.FEED_BIND,
        MessageType.FINDING,
        MessageType.GUARD_DENIAL,
        MessageType.GUARDRAIL_RECORD,
        MessageType.IDENTITY_ENROLL,
        MessageType.IDENTITY_PIN_RECLAIM,
        MessageType.IDENTITY_REVOKE,
        MessageType.LEDGER_PROGRESS,
        MessageType.LEDGER_TASK,
        MessageType.LEDGER_TASK_UPDATE,
        MessageType.MAILBOX_HANDOVER,
        MessageType.NATIVE_MESSAGE_RECORD,
        MessageType.OPERATION_ADMISSION,
        MessageType.OPERATION_ATTEMPT,
        MessageType.OPERATION_CUSTODY,
        MessageType.OPERATION_CUSTODY_WITHDRAWAL,
        MessageType.OPERATION_LEVEL,
        MessageType.OPERATION_LEVEL_CRITERIA,
        MessageType.OPERATION_LEVEL_JUDGEMENT,
        MessageType.OPERATION_LEVEL_LOWER,
        MessageType.OPERATION_LEVEL_RAISE,
        MessageType.OPERATION_RECORD,
        MessageType.OPERATION_RESUME,
        MessageType.OPERATION_STOP,
        MessageType.OPERATOR_RELAY_REQUEST,
        MessageType.RECALL_LOG,
        MessageType.RELEASE_RECEIPT_RECORD,
        MessageType.SPEND_REQUEST,
        MessageType.WAIT_REQUEST,
    }
)
"""Every frame type a hub requires to be signed under ``--require-message-auth``.

Each mutating verb except :data:`MESSAGE_AUTH_EXEMPT_TYPES`, and the two attachment reads. The
client signs exactly this set. A registry test holds it equal to the verb registry, so a new
mutating verb is covered unless it is exempted on purpose.
"""

FEDERATION_SIGNED_MESSAGE_TYPES = LEGACY_SIGNED_MESSAGE_TYPES
"""Frame types whose verified event signature lets a federation grant admit a cross-domain frame.

Frozen at the first tranche. Widening the federation is a separate decision, so full client
coverage admits no further cross-domain verbs under existing grants.
"""

FULL_COVERAGE_MISSING_HINT = (
    "this hub requires a signature on every mutating frame; upgrade the client, "
    "or start the hub with --message-auth-coverage legacy"
)
"""Added to the ``missing`` refusal of a frame type that only full coverage requires."""


class MessageAuthCoverage(MemberText, StrEnum):
    """Which frame types ``--require-message-auth`` requires to be signed.

    Members remain ``str`` and their ``.value`` is the stable CLI and configuration string.
    """

    FULL = "full"
    LEGACY = "legacy"


def signed_message_types(coverage: MessageAuthCoverage | str) -> frozenset[str]:
    """Return the frame types a hub with this coverage requires to be signed.

    Parameters
    ----------
    coverage : MessageAuthCoverage | str
        ``full`` (the default) or ``legacy``.

    Returns
    -------
    frozenset[str]
        :data:`DEFAULT_SIGNED_MESSAGE_TYPES` for full coverage, and
        :data:`LEGACY_SIGNED_MESSAGE_TYPES` for legacy coverage.

    Raises
    ------
    ValueError
        When ``coverage`` names neither.
    """
    if MessageAuthCoverage(coverage) is MessageAuthCoverage.LEGACY:
        return LEGACY_SIGNED_MESSAGE_TYPES
    return DEFAULT_SIGNED_MESSAGE_TYPES


class VerificationResult(MemberText, StrEnum):
    """Stable per-message authentication verification result strings.

    Members remain ``str`` and their ``.value`` is the stable wire string.
    ``str`` and ``format`` stay on the member name.
    """

    OK = "ok"
    MISSING = "missing"
    EXPIRED = "expired"
    UNKNOWN_KEY = "unknown_key"
    REVOKED_KEY = "revoked_key"
    BAD_AUTHENTICATION = "bad_authentication"
    SENDER_MISMATCH = "sender_mismatch"
    SEQUENCE_MISMATCH = "sequence_mismatch"
    REPLAYED = "replayed"


class SignedEventVerificationResult(MemberText, StrEnum):
    """Stable signed-event verification result strings."""

    VALID = "valid"
    MISSING_SIGNATURE = "missing_signature"
    EXPIRED = "expired"
    UNKNOWN_KEY = "unknown_key"
    REVOKED_KEY = "revoked_key"
    BAD_SIGNATURE = "bad_signature"
    INVALID_DOMAIN = "invalid_domain"
    SENDER_MISMATCH = "sender_mismatch"
    PROJECT_SCOPE_MISMATCH = "project_scope_mismatch"
    SEQUENCE_MISMATCH = "sequence_mismatch"
    REPLAYED = "replayed"


@dataclass(frozen=True)
class MessageAuthKey:
    """One HMAC key used to sign and verify Synapse frames.

    Attributes
    ----------
    key_id : str
        Public key identifier carried as ``auth.kid``.
    secret : bytes
        Shared secret used as the HMAC-SHA256 key.
    senders : frozenset[str], default=frozenset()
        Sender names allowed to use this key. An empty set rejects every sender.
    revoked : bool, default=False
        When ``True``, frames naming this key id fail with ``revoked_key``.
    not_after : float | None, default=None
        POSIX time from which frames naming this key id fail with ``expired``.
        ``None`` means the key does not expire; keys given on the command line
        never do. A rotating key set gives its entries an end.
    """

    key_id: str
    secret: bytes
    senders: frozenset[str] = frozenset()
    revoked: bool = False
    not_after: float | None = None


@dataclass(frozen=True)
class EventSignatureKey:
    """One Ed25519 verification key accepted for signed coordination events.

    Attributes
    ----------
    key_id : str
        Public trust-bundle key identifier carried as ``signature.key_id``.
    public_key : bytes
        Raw Ed25519 public key bytes.
    senders : frozenset[str], default=frozenset()
        Sender names allowed to use this key. An empty set rejects every sender.
    projects : frozenset[str], default=frozenset()
        Project names allowed for this key. An empty set rejects every project
        when a required project is supplied.
    expires_at : float | None, default=None
        Wall-clock timestamp after which events using this key verify as
        ``expired``. ``None`` means no key-level expiry.
    revoked : bool, default=False
        When ``True``, events naming this key id fail with ``revoked_key``.
    """

    key_id: str
    public_key: bytes
    senders: frozenset[str] = frozenset()
    projects: frozenset[str] = frozenset()
    expires_at: float | None = None
    revoked: bool = False

    @classmethod
    def from_private_key(
        cls,
        *,
        key_id: str,
        private_key: Ed25519PrivateKey,
        senders: frozenset[str] = frozenset(),
        projects: frozenset[str] = frozenset(),
        expires_at: float | None = None,
        revoked: bool = False,
    ) -> EventSignatureKey:
        """Build a trust-bundle key from an Ed25519 private key.

        Parameters
        ----------
        key_id : str
            Public trust-bundle key identifier.
        private_key : Ed25519PrivateKey
            Private key whose public half is exported.
        senders : frozenset[str], default=frozenset()
            Sender names allowed to use this key.
        projects : frozenset[str], default=frozenset()
            Project names allowed for this key.
        expires_at : float | None, default=None
            Key-level expiry timestamp.
        revoked : bool, default=False
            Whether the key is revoked.

        Returns
        -------
        EventSignatureKey
            Trust-bundle verification entry.
        """
        from cryptography.hazmat.primitives import serialization

        return cls(
            key_id=key_id,
            public_key=private_key.public_key().public_bytes(
                encoding=serialization.Encoding.Raw,
                format=serialization.PublicFormat.Raw,
            ),
            senders=senders,
            projects=projects,
            expires_at=expires_at,
            revoked=revoked,
        )

    def verifier(self) -> Ed25519PublicKey:
        """Return the Ed25519 public key object for this trust entry."""
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        return Ed25519PublicKey.from_public_bytes(self.public_key)

    def with_revoked(self, revoked: bool) -> EventSignatureKey:
        """Return this key with its revoked flag changed."""
        return EventSignatureKey(
            key_id=self.key_id,
            public_key=self.public_key,
            senders=self.senders,
            projects=self.projects,
            expires_at=self.expires_at,
            revoked=revoked,
        )


@dataclass(frozen=True)
class EventSignatureTrustBundle:
    """Operator-managed signed-event trust bundle.

    Attributes
    ----------
    keys : Mapping[str, EventSignatureKey]
        Accepted Ed25519 verification keys by key id.
    replay_cache : MessageReplayCache
        Bounded cache that records accepted event nonces.
    """

    keys: Mapping[str, EventSignatureKey]
    replay_cache: MessageReplayCache


def _timestamp_is_fresh(
    timestamp: float,
    now: float,
    *,
    window_seconds: float,
    future_skew_seconds: float,
) -> bool:
    """Return whether ``timestamp`` is finite and inside the replay window.

    ``NaN`` compares false with both bounds, so a bare range test would admit
    it and eviction would keep it. Infinity is outside every finite window.
    """
    if not math.isfinite(timestamp) or not math.isfinite(now):
        return False
    if timestamp < now - window_seconds or timestamp > now + future_skew_seconds:
        return False
    return True


class MessageReplayCache:
    """Bounded replay cache for authenticated frame nonces.

    Parameters
    ----------
    window_seconds : float
        Timestamp age retained for replay detection.
    max_entries : int
        Maximum nonce/sequence records retained after timestamp eviction.
    future_skew_seconds : float, default=DEFAULT_MESSAGE_AUTH_FUTURE_SKEW_SECONDS
        Future clock-skew allowance applied by verification (not by eviction).
    durable : DurableReplayLedger | None, default=None
        Optional durable nonce ledger, normally the SQLite-backed
        :class:`DurableMessageAuthReplayStore`. When set, admissions are decided
        durably first so a process restart does not reopen a captured nonce
        inside the timestamp window.
    sequence_floor_mode : SequenceFloorMode | str, default=SequenceFloorMode.OFF
        How sequence floors are enforced. Default ``off`` preserves present
        semantics where signed ``sequence`` is authenticated metadata only and
        is not a monotonic replay identity. ``compat`` and ``strict`` require
        either a durable store or the process-local floor map.

    Notes
    -----
    Eviction and freshness share one floor, ``high_water - window``, kept by a
    :class:`~synapse_channel.core.replay_clock.ReplayClock`: a wall-clock step
    forward does not evict live nonces, and a timestamp below the floor is
    refused ``expired``, so an evicted nonce never becomes admissible again.

    Without a durable store the cache is process-local: a hub restart clears
    accepted nonces. The timestamp window still rejects stale signed frames
    after restart, while the durable idempotency journal remains responsible
    for replaying already-applied mutating command responses. Attach
    :class:`DurableMessageAuthReplayStore` to close the restart residual.
    """

    def __init__(
        self,
        *,
        window_seconds: float,
        max_entries: int,
        future_skew_seconds: float = DEFAULT_MESSAGE_AUTH_FUTURE_SKEW_SECONDS,
        durable: DurableReplayLedger | None = None,
        sequence_floor_mode: SequenceFloorMode | str = SequenceFloorMode.OFF,
    ) -> None:
        self.window_seconds = max(float(window_seconds), 0.001)
        self.future_skew_seconds = max(float(future_skew_seconds), 0.0)
        self.max_entries = max(int(max_entries), 1)
        self.durable = durable
        self.sequence_floor_mode = SequenceFloorMode(sequence_floor_mode)
        self._entries: OrderedDict[tuple[str, str, str], tuple[str, str, str, float]] = (
            OrderedDict()
        )
        self._floors: dict[tuple[str, str], int] = {}
        self._clock = ReplayClock(window_seconds=self.window_seconds)
        self._floor_warned = False

    def remember(
        self,
        key_id: str,
        sender: str,
        nonce: str,
        sequence: int,
        *,
        timestamp: float,
        now: float,
    ) -> bool:
        """Record a nonce and return whether it was new.

        Parameters
        ----------
        key_id : str
            Key id from the authenticated frame.
        sender : str
            Hub-resolved sender name.
        nonce : str
            Client-generated nonce.
        sequence : int
            Client sequence number for the frame. By default this is signed
            metadata, not replay-cache identity; see ``sequence_floor_mode``.
        timestamp : float
            Authentication timestamp carried in the frame.
        now : float
            Current wall-clock time used for eviction.

        Returns
        -------
        bool
            ``True`` when the nonce was admitted, ``False`` when the nonce
            already exists, the live replay window is at capacity, or a
            configured sequence floor refuses the frame.
        """
        return (
            self.admit(
                key_id,
                sender,
                nonce,
                sequence,
                timestamp=timestamp,
                now=now,
            )
            is None
        )

    def admit(
        self,
        key_id: str,
        sender: str,
        nonce: str,
        sequence: int,
        *,
        timestamp: float,
        now: float,
    ) -> VerificationResult | None:
        """Admit one identity or return the stable refusal result.

        Parameters
        ----------
        key_id : str
            Id of the key that authenticated the frame.
        sender : str
            Sender the frame authenticated as.
        nonce : str
            Frame nonce; a repeat within the window is a replay.
        sequence : int
            Per-sender sequence; it must not fall below the floor.
        timestamp : float
            Frame timestamp, checked against the freshness window.
        now : float
            Current time, in UNIX seconds.

        Returns
        -------
        VerificationResult | None
            ``None`` when admitted; otherwise ``expired``, ``replayed`` or
            ``sequence_mismatch``.
        """
        now_float = float(now)
        auth_ts = float(timestamp)
        sequence_int = int(sequence)
        if not _timestamp_is_fresh(
            auth_ts,
            now_float,
            window_seconds=self.window_seconds,
            future_skew_seconds=self.future_skew_seconds,
        ):
            return VerificationResult.EXPIRED
        if self._below_floor(auth_ts, now_float):
            return VerificationResult.EXPIRED
        if self.durable is not None:
            return self._admit_durable(
                self.durable,
                key_id,
                sender,
                nonce,
                sequence_int,
                auth_ts,
                now_float,
            )

        self._evict(now_float)
        floor_key = (key_id, sender)
        if self.sequence_floor_mode is SequenceFloorMode.STRICT:
            floor = self._floors.get(floor_key)
            if floor is not None and sequence_int <= floor:
                return VerificationResult.SEQUENCE_MISMATCH
        cache_key = (key_id, sender, nonce)
        if cache_key in self._entries:
            return VerificationResult.REPLAYED
        if len(self._entries) >= self.max_entries:
            return VerificationResult.REPLAYED
        self._record_memory(
            key_id,
            sender,
            nonce,
            sequence_int,
            auth_ts,
            now_float,
        )
        return None

    def _admit_durable(
        self,
        durable: DurableReplayLedger,
        key_id: str,
        sender: str,
        nonce: str,
        sequence: int,
        timestamp: float,
        now: float,
    ) -> VerificationResult | None:
        """Decide the admission in the durable ledger, then mirror it.

        A driver fault fails closed. SQLCipher and third-party DB-API drivers
        do not necessarily inherit ``sqlite3.Error``, so no durable-path fault
        may admit an authenticated frame.
        """
        try:
            durable_result = durable.admit(
                key_id=key_id,
                sender=sender,
                nonce=nonce,
                sequence=sequence,
                timestamp=timestamp,
                now=now,
                mode=self.sequence_floor_mode,
            )
        except Exception:  # driver faults must fail closed
            return VerificationResult.REPLAYED
        if durable_result is DurableAdmitResult.EXPIRED:
            self._warn_floor(now, durable.replay_floor)
            return VerificationResult.EXPIRED
        if durable_result is DurableAdmitResult.REPLAYED:
            return VerificationResult.REPLAYED
        if durable_result is DurableAdmitResult.SEQUENCE_MISMATCH:
            return VerificationResult.SEQUENCE_MISMATCH
        if durable_result is DurableAdmitResult.CAPACITY:
            return VerificationResult.REPLAYED
        self._record_memory(key_id, sender, nonce, sequence, timestamp, now)
        return None

    def _below_floor(self, timestamp: float, now: float) -> bool:
        """Advance the replay floor and report a timestamp below it.

        A fresh timestamp can lie below the floor only when the wall clock has
        stepped back past the high-water mark; that is refused and reported
        once per episode.
        """
        floor = self._clock.advance(now)
        if timestamp < floor:
            self._warn_floor(now, floor)
            return True
        if now - self.window_seconds >= floor:
            self._floor_warned = False
        return False

    def _warn_floor(self, now: float, floor: float | None) -> None:
        """Log one warning per episode of refusals below the replay floor."""
        if self._floor_warned or floor is None:
            return
        self._floor_warned = True
        _LOG.warning(
            "refused a frame below the hub's replay floor; hub clock stepped back "
            "(floor %.3f, wall clock %.3f, about %.0f s behind)",
            floor,
            now,
            floor + self.window_seconds - now,
        )

    def _record_memory(
        self,
        key_id: str,
        sender: str,
        nonce: str,
        sequence: int,
        timestamp: float,
        now: float,
    ) -> None:
        """Update process-local nonce and floor maps after a successful admit.

        The process-local path refuses a full map before it gets here, so only a
        durable accept can find the map full: the mirror then drops its oldest
        entry rather than grow without bound. A durable accept may also name a
        nonce the mirror still holds, once the durable ledger's own window let it
        go; the mirror keeps that entry and moves it to the end.
        """
        self._evict(now)
        cache_key = (key_id, sender, nonce)
        if cache_key not in self._entries:
            if len(self._entries) >= self.max_entries:
                self._entries.popitem(last=False)
            self._entries[cache_key] = (key_id, sender, nonce, float(timestamp))
        self._entries.move_to_end(cache_key)
        if self.sequence_floor_mode is not SequenceFloorMode.OFF:
            floor_key = (key_id, sender)
            current = self._floors.get(floor_key)
            if current is None or sequence > current:
                self._floors[floor_key] = sequence

    def _evict(self, now: float) -> None:
        """Drop entries below the replay floor, which wall-clock steps cannot lower."""
        floor = self._clock.floor
        cutoff = float(now) - self.window_seconds if floor is None else floor
        expired = [
            cache_key
            for cache_key, (_, _, _, timestamp) in self._entries.items()
            if not math.isfinite(timestamp) or timestamp < cutoff
        ]
        for cache_key in expired:
            self._entries.pop(cache_key, None)


def _without_auth_value(frame: Mapping[str, Any]) -> dict[str, Any]:
    """Return a deep copy of ``frame`` without ``auth.value``."""
    copied = copy.deepcopy(dict(frame))
    auth = copied.get("auth")
    if isinstance(auth, dict):
        auth.pop("value", None)
    return copied


def _without_signature_value(frame: Mapping[str, Any]) -> dict[str, Any]:
    """Return a deep copy of ``frame`` without ``signature.value``."""
    copied = copy.deepcopy(dict(frame))
    signature = copied.get("signature")
    if isinstance(signature, dict):
        signature.pop("value", None)
    return copied


def canonical_frame(frame: Mapping[str, Any]) -> bytes:
    """Return the canonical JSON bytes covered by per-message authentication.

    Parameters
    ----------
    frame : Mapping[str, Any]
        Frame to canonicalise. ``auth.value`` is removed; other ``auth`` metadata
        remains signed.

    Returns
    -------
    bytes
        UTF-8 JSON with sorted keys and compact separators.
    """
    return json.dumps(
        _without_auth_value(frame),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def canonical_event_frame(frame: Mapping[str, Any]) -> bytes:
    """Return canonical JSON bytes covered by an Ed25519 event signature.

    Parameters
    ----------
    frame : Mapping[str, Any]
        Event frame to canonicalise. ``signature.value`` is removed; other
        signature metadata remains signed.

    Returns
    -------
    bytes
        UTF-8 JSON with sorted keys and compact separators.
    """
    return json.dumps(
        _without_signature_value(frame),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def next_message_auth_sequence(previous: int, *, now_ns: int | None = None) -> int:
    """Return the next per-message-auth sequence for one client.

    The sequence is time-derived: the wall clock in microseconds, or one more
    than the previous value when the clock has not advanced. This is monotonic
    within one client state. A restart that resets ``previous`` to zero is
    admitted by a strict durable floor only when the clock-derived value is
    above that retained floor. Clock rollback or a restart in the same
    microsecond can therefore produce ``sequence_mismatch``; no client floor
    is persisted here. Values stay below 2**53 and remain exact
    in JSON clients until the year 2255.

    Parameters
    ----------
    previous : int
        The last sequence this client signed (``0`` before the first frame).
    now_ns : int | None, default=None
        Wall clock in nanoseconds; ``None`` reads :func:`time.time_ns`.

    Returns
    -------
    int
        A positive sequence greater than ``previous``.
    """
    clock = time.time_ns() if now_ns is None else now_ns
    return max(previous + 1, clock // 1_000)


def sign_frame(
    frame: Mapping[str, Any],
    *,
    key: MessageAuthKey,
    nonce: str,
    sequence: int,
    timestamp: float | None = None,
) -> dict[str, Any]:
    """Return ``frame`` with an ``auth`` HMAC-SHA256 signature attached.

    Parameters
    ----------
    frame : Mapping[str, Any]
        JSON-serialisable Synapse frame.
    key : MessageAuthKey
        HMAC key used to sign the canonical frame.
    nonce : str
        Client-generated nonce.
    sequence : int
        Positive per-client sequence number.
    timestamp : float | None, default=None
        Wall-clock timestamp. ``None`` uses :func:`time.time`.

    Returns
    -------
    dict[str, Any]
        Signed frame containing ``auth.alg``, ``auth.kid``, ``auth.nonce``,
        ``auth.sequence``, ``auth.timestamp``, and ``auth.value``.
    """
    signed = copy.deepcopy(dict(frame))
    signed["auth"] = {
        "alg": AUTH_ALGORITHM,
        "kid": key.key_id,
        "nonce": str(nonce),
        "sequence": int(sequence),
        "timestamp": time.time() if timestamp is None else float(timestamp),
    }
    signed["auth"]["value"] = hmac.new(key.secret, canonical_frame(signed), sha256).hexdigest()
    return signed


def sign_event_frame(
    frame: Mapping[str, Any],
    *,
    key_id: str,
    private_key: Ed25519PrivateKey,
    nonce: str,
    sequence: int,
    signed_at: float | None = None,
) -> dict[str, Any]:
    """Return ``frame`` with an Ed25519 event signature attached.

    Parameters
    ----------
    frame : Mapping[str, Any]
        JSON-serialisable Synapse event frame.
    key_id : str
        Public key identifier carried as ``signature.key_id``.
    private_key : Ed25519PrivateKey
        Ed25519 private key used to sign the canonical event frame.
    nonce : str
        Client-generated replay nonce.
    sequence : int
        Positive sequence number for this signing key and sender.
    signed_at : float | None, default=None
        Wall-clock timestamp. ``None`` uses :func:`time.time`.

    Returns
    -------
    dict[str, Any]
        Signed frame containing a ``signature`` envelope.
    """
    return _sign_event_frame_profile(
        frame,
        key_id=key_id,
        private_key=private_key,
        nonce=nonce,
        sequence=sequence,
        signed_at=signed_at,
        version=EVENT_SIGNATURE_VERSION,
        domain=str(AEF_LEGACY_EVENT_DOMAIN),
    )


def sign_legacy_event_frame(
    frame: Mapping[str, Any],
    *,
    key_id: str,
    private_key: Ed25519PrivateKey,
    nonce: str,
    sequence: int,
    signed_at: float | None = None,
) -> dict[str, Any]:
    """Emit the historical v1 profile for rolling-upgrade bootstrap traffic.

    New coordination events use :func:`sign_event_frame`. Connection identity
    registration cannot negotiate a profile before admission, so it remains v1
    until a separately versioned bootstrap protocol exists.
    """
    return _sign_event_frame_profile(
        frame,
        key_id=key_id,
        private_key=private_key,
        nonce=nonce,
        sequence=sequence,
        signed_at=signed_at,
        version=LEGACY_EVENT_SIGNATURE_VERSION,
        domain=None,
    )


def _sign_event_frame_profile(
    frame: Mapping[str, Any],
    *,
    key_id: str,
    private_key: Ed25519PrivateKey,
    nonce: str,
    sequence: int,
    signed_at: float | None,
    version: int,
    domain: str | None,
) -> dict[str, Any]:
    signed = copy.deepcopy(dict(frame))
    envelope: dict[str, Any] = {
        "version": version,
        "key_id": str(key_id),
        "algorithm": EVENT_SIGNATURE_ALGORITHM,
        "nonce": str(nonce),
        "sequence": int(sequence),
        "signed_at": time.time() if signed_at is None else float(signed_at),
    }
    if domain is not None:
        envelope["domain"] = domain
    signed["signature"] = envelope
    payload = canonical_event_frame(signed)
    if domain is not None:
        payload = aef_signature_preimage(domain, payload)
    signature = private_key.sign(payload)
    signed["signature"]["value"] = base64.b64encode(signature).decode("ascii")
    return signed


def _event_admission_result(
    admission: VerificationResult | None,
) -> SignedEventVerificationResult:
    """Map a replay admission onto the signed-event result.

    An expired admission stays expired. A sequence mismatch keeps its own
    result, and every other refusal is a replay.
    """
    if admission is VerificationResult.SEQUENCE_MISMATCH:
        return SignedEventVerificationResult.SEQUENCE_MISMATCH
    if admission is VerificationResult.EXPIRED:
        return SignedEventVerificationResult.EXPIRED
    if admission is not None:
        return SignedEventVerificationResult.REPLAYED
    return SignedEventVerificationResult.VALID


def _project_scope_matches(
    frame: Mapping[str, Any],
    required_sender: str,
    required_project: str,
    allowed_projects: frozenset[str],
) -> bool:
    """Return whether ``frame`` and ``required_sender`` satisfy ``allowed_projects``."""
    frame_project = str(frame.get("project") or "")
    if required_project:
        return frame_project == required_project and required_project in allowed_projects
    sender_project = project_of(required_sender)
    if sender_project:
        if frame_project and frame_project != sender_project:
            return False
        return not allowed_projects or sender_project in allowed_projects
    if allowed_projects or frame_project:
        return bool(frame_project) and frame_project in allowed_projects
    return True


def verify_event_signature(
    frame: Mapping[str, Any],
    *,
    trust_bundle: EventSignatureTrustBundle,
    now: float,
    required_sender: str,
    required_project: str = "",
) -> SignedEventVerificationResult:
    """Verify one signed coordination event against a trust bundle.

    Parameters
    ----------
    frame : Mapping[str, Any]
        Decoded Synapse event frame.
    trust_bundle : EventSignatureTrustBundle
        Operator-managed key and replay material.
    now : float
        Current wall-clock time.
    required_sender : str
        Hub-resolved sender name expected to match ``frame.sender`` and the key
        sender binding.
    required_project : str, default=""
        Explicit project namespace expected to match ``frame.project`` and
        ``key.projects``. When empty, namespace-qualified senders derive scope
        from ``project_of(required_sender)`` (allowing omitted ``frame.project``)
        and bare senders must satisfy ``key.projects`` whenever scoped.

    Returns
    -------
    SignedEventVerificationResult
        Stable result describing success or the refusal reason.

    Notes
    -----
    The time of a signature is judged only after the signature itself. ``EXPIRED``
    therefore says that the key is the right one and came too late, or that the key
    has reached its own end; a forged signature is ``BAD_SIGNATURE`` at any time.
    """
    signature = frame.get("signature")
    if not isinstance(signature, Mapping):
        return SignedEventVerificationResult.MISSING_SIGNATURE
    key_id = str(signature.get("key_id") or "")
    key = trust_bundle.keys.get(key_id)
    if key is None:
        return SignedEventVerificationResult.UNKNOWN_KEY
    if key.revoked:
        return SignedEventVerificationResult.REVOKED_KEY
    now_float = float(now)
    if key.expires_at is not None and key.expires_at < now_float:
        return SignedEventVerificationResult.EXPIRED
    sender = str(frame.get("sender") or "")
    if sender != required_sender or not key.senders or required_sender not in key.senders:
        return SignedEventVerificationResult.SENDER_MISMATCH
    if not _project_scope_matches(frame, required_sender, required_project, key.projects):
        return SignedEventVerificationResult.PROJECT_SCOPE_MISMATCH
    if str(signature.get("algorithm") or "") != EVENT_SIGNATURE_ALGORITHM:
        return SignedEventVerificationResult.BAD_SIGNATURE
    signature_version = signature.get("version")
    if isinstance(signature_version, bool) or not isinstance(signature_version, int):
        return SignedEventVerificationResult.BAD_SIGNATURE
    if signature_version == LEGACY_EVENT_SIGNATURE_VERSION:
        if "domain" in signature:
            return SignedEventVerificationResult.INVALID_DOMAIN
        signed_payload = canonical_event_frame(frame)
    elif signature_version == EVENT_SIGNATURE_VERSION:
        if signature.get("domain") != str(AEF_LEGACY_EVENT_DOMAIN):
            return SignedEventVerificationResult.INVALID_DOMAIN
        signed_payload = aef_signature_preimage(
            AEF_LEGACY_EVENT_DOMAIN, canonical_event_frame(frame)
        )
    else:
        return SignedEventVerificationResult.BAD_SIGNATURE
    try:
        signed_at = float(signature["signed_at"])
        sequence_raw = signature["sequence"]
    except (KeyError, TypeError, ValueError):
        return SignedEventVerificationResult.BAD_SIGNATURE
    if isinstance(sequence_raw, bool) or not isinstance(sequence_raw, int) or sequence_raw < 1:
        return SignedEventVerificationResult.SEQUENCE_MISMATCH
    nonce = str(signature.get("nonce") or "")
    supplied = str(signature.get("value") or "")
    if not nonce or not supplied:
        return SignedEventVerificationResult.BAD_SIGNATURE
    from cryptography.exceptions import InvalidSignature

    try:
        decoded_signature = base64.b64decode(supplied, validate=True)
        key.verifier().verify(decoded_signature, signed_payload)
    except (InvalidSignature, ValueError):
        return SignedEventVerificationResult.BAD_SIGNATURE
    if not _timestamp_is_fresh(
        signed_at,
        now_float,
        window_seconds=trust_bundle.replay_cache.window_seconds,
        future_skew_seconds=trust_bundle.replay_cache.future_skew_seconds,
    ):
        return SignedEventVerificationResult.EXPIRED
    admission = trust_bundle.replay_cache.admit(
        key_id,
        required_sender,
        nonce,
        sequence_raw,
        timestamp=signed_at,
        now=now_float,
    )
    return _event_admission_result(admission)


def _usable_key(
    key: MessageAuthKey | None, now: float, sender: str, required_sender: str
) -> MessageAuthKey | VerificationResult:
    """Return ``key`` when it may verify a frame from ``sender`` now, else why not.

    Unknown, revoked and expired keys are refused before the sender binding is
    compared, so a frame naming a key that no longer admits reveals nothing
    about who may use it.
    """
    if key is None:
        return VerificationResult.UNKNOWN_KEY
    if key.revoked:
        return VerificationResult.REVOKED_KEY
    if key.not_after is not None and now >= key.not_after:
        return VerificationResult.EXPIRED
    if sender != required_sender or not key.senders or required_sender not in key.senders:
        return VerificationResult.SENDER_MISMATCH
    return key


def verify_frame(
    frame: Mapping[str, Any],
    *,
    keys: Mapping[str, MessageAuthKey],
    replay_cache: MessageReplayCache,
    now: float,
    required_sender: str,
) -> VerificationResult:
    """Verify one authenticated Synapse frame.

    Parameters
    ----------
    frame : Mapping[str, Any]
        Decoded Synapse frame.
    keys : Mapping[str, MessageAuthKey]
        Known HMAC keys by key id. A key whose ``not_after`` has passed is
        refused ``expired`` before any other check of the frame.
    replay_cache : MessageReplayCache
        Bounded cache that records accepted nonces and sequences.
    now : float
        Current wall-clock time.
    required_sender : str
        Hub-resolved sender name expected to match ``frame.sender`` and any key
        sender binding.

    Returns
    -------
    VerificationResult
        Stable result describing success or the refusal reason.
    """
    auth = frame.get("auth")
    if not isinstance(auth, Mapping):
        return VerificationResult.MISSING
    key_id = str(auth.get("kid") or "")
    now_float = float(now)
    key = _usable_key(keys.get(key_id), now_float, str(frame.get("sender") or ""), required_sender)
    if isinstance(key, VerificationResult):
        return key
    if str(auth.get("alg") or "") != AUTH_ALGORITHM:
        return VerificationResult.BAD_AUTHENTICATION
    try:
        timestamp = float(auth["timestamp"])
        sequence_raw = auth["sequence"]
    except (KeyError, TypeError, ValueError):
        return VerificationResult.BAD_AUTHENTICATION
    if isinstance(sequence_raw, bool) or not isinstance(sequence_raw, int) or sequence_raw < 1:
        return VerificationResult.SEQUENCE_MISMATCH
    if not _timestamp_is_fresh(
        timestamp,
        now_float,
        window_seconds=replay_cache.window_seconds,
        future_skew_seconds=replay_cache.future_skew_seconds,
    ):
        return VerificationResult.EXPIRED
    nonce = str(auth.get("nonce") or "")
    supplied = str(auth.get("value") or "")
    if not nonce or not supplied:
        return VerificationResult.BAD_AUTHENTICATION
    expected = hmac.new(key.secret, canonical_frame(frame), sha256).hexdigest()
    if not hmac.compare_digest(expected, supplied):
        return VerificationResult.BAD_AUTHENTICATION
    admission = replay_cache.admit(
        key_id,
        required_sender,
        nonce,
        sequence_raw,
        timestamp=timestamp,
        now=now_float,
    )
    if admission is not None:
        return admission
    return VerificationResult.OK
