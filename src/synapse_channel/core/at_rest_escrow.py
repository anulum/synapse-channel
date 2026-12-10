# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — threshold key escrow and recovery for at-rest and row-MAC keys
r"""Threshold (Shamir) escrow with SHA-256 share digests and key-fingerprint integrity.

Lost-key recovery is impossible by design unless the operator planned for it.
This module splits a 32-byte at-rest data key or event-row MAC key into ``n``
shares with threshold ``k`` using Shamir secret sharing over GF(2^8). Any ``k``
shares reconstruct the key; fewer than ``k`` reveal nothing.

Version-2 shares record standard SHA-256 integrity proofs at split time:

- ``key_fingerprint_sha256`` binds ``group_id``, ``key_kind``, canonical
  ``key_meta`` (including ``kid`` and ``since_seq`` for ``row_mac_key``), and
  the secret key bytes under domain ``SYNAPSE-CHANNEL:ESCROW-KEY-FP:v2\\x00`` so
  recovery verifies both the reconstructed key and its metadata before writing
  any output file. Out-of-band ``expected_key_fingerprint`` compares against
  this printed v2 fingerprint for v2 shares.
- ``share_digest_sha256`` binds ``group_id``, ``key_kind``, canonical
  ``key_meta``, ``index``, ``threshold``, ``share_count``,
  ``key_fingerprint_sha256``, and the share payload under domain
  ``SYNAPSE-CHANNEL:ESCROW-SHARE:v2\\x00`` so a single-bit flip or metadata
  edit in any share is refused naming its share index before Lagrange
  interpolation runs.
- A non-secret operator manifest (``escrow-manifest.json``) records all share
  digests and the key fingerprint and should be stored apart from share custody
  so tampering both payload and self-digest in a share file is detected
  immediately.

Legacy version-1 shares carry no integrity digests and are refused by default
unless recovery explicitly passes ``allow_unverified_v1=True`` together with
the out-of-band raw SHA-256 ``expected_key_fingerprint``.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import struct
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from synapse_channel.core.at_rest_format import KEY_BYTES
from synapse_channel.core.at_rest_keys import _write_new_key_file, check_key_file, load_key_file
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.event_row_mac import RowMacRing, load_row_mac_key
from synapse_channel.core.protocol import loads_document

logger = logging.getLogger("synapse.at_rest_escrow")

ESCROW_SHARE_SCHEMA_V1: Final[str] = "synapse-at-rest-escrow-share.v1"
"""Legacy version-1 share schema without per-share digests or key fingerprints."""

ESCROW_SHARE_SCHEMA: Final[str] = "synapse-at-rest-escrow-share.v2"
"""Schema marker for one integrity-protected version-2 threshold escrow share."""

ESCROW_MANIFEST_SCHEMA: Final[str] = "synapse-at-rest-escrow-manifest.v2"
"""Schema marker for the non-secret operator escrow manifest."""

ESCROW_MANIFEST_FILENAME: Final[str] = "escrow-manifest.json"
"""Default filename for the non-secret manifest written beside share files."""

ESCROW_KEY_KIND_AT_REST_DEK: Final[Literal["at_rest_dek"]] = "at_rest_dek"
"""Key kind identifying a raw 32-byte at-rest encryption data key."""

ESCROW_KEY_KIND_ROW_MAC_KEY: Final[Literal["row_mac_key"]] = "row_mac_key"
"""Key kind identifying a 32-byte event-row MAC key (``<db>.rowmac.key``)."""

ESCROW_KEY_FP_DOMAIN_V2: Final[bytes] = b"SYNAPSE-CHANNEL:ESCROW-KEY-FP:v2\x00"
"""Domain separator for group- and kind-bound SHA-256 key fingerprints."""

ESCROW_SHARE_DIGEST_DOMAIN_V2: Final[bytes] = b"SYNAPSE-CHANNEL:ESCROW-SHARE:v2\x00"
"""Domain separator for per-share SHA-256 integrity digests."""

EscrowKeyKind = Literal["at_rest_dek", "row_mac_key"]
_VALID_KEY_KINDS: Final[frozenset[str]] = frozenset(
    {ESCROW_KEY_KIND_AT_REST_DEK, ESCROW_KEY_KIND_ROW_MAC_KEY}
)
_SHA256_HEX_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{64}$", re.ASCII)
_ROW_MAC_V1_HEADER: Final[str] = "synapse-row-mac-v1"

# AES field polynomial x^8 + x^4 + x^3 + x + 1 (0x11b), standard for AES GF(2^8).
_GF_MOD = 0x11B
_GF_ORDER = 256


class EscrowIntegrityError(SynapseError, ValueError):
    """Raised when escrow shares or manifests fail integrity or legacy-opt-in verification."""

    code = "escrow_integrity"


def _u32_bytes(data: bytes) -> bytes:
    """Prefix raw bytes with an unsigned 32-bit big-endian length."""
    return struct.pack(">I", len(data)) + data


def _u32_utf8(value: str) -> bytes:
    """Encode ``value`` as UTF-8 with an unsigned 32-bit big-endian length prefix."""
    return _u32_bytes(value.encode("utf-8"))


def _canonical_key_meta_bytes(key_kind: EscrowKeyKind, key_meta: Mapping[str, Any] | None) -> bytes:
    """Encode validated ``key_meta`` as deterministic sorted-key ASCII JSON bytes."""
    normalised = _normalise_key_meta(key_kind, key_meta)
    return json.dumps(normalised, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _validate_sha256_hex(value: object, *, label: str) -> str:
    """Return ``value`` if it is a 64-character lowercase hex SHA-256 digest."""
    if not isinstance(value, str) or _SHA256_HEX_RE.fullmatch(value) is None:
        raise EscrowIntegrityError(f"{label} must be 64 lowercase hexadecimal characters")
    return value


def _normalise_key_kind(value: object) -> EscrowKeyKind:
    """Validate and narrow ``key_kind`` to a supported escrow key kind."""
    if value == ESCROW_KEY_KIND_AT_REST_DEK:
        return "at_rest_dek"
    if value == ESCROW_KEY_KIND_ROW_MAC_KEY:
        return "row_mac_key"
    raise EscrowIntegrityError(f"unsupported escrow key_kind: {value!r}")


def _normalise_key_meta(
    key_kind: EscrowKeyKind, key_meta: Mapping[str, Any] | None
) -> dict[str, Any]:
    """Validate non-secret key metadata associated with ``key_kind``."""
    meta = dict(key_meta) if key_meta is not None else {}
    if key_kind == "at_rest_dek":
        if meta:
            raise EscrowIntegrityError("at_rest_dek escrow shares do not accept non-empty key_meta")
        return {}
    kid = meta.get("kid")
    since_seq = meta.get("since_seq")
    if not isinstance(kid, str) or not kid.strip():
        raise EscrowIntegrityError("row_mac_key key_meta requires a non-empty string 'kid'")
    if isinstance(since_seq, bool) or not isinstance(since_seq, int) or since_seq < 0:
        raise EscrowIntegrityError(
            "row_mac_key key_meta requires a non-negative integer 'since_seq'"
        )
    if set(meta) != {"kid", "since_seq"}:
        raise EscrowIntegrityError("row_mac_key key_meta may only contain 'kid' and 'since_seq'")
    return {"kid": kid, "since_seq": int(since_seq)}


def compute_escrow_key_fingerprint(
    group_id: str,
    key_kind: EscrowKeyKind,
    data_key: bytes,
    *,
    key_meta: Mapping[str, Any] | None = None,
) -> str:
    """Return the domain-separated, group-, kind-, and metadata-bound SHA-256 fingerprint."""
    if not group_id:
        raise EscrowIntegrityError("escrow group_id must not be empty")
    kind = _normalise_key_kind(key_kind)
    if len(data_key) != KEY_BYTES:
        raise EscrowIntegrityError(f"data key must be {KEY_BYTES} bytes, got {len(data_key)}")
    meta_bytes = _canonical_key_meta_bytes(kind, key_meta)
    material = (
        ESCROW_KEY_FP_DOMAIN_V2
        + _u32_utf8(group_id)
        + _u32_utf8(kind)
        + _u32_bytes(meta_bytes)
        + data_key
    )
    return hashlib.sha256(material).hexdigest()


def compute_escrow_share_digest(
    *,
    group_id: str,
    key_kind: EscrowKeyKind,
    key_meta: Mapping[str, Any] | None = None,
    index: int,
    threshold: int,
    share_count: int,
    key_fingerprint_sha256: str,
    payload: bytes,
) -> str:
    """Return the domain-separated SHA-256 integrity digest of one v2 escrow share."""
    if not group_id:
        raise EscrowIntegrityError("escrow group_id must not be empty")
    kind = _normalise_key_kind(key_kind)
    meta_bytes = _canonical_key_meta_bytes(kind, key_meta)
    fp = _validate_sha256_hex(key_fingerprint_sha256, label="key_fingerprint_sha256")
    if len(payload) != KEY_BYTES:
        raise EscrowIntegrityError(f"each escrow payload must be {KEY_BYTES} bytes")
    if not (1 <= index <= 255) or not (2 <= threshold <= share_count <= 255):
        raise EscrowIntegrityError("escrow share parameters out of range")
    material = (
        ESCROW_SHARE_DIGEST_DOMAIN_V2
        + _u32_utf8(group_id)
        + _u32_utf8(kind)
        + _u32_bytes(meta_bytes)
        + struct.pack(">BBB", index, threshold, share_count)
        + fp.encode("ascii")
        + payload
    )
    return hashlib.sha256(material).hexdigest()


def _gf_mul(left: int, right: int) -> int:
    """Multiply two GF(2^8) elements under the AES reduction polynomial."""
    product = 0
    a, b = left & 0xFF, right & 0xFF
    for _ in range(8):
        if b & 1:
            product ^= a
        carry = a & 0x80
        a = (a << 1) & 0xFF
        if carry:
            a ^= _GF_MOD & 0xFF
        b >>= 1
    return product


def _gf_pow(base: int, exp: int) -> int:
    """Raise a GF(2^8) element to a non-negative integer power."""
    result = 1
    value = base & 0xFF
    exponent = exp
    while exponent > 0:
        if exponent & 1:
            result = _gf_mul(result, value)
        value = _gf_mul(value, value)
        exponent >>= 1
    return result


def _gf_inv(value: int) -> int:
    """Return the multiplicative inverse in GF(2^8); raises on zero."""
    if value & 0xFF == 0:
        raise ValueError("zero has no multiplicative inverse in GF(2^8)")
    # a^(255) = 1 for non-zero a, so a^(254) = a^{-1}.
    return _gf_pow(value, 254)


def _eval_poly(coefficients: list[int], x: int) -> int:
    """Evaluate a polynomial with GF coefficients at ``x`` (Horner)."""
    acc = 0
    for coeff in reversed(coefficients):
        acc = _gf_mul(acc, x) ^ (coeff & 0xFF)
    return acc


def _lagrange_at_zero(shares: list[tuple[int, int]]) -> int:
    """Reconstruct the secret (constant term) from distinct (x, y) shares at x=0."""
    secret = 0
    for i, (x_i, y_i) in enumerate(shares):
        numerator = 1
        denominator = 1
        for j, (x_j, _) in enumerate(shares):
            if i == j:
                continue
            numerator = _gf_mul(numerator, x_j)
            denominator = _gf_mul(denominator, x_j ^ x_i)
        secret ^= _gf_mul(y_i, _gf_mul(numerator, _gf_inv(denominator)))
    return secret & 0xFF


@dataclass(frozen=True)
class EscrowShare:
    """One threshold share of an at-rest data key or row-MAC key."""

    group_id: str
    index: int
    threshold: int
    share_count: int
    payload: bytes
    key_kind: EscrowKeyKind = "at_rest_dek"
    key_meta: dict[str, Any] = field(default_factory=dict)
    key_fingerprint_sha256: str = ""
    share_digest_sha256: str = ""
    schema: str = ESCROW_SHARE_SCHEMA

    def to_document(self) -> dict[str, Any]:
        """Serialise this share to a JSON-ready document (no raw data key)."""
        base_doc: dict[str, Any] = {
            "schema": self.schema,
            "group_id": self.group_id,
            "index": self.index,
            "threshold": self.threshold,
            "share_count": self.share_count,
            "payload": base64.b64encode(self.payload).decode("ascii"),
        }
        if self.schema == ESCROW_SHARE_SCHEMA_V1:
            return base_doc
        base_doc["key_kind"] = self.key_kind
        base_doc["key_meta"] = dict(self.key_meta)
        base_doc["key_fingerprint_sha256"] = self.key_fingerprint_sha256
        base_doc["share_digest_sha256"] = self.share_digest_sha256
        return base_doc


@dataclass(frozen=True)
class EscrowManifest:
    """Non-secret operator manifest pinning an escrow group's fingerprint and share digests."""

    group_id: str
    key_kind: EscrowKeyKind
    key_meta: dict[str, Any]
    threshold: int
    share_count: int
    key_fingerprint_sha256: str
    share_digests: dict[str, str]

    def to_document(self) -> dict[str, Any]:
        """Serialise this manifest to a deterministic non-secret JSON mapping."""
        return {
            "schema": ESCROW_MANIFEST_SCHEMA,
            "group_id": self.group_id,
            "key_kind": self.key_kind,
            "key_meta": dict(self.key_meta),
            "threshold": self.threshold,
            "share_count": self.share_count,
            "key_fingerprint_sha256": self.key_fingerprint_sha256,
            "share_digests": dict(self.share_digests),
        }


