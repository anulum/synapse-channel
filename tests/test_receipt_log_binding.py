# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — release-receipt coordination-log binding tests
"""Witnesses and edge tests for binding release receipts into the coordination log."""

from __future__ import annotations

import asyncio
import base64
import copy
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import connect_agent, running_hub
from synapse_channel import cli, federation_api
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.durable_ingress import DurableIngressQuota
from synapse_channel.core.event_description import describe_event
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.merkle import (
    proof_to_json,
    root_to_json,
    run_root,
)
from synapse_channel.core.persistence import EventStore, StoredEvent
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.receipt_body_signing import (
    check_receipt_body_signature,
    sign_receipt_body,
)
from synapse_channel.core.receipt_log_binding import (
    RECEIPT_CONTENT_DOMAIN,
    RECEIPT_CONTENT_PROFILE,
    ReceiptLogBindingError,
    bind_receipt_to_local_store,
    build_log_binding_envelope,
    build_proof_from_log,
    build_root_from_log,
    canonical_receipt_content_bytes,
    check_receipt_log_binding,
    parse_release_receipt_record_request,
    receipt_content_digest,
)
from synapse_channel.core.receipt_signing import (
    ReceiptSigningError,
    generate_receipt_signing_key,
    load_receipt_signing_key,
    sign_merkle_commitment,
)
from synapse_channel.core.universal_receipts import (
    UNIVERSAL_RECEIPT_EVENT_KINDS,
    universal_receipts_from_events,
)
from synapse_channel.release_receipt_client import record_release_receipt_via_hub

_FIXTURE_PATH = Path(__file__).parent / "fixtures" / "release_receipt_content_v1.json"


def _keygen(path: Path) -> tuple[Path, Path]:
    generate_receipt_signing_key(path)
    return path, Path(f"{path}.pub")


def _write_policy(
    tmp_path: Path,
    *,
    mode: str = "enforcement",
    rules: dict[str, Any] | None = None,
    name: str = "policy.json",
) -> Path:
    policy = tmp_path / name
    policy.write_text(
        json.dumps(
            {
                "version": 1,
                "mode": mode,
                "rules": rules if rules is not None else {},
            }
        ),
        encoding="utf-8",
    )
    return policy


def _run_cli(argv: list[str], capsys: pytest.CaptureFixture[str]) -> tuple[int, str, str]:
    code = cli.main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


async def _until_departed(hub: SynapseHub, name: str, *, limit: float = HANG_GUARD_SECONDS) -> None:
    """Return once the hub holds no live socket for ``name``; fail after ``limit`` seconds."""
    deadline = asyncio.get_running_loop().time() + limit
    while name in hub.agent_sockets:
        assert asyncio.get_running_loop().time() < deadline, f"{name} never left the hub"
        await asyncio.sleep(0.01)


def _seed_store(db_path: Path, count: int = 2) -> None:
    store = EventStore(db_path)
    try:
        for index in range(1, count + 1):
            store.append(
                EventKind.CHAT,
                {
                    "sender": "PROJ/seeder",
                    "target": "all",
                    "payload": f"seed-{index}",
                },
                durable=True,
            )
    finally:
        store.close()


