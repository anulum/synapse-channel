# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — a release receipt's signature covers its whole body
"""The body signature refuses a spliced or edited receipt that the commitment signature passed.

The commitment signature covers only the coordination-log root, so a fabricated
receipt carrying a genuine ``(merkle, merkle_signature)`` pair passed
``policy-check --enforce``. These tests build real receipts, sign their bodies,
and require every splice and edit to be refused.
"""

from __future__ import annotations

import argparse
import base64
import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from cli_e2e_helpers import isolated_hub, run_cli
from synapse_channel import cli_policy_check, cli_verify_release
from synapse_channel.core.aef_verdict import AefVerdictCode
from synapse_channel.core.merkle import root_to_json, run_root
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.receipt_body_signing import (
    LEGACY_REASON,
    RECEIPT_BODY_DOMAIN,
    canonical_receipt_body_bytes,
    check_receipt_body_signature,
    sign_receipt_body,
)
from synapse_channel.core.receipt_signing import (
    ReceiptSigningError,
    ReceiptSigningKey,
    generate_receipt_signing_key,
    load_receipt_signing_key,
    load_receipt_verification_key,
    receipt_key_id,
    sign_merkle_commitment,
)

_VECTOR = Path(__file__).parent / "fixtures" / "release_receipt_body_v1.json"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    cli_policy_check.add_parsers(parser.add_subparsers())
    return parser


def _policy(tmp_path: Path, mode: str = "enforcement") -> Path:
    path = tmp_path / f"policy-{mode}.json"
    path.write_text(json.dumps({"version": 1, "mode": mode, "rules": {}}), encoding="utf-8")
    return path


def _keypair(tmp_path: Path, name: str = "hub-receipt.key") -> tuple[ReceiptSigningKey, Path]:
    key_path = tmp_path / name
    generate_receipt_signing_key(key_path)
    return load_receipt_signing_key(key_path), Path(f"{key_path}.pub")


def _signed(tmp_path: Path, key: ReceiptSigningKey, **fields: Any) -> dict[str, Any]:
    db = tmp_path / "hub.db"
    if not db.exists():
        store = EventStore(db)
        for index in range(1, 5):
            store.append("claim", {"task_id": f"T{index}"}, ts=float(index))
        store.close()
    merkle = root_to_json(run_root(db))
    receipt: dict[str, Any] = {
        "task_id": "T1",
        "owner": "alice",
        "evidence": ["pytest -q passed"],
        "changed_files": ["src/a.py"],
        "git_head": "a" * 40,
        "timestamp": 1795700000.5,
        "verification": {"merkle": merkle},
    }
    receipt.update(fields)
    receipt["verification"]["merkle_signature"] = sign_merkle_commitment(merkle, key=key)
    receipt["verification"]["body_signature"] = sign_receipt_body(receipt, key=key)
    return receipt


def _check(tmp_path: Path, receipt: dict[str, Any] | str, pub: Path, mode: str) -> int:
    path = tmp_path / "receipt.json"
    path.write_text(receipt if isinstance(receipt, str) else json.dumps(receipt), encoding="utf-8")
    argv = ["policy-check", "T1", "--policy", str(_policy(tmp_path, mode)), "--receipt-json"]
    argv += [str(path), "--trusted-signing-key", str(pub), "--enforce"]
    return cli_policy_check._cmd_policy_check(_parser().parse_args(argv))


def test_a_genuine_body_signed_receipt_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The real signer and the real verifier agree on an unchanged receipt."""
    key, pub = _keypair(tmp_path)
    assert _check(tmp_path, _signed(tmp_path, key), pub, "enforcement") == 0
    out = capsys.readouterr().out
    assert "receipt_signature: hub key" in out
    assert "receipt_signature: pass" in out


def test_a_spliced_receipt_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A fabricated body carrying a genuine receipt's signatures does not verify."""
    key, pub = _keypair(tmp_path)
    genuine = _signed(tmp_path, key)
    forged = _signed(tmp_path, key, task_id="T-FORGED", owner="mallory")
    forged["changed_files"] = ["src/backdoor.py"]
    forged["git_head"] = "0" * 40
    forged["verification"] = copy.deepcopy(genuine["verification"])
    assert _check(tmp_path, forged, pub, "enforcement") == 1
    assert "receipt body signature does not verify" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("field", "value"), [("changed_files", ["src/other.py"]), ("git_head", "b" * 40)]
)
def test_a_body_edited_after_signing_is_refused(tmp_path: Path, field: str, value: Any) -> None:
    """Changing any body field after signing breaks the body signature."""
    key, pub = _keypair(tmp_path)
    receipt = _signed(tmp_path, key)
    receipt[field] = value
    assert _check(tmp_path, receipt, pub, "enforcement") == 1