def split_data_key(
    data_key: bytes,
    *,
    threshold: int,
    share_count: int,
    group_id: str | None = None,
    key_kind: EscrowKeyKind = "at_rest_dek",
    key_meta: Mapping[str, Any] | None = None,
) -> tuple[EscrowShare, ...]:
    """Split a 32-byte key into ``share_count`` v2 Shamir shares with SHA-256 integrity proofs."""
    if len(data_key) != KEY_BYTES:
        raise ValueError(f"data key must be {KEY_BYTES} bytes, got {len(data_key)}")
    if threshold < 2:
        raise ValueError("escrow threshold must be at least 2")
    if share_count < threshold:
        raise ValueError("share_count must be >= threshold")
    if share_count > 255:
        raise ValueError("share_count must be <= 255")
    kind = _normalise_key_kind(key_kind)
    meta = _normalise_key_meta(kind, key_meta)
    gid = group_id if group_id is not None else str(uuid.uuid4())
    key_fp = compute_escrow_key_fingerprint(gid, kind, data_key, key_meta=meta)

    polys: list[list[int]] = []
    for secret_byte in data_key:
        coeffs = [secret_byte & 0xFF]
        for _ in range(threshold - 1):
            coeffs.append(secrets.randbelow(_GF_ORDER))
        polys.append(coeffs)

    shares: list[EscrowShare] = []
    for index in range(1, share_count + 1):
        payload = bytes(_eval_poly(poly, index) for poly in polys)
        digest = compute_escrow_share_digest(
            group_id=gid,
            key_kind=kind,
            key_meta=meta,
            index=index,
            threshold=threshold,
            share_count=share_count,
            key_fingerprint_sha256=key_fp,
            payload=payload,
        )
        shares.append(
            EscrowShare(
                group_id=gid,
                index=index,
                threshold=threshold,
                share_count=share_count,
                payload=payload,
                key_kind=kind,
                key_meta=dict(meta),
                key_fingerprint_sha256=key_fp,
                share_digest_sha256=digest,
                schema=ESCROW_SHARE_SCHEMA,
            )
        )
    return tuple(shares)


