# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — narrow-waist signature-suite v1 golden vectors
"""Generate and verify ``tests/fixtures/waist/signature_suite_v1_vectors.json``.

Binary inputs and signatures are stored as lowercase hexadecimal strings so the
fixture is human-inspectable, cross-language neutral, and free of accidental
base64 spelling collisions. Ed25519 vectors are deterministic from fixed seeds;
ML-DSA-65 signing is hedged, so valid composite signatures are recorded once
and verified cryptographically by ``--check``.

Usage::

    PYTHONPATH=src python tools/waist_signature_suite_vectors.py --check
    PYTHONPATH=src python tools/waist_signature_suite_vectors.py --write
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
from pathlib import Path
from typing import Any

from synapse_channel.core.receipt_signing import receipt_key_id
from synapse_channel.core.signature_suite import (
    COMPOSITE_LABEL,
    MAX_DOMAIN_BYTES,
    ML_DSA_AVAILABLE,
    SUITE_ED25519,
    SUITE_HYBRID,
    SignatureSuiteError,
    SuiteKey,
    b64,
    preimage,
    unb64,
    verify,
)

FIXTURE = (
    Path(__file__).resolve().parent.parent
    / "tests"
    / "fixtures"
    / "waist"
    / "signature_suite_v1_vectors.json"
)

_ED25519_SEED = bytes([0x14 + (i % 16) for i in range(32)])
_HYBRID_ED_SEED = bytes([0x24 + (i % 16) for i in range(32)])
_HYBRID_ML_SEED = bytes([0x34 + (i % 16) for i in range(32)])


def _flip_byte(data: bytes, index: int) -> bytes:
    """Return a copy of ``data`` with one bit flipped at ``index``."""
    mutated = bytearray(data)
    mutated[index] ^= 0x01
    return bytes(mutated)


def _valid_case(name: str, key: SuiteKey, domain: str, message: bytes) -> dict[str, Any]:
    """Sign one valid vector case under ``key``."""
    sig = key.sign(domain, message)
    pub = key.public_bytes()
    return {
        "name": name,
        "suite": key.suite,
        "domain": domain,
        "message_hex": message.hex(),
        "public_key_hex": pub.hex(),
        "key_id": key.key_id(),
        "signature_hex": sig.hex(),
        "expected": "valid",
    }


def _plain_hybrid_halves(domain: str, message: bytes) -> bytes:
    """Sign each composite half over the plain Ed25519 preimage (must fail composite verify)."""
    from cryptography.hazmat.primitives.asymmetric import mldsa
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    plain = preimage(SUITE_ED25519, domain, message)
    ed = Ed25519PrivateKey.from_private_bytes(_HYBRID_ED_SEED).sign(plain)
    ml = mldsa.MLDSA65PrivateKey.from_seed_bytes(_HYBRID_ML_SEED).sign(
        plain, context=domain.encode("utf-8")
    )
    return ed + ml


def _neg_case(
    name: str,
    reason: str,
    suite: str,
    domain: str,
    message: bytes,
    pub: bytes,
    sig: bytes,
    expected: str = "false",
) -> dict[str, Any]:
    """Construct one negative signature-suite vector entry."""
    return {
        "name": name,
        "reason": reason,
        "suite": suite,
        "domain": domain,
        "message_hex": message.hex(),
        "public_key_hex": pub.hex(),
        "signature_hex": sig.hex(),
        "expected": expected,
    }


def _invalid_ed25519_and_domain_cases(
    dom: str,
    msg: bytes,
    ed_pub: bytes,
    ed_sig: bytes,
) -> list[dict[str, Any]]:
    """Build negative Ed25519 and domain-rule vectors."""
    return [
        _neg_case(
            "ed25519-flipped-byte",
            "flipped Ed25519 byte",
            SUITE_ED25519,
            dom,
            msg,
            ed_pub,
            _flip_byte(ed_sig, 0),
        ),
        _neg_case(
            "ed25519-truncated-one-byte",
            "Ed25519 truncated 1B",
            SUITE_ED25519,
            dom,
            msg,
            ed_pub,
            ed_sig[:-1],
        ),
        _neg_case(
            "ed25519-checked-as-hybrid", "ed25519 as hybrid", SUITE_HYBRID, dom, msg, ed_pub, ed_sig
        ),
        _neg_case(
            "domain-256-bytes",
            "256-byte domain",
            SUITE_ED25519,
            "d" * (MAX_DOMAIN_BYTES + 1),
            msg,
            ed_pub,
            ed_sig,
            "error",
        ),
        _neg_case(
            "domain-with-nul",
            "NUL byte in domain",
            SUITE_ED25519,
            "synapse\x00domain",
            msg,
            ed_pub,
            ed_sig,
            "error",
        ),
        _neg_case(
            "domain-equals-composite-label",
            "composite label domain",
            SUITE_ED25519,
            COMPOSITE_LABEL.decode("ascii"),
            msg,
            ed_pub,
            ed_sig,
            "error",
        ),
    ]


def _invalid_hybrid_half_cases(
    dom: str,
    msg: bytes,
    hy_pub: bytes,
    hy_sig: bytes,
) -> list[dict[str, Any]]:
    """Build negative hybrid half-corruption, swap, and truncation vectors."""
    ed_h, ml_h = hy_sig[:64], hy_sig[64:]
    return [
        _neg_case(
            "hybrid-flipped-ed25519-half",
            "flipped Ed25519 half",
            SUITE_HYBRID,
            dom,
            msg,
            hy_pub,
            _flip_byte(hy_sig, 3),
        ),
        _neg_case(
            "hybrid-flipped-mldsa-half",
            "flipped ML-DSA-65 half",
            SUITE_HYBRID,
            dom,
            msg,
            hy_pub,
            _flip_byte(hy_sig, 100),
        ),
        _neg_case(
            "hybrid-swapped-halves",
            "swapped composite halves",
            SUITE_HYBRID,
            dom,
            msg,
            hy_pub,
            ml_h + ed_h,
        ),
        _neg_case(
            "hybrid-truncated-one-byte",
            "hybrid truncated 1B",
            SUITE_HYBRID,
            dom,
            msg,
            hy_pub,
            hy_sig[:-1],
        ),
        _neg_case(
            "hybrid-ed25519-half-alone", "Ed25519 half alone", SUITE_HYBRID, dom, msg, hy_pub, ed_h
        ),
        _neg_case(
            "hybrid-mldsa-half-alone", "ML-DSA-65 half alone", SUITE_HYBRID, dom, msg, hy_pub, ml_h
        ),
    ]


def _invalid_hybrid_context_cases(
    dom: str,
    msg: bytes,
    hy_pub: bytes,
    hy_sig: bytes,
) -> list[dict[str, Any]]:
    """Build negative hybrid suite-mismatch, context, and plain-preimage vectors."""
    plain_both = _plain_hybrid_halves(dom, msg)
    other_dom = "synapse.signature-suite.v1.other"
    return [
        _neg_case(
            "hybrid-checked-as-ed25519",
            "hybrid as ed25519",
            SUITE_ED25519,
            dom,
            msg,
            hy_pub,
            hy_sig,
        ),
        _neg_case(
            "hybrid-wrong-domain-context",
            "wrong domain/context",
            SUITE_HYBRID,
            other_dom,
            msg,
            hy_pub,
            hy_sig,
        ),
        _neg_case(
            "hybrid-plain-preimage-halves",
            "plain preimage halves",
            SUITE_HYBRID,
            dom,
            msg,
            hy_pub,
            plain_both,
        ),
        _neg_case(
            "hybrid-mldsa-without-context",
            "ML-DSA-65 no context",
            SUITE_HYBRID,
            dom,
            msg,
            hy_pub,
            hy_sig,
            "mldsa_no_context_false",
        ),
    ]


def _invalid_signature_cases(
    ed_valid: dict[str, Any],
    hy_valid: dict[str, Any],
) -> list[dict[str, Any]]:
    """Build negative signature vectors covering every annex refusal condition."""
    dom = "synapse.signature-suite.v1.test"
    msg = b"narrow-waist-payload"
    ed_pub = bytes.fromhex(str(ed_valid["public_key_hex"]))
    ed_sig = bytes.fromhex(str(ed_valid["signature_hex"]))
    hy_pub = bytes.fromhex(str(hy_valid["public_key_hex"]))
    hy_sig = bytes.fromhex(str(hy_valid["signature_hex"]))
    return [
        *_invalid_ed25519_and_domain_cases(dom, msg, ed_pub, ed_sig),
        *_invalid_hybrid_half_cases(dom, msg, hy_pub, hy_sig),
        *_invalid_hybrid_context_cases(dom, msg, hy_pub, hy_sig),
    ]


def _invalid_base64_cases() -> list[dict[str, str]]:
    """Return the four mandatory non-canonical base64 rejection vectors."""
    sample = b"\xfb\xff\x01"
    std_b64 = base64.b64encode(sample).decode("ascii")
    unpadded = b64(b"a").rstrip("=")
    # One byte 0x00 encodes as "AA=="; setting unused trailing bits yields "AB==".
    nonzero_pad_bits = "AB=="
    trailing_ws = b64(b"abc") + "\n"
    return [
        {"name": "unpadded-base64url", "value": unpadded, "reason": "missing '=' padding"},
        {"name": "standard-plus-slash-alphabet", "value": std_b64, "reason": "uses '+' or '/'"},
        {"name": "nonzero-trailing-pad-bits", "value": nonzero_pad_bits, "reason": "non-zero pad"},
        {"name": "trailing-newline", "value": trailing_ws, "reason": "trailing whitespace"},
    ]


def build_vectors() -> dict[str, Any]:
    """Generate the complete ``synapse.signature-suite.v1`` golden vector bundle."""
    ed_key = SuiteKey(SUITE_ED25519, _ED25519_SEED)
    hy_key = SuiteKey(SUITE_HYBRID, _HYBRID_ED_SEED, _HYBRID_ML_SEED)
    short_domain = "synapse.signature-suite.v1.test"
    max_domain = "d" * MAX_DOMAIN_BYTES
    payload = b"narrow-waist-payload"
    ed_valid = _valid_case("ed25519-short-domain", ed_key, short_domain, payload)
    hy_valid = _valid_case("hybrid-short-domain", hy_key, short_domain, payload)
    valid = [
        ed_valid,
        _valid_case("ed25519-max-255-domain", ed_key, max_domain, payload),
        _valid_case("ed25519-empty-message", ed_key, short_domain, b""),
        hy_valid,
        _valid_case("hybrid-max-255-domain", hy_key, max_domain, payload),
        _valid_case("hybrid-empty-message", hy_key, short_domain, b""),
    ]
    return {
        "contract": "synapse.signature-suite.v1",
        "key_ids": [
            {
                "suite": SUITE_ED25519,
                "public_key_hex": ed_valid["public_key_hex"],
                "key_id": ed_valid["key_id"],
            },
            {
                "suite": SUITE_HYBRID,
                "public_key_hex": hy_valid["public_key_hex"],
                "key_id": hy_valid["key_id"],
            },
        ],
        "valid": valid,
        "invalid": _invalid_signature_cases(ed_valid, hy_valid),
        "invalid_base64": _invalid_base64_cases(),
    }


def _verify_mldsa_no_context_fails(case: dict[str, Any]) -> bool:
    """Confirm the ML-DSA-65 half fails verification when verified without FIPS 204 context."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric import mldsa

    pub = bytes.fromhex(str(case["public_key_hex"]))
    sig = bytes.fromhex(str(case["signature_hex"]))
    msg = bytes.fromhex(str(case["message_hex"]))
    data = preimage(SUITE_HYBRID, str(case["domain"]), msg)
    try:
        mldsa.MLDSA65PublicKey.from_public_bytes(pub[32:]).verify(sig[64:], data)
    except InvalidSignature:
        return True
    return False


