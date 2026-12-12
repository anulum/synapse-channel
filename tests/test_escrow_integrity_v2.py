# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — share-digest and key-fingerprint integrity tests for threshold escrow v2
"""Verify share digests, manifests, post-reconstruction fingerprints, and row-MAC escrow."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
from dataclasses import replace
from pathlib import Path

import pytest

from invalid_arguments import invalid_arguments
from synapse_channel import cli
from synapse_channel.core.at_rest_escrow import (
    ESCROW_KEY_FP_DOMAIN_V2,
    ESCROW_KEY_KIND_AT_REST_DEK,
    ESCROW_KEY_KIND_ROW_MAC_KEY,
    ESCROW_MANIFEST_FILENAME,
    ESCROW_MANIFEST_SCHEMA,
    ESCROW_SHARE_DIGEST_DOMAIN_V2,
    ESCROW_SHARE_SCHEMA,
    ESCROW_SHARE_SCHEMA_V1,
    EscrowIntegrityError,
    EscrowManifest,
    EscrowShare,
    compute_escrow_key_fingerprint,
    compute_escrow_share_digest,
    escrow_manifest_path,
    load_escrow_manifest,
    load_escrow_share,
    recover_data_key,
    recover_key_file,
    split_data_key,
    split_key_file,
    write_escrow_share,
)
from synapse_channel.core.at_rest_format import KEY_BYTES
from synapse_channel.core.at_rest_keys import generate_key_file, load_key_file
from synapse_channel.core.error_boundaries import CLI_USAGE_ERROR, cli_exit_code_for_error
from synapse_channel.core.errors import SynapseError, error_code
from synapse_channel.core.event_row_mac import (
    RowMacKey,
    load_or_create_row_mac_key,
    load_row_mac_key,
)


def _tamper_one_bit(data: bytes, byte_idx: int = 0, bit_mask: int = 0x01) -> bytes:
    mutated = bytearray(data)
    mutated[byte_idx] ^= bit_mask
    return bytes(mutated)


def test_v2_share_schema_digests_and_non_secret_manifest(tmp_path: Path) -> None:
    """v2 split emits domain-separated share digests, key fingerprint, and a non-secret manifest."""
    assert ESCROW_SHARE_SCHEMA == "synapse-at-rest-escrow-share.v2"
    assert ESCROW_MANIFEST_SCHEMA == "synapse-at-rest-escrow-manifest.v2"
    assert ESCROW_KEY_FP_DOMAIN_V2 == b"SYNAPSE-CHANNEL:ESCROW-KEY-FP:v2\x00"
    assert ESCROW_SHARE_DIGEST_DOMAIN_V2 == b"SYNAPSE-CHANNEL:ESCROW-SHARE:v2\x00"

    key_path = generate_key_file(tmp_path / "store.key")
    raw_key = load_key_file(key_path)
    out_dir = tmp_path / "escrow"
    written = split_key_file(key_path, threshold=2, share_count=3, out_dir=out_dir, group_id="g-v2")
    assert len(written) == 3

    manifest_file = escrow_manifest_path(out_dir)
    assert manifest_file == out_dir / ESCROW_MANIFEST_FILENAME
    assert manifest_file.is_file()
    manifest_text = manifest_file.read_text(encoding="utf-8")
    # Manifest must hold zero secret key or share payload bytes.
    assert base64.b64encode(raw_key).decode("ascii") not in manifest_text
    assert raw_key.hex() not in manifest_text

    manifest = load_escrow_manifest(manifest_file)
    assert isinstance(manifest, EscrowManifest)
    assert manifest.group_id == "g-v2"
    assert manifest.key_kind == ESCROW_KEY_KIND_AT_REST_DEK
    assert manifest.key_meta == {}
    assert manifest.threshold == 2
    assert manifest.share_count == 3
    expected_fp = compute_escrow_key_fingerprint("g-v2", ESCROW_KEY_KIND_AT_REST_DEK, raw_key)
    assert manifest.key_fingerprint_sha256 == expected_fp
    assert sorted(manifest.share_digests) == ["1", "2", "3"]

    for share_path in written:
        share = load_escrow_share(share_path)
        assert share.schema == ESCROW_SHARE_SCHEMA
        assert share.key_kind == ESCROW_KEY_KIND_AT_REST_DEK
        assert share.key_fingerprint_sha256 == expected_fp
        assert share.share_digest_sha256 == manifest.share_digests[str(share.index)]
        assert base64.b64encode(share.payload).decode("ascii") not in manifest_text

    # Same raw key in a different group produces a distinct domain-separated fingerprint.
    other_fp = compute_escrow_key_fingerprint("g-other", ESCROW_KEY_KIND_AT_REST_DEK, raw_key)
    assert other_fp != expected_fp

    out_key = tmp_path / "recovered.key"
    recover_key_file([written[0], written[2]], out_path=out_key, manifest_path=manifest_file)
    assert load_key_file(out_key) == raw_key


def test_single_bit_flip_in_share_payload_is_refused_before_reconstruction_naming_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A 1-bit payload flip is caught by per-share digest check BEFORE Lagrange runs."""
    from synapse_channel.core import at_rest_escrow as escrow_mod

    secret = secrets.token_bytes(KEY_BYTES)
    shares = list(split_data_key(secret, threshold=2, share_count=3, group_id="g-flip"))
    shares[1] = replace(shares[1], payload=_tamper_one_bit(shares[1].payload, 5, 0x04))

    def _forbid_lagrange(_points: list[tuple[int, int]]) -> int:
        raise AssertionError("Lagrange reconstruction must not run on a tampered share")

    monkeypatch.setattr(escrow_mod, "_lagrange_at_zero", _forbid_lagrange)
    with pytest.raises(EscrowIntegrityError, match=r"share 2"):
        recover_data_key(shares[:2])

    # Disk recovery writes no output file on tampered share.
    out_key = tmp_path / "never_written.key"
    with pytest.raises(EscrowIntegrityError, match=r"share 2"):
        recover_key_file(shares[:2], out_path=out_key)
    assert not out_key.exists()