def build_escrow_manifest(shares: Sequence[EscrowShare]) -> EscrowManifest:
    """Build a non-secret :class:`EscrowManifest` from a full set of v2 shares."""
    if not shares:
        raise EscrowIntegrityError("cannot build escrow manifest from an empty share sequence")
    first = shares[0]
    if first.schema != ESCROW_SHARE_SCHEMA:
        raise EscrowIntegrityError("escrow manifest requires version-2 shares")
    _check_group_agreement(shares)
    digests = {str(share.index): share.share_digest_sha256 for share in shares}
    return EscrowManifest(
        group_id=first.group_id,
        key_kind=first.key_kind,
        key_meta=dict(first.key_meta),
        threshold=first.threshold,
        share_count=first.share_count,
        key_fingerprint_sha256=first.key_fingerprint_sha256,
        share_digests=digests,
    )


def _check_group_agreement(shares: Sequence[EscrowShare]) -> None:
    """Verify every share agrees on group, schema, threshold, share_count, kind, fp, and meta."""
    first = shares[0]
    if any(s.schema != first.schema for s in shares):
        raise EscrowIntegrityError("escrow shares must share the same schema version")
    if any(s.group_id != first.group_id for s in shares):
        raise ValueError("escrow shares must share the same group_id")
    if any(s.threshold != first.threshold for s in shares):
        raise ValueError("escrow shares must share the same threshold")
    if any(s.share_count != first.share_count for s in shares):
        raise ValueError("escrow shares must share the same share_count")
    if any(s.key_kind != first.key_kind for s in shares):
        raise EscrowIntegrityError("escrow shares must share the same key_kind")
    if any(s.key_fingerprint_sha256 != first.key_fingerprint_sha256 for s in shares):
        raise EscrowIntegrityError("escrow shares must share the same key_fingerprint_sha256")
    if any(s.key_meta != first.key_meta for s in shares):
        raise EscrowIntegrityError("escrow shares must share the same key_meta")


