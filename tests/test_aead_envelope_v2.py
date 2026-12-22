# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — anulum.aead-envelope.v2 contract, counter, golden vectors, and CLI tests
"""Tests for ``anulum.aead-envelope.v2`` sealing, ring lifecycle, counters, and CLI wiring."""

from __future__ import annotations

import base64
import inspect
import json
import logging
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from invalid_arguments import invalid_arguments
from synapse_channel import cli
from synapse_channel.core.aead_envelope import (
    AEAD_AAD_DOMAIN_V2,
    AEAD_ENVELOPE_PREFIX,
    AEAD_ENVELOPE_SCHEMA,
    AEAD_ENVELOPE_VERSION_BYTE,
    AEAD_KEY_DERIVE_DOMAIN_V2,
    AEAD_KEY_RING_SCHEMA,
    AEAD_MIN_DECODED_BYTES,
    AEAD_TAG_BYTES,
    AEAD_V2_HARD_SEAL_LIMIT,
    AEAD_V2_SOFT_ALERT_LIMIT,
    AeadAuthenticationError,
    AeadContext,
    AeadEnvelopeError,
    AeadEnvelopeFormatError,
    AeadKeyEntry,
    AeadKeyExhaustedError,
    AeadKeyRetiredError,
    AeadKeyRing,
    AeadKeyRingError,
    UnsealResult,
    build_aad_v2,
    derive_purpose_key,
    hkdf_sha256,
    init_key_ring_file,
    load_key_ring_file,
    retire_key_in_ring_file,
    rotate_key_ring_file,
    seal,
    unseal,
)
from synapse_channel.core.aead_envelope_counter import (
    InMemoryAeadUsageCounter,
    SqliteAeadUsageCounter,
)
from synapse_channel.core.error_boundaries import (
    CLI_ACCESS_DENIED,
    CLI_OPERATIONAL_FAILURE,
    CLI_USAGE_ERROR,
    cli_exit_code_for_error,
)
from synapse_channel.core.errors import SynapseError, error_code

_VECTORS_PATH = Path(__file__).resolve().parent / "fixtures" / "aead_envelope_v2_vectors.json"


def _load_vectors() -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(_VECTORS_PATH.read_text(encoding="utf-8"))
    return raw


def _make_ring(
    *,
    service: str = "synapse-channel",
    purpose: str = "secret_broker_value",
    kid: str = "k1",
    key: bytes | None = None,
) -> AeadKeyRing:
    material = key if key is not None else bytes(range(32))
    return AeadKeyRing(
        service=service,
        purpose=purpose,
        entries=(AeadKeyEntry(kid=kid, state="current", key=material),),
    )


def test_public_seal_api_exposes_no_nonce_parameter() -> None:
    """Public ``seal`` must never accept a caller-supplied nonce parameter."""
    params = inspect.signature(seal).parameters
    assert not any("nonce" in name.lower() for name in params), list(params)


def test_importing_aead_modules_does_not_eagerly_import_cryptography() -> None:
    """Importing the envelope and counter modules keeps ``cryptography`` lazy."""
    probe = (
        "import sys\n"
        "import synapse_channel.core.aead_envelope\n"
        "import synapse_channel.core.aead_envelope_counter\n"
        "loaded = [\n"
        "    m for m in sys.modules if m == 'cryptography' or m.startswith('cryptography.')\n"
        "]\n"
        "print(loaded)\n"
    )
    src_root = Path(__file__).resolve().parents[1] / "src"
    result = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        check=True,
        env={**os.environ, "PYTHONPATH": str(src_root)},
        text=True,
        timeout=HANG_GUARD_SECONDS,
    )
    assert result.stdout.strip() == "[]"


def test_frozen_golden_positive_vectors_unseal_and_match_aad() -> None:
    """Every frozen cross-language golden vector unseals identically and matches canonical AAD."""
    vectors = _load_vectors()
    hkdf_vec = vectors["hkdf_purpose_derivation"]
    derived = derive_purpose_key(
        bytes.fromhex(hkdf_vec["ikm_hex"]),
        service=hkdf_vec["service"],
        purpose=hkdf_vec["purpose"],
        kid=hkdf_vec["kid"],
    )
    assert derived.hex() == hkdf_vec["derived_hex"]

    for vec in vectors["positive"]:
        ctx = AeadContext(**vec["context"])
        assert build_aad_v2(ctx, vec["kid"]).hex() == vec["aad_hex"]
        ring = _make_ring(
            service=ctx.service,
            purpose=ctx.purpose,
            kid=vec["kid"],
            key=bytes.fromhex(vec["material_hex"]),
        )
        res = unseal(vec["envelope"], context=ctx, ring=ring)
        assert res == UnsealResult(
            plaintext=bytes.fromhex(vec["expected_plaintext_hex"]),
            kid=vec["kid"],
            needs_rewrap=False,
        )
        # Binary BLOB storage representation (canonical ASCII UTF-8 bytes) also unseals cleanly.
        res_bytes = unseal(vec["envelope"].encode("ascii"), context=ctx, ring=ring)
        assert res_bytes == res


def test_frozen_golden_negative_vectors_fail_closed() -> None:
    """Every negative tamper vector across all 6 AAD fields, ciphertext, tag, and format fails."""
    vectors = _load_vectors()
    for vec in vectors["negative"]:
        ctx = AeadContext(**vec["context"])
        ring = _make_ring(
            service=ctx.service,
            purpose=ctx.purpose,
            kid=vec["kid"],
            key=bytes.fromhex(vec["material_hex"]),
        )
        expected_exc = (
            AeadAuthenticationError if vec["reason"] == "auth" else AeadEnvelopeFormatError
        )
        with pytest.raises(expected_exc):
            unseal(vec["envelope"], context=ctx, ring=ring)


