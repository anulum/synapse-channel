# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — unified context-bound AES-256-GCM field envelope (anulum.aead-envelope.v2)
"""Context- and entity-bound AES-256-GCM envelopes with mandatory ``kid`` and overlap rings.

Implements the ``anulum.aead-envelope.v2`` wire and storage contract:

- Strict ASCII representation ``v2:<kid>:<b64>`` using unpadded RFC 4648 §5
  URL-safe Base64 over ``nonce (12 B) || ciphertext (0..N B) || tag (16 B)``.
- Canonical 6-field length-prefixed binary AAD binding ``service``,
  ``purpose``, ``tenant_id``, ``entity_id``, ``kid``, and version byte ``0x02``.
  Empty, blank, or NUL-bearing context fields (including ``tenant_id``) are
  always refused fail-closed.
- Key-ring lifecycle (``current``, ``previous``, ``retired``) with strict
  ``kid``-indexed dispatch, ``needs_rewrap`` signaling, fail-closed retirement,
  and RFC 5869 HKDF-SHA256 purpose-key derivation.
- Zero public ``nonce=`` parameter on :func:`seal`: nonces are drawn solely
  from the OS CSPRNG (:func:`os.urandom`), guarded by optional durable per-``kid``
  counters (:mod:`~synapse_channel.core.aead_envelope_counter`).

Importing this module never requires the optional ``cryptography`` dependency:
AES-256-GCM is loaded lazily through :func:`~synapse_channel.core.at_rest_format.require_aes_gcm`.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import struct
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal

from synapse_channel.core.aead_envelope_counter import (
    AEAD_V2_HARD_SEAL_LIMIT,
    AEAD_V2_SOFT_ALERT_LIMIT,
    AeadKeyExhaustedError,
    AeadUsageCounter,
)
from synapse_channel.core.at_rest_format import KEY_BYTES, NONCE_BYTES, require_aes_gcm
from synapse_channel.core.at_rest_keys import write_owner_only
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.protocol import loads_document

logger = logging.getLogger("synapse.aead_envelope")

AEAD_ENVELOPE_SCHEMA: Final[str] = "anulum.aead-envelope.v2"
"""Contract schema identifier for version-2 context-bound AEAD envelopes."""

AEAD_KEY_RING_SCHEMA: Final[str] = "synapse-aead-keyring.v2"
"""On-disk JSON schema identifier for owner-only AEAD key ring files."""

AEAD_ENVELOPE_PREFIX: Final[str] = "v2:"
"""Mandatory ASCII prefix for version-2 envelopes."""

AEAD_ENVELOPE_VERSION_BYTE: Final[bytes] = b"\x02"
"""Version byte authenticated at the tail of canonical ``AAD_v2``."""

AEAD_AAD_DOMAIN_V2: Final[bytes] = b"ANULUM:AEAD-ENVELOPE:v2\x00"
"""Domain separation prefix for canonical 6-field ``AAD_v2``."""

AEAD_KEY_DERIVE_DOMAIN_V2: Final[bytes] = b"ANULUM:KEY-DERIVE:v2\x00"
"""Domain separation prefix for RFC 5869 HKDF-SHA256 purpose-key derivation."""

AEAD_TAG_BYTES: Final[int] = 16
"""AES-256-GCM authentication tag length in bytes."""

AEAD_MIN_DECODED_BYTES: Final[int] = NONCE_BYTES + AEAD_TAG_BYTES
"""Minimum decoded byte length (12-byte nonce + 16-byte tag)."""

AEAD_KID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._-]{1,64}$", re.ASCII)
"""Strict ASCII pattern accepted for key identifiers (no colons, whitespace, or NUL)."""

HUB_CELL_SERVICE_PREFIX: Final[str] = "synapse-hub:"
"""Normative ``service`` prefix carrying a hub ``cell_id`` inside ``AAD_v2``."""

HUB_CELL_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._-]{1,64}$", re.ASCII)
"""Strict ASCII pattern accepted for hub cell identifiers (no colons, whitespace, or NUL)."""

AeadKeyState = Literal["current", "previous", "retired"]
_VALID_KEY_STATES: Final[frozenset[str]] = frozenset({"current", "previous", "retired"})

__all__ = [
    "AEAD_AAD_DOMAIN_V2",
    "AEAD_ENVELOPE_PREFIX",
    "AEAD_ENVELOPE_SCHEMA",
    "AEAD_ENVELOPE_VERSION_BYTE",
    "AEAD_KEY_DERIVE_DOMAIN_V2",
    "AEAD_KEY_RING_SCHEMA",
    "AEAD_KID_PATTERN",
    "AEAD_MIN_DECODED_BYTES",
    "AEAD_TAG_BYTES",
    "AEAD_V2_HARD_SEAL_LIMIT",
    "AEAD_V2_SOFT_ALERT_LIMIT",
    "HUB_CELL_ID_PATTERN",
    "HUB_CELL_SERVICE_PREFIX",
    "AeadAuthenticationError",
    "AeadContext",
    "AeadEnvelopeError",
    "AeadEnvelopeFormatError",
    "AeadKeyEntry",
    "AeadKeyExhaustedError",
    "AeadKeyRetiredError",
    "AeadKeyRing",
    "AeadKeyRingError",
    "AeadKeyState",
    "UnsealResult",
    "build_aad_v2",
    "derive_purpose_key",
    "hkdf_sha256",
    "hub_cell_service",
    "init_key_ring_file",
    "load_key_ring_file",
    "retire_key_in_ring_file",
    "rotate_key_ring_file",
    "seal",
    "unseal",
    "verify_hub_cell_service",
]


class AeadEnvelopeError(SynapseError, ValueError):
    """Base error for ``anulum.aead-envelope.v2`` failures."""

    code = "aead_envelope"


class AeadEnvelopeFormatError(AeadEnvelopeError):
    """Raised when an envelope, ``kid``, or AAD context field is malformed."""

    code = "aead_envelope_format"


class AeadAuthenticationError(AeadEnvelopeError):
    """Raised when AES-256-GCM authentication fails (tampered envelope or wrong AAD/key)."""

    code = "aead_authentication_failed"


class AeadKeyRingError(AeadEnvelopeError):
    """Raised when a key ring violates invariants, cannot be loaded, or lacks ``kid``."""

    code = "aead_key_ring"


class AeadKeyRetiredError(AeadKeyRingError):
    """Raised when ``unseal`` is asked to decrypt an envelope sealed under a retired ``kid``."""

    code = "aead_key_retired"


def _validate_context_field(name: str, value: str) -> bytes:
    """Validate one non-empty, NUL-free UTF-8 context field and return its UTF-8 bytes."""
    if not isinstance(value, str) or not value or not value.strip() or "\x00" in value:
        raise AeadEnvelopeFormatError(
            f"AEAD context field {name!r} must be a non-empty, NUL-free string"
        )
    try:
        return value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise AeadEnvelopeFormatError(f"AEAD context field {name!r} is not valid UTF-8") from exc


def _validate_kid(kid: str) -> bytes:
    """Validate ``kid`` against ``^[A-Za-z0-9._-]{1,64}$`` and return ASCII bytes."""
    if not isinstance(kid, str) or AEAD_KID_PATTERN.fullmatch(kid) is None:
        raise AeadEnvelopeFormatError(
            "AEAD key identifier must match ^[A-Za-z0-9._-]{1,64}$ (ASCII only)"
        )
    return kid.encode("ascii")


def hub_cell_service(cell_id: str) -> str:
    """Derive the normative ``service`` value ``synapse-hub:<cell_id>`` for a hub cell.

    ``cell_id`` must come from authoritative local store metadata (such as
    ``store_format``) and is never parsed back out of a ``service`` string.

    Parameters
    ----------
    cell_id : str
        Authoritative hub cell identifier matching ``^[A-Za-z0-9._-]{1,64}$``.

    Returns
    -------
    str
        Canonical ``service`` carrier string ``synapse-hub:<cell_id>``.

    Raises
    ------
    AeadEnvelopeFormatError
        When ``cell_id`` is empty, non-ASCII, contains a colon/whitespace/NUL,
        or exceeds 64 characters.
    """
    if not isinstance(cell_id, str) or HUB_CELL_ID_PATTERN.fullmatch(cell_id) is None:
        raise AeadEnvelopeFormatError(
            "hub cell identifier must match ^[A-Za-z0-9._-]{1,64}$ (ASCII only)"
        )
    return f"{HUB_CELL_SERVICE_PREFIX}{cell_id}"


def verify_hub_cell_service(service: str, *, expected_cell_id: str) -> None:
    """Verify ``service`` against the expected hub cell without parsing ``service``.

    Computes the canonical carrier forward from ``expected_cell_id`` via
    :func:`hub_cell_service` and compares it in constant time. Callers never
    extract or trust a ``cell_id`` parsed out of ``service``.

    Parameters
    ----------
    service : str
        Candidate ``service`` field carried by a ring or context.
    expected_cell_id : str
        Authoritative ``cell_id`` read from local store metadata.

    Raises
    ------
    AeadEnvelopeFormatError
        When ``service`` or ``expected_cell_id`` is malformed.
    AeadAuthenticationError
        When ``service`` does not match ``hub_cell_service(expected_cell_id)``.
    """
    service_bytes = _validate_context_field("service", service)
    expected_bytes = hub_cell_service(expected_cell_id).encode("utf-8")
    if not hmac.compare_digest(service_bytes, expected_bytes):
        raise AeadAuthenticationError(
            f"AEAD service {service!r} does not match expected hub cell {expected_cell_id!r}"
        )


def _u32_field(encoded: bytes) -> bytes:
    """Prefix ``encoded`` with its unsigned 32-bit big-endian byte length."""
    return struct.pack(">I", len(encoded)) + encoded


@dataclass(frozen=True)
class AeadContext:
    """Context fields authenticated in ``AAD_v2`` for every seal and unseal.

    All four fields are mandatory, non-empty, non-blank, and free of NUL bytes.
    Single-tenant services must pass an explicit literal scope such as
    ``"single-tenant:remanentia-portal"``, never ``""``.
    """

    service: str
    purpose: str
    tenant_id: str
    entity_id: str

    def __post_init__(self) -> None:
        """Validate all four context fields eagerly at construction."""
        _validate_context_field("service", self.service)
        _validate_context_field("purpose", self.purpose)
        _validate_context_field("tenant_id", self.tenant_id)
        _validate_context_field("entity_id", self.entity_id)


@dataclass(frozen=True)
class AeadKeyEntry:
    """One key entry inside an :class:`AeadKeyRing`."""

    kid: str
    state: AeadKeyState
    key: bytes | None = None

    def __post_init__(self) -> None:
        """Validate ``kid``, ``state``, and key-material invariants."""
        _validate_kid(self.kid)
        if self.state not in _VALID_KEY_STATES:
            raise AeadKeyRingError(f"invalid AEAD key state for {self.kid!r}: {self.state!r}")
        if self.state == "retired":
            if self.key is not None:
                raise AeadKeyRingError(
                    f"retired AEAD key {self.kid!r} must not retain raw key bytes"
                )
        else:
            if not isinstance(self.key, bytes) or len(self.key) != KEY_BYTES:
                raise AeadKeyRingError(
                    f"active/previous AEAD key {self.kid!r} must hold exactly {KEY_BYTES} bytes"
                )


@dataclass(frozen=True)
class UnsealResult:
    """Authenticated plaintext and rotation metadata returned by :func:`unseal`."""

    plaintext: bytes
    kid: str
    needs_rewrap: bool


class AeadKeyRing:
    """Validated key ring scoped to one ``(service, purpose)`` pair.

    Enforces exactly one ``current`` key, zero or more ``previous`` keys
    (unseal-only, signaling ``needs_rewrap=True``), and zero or more
    ``retired`` keys (explicitly refused naming ``kid``).
    """

    def __init__(
        self,
        *,
        service: str,
        purpose: str,
        entries: Sequence[AeadKeyEntry],
    ) -> None:
        _validate_context_field("service", service)
        _validate_context_field("purpose", purpose)
        by_kid: dict[str, AeadKeyEntry] = {}
        key_bytes_by_kid: dict[str, bytes] = {}
        current_kids: list[str] = []
        for entry in entries:
            if entry.kid in by_kid:
                raise AeadKeyRingError(f"duplicate kid in AEAD key ring: {entry.kid!r}")
            by_kid[entry.kid] = entry
            if entry.key is not None:
                key_bytes_by_kid[entry.kid] = entry.key
            if entry.state == "current":
                current_kids.append(entry.kid)
        if len(current_kids) != 1:
            raise AeadKeyRingError(
                f"AEAD key ring must contain exactly one 'current' key, found {len(current_kids)}"
            )
        self._service = service
        self._purpose = purpose
        self._entries = by_kid
        self._key_bytes = key_bytes_by_kid
        self._current_kid = current_kids[0]

    @property
    def service(self) -> str:
        """Return the service scope bound to this ring."""
        return self._service

    @property
    def purpose(self) -> str:
        """Return the purpose scope bound to this ring."""
        return self._purpose

    @property
    def current_kid(self) -> str:
        """Return the active sealing key identifier."""
        return self._current_kid

    @property
    def entries(self) -> tuple[AeadKeyEntry, ...]:
        """Return all entries in insertion order."""
        return tuple(self._entries.values())

    def current_entry(self) -> AeadKeyEntry:
        """Return the single ``current`` :class:`AeadKeyEntry`."""
        return self._entries[self._current_kid]

    def key_bytes_for(self, kid: str) -> bytes:
        """Return the validated 32-byte key material for non-retired ``kid``."""
        return self._key_bytes[kid]

    def get(self, kid: str) -> AeadKeyEntry | None:
        """Return the entry for ``kid``, or ``None`` if absent."""
        return self._entries.get(kid)

    def rotate(self, new_kid: str, new_key: bytes) -> AeadKeyRing:
        """Return a new ring with ``new_kid`` as ``current`` and the old ``current`` demoted."""
        _validate_kid(new_kid)
        if new_kid in self._entries:
            raise AeadKeyRingError(f"cannot rotate to existing kid {new_kid!r}")
        updated: list[AeadKeyEntry] = []
        for entry in self._entries.values():
            if entry.state == "current":
                updated.append(AeadKeyEntry(kid=entry.kid, state="previous", key=entry.key))
            else:
                updated.append(entry)
        updated.append(AeadKeyEntry(kid=new_kid, state="current", key=bytes(new_key)))
        return AeadKeyRing(service=self._service, purpose=self._purpose, entries=updated)

    def retire(self, kid: str) -> AeadKeyRing:
        """Return a new ring with ``kid`` retired and its key material removed."""
        target = self._entries.get(kid)
        if target is None:
            raise AeadKeyRingError(f"unknown AEAD key identifier: {kid!r}")
        if target.state == "current":
            raise AeadKeyRingError(
                f"cannot retire current AEAD key {kid!r}; rotate to a new current key first"
            )
        updated = [
            AeadKeyEntry(kid=entry.kid, state="retired", key=None) if entry.kid == kid else entry
            for entry in self._entries.values()
        ]
        return AeadKeyRing(service=self._service, purpose=self._purpose, entries=updated)

    def to_dict(self) -> dict[str, Any]:
        """Serialise this ring to the ``synapse-aead-keyring.v2`` JSON mapping."""
        serialised: list[dict[str, str]] = []
        for entry in self._entries.values():
            item: dict[str, str] = {"kid": entry.kid, "state": entry.state}
            if entry.key is not None:
                item["key_b64"] = _encode_unpadded_b64(entry.key)
            serialised.append(item)
        return {
            "schema": AEAD_KEY_RING_SCHEMA,
            "service": self._service,
            "purpose": self._purpose,
            "current_kid": self._current_kid,
            "keys": serialised,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> AeadKeyRing:
        """Parse and validate a ``synapse-aead-keyring.v2`` JSON mapping."""
        if not isinstance(raw, Mapping) or raw.get("schema") != AEAD_KEY_RING_SCHEMA:
            raise AeadKeyRingError("not a synapse-aead-keyring.v2 document")
        service = raw.get("service")
        purpose = raw.get("purpose")
        keys = raw.get("keys")
        if (
            not isinstance(service, str)
            or not isinstance(purpose, str)
            or not isinstance(keys, list)
        ):
            raise AeadKeyRingError("malformed synapse-aead-keyring.v2 header")
        entries: list[AeadKeyEntry] = []
        for item in keys:
            entries.append(_parse_ring_entry(item))
        ring = cls(service=service, purpose=purpose, entries=entries)
        declared_current = raw.get("current_kid")
        if declared_current != ring.current_kid:
            raise AeadKeyRingError(
                f"current_kid {declared_current!r} disagrees with active entry {ring.current_kid!r}"
            )
        return ring


def _parse_ring_entry(item: object) -> AeadKeyEntry:
    """Parse one key entry mapping from a serialised ring document."""
    if not isinstance(item, Mapping):
        raise AeadKeyRingError("malformed entry in AEAD key ring")
    kid = item.get("kid")
    state = item.get("state")
    if not isinstance(kid, str) or not isinstance(state, str):
        raise AeadKeyRingError("AEAD key ring entry requires string kid and state")
    if state == "retired":
        if "key_b64" in item:
            raise AeadKeyRingError(f"retired AEAD key {kid!r} must not store key_b64")
        return AeadKeyEntry(kid=kid, state="retired", key=None)
    if state == "current":
        entry_state: AeadKeyState = "current"
    elif state == "previous":
        entry_state = "previous"
    else:
        raise AeadKeyRingError(f"invalid AEAD key state for {kid!r}: {state!r}")
    key_b64 = item.get("key_b64")
    if not isinstance(key_b64, str):
        raise AeadKeyRingError(f"AEAD key {kid!r} is missing key_b64")
    key_bytes = _decode_unpadded_b64(key_b64, field="key_b64")
    return AeadKeyEntry(kid=kid, state=entry_state, key=key_bytes)


def build_aad_v2(context: AeadContext, kid: str) -> bytes:
    """Build canonical length-prefixed binary ``AAD_v2`` over 6 explicit fields."""
    service_b = _validate_context_field("service", context.service)
    purpose_b = _validate_context_field("purpose", context.purpose)
    tenant_b = _validate_context_field("tenant_id", context.tenant_id)
    entity_b = _validate_context_field("entity_id", context.entity_id)
    kid_b = _validate_kid(kid)
    return (
        AEAD_AAD_DOMAIN_V2
        + _u32_field(service_b)
        + _u32_field(purpose_b)
        + _u32_field(tenant_b)
        + _u32_field(entity_b)
        + _u32_field(kid_b)
        + AEAD_ENVELOPE_VERSION_BYTE
    )


def hkdf_sha256(ikm: bytes, *, length: int, info: bytes = b"", salt: bytes = b"") -> bytes:
    """Derive ``length`` bytes with standard RFC 5869 HKDF-SHA256."""
    if not isinstance(ikm, bytes) or not ikm:
        raise AeadEnvelopeFormatError("HKDF input keying material must be non-empty bytes")
    hash_len = hashlib.sha256().digest_size
    if isinstance(length, bool) or length < 1 or length > 255 * hash_len:
        raise AeadEnvelopeFormatError(f"HKDF output length must be in 1..{255 * hash_len}")
    actual_salt = salt if salt else (b"\x00" * hash_len)
    prk = hmac.new(actual_salt, ikm, hashlib.sha256).digest()
    okm = bytearray()
    previous = b""
    counter = 1
    while len(okm) < length:
        previous = hmac.new(prk, previous + info + bytes([counter]), hashlib.sha256).digest()
        okm.extend(previous)
        counter += 1
    return bytes(okm[:length])


def derive_purpose_key(
    root_key: bytes,
    *,
    service: str,
    purpose: str,
    kid: str,
    salt: bytes = b"",
) -> bytes:
    """Derive a domain-separated 32-byte AES-256-GCM key via RFC 5869 HKDF-SHA256."""
    if not isinstance(root_key, bytes) or len(root_key) < KEY_BYTES:
        raise AeadKeyRingError(f"root key must be at least {KEY_BYTES} bytes")
    info = (
        AEAD_KEY_DERIVE_DOMAIN_V2
        + _u32_field(_validate_context_field("service", service))
        + _u32_field(_validate_context_field("purpose", purpose))
        + _u32_field(_validate_kid(kid))
    )
    return hkdf_sha256(root_key, length=KEY_BYTES, info=info, salt=salt)


def _encode_unpadded_b64(data: bytes) -> str:
    """Encode ``data`` as strict RFC 4648 §5 unpadded URL-safe Base64 ASCII."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _decode_unpadded_b64(encoded: str, *, field: str) -> bytes:
    """Decode strict unpadded URL-safe Base64, refusing padding, space, and non-canonical bits."""
    if not encoded or "=" in encoded or any(ch.isspace() for ch in encoded):
        raise AeadEnvelopeFormatError(f"AEAD {field} must be strict unpadded URL-safe base64")
    if any(ord(ch) > 127 or ch in "+/" for ch in encoded):
        raise AeadEnvelopeFormatError(f"AEAD {field} contains invalid URL-safe base64 characters")
    padded = encoded + "=" * (-len(encoded) % 4)
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (binascii.Error, ValueError) as exc:
        raise AeadEnvelopeFormatError(f"AEAD {field} is not valid URL-safe base64") from exc
    if _encode_unpadded_b64(decoded) != encoded:
        raise AeadEnvelopeFormatError(f"AEAD {field} is not canonical unpadded URL-safe base64")
    return decoded