def _select_distinct_shares(shares: Sequence[EscrowShare]) -> list[EscrowShare]:
    """Validate structural bounds and return ``threshold`` distinct shares by index."""
    if not shares:
        raise ValueError("at least one escrow share is required")
    _check_group_agreement(shares)
    first = shares[0]
    if any(len(s.payload) != KEY_BYTES for s in shares):
        raise ValueError(f"each escrow payload must be {KEY_BYTES} bytes")
    if len(shares) < first.threshold:
        raise ValueError(f"need at least {first.threshold} shares to recover, got {len(shares)}")
    by_index: dict[int, EscrowShare] = {}
    for share in shares:
        if share.index in by_index:
            raise ValueError(f"duplicate escrow share index {share.index}")
        if not (1 <= share.index <= 255):
            raise ValueError(f"escrow share index out of range: {share.index}")
        by_index[share.index] = share
    return list(by_index.values())[: first.threshold]


def _verify_v2_shares_and_manifest(
    shares: Sequence[EscrowShare], manifest: EscrowManifest | None
) -> None:
    """Verify per-share SHA-256 digests and optional manifest cross-checks before Lagrange."""
    first = shares[0]
    for share in shares:
        expected_digest = compute_escrow_share_digest(
            group_id=share.group_id,
            key_kind=share.key_kind,
            key_meta=share.key_meta,
            index=share.index,
            threshold=share.threshold,
            share_count=share.share_count,
            key_fingerprint_sha256=share.key_fingerprint_sha256,
            payload=share.payload,
        )
        if not hmac.compare_digest(share.share_digest_sha256, expected_digest):
            raise EscrowIntegrityError(
                f"escrow share {share.index} failed share_digest_sha256 integrity verification"
            )
    if manifest is None:
        return
    if (
        manifest.group_id != first.group_id
        or manifest.key_kind != first.key_kind
        or manifest.threshold != first.threshold
        or manifest.share_count != first.share_count
        or manifest.key_meta != first.key_meta
        or not hmac.compare_digest(manifest.key_fingerprint_sha256, first.key_fingerprint_sha256)
    ):
        raise EscrowIntegrityError("escrow shares do not match operator escrow manifest metadata")
    for share in shares:
        pinned = manifest.share_digests.get(str(share.index))
        if pinned is None or not hmac.compare_digest(pinned, share.share_digest_sha256):
            raise EscrowIntegrityError(
                f"escrow share {share.index} does not match operator escrow manifest digest"
            )