def test_forged_payload_and_self_digest_caught_by_manifest_and_by_post_reconstruction_fingerprint(
    tmp_path: Path,
) -> None:
    """Tampered payload with recomputed digest is caught with and without a manifest."""
    key_path = generate_key_file(tmp_path / "dek.key")
    out_dir = tmp_path / "escrow"
    written = split_key_file(
        key_path, threshold=2, share_count=3, out_dir=out_dir, group_id="g-col"
    )
    manifest_file = escrow_manifest_path(out_dir)

    share2 = load_escrow_share(written[1])
    bad_payload = _tamper_one_bit(share2.payload, 0, 0x80)
    recomputed_digest = compute_escrow_share_digest(
        group_id=share2.group_id,
        key_kind=share2.key_kind,
        index=share2.index,
        threshold=share2.threshold,
        share_count=share2.share_count,
        key_fingerprint_sha256=share2.key_fingerprint_sha256,
        payload=bad_payload,
    )
    forged_share2 = replace(share2, payload=bad_payload, share_digest_sha256=recomputed_digest)
    forged_path = write_escrow_share(tmp_path / "forged-share-02.json", forged_share2)

    # 1) With manifest: refused naming share 2 due to manifest digest mismatch.
    out_with_manifest = tmp_path / "out_manifest.key"
    with pytest.raises(EscrowIntegrityError, match=r"share 2.*manifest|manifest.*share 2"):
        recover_key_file(
            [written[0], forged_path],
            out_path=out_with_manifest,
            manifest_path=manifest_file,
        )
    assert not out_with_manifest.exists()

    # 2) Without manifest: caught by post-reconstruction key_fingerprint_sha256 mismatch!
    out_no_manifest = tmp_path / "out_no_manifest.key"
    with pytest.raises(EscrowIntegrityError, match=r"fingerprint"):
        recover_key_file([written[0], forged_path], out_path=out_no_manifest)
    assert not out_no_manifest.exists()