def test_aad_v2_prevents_cross_tenant_cross_row_cross_column_and_separator_collision() -> None:
    """Swapping any context field or separator boundary fails authentication."""
    ring = _make_ring(service="a:b", purpose="c", kid="k1")
    ctx = AeadContext(service="a:b", purpose="c", tenant_id="t:1", entity_id="row:col_a")
    envelope = seal(b"sensitive-value", context=ctx, ring=ring)
    assert envelope.startswith(f"{AEAD_ENVELOPE_PREFIX}k1:")

    # Different entity/column or tenant fails authentication.
    with pytest.raises(AeadAuthenticationError):
        unseal(
            envelope,
            context=AeadContext(service="a:b", purpose="c", tenant_id="t:1", entity_id="row:col_b"),
            ring=ring,
        )
    with pytest.raises(AeadAuthenticationError):
        unseal(
            envelope,
            context=AeadContext(service="a:b", purpose="c", tenant_id="t:2", entity_id="row:col_a"),
            ring=ring,
        )

    # Separator-collision pair ("a:b","c") vs ("a","b:c") produces distinct AAD bytes.
    aad_left = build_aad_v2(
        AeadContext(service="a:b", purpose="c", tenant_id="t:1", entity_id="e"), "k1"
    )
    aad_right = build_aad_v2(
        AeadContext(service="a", purpose="b:c", tenant_id="t", entity_id="1:e"), "k1"
    )
    assert aad_left != aad_right
    assert aad_left.startswith(AEAD_AAD_DOMAIN_V2)
    assert aad_left.endswith(AEAD_ENVELOPE_VERSION_BYTE)

    # Ring service/purpose mismatch fails closed before decryption.
    other_ring = _make_ring(service="a", purpose="b:c", kid="k1")
    with pytest.raises(AeadKeyRingError):
        seal(b"x", context=ctx, ring=other_ring)
    with pytest.raises(AeadKeyRingError):
        unseal(envelope, context=ctx, ring=other_ring)


@pytest.mark.parametrize(
    "bad_kwargs",
    [
        {"service": "s", "purpose": "p", "tenant_id": "", "entity_id": "e"},
        {"service": "s", "purpose": "p", "tenant_id": "   ", "entity_id": "e"},
        {"service": "s", "purpose": "p", "tenant_id": "t\x001", "entity_id": "e"},
        {"service": "", "purpose": "p", "tenant_id": "t", "entity_id": "e"},
        {"service": "s", "purpose": "", "tenant_id": "t", "entity_id": "e"},
        {"service": "s", "purpose": "p", "tenant_id": "t", "entity_id": ""},
        {"service": "s", "purpose": "p", "tenant_id": "t", "entity_id": "e\x002"},
    ],
)
def test_empty_blank_or_nul_context_fields_are_always_refused(bad_kwargs: dict[str, str]) -> None:
    """Empty tenant_id or any empty/blank/NUL context field fails closed."""
    with pytest.raises(AeadEnvelopeFormatError):
        AeadContext(**bad_kwargs)


def test_ring_rotation_needs_rewrap_header_kid_swap_and_retirement() -> None:
    """Rotation sets needs_rewrap=True for previous keys; retired keys refuse naming kid."""
    ctx = AeadContext(
        service="synapse-channel",
        purpose="secret_broker_value",
        tenant_id="tenant-1",
        entity_id="secret:jwt:v1",
    )
    k1 = bytes([0x11] * 32)
    k2 = bytes([0x22] * 32)
    ring_v1 = _make_ring(kid="k1", key=k1)
    env_k1 = seal(b"payload-under-k1", context=ctx, ring=ring_v1)
    assert env_k1.startswith("v2:k1:")

    ring_v2 = ring_v1.rotate("k2", k2)
    assert ring_v2.current_kid == "k2"
    env_k2 = seal(b"payload-under-k2", context=ctx, ring=ring_v2)
    assert env_k2.startswith("v2:k2:")

    # Old k1 envelope unseals with needs_rewrap=True; new k2 has needs_rewrap=False.
    res_old = unseal(env_k1, context=ctx, ring=ring_v2)
    assert res_old == UnsealResult(plaintext=b"payload-under-k1", kid="k1", needs_rewrap=True)
    res_new = unseal(env_k2, context=ctx, ring=ring_v2)
    assert res_new == UnsealResult(plaintext=b"payload-under-k2", kid="k2", needs_rewrap=False)

    # Swapping header kid from k1 to k2 (both present in ring) fails authentication!
    forged_header = f"v2:k2:{env_k1.split(':', 2)[2]}"
    with pytest.raises(AeadAuthenticationError):
        unseal(forged_header, context=ctx, ring=ring_v2)

    # Retiring current key is refused.
    with pytest.raises(AeadKeyRingError, match="cannot retire current AEAD key"):
        ring_v2.retire("k2")

    # Retiring k1 refuses future unseals naming k1 without falling back to k2.
    ring_v3 = ring_v2.retire("k1")
    with pytest.raises(AeadKeyRetiredError, match="k1"):
        unseal(env_k1, context=ctx, ring=ring_v3)
    assert unseal(env_k2, context=ctx, ring=ring_v3).plaintext == b"payload-under-k2"

    # Unknown kid fails closed without trying other keys.
    unknown_env = f"v2:k999:{env_k2.split(':', 2)[2]}"
    with pytest.raises(AeadKeyRingError, match="k999"):
        unseal(unknown_env, context=ctx, ring=ring_v3)