def _reconstruct_bytes(selected: Sequence[EscrowShare]) -> bytes:
    """Interpolate each secret byte at x=0 across ``selected`` shares in GF(2^8)."""
    recovered = bytearray(KEY_BYTES)
    for byte_i in range(KEY_BYTES):
        points = [(s.index, s.payload[byte_i]) for s in selected]
        recovered[byte_i] = _lagrange_at_zero(points)
    return bytes(recovered)


def _recover_legacy_v1(
    selected: Sequence[EscrowShare],
    *,
    allow_unverified_v1: bool,
    expected_key_fingerprint: str | None,
) -> bytes:
    """Recover legacy v1 shares only when explicitly opted in with a raw SHA-256 fingerprint."""
    if not allow_unverified_v1:
        raise EscrowIntegrityError(
            "legacy v1 escrow shares lack integrity proofs and are refused by default; "
            "pass allow_unverified_v1=True with expected_key_fingerprint to recover"
        )
    if expected_key_fingerprint is None:
        raise EscrowIntegrityError(
            "legacy v1 escrow recovery requires expected_key_fingerprint (64 lowercase hex SHA-256)"
        )
    expected_fp = _validate_sha256_hex(expected_key_fingerprint, label="expected_key_fingerprint")
    logger.warning(
        "recovering legacy v1 escrow shares (group %s) lacking per-share integrity digests",
        selected[0].group_id,
    )
    recovered = _reconstruct_bytes(selected)
    actual_fp = hashlib.sha256(recovered).hexdigest()
    if not hmac.compare_digest(actual_fp, expected_fp):
        raise EscrowIntegrityError(
            "reconstructed legacy v1 key does not match expected_key_fingerprint"
        )
    return recovered


