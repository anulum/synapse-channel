# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — kid-indexed, window-bounded event-row MAC key ring
"""Key-ring rotation and bounded-window verification for hub-authenticated event rows.

A single static :class:`~synapse_channel.core.event_row_mac.RowMacKey` cannot be
rotated without either dropping authentication on historical rows or rewriting
the entire journal.  This module implements ``synapse.rowmac-ring.v1``:

* New or unrotated stores remain on the v1 single-key format so N-1 readers
  continue working until operators explicitly trigger rotation.
* The first rotation upgrades ``<db>.rowmac.key`` atomically in place to the
  JSON ring schema ``synapse-row-mac-ring.v1``, sealing the pre-rotation key as
  ``state = "verify_only"`` with ``until_seq = cutoff_seq`` and adding a fresh
  32-byte ``v2`` active key covering ``seq > cutoff_seq``.
* Every v2 row MAC carries ``"v2:<kid>:<64-hex>"`` computed over
  :data:`ROW_MAC_DOMAIN_V2` with ``kid`` length-prefixed into the HMAC input.
* Verification dispatches strictly by ``kid`` — never scanning all keys — and
  enforces ``since_seq < seq <= until_seq`` so a compromised historical
  ``verify_only`` key cannot forge new rows at the log tip.

Symmetric MACs protect against attackers who do not hold the historical key.
Immutability of historical rows inside a compromised ``verify_only`` key's past
window rests on independent Merkle commitments and signed AEF anchors.
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypeGuard

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.protocol import loads_document
from synapse_channel.core.secure_path import open_new_owner_only_file

ROW_MAC_DOMAIN = b"SYNAPSE-CHANNEL:EVENT-ROW-MAC:v1\x00"
"""Domain separator prepended to every v1 row MAC input."""

ROW_MAC_DOMAIN_V2 = b"SYNAPSE-CHANNEL:EVENT-ROW-MAC:v2\x00"
"""Domain separator prepended to every v2 ring-authenticated row MAC input."""

ROW_MAC_RING_SCHEMA = "synapse-row-mac-ring.v1"
"""Schema identifier stored inside a rotated JSON ``<db>.rowmac.key`` file."""

ROW_MAC_ROTATED_KIND = "row_mac_rotated"
"""Durable audit event kind recorded immediately after each row-MAC rotation."""

LEGACY_V1_KID = "legacy-v1"
"""Stable key identifier assigned to a pre-rotation v1 key upon first rotation."""

RingKeyFormat = Literal["v1", "v2"]
RingKeyState = Literal["active", "verify_only", "retired"]

KEY_BYTES = 32
_KID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_HEX64_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_VALID_FORMATS = frozenset({"v1", "v2"})
_VALID_STATES = frozenset({"active", "verify_only", "retired"})


class RowMacError(SynapseError, ValueError):
    """The row-authentication key or ring is missing, malformed, or cannot be updated."""

    code = "row_mac"


def validate_row_mac_kid(kid: str) -> str:
    """Validate a ring key identifier against the strict wire grammar."""
    if not isinstance(kid, str) or not _KID_PATTERN.fullmatch(kid):
        raise RowMacError(
            "row-MAC key identifier must match ^[A-Za-z0-9._-]{1,64}$ without colons or whitespace"
        )
    return kid


def v1_row_mac_digest(key: bytes, seq: int, ts: float, kind: str, payload: str) -> str:
    """Compute the legacy v1 bare 64-hex HMAC-SHA256 for one stored event row."""
    kind_bytes = kind.encode("utf-8", errors="surrogatepass")
    payload_bytes = payload.encode("utf-8", errors="surrogatepass")
    material = b"".join(
        (
            ROW_MAC_DOMAIN,
            struct.pack(">q", seq),
            float(ts).hex().encode("ascii"),
            b"\x00",
            struct.pack(">I", len(kind_bytes)),
            kind_bytes,
            payload_bytes,
        )
    )
    return hmac.new(key, material, hashlib.sha256).hexdigest()


def v2_row_mac_tag(key: bytes, kid: str, seq: int, ts: float, kind: str, payload: str) -> str:
    """Compute the v2 ``v2:<kid>:<64-hex>`` HMAC-SHA256 tag binding ``kid``."""
    validate_row_mac_kid(kid)
    kid_bytes = kid.encode("ascii")
    kind_bytes = kind.encode("utf-8", errors="surrogatepass")
    payload_bytes = payload.encode("utf-8", errors="surrogatepass")
    material = b"".join(
        (
            ROW_MAC_DOMAIN_V2,
            struct.pack(">I", len(kid_bytes)),
            kid_bytes,
            b"\x00",
            struct.pack(">q", seq),
            float(ts).hex().encode("ascii"),
            b"\x00",
            struct.pack(">I", len(kind_bytes)),
            kind_bytes,
            payload_bytes,
        )
    )
    digest = hmac.new(key, material, hashlib.sha256).hexdigest()
    return f"v2:{kid}:{digest}"


def parse_v2_row_mac(mac: str) -> tuple[str, str] | None:
    """Parse ``v2:<kid>:<64-hex>`` into ``(kid, digest)``, or ``None`` if invalid."""
    parts = mac.split(":")
    if len(parts) != 3 or parts[0] != "v2":
        return None
    kid, digest = parts[1], parts[2]
    if not _KID_PATTERN.fullmatch(kid) or not _HEX64_PATTERN.fullmatch(digest):
        return None
    return kid, digest


def is_nonneg_int(value: object) -> TypeGuard[int]:
    """Return whether ``value`` is a non-negative plain ``int`` (excluding ``bool``)."""
    return type(value) is int and value >= 0


def choose_new_kid(requested: str | None, existing: set[str]) -> str:
    """Validate an explicit ``kid`` or generate a fresh unique ring identifier."""
    if requested is not None:
        kid = validate_row_mac_kid(requested)
        if kid in existing:
            raise RowMacError(f"row-MAC ring already contains kid {kid!r}")
        return kid
    candidate = f"rmk-{secrets.token_hex(8)}"
    while candidate in existing:
        candidate = f"rmk-{secrets.token_hex(8)}"
    return candidate


@dataclass(frozen=True)
class RowMacRingEntry:
    """One key generation inside a :class:`RowMacRing`.

    Attributes
    ----------
    kid : str
        Unique key identifier matching ``^[A-Za-z0-9._-]{1,64}$``.
    format : RingKeyFormat
        MAC encoding produced and verified by this generation.
    since_seq : int
        Exclusive lower sequence bound: rows must have ``seq > since_seq``.
    until_seq : int | None
        Inclusive upper sequence bound for non-active keys; ``None`` only for
        the active key.
    state : RingKeyState
        Lifecycle state of this generation.
    key : bytes
        32 secret HMAC-SHA256 bytes.
    """

    kid: str
    format: RingKeyFormat
    since_seq: int
    until_seq: int | None
    state: RingKeyState
    key: bytes

    def __post_init__(self) -> None:
        """Validate key identifier, format, state, secret length, and sequence bounds."""
        validate_row_mac_kid(self.kid)
        if self.format not in _VALID_FORMATS:
            raise RowMacError(f"unsupported row-MAC ring key format {self.format!r}")
        if self.state not in _VALID_STATES:
            raise RowMacError(f"unsupported row-MAC ring key state {self.state!r}")
        if not isinstance(self.key, bytes) or len(self.key) != KEY_BYTES:
            raise RowMacError(f"row-MAC ring key {self.kid!r} must be {KEY_BYTES} secret bytes")
        if not is_nonneg_int(self.since_seq):
            raise RowMacError(f"row-MAC ring key {self.kid!r} has invalid since_seq")
        if self.state == "active":
            if self.until_seq is not None:
                raise RowMacError(f"active row-MAC ring key {self.kid!r} must have until_seq=None")
            if self.format != "v2":
                raise RowMacError(f"active row-MAC ring key {self.kid!r} must use format 'v2'")
        else:
            if not is_nonneg_int(self.until_seq) or self.until_seq < self.since_seq:
                raise RowMacError(
                    f"non-active row-MAC ring key {self.kid!r} must carry until_seq >= since_seq"
                )

    def covers_seq(self, seq: int) -> bool:
        """Return whether ``seq`` falls inside this key's ``(since_seq, until_seq]`` window."""
        if seq <= self.since_seq:
            return False
        return self.until_seq is None or seq <= self.until_seq

    def to_dict(self) -> dict[str, object]:
        """Serialise this generation for ``synapse-row-mac-ring.v1`` storage."""
        return {
            "kid": self.kid,
            "format": self.format,
            "since_seq": self.since_seq,
            "until_seq": self.until_seq,
            "state": self.state,
            "key_b64": base64.b64encode(self.key).decode("ascii"),
        }