def _require_ring_matches_context(ring: AeadKeyRing, context: AeadContext) -> None:
    """Refuse sealing or unsealing when ``ring`` is scoped to a different service or purpose."""
    if ring.service != context.service or ring.purpose != context.purpose:
        raise AeadKeyRingError(
            f"AEAD key ring scope ({ring.service!r}, {ring.purpose!r}) "
            f"does not match context ({context.service!r}, {context.purpose!r})"
        )


def _invalid_tag_type() -> type[Exception]:
    """Return ``cryptography``'s ``InvalidTag`` exception class lazily."""
    from cryptography.exceptions import InvalidTag

    return InvalidTag


def seal(
    plaintext: bytes,
    *,
    context: AeadContext,
    ring: AeadKeyRing,
    counter: AeadUsageCounter | None = None,
    hard_limit: int = AEAD_V2_HARD_SEAL_LIMIT,
    soft_limit: int = AEAD_V2_SOFT_ALERT_LIMIT,
) -> str:
    """Encrypt ``plaintext`` into a canonical ``v2:<kid>:<b64>`` AES-256-GCM envelope.

    Nonces are always generated internally from :func:`os.urandom`; no public
    ``nonce=`` parameter exists. When ``counter`` is supplied, the invocation
    is reserved atomically before drawing a nonce or encrypting.
    """
    if not isinstance(plaintext, bytes):
        raise AeadEnvelopeFormatError("AEAD plaintext must be bytes")
    _require_ring_matches_context(ring, context)
    entry = ring.current_entry()
    key = ring.key_bytes_for(entry.kid)
    if counter is not None:
        reservation = counter.reserve_seal(
            entry.kid,
            hard_limit=hard_limit,
            soft_limit=soft_limit,
        )
        if reservation.soft_alert:
            logger.warning(
                "AEAD key %s has reached %d of %d seals; rotate key ring soon",
                entry.kid,
                reservation.count,
                hard_limit,
            )
    aad = build_aad_v2(context, entry.kid)
    nonce = os.urandom(NONCE_BYTES)
    ciphertext_and_tag = require_aes_gcm()(key).encrypt(nonce, plaintext, aad)
    return f"{AEAD_ENVELOPE_PREFIX}{entry.kid}:{_encode_unpadded_b64(nonce + ciphertext_and_tag)}"