def test_cross_share_disagreement_on_key_kind_fingerprint_and_meta_is_refused() -> None:
    """Shares disagreeing on key_kind, key_fingerprint_sha256, or key_meta fail closed."""
    secret = secrets.token_bytes(KEY_BYTES)
    shares = list(
        split_data_key(
            secret,
            threshold=2,
            share_count=3,
            group_id="g-agree",
            key_kind=ESCROW_KEY_KIND_ROW_MAC_KEY,
            key_meta={"kid": "legacy-v1", "since_seq": 42},
        )
    )
    with pytest.raises(EscrowIntegrityError, match="same key_kind"):
        recover_data_key([shares[0], replace(shares[1], key_kind=ESCROW_KEY_KIND_AT_REST_DEK)])
    with pytest.raises(EscrowIntegrityError, match="same key_fingerprint_sha256"):
        recover_data_key([shares[0], replace(shares[1], key_fingerprint_sha256="0" * 64)])
    with pytest.raises(EscrowIntegrityError, match="same key_meta"):
        recover_data_key(
            [shares[0], replace(shares[1], key_meta={"kid": "other", "since_seq": 42})]
        )


def test_row_mac_key_escrow_round_trip_api_and_cli(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Row-MAC key files split and recover with key bytes, kid, and since_seq preserved."""
    rowmac_path = tmp_path / "hub.db.rowmac.key"
    original = load_or_create_row_mac_key(rowmac_path, current_max_seq=1234, log_has_macs=False)
    shares_dir = tmp_path / "rowmac_shares"

    assert (
        cli.main(
            [
                "encrypt-key",
                "escrow-split",
                "--key",
                str(rowmac_path),
                "--key-kind",
                ESCROW_KEY_KIND_ROW_MAC_KEY,
                "--threshold",
                "2",
                "--shares",
                "3",
                "--out-dir",
                str(shares_dir),
            ]
        )
        == 0
    )
    split_out = capsys.readouterr().out
    assert "wrote 3 escrow shares" in split_out
    assert ESCROW_MANIFEST_FILENAME in split_out

    manifest_file = escrow_manifest_path(shares_dir)
    manifest = load_escrow_manifest(manifest_file)
    assert manifest.key_kind == ESCROW_KEY_KIND_ROW_MAC_KEY
    assert manifest.key_meta == {"kid": "legacy-v1", "since_seq": 1234}

    recovered_rowmac = tmp_path / "recovered.rowmac.key"
    assert (
        cli.main(
            [
                "encrypt-key",
                "escrow-recover",
                "--share",
                str(shares_dir / "share-01.json"),
                "--share",
                str(shares_dir / "share-03.json"),
                "--manifest",
                str(manifest_file),
                "--out",
                str(recovered_rowmac),
            ]
        )
        == 0
    )
    capsys.readouterr()

    loaded = load_row_mac_key(recovered_rowmac)
    assert loaded == original
    assert loaded.since_seq == 1234
    assert loaded.mac(1235, 100.0, "chat", "{}") == original.mac(1235, 100.0, "chat", "{}")


def test_legacy_v1_escrow_refused_by_default_and_requires_expected_key_fingerprint(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    """Legacy v1 shares fail closed by default and require explicit opt-in + SHA-256 fingerprint."""
    secret = secrets.token_bytes(KEY_BYTES)
    raw_sha256 = hashlib.sha256(secret).hexdigest()
    v2_shares = split_data_key(secret, threshold=2, share_count=3, group_id="g-leg")
    v1_paths: list[Path] = []
    for share in v2_shares[:2]:
        v1_doc = {
            "schema": ESCROW_SHARE_SCHEMA_V1,
            "group_id": share.group_id,
            "index": share.index,
            "threshold": share.threshold,
            "share_count": share.share_count,
            "payload": base64.b64encode(share.payload).decode("ascii"),
        }
        p = tmp_path / f"v1-share-{share.index:02d}.json"
        p.write_text(json.dumps(v1_doc), encoding="utf-8")
        v1_paths.append(p)

    loaded_v1 = [load_escrow_share(p) for p in v1_paths]
    assert all(s.schema == ESCROW_SHARE_SCHEMA_V1 for s in loaded_v1)

    # 1) Refused by default, even when expected_key_fingerprint is supplied.
    with pytest.raises(EscrowIntegrityError, match="refused by default"):
        recover_data_key(loaded_v1)
    with pytest.raises(EscrowIntegrityError, match="refused by default"):
        recover_data_key(loaded_v1, expected_key_fingerprint=raw_sha256)

    # 2) Refused when allow_unverified_v1=True without expected_key_fingerprint.
    with pytest.raises(EscrowIntegrityError, match="expected_key_fingerprint"):
        recover_data_key(loaded_v1, allow_unverified_v1=True)

    # 3) Refused when expected_key_fingerprint mismatches (and CLI writes nothing).
    wrong_out = tmp_path / "wrong_v1.key"
    assert (
        cli.main(
            [
                "encrypt-key",
                "escrow-recover",
                "--share",
                str(v1_paths[0]),
                "--share",
                str(v1_paths[1]),
                "--allow-unverified-v1-escrow",
                "--expected-key-fingerprint",
                "f" * 64,
                "--out",
                str(wrong_out),
            ]
        )
        == CLI_USAGE_ERROR
    )
    assert not wrong_out.exists()
    capsys.readouterr()

    # 4) Succeeds with loud warning when both flags match raw SHA-256(reconstructed_key).
    ok_out = tmp_path / "ok_v1.key"
    with caplog.at_level(logging.WARNING):
        assert (
            cli.main(
                [
                    "encrypt-key",
                    "escrow-recover",
                    "--share",
                    str(v1_paths[0]),
                    "--share",
                    str(v1_paths[1]),
                    "--allow-unverified-v1-escrow",
                    "--expected-key-fingerprint",
                    raw_sha256,
                    "--out",
                    str(ok_out),
                ]
            )
            == 0
        )
    assert load_key_file(ok_out) == secret
    assert any("v1" in rec.message.lower() for rec in caplog.records)
    capsys.readouterr()


def test_escrow_integrity_error_taxonomy_and_cli_boundary() -> None:
    """EscrowIntegrityError joins SynapseError with stable code and CLI exit mapping."""
    exc = EscrowIntegrityError("tampered share 1")
    assert isinstance(exc, SynapseError)
    assert isinstance(exc, ValueError)
    assert error_code(exc) == "escrow_integrity"
    assert cli_exit_code_for_error(exc) == CLI_USAGE_ERROR


def test_escrow_v2_validation_manifest_and_cli_edge_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], pytestconfig: pytest.Config
) -> None:
    """Exercise all remaining validation, manifest, v2-fingerprint, and CLI error branches."""
    from typing import Any, cast

    from synapse_channel.core.at_rest_escrow import (
        _gf_inv,
        build_escrow_manifest,
    )

    secret = secrets.token_bytes(KEY_BYTES)
    raw_sha = hashlib.sha256(secret).hexdigest()
    shares = split_data_key(secret, threshold=2, share_count=3, group_id="g-edge")
    manifest = build_escrow_manifest(shares)

    # GF(2^8) inverse of zero raises ValueError.
    with pytest.raises(ValueError, match="zero"):
        _gf_inv(0)

    # Validation checks on digest/fingerprint/key_kind/key_meta helpers.
    with pytest.raises(EscrowIntegrityError, match="group_id"):
        compute_escrow_key_fingerprint("", ESCROW_KEY_KIND_AT_REST_DEK, secret)
    with pytest.raises(EscrowIntegrityError, match="32 bytes"):
        compute_escrow_key_fingerprint("g", ESCROW_KEY_KIND_AT_REST_DEK, b"short")
    with pytest.raises(EscrowIntegrityError, match="unsupported escrow key_kind"):
        with invalid_arguments(pytestconfig, "core.at_rest_escrow", "key_kind"):
            compute_escrow_key_fingerprint("g", cast(Any, "unknown_kind"), secret)
    with pytest.raises(EscrowIntegrityError, match="group_id"):
        compute_escrow_share_digest(
            group_id="",
            key_kind=ESCROW_KEY_KIND_AT_REST_DEK,
            index=1,
            threshold=2,
            share_count=3,
            key_fingerprint_sha256="a" * 64,
            payload=shares[0].payload,
        )
    with pytest.raises(EscrowIntegrityError, match="64 lowercase"):
        compute_escrow_share_digest(
            group_id="g",
            key_kind=ESCROW_KEY_KIND_AT_REST_DEK,
            index=1,
            threshold=2,
            share_count=3,
            key_fingerprint_sha256="NOT-HEX",
            payload=shares[0].payload,
        )
    with pytest.raises(EscrowIntegrityError, match="32 bytes"):
        compute_escrow_share_digest(
            group_id="g",
            key_kind=ESCROW_KEY_KIND_AT_REST_DEK,
            index=1,
            threshold=2,
            share_count=3,
            key_fingerprint_sha256="a" * 64,
            payload=b"short",
        )
    with pytest.raises(EscrowIntegrityError, match="out of range"):
        compute_escrow_share_digest(
            group_id="g",
            key_kind=ESCROW_KEY_KIND_AT_REST_DEK,
            index=0,
            threshold=2,
            share_count=3,
            key_fingerprint_sha256="a" * 64,
            payload=shares[0].payload,
        )

    # key_meta validation for both key kinds.
    with pytest.raises(EscrowIntegrityError, match="at_rest_dek"):
        split_data_key(secret, threshold=2, share_count=2, key_meta={"extra": 1})
    with pytest.raises(EscrowIntegrityError, match="kid"):
        split_data_key(
            secret,
            threshold=2,
            share_count=2,
            key_kind=ESCROW_KEY_KIND_ROW_MAC_KEY,
            key_meta={"kid": "", "since_seq": 0},
        )
    with pytest.raises(EscrowIntegrityError, match="since_seq"):
        split_data_key(
            secret,
            threshold=2,
            share_count=2,
            key_kind=ESCROW_KEY_KIND_ROW_MAC_KEY,
            key_meta={"kid": "k1", "since_seq": True},
        )
    with pytest.raises(EscrowIntegrityError, match="only contain"):
        split_data_key(
            secret,
            threshold=2,
            share_count=2,
            key_kind=ESCROW_KEY_KIND_ROW_MAC_KEY,
            key_meta={"kid": "k1", "since_seq": 0, "bonus": 1},
        )

    # Manifest refusals, v1 to_document, mixed/unsupported schemas, and v2 expected_fp.
    with pytest.raises(EscrowIntegrityError, match="empty"):
        build_escrow_manifest([])
    v1_share = EscrowShare(
        group_id="g-edge",
        index=1,
        threshold=2,
        share_count=3,
        payload=shares[0].payload,
        schema=ESCROW_SHARE_SCHEMA_V1,
    )
    assert v1_share.to_document()["schema"] == ESCROW_SHARE_SCHEMA_V1
    assert "share_digest_sha256" not in v1_share.to_document()
    with pytest.raises(EscrowIntegrityError, match="version-2"):
        build_escrow_manifest([v1_share])
    with pytest.raises(EscrowIntegrityError, match="same schema"):
        recover_data_key([v1_share, shares[1]])
    with pytest.raises(EscrowIntegrityError, match="unsupported escrow share schema"):
        recover_data_key([replace(shares[0], schema="v99"), replace(shares[1], schema="v99")])
    assert (
        recover_data_key(shares[:2], expected_key_fingerprint=manifest.key_fingerprint_sha256)
        == secret
    )
    with pytest.raises(EscrowIntegrityError, match="not raw SHA-256"):
        recover_data_key(shares[:2], expected_key_fingerprint=raw_sha)
    with pytest.raises(EscrowIntegrityError, match="expected_key_fingerprint"):
        recover_data_key(shares[:2], expected_key_fingerprint="0" * 64)

    # Manifest metadata mismatch & in-memory EscrowManifest pass-through to recover_key_file.
    wrong_manifest = replace(manifest, group_id="other-group")
    with pytest.raises(EscrowIntegrityError, match="manifest metadata"):
        recover_data_key(shares[:2], manifest=wrong_manifest)
    recovered_in_mem = recover_key_file(
        shares[:2],
        out_path=tmp_path / "in_mem_manifest.key",
        manifest_path=manifest,
    )
    assert load_key_file(recovered_in_mem) == secret

    # Malformed share JSON: non-dict, bool index, non-mapping key_meta.
    for idx, doc in enumerate(
        (
            "[]",
            json.dumps({**shares[0].to_document(), "index": True}),
            json.dumps({**shares[0].to_document(), "key_meta": ["not", "dict"]}),
        )
    ):
        bad_share = tmp_path / f"bad_share_{idx}.json"
        bad_share.write_text(doc, encoding="utf-8")
        with pytest.raises(ValueError):
            load_escrow_share(bad_share)

    # Malformed manifest JSON cases.
    base_manifest = manifest.to_document()
    for idx, bad_m in enumerate(
        (
            {"schema": "nope"},
            {**base_manifest, "group_id": ""},
            {**base_manifest, "key_meta": "not-a-dict"},
            {**base_manifest, "threshold": True},
            {**base_manifest, "threshold": 1},
            {**base_manifest, "share_digests": {}},
            {**base_manifest, "share_digests": {"bad": "a" * 64}},
        )
    ):
        mf = tmp_path / f"bad_manifest_{idx}.json"
        mf.write_text(json.dumps(bad_m), encoding="utf-8")
        with pytest.raises(EscrowIntegrityError):
            load_escrow_manifest(mf)

    # CLI escrow-split SynapseError path (bad row_mac_key file).
    bad_rm = tmp_path / "bad.rowmac.key"
    bad_rm.write_text("not a row mac key\n", encoding="utf-8")
    bad_rm.chmod(0o600)
    assert (
        cli.main(
            [
                "encrypt-key",
                "escrow-split",
                "--key",
                str(bad_rm),
                "--key-kind",
                ESCROW_KEY_KIND_ROW_MAC_KEY,
                "--threshold",
                "2",
                "--shares",
                "3",
                "--out-dir",
                str(tmp_path / "bad_out"),
            ]
        )
        == CLI_USAGE_ERROR
    )
    capsys.readouterr()


def test_printed_v2_fingerprint_recovers_and_binds_row_mac_since_seq_and_subset_hint(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Verify printed v2 fingerprint anchor, key_meta/since_seq binding, and >k subset hint."""
    # 1) CLI escrow-split prints the domain-separated v2 key_fingerprint_sha256;
    # passing that exact printed value to --expected-key-fingerprint recovers cleanly, while
    # passing the raw key SHA-256 on v2 shares is refused naming the expected v2 fingerprint.
    rowmac_path = tmp_path / "hub.db.rowmac.key"
    original = load_or_create_row_mac_key(rowmac_path, current_max_seq=10, log_has_macs=False)
    shares_dir = tmp_path / "shares"
    assert (
        cli.main(
            [
                "encrypt-key",
                "escrow-split",
                "--key",
                str(rowmac_path),
                "--key-kind",
                ESCROW_KEY_KIND_ROW_MAC_KEY,
                "--threshold",
                "2",
                "--shares",
                "3",
                "--out-dir",
                str(shares_dir),
            ]
        )
        == 0
    )
    split_out = capsys.readouterr().out
    printed_lines = [
        line.split("key_fingerprint_sha256:", 1)[1].strip()
        for line in split_out.splitlines()
        if "key_fingerprint_sha256:" in line
    ]
    assert len(printed_lines) == 1
    printed_fp = printed_lines[0]
    assert isinstance(original, RowMacKey)
    raw_sha256 = hashlib.sha256(original.key).hexdigest()
    assert printed_fp != raw_sha256

    s1 = shares_dir / "share-01.json"
    s2 = shares_dir / "share-02.json"
    s3 = shares_dir / "share-03.json"

    # Printed v2 fingerprint recovers with NO manifest.
    out_ok = tmp_path / "recovered_printed.rowmac.key"
    assert (
        cli.main(
            [
                "encrypt-key",
                "escrow-recover",
                "--share",
                str(s1),
                "--share",
                str(s2),
                "--expected-key-fingerprint",
                printed_fp,
                "--out",
                str(out_ok),
            ]
        )
        == 0
    )
    capsys.readouterr()
    assert load_row_mac_key(out_ok) == original

    # Raw SHA-256 on v2 shares is refused naming the expected domain-separated v2 fingerprint.
    out_raw = tmp_path / "refused_raw.rowmac.key"
    assert (
        cli.main(
            [
                "encrypt-key",
                "escrow-recover",
                "--share",
                str(s1),
                "--share",
                str(s2),
                "--expected-key-fingerprint",
                raw_sha256,
                "--out",
                str(out_raw),
            ]
        )
        == CLI_USAGE_ERROR
    )
    err_out = capsys.readouterr().out
    assert "domain-separated key_fingerprint_sha256" in err_out
    assert "not raw SHA-256" in err_out
    assert not out_raw.exists()

    # 2) Consistently rewriting since_seq from 10 to 10^9 across shares is refused
    # BOTH by share_digest_sha256 (if digests are untouched) AND by key_fingerprint_sha256
    # even when the attacker recomputes all share digests and share fingerprints with forged meta!
    loaded = [load_escrow_share(p) for p in (s1, s2, s3)]
    forged_meta = {"kid": loaded[0].key_meta["kid"], "since_seq": 10**9}
    assert (
        compute_escrow_key_fingerprint(
            loaded[0].group_id, ESCROW_KEY_KIND_ROW_MAC_KEY, original.key, key_meta=forged_meta
        )
        != printed_fp
    )

    # (a) Rewriting since_seq without recomputing share_digest_sha256 fails share digest check.
    untouched_digest_forged = [replace(sh, key_meta=dict(forged_meta)) for sh in loaded[:2]]
    with pytest.raises(EscrowIntegrityError, match=r"share 1.*share_digest_sha256"):
        recover_data_key(untouched_digest_forged)

    # (b) Rewriting since_seq + recomputing share_digest_sha256 while keeping printed_fp fails
    # post-reconstruction key_fingerprint_sha256 check!
    recomputed_same_fp = [
        replace(
            sh,
            key_meta=dict(forged_meta),
            share_digest_sha256=compute_escrow_share_digest(
                group_id=sh.group_id,
                key_kind=sh.key_kind,
                key_meta=forged_meta,
                index=sh.index,
                threshold=sh.threshold,
                share_count=sh.share_count,
                key_fingerprint_sha256=printed_fp,
                payload=sh.payload,
            ),
        )
        for sh in loaded[:2]
    ]
    with pytest.raises(EscrowIntegrityError, match="post-reconstruction key_fingerprint_sha256"):
        recover_data_key(recomputed_same_fp)

    # (c) Rewriting since_seq + recomputing BOTH share key_fingerprint_sha256 and share digests
    # is STILL refused when anchored by the operator's printed v2 expected_key_fingerprint!
    forged_fp = compute_escrow_key_fingerprint(
        loaded[0].group_id, ESCROW_KEY_KIND_ROW_MAC_KEY, original.key, key_meta=forged_meta
    )
    fully_rebuilt = [
        replace(
            sh,
            key_meta=dict(forged_meta),
            key_fingerprint_sha256=forged_fp,
            share_digest_sha256=compute_escrow_share_digest(
                group_id=sh.group_id,
                key_kind=sh.key_kind,
                key_meta=forged_meta,
                index=sh.index,
                threshold=sh.threshold,
                share_count=sh.share_count,
                key_fingerprint_sha256=forged_fp,
                payload=sh.payload,
            ),
        )
        for sh in loaded[:2]
    ]
    with pytest.raises(EscrowIntegrityError, match="does not match expected_key_fingerprint"):
        recover_data_key(fully_rebuilt, expected_key_fingerprint=printed_fp)

    # 3) When >k shares are supplied and a self-consistent bad share is listed first,
    # the post-reconstruction error tells the operator to retry with a different subset.
    bad_payload = _tamper_one_bit(loaded[0].payload, 0, 0x01)
    bad_first = replace(
        loaded[0],
        payload=bad_payload,
        share_digest_sha256=compute_escrow_share_digest(
            group_id=loaded[0].group_id,
            key_kind=loaded[0].key_kind,
            key_meta=loaded[0].key_meta,
            index=loaded[0].index,
            threshold=loaded[0].threshold,
            share_count=loaded[0].share_count,
            key_fingerprint_sha256=loaded[0].key_fingerprint_sha256,
            payload=bad_payload,
        ),
    )
    with pytest.raises(
        EscrowIntegrityError,
        match=r"3 shares were supplied for threshold 2; retry with a different subset",
    ):
        recover_data_key([bad_first, loaded[1], loaded[2]], expected_key_fingerprint=printed_fp)
    assert (
        recover_data_key([loaded[1], loaded[2]], expected_key_fingerprint=printed_fp)
        == original.key
    )