def test_a_changed_commitment_breaks_the_body_signature(tmp_path: Path) -> None:
    """The commitment is part of the signed body, so a swapped root fails the body check."""
    key, pub = _keypair(tmp_path)
    receipt = _signed(tmp_path, key)
    verification_key = load_receipt_verification_key(pub)
    receipt["verification"]["merkle"] = {**receipt["verification"]["merkle"], "root": "f" * 64}
    check = check_receipt_body_signature(
        receipt, trusted_keys={verification_key.key_id: verification_key.public_key}
    )
    assert check.status == "fail"


def test_a_commitment_only_receipt_is_legacy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Under enforcement a legacy receipt fails; in advisory mode it warns."""
    key, pub = _keypair(tmp_path)
    receipt = _signed(tmp_path, key)
    del receipt["verification"]["body_signature"]
    assert _check(tmp_path, receipt, pub, "enforcement") == 1
    assert LEGACY_REASON in capsys.readouterr().out
    assert _check(tmp_path, receipt, pub, "advisory") == 0
    assert "receipt_signature: legacy" in capsys.readouterr().out


def test_the_rule_runs_when_the_policy_names_no_signature_rule(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An enforcement policy with no rules still blocks a legacy receipt under a trusted key."""
    key, pub = _keypair(tmp_path)
    receipt = _signed(tmp_path, key)
    del receipt["verification"]["body_signature"]
    path = tmp_path / "receipt.json"
    path.write_text(json.dumps(receipt), encoding="utf-8")
    argv = ["policy-check", "T1", "--policy", str(_policy(tmp_path)), "--receipt-json", str(path)]
    argv += ["--trusted-signing-key", str(pub), "--enforce", "--json"]
    assert cli_policy_check._cmd_policy_check(_parser().parse_args(argv)) == 1
    report = json.loads(capsys.readouterr().out)
    rules = {decision["rule"]: decision["status"] for decision in report["decisions"]}
    assert rules["receipt_signature"] == "fail"
    assert report["evidence_verdict"]["receipt_signature"] == "legacy"


def test_an_untrusted_body_signer_is_refused(tmp_path: Path) -> None:
    """A body signed by a key outside the trusted set does not pass."""
    key, _pub = _keypair(tmp_path)
    _other, other_pub = _keypair(tmp_path, "other.key")
    assert _check(tmp_path, _signed(tmp_path, key), other_pub, "enforcement") == 1


def test_a_trusted_signature_under_an_untrusted_key_id_is_refused(tmp_path: Path) -> None:
    """The envelope's key id selects the key; a valid signature under another id is not trusted."""
    key, pub = _keypair(tmp_path)
    receipt = _signed(tmp_path, key)
    receipt["verification"]["body_signature"]["key_id"] = "not-a-trusted-key"
    verification_key = load_receipt_verification_key(pub)
    check = check_receipt_body_signature(
        receipt, trusted_keys={verification_key.key_id: verification_key.public_key}
    )
    assert check.status == "fail"
    assert check.verdict is AefVerdictCode.UNKNOWN_KEY
    assert "untrusted key: not-a-trusted-key" in check.reason


@pytest.mark.parametrize(("envelope_field", "value"), [("version", 99), ("algorithm", "rsa-pss")])
def test_an_unsupported_envelope_is_refused(
    tmp_path: Path, envelope_field: str, value: Any
) -> None:
    """A body signature naming another version or algorithm fails before any key lookup."""
    key, pub = _keypair(tmp_path)
    receipt = _signed(tmp_path, key)
    receipt["verification"]["body_signature"][envelope_field] = value
    verification_key = load_receipt_verification_key(pub)
    check = check_receipt_body_signature(
        receipt, trusted_keys={verification_key.key_id: verification_key.public_key}
    )
    assert check.status == "fail"
    assert check.verdict is AefVerdictCode.UNSUPPORTED_VERSION


def test_a_malformed_envelope_fails_and_a_malformed_verification_has_no_signature(
    tmp_path: Path,
) -> None:
    """A non-object envelope is a fail; a non-object verification carries no signature at all."""
    key, pub = _keypair(tmp_path)
    verification_key = load_receipt_verification_key(pub)
    trusted = {verification_key.key_id: verification_key.public_key}
    receipt = _signed(tmp_path, key)
    receipt["verification"]["body_signature"] = "not-an-object"
    check = check_receipt_body_signature(receipt, trusted_keys=trusted)
    assert (check.status, check.reason) == ("fail", "body signature is not an object")
    receipt["verification"] = "not-an-object"
    assert check_receipt_body_signature(receipt, trusted_keys=trusted).status == "not_applicable"