def _validate_ring_entries(current_kid: str, keys: tuple[RowMacRingEntry, ...]) -> None:
    if not keys:
        raise RowMacError("row-MAC ring must contain at least one key")
    seen_kids: set[str] = set()
    active_entries: list[RowMacRingEntry] = []
    v1_count = 0
    for entry in keys:
        if entry.kid in seen_kids:
            raise RowMacError(f"duplicate row-MAC ring kid {entry.kid!r}")
        seen_kids.add(entry.kid)
        if entry.state == "active":
            active_entries.append(entry)
        if entry.format == "v1":
            v1_count += 1
    if len(active_entries) != 1:
        raise RowMacError("row-MAC ring must have exactly one active key")
    if active_entries[0].kid != current_kid:
        raise RowMacError(
            f"row-MAC ring current_kid {current_kid!r} does not match active key "
            f"{active_entries[0].kid!r}"
        )
    if v1_count > 1:
        raise RowMacError("row-MAC ring may contain at most one legacy v1 key")
    if keys[-1].state != "active":
        raise RowMacError("active row-MAC ring key must be the newest generation")
    for prev, nxt in zip(keys, keys[1:], strict=False):
        if prev.until_seq is None or nxt.since_seq != prev.until_seq:
            raise RowMacError(
                f"row-MAC ring windows must be contiguous: {prev.kid!r} ends at "
                f"{prev.until_seq}, {nxt.kid!r} starts at {nxt.since_seq}"
            )


