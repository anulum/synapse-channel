# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — verified signed registry documents
"""Authenticate bounded registry documents with the existing canonicalizer."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from dataclasses import dataclass

from synapse_channel.core.aef_canonical import canonical_json, canonicalize_json
from synapse_channel.core.mcp_config_signing import parse_ed25519_trust_bundle
from synapse_channel.mcp_registry_schema import object_fields, text, validate_document

REGISTRY_DOMAIN = b"SYNAPSE-CHANNEL:MCP-REGISTRY:v1\x00"
"""Domain separator for raw Ed25519 registry signatures."""

REGISTRY_LIMIT = 1_048_576
"""Maximum accepted signed registry JSON size in bytes."""


@dataclass(frozen=True)
class VerifiedRegistry:
    """An authenticated immutable registry snapshot.

    Parameters
    ----------
    generation : int
        Accepted positive generation number.
    digest : str
        Complete signed-payload SHA-256 digest.
    key_id : str
        Verified signing key identifier.
    canonical : bytes
        Authenticated canonical JSON bytes.
    """

    generation: int
    digest: str
    key_id: str
    canonical: bytes

    def document(self) -> dict[str, object]:
        """Return a fresh JSON projection of authenticated bytes.

        Returns
        -------
        dict[str, object]
            Detached data whose mutation cannot alter this snapshot.
        """
        value: dict[str, object] = json.loads(self.canonical)
        return value


def registry_trust(value: object) -> dict[str, bytes]:
    """Validate explicit owner trust or an authenticated rotation bundle.

    Parameters
    ----------
    value : object
        Versioned bundle with one or two public keys.

    Returns
    -------
    dict[str, bytes]
        Distinct usable Ed25519 public keys by identifier.

    Raises
    ------
    ValueError
        Invalid bundle, duplicate keys or no usable key.
    """
    bundle = object_fields(value, {"version", "keys"})
    keys = bundle["keys"]
    if not isinstance(keys, list) or not 1 <= len(keys) <= 2:
        raise ValueError("registry trust requires one or two keys")
    parsed = parse_ed25519_trust_bundle(bundle, label="registry", error=ValueError)
    if not parsed:
        raise ValueError("registry trust must retain a usable key")
    return parsed


def verify_registry(raw: bytes, trust: object) -> VerifiedRegistry:
    """Verify the schema, full canonical payload and raw Ed25519 signature.

    Parameters
    ----------
    raw : bytes
        Bounded UTF-8 registry JSON; duplicate keys and non-integer numbers fail.
    trust : object
        Explicit trusted public-key bundle, never taken from unverified content.

    Returns
    -------
    VerifiedRegistry
        Authenticated generation, signer, payload digest and immutable bytes.

    Raises
    ------
    ValueError
        Invalid data, trust, schema, algorithm or signature.
    ImportError
        The optional cryptography dependency is unavailable.
    """
    if len(raw) > REGISTRY_LIMIT:
        raise ValueError("registry exceeds its size limit")
    canonical = canonicalize_json(raw)
    document = validate_document(json.loads(canonical))
    signature = object_fields(document["signature"], {"version", "algorithm", "key_id", "value"})
    if (
        type(signature["version"]) is not int
        or signature["version"] != 1
        or signature["algorithm"] != "ed25519"
    ):
        raise ValueError("registry signature algorithm or version is invalid")
    key_id = text(signature["key_id"], identifier=True)
    keys = registry_trust(trust)
    if key_id not in keys:
        raise ValueError("registry signer is not trusted")
    if "next_trust_bundle" in document:
        registry_trust(document["next_trust_bundle"])
    value = text(signature["value"])
    try:
        decoded = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("registry signature encoding is invalid") from exc
    if len(decoded) != 64 or base64.b64encode(decoded).decode("ascii") != value:
        raise ValueError("registry signature must be raw Ed25519")
    payload = dict(document)
    payload["signature"] = {key: item for key, item in signature.items() if key != "value"}
    signed = canonical_json(payload)
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        Ed25519PublicKey.from_public_bytes(keys[key_id]).verify(decoded, REGISTRY_DOMAIN + signed)
    except InvalidSignature as exc:
        raise ValueError("registry signature verification failed") from exc
    generation = document["generation"]
    assert isinstance(generation, int)
    return VerifiedRegistry(
        generation, "sha256:" + hashlib.sha256(signed).hexdigest(), key_id, canonical
    )