def recover_data_key(
    shares: Sequence[EscrowShare],
    *,
    manifest: EscrowManifest | None = None,
    allow_unverified_v1: bool = False,
    expected_key_fingerprint: str | None = None,
) -> bytes:
    """Verify and reconstruct a 32-byte key from at least ``threshold`` distinct shares."""
    selected = _select_distinct_shares(shares)
    first = selected[0]
    if first.schema == ESCROW_SHARE_SCHEMA_V1:
        return _recover_legacy_v1(
            selected,
            allow_unverified_v1=allow_unverified_v1,
            expected_key_fingerprint=expected_key_fingerprint,
        )
    if first.schema != ESCROW_SHARE_SCHEMA:
        raise EscrowIntegrityError(f"unsupported escrow share schema: {first.schema!r}")
    _verify_v2_shares_and_manifest(shares, manifest)
    recovered = _reconstruct_bytes(selected)
    actual_fp = compute_escrow_key_fingerprint(
        first.group_id, first.key_kind, recovered, key_meta=first.key_meta
    )
    if not hmac.compare_digest(actual_fp, first.key_fingerprint_sha256):
        extra = (
            f" ({len(shares)} shares were supplied for threshold {first.threshold}; "
            "retry with a different subset of shares)"
            if len(shares) > first.threshold
            else ""
        )
        raise EscrowIntegrityError(
            "reconstructed key failed post-reconstruction key_fingerprint_sha256 "
            f"verification{extra}"
        )
    if expected_key_fingerprint is not None:
        expected_v2_fp = _validate_sha256_hex(
            expected_key_fingerprint, label="expected_key_fingerprint"
        )
        if not hmac.compare_digest(actual_fp, expected_v2_fp):
            raise EscrowIntegrityError(
                "reconstructed v2 key_fingerprint_sha256 does not match "
                "expected_key_fingerprint (v2 shares expect the domain-separated "
                "key_fingerprint_sha256 printed by escrow-split, not raw SHA-256)"
            )
    return recovered


def escrow_manifest_path(out_dir: str | Path) -> Path:
    """Return the canonical manifest path inside ``out_dir``."""
    return Path(out_dir) / ESCROW_MANIFEST_FILENAME


def write_escrow_share(path: str | Path, share: EscrowShare) -> Path:
    """Write one share document as an owner-only file, never overwriting."""
    document = json.dumps(share.to_document(), ensure_ascii=True, indent=2, sort_keys=True)
    return _write_new_key_file(Path(path), document.encode("utf-8") + b"\n")


