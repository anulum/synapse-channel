# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — generator for frozen anulum.aead-envelope.v2 golden vectors
"""Generate frozen cross-language golden vectors for ``anulum.aead-envelope.v2``.

This helper lives solely under ``tests/`` and is never exported from the
package. Public ``seal()`` functions deliberately accept no ``nonce=``
parameter; frozen recorded envelopes for cross-language unseal verification
are generated once here using ``cryptography`` AES-256-GCM directly.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import struct
from pathlib import Path
from typing import Any, TypedDict

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

AAD_DOMAIN_V2 = b"ANULUM:AEAD-ENVELOPE:v2\x00"
KEY_DERIVE_DOMAIN_V2 = b"ANULUM:KEY-DERIVE:v2\x00"
VERSION_BYTE_V2 = b"\x02"


class _VectorSpec(TypedDict):
    id: str
    key: bytes
    kid: str
    nonce: bytes
    service: str
    purpose: str
    tenant_id: str
    entity_id: str
    plaintext: bytes


def _u32_field(value: str) -> bytes:
    encoded = value.encode("utf-8")
    return struct.pack(">I", len(encoded)) + encoded


def _aad_v2(*, service: str, purpose: str, tenant_id: str, entity_id: str, kid: str) -> bytes:
    return (
        AAD_DOMAIN_V2
        + _u32_field(service)
        + _u32_field(purpose)
        + _u32_field(tenant_id)
        + _u32_field(entity_id)
        + _u32_field(kid)
        + VERSION_BYTE_V2
    )


def _hkdf_sha256(ikm: bytes, *, length: int, info: bytes = b"", salt: bytes = b"") -> bytes:
    actual_salt = salt if salt else (b"\x00" * hashlib.sha256().digest_size)
    prk = hmac.new(actual_salt, ikm, hashlib.sha256).digest()
    okm = bytearray()
    previous = b""
    counter = 1
    while len(okm) < length:
        previous = hmac.new(prk, previous + info + bytes([counter]), hashlib.sha256).digest()
        okm.extend(previous)
        counter += 1
    return bytes(okm[:length])


def _derive_key(root_key: bytes, *, service: str, purpose: str, kid: str) -> bytes:
    info = KEY_DERIVE_DOMAIN_V2 + _u32_field(service) + _u32_field(purpose) + _u32_field(kid)
    return _hkdf_sha256(root_key, length=32, info=info)


def _encode_envelope(kid: str, nonce: bytes, ciphertext_and_tag: bytes) -> str:
    b64 = base64.urlsafe_b64encode(nonce + ciphertext_and_tag).rstrip(b"=").decode("ascii")
    return f"v2:{kid}:{b64}"


def build_vectors() -> dict[str, Any]:
    """Return the deterministic frozen vector document for ``anulum.aead-envelope.v2``."""
    raw_key_1 = bytes.fromhex("000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f")
    raw_key_2 = bytes.fromhex("f0e1d2c3b4a5968778695a4b3c2d1e0f00112233445566778899aabbccddeeff")
    root_key = bytes.fromhex("a1b2c3d4e5f60718293a4b5c6d7e8f909182736455463728190a0b1c2d3e4f50")

    derived_key = _derive_key(
        root_key,
        service="synapse-channel",
        purpose="secret_broker_value",
        kid="sb-2026-11",
    )

    specs: list[_VectorSpec] = [
        {
            "id": "basic-ascii-secret",
            "key": raw_key_1,
            "kid": "k-2026-01",
            "nonce": bytes.fromhex("000102030405060708090a0b"),
            "service": "synapse-channel",
            "purpose": "secret_broker_value",
            "tenant_id": "tenant-alpha",
            "entity_id": "secret:api-token:v1",
            "plaintext": b"anulum-secret-payload-v2",
        },
        {
            "id": "empty-plaintext",
            "key": raw_key_1,
            "kid": "k-2026-01",
            "nonce": bytes.fromhex("1112131415161718191a1b1c"),
            "service": "remanentia-portal",
            "purpose": "mfa_totp_secret",
            "tenant_id": "single-tenant:remanentia-portal",
            "entity_id": "user:u-42:mfa_totp_secret",
            "plaintext": b"",
        },
        {
            "id": "binary-utf8-and-nul",
            "key": raw_key_2,
            "kid": "rot.02_eu",
            "nonce": bytes.fromhex("cafebabefacedbaddecaf888"),
            "service": "scpn-studio",
            "purpose": "mfa_secret",
            "tenant_id": "org-eu-01",
            "entity_id": "account:acc-99:mfa_secret",
            "plaintext": b"\x00\x01\xffMiroslav \xc5\xa0otek\x00binary",
        },
        {
            "id": "hkdf-derived-purpose-key",
            "key": derived_key,
            "kid": "sb-2026-11",
            "nonce": bytes.fromhex("a0a1a2a3a4a5a6a7a8a9aaab"),
            "service": "synapse-channel",
            "purpose": "secret_broker_value",
            "tenant_id": "cell-ch-01",
            "entity_id": "secret:db-pass:v3",
            "plaintext": b"hkdf-separated-secret-bytes",
        },
        {
            "id": "hub-cell-service-carrier",
            "key": raw_key_1,
            "kid": "cell-2026-11",
            "nonce": bytes.fromhex("0123456789abcdef01234567"),
            "service": "synapse-hub:cell-ch-01",
            "purpose": "journal_subject_payload",
            "tenant_id": "cell-ch-01",
            "entity_id": "event:seq-42",
            "plaintext": b"cell-bound-hub-envelope-payload",
        },
    ]

    positive: list[dict[str, Any]] = []
    for spec in specs:
        aad = _aad_v2(
            service=spec["service"],
            purpose=spec["purpose"],
            tenant_id=spec["tenant_id"],
            entity_id=spec["entity_id"],
            kid=spec["kid"],
        )
        ct = AESGCM(spec["key"]).encrypt(spec["nonce"], spec["plaintext"], aad)
        envelope = _encode_envelope(spec["kid"], spec["nonce"], ct)
        positive.append(
            {
                "id": spec["id"],
                "material_hex": spec["key"].hex(),
                "kid": spec["kid"],
                "context": {
                    "service": spec["service"],
                    "purpose": spec["purpose"],
                    "tenant_id": spec["tenant_id"],
                    "entity_id": spec["entity_id"],
                },
                "aad_hex": aad.hex(),
                "envelope": envelope,
                "expected_plaintext_hex": spec["plaintext"].hex(),
            }
        )

    base = positive[0]
    base_b64 = base["envelope"].split(":", 2)[2]
    base_raw = bytearray(base64.urlsafe_b64decode(base_b64 + "=" * (-len(base_b64) % 4)))

    flip_nonce = bytearray(base_raw)
    flip_nonce[0] ^= 0x01
    flip_ct = bytearray(base_raw)
    flip_ct[12] ^= 0x80
    flip_tag = bytearray(base_raw)
    flip_tag[-1] ^= 0x01

    wrong_version_aad = (
        _aad_v2(
            service=base["context"]["service"],
            purpose=base["context"]["purpose"],
            tenant_id=base["context"]["tenant_id"],
            entity_id=base["context"]["entity_id"],
            kid=base["kid"],
        )[:-1]
        + b"\x01"
    )
    wrong_version_ct = AESGCM(raw_key_1).encrypt(
        bytes.fromhex("000102030405060708090a0b"),
        b"anulum-secret-payload-v2",
        wrong_version_aad,
    )
    wrong_version_env = _encode_envelope(
        base["kid"],
        bytes.fromhex("000102030405060708090a0b"),
        wrong_version_ct,
    )

    negative = [
        {
            "id": "tamper-service",
            "reason": "auth",
            "material_hex": base["material_hex"],
            "kid": base["kid"],
            "context": {**base["context"], "service": "other-service"},
            "envelope": base["envelope"],
        },
        {
            "id": "tamper-purpose",
            "reason": "auth",
            "material_hex": base["material_hex"],
            "kid": base["kid"],
            "context": {**base["context"], "purpose": "other-purpose"},
            "envelope": base["envelope"],
        },
        {
            "id": "tamper-tenant-id",
            "reason": "auth",
            "material_hex": base["material_hex"],
            "kid": base["kid"],
            "context": {**base["context"], "tenant_id": "tenant-beta"},
            "envelope": base["envelope"],
        },
        {
            "id": "tamper-entity-id",
            "reason": "auth",
            "material_hex": base["material_hex"],
            "kid": base["kid"],
            "context": {**base["context"], "entity_id": "secret:api-token:v2"},
            "envelope": base["envelope"],
        },
        {
            "id": "tamper-header-kid",
            "reason": "auth",
            "material_hex": base["material_hex"],
            "kid": "k-other",
            "context": base["context"],
            "envelope": f"v2:k-other:{base_b64}",
        },
        {
            "id": "tamper-aad-version-byte",
            "reason": "auth",
            "material_hex": base["material_hex"],
            "kid": base["kid"],
            "context": base["context"],
            "envelope": wrong_version_env,
        },
        {
            "id": "tamper-nonce-byte",
            "reason": "auth",
            "material_hex": base["material_hex"],
            "kid": base["kid"],
            "context": base["context"],
            "envelope": _encode_envelope(
                base["kid"], bytes(flip_nonce[:12]), bytes(flip_nonce[12:])
            ),
        },
        {
            "id": "tamper-ciphertext-byte",
            "reason": "auth",
            "material_hex": base["material_hex"],
            "kid": base["kid"],
            "context": base["context"],
            "envelope": _encode_envelope(base["kid"], bytes(flip_ct[:12]), bytes(flip_ct[12:])),
        },
        {
            "id": "tamper-tag-byte",
            "reason": "auth",
            "material_hex": base["material_hex"],
            "kid": base["kid"],
            "context": base["context"],
            "envelope": _encode_envelope(base["kid"], bytes(flip_tag[:12]), bytes(flip_tag[12:])),
        },
        {
            "id": "format-truncated-below-28-bytes",
            "reason": "format",
            "material_hex": base["material_hex"],
            "kid": base["kid"],
            "context": base["context"],
            "envelope": f"v2:{base['kid']}:"
            + base64.urlsafe_b64encode(b"\x00" * 27).rstrip(b"=").decode("ascii"),
        },
        {
            "id": "format-padded-base64",
            "reason": "format",
            "material_hex": base["material_hex"],
            "kid": base["kid"],
            "context": base["context"],
            "envelope": base["envelope"] + "=",
        },
        {
            "id": "format-legacy-prefix-v1",
            "reason": "format",
            "material_hex": base["material_hex"],
            "kid": base["kid"],
            "context": base["context"],
            "envelope": f"v1:{base['kid']}:{base_b64}",
        },
        {
            "id": "format-unprefixed-plaintext",
            "reason": "format",
            "material_hex": base["material_hex"],
            "kid": base["kid"],
            "context": base["context"],
            "envelope": "plaintext-must-never-pass-through",
        },
    ]

    return {
        "schema": "anulum.aead-envelope.v2.vectors",
        "description": (
            "Frozen cross-language golden vectors for anulum.aead-envelope.v2 "
            "(AES-256-GCM, 6-field length-prefixed AAD, RFC 5869 HKDF-SHA256)."
        ),
        "hkdf_purpose_derivation": {
            "ikm_hex": root_key.hex(),
            "service": "synapse-channel",
            "purpose": "secret_broker_value",
            "kid": "sb-2026-11",
            "derived_hex": derived_key.hex(),
        },
        "positive": positive,
        "negative": negative,
    }


def main() -> None:
    """Write the frozen vector fixture JSON under ``tests/fixtures/``."""
    out = Path(__file__).resolve().parent / "fixtures" / "aead_envelope_v2_vectors.json"
    rendered = json.dumps(build_vectors(), indent=2, ensure_ascii=True) + "\n"
    out.write_text(rendered, encoding="utf-8")


if __name__ == "__main__":
    main()