def test_verify_release_refuses_a_body_it_cannot_sign(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A body holding a lone surrogate is refused with exit 2, and no file is written."""
    monkeypatch.chdir(tmp_path)
    _key, _pub = _keypair(tmp_path)
    db = tmp_path / "hub.db"
    store = EventStore(db)
    store.append("claim", {"task_id": "T1"}, ts=1.0)
    store.close()
    output = tmp_path / "receipt.json"
    args = argparse.Namespace(
        task_id="T1",
        name="USER\ud800",
        run=[f'{sys.executable} -c "pass"'],
        artifacts=[],
        output=str(output),
        signature="",
        merkle_db=str(db),
        signing_key=str(tmp_path / "hub-receipt.key"),
    )
    assert cli_verify_release._cmd_verify_release(args) == 2
    assert "receipt body cannot be canonicalised" in capsys.readouterr().err
    assert not output.exists()


def test_a_repeated_key_or_a_non_finite_constant_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A receipt file that repeats a key or holds NaN is refused before any rule."""
    key, pub = _keypair(tmp_path)
    text = json.dumps(_signed(tmp_path, key))
    repeated = text.replace(
        '"changed_files": ', '"changed_files": ["src/evil.py"], "changed_files": ', 1
    )
    assert _check(tmp_path, repeated, pub, "enforcement") == 2
    assert "repeats the key 'changed_files'" in capsys.readouterr().out
    assert _check(tmp_path, text.replace("1795700000.5", "NaN", 1), pub, "enforcement") == 2
    assert "non-finite constant NaN" in capsys.readouterr().out


def test_signing_refuses_what_the_profile_cannot_encode(tmp_path: Path) -> None:
    """NaN, Infinity and a lone surrogate are refused at signing."""
    key, _pub = _keypair(tmp_path)
    for value in (float("nan"), float("inf"), "\ud800"):
        with pytest.raises(ReceiptSigningError):
            sign_receipt_body({"task_id": "T1", "note": value}, key=key)


def test_a_lone_surrogate_in_a_signed_body_fails_without_raising(tmp_path: Path) -> None:
    """Verification of a body that cannot be encoded is a fail, not an exception."""
    key, pub = _keypair(tmp_path)
    receipt = _signed(tmp_path, key)
    receipt["owner"] = "\ud800"
    verification_key = load_receipt_verification_key(pub)
    check = check_receipt_body_signature(
        receipt, trusted_keys={verification_key.key_id: verification_key.public_key}
    )
    assert check.status == "fail"


def test_the_committed_vector_pins_the_profile() -> None:
    """The fixture's receipt gives exactly its recorded bytes and signature."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    vector = json.loads(_VECTOR.read_text(encoding="utf-8"))
    private = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(vector["seed_hex"]))
    public = bytes.fromhex(vector["public_key_hex"])
    key = ReceiptSigningKey(key_id=receipt_key_id(public), private_key=private)
    signed = canonical_receipt_body_bytes(vector["receipt"])
    assert signed == base64.b64decode(vector["signed_bytes_base64"])
    assert signed.startswith(RECEIPT_BODY_DOMAIN)
    assert sign_receipt_body(vector["receipt"], key=key) == vector["signature"]
    receipt = copy.deepcopy(vector["receipt"])
    receipt["verification"]["body_signature"] = vector["signature"]
    check = check_receipt_body_signature(receipt, trusted_keys={vector["key_id"]: public})
    assert check.status == "pass"


def test_a_real_verify_release_receipt_round_trips_through_its_file(tmp_path: Path) -> None:
    """verify-release signs the body; policy-check reads the file back and verifies it."""
    key_path = tmp_path / "hub-receipt.key"
    assert run_cli("merkle", "keygen", str(key_path)).ok()
    with isolated_hub(tmp_path) as hub:
        run_cli("task", "declare", "BUILD", "--title", "build step", uri=hub.uri)
        receipt = tmp_path / "receipt.json"
        built = run_cli(
            "verify-release",
            "BUILD",
            "--name",
            "USER",
            "--run",
            "true",
            "--merkle-db",
            str(hub.db_path),
            "--signing-key",
            str(key_path),
            "--output",
            str(receipt),
        )
        assert built.ok(), built.output
    data = json.loads(receipt.read_text(encoding="utf-8"))
    assert isinstance(data["verification"]["timestamp"], float)
    assert data["verification"]["body_signature"]["algorithm"] == "ed25519"
    policy = _policy(tmp_path)
    checked = run_cli(
        "policy-check",
        "BUILD",
        "--policy",
        str(policy),
        "--receipt-json",
        str(receipt),
        "--trusted-signing-key",
        f"{key_path}.pub",
        "--enforce",
    )
    assert checked.ok(), checked.output
    assert "receipt_signature: pass" in checked.stdout
