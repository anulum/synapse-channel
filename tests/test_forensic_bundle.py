# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — forensic evidence bundle tests
"""Tests for signed forensic evidence bundles, CLI export/verify, and golden vectors."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any, cast

import pytest
from tools.forensic_bundle_vectors import check_fixture

from synapse_channel import cli
from synapse_channel.core.acl import EVIDENCE, AclPolicy, AclRule
from synapse_channel.core.event_description import EventWords, describe_event
from synapse_channel.core.forensic_bundle import (
    LEVEL_AUTHORITATIVE,
    LEVEL_FULL,
    AnchorRef,
    ForensicBundleError,
    bundle_digest,
    export_forensic_bundle,
    verify_forensic_bundle,
)
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.signature_suite import (
    SUITE_ED25519,
    SuiteKey,
    TrustedKey,
    key_document,
    trust_document,
)

_SEED = bytes([0x51 + (i % 16) for i in range(32)])


def _policy() -> AclPolicy:
    return AclPolicy(rules=[AclRule(EVIDENCE, "evidence", "forensic-bundle-full", "OPS", "op")])


def _trusted(key: SuiteKey) -> dict[str, TrustedKey]:
    return {key.key_id(): TrustedKey(key.suite, key.public_bytes())}


def _seed_store(db_path: Path) -> EventStore:
    store = EventStore(db_path)
    store.append(
        EventKind.CLAIM, {"task_id": "T-1", "owner": "PROJ/alice"}, ts=1700000001.5, durable=True
    )
    store.append(
        EventKind.CHAT,
        {"sender": "PROJ/alice", "target": "all", "payload": "hello"},
        ts=1700000002.25,
        durable=True,
    )
    store.append(EventKind.RELEASE, {"task_id": "T-1"}, ts=1700000003.0, durable=True)
    return store


def test_event_description_and_golden_vectors() -> None:
    assert describe_event(
        EventKind.BUNDLE_DISCLOSED,
        {"operator": "OPS/auditor", "level": "full", "scope": "task:T-1"},
    ) == EventWords("OPS/auditor", "forensic bundle disclosed (full) for task:T-1")
    assert check_fixture() is True


def test_authoritative_and_full_export_verify_anchor_invariance_and_disclosure_audit(
    tmp_path: Path,
) -> None:
    key = SuiteKey(SUITE_ED25519, _SEED)
    policy = _policy()
    store = _seed_store(tmp_path / "hub.db")

    # Authoritative export discloses claim + release and carries chat as withheld stub.
    plain = export_forensic_bundle(
        store, scope="task:T-1", level=LEVEL_AUTHORITATIVE, signing_key=key
    )
    anchored = export_forensic_bundle(
        store,
        scope="task:T-1",
        level=LEVEL_AUTHORITATIVE,
        signing_key=key,
        anchor_refs=(AnchorRef("rfc3161", "1", "tok-1"),),
    )
    assert bundle_digest(plain) == bundle_digest(anchored)
    v_plain = verify_forensic_bundle(plain, _trusted(key))
    v_anch = verify_forensic_bundle(anchored, _trusted(key))
    assert v_plain.disclosed_count == 2 and v_plain.stub_count == 1 and v_plain.anchor_count == 0
    assert v_anch.bundle_digest == v_plain.bundle_digest and v_anch.anchor_count == 1
    assert store.read_since(0, kinds=(EventKind.BUNDLE_DISCLOSED,)) == []

    # Full export without operator rights is refused and writes NO bundle_disclosed event.
    for op, pol, auth in (
        (None, policy, True),
        ("OPS/auditor", policy, False),
        ("OPS/auditor", None, True),
        ("OTHER/worker", policy, True),
    ):
        with pytest.raises(ForensicBundleError) as exc_unauth:
            export_forensic_bundle(
                store,
                scope="task:T-1",
                level=LEVEL_FULL,
                signing_key=key,
                operator=op,
                acl_policy=pol,
                authenticated=auth,
            )
        assert exc_unauth.value.reason == "not_authorised"
    assert store.read_since(0, kinds=(EventKind.BUNDLE_DISCLOSED,)) == []

    # Authorised full export succeeds, verifies with 0 stubs, and journals bundle_disclosed once.
    full = export_forensic_bundle(
        store,
        scope="task:T-1",
        level=LEVEL_FULL,
        signing_key=key,
        from_seq=1,
        to_seq=3,
        operator="OPS/auditor",
        acl_policy=policy,
    )
    v_full = verify_forensic_bundle(full, _trusted(key))
    assert v_full.disclosed_count == 3 and v_full.stub_count == 0
    disclosed_rows = store.read_since(0, kinds=(EventKind.BUNDLE_DISCLOSED,))
    assert len(disclosed_rows) == 1
    assert disclosed_rows[0].payload["operator"] == "OPS/auditor"
    assert disclosed_rows[0].payload["bundle_digest"] == v_full.bundle_digest
    store.close()


def test_all_seven_acceptance_tamper_and_malformed_verifications(tmp_path: Path) -> None:
    key = SuiteKey(SUITE_ED25519, _SEED)
    other_key = SuiteKey(SUITE_ED25519, bytes([0x99] * 32))
    policy = _policy()
    store = _seed_store(tmp_path / "tamper.db")
    auth = export_forensic_bundle(
        store, scope="task:T-1", level=LEVEL_AUTHORITATIVE, signing_key=key
    )
    full = export_forensic_bundle(
        store,
        scope="task:T-1",
        level=LEVEL_FULL,
        signing_key=key,
        from_seq=1,
        to_seq=3,
        operator="OPS/auditor",
        acl_policy=policy,
    )
    store.close()

    # (i) One changed byte in a disclosed event fails verification.
    c1 = copy.deepcopy(auth)
    entries1 = cast("list[dict[str, Any]]", c1["entries"])
    entries1[0]["event_json"] = str(entries1[0]["event_json"]).replace("alice", "alica")
    with pytest.raises(ForensicBundleError) as e1:
        verify_forensic_bundle(c1, _trusted(key))
    assert e1.value.reason == "leaf_hash_mismatch"

    # (ii) Removed event with [from_seq, to_seq] unchanged fails as a gap.
    c2 = copy.deepcopy(auth)
    entries2 = cast("list[dict[str, Any]]", c2["entries"])
    c2["entries"] = [entries2[0], entries2[2]]
    with pytest.raises(ForensicBundleError) as e2:
        verify_forensic_bundle(c2, _trusted(key))
    assert e2.value.reason == "range_gap"

    # Sequence mismatch within same length also fails as gap.
    c2b = copy.deepcopy(auth)
    cast("list[dict[str, Any]]", c2b["entries"])[1]["seq"] = 99
    with pytest.raises(ForensicBundleError) as e2b:
        verify_forensic_bundle(c2b, _trusted(key))
    assert e2b.value.reason == "range_gap"

    # (iii) Stub inside declared level fails (both full and authoritative claim stub).
    c3 = copy.deepcopy(full)
    e3_entry = cast("list[dict[str, Any]]", c3["entries"])[1]
    e3_entry["stub"] = True
    e3_entry.pop("event_json", None)
    with pytest.raises(ForensicBundleError) as e3:
        verify_forensic_bundle(c3, _trusted(key))
    assert e3.value.reason == "forbidden_stub"

    c3b = copy.deepcopy(auth)
    e3b_entry = cast("list[dict[str, Any]]", c3b["entries"])[0]
    e3b_entry["stub"] = True
    e3b_entry.pop("event_json", None)
    with pytest.raises(ForensicBundleError) as e3b:
        verify_forensic_bundle(c3b, _trusted(key))
    assert e3b.value.reason == "forbidden_stub"

    # (v) Unknown signature suite is refused by name.
    c5 = copy.deepcopy(auth)
    cast("dict[str, Any]", c5["signature"])["suite"] = "unknown-suite-v9"
    with pytest.raises(ForensicBundleError) as e5:
        verify_forensic_bundle(c5, _trusted(key))
    assert e5.value.reason == "unknown_signature_suite"

    # (vii) Stub whose leaf_hash was changed fails inclusion proof & signature.
    c7 = copy.deepcopy(auth)
    old_leaf = str(cast("list[dict[str, Any]]", c7["entries"])[1]["leaf_hash"])
    cast("list[dict[str, Any]]", c7["entries"])[1]["leaf_hash"] = (
        "0" if old_leaf[0] != "0" else "1"
    ) + old_leaf[1:]
    with pytest.raises(ForensicBundleError) as e7:
        verify_forensic_bundle(c7, _trusted(key))
    assert e7.value.reason == "invalid_inclusion_proof"

    # Unknown critical extension refused by waist compatibility; non-critical ignored.
    c_crit = copy.deepcopy(auth)
    c_crit["critical"] = ["must_know_me"]
    with pytest.raises(ForensicBundleError) as e_crit:
        verify_forensic_bundle(c_crit, _trusted(key))
    assert e_crit.value.reason == "waist_compatibility"

    # Wrong trust key, bad signature value, bad signature bytes, bad profile, bad header,
    # bad anchor_refs, non-canonical float, stub with event_json, secret key material.
    with pytest.raises(ForensicBundleError) as e_untr:
        verify_forensic_bundle(auth, _trusted(other_key))
    assert e_untr.value.reason == "untrusted_key"

    c_badsig = copy.deepcopy(auth)
    cast("dict[str, Any]", c_badsig["signature"])["value"] = "not!base64"
    with pytest.raises(ForensicBundleError) as e_bs:
        verify_forensic_bundle(c_badsig, _trusted(key))
    assert e_bs.value.reason == "invalid_signature"

    c_wrongsig = copy.deepcopy(auth)
    cast("dict[str, Any]", c_wrongsig["signature"])["value"] = cast(
        "dict[str, Any]", full["signature"]
    )["value"]
    with pytest.raises(ForensicBundleError) as e_ws:
        verify_forensic_bundle(c_wrongsig, _trusted(key))
    assert e_ws.value.reason == "invalid_signature"

    c_sig_type = copy.deepcopy(auth)
    c_sig_type["signature"] = "bad"
    with pytest.raises(ForensicBundleError):
        verify_forensic_bundle(c_sig_type, _trusted(key))
    c_sig_empty = copy.deepcopy(auth)
    cast("dict[str, Any]", c_sig_empty["signature"])["key_id"] = ""
    with pytest.raises(ForensicBundleError):
        verify_forensic_bundle(c_sig_empty, _trusted(key))

    c_prof = copy.deepcopy(auth)
    c_prof["profile"] = "custody"
    with pytest.raises(ForensicBundleError) as e_prof:
        verify_forensic_bundle(c_prof, _trusted(key))
    assert e_prof.value.reason == "unsupported_profile"

    c_hdr = copy.deepcopy(auth)
    c_hdr["tree_size"] = 1
    with pytest.raises(ForensicBundleError) as e_hdr:
        verify_forensic_bundle(c_hdr, _trusted(key))
    assert e_hdr.value.reason == "invalid_header"

    for bad_anchors in (
        "not-a-list",
        ["not-an-obj"],
        [{"adapter": "x", "version": "", "token": "t"}],
    ):
        c_an = copy.deepcopy(auth)
        c_an["anchor_refs"] = bad_anchors
        with pytest.raises(ForensicBundleError) as e_an:
            verify_forensic_bundle(c_an, _trusted(key))
        assert e_an.value.reason == "invalid_anchor_refs"

    c_nonobj_ent = copy.deepcopy(auth)
    c_nonobj_ent["entries"] = ["x", "y", "z"]
    with pytest.raises(ForensicBundleError):
        verify_forensic_bundle(c_nonobj_ent, _trusted(key))

    c_bad_ent_meta = copy.deepcopy(auth)
    cast("list[dict[str, Any]]", c_bad_ent_meta["entries"])[0]["leaf_hash"] = "short"
    with pytest.raises(ForensicBundleError):
        verify_forensic_bundle(c_bad_ent_meta, _trusted(key))

    c_stub_ev = copy.deepcopy(auth)
    cast("list[dict[str, Any]]", c_stub_ev["entries"])[1]["event_json"] = "{}"
    with pytest.raises(ForensicBundleError):
        verify_forensic_bundle(c_stub_ev, _trusted(key))

    c_no_ev = copy.deepcopy(auth)
    cast("list[dict[str, Any]]", c_no_ev["entries"])[0]["event_json"] = ""
    with pytest.raises(ForensicBundleError):
        verify_forensic_bundle(c_no_ev, _trusted(key))

    c_bad_json = copy.deepcopy(auth)
    cast("list[dict[str, Any]]", c_bad_json["entries"])[0]["event_json"] = "{bad"
    with pytest.raises(ForensicBundleError):
        verify_forensic_bundle(c_bad_json, _trusted(key))

    c_mismatch_ev = copy.deepcopy(auth)
    cast("list[dict[str, Any]]", c_mismatch_ev["entries"])[0]["event_json"] = json.dumps(
        {"seq": 99, "kind": "claim", "payload": {}}
    )
    with pytest.raises(ForensicBundleError):
        verify_forensic_bundle(c_mismatch_ev, _trusted(key))

    c_secret_ev = copy.deepcopy(auth)
    cast("list[dict[str, Any]]", c_secret_ev["entries"])[0]["event_json"] = json.dumps(
        {"seq": 1, "kind": "claim", "payload": {"nested": [{"dek": "raw-secret"}]}}
    )
    with pytest.raises(ForensicBundleError) as e_sec:
        verify_forensic_bundle(c_secret_ev, _trusted(key))
    assert e_sec.value.reason == "secret_material_present"

    c_bad_proof1 = copy.deepcopy(auth)
    cast("list[dict[str, Any]]", c_bad_proof1["entries"])[0]["proof"] = "bad"
    with pytest.raises(ForensicBundleError):
        verify_forensic_bundle(c_bad_proof1, _trusted(key))

    c_bad_proof2 = copy.deepcopy(auth)
    cast("dict[str, Any]", cast("list[dict[str, Any]]", c_bad_proof2["entries"])[0]["proof"])[
        "tree_size"
    ] = 99
    with pytest.raises(ForensicBundleError):
        verify_forensic_bundle(c_bad_proof2, _trusted(key))

    c_float = copy.deepcopy(auth)
    c_float["extra_float"] = 1.5
    with pytest.raises(ForensicBundleError) as e_fl:
        verify_forensic_bundle(c_float, _trusted(key))
    assert e_fl.value.reason == "invalid_json"

    c_empty_entries = copy.deepcopy(auth)
    c_empty_entries["entries"] = []
    with pytest.raises(ForensicBundleError):
        verify_forensic_bundle(c_empty_entries, _trusted(key))


@pytest.mark.parametrize(
    ("place", "reason"), [("leaf_hash", "invalid_entry"), ("merkle_root", "invalid_header")]
)
def test_a_digest_that_ends_with_a_line_break_is_malformed(
    tmp_path: Path, place: str, reason: str
) -> None:
    key = SuiteKey(SUITE_ED25519, _SEED)
    store = _seed_store(tmp_path / "line-break.db")
    bundle = copy.deepcopy(
        export_forensic_bundle(store, scope="task:T-1", level=LEVEL_AUTHORITATIVE, signing_key=key)
    )
    store.close()
    holder = cast("list[dict[str, Any]]", bundle["entries"])[0] if place == "leaf_hash" else bundle
    holder[place] = f"{holder[place]}\n"
    with pytest.raises(ForensicBundleError) as refused:
        verify_forensic_bundle(bundle, _trusted(key))
    assert refused.value.reason == reason


@pytest.mark.parametrize(
    ("depth", "opening", "closing", "diagnostic"),
    [
        (512, "[", "]", "disclosed event leaf hash mismatch"),
        (513, '{"item":', "}", "disclosed event_json exceeds the JSON depth limit"),
    ],
)
def test_bundle_cli_checks_disclosed_event_depth(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    depth: int,
    opening: str,
    closing: str,
    diagnostic: str,
) -> None:
    """Check the nesting limit before verifying the unchanged leaf commitment."""
    key = SuiteKey(SUITE_ED25519, _SEED)
    store = _seed_store(tmp_path / "depth.db")
    try:
        bundle = export_forensic_bundle(
            store, scope="task:T-1", level=LEVEL_AUTHORITATIVE, signing_key=key
        )
    finally:
        store.close()
    entries = cast("list[dict[str, object]]", bundle["entries"])
    text = json.dumps('quoted " bracket [ and escaped slash \\' * 24)
    entries[0]["event_json"] = (
        '{"seq":1,"kind":"claim","payload":{"sample":'
        + opening * (depth - 2)
        + text
        + closing * (depth - 2)
        + "}}"
    )
    trust_path = tmp_path / "trust.json"
    trust_path.write_text(trust_document(key), encoding="utf-8")
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_text(json.dumps(bundle), encoding="utf-8")

    assert cli.main(["bundle", "verify", str(bundle_path), "--trust-file", str(trust_path)]) == 1
    assert diagnostic in capsys.readouterr().err


def test_bundle_cli_reports_trust_document_depth(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Report the JSON depth limit before loading trust for a real bundle."""
    key = SuiteKey(SUITE_ED25519, _SEED)
    store = _seed_store(tmp_path / "trust-depth.db")
    try:
        bundle = export_forensic_bundle(
            store, scope="task:T-1", level=LEVEL_AUTHORITATIVE, signing_key=key
        )
    finally:
        store.close()
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_text(json.dumps(bundle), encoding="utf-8")
    trust = tmp_path / "trust.json"
    trust.write_text("[" * 513 + "null" + "]" * 513, encoding="utf-8")

    assert cli.main(["bundle", "verify", str(bundle_path), "--trust-file", str(trust)]) == 1
    assert "JSON nested deeper than 512 levels" in capsys.readouterr().err


