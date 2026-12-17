# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — a release receipt's signature over its whole body
"""Sign and verify the body of a release receipt, not only its log commitment.

The commitment signature (:mod:`synapse_channel.core.receipt_signing`) covers
the coordination-log root alone, so a fabricated receipt carrying a genuine
``(merkle, merkle_signature)`` pair verified. The body signature covers every
field of the receipt except the two signatures, the commitment included.

The signed bytes follow the profile ``synapse.release-receipt.body.v1``:
:data:`RECEIPT_BODY_DOMAIN`, then the UTF-8 encoding of the receipt as JSON
with sorted keys, compact separators, non-ASCII characters kept, and no NaN or
Infinity. Floats use Python's shortest round-trip form, so reading a receipt
back from its file reproduces the bytes; a verifier written in another language
must reproduce that form too (exponent forms such as ``1e-07`` differ from
ECMAScript's). A string holding a lone surrogate cannot be encoded and is
refused.
"""

import base64
import copy
import json
from collections.abc import Mapping
from typing import NamedTuple

from synapse_channel.core.aef_verdict import AefVerdictCode
from synapse_channel.core.receipt_signing import (
    RECEIPT_SIGNATURE_ALGORITHM,
    RECEIPT_SIGNATURE_VERSION,
    ReceiptSigningError,
    ReceiptSigningKey,
)

RECEIPT_BODY_DOMAIN = b"synapse-channel:release-receipt-body:v1\n"
"""Domain prefix of the body signature, distinct from the commitment's."""

RECEIPT_BODY_PROFILE = "synapse.release-receipt.body.v1"
"""Name of the canonical form the body signature covers."""

LEGACY_REASON = (
    "this receipt's signature covers only the log commitment, not the receipt; "
    "re-create it with this release's verify-release"
)
"""Reason given for a receipt that carries a commitment signature only."""


class ReceiptBodyCheck(NamedTuple):
    """The outcome of verifying a receipt's body signature.

    Attributes
    ----------
    status : str
        ``"pass"`` when a trusted key's signature verifies over the body,
        ``"fail"`` for any defect, ``"legacy"`` when the receipt carries only a
        commitment signature, and ``"not_applicable"`` when it carries neither.
    reason : str
        One line explaining the outcome.
    key_id : str, default=""
        The envelope's key id when one was present; empty otherwise.
    verdict : AefVerdictCode, default=AefVerdictCode.MALFORMED
        ``VALID_LEGACY`` for a pass; otherwise the closest refusal code.
    """

    status: str
    reason: str
    key_id: str = ""
    verdict: AefVerdictCode = AefVerdictCode.MALFORMED


def canonical_receipt_body_bytes(receipt: Mapping[str, object]) -> bytes:
    """Return the domain-separated bytes the body signature covers.

    Parameters
    ----------
    receipt : Mapping[str, object]
        Receipt whose body is canonicalised; it is not modified.

    Returns
    -------
    bytes
        The domain label followed by the canonical body.

    Raises
    ------
    ReceiptSigningError
        When the body holds a NaN or an infinity, a value JSON cannot hold, or a
        string that UTF-8 cannot encode (a lone surrogate).
    """
    body = copy.deepcopy(dict(receipt))
    verification = body.get("verification")
    if isinstance(verification, Mapping):
        unsigned = dict(verification)
        unsigned.pop("body_signature", None)
        unsigned.pop("merkle_signature", None)
        body["verification"] = unsigned
    try:
        text = json.dumps(
            body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
        return RECEIPT_BODY_DOMAIN + text.encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ReceiptSigningError(f"receipt body cannot be canonicalised: {exc}") from exc


def sign_receipt_body(
    receipt: Mapping[str, object], *, key: ReceiptSigningKey
) -> dict[str, object]:
    """Sign a receipt's body and return the ``verification.body_signature`` envelope."""
    signature = key.private_key.sign(canonical_receipt_body_bytes(receipt))
    return {
        "version": RECEIPT_SIGNATURE_VERSION,
        "algorithm": RECEIPT_SIGNATURE_ALGORITHM,
        "key_id": key.key_id,
        "value": base64.b64encode(signature).decode("ascii"),
    }


def check_receipt_body_signature(
    receipt: Mapping[str, object],
    *,
    trusted_keys: Mapping[str, bytes],
) -> ReceiptBodyCheck:
    """Verify a receipt's body signature against trusted hub keys.

    Deny-by-default: a malformed envelope, an untrusted key, a body that
    cannot be canonicalised or a signature that does not verify is ``fail``.
    A receipt with only a commitment signature is ``legacy``; one with no
    signature is ``not_applicable``.
    """
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    verification = receipt.get("verification")
    if not isinstance(verification, Mapping):
        verification = {}
    envelope = verification.get("body_signature")
    if envelope is None:
        if verification.get("merkle_signature") is not None:
            return ReceiptBodyCheck(status="legacy", reason=LEGACY_REASON)
        return ReceiptBodyCheck(status="not_applicable", reason="receipt carries no signature")
    if not isinstance(envelope, Mapping):
        return ReceiptBodyCheck(status="fail", reason="body signature is not an object")
    key_id = str(envelope.get("key_id") or "")
    if (
        envelope.get("version") != RECEIPT_SIGNATURE_VERSION
        or envelope.get("algorithm") != RECEIPT_SIGNATURE_ALGORITHM
    ):
        return ReceiptBodyCheck(
            status="fail",
            reason="body signature names an unsupported version or algorithm",
            key_id=key_id,
            verdict=AefVerdictCode.UNSUPPORTED_VERSION,
        )
    public_key = trusted_keys.get(key_id)
    if public_key is None:
        return ReceiptBodyCheck(
            status="fail",
            reason=f"receipt body signed by an untrusted key: {key_id or '(missing key_id)'}",
            key_id=key_id,
            verdict=AefVerdictCode.UNKNOWN_KEY,
        )
    try:
        signature = base64.b64decode(str(envelope.get("value") or ""), validate=True)
        signed = canonical_receipt_body_bytes(receipt)
        Ed25519PublicKey.from_public_bytes(public_key).verify(signature, signed)
    except (ValueError, ReceiptSigningError, InvalidSignature) as exc:
        return ReceiptBodyCheck(
            status="fail",
            reason=f"receipt body signature does not verify: {type(exc).__name__}",
            key_id=key_id,
            verdict=AefVerdictCode.INVALID_SIGNATURE,
        )
    return ReceiptBodyCheck(
        status="pass",
        reason=f"hub key {key_id} signed this receipt's body and its commitment",
        key_id=key_id,
        verdict=AefVerdictCode.VALID_LEGACY,
    )