def test_ring_invariants_and_envelope_format_guards() -> None:
    """Ring invariants and strict RFC 4648 §5 unpadded base64 / legacy guards fail closed."""
    k = bytes([0x33] * 32)
    with pytest.raises(AeadKeyRingError):
        AeadKeyRing(service="s", purpose="p", entries=())
    with pytest.raises(AeadKeyRingError):
        AeadKeyRing(
            service="s",
            purpose="p",
            entries=(
                AeadKeyEntry(kid="k1", state="current", key=k),
                AeadKeyEntry(kid="k2", state="current", key=k),
            ),
        )
    with pytest.raises(AeadKeyRingError):
        AeadKeyRing(
            service="s",
            purpose="p",
            entries=(
                AeadKeyEntry(kid="k1", state="current", key=k),
                AeadKeyEntry(kid="k1", state="previous", key=k),
            ),
        )
    with pytest.raises(AeadEnvelopeFormatError):
        AeadKeyEntry(kid="bad:kid", state="current", key=k)
    with pytest.raises(AeadEnvelopeFormatError):
        AeadKeyEntry(kid="a" * 65, state="current", key=k)
    with pytest.raises(AeadKeyRingError):
        AeadKeyEntry(kid="k1", state="current", key=b"short")
    with pytest.raises(AeadKeyRingError):
        AeadKeyEntry(kid="k1", state="retired", key=k)

    ring = _make_ring(service="s", purpose="p", kid="k1", key=k)
    ctx = AeadContext(service="s", purpose="p", tenant_id="t", entity_id="e")
    valid = seal(b"abc", context=ctx, ring=ring)
    _, _, valid_b64 = valid.split(":", 2)

    # Whitespace, standard '+'/'/', padding '=', extra colons, non-ASCII bytes refused.
    for bad in (
        f" {valid}",
        f"{valid}\n",
        f"v2:k1:{valid_b64}=",
        f"v2:k1:{valid_b64}:extra",
        "v2:k1:++++" + "A" * 40,
        b"\xff\xfeinvalid",
        "unprefixed-plaintext",
    ):
        with pytest.raises(AeadEnvelopeFormatError):
            unseal(bad, context=ctx, ring=ring)

    # Even with allow_legacy_v1=True, missing legacy_unsealer still refuses plaintext pass-through.
    with pytest.raises(AeadEnvelopeFormatError):
        unseal("legacy-blob", context=ctx, ring=ring, allow_legacy_v1=True)

    # Explicit legacy_unsealer returns needs_rewrap=True.
    def _legacy_decode(raw: str | bytes, c: AeadContext) -> bytes:
        text = raw.decode("ascii") if isinstance(raw, bytes) else raw
        return f"{text}|{c.entity_id}".encode()

    legacy_res = unseal(
        "legacy-blob",
        context=ctx,
        ring=ring,
        allow_legacy_v1=True,
        legacy_unsealer=_legacy_decode,
    )
    assert legacy_res == UnsealResult(
        plaintext=b"legacy-blob|e",
        kid="legacy-v1",
        needs_rewrap=True,
    )


def test_nonce_uniqueness_over_256_seals() -> None:
    """Repeated seals under the same key and context emit unique 12-byte nonces."""
    ring = _make_ring(kid="k1")
    ctx = AeadContext(
        service="synapse-channel",
        purpose="secret_broker_value",
        tenant_id="t",
        entity_id="e",
    )
    nonces: set[bytes] = set()
    envelopes: set[str] = set()
    for _ in range(256):
        env = seal(b"same-plaintext", context=ctx, ring=ring)
        envelopes.add(env)
        b64 = env.split(":", 2)[2]
        raw = base64.urlsafe_b64decode(b64 + "=" * (-len(b64) % 4))
        assert len(raw) >= AEAD_MIN_DECODED_BYTES
        assert len(raw) == 12 + len(b"same-plaintext") + AEAD_TAG_BYTES
        nonces.add(raw[:12])
    assert len(nonces) == 256
    assert len(envelopes) == 256


def test_hkdf_sha256_matches_rfc5869_and_separates_purpose_keys() -> None:
    """RFC 5869 Appendix A test case 1 matches exact OKM and purpose keys stay isolated."""
    ikm = bytes.fromhex("0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b0b")
    salt = bytes.fromhex("000102030405060708090a0b0c")
    info = bytes.fromhex("f0f1f2f3f4f5f6f7f8f9")
    expected_okm = bytes.fromhex(
        "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865"
    )
    assert hkdf_sha256(ikm, length=42, info=info, salt=salt) == expected_okm

    root = bytes([0x5A] * 32)
    k_a = derive_purpose_key(root, service="a:b", purpose="c", kid="k1")
    k_b = derive_purpose_key(root, service="a", purpose="b:c", kid="k1")
    k_c = derive_purpose_key(root, service="a:b", purpose="c", kid="k2")
    assert len({k_a, k_b, k_c}) == 3
    assert AEAD_KEY_DERIVE_DOMAIN_V2 == b"ANULUM:KEY-DERIVE:v2\x00"


