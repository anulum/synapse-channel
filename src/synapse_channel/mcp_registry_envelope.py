# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — static registry signature and trust envelopes
"""Validate bounded registry envelopes without authenticating historical signatures."""

from __future__ import annotations

import base64
import binascii

from synapse_channel.core.aef_canonical import canonicalize_json
from synapse_channel.core.mcp_config_signing import parse_ed25519_trust_bundle
from synapse_channel.core.protocol import loads_document
from synapse_channel.mcp_registry_schema import object_fields, text, validate_document

REGISTRY_LIMIT = 1_048_576
"""Maximum accepted signed registry JSON size in bytes."""


def registry_trust(value: object) -> dict[str, bytes]:
    """Validate explicitly provisioned or authenticated rotation public keys.

    Parameters
    ----------
    value : object
        Versioned bundle with one or two distinct public keys.

    Returns
    -------
    dict[str, bytes]
        Usable Ed25519 public keys by identifier, excluding revoked keys.

    Raises
    ------
    ValueError
        Invalid bundle, duplicate keys, excessive keys or no usable key.
    """
    bundle = object_fields(value, {"version", "keys"})
    keys = bundle["keys"]
    if not isinstance(keys, list) or not 1 <= len(keys) <= 2:
        raise ValueError("registry trust requires one or two keys")
    parsed = parse_ed25519_trust_bundle(bundle, label="registry", error=ValueError)
    if not parsed:
        raise ValueError("registry trust must retain a usable key")
    return parsed


def registry_document(raw: bytes) -> tuple[bytes, dict[str, object], str, bytes]:
    """Parse canonical data and static envelopes without promoting any trust.

    Parameters
    ----------
    raw : bytes
        Bounded signed registry JSON with the integer-only canonical profile.

    Returns
    -------
    tuple[bytes, dict[str, object], str, bytes]
        Canonical bytes, structured document, key identifier and raw signature.
        The signature has not been authenticated.

    Raises
    ------
    ValueError
        Invalid data, schema, signature encoding or announced bundle syntax.
    """
    if len(raw) > REGISTRY_LIMIT:
        raise ValueError("registry exceeds its size limit")
    canonical = canonicalize_json(raw)
    document = validate_document(loads_document(canonical))
    signature = object_fields(document["signature"], {"version", "algorithm", "key_id", "value"})
    if (
        type(signature["version"]) is not int
        or signature["version"] != 1
        or signature["algorithm"] != "ed25519"
    ):
        raise ValueError("registry signature algorithm or version is invalid")
    key_id = text(signature["key_id"], identifier=True)
    if "next_trust_bundle" in document:
        registry_trust(document["next_trust_bundle"])
    value = text(signature["value"])
    try:
        decoded = base64.b64decode(value, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("registry signature encoding is invalid") from exc
    if len(decoded) != 64 or base64.b64encode(decoded).decode("ascii") != value:
        raise ValueError("registry signature must be raw Ed25519")
    return canonical, document, key_id, decoded