def _decode_envelope_text(envelope: str | bytes) -> str:
    """Normalise an incoming ``str`` or ASCII ``bytes`` envelope without trimming whitespace."""
    if isinstance(envelope, bytes):
        try:
            return envelope.decode("ascii")
        except UnicodeDecodeError as exc:
            raise AeadEnvelopeFormatError("binary AEAD envelope must be valid ASCII") from exc
    if isinstance(envelope, str):
        return envelope
    raise AeadEnvelopeFormatError("AEAD envelope must be str or bytes")


def unseal(
    envelope: str | bytes,
    *,
    context: AeadContext,
    ring: AeadKeyRing,
    allow_legacy_v1: bool = False,
    legacy_unsealer: Callable[[str | bytes, AeadContext], bytes] | None = None,
) -> UnsealResult:
    """Authenticate and decrypt a ``v2:<kid>:<b64>`` envelope using strict ``kid`` dispatch."""
    _require_ring_matches_context(ring, context)
    text = _decode_envelope_text(envelope)
    if not text.startswith(AEAD_ENVELOPE_PREFIX):
        if allow_legacy_v1 and legacy_unsealer is not None:
            return UnsealResult(
                plaintext=legacy_unsealer(envelope, context),
                kid="legacy-v1",
                needs_rewrap=True,
            )
        raise AeadEnvelopeFormatError(
            "expected 'v2:<kid>:<b64>' envelope (unprefixed plaintext pass-through is forbidden)"
        )
    parts = text.split(":")
    if len(parts) != 3:
        raise AeadEnvelopeFormatError("AEAD envelope must have exactly three ':'-delimited fields")
    _prefix, kid, b64_payload = parts
    _validate_kid(kid)
    raw = _decode_unpadded_b64(b64_payload, field="payload")
    if len(raw) < AEAD_MIN_DECODED_BYTES:
        raise AeadEnvelopeFormatError(
            f"AEAD envelope payload too short: need at least {AEAD_MIN_DECODED_BYTES} bytes"
        )
    entry = ring.get(kid)
    if entry is None:
        raise AeadKeyRingError(f"unknown AEAD key identifier in envelope: {kid!r}")
    if entry.state == "retired":
        raise AeadKeyRetiredError(f"AEAD key identifier {kid!r} is retired and cannot unseal")
    key = ring.key_bytes_for(kid)
    aad = build_aad_v2(context, kid)
    nonce = raw[:NONCE_BYTES]
    ciphertext_and_tag = raw[NONCE_BYTES:]
    try:
        plaintext = require_aes_gcm()(key).decrypt(nonce, ciphertext_and_tag, aad)
    except _invalid_tag_type() as exc:
        raise AeadAuthenticationError(
            f"AEAD authentication failed for key {kid!r} (tampered envelope or mismatched context)"
        ) from exc
    return UnsealResult(
        plaintext=plaintext,
        kid=kid,
        needs_rewrap=(entry.state == "previous"),
    )


