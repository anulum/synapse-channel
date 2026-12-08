# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — verified signed registry documents
"""Authenticate bounded registry documents with the existing canonicalizer."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from synapse_channel.core.aef_canonical import canonical_json
from synapse_channel.core.protocol import loads_document
from synapse_channel.mcp_registry_envelope import (
    REGISTRY_LIMIT as REGISTRY_LIMIT,
)
from synapse_channel.mcp_registry_envelope import (
    registry_document,
)
from synapse_channel.mcp_registry_envelope import (
    registry_trust as registry_trust,
)
from synapse_channel.mcp_registry_schema import object_fields

REGISTRY_DOMAIN = b"SYNAPSE-CHANNEL:MCP-REGISTRY:v1\x00"
"""Domain separator for raw Ed25519 registry signatures."""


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
        value: dict[str, object] = loads_document(self.canonical)
        return value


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
    canonical, document, key_id, decoded = registry_document(raw)
    signature = object_fields(document["signature"], {"version", "algorithm", "key_id", "value"})
    keys = registry_trust(trust)
    if key_id not in keys:
        raise ValueError("registry signer is not trusted")
    if (
        "next_trust_bundle" in document
        and registry_trust(document["next_trust_bundle"]).get(key_id) != keys[key_id]
    ):
        raise ValueError("registry announcement revokes or replaces its signer")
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