def _check_valid_cases(document: dict[str, Any]) -> list[str]:
    """Verify every positive signature and key_id vector in ``document``."""
    errors: list[str] = []
    for entry in document.get("key_ids", []):
        pub = bytes.fromhex(str(entry["public_key_hex"]))
        derived = receipt_key_id(pub)
        if derived != entry["key_id"]:
            errors.append(f"key_id mismatch for {entry['suite']}: {derived} != {entry['key_id']}")
    for case in document.get("valid", []):
        suite = str(case["suite"])
        if suite == SUITE_HYBRID and not ML_DSA_AVAILABLE:
            continue
        pub = bytes.fromhex(str(case["public_key_hex"]))
        sig = bytes.fromhex(str(case["signature_hex"]))
        msg = bytes.fromhex(str(case["message_hex"]))
        if receipt_key_id(pub) != case["key_id"]:
            errors.append(f"valid vector {case['name']}: key_id mismatch")
        if not verify(suite, pub, str(case["domain"]), msg, sig):
            errors.append(f"valid vector {case['name']}: failed verify()")
    return errors


def _check_invalid_cases(document: dict[str, Any]) -> list[str]:
    """Verify every negative signature and non-canonical base64 vector in ``document``."""
    errors: list[str] = []
    for case in document.get("invalid", []):
        suite = str(case["suite"])
        if suite == SUITE_HYBRID and not ML_DSA_AVAILABLE:
            continue
        pub = bytes.fromhex(str(case["public_key_hex"]))
        sig = bytes.fromhex(str(case["signature_hex"]))
        msg = bytes.fromhex(str(case["message_hex"]))
        expected = case["expected"]
        if expected == "false":
            if verify(suite, pub, str(case["domain"]), msg, sig):
                errors.append(f"invalid vector {case['name']}: unexpectedly verified")
        elif expected == "mldsa_no_context_false":
            if not _verify_mldsa_no_context_fails(case):
                errors.append(f"invalid vector {case['name']}: verified without context")
        elif expected == "error":
            try:
                verify(suite, pub, str(case["domain"]), msg, sig)
            except SignatureSuiteError:
                pass
            else:
                errors.append(f"invalid vector {case['name']}: did not raise SignatureSuiteError")
        else:
            errors.append(f"invalid vector {case['name']}: unknown expected {expected!r}")
    for b64_case in document.get("invalid_base64", []):
        try:
            unb64(b64_case["value"], str(b64_case["name"]))
        except SignatureSuiteError:
            pass
        else:
            errors.append(f"invalid_base64 {b64_case['name']}: was accepted")
    return errors


def verify_vectors_document(document: dict[str, Any]) -> list[str]:
    """Verify every vector in ``document`` against ``core.signature_suite``."""
    errors: list[str] = []
    if document.get("contract") != "synapse.signature-suite.v1":
        errors.append("unexpected contract identifier")
    errors.extend(_check_valid_cases(document))
    errors.extend(_check_invalid_cases(document))
    return errors


def main(argv: list[str] | None = None) -> int:
    """Write or verify the golden signature-suite vectors."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", action="store_true", help="Write vectors to the fixture file.")
    group.add_argument("--check", action="store_true", help="Verify the committed fixture file.")
    parser.add_argument("--fixture", type=Path, default=FIXTURE)
    args = parser.parse_args(argv)
    if args.write:
        args.fixture.parent.mkdir(parents=True, exist_ok=True)
        args.fixture.write_text(
            json.dumps(build_vectors(), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        print(f"wrote {args.fixture}")
        return 0
    document = json.loads(args.fixture.read_text(encoding="utf-8"))
    errors = verify_vectors_document(document)
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    print(f"signature-suite vectors OK: {args.fixture}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