def _serialise_ring_bytes(ring: AeadKeyRing) -> bytes:
    """Return deterministic newline-terminated UTF-8 JSON bytes for ``ring``."""
    rendered = json.dumps(ring.to_dict(), ensure_ascii=True, indent=2, sort_keys=True)
    return rendered.encode("utf-8") + b"\n"


def init_key_ring_file(
    path: str | Path,
    *,
    service: str,
    purpose: str,
    kid: str,
) -> AeadKeyRing:
    """Create a new owner-only ``0600`` key ring file, refusing to overwrite an existing file."""
    from synapse_channel.core.secure_path import apply_owner_only_file

    target = Path(path)
    ring = AeadKeyRing(
        service=service,
        purpose=purpose,
        entries=(AeadKeyEntry(kid=kid, state="current", key=secrets.token_bytes(KEY_BYTES)),),
    )
    payload = _serialise_ring_bytes(ring)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"refusing to overwrite existing AEAD key ring: {target}")
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    apply_owner_only_file(target)
    return ring


def load_key_ring_file(path: str | Path) -> AeadKeyRing:
    """Load an owner-only key ring file, refusing symlinks and loose permissions."""
    from synapse_channel.core.secure_path import SecurePathError, read_owner_only_file_bytes

    target = Path(path)
    try:
        raw_bytes = read_owner_only_file_bytes(target, purpose="AEAD key ring file")
    except SecurePathError as exc:
        reason = str(exc)
        if "symbolic link" in reason or "symlink" in reason:
            raise AeadKeyRingError(f"AEAD key ring must not be a symlink: {target}") from exc
        raise AeadKeyRingError(f"cannot load AEAD key ring {target}: {reason}") from exc
    try:
        parsed: Any = loads_document(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AeadKeyRingError(f"malformed JSON in AEAD key ring {target}") from exc
    return AeadKeyRing.from_dict(parsed)


def rotate_key_ring_file(path: str | Path, *, new_kid: str) -> AeadKeyRing:
    """Rotate an existing owner-only key ring file to a fresh random ``new_kid`` atomically."""
    target = Path(path)
    ring = load_key_ring_file(target)
    rotated = ring.rotate(new_kid, secrets.token_bytes(KEY_BYTES))
    write_owner_only(target, _serialise_ring_bytes(rotated))
    return rotated


def retire_key_in_ring_file(path: str | Path, *, kid: str) -> AeadKeyRing:
    """Retire ``kid`` in an existing key ring file, scrubbing its key bytes atomically."""
    target = Path(path)
    ring = load_key_ring_file(target)
    retired = ring.retire(kid)
    write_owner_only(target, _serialise_ring_bytes(retired))
    return retired
