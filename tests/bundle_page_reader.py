# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a reader of evidence bundles written from their page alone
"""Read an evidence bundle with nothing but what ``docs/evidence-bundle.md`` says.

This module imports nothing of the package. When a bundle of the package cannot be read
here, the page and the code disagree.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Mapping
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.mldsa import MLDSA65PublicKey

DOMAIN = b"synapse.evidence-bundle.v1"
HYBRID = "ed25519+ml-dsa-65/v1"


def canonical(document: Mapping[str, Any]) -> bytes:
    """Return the RFC 8785 form of a document whose keys are ASCII and numbers whole."""
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return text.encode("utf-8")


def signed_message(bundle: Mapping[str, Any]) -> bytes:
    """Return what the signature covers: everything but itself and the anchors."""
    left_out = ("signature", "anchor_refs")
    return canonical({name: bundle[name] for name in bundle if name not in left_out})


def digest_of(bundle: Mapping[str, Any]) -> str:
    """Return the digest that names the content of a bundle."""
    return hashlib.sha256(signed_message(bundle)).hexdigest()


def root_from(index: int, size: int, leaf: bytes, path: list[bytes]) -> bytes:
    """Compute the root, from the last element of the path inwards."""
    if size == 1:
        assert not path, "a path that is too long"
        return leaf
    split = 1
    while split * 2 < size:
        split *= 2
    sibling, inner = path[-1], path[:-1]
    if index < split:
        return hashlib.sha256(b"\x01" + root_from(index, split, leaf, inner) + sibling).digest()
    right = root_from(index - split, size - split, leaf, inner)
    return hashlib.sha256(b"\x01" + sibling + right).digest()


def check_signature(bundle: Mapping[str, Any], public_key: bytes) -> None:
    """Raise unless the signature of ``bundle`` verifies under ``public_key``."""
    signature = bundle["signature"]
    assert signature["key_id"] == hashlib.sha256(public_key).hexdigest()[:16]
    value = base64.urlsafe_b64decode(signature["value"])
    message = signed_message(bundle)
    if signature["suite"] == "ed25519":
        Ed25519PublicKey.from_public_bytes(public_key).verify(value, DOMAIN + b"\x00" + message)
        return
    assert signature["suite"] == HYBRID
    parts = (b"SYNAPSE-COMPOSITE-SIG-v1", HYBRID.encode(), DOMAIN, message)
    data = b"\x00".join(parts)
    Ed25519PublicKey.from_public_bytes(public_key[:32]).verify(value[:64], data)
    MLDSA65PublicKey.from_public_bytes(public_key[32:]).verify(value[64:], data, context=DOMAIN)


def read_rows(bundle: Mapping[str, Any], public_key: bytes) -> dict[int, dict[str, Any]]:
    """Check a whole bundle and return its shown rows by their place in the journal."""
    check_signature(bundle, public_key)
    root = bytes.fromhex(bundle["merkle_root"])
    entries = bundle["entries"]
    places = [entry["seq"] for entry in entries]
    assert places == list(range(bundle["from_seq"], bundle["to_seq"] + 1))
    rows: dict[int, dict[str, Any]] = {}
    for entry in entries:
        leaf = bytes.fromhex(entry["leaf_hash"])
        proof = entry["proof"]
        assert proof["tree_size"] == bundle["tree_size"]
        path = [bytes.fromhex(node) for node in proof["path"]]
        assert root_from(proof["index"], proof["tree_size"], leaf, path) == root
        assert entry["stub"] is ("event_json" not in entry)
        if entry["stub"]:
            assert bundle["level"] == "authoritative"
            continue
        text = entry["event_json"]
        assert hashlib.sha256(b"\x00" + text.encode("utf-8")).digest() == leaf
        event = json.loads(text)
        assert set(event) == {"kind", "payload", "seq", "ts"}
        assert (event["seq"], event["kind"]) == (entry["seq"], entry["kind"])
        assert entry["ts_ms"] == round(event["ts"] * 1000)
        rows[entry["seq"]] = {"kind": event["kind"], "row": event["payload"]}
    return rows