def test_durable_sqlite_and_memory_counters_enforce_hard_cap_and_soft_alert(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Counter at hard_limit - 1 allows one seal then refuses; rotates cleanly to next kid."""
    assert AEAD_V2_SOFT_ALERT_LIMIT == 2**28
    assert AEAD_V2_HARD_SEAL_LIMIT == 2**30
    assert AEAD_ENVELOPE_SCHEMA == "anulum.aead-envelope.v2"
    assert AEAD_KEY_RING_SCHEMA == "synapse-aead-keyring.v2"

    ctx = AeadContext(
        service="synapse-channel",
        purpose="secret_broker_value",
        tenant_id="tenant-1",
        entity_id="secret:cap:v1",
    )
    ring = _make_ring(kid="k1", key=bytes([0x41] * 32))

    # In-memory counter: hard_limit=5, soft_limit=4.
    mem = InMemoryAeadUsageCounter(initial_counts={"k1": 3})
    with caplog.at_level(logging.WARNING):
        seal(b"fourth", context=ctx, ring=ring, counter=mem, soft_limit=4, hard_limit=5)
        seal(b"fifth", context=ctx, ring=ring, counter=mem, soft_limit=4, hard_limit=5)
    assert mem.current_count("k1") == 5
    assert any("k1" in rec.message for rec in caplog.records)
    with pytest.raises(AeadKeyExhaustedError, match="k1"):
        seal(b"sixth", context=ctx, ring=ring, counter=mem, soft_limit=4, hard_limit=5)
    assert mem.current_count("k1") == 5

    # Durable SQLite counter persists across reopen and enforces exact limit.
    db = tmp_path / "usage.db"
    with SqliteAeadUsageCounter(db) as counter:
        counter.set_count_for_migration("k1", 99)
        seal(b"100th", context=ctx, ring=ring, counter=counter, soft_limit=90, hard_limit=100)
        assert counter.current_count("k1") == 100
    with SqliteAeadUsageCounter(db) as reopened:
        assert reopened.current_count("k1") == 100
        with pytest.raises(AeadKeyExhaustedError, match="k1"):
            seal(b"101st", context=ctx, ring=ring, counter=reopened, soft_limit=90, hard_limit=100)
        # Rotating to k2 has a fresh counter and succeeds immediately.
        ring_v2 = ring.rotate("k2", bytes([0x42] * 32))
        env2 = seal(
            b"fresh-kid",
            context=ctx,
            ring=ring_v2,
            counter=reopened,
            soft_limit=90,
            hard_limit=100,
        )
        assert env2.startswith("v2:k2:")
        assert reopened.current_count("k2") == 1


def test_batched_sqlite_lease_counter_never_exceeds_hard_limit_under_concurrency(
    tmp_path: Path,
) -> None:
    """Concurrent batched-lease workers never push total seals past hard_limit."""
    db = tmp_path / "leased.db"
    hard_limit = 25
    ring = _make_ring(kid="k-lease", key=bytes([0x55] * 32))
    ctx = AeadContext(
        service="synapse-channel",
        purpose="secret_broker_value",
        tenant_id="tenant-c",
        entity_id="secret:worker:v1",
    )
    barrier = threading.Barrier(4)

    def _worker() -> int:
        succeeded = 0
        with SqliteAeadUsageCounter(db, batch_size=4) as counter:
            barrier.wait(timeout=HANG_GUARD_SECONDS)
            while True:
                try:
                    seal(
                        b"item",
                        context=ctx,
                        ring=ring,
                        counter=counter,
                        soft_limit=100,
                        hard_limit=hard_limit,
                    )
                    succeeded += 1
                except AeadKeyExhaustedError:
                    break
        return succeeded

    with ThreadPoolExecutor(max_workers=4) as pool:
        totals = list(pool.map(lambda _: _worker(), range(4)))
    assert sum(totals) == hard_limit
    with SqliteAeadUsageCounter(db) as check:
        assert check.current_count("k-lease") == hard_limit


def test_ring_file_persistence_enforces_owner_only_and_rejects_symlinks(tmp_path: Path) -> None:
    """Ring files are created 0600, refuse overwrite, refuse symlinks, and scrub retired keys."""
    ring_path = tmp_path / "ring.json"
    ring = init_key_ring_file(
        ring_path,
        service="synapse-channel",
        purpose="secret_broker_value",
        kid="k1",
    )
    assert ring.current_kid == "k1"
    if os.name == "posix":
        assert stat.S_IMODE(ring_path.stat().st_mode) == 0o600

    with pytest.raises(FileExistsError):
        init_key_ring_file(
            ring_path,
            service="synapse-channel",
            purpose="secret_broker_value",
            kid="k1",
        )

    rotated = rotate_key_ring_file(ring_path, new_kid="k2")
    assert rotated.current_kid == "k2"
    retired = retire_key_in_ring_file(ring_path, kid="k1")
    k1_obj = retired.get("k1")
    assert k1_obj is not None and k1_obj.key is None

    # Raw JSON on disk must no longer contain any key_b64 for retired k1.
    raw_doc = json.loads(ring_path.read_text(encoding="utf-8"))
    k1_entry = next(e for e in raw_doc["keys"] if e["kid"] == "k1")
    assert k1_entry["state"] == "retired"
    assert "key_b64" not in k1_entry

    # Symlink ring path is refused fail-closed.
    link = tmp_path / "ring-link.json"
    link.symlink_to(ring_path)
    with pytest.raises(AeadKeyRingError, match="symlink"):
        load_key_ring_file(link)


def test_error_taxonomy_and_cli_exit_boundaries() -> None:
    """All AEAD envelope exceptions join SynapseError with distinct codes and CLI mappings."""
    cases = [
        (AeadEnvelopeError("base"), "aead_envelope", ValueError, CLI_OPERATIONAL_FAILURE),
        (AeadEnvelopeFormatError("fmt"), "aead_envelope_format", ValueError, CLI_USAGE_ERROR),
        (
            AeadAuthenticationError("auth"),
            "aead_authentication_failed",
            ValueError,
            CLI_OPERATIONAL_FAILURE,
        ),
        (AeadKeyRingError("ring"), "aead_key_ring", ValueError, CLI_USAGE_ERROR),
        (AeadKeyRetiredError("ret"), "aead_key_retired", ValueError, CLI_ACCESS_DENIED),
        (
            AeadKeyExhaustedError("cap"),
            "aead_key_exhausted",
            RuntimeError,
            CLI_OPERATIONAL_FAILURE,
        ),
    ]
    for exc, code, legacy_base, expected_exit in cases:
        assert isinstance(exc, SynapseError)
        assert isinstance(exc, legacy_base)
        assert error_code(exc) == code
        assert cli_exit_code_for_error(exc) == expected_exit


def test_cli_encrypt_key_envelope_end_to_end_lifecycle(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Real CLI surface drives init, seal, unseal, rotate, needs_rewrap, retire, and refusals."""
    ring_path = tmp_path / "aead.ring.json"
    counter_db = tmp_path / "aead.counter.db"

    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-init",
                "--ring",
                str(ring_path),
                "--service",
                "synapse-channel",
                "--purpose",
                "secret_broker_value",
                "--kid",
                "k1",
            ]
        )
        == 0
    )
    capsys.readouterr()

    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-seal",
                "--ring",
                str(ring_path),
                "--counter-db",
                str(counter_db),
                "--tenant-id",
                "tenant-cli",
                "--entity-id",
                "secret:cli:v1",
                "--plaintext",
                "cli-secret-body",
            ]
        )
        == 0
    )
    env_k1 = capsys.readouterr().out.strip()
    assert env_k1.startswith("v2:k1:")

    # Empty tenant_id refused on CLI with CLI_USAGE_ERROR (2).
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-seal",
                "--ring",
                str(ring_path),
                "--counter-db",
                str(counter_db),
                "--tenant-id",
                "",
                "--entity-id",
                "secret:cli:v1",
                "--plaintext",
                "nope",
            ]
        )
        == CLI_USAGE_ERROR
    )
    capsys.readouterr()

    # Unseal with matching context returns plaintext and needs_rewrap=False.
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-unseal",
                "--ring",
                str(ring_path),
                "--tenant-id",
                "tenant-cli",
                "--entity-id",
                "secret:cli:v1",
                "--envelope",
                env_k1,
                "--json",
            ]
        )
        == 0
    )
    out_v1 = json.loads(capsys.readouterr().out)
    assert out_v1 == {
        "kid": "k1",
        "needs_rewrap": False,
        "plaintext": "cli-secret-body",
    }

    # Unseal with wrong entity_id fails authentication -> CLI_OPERATIONAL_FAILURE (1).
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-unseal",
                "--ring",
                str(ring_path),
                "--tenant-id",
                "tenant-cli",
                "--entity-id",
                "secret:other:v1",
                "--envelope",
                env_k1,
            ]
        )
        == CLI_OPERATIONAL_FAILURE
    )
    capsys.readouterr()

    # Rotate to k2 -> old envelope unseals with needs_rewrap=True; new seal uses k2.
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-rotate",
                "--ring",
                str(ring_path),
                "--kid",
                "k2",
            ]
        )
        == 0
    )
    capsys.readouterr()

    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-unseal",
                "--ring",
                str(ring_path),
                "--tenant-id",
                "tenant-cli",
                "--entity-id",
                "secret:cli:v1",
                "--envelope",
                env_k1,
                "--json",
            ]
        )
        == 0
    )
    out_rewrap = json.loads(capsys.readouterr().out)
    assert out_rewrap["kid"] == "k1"
    assert out_rewrap["needs_rewrap"] is True
    assert out_rewrap["plaintext"] == "cli-secret-body"

    # Retire k1 -> unseal of k1 fails with CLI_ACCESS_DENIED (3) naming k1.
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-retire",
                "--ring",
                str(ring_path),
                "--kid",
                "k1",
            ]
        )
        == 0
    )
    capsys.readouterr()

    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-unseal",
                "--ring",
                str(ring_path),
                "--tenant-id",
                "tenant-cli",
                "--entity-id",
                "secret:cli:v1",
                "--envelope",
                env_k1,
            ]
        )
        == CLI_ACCESS_DENIED
    )
    retired_err = capsys.readouterr().out
    assert "k1" in retired_err


