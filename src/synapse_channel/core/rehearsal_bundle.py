# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — public documents for the isolated signing rehearsal
"""Check public bundles without importing the optional signing backend."""

from __future__ import annotations

import base64
import hashlib

from synapse_channel.core.frame_canonical import frame_canonical_json
from synapse_channel.core.protected_write_json import (
    ProtectedWriteJsonLimits,
    decode_protected_write_json,
)

ROLES = (
    "root",
    "group_intermediate",
    "committer_seat",
    "reviewer",
    "release",
    "rigor_gate",
    "hub_sequencer",
    "uwg_service",
    "revocation_delegate",
    "uwg_witness",
    "approver",
    "observer",
    "custodian",
)
LIMITS = ProtectedWriteJsonLimits(8192, 4, 4096, 64)


def _validate_public(encoded: object, size: int) -> None:
    if not isinstance(encoded, str):
        raise ValueError("expected base64 text")
    raw = base64.b64decode(encoded, validate=True)
    if len(raw) != size or base64.b64encode(raw).decode("ascii") != encoded:
        raise ValueError("wrong key size or padding")


def identity(raw: bytes) -> dict[str, object]:
    """Derive the public identifiers of a canonical, strictly sized hybrid bundle.

    Parameters
    ----------
    raw : bytes
        Exact public JCS document without trailing whitespace.

    Returns
    -------
    dict[str, object]
        Full digest, role-qualified stem and both component key identifiers.

    Raises
    ------
    ValueError
        If the bundle is malformed or outside the supported profiles.
    """
    bundle = decode_protected_write_json(raw, limits=LIMITS)
    if (
        set(bundle) != {"schema", "role", "epoch", "algs", "pubkeys"}
        or frame_canonical_json(bundle) != raw
    ):
        raise ValueError("noncanonical bundle")
    role, epoch = bundle["role"], bundle["epoch"]
    if bundle["schema"] != "gotm-key-bundle.v1" or role not in ROLES:
        raise ValueError("invalid schema or role")
    if type(epoch) is not int or epoch < 1:
        raise ValueError("invalid epoch")
    pq, size = ("ml-dsa-87", 2592) if role == "root" else ("ml-dsa-65", 1952)
    public = bundle["pubkeys"]
    if (
        bundle["algs"] != ["ed25519", pq]
        or not isinstance(public, dict)
        or set(public) != {"ed25519", pq}
    ):
        raise ValueError("invalid algorithms")
    _validate_public(public["ed25519"], 32)
    _validate_public(public[pq], size)
    digest = hashlib.sha256(raw).hexdigest()
    stem = f"gotm:key:{role}:e{epoch}:{digest}"
    return {
        "dry_run": True,
        "digest64": digest,
        "stem": stem,
        "keyids": [f"{stem}:ed25519", f"{stem}:{pq}"],
    }


def generate(role: str, epoch: int) -> tuple[bytes, dict[str, bytes]]:
    """Generate a throwaway pair using the optional OpenSSL-backed primitives.

    Parameters
    ----------
    role : str
        Exact operational or root role.
    epoch : int
        Positive safe integer.

    Returns
    -------
    bytes
        Canonical public bundle.
    dict[str, bytes]
        Owner-only PEM file contents by file name.
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519, mldsa

    pq = "ml-dsa-87" if role == "root" else "ml-dsa-65"
    keys = {
        "ed25519": ed25519.Ed25519PrivateKey.generate(),
        pq: mldsa.MLDSA87PrivateKey.generate()
        if role == "root"
        else mldsa.MLDSA65PrivateKey.generate(),
    }
    public = {
        alg: base64.b64encode(key.public_key().public_bytes_raw()).decode("ascii")
        for alg, key in keys.items()
    }
    bundle = frame_canonical_json(
        {
            "schema": "gotm-key-bundle.v1",
            "role": role,
            "epoch": epoch,
            "algs": list(keys),
            "pubkeys": public,
        }
    )
    identity(bundle)
    pem = {
        f"{alg}.dry-run.key.pem": key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        for alg, key in keys.items()
    }
    return bundle, pem
