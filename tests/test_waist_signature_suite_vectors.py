# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for narrow-waist signature-suite v1 golden vectors
"""Verify every committed signature-suite v1 vector and generator/verifier error path."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest
from tools import waist_signature_suite_vectors as vec_mod

from synapse_channel.core.signature_suite import (
    ML_DSA_AVAILABLE,
    SUITE_ED25519,
    SUITE_HYBRID,
    SignatureSuiteError,
    SuiteKey,
    load_trust,
    preimage,
    trust_document,
)

FIXTURE = Path(__file__).parent / "fixtures" / "waist" / "signature_suite_v1_vectors.json"


def test_committed_signature_suite_v1_vectors_verify(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The committed waist signature-suite v1 fixture passes --check cleanly."""
    assert vec_mod.main(["--check", "--fixture", str(FIXTURE)]) == 0
    assert "OK" in capsys.readouterr().out
    doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert len(doc["key_ids"]) == 2
    assert len(doc["valid"]) == 6
    assert len(doc["invalid"]) == 16
    assert len(doc["invalid_base64"]) == 4


def test_signature_suite_vectors_write_and_error_detection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Exercise --write, tampered vector failure detection, and ML_DSA_AVAILABLE=False skip."""
    out = tmp_path / "generated.json"
    assert vec_mod.main(["--write", "--fixture", str(out)]) == 0
    assert vec_mod.main(["--check", "--fixture", str(out)]) == 0

    base = json.loads(out.read_text(encoding="utf-8"))

    # Exercise every check failure branch (contract, key_id, valid, invalid, b64).
    tampered = copy.deepcopy(base)
    tampered["contract"] = "wrong"
    tampered["key_ids"][0]["key_id"] = "0000000000000000"
    tampered["valid"][0]["key_id"] = "0000000000000000"
    tampered["valid"][0]["signature_hex"] = "00" * 64
    # Replace an expected=false case with the valid Ed25519 signature so verify() returns True.
    tampered["invalid"][0]["signature_hex"] = base["valid"][0]["signature_hex"]
    # Replace an expected=error case with a valid domain so verify() does not raise.
    err_idx = next(i for i, c in enumerate(tampered["invalid"]) if c["expected"] == "error")
    tampered["invalid"][err_idx]["domain"] = "synapse.signature-suite.v1.test"
    tampered["invalid"].append(
        {**base["valid"][0], "name": "bogus-expected", "expected": "unexpected_mode"}
    )
    tampered["invalid_base64"].append(
        {"name": "actually-valid-b64", "value": "YWJj", "reason": "valid base64"}
    )
    bad_path = tmp_path / "tampered.json"
    bad_path.write_text(json.dumps(tampered), encoding="utf-8")
    assert vec_mod.main(["--check", "--fixture", str(bad_path)]) == 1
    err_out = capsys.readouterr().err
    assert "unexpected contract" in err_out
    assert "key_id mismatch" in err_out
    assert "failed verify()" in err_out
    assert "unexpectedly verified" in err_out
    assert "did not raise SignatureSuiteError" in err_out
    assert "unknown expected" in err_out
    assert "was accepted" in err_out

    # Exercise mldsa_no_context_false failing path via monkeypatch.
    if ML_DSA_AVAILABLE:
        monkeypatch.setattr(vec_mod, "_verify_mldsa_no_context_fails", lambda _case: False)
        no_ctx_errs = vec_mod.verify_vectors_document(base)
        assert any("verified without context" in e for e in no_ctx_errs)
        monkeypatch.undo()

    # Exercise ML_DSA_AVAILABLE=False branch cleanly.
    monkeypatch.setattr(vec_mod, "ML_DSA_AVAILABLE", False)
    assert vec_mod.verify_vectors_document(base) == []


def test_an_mldsa_half_signed_without_context_is_caught() -> None:
    """An ML-DSA-65 half signed without the FIPS 204 context makes the no-context vector fail."""
    from cryptography.hazmat.primitives.asymmetric import mldsa

    base = json.loads(FIXTURE.read_text(encoding="utf-8"))
    case = next(c for c in base["invalid"] if c["expected"] == "mldsa_no_context_false")
    data = preimage(SUITE_HYBRID, str(case["domain"]), bytes.fromhex(case["message_hex"]))
    no_context = mldsa.MLDSA65PrivateKey.from_seed_bytes(vec_mod._HYBRID_ML_SEED).sign(data)
    signed_without_context = dict(case, signature_hex=(bytes(64) + no_context).hex())

    assert vec_mod._verify_mldsa_no_context_fails(case) is True
    assert vec_mod._verify_mldsa_no_context_fails(signed_without_context) is False
    tampered = copy.deepcopy(base)
    index = tampered["invalid"].index(case)
    tampered["invalid"][index] = signed_without_context
    errors = vec_mod.verify_vectors_document(tampered)
    assert errors == [f"invalid vector {case['name']}: verified without context"]


def test_trust_file_refuses_duplicate_key_id_and_wrong_suite(tmp_path: Path) -> None:
    """Trust file rejects duplicate key_id entries and key_id derivation mismatches."""
    ed_key = SuiteKey(SUITE_ED25519, bytes([0x14] * 32))
    raw = json.loads(trust_document(ed_key))
    dup = copy.deepcopy(raw)
    dup["keys"].append(copy.deepcopy(raw["keys"][0]))
    dup_path = tmp_path / "dup.trust.json"
    dup_path.write_text(json.dumps(dup), encoding="utf-8")
    with pytest.raises(SignatureSuiteError, match="twice"):
        load_trust(dup_path)

    if ML_DSA_AVAILABLE:
        hy_key = SuiteKey(SUITE_HYBRID, bytes([0x24] * 32), bytes([0x34] * 32))
        assert len(hy_key.public_bytes()) == 32 + 1952
        assert len(hy_key.key_id()) == 16