def write_escrow_manifest(path: str | Path, manifest: EscrowManifest) -> Path:
    """Write one non-secret escrow manifest as an owner-only file, never overwriting."""
    document = json.dumps(manifest.to_document(), ensure_ascii=True, indent=2, sort_keys=True)
    return _write_new_key_file(Path(path), document.encode("utf-8") + b"\n")


def _parse_int_field(raw: Mapping[str, Any], key: str, path: Path) -> int:
    value = raw[key]
    if isinstance(value, bool):
        raise ValueError(f"malformed escrow share: {path}")
    return int(value)


def load_escrow_share(path: str | Path) -> EscrowShare:
    """Load and validate one version-1 or version-2 escrow share document."""
    target = Path(path)
    raw: Any = loads_document(target.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"not a Synapse at-rest escrow share: {target}")
    schema = raw.get("schema")
    if schema not in (ESCROW_SHARE_SCHEMA, ESCROW_SHARE_SCHEMA_V1):
        raise ValueError(f"not a Synapse at-rest escrow share: {target}")
    try:
        group_id = str(raw["group_id"])
        index = _parse_int_field(raw, "index", target)
        threshold = _parse_int_field(raw, "threshold", target)
        share_count = _parse_int_field(raw, "share_count", target)
        payload = base64.b64decode(raw["payload"], validate=True)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"malformed escrow share: {target}") from exc
    if len(payload) != KEY_BYTES:
        raise ValueError(f"escrow share payload must be {KEY_BYTES} bytes: {target}")
    if threshold < 2 or share_count < threshold or not (1 <= index <= 255):
        raise ValueError(f"escrow share has invalid threshold/index parameters: {target}")
    if schema == ESCROW_SHARE_SCHEMA_V1:
        return EscrowShare(
            group_id=group_id,
            index=index,
            threshold=threshold,
            share_count=share_count,
            payload=payload,
            schema=ESCROW_SHARE_SCHEMA_V1,
        )
    key_kind = _normalise_key_kind(raw.get("key_kind"))
    raw_meta = raw.get("key_meta")
    if not isinstance(raw_meta, Mapping):
        raise EscrowIntegrityError(f"escrow share key_meta must be a JSON object: {target}")
    key_meta = _normalise_key_meta(key_kind, raw_meta)
    key_fp = _validate_sha256_hex(raw.get("key_fingerprint_sha256"), label="key_fingerprint_sha256")
    share_digest = _validate_sha256_hex(raw.get("share_digest_sha256"), label="share_digest_sha256")
    return EscrowShare(
        group_id=group_id,
        index=index,
        threshold=threshold,
        share_count=share_count,
        payload=payload,
        key_kind=key_kind,
        key_meta=key_meta,
        key_fingerprint_sha256=key_fp,
        share_digest_sha256=share_digest,
        schema=ESCROW_SHARE_SCHEMA,
    )


