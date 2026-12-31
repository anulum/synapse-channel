# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — shared anulum.aead-envelope.v2 waist vector conformance tests
"""Verify shared ``anulum.aead-envelope.v2`` waist vectors against ``unseal``."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from synapse_channel.core.aead_envelope import (
    AEAD_ENVELOPE_SCHEMA,
    AeadAuthenticationError,
    AeadContext,
    AeadEnvelopeFormatError,
    AeadKeyEntry,
    AeadKeyRing,
    AeadKeyRingError,
    UnsealResult,
    build_aad_v2,
    unseal,
)

_FIXTURE_PATH = (
    Path(__file__).resolve().parent / "fixtures" / "waist" / "aead_envelope_v2_vectors.json"
)
_FIXTURE: dict[str, Any] = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
_VECTORS: list[dict[str, Any]] = list(_FIXTURE["vectors"])


def _build_ring(*, purpose: str | None = None) -> AeadKeyRing:
    """Build the fixture key ring, optionally scoped to an alternate purpose."""
    ring_spec = _FIXTURE["keyring"]
    entries = tuple(
        AeadKeyEntry(
            kid=str(entry["kid"]),
            state=entry["state"],
            key=bytes.fromhex(str(entry["material_hex"])),
        )
        for entry in ring_spec["entries"]
    )
    return AeadKeyRing(
        service=str(ring_spec["service"]),
        purpose=str(ring_spec["purpose"]) if purpose is None else purpose,
        entries=entries,
    )


def test_waist_aead_envelope_v2_vector_inventory() -> None:
    """The shared waist fixture holds eight vectors across accept, seal, ring, and form classes."""
    assert _FIXTURE["contract"] == AEAD_ENVELOPE_SCHEMA
    assert len(_VECTORS) == 8
    counts = Counter(str(vector["core_outcome"]) for vector in _VECTORS)
    assert dict(counts) == {
        "accept": 1,
        "refuse_seal": 2,
        "refuse_ring": 2,
        "refuse_form": 3,
    }
    assert sum(1 for vector in _VECTORS if vector["form_valid"] is True) == 5
    assert sum(1 for vector in _VECTORS if vector["form_valid"] is False) == 3


@pytest.mark.parametrize("vector", _VECTORS, ids=lambda item: str(item["id"]))
def test_waist_aead_envelope_v2_vectors(vector: dict[str, Any]) -> None:
    """Core accepts one vector, refuses four by seal or ring, and refuses three by form."""
    ring = _build_ring()
    context = AeadContext(**vector["context"])
    envelope = str(vector["envelope"])
    outcome = str(vector["core_outcome"])

    if outcome == "accept":
        aad = build_aad_v2(context, "waist-k1")
        assert aad.hex() == vector["aad_hex"]
        assert hashlib.sha256(aad).hexdigest() == vector["aad_sha256"]
        result = unseal(envelope, context=context, ring=ring)
        assert result == UnsealResult(
            plaintext=bytes.fromhex(str(vector["expected_plaintext_hex"])),
            kid="waist-k1",
            needs_rewrap=False,
        )
        return

    if outcome == "refuse_seal":
        kid = envelope.split(":", 2)[1]
        assert hashlib.sha256(build_aad_v2(context, kid)).hexdigest() == vector["aad_sha256"]
        with pytest.raises(AeadAuthenticationError):
            unseal(envelope, context=context, ring=ring)
        return

    if outcome == "refuse_ring":
        kid = envelope.split(":", 2)[1]
        assert hashlib.sha256(build_aad_v2(context, kid)).hexdigest() == vector["aad_sha256"]
        with pytest.raises(AeadKeyRingError):
            unseal(envelope, context=context, ring=ring)
        if vector["id"] == "changed-header-purpose-aad":
            alternate_ring = _build_ring(purpose=context.purpose)
            with pytest.raises(AeadAuthenticationError):
                unseal(envelope, context=context, ring=alternate_ring)
        return

    assert outcome == "refuse_form"
    with pytest.raises(AeadEnvelopeFormatError):
        unseal(envelope, context=context, ring=ring)