def test_aead_envelope_and_counter_edge_and_error_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pytestconfig: pytest.Config
) -> None:
    """Exercise every validation, serialisation, persistence, and counter error branch."""
    from typing import cast

    # Lone surrogate UTF-8 refused in context field.
    with pytest.raises(AeadEnvelopeFormatError, match="UTF-8"):
        AeadContext(service="\ud800", purpose="p", tenant_id="t", entity_id="e")

    # Invalid key state, duplicate rotation kid, unknown retire kid, entries property.
    k = bytes([0x77] * 32)
    with pytest.raises(AeadKeyRingError, match="invalid AEAD key state"):
        AeadKeyEntry(kid="k1", state=cast(Any, "unknown"), key=k)
    ring = _make_ring(service="s", purpose="p", kid="k1", key=k)
    assert len(ring.entries) == 1
    with pytest.raises(AeadKeyRingError, match="existing kid"):
        ring.rotate("k1", k)
    with pytest.raises(AeadKeyRingError, match="unknown AEAD key"):
        ring.retire("missing")
    ring_two = ring.rotate("k2", bytes([0x88] * 32))
    ring_three = ring_two.rotate("k3", bytes([0x99] * 32))
    assert len(ring_three.entries) == 3

    # AeadKeyRing.from_dict validation errors.
    for bad_doc in (
        cast(Any, "not-a-mapping"),
        {"schema": "wrong"},
        {"schema": AEAD_KEY_RING_SCHEMA, "service": 1, "purpose": "p", "keys": []},
        {
            "schema": AEAD_KEY_RING_SCHEMA,
            "service": "s",
            "purpose": "p",
            "current_kid": "other",
            "keys": [
                {
                    "kid": "k1",
                    "state": "current",
                    "key_b64": base64.urlsafe_b64encode(k).rstrip(b"=").decode("ascii"),
                }
            ],
        },
        {"schema": AEAD_KEY_RING_SCHEMA, "service": "s", "purpose": "p", "keys": ["bad"]},
        {
            "schema": AEAD_KEY_RING_SCHEMA,
            "service": "s",
            "purpose": "p",
            "keys": [{"kid": 1, "state": "current"}],
        },
        {
            "schema": AEAD_KEY_RING_SCHEMA,
            "service": "s",
            "purpose": "p",
            "keys": [{"kid": "k1", "state": "retired", "key_b64": "AAAA"}],
        },
        {
            "schema": AEAD_KEY_RING_SCHEMA,
            "service": "s",
            "purpose": "p",
            "keys": [{"kid": "k1", "state": "bogus", "key_b64": "AAAA"}],
        },
        {
            "schema": AEAD_KEY_RING_SCHEMA,
            "service": "s",
            "purpose": "p",
            "keys": [{"kid": "k1", "state": "current"}],
        },
    ):
        with pytest.raises(AeadKeyRingError):
            with invalid_arguments(
                pytestconfig, "core.aead_envelope", *(("raw",) if isinstance(bad_doc, str) else ())
            ):
                AeadKeyRing.from_dict(bad_doc)

    # HKDF / derive_purpose_key validation errors.
    with pytest.raises(AeadEnvelopeFormatError):
        hkdf_sha256(b"", length=32)
    with pytest.raises(AeadEnvelopeFormatError):
        hkdf_sha256(b"ikm", length=0)
    with pytest.raises(AeadEnvelopeFormatError):
        hkdf_sha256(b"ikm", length=True)
    with pytest.raises(AeadEnvelopeFormatError):
        hkdf_sha256(b"ikm", length=255 * 32 + 1)
    with pytest.raises(AeadKeyRingError):
        derive_purpose_key(b"short", service="s", purpose="p", kid="k1")

    # Strict base64 decoding (invalid length mod 4 == 1 and non-canonical trailing bits).
    ctx = AeadContext(service="s", purpose="p", tenant_id="t", entity_id="e")
    with pytest.raises(AeadEnvelopeFormatError):
        unseal("v2:k1:A", context=ctx, ring=ring)
    with pytest.raises(AeadEnvelopeFormatError):
        unseal("v2:k1:AB", context=ctx, ring=ring)

    # Non-bytes plaintext and non-str/bytes envelope.
    with pytest.raises(AeadEnvelopeFormatError):
        with invalid_arguments(pytestconfig, "core.aead_envelope", "plaintext"):
            seal(cast(Any, "not-bytes"), context=ctx, ring=ring)
    with pytest.raises(AeadEnvelopeFormatError):
        with invalid_arguments(pytestconfig, "core.aead_envelope", "envelope", "envelope"):
            unseal(cast(Any, 12345), context=ctx, ring=ring)

    # Ring file load errors: missing file, invalid JSON, init write cleanup on failure.
    with pytest.raises(AeadKeyRingError):
        load_key_ring_file(tmp_path / "absent.json")
    bad_json = tmp_path / "bad.json"
    bad_json.write_bytes(b"{not-json")
    bad_json.chmod(0o600)
    with pytest.raises(AeadKeyRingError, match="malformed JSON"):
        load_key_ring_file(bad_json)

    def _boom_fsync(_fd: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", _boom_fsync)
    failed_ring = tmp_path / "failed_init.json"
    with pytest.raises(OSError, match="disk full"):
        init_key_ring_file(failed_ring, service="s", purpose="p", kid="k1")
    assert not failed_ring.exists()

    # Counter validation, empty counts, shrunk hard_limit, and rollback branches.
    with pytest.raises(ValueError, match="hard_limit"):
        InMemoryAeadUsageCounter().reserve_seal("k1", hard_limit=0)
    with pytest.raises(ValueError, match="soft_limit"):
        InMemoryAeadUsageCounter().reserve_seal("k1", soft_limit=-1)
    with pytest.raises(ValueError, match="kid"):
        InMemoryAeadUsageCounter().reserve_seal("")
    with pytest.raises(ValueError, match="non-negative"):
        InMemoryAeadUsageCounter(initial_counts={"k1": -1})
    empty_mem = InMemoryAeadUsageCounter(initial_counts={})
    assert empty_mem.current_count("absent") == 0

    with pytest.raises(ValueError, match="batch_size"):
        SqliteAeadUsageCounter(tmp_path / "b.db", batch_size=0)
    with pytest.raises(ValueError, match="busy_timeout_ms"):
        SqliteAeadUsageCounter(tmp_path / "b.db", busy_timeout_ms=-1)
    db = tmp_path / "edge.db"
    with SqliteAeadUsageCounter(db, batch_size=5) as counter:
        assert counter.current_count("absent") == 0
        with pytest.raises(ValueError, match="non-negative"):
            counter.set_count_for_migration("k1", -5)
        # Reserve lease (1..5), then lower hard_limit to 1 so cached lease is discarded.
        first = counter.reserve_seal("k1", hard_limit=10, soft_limit=10)
        assert first.count == 1
        with pytest.raises(AeadKeyExhaustedError):
            counter.reserve_seal("k1", hard_limit=1, soft_limit=1)
        # Drop table to trigger rollback paths cleanly.
        counter._conn.execute("DROP TABLE aead_key_usage")
        with pytest.raises(sqlite3.OperationalError):
            counter.set_count_for_migration("k1", 2)
        with pytest.raises(sqlite3.OperationalError):
            counter.reserve_seal("k1", hard_limit=10, soft_limit=10)


def test_cli_encrypt_key_envelope_file_io_and_error_paths(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exercise file --in/--out, plain output, binary refusal, and all CLI error codes."""
    ring_path = tmp_path / "cli_ring.json"
    counter_db = tmp_path / "cli_counter.db"
    missing_ring = tmp_path / "does_not_exist.json"

    # Init error paths: invalid kid (usage error), then valid init, then duplicate (operational),
    # then unwritable parent (OSError -> operational).
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-init",
                "--ring",
                str(ring_path),
                "--service",
                "svc",
                "--purpose",
                "purp",
                "--kid",
                "bad:kid",
            ]
        )
        == CLI_USAGE_ERROR
    )
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-init",
                "--ring",
                str(ring_path),
                "--service",
                "svc",
                "--purpose",
                "purp",
                "--kid",
                "k1",
            ]
        )
        == 0
    )
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-init",
                "--ring",
                str(ring_path),
                "--service",
                "svc",
                "--purpose",
                "purp",
                "--kid",
                "k1",
            ]
        )
        == CLI_OPERATIONAL_FAILURE
    )
    file_as_dir = tmp_path / "blocker"
    file_as_dir.write_text("x", encoding="utf-8")
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-init",
                "--ring",
                str(file_as_dir / "ring.json"),
                "--service",
                "svc",
                "--purpose",
                "purp",
                "--kid",
                "k1",
            ]
        )
        == CLI_OPERATIONAL_FAILURE
    )

    # Rotate & retire SynapseError and OSError paths.
    assert (
        cli.main(["encrypt-key", "envelope-rotate", "--ring", str(ring_path), "--kid", "k1"])
        == CLI_USAGE_ERROR
    )
    assert (
        cli.main(["encrypt-key", "envelope-rotate", "--ring", str(missing_ring), "--kid", "k2"])
        == CLI_USAGE_ERROR
    )
    assert (
        cli.main(["encrypt-key", "envelope-retire", "--ring", str(ring_path), "--kid", "k1"])
        == CLI_USAGE_ERROR
    )

    # Seal/unseal via --in and --out, plain stdout, binary plaintext refusal, and hard-limit cap.
    bin_in = tmp_path / "secret.bin"
    bin_in.write_bytes(b"\xff\xfe\x00binary")
    env_file = tmp_path / "secret.env"
    bin_out = tmp_path / "restored.bin"
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-seal",
                "--ring",
                str(ring_path),
                "--counter-db",
                str(counter_db),
                "--tenant-id",
                "t1",
                "--entity-id",
                "e1",
                "--in",
                str(bin_in),
                "--out",
                str(env_file),
                "--hard-limit",
                "2",
                "--soft-limit",
                "1",
            ]
        )
        == 0
    )
    # Unsealing binary without --out fails with CLI_USAGE_ERROR; with --out restores exact bytes.
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-unseal",
                "--ring",
                str(ring_path),
                "--tenant-id",
                "t1",
                "--entity-id",
                "e1",
                "--in",
                str(env_file),
            ]
        )
        == CLI_USAGE_ERROR
    )
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-unseal",
                "--ring",
                str(ring_path),
                "--tenant-id",
                "t1",
                "--entity-id",
                "e1",
                "--in",
                str(env_file),
                "--out",
                str(bin_out),
            ]
        )
        == 0
    )
    assert bin_out.read_bytes() == b"\xff\xfe\x00binary"

    # Seal #2 succeeds (hits hard_limit=2); plain unseal prints text; Seal #3 fails exhausted.
    capsys.readouterr()
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-seal",
                "--ring",
                str(ring_path),
                "--counter-db",
                str(counter_db),
                "--tenant-id",
                "t1",
                "--entity-id",
                "e2",
                "--plaintext",
                "plain-out-check",
                "--hard-limit",
                "2",
            ]
        )
        == 0
    )
    env_plain = capsys.readouterr().out.strip()
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-unseal",
                "--ring",
                str(ring_path),
                "--tenant-id",
                "t1",
                "--entity-id",
                "e2",
                "--envelope",
                env_plain,
            ]
        )
        == 0
    )
    assert capsys.readouterr().out.strip() == "plain-out-check"
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-seal",
                "--ring",
                str(ring_path),
                "--counter-db",
                str(counter_db),
                "--tenant-id",
                "t1",
                "--entity-id",
                "e3",
                "--plaintext",
                "over-cap",
                "--hard-limit",
                "2",
            ]
        )
        == CLI_OPERATIONAL_FAILURE
    )
    # Missing --in file -> OSError -> CLI_OPERATIONAL_FAILURE.
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-seal",
                "--ring",
                str(ring_path),
                "--counter-db",
                str(counter_db),
                "--tenant-id",
                "t1",
                "--entity-id",
                "e4",
                "--in",
                str(tmp_path / "no-such-input"),
            ]
        )
        == CLI_OPERATIONAL_FAILURE
    )
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-unseal",
                "--ring",
                str(ring_path),
                "--tenant-id",
                "t1",
                "--entity-id",
                "e4",
                "--in",
                str(tmp_path / "no-such-env"),
            ]
        )
        == CLI_OPERATIONAL_FAILURE
    )
    bad_ascii_env = tmp_path / "non_ascii.env"
    bad_ascii_env.write_bytes(b"\xff\xfe")
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-unseal",
                "--ring",
                str(ring_path),
                "--tenant-id",
                "t1",
                "--entity-id",
                "e4",
                "--in",
                str(bad_ascii_env),
            ]
        )
        == CLI_USAGE_ERROR
    )
    capsys.readouterr()


def test_cli_encrypt_key_envelope_oserror_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Ring init, rotate, and retire map OS I/O failures to CLI_OPERATIONAL_FAILURE."""
    from synapse_channel import cli_encrypt_key_envelope as env_cli

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("simulated io failure")

    monkeypatch.setattr(env_cli, "init_key_ring_file", _boom)
    monkeypatch.setattr(env_cli, "rotate_key_ring_file", _boom)
    monkeypatch.setattr(env_cli, "retire_key_in_ring_file", _boom)
    ring_path = str(tmp_path / "r.json")
    assert (
        cli.main(
            [
                "encrypt-key",
                "envelope-init",
                "--ring",
                ring_path,
                "--service",
                "s",
                "--purpose",
                "p",
                "--kid",
                "k1",
            ]
        )
        == CLI_OPERATIONAL_FAILURE
    )
    assert (
        cli.main(["encrypt-key", "envelope-rotate", "--ring", ring_path, "--kid", "k2"])
        == CLI_OPERATIONAL_FAILURE
    )
    assert (
        cli.main(["encrypt-key", "envelope-retire", "--ring", ring_path, "--kid", "k1"])
        == CLI_OPERATIONAL_FAILURE
    )
    capsys.readouterr()


def test_init_sqlite_schema_retries_transient_locks_and_propagates_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_init_sqlite_schema retries transient lock errors and re-raises fatal/exhausted ones."""
    from synapse_channel.core import aead_envelope_counter as counter_mod

    sleeps: list[float] = []
    monkeypatch.setattr(time, "sleep", sleeps.append)

    class _FlakyConn(sqlite3.Connection):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.failures: list[sqlite3.OperationalError] = []

        def execute(self, sql: str, parameters: Any = ()) -> sqlite3.Cursor:
            if self.failures:
                raise self.failures.pop(0)
            return super().execute(sql, parameters)

    # 1. Transient lock errors succeed after retrying.
    conn_ok = sqlite3.connect(":memory:", factory=_FlakyConn)
    try:
        conn_ok.failures = [
            sqlite3.OperationalError("database is locked"),
            sqlite3.OperationalError("database table is locked"),
        ]
        counter_mod._init_sqlite_schema(conn_ok, retries=5)
        assert len(sleeps) == 2
        row = conn_ok.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='aead_key_usage'"
        ).fetchone()
        assert row == ("aead_key_usage",)
    finally:
        conn_ok.close()

    # 2. Non-lock OperationalError propagates immediately without sleeping.
    sleeps.clear()
    conn_io = sqlite3.connect(":memory:", factory=_FlakyConn)
    try:
        conn_io.failures = [sqlite3.OperationalError("disk I/O error")]
        with pytest.raises(sqlite3.OperationalError, match="disk I/O error"):
            counter_mod._init_sqlite_schema(conn_io, retries=5)
        assert sleeps == []
    finally:
        conn_io.close()

    # 3. Exhausted retries on persistent lock re-raises.
    sleeps.clear()
    conn_exhausted = sqlite3.connect(":memory:", factory=_FlakyConn)
    try:
        conn_exhausted.failures = [
            sqlite3.OperationalError("database is locked"),
            sqlite3.OperationalError("database is locked"),
        ]
        with pytest.raises(sqlite3.OperationalError, match="database is locked"):
            counter_mod._init_sqlite_schema(conn_exhausted, retries=2)
        assert len(sleeps) == 1
    finally:
        conn_exhausted.close()


def test_hub_cell_service_normative_carrier_and_no_parse_verification() -> None:
    """Normative hub cell service carrier derives forward and never trusts parsed service."""
    from synapse_channel.core.aead_envelope import (
        HUB_CELL_SERVICE_PREFIX,
        hub_cell_service,
        verify_hub_cell_service,
    )

    assert HUB_CELL_SERVICE_PREFIX == "synapse-hub:"
    assert hub_cell_service("cell-ch-01") == "synapse-hub:cell-ch-01"
    verify_hub_cell_service("synapse-hub:cell-ch-01", expected_cell_id="cell-ch-01")

    # Malformed cell_id values (empty, colon, whitespace, NUL, non-ASCII, overlong) refuse.
    for bad_cell in ("", "   ", "cell:extra", "cell space", "cell\x00x", "c\u00e9ll", "a" * 65):
        with pytest.raises(AeadEnvelopeFormatError, match="hub cell identifier"):
            hub_cell_service(bad_cell)

    # Cross-cell substitution MUST fail closed even when service has a valid prefix.
    with pytest.raises(AeadAuthenticationError, match="does not match expected hub cell"):
        verify_hub_cell_service("synapse-hub:cell-other-99", expected_cell_id="cell-ch-01")

    with pytest.raises(AeadAuthenticationError, match="does not match expected hub cell"):
        verify_hub_cell_service("synapse-channel", expected_cell_id="cell-ch-01")

    # Frozen golden vector exercises hub-cell-service-carrier end to end.
    fixture_path = Path(__file__).resolve().parent / "fixtures" / "aead_envelope_v2_vectors.json"
    vectors = json.loads(fixture_path.read_text(encoding="utf-8"))
    carrier_vec = next(v for v in vectors["positive"] if v["id"] == "hub-cell-service-carrier")
    expected_cell = carrier_vec["context"]["tenant_id"]
    assert carrier_vec["context"]["service"] == hub_cell_service(expected_cell)
    verify_hub_cell_service(carrier_vec["context"]["service"], expected_cell_id=expected_cell)
    ring = AeadKeyRing(
        service=hub_cell_service(expected_cell),
        purpose=carrier_vec["context"]["purpose"],
        entries=(
            AeadKeyEntry(
                kid=carrier_vec["kid"],
                state="current",
                key=bytes.fromhex(carrier_vec["material_hex"]),
            ),
        ),
    )
    opened = unseal(
        carrier_vec["envelope"],
        ring=ring,
        context=AeadContext(**carrier_vec["context"]),
    )
    assert opened.plaintext == bytes.fromhex(carrier_vec["expected_plaintext_hex"])
    # Opening under another cell's computed service fails authentication.
    wrong_cell_ctx = AeadContext(
        service=hub_cell_service("cell-eu-02"),
        purpose=carrier_vec["context"]["purpose"],
        tenant_id=carrier_vec["context"]["tenant_id"],
        entity_id=carrier_vec["context"]["entity_id"],
    )
    wrong_ring = AeadKeyRing(
        service=hub_cell_service("cell-eu-02"),
        purpose=carrier_vec["context"]["purpose"],
        entries=ring.entries,
    )
    with pytest.raises(AeadAuthenticationError):
        unseal(carrier_vec["envelope"], ring=wrong_ring, context=wrong_cell_ctx)