def test_export_errors_secret_refusal_range_gaps_and_cli_roundtrip(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = SuiteKey(SUITE_ED25519, _SEED)
    with pytest.raises(ForensicBundleError) as e_nonobj:
        verify_forensic_bundle("not-an-object", _trusted(key))
    assert e_nonobj.value.reason == "invalid_bundle"

    empty_store = EventStore(tmp_path / "empty.db")
    with pytest.raises(ForensicBundleError) as e_empty:
        export_forensic_bundle(empty_store, scope="s", level=LEVEL_AUTHORITATIVE, signing_key=key)
    assert e_empty.value.reason == "empty_range"
    with pytest.raises(ForensicBundleError):
        export_forensic_bundle(empty_store, scope="", level=LEVEL_AUTHORITATIVE, signing_key=key)
    with pytest.raises(ForensicBundleError):
        export_forensic_bundle(empty_store, scope="s", level="bogus", signing_key=key)
    with pytest.raises(ForensicBundleError):
        export_forensic_bundle(
            empty_store, scope="s", level=LEVEL_AUTHORITATIVE, signing_key=key, cell_id=""
        )
    empty_store.close()

    sec_store = EventStore(tmp_path / "secret.db")
    sec_store.append(EventKind.CLAIM, {"task_id": "T-1", "row_mac_key": "00" * 32}, durable=True)
    with pytest.raises(ForensicBundleError) as e_sec:
        export_forensic_bundle(sec_store, scope="s", level=LEVEL_AUTHORITATIVE, signing_key=key)
    assert e_sec.value.reason == "secret_material_present"
    with pytest.raises(ForensicBundleError) as e_rng:
        export_forensic_bundle(
            sec_store, scope="s", level=LEVEL_AUTHORITATIVE, signing_key=key, from_seq=5, to_seq=1
        )
    assert e_rng.value.reason == "invalid_range"
    with pytest.raises(ForensicBundleError) as e_gap:
        export_forensic_bundle(
            sec_store, scope="s", level=LEVEL_AUTHORITATIVE, signing_key=key, from_seq=1, to_seq=2
        )
    assert e_gap.value.reason == "range_gap"
    sec_store.close()

    # Full CLI roundtrip: `synapse bundle export` + `synapse bundle verify`.
    db_path = tmp_path / "cli.db"
    store = _seed_store(db_path)
    store.close()
    key_path = tmp_path / "hub.key"
    key_path.write_text(key_document(key), encoding="utf-8")
    os.chmod(key_path, 0o600)
    trust_path = tmp_path / "trust.json"
    trust_path.write_text(trust_document(key), encoding="utf-8")
    out_path = tmp_path / "bundle.json"

    assert (
        cli.main(
            [
                "bundle",
                "export",
                str(db_path),
                "--scope",
                "task:T-1",
                "--signing-key",
                str(key_path),
                "--output",
                str(out_path),
            ]
        )
        == 0
    )
    assert cli.main(["bundle", "verify", str(out_path), "--trust-file", str(trust_path)]) == 0
    ver_out = json.loads(capsys.readouterr().out)
    assert ver_out["ok"] is True and ver_out["stub_count"] == 1 and ver_out["disclosed_count"] == 2

    # Stdout export + refusal exit codes.
    assert (
        cli.main(
            [
                "bundle",
                "export",
                str(db_path),
                "--scope",
                "task:T-1",
                "--signing-key",
                str(key_path),
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["profile"] == "forensic"
    assert (
        cli.main(
            [
                "bundle",
                "export",
                str(db_path),
                "--scope",
                "task:T-1",
                "--level",
                "full",
                "--signing-key",
                str(key_path),
            ]
        )
        == 1
    )
    bad_bundle = tmp_path / "bad.json"
    bad_bundle.write_text("{}", encoding="utf-8")
    assert cli.main(["bundle", "verify", str(bad_bundle), "--trust-file", str(trust_path)]) == 1

    # Defensive proof-builder failure raises ForensicBundleError("proof_error").
    monkeypatch.setattr("synapse_channel.core.forensic_bundle.build_proof", lambda *_a, **_k: None)
    proof_store = _seed_store(tmp_path / "proof_fail.db")
    with pytest.raises(ForensicBundleError) as e_pf:
        export_forensic_bundle(proof_store, scope="s", level=LEVEL_AUTHORITATIVE, signing_key=key)
    assert e_pf.value.reason == "proof_error"
    proof_store.close()
