# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Merkle-commitment CLI regressions

from __future__ import annotations

import json
from pathlib import Path

import pytest

from synapse_channel import cli
from synapse_channel.core.journal import EventKind
from synapse_channel.core.merkle import proof_to_json, run_proof, run_root
from synapse_channel.core.merkle_checkpoint import MerkleCheckpointStore, checkpoint_path_for
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.receipt_signing import load_receipt_verification_key

REPO_ROOT = Path(__file__).resolve().parents[1]


def _seed(path: Path, count: int = 7) -> None:
    store = EventStore(path)
    for seq in range(1, count + 1):
        store.append(EventKind.CLAIM, {"task_id": f"T{seq}", "owner": "alice"}, ts=float(seq))
    store.close()


def test_parser_wires_merkle_actions() -> None:
    args = cli.build_parser().parse_args(["merkle", "root", "hub.db", "--through", "5", "--json"])
    assert args.command == "merkle"
    assert args.merkle_command == "root"
    assert args.through == 5
    assert args.json is True


def test_merkle_requires_an_action() -> None:
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["merkle"])


# --- root --------------------------------------------------------------------


def test_cli_root_markdown(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "hub.db"
    _seed(db)
    assert cli.main(["merkle", "root", str(db)]) == 0
    assert "# Merkle root" in capsys.readouterr().out


def test_cli_root_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "hub.db"
    _seed(db)
    assert cli.main(["merkle", "root", str(db), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["tree_size"] == 7


def test_cli_root_expect_match(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "hub.db"
    _seed(db)
    root = run_root(db).root
    assert cli.main(["merkle", "root", str(db), "--expect", root]) == 0
    assert "root matches" in capsys.readouterr().err


def test_cli_root_expect_mismatch(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "hub.db"
    _seed(db)
    assert cli.main(["merkle", "root", str(db), "--expect", "deadbeef"]) == 1
    assert "root mismatch" in capsys.readouterr().err


def test_cli_root_missing_store(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["merkle", "root", str(tmp_path / "absent.db")]) == 2
    assert "missing event store" in capsys.readouterr().err


# --- prove -------------------------------------------------------------------


def test_cli_prove_markdown(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "hub.db"
    _seed(db)
    assert cli.main(["merkle", "prove", str(db), "3"]) == 0
    assert "# Inclusion proof: seq 3" in capsys.readouterr().out


def test_cli_prove_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "hub.db"
    _seed(db)
    assert cli.main(["merkle", "prove", str(db), "3", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["seq"] == 3
    assert payload["index"] == 2


def test_cli_prove_absent_seq(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "hub.db"
    _seed(db)
    assert cli.main(["merkle", "prove", str(db), "999"]) == 1
    assert "no event at seq 999" in capsys.readouterr().err


def test_cli_prove_missing_store(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["merkle", "prove", str(tmp_path / "absent.db"), "1"]) == 2
    assert "missing event store" in capsys.readouterr().err


# --- verify (offline, no store) ----------------------------------------------


def _write_proof(tmp_path: Path, db: Path, seq: int) -> Path:
    proof = run_proof(db, seq)
    assert proof is not None
    out = tmp_path / f"proof-{seq}.json"
    out.write_text(json.dumps(proof_to_json(proof)), encoding="utf-8")
    return out


def test_cli_verify_valid(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "hub.db"
    _seed(db)
    proof_file = _write_proof(tmp_path, db, 3)
    assert cli.main(["merkle", "verify", str(proof_file)]) == 0
    assert "proof valid" in capsys.readouterr().err


def test_cli_verify_with_expected_root(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "hub.db"
    _seed(db)
    root = run_root(db).root
    proof_file = _write_proof(tmp_path, db, 3)
    assert cli.main(["merkle", "verify", str(proof_file), "--expect", root]) == 0


def test_cli_verify_expected_root_mismatch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "hub.db"
    _seed(db)
    proof_file = _write_proof(tmp_path, db, 3)
    assert cli.main(["merkle", "verify", str(proof_file), "--expect", "deadbeef"]) == 1
    assert "root mismatch" in capsys.readouterr().err


def test_cli_verify_tampered_proof(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "hub.db"
    _seed(db)
    proof = run_proof(db, 3)
    assert proof is not None
    data = proof_to_json(proof)
    data["leaf"] = "00" * 32
    proof_file = tmp_path / "bad.json"
    proof_file.write_text(json.dumps(data), encoding="utf-8")
    assert cli.main(["merkle", "verify", str(proof_file)]) == 1
    assert "does not reconstruct" in capsys.readouterr().err


def test_cli_verify_missing_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["merkle", "verify", str(tmp_path / "absent.json")]) == 2
    assert "missing proof file" in capsys.readouterr().err


def test_cli_verify_malformed_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{ not json", encoding="utf-8")
    assert cli.main(["merkle", "verify", str(bad)]) == 2
    assert "unreadable proof" in capsys.readouterr().err


def test_cli_verify_json_valid_writes_verdict_to_stdout(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "hub.db"
    _seed(db)
    proof = run_proof(db, 3)
    assert proof is not None
    proof_file = _write_proof(tmp_path, db, 3)
    assert cli.main(["merkle", "verify", str(proof_file), "--json"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    verdict = json.loads(captured.out)
    assert verdict == {"valid": True, "seq": 3, "root": proof.root}


def test_cli_verify_json_tampered_reports_invalid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "hub.db"
    _seed(db)
    proof = run_proof(db, 3)
    assert proof is not None
    data = proof_to_json(proof)
    data["leaf"] = "00" * 32
    proof_file = tmp_path / "bad.json"
    proof_file.write_text(json.dumps(data), encoding="utf-8")
    assert cli.main(["merkle", "verify", str(proof_file), "--json"]) == 1
    captured = capsys.readouterr()
    assert captured.err == ""
    verdict = json.loads(captured.out)
    assert verdict["valid"] is False
    assert "does not reconstruct" in verdict["reason"]


def test_cli_verify_json_root_mismatch_reports_invalid(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "hub.db"
    _seed(db)
    proof_file = _write_proof(tmp_path, db, 3)
    assert cli.main(["merkle", "verify", str(proof_file), "--expect", "deadbeef", "--json"]) == 1
    captured = capsys.readouterr()
    assert captured.err == ""
    verdict = json.loads(captured.out)
    assert verdict["valid"] is False
    assert "root mismatch" in verdict["reason"]


# --- documentation wiring ----------------------------------------------------


def test_docs_wire_merkle_command() -> None:
    combined = "\n".join(
        [
            (REPO_ROOT / "README.md").read_text(encoding="utf-8"),
            (REPO_ROOT / "docs" / "cli.md").read_text(encoding="utf-8"),
        ]
    )
    assert "synapse merkle" in combined
    assert "merkle prove" in combined


# --- keygen -------------------------------------------------------------------


def test_merkle_keygen_creates_the_keypair_and_prints_its_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key_path = tmp_path / "hub-receipt.key"
    assert cli.main(["merkle", "keygen", str(key_path)]) == 0
    out = capsys.readouterr().out
    assert f"receipt-signing key: {key_path}" in out
    assert f"verification key:    {key_path}.pub" in out
    verification = load_receipt_verification_key(f"{key_path}.pub")
    assert f"key_id:              {verification.key_id}" in out


def test_merkle_keygen_refuses_to_overwrite_an_existing_key(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    key_path = tmp_path / "hub-receipt.key"
    assert cli.main(["merkle", "keygen", str(key_path)]) == 0
    capsys.readouterr()
    assert cli.main(["merkle", "keygen", str(key_path)]) == 2
    assert "cannot write receipt-signing key" in capsys.readouterr().err


def _checkpointed(tmp_path: Path, *, record: bool) -> Path:
    """Seed a store and create its checkpoint store, with or without one checkpoint."""
    db = tmp_path / "hub.db"
    _seed(db)
    checkpoints = MerkleCheckpointStore(checkpoint_path_for(db))
    try:
        if record:
            committed = run_root(db)
            checkpoints.append(committed.tree_size, committed.root)
    finally:
        checkpoints.close()
    return db


def test_checkpoint_verify_json_is_clean_before_any_checkpoint_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """With no checkpoint store, a JSON verify reports a clean first run."""
    db = tmp_path / "hub.db"
    _seed(db)
    assert cli.main(["merkle", "checkpoint", str(db), "--verify", "--json"]) == 0
    verdict = json.loads(capsys.readouterr().out)
    assert verdict["valid"] is True
    assert verdict["seq"] == -1


def test_checkpoint_store_without_a_checkpoint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty checkpoint store has nothing to show, and verifies as a clean first run."""
    db = _checkpointed(tmp_path, record=False)
    assert cli.main(["merkle", "checkpoint", str(db)]) == 1
    assert "no checkpoint recorded in" in capsys.readouterr().err
    assert cli.main(["merkle", "checkpoint", str(db), "--verify"]) == 0
    assert "first run is clean by construction" in capsys.readouterr().out
    assert cli.main(["merkle", "checkpoint", str(db), "--verify", "--json"]) == 0
    verdict = json.loads(capsys.readouterr().out)
    assert verdict["valid"] is True
    assert verdict["seq"] == -1


def test_checkpoint_text_output_shows_and_verifies_the_latest_checkpoint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without --json the latest checkpoint is printed, and the log verifies against it."""
    db = _checkpointed(tmp_path, record=True)
    root = run_root(db).root
    assert cli.main(["merkle", "checkpoint", str(db)]) == 0
    shown = capsys.readouterr().out
    assert "latest checkpoint: seq 7" in shown
    assert f"root:            {root}" in shown
    assert "prev_hash:       (genesis)" in shown
    assert cli.main(["merkle", "checkpoint", str(db), "--verify"]) == 0
    assert capsys.readouterr().out.strip() == f"log verified against checkpoint seq 7: root {root}"


def test_checkpoint_verify_reports_an_event_store_it_cannot_open(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A missing database key file is reported, and verification exits 2."""
    db = _checkpointed(tmp_path, record=True)
    missing = tmp_path / "missing.key"
    assert (
        cli.main(["merkle", "checkpoint", str(db), "--verify", "--db-key-file", str(missing)]) == 2
    )
    assert "key file does not exist" in capsys.readouterr().err


def test_a_proof_nested_past_the_document_bound_is_refused_as_unreadable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The bound is checked before decoding, so every interpreter refuses the same file."""
    proof_file = tmp_path / "deep-proof.json"
    proof_file.write_text('{"seq": ' + "[" * 512 + "]" * 512 + "}", encoding="utf-8")
    assert cli.main(["merkle", "verify", str(proof_file)]) == 2
    assert "unreadable proof: JSON nested deeper than 512 levels" in capsys.readouterr().err