def _make_receipt(
    *,
    task_id: str = "PROJ/BUILD",
    owner: str = "PROJ/release-seat",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    receipt: dict[str, Any] = {
        "task_id": task_id,
        "owner": owner,
        "released": True,
        "evidence": ["command: true (exit=0)"],
        "artifacts": [],
        "known_failures": [],
        "changed_files": ["src/app.py"],
        "generated_artifacts": [],
        "approvals": [],
        "epistemic_status": "supported",
        "epistemic_reasons": [],
        "confidence": "high",
        "freshness_seconds": 0,
        "verification": {
            "commands": [{"command": ["true"], "exit_code": 0, "duration_seconds": 0.01}],
            "artifacts": [],
            "changed_files": ["src/app.py"],
            "git_head": "a" * 40,
            "git_tree": "b" * 40,
            "timestamp": 1795700000.25,
            "signature": "",
        },
    }
    if extra:
        receipt.update(extra)
    return receipt


def _bind_and_sign(
    receipt: dict[str, Any], db_path: Path, key_path: Path, *, recorder: str | None = None
) -> dict[str, Any]:
    bound = copy.deepcopy(receipt)
    merkle_json, binding = bind_receipt_to_local_store(
        bound, db_path, recorder=recorder or str(bound["owner"])
    )
    verification = bound["verification"]
    verification["merkle"] = merkle_json
    verification["log_binding"] = binding
    key = load_receipt_signing_key(key_path)
    verification["merkle_signature"] = sign_merkle_commitment(merkle_json, key=key)
    verification["body_signature"] = sign_receipt_body(bound, key=key)
    return bound


def test_committed_content_digest_vector_matches_and_keeps_unknown_fields() -> None:
    """W10: committed vector pins domain, canonical bytes, unknown fields, and SHA-256 digest."""
    vector = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
    assert vector["profile"] == RECEIPT_CONTENT_PROFILE
    raw = canonical_receipt_content_bytes(vector["receipt"])
    assert raw.startswith(RECEIPT_CONTENT_DOMAIN)
    assert base64.b64encode(raw).decode("ascii") == vector["canonical_bytes_base64"]
    assert receipt_content_digest(vector["receipt"]) == vector["receipt_digest"]

    # Changing post-binding keys does not alter content digest.
    mutated_attachments = copy.deepcopy(vector["receipt"])
    mutated_attachments["verification"]["merkle"] = {"root": "00" * 32, "tree_size": 99}
    mutated_attachments["verification"]["merkle_signature"] = {"value": "changed"}
    mutated_attachments["verification"]["body_signature"] = {"value": "changed"}
    mutated_attachments["verification"]["log_binding"] = {"seq": 1234}
    assert receipt_content_digest(mutated_attachments) == vector["receipt_digest"]

    # Changing unknown top-level field or evidence changes content digest.
    mutated_unknown = copy.deepcopy(vector["receipt"])
    mutated_unknown["unknown_extension"] = {"note": "tampered"}
    assert receipt_content_digest(mutated_unknown) != vector["receipt_digest"]

    mutated_evidence = copy.deepcopy(vector["receipt"])
    mutated_evidence["evidence"] = ["command: false (exit=1)"]
    assert receipt_content_digest(mutated_evidence) != vector["receipt_digest"]

    # Non-finite floats and lone surrogates fail closed.
    bad_float = copy.deepcopy(vector["receipt"])
    bad_float["verification"]["timestamp"] = float("nan")
    with pytest.raises(ReceiptSigningError):
        canonical_receipt_content_bytes(bad_float)

    bad_surrogate = copy.deepcopy(vector["receipt"])
    bad_surrogate["task_id"] = "bad-\ud800"
    with pytest.raises(ReceiptSigningError):
        canonical_receipt_content_bytes(bad_surrogate)


def test_federation_api_and_event_surfaces_export_log_binding() -> None:
    """Public federation_api exports, event_description, and universal_receipts stay wired."""
    assert federation_api.check_receipt_log_binding is check_receipt_log_binding
    assert federation_api.receipt_content_digest is receipt_content_digest
    assert federation_api.check_receipt_body_signature is check_receipt_body_signature
    assert EventKind.RELEASE_RECEIPT_BINDING in UNIVERSAL_RECEIPT_EVENT_KINDS

    event = StoredEvent(
        seq=7,
        ts=1795700000.0,
        kind=EventKind.RELEASE_RECEIPT_BINDING,
        payload={
            "version": 1,
            "digest_profile": RECEIPT_CONTENT_PROFILE,
            "receipt_digest": "c" * 64,
            "task_id": "PROJ/BUILD",
            "owner": "PROJ/release-seat",
            "recorder": "PROJ/release-seat",
        },
    )
    description = describe_event(event.kind, event.payload)
    assert description is not None
    assert description.actor == "PROJ/release-seat"
    assert "PROJ/BUILD" in description.summary
    assert "c" * 12 in description.summary

    receipts = universal_receipts_from_events((event,))
    assert len(receipts) == 1
    assert receipts[0].kind == "release-receipt-binding"
    assert receipts[0].subject == "PROJ/BUILD"
    assert receipts[0].actor == "PROJ/release-seat"
    assert receipts[0].status == "recorded"


@pytest.mark.asyncio
async def test_live_hub_verify_release_uri_round_trip_and_subsequent_growth(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """W1: live hub verify-release --uri --token-file --signing-key passes policy-check."""
    db_path = tmp_path / "hub.db"
    _seed_store(db_path, count=2)
    key_path, pub_path = _keygen(tmp_path / "hub-receipt.key")
    token = "secret-release-token-bind"
    token_file = tmp_path / "hub.token"
    token_file.write_text(token + "\n", encoding="utf-8")
    os.chmod(token_file, 0o600)

    authenticator = TokenAuthenticator([token])
    receipt_path = tmp_path / "verified-live.json"
    policy_path = _write_policy(tmp_path, mode="enforcement", rules={})
    store = EventStore(db_path)
    hub = SynapseHub(journal=store, authenticator=authenticator)
    try:
        async with running_hub(hub) as (live_hub, uri):
            code = await asyncio.to_thread(
                cli.main,
                [
                    "verify-release",
                    "PROJ/BUILD",
                    "--name",
                    "PROJ/release-seat",
                    "--run",
                    f"{sys.executable} -c 'print(1)'",
                    "--uri",
                    uri,
                    "--token-file",
                    str(token_file),
                    "--signing-key",
                    str(key_path),
                    "--output",
                    str(receipt_path),
                ],
            )
            captured = capsys.readouterr()
            assert code == 0, captured.err
            # Append extra coordination events after binding to verify prefix stability.
            assert live_hub.journal is not None
            live_hub.journal.append(
                EventKind.CHAT,
                {"sender": "PROJ/other", "target": "all", "payload": "later"},
                durable=True,
            )
    finally:
        store.close()

    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    # No post-digest merkle lines were injected into evidence.
    assert not any(line.startswith("merkle ") for line in receipt["evidence"])
    assert receipt["verification"]["log_binding"]["seq"] == 3
    assert receipt["verification"]["merkle"]["last_seq"] == 3
    assert receipt["verification"]["body_signature"]["algorithm"] == "ed25519"

    code, out, err = _run_cli(
        [
            "policy-check",
            "PROJ/BUILD",
            "--policy",
            str(policy_path),
            "--receipt-json",
            str(receipt_path),
            "--merkle-db",
            str(db_path),
            "--trusted-signing-key",
            str(pub_path),
            "--enforce",
            "--json",
        ],
        capsys,
    )
    assert code == 0, err
    report = json.loads(out)
    assert report["blocked"] is False
    by_rule = {item["rule"]: item["status"] for item in report["decisions"]}
    assert by_rule["merkle_commitment"] == "pass"
    assert by_rule["receipt_log_binding"] == "pass"
    assert by_rule["merkle_signature"] == "pass"
    assert by_rule["receipt_signature"] == "pass"
    assert report["evidence_verdict"]["receipt_log_binding"] == "pass"

    # Text report prints receipt_log_binding both with and without trusted signing key.
    code_text, out_text, _ = _run_cli(
        [
            "policy-check",
            "PROJ/BUILD",
            "--policy",
            str(policy_path),
            "--receipt-json",
            str(receipt_path),
            "--merkle-db",
            str(db_path),
            "--trusted-signing-key",
            str(pub_path),
            "--enforce",
        ],
        capsys,
    )
    assert code_text == 0
    assert "receipt_log_binding: pass" in out_text


def test_local_bind_log_round_trip_and_readonly_merkle_db_invariance(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """W9: --merkle-db --bind-log binds offline; --merkle-db alone stays read-only."""
    db_path = tmp_path / "stopped.db"
    _seed_store(db_path, count=2)
    key_path, pub_path = _keygen(tmp_path / "stopped.key")
    policy_path = _write_policy(tmp_path, mode="enforcement", rules={})

    # Read-only --merkle-db adds zero events.
    ro_receipt_path = tmp_path / "readonly.json"
    code, _out, err = _run_cli(
        [
            "verify-release",
            "PROJ/RO",
            "--name",
            "PROJ/release-seat",
            "--run",
            f"{sys.executable} -c 'print(0)'",
            "--merkle-db",
            str(db_path),
            "--signing-key",
            str(key_path),
            "--output",
            str(ro_receipt_path),
        ],
        capsys,
    )
    assert code == 0, err
    assert run_root(db_path).tree_size == 2
    ro_receipt = json.loads(ro_receipt_path.read_text(encoding="utf-8"))
    assert "log_binding" not in ro_receipt["verification"]

    # Explicit --merkle-db --bind-log journals the binding and passes --enforce.
    bound_path = tmp_path / "bound.json"
    code, _out, err = _run_cli(
        [
            "verify-release",
            "PROJ/LOCAL",
            "--name",
            "PROJ/release-seat",
            "--run",
            f"{sys.executable} -c 'print(0)'",
            "--merkle-db",
            str(db_path),
            "--bind-log",
            "--signing-key",
            str(key_path),
            "--output",
            str(bound_path),
        ],
        capsys,
    )
    assert code == 0, err
    assert run_root(db_path).tree_size == 3

    code, out, _ = _run_cli(
        [
            "policy-check",
            "PROJ/LOCAL",
            "--policy",
            str(policy_path),
            "--receipt-json",
            str(bound_path),
            "--merkle-db",
            str(db_path),
            "--trusted-signing-key",
            str(pub_path),
            "--enforce",
            "--json",
        ],
        capsys,
    )
    assert code == 0
    report = json.loads(out)
    assert report["evidence_verdict"]["receipt_log_binding"] == "pass"

    # CLI argument guards refuse invalid combinations.
    for bad_argv in (
        ["verify-release", "PROJ/X", "--uri", "ws://127.0.0.1:9", "--merkle-db", str(db_path)],
        ["verify-release", "PROJ/X", "--bind-log"],
        ["verify-release", "PROJ/X", "--signing-key", str(key_path)],
    ):
        bad_code, _, bad_err = _run_cli(bad_argv, capsys)
        assert bad_code == 2
        assert "verify-release:" in bad_err


def test_offline_forged_and_unbound_receipts_fail_enforce_and_warn_advisory(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """W2 & W3: off-log forged receipt, legacy unbound receipt, and no-merkle receipt."""
    db_path = tmp_path / "hub.db"
    _seed_store(db_path, count=2)
    key_path, pub_path = _keygen(tmp_path / "hub.key")
    key = load_receipt_signing_key(key_path)

    # Forged receipt signed with valid hub key against real Merkle root, never journaled.
    forged = _make_receipt()
    merkle = run_root(db_path)
    merkle_json = root_to_json(merkle)
    forged["verification"]["merkle"] = merkle_json
    forged["verification"]["merkle_signature"] = sign_merkle_commitment(merkle_json, key=key)
    forged["verification"]["body_signature"] = sign_receipt_body(forged, key=key)
    forged_path = tmp_path / "forged.json"
    forged_path.write_text(json.dumps(forged), encoding="utf-8")

    # Receipt with NO merkle and NO log_binding at all.
    bare = _make_receipt(task_id="PROJ/BARE")
    bare_path = tmp_path / "bare.json"
    bare_path.write_text(json.dumps(bare), encoding="utf-8")

    enforce_policy = _write_policy(tmp_path, mode="enforcement", rules={}, name="enforce.json")
    advisory_policy = _write_policy(tmp_path, mode="advisory", rules={}, name="advisory.json")

    # Both forged (has merkle + valid body_signature) and bare (no merkle) fail
    # under --enforce --merkle-db, even when the policy's rules map is empty.
    for candidate_path in (forged_path, bare_path):
        code, out, _ = _run_cli(
            [
                "policy-check",
                "PROJ/BUILD",
                "--policy",
                str(enforce_policy),
                "--receipt-json",
                str(candidate_path),
                "--merkle-db",
                str(db_path),
                "--trusted-signing-key",
                str(pub_path),
                "--enforce",
                "--json",
            ],
            capsys,
        )
        assert code == 1
        report = json.loads(out)
        assert report["blocked"] is True
        by_rule = {item["rule"]: item["status"] for item in report["decisions"]}
        assert by_rule["receipt_log_binding"] == "fail"
        assert report["evidence_verdict"]["receipt_log_binding"] == "unbound"

        # Advisory mode warns and exits 0.
        adv_code, adv_out, _ = _run_cli(
            [
                "policy-check",
                "PROJ/BUILD",
                "--policy",
                str(advisory_policy),
                "--receipt-json",
                str(candidate_path),
                "--merkle-db",
                str(db_path),
                "--json",
            ],
            capsys,
        )
        assert adv_code == 0
        adv_report = json.loads(adv_out)
        adv_rules = {item["rule"]: item["status"] for item in adv_report["decisions"]}
        assert adv_rules["receipt_log_binding"] == "warn"
        assert adv_report["receipt_log_binding"] == "unbound"

    # Option A: offline --enforce --trusted-signing-key without --merkle-db keeps
    # absent log_binding optional.
    offline_code, offline_out, _ = _run_cli(
        [
            "policy-check",
            "PROJ/BUILD",
            "--policy",
            str(enforce_policy),
            "--receipt-json",
            str(forged_path),
            "--trusted-signing-key",
            str(pub_path),
            "--enforce",
            "--json",
        ],
        capsys,
    )
    assert offline_code == 0
    offline_report = json.loads(offline_out)
    assert "receipt_log_binding" not in {d["rule"] for d in offline_report["decisions"]}


@pytest.mark.parametrize(
    "mutator",
    [
        lambda r: r.__setitem__("changed_files", ["src/evil.py"]),
        lambda r: r["verification"].__setitem__("git_head", "f" * 40),
        lambda r: r.__setitem__("evidence", ["command: forged"]),
        lambda r: r.__setitem__("task_id", "PROJ/OTHER"),
        lambda r: r.__setitem__("owner", "PROJ/other-seat"),
        lambda r: r.__setitem__("unknown_field", "injected"),
    ],
)
def test_post_journal_body_mutation_fails_online_and_offline(
    tmp_path: Path,
    mutator: Any,
) -> None:
    """W4: mutating any content field breaks receipt_log_binding both offline and with db."""
    db_path = tmp_path / "hub.db"
    _seed_store(db_path, count=1)
    key_path, _ = _keygen(tmp_path / "hub.key")
    bound = _bind_and_sign(_make_receipt(extra={"unknown_field": "original"}), db_path, key_path)
    assert check_receipt_log_binding(bound).status == "pass"
    assert check_receipt_log_binding(bound, db_path).status == "pass"

    tampered = copy.deepcopy(bound)
    mutator(tampered)
    assert check_receipt_log_binding(tampered).status == "fail"
    assert check_receipt_log_binding(tampered, db_path).status == "fail"


def test_prefix_bounds_inclusion_proof_and_row_tampering_fail_closed(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """W5, W6, W7: out-of-prefix seq, tampered proof, bool seq, and mismatched store row."""
    db_path = tmp_path / "hub.db"
    _seed_store(db_path, count=2)
    key_path, _ = _keygen(tmp_path / "hub.key")
    pre_merkle = run_root(db_path)

    bound = _bind_and_sign(_make_receipt(), db_path, key_path)
    assert check_receipt_log_binding(bound, db_path).status == "pass"

    # W5: binding event at seq=3 while verification.merkle commits only through seq=2.
    outside_prefix = copy.deepcopy(bound)
    outside_prefix["verification"]["merkle"] = root_to_json(pre_merkle)
    res_outside = check_receipt_log_binding(outside_prefix, db_path)
    assert res_outside.status == "fail"
    assert "outside committed prefix" in res_outside.reason

    # W6a: flipped sibling hash in inclusion proof fails both offline and online.
    bad_sibling = copy.deepcopy(bound)
    path_nodes = bad_sibling["verification"]["log_binding"]["inclusion_proof"]["path"]
    assert path_nodes
    path_nodes[0] = ("0" if path_nodes[0][0] != "0" else "1") + path_nodes[0][1:]
    assert check_receipt_log_binding(bad_sibling).status == "fail"
    assert check_receipt_log_binding(bad_sibling, db_path).status == "fail"

    # W6b: offline policy-check WITHOUT --merkle-db still fails tampered log_binding!
    bad_path = tmp_path / "bad_proof.json"
    bad_path.write_text(json.dumps(bad_sibling), encoding="utf-8")
    policy_path = _write_policy(tmp_path, mode="enforcement", rules={})
    code, out, _ = _run_cli(
        [
            "policy-check",
            "PROJ/BUILD",
            "--policy",
            str(policy_path),
            "--receipt-json",
            str(bad_path),
            "--enforce",
            "--json",
        ],
        capsys,
    )
    assert code == 1
    assert json.loads(out)["receipt_log_binding"] == "fail"

    # W6c: bool seq, non-mapping log_binding, unsupported version, missing proof, malformed merkle.
    envelope_mutators: tuple[Callable[[dict[str, Any]], object], ...] = (
        lambda r: r["verification"]["log_binding"].__setitem__("seq", True),
        lambda r: r["verification"]["log_binding"].__setitem__("seq", 0),
        lambda r: r["verification"].__setitem__("log_binding", "bad"),
        lambda r: r["verification"]["log_binding"].__setitem__("version", 99),
        lambda r: r["verification"]["log_binding"].__setitem__("receipt_digest", "not-hex"),
        lambda r: r["verification"]["log_binding"].__setitem__("inclusion_proof", "bad"),
        lambda r: r["verification"]["log_binding"]["inclusion_proof"].__setitem__("seq", "bad"),
        lambda r: r["verification"].__setitem__("merkle", "bad"),
        lambda r: r["verification"]["merkle"].__setitem__("tree_size", True),
    )
    for mutate_envelope in envelope_mutators:
        broken = copy.deepcopy(bound)
        mutate_envelope(broken)
        assert check_receipt_log_binding(broken).status == "fail"

    # W7a: journal row at binding_seq is another event kind (claim at seq=1).
    store = EventStore(db_path)
    try:
        claim_proof = build_proof_from_log(store, 1, through_seq=3)
        assert claim_proof is not None
        wrong_kind = copy.deepcopy(bound)
        wrong_kind["verification"]["log_binding"] = build_log_binding_envelope(
            seq=1,
            receipt_digest=receipt_content_digest(bound),
            inclusion_proof=claim_proof,
        )
    finally:
        store.close()
    res_kind = check_receipt_log_binding(wrong_kind, db_path)
    assert res_kind.status == "fail"
    assert "chat" in res_kind.reason

    # W7b: journal row belongs to a different task_id or owner (separate store with tampered row).
    other_db = tmp_path / "other.db"
    _seed_store(other_db, count=1)
    other_receipt = _make_receipt(task_id="PROJ/DIFFERENT", owner="PROJ/release-seat")
    merkle_other, binding_other = bind_receipt_to_local_store(
        other_receipt, other_db, recorder="PROJ/release-seat"
    )
    # Build a synthetic receipt whose digest matches a journaled row with mismatched task_id/owner.
    mismatch_db = tmp_path / "mismatch.db"
    store_m = EventStore(mismatch_db)
    try:
        digest = receipt_content_digest(bound)
        seq_m = store_m.append(
            EventKind.RELEASE_RECEIPT_BINDING,
            {
                "version": 1,
                "digest_profile": RECEIPT_CONTENT_PROFILE,
                "receipt_digest": digest,
                "task_id": "PROJ/OTHER-TASK",
                "owner": "PROJ/release-seat",
            },
            durable=True,
        )
        root_m = build_root_from_log(store_m, through_seq=seq_m)
        proof_m = build_proof_from_log(store_m, seq_m, through_seq=seq_m)
        assert proof_m is not None
    finally:
        store_m.close()
    mismatched = copy.deepcopy(bound)
    mismatched["verification"]["merkle"] = root_to_json(root_m)
    mismatched["verification"]["log_binding"] = build_log_binding_envelope(
        seq=seq_m, receipt_digest=digest, inclusion_proof=proof_m
    )
    res_task = check_receipt_log_binding(mismatched, mismatch_db)
    assert res_task.status == "fail"
    assert "task_id or owner" in res_task.reason

    # W7c: journal row leaf hash disagrees with inclusion_proof.leaf (same payload, different ts).
    leaf_db = tmp_path / "leaf_mismatch.db"
    _seed_store(leaf_db, count=2)
    store_l = EventStore(leaf_db)
    try:
        store_l.append(
            EventKind.RELEASE_RECEIPT_BINDING,
            {
                "version": 1,
                "digest_profile": RECEIPT_CONTENT_PROFILE,
                "receipt_digest": receipt_content_digest(bound),
                "task_id": bound["task_id"],
                "owner": bound["owner"],
                "recorder": "different-recorder-changes-leaf",
            },
            durable=True,
        )
    finally:
        store_l.close()
    res_leaf = check_receipt_log_binding(bound, leaf_db)
    assert res_leaf.status == "fail"
    assert "leaf hash" in res_leaf.reason

    # W7d: valid row digest mismatch when row digest differs.
    digest_db = tmp_path / "digest_mismatch.db"
    store_d = EventStore(digest_db)
    try:
        seq_d = store_d.append(
            EventKind.RELEASE_RECEIPT_BINDING,
            {
                "version": 1,
                "digest_profile": RECEIPT_CONTENT_PROFILE,
                "receipt_digest": "0" * 64,
                "task_id": "PROJ/BUILD",
                "owner": "PROJ/release-seat",
            },
            durable=True,
        )
        root_d = build_root_from_log(store_d, through_seq=seq_d)
        proof_d = build_proof_from_log(store_d, seq_d, through_seq=seq_d)
        assert proof_d is not None
    finally:
        store_d.close()
    bad_row_digest = copy.deepcopy(bound)
    bad_row_digest["verification"]["merkle"] = root_to_json(root_d)
    bad_row_digest["verification"]["log_binding"] = build_log_binding_envelope(
        seq=seq_d, receipt_digest=receipt_content_digest(bound), inclusion_proof=proof_d
    )
    assert check_receipt_log_binding(bad_row_digest, digest_db).status == "fail"
    assert merkle_other["last_seq"] == binding_other["seq"]

    # Missing db file raises ValueError (CLI exits 2).
    with pytest.raises(ValueError, match="missing event store"):
        check_receipt_log_binding(bound, tmp_path / "does-not-exist.db")


@pytest.mark.asyncio
async def test_hub_handler_auth_namespace_quota_and_idempotency(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """W8: hub enforces durability, auth, owner, namespace, quota, and idempotency."""
    # 1. Non-durable hub refuses binding.
    async with running_hub(SynapseHub()) as (_hub, uri_mem):
        with pytest.raises(ReceiptLogBindingError, match="durable hub journal"):
            await record_release_receipt_via_hub(
                uri=uri_mem,
                name="ALPHA/seat",
                receipt_digest="a" * 64,
                task_id="ALPHA/task-1",
                owner="ALPHA/seat",
            )

    # 2. Durable hub enforces owner, namespace, quota, replay, and idempotency conflict.
    db_path = tmp_path / "durable.db"
    quota = DurableIngressQuota(max_events=2, max_bytes=1_000_000, window_seconds=60.0)
    store_main = EventStore(db_path)
    hub = SynapseHub(journal=store_main)
    hub.guard_evidence_quota = quota
    try:
        async with running_hub(hub) as (live_hub, uri):
            # Owner mismatch refused.
            with pytest.raises(ReceiptLogBindingError, match="must match authenticated sender"):
                await record_release_receipt_via_hub(
                    uri=uri,
                    name="ALPHA/seat",
                    receipt_digest="a" * 64,
                    task_id="ALPHA/task-1",
                    owner="ALPHA/other",
                )

            # Foreign project namespace refused.
            with pytest.raises(ReceiptLogBindingError, match="foreign project 'BETA'"):
                await record_release_receipt_via_hub(
                    uri=uri,
                    name="ALPHA/seat",
                    receipt_digest="a" * 64,
                    task_id="BETA/task-1",
                    owner="ALPHA/seat",
                )

            # Raw WebSocket tests for idempotent replay and idempotency conflict.
            client = await connect_agent("ALPHA/seat", uri)
            try:
                idem = "idem-release-binding-001"
                digest_a = "a" * 64
                digest_b = "b" * 64

                # First valid recording succeeds.
                await client.agent.send_message(
                    MessageType.RELEASE_RECEIPT_RECORD,
                    target="System",
                    payload="",
                    idem_key=idem,
                    digest_profile=RECEIPT_CONTENT_PROFILE,
                    receipt_digest=digest_a,
                    task_id="ALPHA/task-1",
                    owner="ALPHA/seat",
                    git_head="1" * 40,
                    git_tree="2" * 40,
                )
                first_reply = await client.recorder.wait_for(
                    lambda m: m.get("type") == MessageType.RELEASE_RECEIPT_RECORDED,
                    timeout=HANG_GUARD_SECONDS,
                )
                seq_first = first_reply["binding_seq"]
                assert isinstance(seq_first, int) and seq_first >= 1
                assert live_hub.journal is not None
                count_after_first = build_root_from_log(
                    live_hub.journal, through_seq=live_hub.journal.max_seq()
                ).tree_size

                # Identical replay with same idem_key returns exact binding without extra row.
                client.recorder.messages.clear()
                await client.agent.send_message(
                    MessageType.RELEASE_RECEIPT_RECORD,
                    target="System",
                    payload="",
                    idem_key=idem,
                    digest_profile=RECEIPT_CONTENT_PROFILE,
                    receipt_digest=digest_a,
                    task_id="ALPHA/task-1",
                    owner="ALPHA/seat",
                    git_head="1" * 40,
                    git_tree="2" * 40,
                )
                replay_reply = await client.recorder.wait_for(
                    lambda m: m.get("type") == MessageType.RELEASE_RECEIPT_RECORDED,
                    timeout=HANG_GUARD_SECONDS,
                )
                assert replay_reply["binding_seq"] == seq_first
                assert replay_reply["merkle"] == first_reply["merkle"]
                assert replay_reply["inclusion_proof"] == first_reply["inclusion_proof"]
                assert (
                    build_root_from_log(
                        live_hub.journal, through_seq=live_hub.journal.max_seq()
                    ).tree_size
                    == count_after_first
                )

                # Reused idem_key with different digest is refused.
                client.recorder.messages.clear()
                await client.agent.send_message(
                    MessageType.RELEASE_RECEIPT_RECORD,
                    target="System",
                    payload="",
                    idem_key=idem,
                    digest_profile=RECEIPT_CONTENT_PROFILE,
                    receipt_digest=digest_b,
                    task_id="ALPHA/task-1",
                    owner="ALPHA/seat",
                    git_head="1" * 40,
                    git_tree="2" * 40,
                )
                conflict = await client.recorder.wait_for(
                    lambda m: m.get("type") == MessageType.ERROR,
                    timeout=HANG_GUARD_SECONDS,
                )
                assert conflict.get("error_code") in {
                    "idempotency_conflict",
                    "release_receipt_rate_limited",
                }
                assert (
                    build_root_from_log(
                        live_hub.journal, through_seq=live_hub.journal.max_seq()
                    ).tree_size
                    == count_after_first
                )
            finally:
                await client.close()
    finally:
        store_main.close()

    # 3. Authenticated hub refuses unauthenticated credential principal.
    store_auth = EventStore(tmp_path / "auth.db")
    hub_auth = SynapseHub(journal=store_auth, authenticator=TokenAuthenticator(["tok-bind"]))
    try:
        sent_frames: list[dict[str, Any]] = []

        async def _capture(_ws: Any, payload: dict[str, Any]) -> None:
            sent_frames.append(payload)

        from synapse_channel.core.handlers.release_receipt_binding import (
            handle_release_receipt_record,
        )

        monkeypatch.setattr(hub_auth, "send_json", _capture)
        await handle_release_receipt_record(
            hub_auth,
            "ALPHA/unauth",
            {
                "type": MessageType.RELEASE_RECEIPT_RECORD,
                "digest_profile": RECEIPT_CONTENT_PROFILE,
                "receipt_digest": "a" * 64,
                "task_id": "ALPHA/t1",
                "owner": "ALPHA/unauth",
            },
            object(),
        )
        assert sent_frames and sent_frames[0]["error_code"] == "release_receipt_unauthenticated"
    finally:
        store_auth.close()

    # 4. Separate quota test (max_events=1) proves explicit rate-limit refusal on second request.
    quota_one = DurableIngressQuota(max_events=1, max_bytes=1_000_000, window_seconds=60.0)
    store_q = EventStore(tmp_path / "quota.db")
    hub_q = SynapseHub(journal=store_q)
    hub_q.guard_evidence_quota = quota_one
    try:
        async with running_hub(hub_q) as (_hq, uri_q):
            await record_release_receipt_via_hub(
                uri=uri_q,
                name="ALPHA/qseat",
                receipt_digest="c" * 64,
                task_id="ALPHA/t1",
                owner="ALPHA/qseat",
            )
            # One name holds one live socket: the second call must start after the hub
            # has dropped the first, or it is refused as a name conflict, not by quota.
            await _until_departed(hub_q, "ALPHA/qseat")
            with pytest.raises(ReceiptLogBindingError, match="ingress limit exceeded"):
                await record_release_receipt_via_hub(
                    uri=uri_q,
                    name="ALPHA/qseat",
                    receipt_digest="d" * 64,
                    task_id="ALPHA/t2",
                    owner="ALPHA/qseat",
                )
    finally:
        store_q.close()


def test_request_parser_rejects_malformed_inputs(tmp_path: Path) -> None:
    """Direct validation catches bad digest, profile, git refs, control chars, and namespace."""
    valid = {
        "digest_profile": RECEIPT_CONTENT_PROFILE,
        "receipt_digest": "e" * 64,
        "task_id": "ALPHA/task-1",
        "owner": "ALPHA/seat",
        "git_head": "a" * 40,
        "git_tree": "b" * 40,
    }
    parsed = parse_release_receipt_record_request(valid, sender="ALPHA/seat")
    assert parsed["receipt_digest"] == "e" * 64

    for key, bad_value in (
        ("digest_profile", "wrong.profile"),
        ("receipt_digest", "E" * 64),
        ("receipt_digest", "short"),
        ("task_id", ""),
        ("task_id", "ALPHA/bad\x00id"),
        ("owner", "ALPHA/other"),
        ("task_id", "BETA/foreign"),
        ("git_head", "not-hex"),
        ("git_tree", "123"),
    ):
        candidate = dict(valid)
        candidate[key] = bad_value
        with pytest.raises(ReceiptLogBindingError):
            parse_release_receipt_record_request(candidate, sender="ALPHA/seat")

    # Local bind refuses missing store (ValueError) and foreign namespace (ReceiptLogBindingError).
    with pytest.raises(ValueError, match="missing event store"):
        bind_receipt_to_local_store(
            _make_receipt(task_id="ALPHA/task", owner="ALPHA/seat"),
            tmp_path / "missing.db",
            recorder="ALPHA/seat",
        )
    existing_db = tmp_path / "existing.db"
    _seed_store(existing_db, count=1)
    with pytest.raises(ReceiptLogBindingError, match="foreign project 'BETA'"):
        bind_receipt_to_local_store(
            _make_receipt(task_id="BETA/task", owner="ALPHA/seat"),
            existing_db,
            recorder="ALPHA/seat",
        )


def test_idempotency_conflict_with_adequate_quota(tmp_path: Path) -> None:
    """Reusing idem_key with a different digest returns idempotency_conflict."""
    db_path = tmp_path / "idem_conflict.db"
    store = EventStore(db_path)
    hub = SynapseHub(journal=store)

    async def _run() -> dict[str, Any]:
        async with running_hub(hub) as (_live, uri):
            client = await connect_agent("ALPHA/seat", uri)
            try:
                await client.agent.send_message(
                    MessageType.RELEASE_RECEIPT_RECORD,
                    target="System",
                    payload="",
                    idem_key="idem-conflict-exact",
                    digest_profile=RECEIPT_CONTENT_PROFILE,
                    receipt_digest="1" * 64,
                    task_id="ALPHA/task-1",
                    owner="ALPHA/seat",
                    git_head="",
                    git_tree="",
                )
                await client.recorder.wait_for(
                    lambda m: m.get("type") == MessageType.RELEASE_RECEIPT_RECORDED,
                    timeout=HANG_GUARD_SECONDS,
                )
                client.recorder.messages.clear()
                await client.agent.send_message(
                    MessageType.RELEASE_RECEIPT_RECORD,
                    target="System",
                    payload="",
                    idem_key="idem-conflict-exact",
                    digest_profile=RECEIPT_CONTENT_PROFILE,
                    receipt_digest="2" * 64,
                    task_id="ALPHA/task-1",
                    owner="ALPHA/seat",
                    git_head="",
                    git_tree="",
                )
                return await client.recorder.wait_for(
                    lambda m: m.get("type") == MessageType.ERROR,
                    timeout=HANG_GUARD_SECONDS,
                )
            finally:
                await client.close()

    try:
        error_frame = asyncio.run(_run())
    finally:
        store.close()
    assert error_frame["error_code"] == "idempotency_conflict"
    assert run_root(db_path).tree_size == 2  # binding row + idempotency completion row only


def test_build_proof_from_log_returns_none_when_empty_or_absent(tmp_path: Path) -> None:
    """Helper returns None cleanly for empty logs or non-existent sequence numbers."""
    store = EventStore(tmp_path / "empty.db")
    try:
        assert build_proof_from_log(store, 1, through_seq=1) is None
        assert build_root_from_log(store, through_seq=0).tree_size == 0
        seq = store.append(
            EventKind.CHAT,
            {"sender": "PROJ/a", "target": "all", "payload": "hello"},
            durable=True,
        )
        assert build_proof_from_log(store, seq + 99, through_seq=seq) is None
        proof = build_proof_from_log(store, seq, through_seq=seq)
        assert proof is not None
        assert proof_to_json(proof)["seq"] == seq
    finally:
        store.close()


def test_client_and_envelope_edge_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover remaining error branches in receipt_log_binding, handler, and hub client."""
    # Envelope builder refuses invalid seq or digest.
    store = EventStore(tmp_path / "env.db")
    try:
        seq = store.append(
            EventKind.CHAT, {"sender": "PROJ/a", "target": "all", "payload": "x"}, durable=True
        )
        proof = build_proof_from_log(store, seq, through_seq=seq)
        assert proof is not None
    finally:
        store.close()
    with pytest.raises(ReceiptLogBindingError, match="positive integer"):
        build_log_binding_envelope(seq=0, receipt_digest="a" * 64, inclusion_proof=proof)
    with pytest.raises(ReceiptLogBindingError, match="positive integer"):
        build_log_binding_envelope(seq=True, receipt_digest="a" * 64, inclusion_proof=proof)
    with pytest.raises(ReceiptLogBindingError, match="64 lowercase hex"):
        build_log_binding_envelope(seq=1, receipt_digest="bad", inclusion_proof=proof)

    # On a 1-event log where 1 == True in Python, a bool seq must still fail closed.
    single_db = tmp_path / "single_bool.db"
    EventStore(single_db).close()
    single_receipt = _make_receipt()
    single_merkle, single_binding = bind_receipt_to_local_store(
        single_receipt, single_db, recorder=str(single_receipt["owner"])
    )
    single_receipt["verification"]["merkle"] = single_merkle
    single_receipt["verification"]["log_binding"] = single_binding
    assert check_receipt_log_binding(single_receipt, single_db).status == "pass"
    bool_seq_receipt = copy.deepcopy(single_receipt)
    bool_seq_receipt["verification"]["log_binding"]["seq"] = True
    assert check_receipt_log_binding(bool_seq_receipt, single_db).status == "fail"
    bool_size_receipt = copy.deepcopy(single_receipt)
    bool_size_receipt["verification"]["merkle"]["tree_size"] = True
    assert check_receipt_log_binding(bool_size_receipt, single_db).status == "fail"

    # Non-string parser fields and receipt without verification mapping.
    for bad in (
        {
            "digest_profile": RECEIPT_CONTENT_PROFILE,
            "receipt_digest": "a" * 64,
            "task_id": 123,
            "owner": "A/b",
        },
        {
            "digest_profile": RECEIPT_CONTENT_PROFILE,
            "receipt_digest": "a" * 64,
            "task_id": "A/t",
            "owner": "A/b",
            "git_head": 123,
        },
    ):
        with pytest.raises(ReceiptLogBindingError):
            parse_release_receipt_record_request(bad, sender="A/b")
    assert canonical_receipt_content_bytes({"task_id": "A/t", "owner": "A/b"}).startswith(
        RECEIPT_CONTENT_DOMAIN
    )

    # Non-JSON value in receipt fails closed during check_receipt_log_binding.
    bad_val_receipt = _make_receipt()
    bad_val_receipt["verification"]["log_binding"] = build_log_binding_envelope(
        seq=1, receipt_digest="a" * 64, inclusion_proof=proof
    )
    bad_val_receipt["verification"]["timestamp"] = float("nan")
    assert check_receipt_log_binding(bad_val_receipt).status == "fail"

    # Empty store fails with "no event at seq".
    bound = _make_receipt()
    merkle_j, env_j = bind_receipt_to_local_store(
        bound, tmp_path / "env.db", recorder=bound["owner"]
    )
    bound["verification"]["merkle"] = merkle_j
    bound["verification"]["log_binding"] = env_j
    empty_db = tmp_path / "empty_row.db"
    EventStore(empty_db).close()
    res_missing = check_receipt_log_binding(bound, empty_db)
    assert res_missing.status == "fail"
    assert "no event at seq" in res_missing.reason

    # Hub client timeout / transport / malformed reply paths via injectable agent_factory.
    with pytest.raises(ReceiptLogBindingError, match="ready_timeout"):
        asyncio.run(
            record_release_receipt_via_hub(
                uri="ws://127.0.0.1:1",
                name="A/b",
                receipt_digest="a" * 64,
                task_id="A/t",
                owner="A/b",
                ready_timeout=0.0,
            )
        )

    class _FakeAgent:
        def __init__(
            self,
            _name: str,
            cb: Any,
            *,
            reply: dict[str, Any] | None = None,
            ready: bool = True,
            raise_os: bool = False,
            **_kw: Any,
        ) -> None:
            self.running = True
            self._cb = cb
            self._reply = reply
            self._ready = ready
            self._raise_os = raise_os

        async def connect(self) -> None:
            if self._raise_os:
                raise OSError("refused")
            await asyncio.sleep(5.0)

        async def wait_until_ready(self, *, timeout: float) -> bool:
            del timeout
            return self._ready

        async def send_message(
            self, msg_type: str, *, target: str = "all", payload: str = "", **extra: Any
        ) -> None:
            """Check the submitted receipt before delivering a missing or malformed reply."""
            assert msg_type == MessageType.RELEASE_RECEIPT_RECORD
            assert target == "System"
            assert payload == ""
            assert extra["receipt_digest"] == "a" * 64
            if self._reply is not None:
                await self._cb(self._reply)

    async def _call(factory: Any, *, reply_timeout: float = 0.05) -> None:
        await record_release_receipt_via_hub(
            uri="ws://127.0.0.1:1",
            name="A/b",
            receipt_digest="a" * 64,
            task_id="A/t",
            owner="A/b",
            ready_timeout=0.05,
            reply_timeout=reply_timeout,
            agent_factory=factory,
        )

    with pytest.raises(ReceiptLogBindingError, match="could not connect"):
        asyncio.run(_call(lambda n, cb, **kw: _FakeAgent(n, cb, ready=False, **kw)))
    with pytest.raises(ReceiptLogBindingError, match="did not answer"):
        asyncio.run(_call(lambda n, cb, **kw: _FakeAgent(n, cb, reply=None, **kw)))
    with pytest.raises(ReceiptLogBindingError, match="does not match request"):
        asyncio.run(
            _call(
                lambda n, cb, **kw: _FakeAgent(
                    n,
                    cb,
                    reply={
                        "type": MessageType.RELEASE_RECEIPT_RECORDED,
                        "receipt_digest": "f" * 64,
                    },
                    **kw,
                )
            )
        )
    with pytest.raises(ReceiptLogBindingError, match="omitted merkle"):
        asyncio.run(
            _call(
                lambda n, cb, **kw: _FakeAgent(
                    n,
                    cb,
                    reply={
                        "type": MessageType.RELEASE_RECEIPT_RECORDED,
                        "receipt_digest": "a" * 64,
                    },
                    **kw,
                )
            )
        )
    with pytest.raises(ReceiptLogBindingError, match="unexpected hub reply"):
        from synapse_channel.release_receipt_client import _extract_reply_binding

        _extract_reply_binding({"type": "other"}, expected_digest="a" * 64)
    with pytest.raises(ReceiptLogBindingError, match="transport error"):

        def _boom(_n: str, _cb: Any, **_kw: Any) -> Any:
            raise OSError("boom")

        asyncio.run(_call(_boom))

    # _resolve_hub_token covers --token, --token-file, and SYNAPSE_TOKEN env branches.
    import argparse

    from synapse_channel.cli_verify_release import _resolve_hub_token
    from synapse_channel.core.handlers.release_receipt_binding import _commitment_fields

    assert _resolve_hub_token(argparse.Namespace(token="direct", token_file=None)) == "direct"
    tf = tmp_path / "direct.tok"
    tf.write_text("from-file\n", encoding="utf-8")
    os.chmod(tf, 0o600)
    assert _resolve_hub_token(argparse.Namespace(token=None, token_file=str(tf))) == "from-file"
    monkeypatch.setenv("SYNAPSE_TOKEN", "from-env")
    assert _resolve_hub_token(argparse.Namespace(token=None, token_file=None)) == "from-env"
    monkeypatch.delenv("SYNAPSE_TOKEN", raising=False)
    assert _resolve_hub_token(argparse.Namespace(token=None, token_file=None)) is None

    # Impossible proof-missing guards fail closed cleanly.
    empty_guard_store = EventStore(tmp_path / "empty_guard.db")
    try:
        with pytest.raises(ReceiptLogBindingError, match="could not build inclusion proof"):
            _commitment_fields(empty_guard_store, seq=99, receipt_digest="a" * 64)
    finally:
        empty_guard_store.close()
    monkeypatch.setattr(
        "synapse_channel.core.receipt_log_binding.build_proof_from_log",
        lambda *_a, **_kw: None,
    )
    with pytest.raises(ReceiptLogBindingError, match="could not build inclusion proof"):
        bind_receipt_to_local_store(
            _make_receipt(), tmp_path / "env.db", recorder="PROJ/release-seat"
        )
