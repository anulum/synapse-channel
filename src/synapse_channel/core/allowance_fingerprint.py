# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — keyed fingerprints of vendor sign-ins for allowance readings
"""Derive owner-keyed fingerprints that tell vendor accounts apart without naming them.

A reading's account label is chosen by the operator. The fingerprint records
which vendor account the reading's configuration was actually signed in to.
It is an HMAC-SHA256 under an owner key that the owner copies to each of
their machines, so the same account gives the same fingerprint everywhere
while the vendor's own identifier never leaves the collector's memory.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
from pathlib import Path
from typing import Final, Literal

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.private_dir import PrivateDirError, ensure_private_dir
from synapse_channel.core.secure_path import (
    SecurePathError,
    apply_owner_only_file,
    assert_owner_only_dir_path,
    read_owner_only_file_bytes,
)

FINGERPRINT_KEY_BYTES: Final = 32
"""Size of the owner key in bytes."""

FINGERPRINT_DOMAIN: Final = "synapse.allowance-account-fingerprint.v1"
"""Domain separator bound into every fingerprint."""

FINGERPRINT: Final = re.compile(r"hmac-sha256:[0-9a-f]{64}")
"""The only accepted fingerprint spelling."""

FingerprintReason = Literal["no_fingerprint_key", "identity_unavailable", "identity_unsupported"]
FINGERPRINT_REASONS: Final[frozenset[str]] = frozenset(
    {"no_fingerprint_key", "identity_unavailable", "identity_unsupported"}
)
"""Stable reasons for a reading that carries no fingerprint."""


class AllowanceFingerprintError(SynapseError, ValueError):
    """The owner fingerprint key cannot be created or read safely."""

    code = "allowance_fingerprint"


def default_fingerprint_key_path() -> Path:
    """Return the per-user key path beside the owner's routing configuration."""
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return config / "synapse" / "allowance-fingerprint.key"


def key_digest(key: bytes) -> str:
    """Return a digest that proves two machines hold the same key without revealing it."""
    return "sha256:" + hashlib.sha256(FINGERPRINT_DOMAIN.encode("ascii") + b"\0" + key).hexdigest()


def account_fingerprint(key: bytes, vendor: str, identity: tuple[str, ...]) -> str:
    """Return the keyed fingerprint of one vendor account identity.

    Parameters
    ----------
    key : bytes
        The owner's fingerprint key.
    vendor : str
        Vendor identifier, as in allowance snapshots.
    identity : tuple[str, ...]
        Stable, non-secret account identifiers read from the vendor tool.

    Returns
    -------
    str
        ``hmac-sha256:`` followed by 64 lowercase hexadecimal digits.

    Raises
    ------
    AllowanceFingerprintError
        If the key is not exactly 32 bytes, or the identity is empty or has an
        empty part.
    """
    if len(key) != FINGERPRINT_KEY_BYTES:
        raise AllowanceFingerprintError("fingerprint key must hold exactly 32 bytes")
    if not identity or any(not part for part in identity):
        raise AllowanceFingerprintError("an account identity needs nonempty parts")
    message = json.dumps([FINGERPRINT_DOMAIN, vendor, *identity], ensure_ascii=True)
    return "hmac-sha256:" + hmac.new(key, message.encode("ascii"), hashlib.sha256).hexdigest()


def parse_fingerprint(value: object) -> str | None:
    """Return a well-formed fingerprint or no fingerprint."""
    return value if isinstance(value, str) and FINGERPRINT.fullmatch(value) else None


def read_fingerprint_key(path: Path) -> bytes | None:
    """Read the owner key, or report that none is installed.

    A missing file means fingerprints are not configured on this machine.
    Any other problem, such as loose permissions, a link or a wrong size, is
    refused so that a damaged key never yields fingerprints silently.
    """
    if not path.exists() and not path.is_symlink():
        return None
    try:
        return read_owner_only_file_bytes(
            path,
            purpose="allowance fingerprint key",
            expected_size=FINGERPRINT_KEY_BYTES,
            require_single_link=True,
        )
    except (SecurePathError, OSError) as exc:
        raise AllowanceFingerprintError(f"cannot use allowance fingerprint key: {exc}") from exc


def create_fingerprint_key(path: Path) -> str:
    """Create a new random owner key without replacing an existing one.

    The key is written in full to a private temporary file and then linked
    into place, so the key file either does not exist or is complete. A
    missing directory is created owner-only; an existing one must already be
    owner-only and is never changed.

    Parameters
    ----------
    path : Path
        Key file to create; its parent directory is kept owner-only.

    Returns
    -------
    str
        The new key's digest, for comparison with other machines.

    Raises
    ------
    AllowanceFingerprintError
        If the key directory is unsafe, or the key already exists.
    """
    purpose = "allowance fingerprint key directory"
    try:
        if path.parent.exists():
            assert_owner_only_dir_path(path.parent, purpose=purpose)
        else:
            ensure_private_dir(path.parent, parents=True, purpose=purpose)
    except (PrivateDirError, SecurePathError) as exc:
        raise AllowanceFingerprintError(str(exc)) from exc
    key = secrets.token_bytes(FINGERPRINT_KEY_BYTES)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=".fingerprint-", suffix=".tmp"
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(key)
            handle.flush()
            os.fsync(handle.fileno())
        apply_owner_only_file(temporary)
        try:
            os.link(temporary, path)
        except FileExistsError as exc:
            raise AllowanceFingerprintError(
                f"allowance fingerprint key already exists: {path}"
            ) from exc
    finally:
        temporary.unlink(missing_ok=True)
    return key_digest(key)
