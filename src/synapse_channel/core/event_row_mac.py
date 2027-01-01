# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — hub-authenticated event rows
"""Authenticate every event row the hub writes, so a forged row is quarantined on replay.

The anti-rollback checkpoint detects a log that was cut or rewritten; it cannot
detect a row appended after the last anchor by anyone who can write the SQLite
file. Replay would then rebuild state from that row — a forged claim, a forged
release — as if the hub had written it.

A hub with a key MACs each row it appends: HMAC-SHA256 over a domain separator, the
row's ``seq``, ``ts``, ``kind`` and exact stored payload text, kept in the row's
``mac`` column. The key lives outside the database, in an owner-only file beside
it, together with the sequence it started at. At start the hub checks every row
after that sequence; a row whose MAC is missing or wrong is quarantined through the
existing journal-recovery path, so replay skips it and the hub refuses mutations
until an operator resolves it. Rows written before the key existed are the legacy
prefix and replay unchanged.

New and unrotated stores use the v1 key file format (``synapse-row-mac-v1``) so
N-1 readers remain compatible. Rotating the key upgrades the file in place to
``synapse-row-mac-ring.v1`` (:class:`RowMacRing`), preserving pre-rotation keys
with strict ``until_seq`` anti-downgrade bounds while authenticating new rows as
``v2:<kid>:<64-hex>``.

The trust boundary is the key file: someone who can read it can forge rows, which
is the same boundary as the checkpoint store. Independent custody is separate work.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import os
import secrets
from dataclasses import dataclass
from pathlib import Path

from synapse_channel.core.event_row_mac_ring import (
    KEY_BYTES,
    LEGACY_V1_KID,
    ROW_MAC_DOMAIN,
    ROW_MAC_DOMAIN_V2,
    ROW_MAC_RING_SCHEMA,
    ROW_MAC_ROTATED_KIND,
    RowMacError,
    RowMacRing,
    RowMacRingEntry,
    RowMacRotationResult,
    choose_new_kid,
    is_nonneg_int,
    parse_row_mac_ring,
    save_row_mac_ring,
    v1_row_mac_digest,
)
from synapse_channel.core.secret_files import SecretFileError, read_secret_file
from synapse_channel.core.secure_path import open_new_owner_only_file

ROW_MAC_KEY_SUFFIX = ".rowmac.key"
"""Suffix of the key file placed beside the event store (``<db>.rowmac.key``)."""

_KEY_HEADER = "synapse-row-mac-v1"
_LOST_KEY_REMEDY = (
    "restore the key file from a trusted copy. Only if it is lost and the log was "
    "reviewed, clear the row MACs (UPDATE events SET mac = NULL) so a new key "
    "starts at the current tip"
)
_KEY_BYTES = KEY_BYTES

__all__ = [
    "LEGACY_V1_KID",
    "ROW_MAC_DOMAIN",
    "ROW_MAC_DOMAIN_V2",
    "ROW_MAC_KEY_SUFFIX",
    "ROW_MAC_RING_SCHEMA",
    "ROW_MAC_ROTATED_KIND",
    "RowMacAuthenticator",
    "RowMacError",
    "RowMacKey",
    "RowMacRing",
    "RowMacRingEntry",
    "RowMacRotationResult",
    "load_or_create_row_mac_key",
    "load_row_mac_key",
    "load_row_mac_ring",
    "rotate_row_mac_material",
    "row_mac_key_path",
    "save_row_mac_ring",
]


@dataclass(frozen=True)
class RowMacKey:
    """The hub's row-authentication key and the first sequence it covers.

    Attributes
    ----------
    key : bytes
        32 secret bytes.
    since_seq : int
        Rows with ``seq`` at or below this value predate the key and are not checked.
    """

    key: bytes
    since_seq: int

    def mac(self, seq: int, ts: float, kind: str, payload: str) -> str:
        """Return the hex MAC of one row as stored."""
        return v1_row_mac_digest(self.key, seq, ts, kind, payload)

    def verify(self, seq: int, ts: object, kind: object, payload: object, mac: object) -> bool:
        """Return whether stored fields carry this key's ASCII MAC.

        Parameters
        ----------
        seq : int
            Stored signed 64-bit sequence.
        ts : object
            Untrusted stored timestamp.
        kind : object
            Untrusted stored kind.
        payload : object
            Untrusted stored encoded payload.
        mac : object
            Untrusted stored MAC.

        Returns
        -------
        bool
            False for malformed stored fields, including non-ASCII MAC text;
            otherwise compare the stored MAC with this key's recomputation.
        """
        if (
            not isinstance(mac, str)
            or not mac.isascii()
            or isinstance(ts, bool)
            or not isinstance(ts, int | float)
            or not isinstance(kind, str)
            or not isinstance(payload, str)
        ):
            return False
        try:
            stamp = float(ts)
        except OverflowError:
            return False
        return hmac.compare_digest(mac, self.mac(seq, stamp, kind, payload))


RowMacAuthenticator = RowMacKey | RowMacRing
"""Either an unrotated v1 :class:`RowMacKey` or a rotated :class:`RowMacRing`."""


def row_mac_key_path(db_path: str | Path) -> Path:
    """Return the default key file for an event store: ``<db>.rowmac.key``."""
    return Path(str(db_path) + ROW_MAC_KEY_SUFFIX)


def _parse_v1(text: str, path: Path) -> RowMacKey:
    parts = text.split()
    if len(parts) != 3 or parts[0] != _KEY_HEADER:
        raise RowMacError(f"row-authentication key {path} is not a {_KEY_HEADER} key")
    try:
        since_seq = int(parts[1])
        key = base64.b64decode(parts[2], validate=True)
    except (ValueError, binascii.Error) as exc:
        raise RowMacError(f"row-authentication key {path} is malformed") from exc
    if since_seq < 0 or len(key) != _KEY_BYTES:
        raise RowMacError(f"row-authentication key {path} is malformed")
    return RowMacKey(key=key, since_seq=since_seq)


def _parse(text: str, path: Path) -> RowMacAuthenticator:
    if text.lstrip().startswith("{"):
        return parse_row_mac_ring(text, path)
    return _parse_v1(text, path)


def load_row_mac_key(path: str | Path) -> RowMacAuthenticator:
    """Read an existing v1 row key or v1 ring file without ever creating one.

    Parameters
    ----------
    path : str | Path
        Existing v1 row key or ring file.

    Returns
    -------
    RowMacAuthenticator
        The row authenticator the file holds.

    Raises
    ------
    RowMacError
        When the file is missing, unreadable, not owner-only or malformed.
    """
    target = Path(path)
    try:
        return _parse(read_secret_file(target, flag="row-authentication key"), target)
    except SecretFileError as exc:
        raise RowMacError(f"cannot read row-authentication key {target}: {exc}") from exc


def load_row_mac_ring(path: str | Path) -> RowMacRing:
    """Read an existing ``synapse-row-mac-ring.v1`` file strictly as a :class:`RowMacRing`.

    Parameters
    ----------
    path : str | Path
        Existing ring file.

    Returns
    -------
    RowMacRing
        The ring the file holds.

    Raises
    ------
    RowMacError
        When the file is missing, unreadable, not owner-only, still in single-key
        v1 format, or malformed.
    """
    target = Path(path)
    loaded = load_row_mac_key(target)
    if not isinstance(loaded, RowMacRing):
        raise RowMacError(
            f"row-authentication key {target} is a single v1 key, not a {ROW_MAC_RING_SCHEMA} ring"
        )
    return loaded


def rotate_row_mac_material(
    current: RowMacAuthenticator,
    *,
    cutoff_seq: int,
    new_kid: str | None = None,
    new_key: bytes | None = None,
) -> tuple[RowMacRing, str, str]:
    """Produce the next :class:`RowMacRing` from either a legacy v1 key or a ring.

    Returns ``(next_ring, old_kid, new_kid)``.
    """
    if isinstance(current, RowMacRing):
        old_kid = current.current_kid
        rotated = current.rotate(cutoff_seq=cutoff_seq, new_kid=new_kid, new_key=new_key)
        return rotated, old_kid, rotated.current_kid
    if not is_nonneg_int(cutoff_seq) or cutoff_seq < current.since_seq:
        raise RowMacError(
            f"rotation cutoff_seq ({cutoff_seq}) must be >= active since_seq ({current.since_seq})"
        )
    chosen_kid = choose_new_kid(new_kid, {LEGACY_V1_KID})
    secret = secrets.token_bytes(KEY_BYTES) if new_key is None else new_key
    legacy = RowMacRingEntry(
        kid=LEGACY_V1_KID,
        format="v1",
        since_seq=current.since_seq,
        until_seq=cutoff_seq,
        state="verify_only",
        key=current.key,
    )
    fresh = RowMacRingEntry(
        kid=chosen_kid,
        format="v2",
        since_seq=cutoff_seq,
        until_seq=None,
        state="active",
        key=secret,
    )
    return RowMacRing(current_kid=chosen_kid, keys=(legacy, fresh)), LEGACY_V1_KID, chosen_kid


def load_or_create_row_mac_key(
    path: str | Path, *, current_max_seq: int, log_has_macs: bool
) -> RowMacAuthenticator:
    """Load the hub's row key or ring, or create a v1 key at the log's current tip.

    Parameters
    ----------
    path : str | Path
        The key file (owner-only).
    current_max_seq : int
        The log's highest sequence; a new key covers only rows after it.
    log_has_macs : bool
        Whether any row already carries a MAC. Then a missing key is an error: a new
        key would silently exempt every existing row.

    Returns
    -------
    RowMacAuthenticator
        The loaded key/ring or newly created v1 key.

    Raises
    ------
    RowMacError
        When the file is unreadable, not owner-only, malformed, missing while the log
        is already authenticated, or cannot be created.
    """
    target = Path(path)
    if target.exists() or target.is_symlink():
        return load_row_mac_key(target)
    if log_has_macs:
        raise RowMacError(
            f"the event log carries authenticated rows but the key {target} is missing; "
            + _LOST_KEY_REMEDY
        )
    key = RowMacKey(key=secrets.token_bytes(_KEY_BYTES), since_seq=max(0, current_max_seq))
    line = f"{_KEY_HEADER} {key.since_seq} {base64.b64encode(key.key).decode('ascii')}\n"
    try:
        descriptor = open_new_owner_only_file(target, strict=True)
    except OSError as exc:
        raise RowMacError(f"cannot create row-authentication key {target}: {exc}") from exc
    with os.fdopen(descriptor, "w", encoding="ascii") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())
    return key