@dataclass(frozen=True)
class RowMacRing:
    """Ordered, window-bounded ring of hub row-authentication keys.

    Implements the same ``since_seq`` / ``mac`` / ``verify`` surface as
    :class:`~synapse_channel.core.event_row_mac.RowMacKey` while enforcing strict
    ``kid`` dispatch and ``(since_seq, until_seq]`` anti-downgrade bounds.
    """

    current_kid: str
    keys: tuple[RowMacRingEntry, ...]

    def __post_init__(self) -> None:
        """Validate active key uniqueness, matching current_kid, and contiguous windows."""
        validate_row_mac_kid(self.current_kid)
        _validate_ring_entries(self.current_kid, self.keys)

    @property
    def since_seq(self) -> int:
        """Return the global enrollment floor across all generations in the ring."""
        return self.keys[0].since_seq

    @property
    def active_entry(self) -> RowMacRingEntry:
        """Return the single active key generation used for all new row MACs."""
        return self.keys[-1]

    @property
    def previous_entry(self) -> RowMacRingEntry | None:
        """Return the immediately preceding generation, if one exists."""
        return self.keys[-2] if len(self.keys) >= 2 else None

    def entry_for_kid(self, kid: str) -> RowMacRingEntry | None:
        """Return the entry carrying ``kid``, or ``None`` if absent."""
        for entry in self.keys:
            if entry.kid == kid:
                return entry
        return None

    def _v1_entry(self) -> RowMacRingEntry | None:
        for entry in self.keys:
            if entry.format == "v1":
                return entry
        return None

    def mac(self, seq: int, ts: float, kind: str, payload: str) -> str:
        """Return the active ``v2:<kid>:<64-hex>`` MAC for one stored event row."""
        active = self.active_entry
        return v2_row_mac_tag(active.key, active.kid, seq, ts, kind, payload)

    def _check_entry(
        self,
        entry: RowMacRingEntry,
        seq: int,
        ts: float,
        kind: str,
        payload: str,
        mac: str,
    ) -> str | None:
        if entry.state == "retired":
            return "row_mac_retired_kid"
        if not entry.covers_seq(seq):
            return "row_mac_out_of_window"
        expected = (
            v2_row_mac_tag(entry.key, entry.kid, seq, ts, kind, payload)
            if entry.format == "v2"
            else v1_row_mac_digest(entry.key, seq, ts, kind, payload)
        )
        return None if hmac.compare_digest(mac, expected) else "row_mac_invalid"

    def diagnose(
        self, seq: int, ts: object, kind: object, payload: object, mac: object
    ) -> str | None:
        """Verify one stored row and return ``None`` or a non-secret failure reason."""
        if mac is None:
            return "row_mac_missing"
        if (
            not isinstance(mac, str)
            or not mac.isascii()
            or isinstance(ts, bool)
            or not isinstance(ts, int | float)
            or not isinstance(kind, str)
            or not isinstance(payload, str)
        ):
            return "row_mac_invalid"
        try:
            stamp = float(ts)
        except OverflowError:
            return "row_mac_invalid"
        if mac.startswith("v2:"):
            parsed = parse_v2_row_mac(mac)
            if parsed is None:
                return "row_mac_invalid"
            kid, _digest = parsed
            entry = self.entry_for_kid(kid)
            if entry is None:
                return "row_mac_unknown_kid"
            if entry.format != "v2":
                return "row_mac_invalid"
            return self._check_entry(entry, seq, stamp, kind, payload, mac)
        if _HEX64_PATTERN.fullmatch(mac):
            entry = self._v1_entry()
            if entry is None:
                return "row_mac_unknown_kid"
            return self._check_entry(entry, seq, stamp, kind, payload, mac)
        return "row_mac_invalid"

    def verify(self, seq: int, ts: object, kind: object, payload: object, mac: object) -> bool:
        """Return whether stored fields carry a valid, in-window MAC from this ring."""
        return self.diagnose(seq, ts, kind, payload, mac) is None

    def rotate(
        self,
        *,
        cutoff_seq: int,
        new_kid: str | None = None,
        new_key: bytes | None = None,
    ) -> RowMacRing:
        """Return a new ring sealing the active key at ``cutoff_seq`` and adding a new v2 key."""
        active = self.active_entry
        if not is_nonneg_int(cutoff_seq) or cutoff_seq < active.since_seq:
            raise RowMacError(
                f"rotation cutoff_seq ({cutoff_seq}) must be >= active since_seq "
                f"({active.since_seq})"
            )
        existing_kids = {entry.kid for entry in self.keys}
        chosen_kid = choose_new_kid(new_kid, existing_kids)
        secret = secrets.token_bytes(KEY_BYTES) if new_key is None else new_key
        sealed = RowMacRingEntry(
            kid=active.kid,
            format=active.format,
            since_seq=active.since_seq,
            until_seq=cutoff_seq,
            state="verify_only",
            key=active.key,
        )
        fresh = RowMacRingEntry(
            kid=chosen_kid,
            format="v2",
            since_seq=cutoff_seq,
            until_seq=None,
            state="active",
            key=secret,
        )
        return RowMacRing(current_kid=chosen_kid, keys=(*self.keys[:-1], sealed, fresh))

    def retire(self, kid: str) -> RowMacRing:
        """Return a new ring with non-active ``kid`` transitioned to ``retired``."""
        validate_row_mac_kid(kid)
        if kid == self.current_kid:
            raise RowMacError(f"cannot retire active row-MAC key {kid!r}; rotate first")
        updated: list[RowMacRingEntry] = []
        found = False
        for entry in self.keys:
            if entry.kid == kid:
                found = True
                updated.append(
                    RowMacRingEntry(
                        kid=entry.kid,
                        format=entry.format,
                        since_seq=entry.since_seq,
                        until_seq=entry.until_seq,
                        state="retired",
                        key=entry.key,
                    )
                )
            else:
                updated.append(entry)
        if not found:
            raise RowMacError(f"unknown row-MAC ring key {kid!r}")
        return RowMacRing(current_kid=self.current_kid, keys=tuple(updated))

    def summary(self) -> dict[str, object]:
        """Return non-secret operational metadata describing this ring."""
        return {
            "schema": ROW_MAC_RING_SCHEMA,
            "current_kid": self.current_kid,
            "since_seq": self.since_seq,
            "key_count": len(self.keys),
            "keys": [
                {
                    "kid": entry.kid,
                    "format": entry.format,
                    "since_seq": entry.since_seq,
                    "until_seq": entry.until_seq,
                    "state": entry.state,
                }
                for entry in self.keys
            ],
        }

    def to_json_text(self) -> str:
        """Render the ring in canonical ``synapse-row-mac-ring.v1`` JSON format."""
        doc = {
            "schema": ROW_MAC_RING_SCHEMA,
            "current_kid": self.current_kid,
            "keys": [entry.to_dict() for entry in self.keys],
        }
        return json.dumps(doc, indent=2, sort_keys=False) + "\n"