def load_escrow_manifest(path: str | Path) -> EscrowManifest:
    """Load and validate a non-secret ``synapse-at-rest-escrow-manifest.v2`` document."""
    target = Path(path)
    raw: Any = loads_document(target.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("schema") != ESCROW_MANIFEST_SCHEMA:
        raise EscrowIntegrityError(f"not a Synapse at-rest escrow manifest: {target}")
    group_id = raw.get("group_id")
    if not isinstance(group_id, str) or not group_id:
        raise EscrowIntegrityError(f"escrow manifest missing group_id: {target}")
    key_kind = _normalise_key_kind(raw.get("key_kind"))
    raw_meta = raw.get("key_meta")
    if not isinstance(raw_meta, Mapping):
        raise EscrowIntegrityError(f"escrow manifest key_meta must be a JSON object: {target}")
    key_meta = _normalise_key_meta(key_kind, raw_meta)
    try:
        threshold = _parse_int_field(raw, "threshold", target)
        share_count = _parse_int_field(raw, "share_count", target)
    except (KeyError, TypeError, ValueError) as exc:
        raise EscrowIntegrityError(f"malformed escrow manifest parameters: {target}") from exc
    if threshold < 2 or share_count < threshold or share_count > 255:
        raise EscrowIntegrityError(f"escrow manifest has invalid threshold/share_count: {target}")
    key_fp = _validate_sha256_hex(raw.get("key_fingerprint_sha256"), label="key_fingerprint_sha256")
    raw_digests = raw.get("share_digests")
    if not isinstance(raw_digests, dict) or not raw_digests:
        raise EscrowIntegrityError(f"escrow manifest missing share_digests: {target}")
    digests: dict[str, str] = {}
    for idx_key, digest_val in raw_digests.items():
        if not isinstance(idx_key, str) or not idx_key.isdigit():
            raise EscrowIntegrityError(f"invalid share index in escrow manifest: {idx_key!r}")
        digests[idx_key] = _validate_sha256_hex(digest_val, label=f"share_digests[{idx_key}]")
    return EscrowManifest(
        group_id=group_id,
        key_kind=key_kind,
        key_meta=key_meta,
        threshold=threshold,
        share_count=share_count,
        key_fingerprint_sha256=key_fp,
        share_digests=digests,
    )


def split_key_file(
    key_path: str | Path,
    *,
    threshold: int,
    share_count: int,
    out_dir: str | Path,
    group_id: str | None = None,
    key_kind: EscrowKeyKind | str = "at_rest_dek",
) -> tuple[Path, ...]:
    """Split an owner-only at-rest or row-MAC key file into v2 shares plus a manifest."""
    kind = _normalise_key_kind(key_kind)
    if kind == "at_rest_dek":
        ok, reason = check_key_file(key_path)
        if not ok:
            raise ValueError(reason)
        data_key = load_key_file(key_path)
        key_meta: dict[str, Any] = {}
    else:
        row_key = load_row_mac_key(key_path)
        if isinstance(row_key, RowMacRing):
            raise EscrowIntegrityError(
                "row-MAC key ring files hold multiple generations and cannot be split as a "
                "single v1 row-MAC key"
            )
        data_key = row_key.key
        key_meta = {"kid": "legacy-v1", "since_seq": row_key.since_seq}
    shares = split_data_key(
        data_key,
        threshold=threshold,
        share_count=share_count,
        group_id=group_id,
        key_kind=kind,
        key_meta=key_meta,
    )
    destination = Path(out_dir)
    destination.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for share in shares:
        path = destination / f"share-{share.index:02d}.json"
        written.append(write_escrow_share(path, share))
    write_escrow_manifest(escrow_manifest_path(destination), build_escrow_manifest(shares))
    return tuple(written)


def recover_key_file(
    share_paths: Sequence[str | Path | EscrowShare],
    *,
    out_path: str | Path,
    manifest_path: str | Path | EscrowManifest | None = None,
    allow_unverified_v1: bool = False,
    expected_key_fingerprint: str | None = None,
) -> Path:
    """Verify escrow shares and recover an owner-only at-rest or row-MAC key file."""
    loaded: list[EscrowShare] = []
    for item in share_paths:
        if isinstance(item, EscrowShare):
            loaded.append(item)
        else:
            loaded.append(load_escrow_share(item))
    manifest: EscrowManifest | None
    if manifest_path is None:
        manifest = None
    elif isinstance(manifest_path, EscrowManifest):
        manifest = manifest_path
    else:
        manifest = load_escrow_manifest(manifest_path)
    recovered = recover_data_key(
        loaded,
        manifest=manifest,
        allow_unverified_v1=allow_unverified_v1,
        expected_key_fingerprint=expected_key_fingerprint,
    )
    first = loaded[0]
    if first.key_kind == "row_mac_key":
        since_seq = int(first.key_meta["since_seq"])
        encoded = base64.b64encode(recovered).decode("ascii")
        line = f"{_ROW_MAC_V1_HEADER} {since_seq} {encoded}\n".encode("ascii")
        return _write_new_key_file(Path(out_path), line)
    return _write_new_key_file(Path(out_path), recovered)