@dataclass(frozen=True)
class RowMacRotationResult:
    """Outcome of one atomic hub or offline row-MAC rotation."""

    ring: RowMacRing
    old_kid: str
    new_kid: str
    cutoff_seq: int
    audit_seq: int


def _parse_ring_format(value: object, path: Path) -> RingKeyFormat:
    if value == "v1":
        return "v1"
    if value == "v2":
        return "v2"
    raise RowMacError(f"row-authentication ring {path} entry has invalid format")


def _parse_ring_state(value: object, path: Path) -> RingKeyState:
    if value == "active":
        return "active"
    if value == "verify_only":
        return "verify_only"
    if value == "retired":
        return "retired"
    raise RowMacError(f"row-authentication ring {path} entry has invalid state")


def _parse_ring_entry(raw: object, path: Path) -> RowMacRingEntry:
    if not isinstance(raw, dict):
        raise RowMacError(f"row-authentication ring {path} entry must be a JSON object")
    kid = raw.get("kid")
    since_seq = raw.get("since_seq")
    until_seq = raw.get("until_seq")
    key_b64 = raw.get("key_b64")
    if not isinstance(kid, str) or not isinstance(key_b64, str):
        raise RowMacError(f"row-authentication ring {path} entry is malformed")
    try:
        key_bytes = base64.b64decode(key_b64, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise RowMacError(f"row-authentication ring {path} entry key_b64 is malformed") from exc
    fmt = _parse_ring_format(raw.get("format"), path)
    state = _parse_ring_state(raw.get("state"), path)
    if not is_nonneg_int(since_seq):
        raise RowMacError(f"row-authentication ring {path} entry has invalid since_seq")
    if until_seq is not None and not is_nonneg_int(until_seq):
        raise RowMacError(f"row-authentication ring {path} entry has invalid until_seq")
    return RowMacRingEntry(
        kid=kid,
        format=fmt,
        since_seq=since_seq,
        until_seq=until_seq,
        state=state,
        key=key_bytes,
    )


def parse_row_mac_ring(text: str, path: Path) -> RowMacRing:
    """Parse a ``synapse-row-mac-ring.v1`` JSON document into a validated ring."""
    try:
        data: Any = loads_document(text)
    except ValueError as exc:
        raise RowMacError(f"row-authentication ring {path} is not valid JSON") from exc
    if not isinstance(data, dict) or data.get("schema") != ROW_MAC_RING_SCHEMA:
        raise RowMacError(f"row-authentication ring {path} is not a {ROW_MAC_RING_SCHEMA} file")
    current_kid = data.get("current_kid")
    raw_keys = data.get("keys")
    if not isinstance(current_kid, str) or not isinstance(raw_keys, list) or not raw_keys:
        raise RowMacError(f"row-authentication ring {path} is malformed")
    entries = tuple(_parse_ring_entry(item, path) for item in raw_keys)
    return RowMacRing(current_kid=current_kid, keys=entries)


def _fsync_directory(directory: Path) -> None:
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    with contextlib.suppress(OSError):
        dir_fd = os.open(directory, flags)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)


def save_row_mac_ring(path: str | Path, ring: RowMacRing) -> Path:
    """Atomically write ``ring`` to ``path`` for this account alone, with fsync."""
    target = Path(path)
    if target.is_symlink():
        raise RowMacError(f"refusing to replace symlink row-authentication key {target}")
    encoded = ring.to_json_text().encode("utf-8")
    tmp_path = target.parent / f".{target.name}.{secrets.token_hex(8)}.tmp"
    try:
        fd = open_new_owner_only_file(tmp_path, strict=True)
    except OSError as exc:
        raise RowMacError(f"cannot write row-authentication ring {target}: {exc}") from exc
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except OSError as exc:
        with contextlib.suppress(OSError):
            tmp_path.unlink(missing_ok=True)
        raise RowMacError(f"cannot replace row-authentication ring {target}: {exc}") from exc
    _fsync_directory(target.parent)
    return target
