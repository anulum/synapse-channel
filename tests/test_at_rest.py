# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the at-rest encryption envelope

from __future__ import annotations

import builtins
import json
import logging
import os
import sys
from pathlib import Path

import pytest
from cryptography.exceptions import InvalidTag

from synapse_channel.core import at_rest, at_rest_format, at_rest_keys
from synapse_channel.core.at_rest import (
    AtRestCipher,
    AtRestSurface,
    backup_profile,
    decrypt_file,
    encrypt_file,
    full_profile_surfaces,
    inspect_profile,
    is_envelope,
    migrate_profile,
    rekey_profile,
    require_encrypted_profile,
    restore_profile_backup,
)
from synapse_channel.core.at_rest_bundle import bundle_entry, write_bundle_manifest
from synapse_channel.core.at_rest_counter import (
    InMemoryMessageCounter,
    PersistentMessageCounter,
)
from synapse_channel.core.at_rest_format import (
    ENVELOPE_MAGIC,
    GCM_MESSAGE_LIMIT,
    GCM_REKEY_WARNING_THRESHOLD,
    KEY_BYTES,
    PASSPHRASE_SCRYPT_BACKEND,
    WRAPPED_KEY_SCHEMA,
)
from synapse_channel.core.at_rest_keys import (
    AtRestKeyExhausted,
    PassphraseKeyEncryptionKey,
    check_key_file,
    derive_key,
    generate_key_file,
    generate_key_file_from_passphrase,
    generate_wrapped_key_file,
    rewrap_wrapped_key_file,
    unwrap_data_key,
    wrap_data_key,
)


def _cipher() -> AtRestCipher:
    return AtRestCipher(b"k" * KEY_BYTES)


def test_round_trip_recovers_plaintext() -> None:
    cipher = _cipher()
    blob = cipher.encrypt(b"event-log line")
    assert is_envelope(blob)
    assert blob.startswith(ENVELOPE_MAGIC)
    assert cipher.decrypt(blob) == b"event-log line"


def test_each_encryption_uses_a_fresh_nonce() -> None:
    cipher = _cipher()
    assert cipher.encrypt(b"same") != cipher.encrypt(b"same")


def test_encrypted_count_tracks_sealed_messages() -> None:
    cipher = _cipher()
    assert cipher.encrypted_count == 0
    cipher.encrypt(b"one")
    cipher.encrypt(b"two")
    assert cipher.encrypted_count == 2


def test_encrypt_warns_once_near_the_message_limit(caplog: pytest.LogCaptureFixture) -> None:
    # 2**32 messages are untestable by real encryption, so seed the counter at the
    # warning threshold and confirm the one-time warning fires exactly once.
    cipher = AtRestCipher(
        b"k" * KEY_BYTES, counter=InMemoryMessageCounter(GCM_REKEY_WARNING_THRESHOLD)
    )
    with caplog.at_level(logging.WARNING, logger="synapse.at_rest"):
        cipher.encrypt(b"first past the threshold")
        cipher.encrypt(b"second past the threshold")
    rekey_warnings = [r for r in caplog.records if "rotate the key soon" in r.getMessage()]
    assert len(rekey_warnings) == 1
    assert cipher.encrypted_count == GCM_REKEY_WARNING_THRESHOLD + 2


def test_encrypt_refuses_past_the_message_limit() -> None:
    cipher = AtRestCipher(b"k" * KEY_BYTES, counter=InMemoryMessageCounter(GCM_MESSAGE_LIMIT))
    with pytest.raises(AtRestKeyExhausted, match="rotate the key"):
        cipher.encrypt(b"one too many")
    # The cap is enforced before a nonce is drawn, so nothing was sealed.
    assert cipher.encrypted_count == GCM_MESSAGE_LIMIT


def test_a_persistent_counter_makes_the_gcm_count_cumulative_across_rebuilds(
    tmp_path: Path,
) -> None:
    # With the default in-memory counter the count resets on rebuild; a persistent counter
    # carries a key's lifetime total, so a long-lived store enforces the AES-GCM limit across
    # restarts rather than starting each process from zero.
    path = tmp_path / "gcm-count"
    counter = PersistentMessageCounter(path, batch_size=1024)
    cipher = AtRestCipher(b"k" * KEY_BYTES, counter=counter)
    for message in (b"one", b"two", b"three"):
        cipher.encrypt(message)
    counter.close()

    resumed = AtRestCipher(b"k" * KEY_BYTES, counter=PersistentMessageCounter(path))
    assert resumed.encrypted_count == 3  # the lifetime count survived the rebuild
    resumed.encrypt(b"four")
    assert resumed.encrypted_count == 4


def test_wrong_key_fails_authentication() -> None:
    blob = _cipher().encrypt(b"secret")
    other = AtRestCipher(b"x" * KEY_BYTES)
    with pytest.raises(InvalidTag):
        other.decrypt(blob)


def test_tampered_ciphertext_fails_authentication() -> None:
    cipher = _cipher()
    blob = bytearray(cipher.encrypt(b"secret"))
    blob[-1] ^= 0x01
    with pytest.raises(InvalidTag):
        cipher.decrypt(bytes(blob))


def test_non_envelope_and_truncated_blobs_are_rejected() -> None:
    cipher = _cipher()
    with pytest.raises(ValueError, match="not a Synapse at-rest envelope"):
        cipher.decrypt(b"plain text not an envelope at all")
    with pytest.raises(ValueError, match="not a Synapse at-rest envelope"):
        cipher.decrypt(ENVELOPE_MAGIC + b"short")


def test_key_must_be_full_length() -> None:
    with pytest.raises(ValueError, match="must be 32 bytes"):
        AtRestCipher(b"too short")


def test_passphrase_derivation_is_deterministic_and_salt_sensitive() -> None:
    salt = b"s" * 16
    key_a = derive_key("hunter2", salt, n=2**10, r=8, p=1)
    key_b = derive_key("hunter2", salt, n=2**10, r=8, p=1)
    key_c = derive_key("hunter2", b"t" * 16, n=2**10, r=8, p=1)
    assert key_a == key_b
    assert key_a != key_c
    assert len(key_a) == KEY_BYTES


def test_passphrase_cipher_round_trips() -> None:
    salt = b"s" * 16
    cipher = AtRestCipher.from_passphrase("pw", salt, n=2**10)
    twin = AtRestCipher.from_passphrase("pw", salt, n=2**10)
    assert twin.decrypt(cipher.encrypt(b"hi")) == b"hi"


def test_passphrase_derivation_works_with_secure_default_parameters() -> None:
    # The default scrypt profile (n=2**15) must not blow OpenSSL's maxmem; this
    # exercises the default path that the n=2**10 overrides above skip.
    salt = b"s" * 16
    cipher = AtRestCipher.from_passphrase("pw", salt)
    assert cipher.decrypt(cipher.encrypt(b"default-profile")) == b"default-profile"


def test_generate_key_file_writes_owner_only_and_refuses_overwrite(tmp_path: Path) -> None:
    from synapse_channel.core.secure_path import assert_owner_only_file_path

    key_path = tmp_path / "store.key"
    generate_key_file(key_path)
    assert key_path.stat().st_size == KEY_BYTES
    assert_owner_only_file_path(key_path, purpose="at-rest key")
    with pytest.raises(FileExistsError):
        generate_key_file(key_path)


def test_generate_key_file_from_passphrase_derives_owner_only_and_usable(tmp_path: Path) -> None:
    from synapse_channel.core.secure_path import assert_owner_only_file_path

    key_path = tmp_path / "pp.key"
    generate_key_file_from_passphrase(key_path, "correct horse battery staple", n=2**14)
    assert key_path.stat().st_size == KEY_BYTES
    assert_owner_only_file_path(key_path, purpose="at-rest key")
    # The derived file is a real key: a cipher round-trips a payload through it.
    cipher = AtRestCipher.from_key_file(key_path)
    assert cipher.decrypt(cipher.encrypt(b"secret")) == b"secret"
    # A fresh random salt per derivation means the same passphrase yields a
    # different key each time, so it is not a deterministic (reproducible) key.
    other = tmp_path / "pp2.key"
    generate_key_file_from_passphrase(other, "correct horse battery staple", n=2**14)
    assert key_path.read_bytes() != other.read_bytes()
    with pytest.raises(FileExistsError):
        generate_key_file_from_passphrase(key_path, "x")


def test_generate_key_file_from_passphrase_rejects_empty_passphrase(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="passphrase must not be empty"):
        generate_key_file_from_passphrase(tmp_path / "k", "")


def test_wrap_and_unwrap_data_key_round_trips() -> None:
    kek = b"K" * KEY_BYTES
    dek = b"D" * KEY_BYTES
    wrapped = wrap_data_key(dek, kek)
    assert wrapped != dek
    assert unwrap_data_key(wrapped, kek) == dek


def test_unwrap_with_wrong_kek_raises() -> None:
    wrapped = wrap_data_key(b"D" * KEY_BYTES, b"K" * KEY_BYTES)
    with pytest.raises(ValueError, match="wrong key-encryption key or corrupt"):
        unwrap_data_key(wrapped, b"X" * KEY_BYTES)


def test_wrap_and_unwrap_reject_invalid_key_lengths() -> None:
    with pytest.raises(ValueError, match="data key must be 32 bytes"):
        wrap_data_key(b"short", b"K" * KEY_BYTES)
    with pytest.raises(ValueError, match="16, 24, or 32"):
        wrap_data_key(b"D" * KEY_BYTES, b"K" * 20)
    with pytest.raises(ValueError, match="16, 24, or 32"):
        unwrap_data_key(b"whatever", b"K" * 20)


def test_generate_wrapped_key_file_round_trips_and_is_owner_only(tmp_path: Path) -> None:
    from synapse_channel.core.secure_path import assert_owner_only_file_path

    key_path = tmp_path / "wrapped.key"
    generate_wrapped_key_file(key_path, "correct horse", n=2**10)
    assert_owner_only_file_path(key_path, purpose="wrapped at-rest key")
    assert WRAPPED_KEY_SCHEMA in key_path.read_text(encoding="utf-8")
    cipher = AtRestCipher.from_wrapped_key_file(key_path, "correct horse")
    assert cipher.decrypt(cipher.encrypt(b"secret")) == b"secret"


def test_generate_wrapped_key_file_refuses_overwrite_and_empty_passphrase(tmp_path: Path) -> None:
    key_path = tmp_path / "wrapped.key"
    generate_wrapped_key_file(key_path, "pw", n=2**10)
    with pytest.raises(FileExistsError):
        generate_wrapped_key_file(key_path, "pw", n=2**10)
    with pytest.raises(ValueError, match="passphrase must not be empty"):
        generate_wrapped_key_file(tmp_path / "other.key", "", n=2**10)


def test_from_wrapped_key_file_wrong_passphrase_raises(tmp_path: Path) -> None:
    key_path = tmp_path / "wrapped.key"
    generate_wrapped_key_file(key_path, "right", n=2**10)
    with pytest.raises(ValueError, match="wrong key-encryption key or corrupt"):
        AtRestCipher.from_wrapped_key_file(key_path, "wrong")


def test_rewrap_rotates_passphrase_without_changing_the_data_key(tmp_path: Path) -> None:
    key_path = tmp_path / "wrapped.key"
    generate_wrapped_key_file(key_path, "old-pass", n=2**10)
    # Seal data under the original key.
    blob = AtRestCipher.from_wrapped_key_file(key_path, "old-pass").encrypt(b"durable event")
    # Rotate the passphrase; the data key underneath is unchanged.
    rewrap_wrapped_key_file(key_path, "old-pass", "new-pass", n=2**10)
    with pytest.raises(ValueError):
        AtRestCipher.from_wrapped_key_file(key_path, "old-pass")
    # Same data key ⇒ ciphertext sealed before the rotation still decrypts.
    rotated = AtRestCipher.from_wrapped_key_file(key_path, "new-pass")
    assert rotated.decrypt(blob) == b"durable event"


def test_rewrap_rejects_empty_new_passphrase(tmp_path: Path) -> None:
    key_path = tmp_path / "wrapped.key"
    generate_wrapped_key_file(key_path, "old", n=2**10)
    with pytest.raises(ValueError, match="passphrase must not be empty"):
        rewrap_wrapped_key_file(key_path, "old", "", n=2**10)


def test_passphrase_key_encryption_key_wraps_and_unwraps() -> None:
    kek = PassphraseKeyEncryptionKey(b"K" * KEY_BYTES)
    dek = b"D" * KEY_BYTES
    assert kek.unwrap(kek.wrap(dek)) == dek


def test_load_wrapped_key_rejects_non_wrapped_and_malformed_files(tmp_path: Path) -> None:
    not_wrapped = tmp_path / "plain.json"
    not_wrapped.write_text(json.dumps({"schema": "something-else"}), encoding="utf-8")
    with pytest.raises(ValueError, match="not a Synapse wrapped at-rest key file"):
        AtRestCipher.from_wrapped_key_file(not_wrapped, "pw")

    no_backend = tmp_path / "no_backend.json"
    no_backend.write_text(
        json.dumps({"schema": WRAPPED_KEY_SCHEMA, "kdf": "pbkdf2"}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="malformed wrapped at-rest key file"):
        AtRestCipher.from_wrapped_key_file(no_backend, "pw")

    no_wrapped_key = tmp_path / "no_wrapped_key.json"
    no_wrapped_key.write_text(
        json.dumps(
            {"schema": WRAPPED_KEY_SCHEMA, "backend": PASSPHRASE_SCRYPT_BACKEND, "params": {}}
        ),
        encoding="utf-8",
    )  # valid backend/params, but the wrapped_key field is absent
    with pytest.raises(ValueError, match="malformed wrapped at-rest key file"):
        AtRestCipher.from_wrapped_key_file(no_wrapped_key, "pw")

    wrong_backend = tmp_path / "pkcs11.json"
    wrong_backend.write_text(
        json.dumps(
            {
                "schema": WRAPPED_KEY_SCHEMA,
                "backend": "pkcs11",
                "params": {"token_label": "t"},
                "wrapped_key": "AAAA",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="uses the 'pkcs11' backend, not a passphrase"):
        AtRestCipher.from_wrapped_key_file(wrong_backend, "pw")

    malformed = tmp_path / "malformed.json"
    malformed.write_text(
        json.dumps(
            {
                "schema": WRAPPED_KEY_SCHEMA,
                "backend": PASSPHRASE_SCRYPT_BACKEND,
                "params": {"n": 1024, "r": 8, "p": 1},  # no salt
                "wrapped_key": "AAAA",
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="malformed wrapped at-rest key file"):
        AtRestCipher.from_wrapped_key_file(malformed, "pw")


def test_check_key_file_accepts_a_good_key_and_rejects_problems(tmp_path: Path) -> None:
    from synapse_channel.core.secure_path import apply_owner_only_file

    good = tmp_path / "ok.key"
    generate_key_file(good)
    assert check_key_file(good) == (True, "ok")

    assert check_key_file(tmp_path / "missing.key")[0] is False

    directory = tmp_path / "dir.key"
    directory.mkdir()
    assert "not a regular file" in check_key_file(directory)[1]

    short = tmp_path / "short.key"
    short.write_bytes(b"k" * 8)
    apply_owner_only_file(short)
    assert "exactly 32 bytes" in check_key_file(short)[1]


@pytest.mark.skipif(
    __import__("os").name != "posix",
    reason="POSIX mode bits are not the owner-only floor on Windows",
)
def test_check_key_file_rejects_posix_group_readable(tmp_path: Path) -> None:
    loose = tmp_path / "loose.key"
    loose.write_bytes(b"k" * KEY_BYTES)
    loose.chmod(0o644)
    assert "owner-only" in check_key_file(loose)[1]


def test_from_key_file_round_trips_and_rejects_bad_permissions(tmp_path: Path) -> None:
    key_path = tmp_path / "store.key"
    generate_key_file(key_path)
    cipher = AtRestCipher.from_key_file(key_path)
    assert cipher.decrypt(cipher.encrypt(b"x")) == b"x"

    if __import__("os").name != "posix":
        pytest.skip("POSIX mode bits are not the owner-only floor on Windows")
    loose = tmp_path / "loose.key"
    loose.write_bytes(b"k" * KEY_BYTES)
    loose.chmod(0o666)
    with pytest.raises(ValueError, match="owner-only"):
        AtRestCipher.from_key_file(loose)


def test_encrypt_file_is_atomic_and_round_trips(tmp_path: Path) -> None:
    cipher = _cipher()
    target = tmp_path / "nested" / "relay.enc"
    encrypt_file(target, b"durable", cipher)
    assert target.exists()
    assert not (tmp_path / "nested" / "relay.enc.tmp").exists()
    assert is_envelope(target.read_bytes())
    assert decrypt_file(target, cipher) == b"durable"


def test_check_key_file_rejects_a_symlink(tmp_path: Path) -> None:
    real = tmp_path / "real.key"
    generate_key_file(real)
    link = tmp_path / "link.key"
    link.symlink_to(real)
    ok, reason = check_key_file(link)
    assert ok is False
    assert "not a regular file" in reason


def test_from_key_file_reports_a_missing_key(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="does not exist"):
        AtRestCipher.from_key_file(tmp_path / "absent.key")


def test_from_key_file_refuses_a_symlink(tmp_path: Path) -> None:
    real = tmp_path / "real.key"
    generate_key_file(real)
    link = tmp_path / "link.key"
    link.symlink_to(real)
    with pytest.raises(ValueError, match="must not be a symlink"):
        AtRestCipher.from_key_file(link)


def test_encrypt_file_leaves_no_temp_when_encryption_fails(tmp_path: Path) -> None:
    class _Boom:
        def encrypt(self, plaintext: bytes) -> bytes:
            raise RuntimeError("no cryptography")

    target = tmp_path / "out.enc"
    with pytest.raises(RuntimeError):
        at_rest.encrypt_file(target, b"x", _Boom())  # type: ignore[arg-type] # double is not a key
    assert not target.exists()
    assert list(tmp_path.glob("*.tmp")) == []


@pytest.mark.skipif(not hasattr(os, "geteuid"), reason="os.geteuid is unavailable on this platform")
def test_check_key_file_rejects_a_foreign_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_path = tmp_path / "store.key"
    generate_key_file(key_path)
    real_euid = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: real_euid + 1)
    ok, reason = check_key_file(key_path)
    assert ok is False
    assert "owned by the current user" in reason


def test_full_profile_surfaces_include_sqlite_sidecars_and_file_roles(tmp_path: Path) -> None:
    db = tmp_path / "hub.db"
    relay = tmp_path / "feed.ndjson"
    a2a = tmp_path / "a2a-state.json"
    cursor = tmp_path / "feed.cursor"
    archive = tmp_path / "archive.html"

    surfaces = full_profile_surfaces(
        sqlite_event_stores=[db],
        relay_logs=[relay],
        a2a_state_files=[a2a],
        cursor_files=[cursor],
        archive_outputs=[archive],
    )

    assert [(surface.role, surface.path) for surface in surfaces] == [
        ("sqlite-event-store", db),
        ("sqlite-wal", Path(f"{db}-wal")),
        ("sqlite-shm", Path(f"{db}-shm")),
        ("sqlite-checkpoint-store", Path(f"{db}.checkpoint.db")),
        ("sqlite-checkpoint-wal", Path(f"{db}.checkpoint.db-wal")),
        ("sqlite-checkpoint-shm", Path(f"{db}.checkpoint.db-shm")),
        ("sqlite-message-auth-store", Path(f"{db}.message-auth.db")),
        ("sqlite-message-auth-wal", Path(f"{db}.message-auth.db-wal")),
        ("sqlite-message-auth-shm", Path(f"{db}.message-auth.db-shm")),
        ("row-mac-key", Path(f"{db}.rowmac.key")),
        ("relay-log", relay),
        ("a2a-state-file", a2a),
        ("cursor-file", cursor),
        ("archive-output", archive),
    ]


def test_migrate_profile_encrypts_all_existing_surfaces_and_backs_up_plaintext(
    tmp_path: Path,
) -> None:
    cipher = _cipher()
    db = tmp_path / "hub.db"
    wal = Path(f"{db}-wal")
    shm = Path(f"{db}-shm")
    relay = tmp_path / "feed.ndjson"
    a2a = tmp_path / "a2a-state.json"
    cursor = tmp_path / "feed.cursor"
    archive = tmp_path / "archive.html"
    for path, payload in {
        db: b"sqlite-main",
        wal: b"wal-sidecar",
        shm: b"shm-sidecar",
        relay: b'{"ty":"chat"}\n',
        a2a: b'{"tasks":{},"pushConfigs":{}}',
        cursor: b"42",
        archive: b"<!doctype html><html></html>",
    }.items():
        path.write_bytes(payload)
        path.chmod(0o600)

    surfaces = full_profile_surfaces(
        sqlite_event_stores=[db],
        relay_logs=[relay],
        a2a_state_files=[a2a],
        cursor_files=[cursor],
        archive_outputs=[archive],
    )
    with pytest.raises(ValueError, match="plaintext"):
        require_encrypted_profile(surfaces, cipher)

    backup_dir = tmp_path / "backup"
    result = migrate_profile(surfaces, cipher, backup_dir=backup_dir)

    assert result.changed == 7
    assert result.skipped == 7
    encrypted_paths = [db, wal, shm, relay, a2a, cursor, archive]
    assert all(is_envelope(path.read_bytes()) for path in encrypted_paths)
    assert decrypt_file(relay, cipher) == b'{"ty":"chat"}\n'
    assert (backup_dir / "0001-hub.db.plain").read_bytes() == b"sqlite-main"
    assert (backup_dir / "0002-hub.db-wal.plain").read_bytes() == b"wal-sidecar"
    assert require_encrypted_profile(surfaces, cipher).encrypted == 7


def test_rekey_profile_moves_encrypted_surfaces_to_a_new_key(tmp_path: Path) -> None:
    old = AtRestCipher(b"o" * KEY_BYTES)
    new = AtRestCipher(b"n" * KEY_BYTES)
    db = tmp_path / "hub.db"
    relay = tmp_path / "feed.ndjson"
    db.write_bytes(old.encrypt(b"main"))
    relay.write_bytes(old.encrypt(b"relay"))
    surfaces = full_profile_surfaces(sqlite_event_stores=[db], relay_logs=[relay])

    result = rekey_profile(surfaces, old, new, backup_dir=tmp_path / "rekey-backup")

    assert result.changed == 2
    assert decrypt_file(db, new) == b"main"
    assert decrypt_file(relay, new) == b"relay"
    with pytest.raises(InvalidTag):
        decrypt_file(db, old)
    assert (tmp_path / "rekey-backup" / "0001-hub.db.encrypted").exists()


def test_backup_and_restore_profile_preserve_encrypted_surfaces(tmp_path: Path) -> None:
    cipher = _cipher()
    db = tmp_path / "hub.db"
    relay = tmp_path / "feed.ndjson"
    db.write_bytes(cipher.encrypt(b"main"))
    relay.write_bytes(cipher.encrypt(b"relay"))
    surfaces = full_profile_surfaces(sqlite_event_stores=[db], relay_logs=[relay])

    manifest = backup_profile(surfaces, tmp_path / "bundle", cipher)
    db.unlink()
    relay.unlink()

    restored = restore_profile_backup(manifest, cipher, surfaces=surfaces)

    assert restored.changed == 2
    assert decrypt_file(db, cipher) == b"main"
    assert decrypt_file(relay, cipher) == b"relay"


def test_require_encrypted_profile_fails_closed_for_wrong_key_or_plain_sidecar(
    tmp_path: Path,
) -> None:
    cipher = _cipher()
    wrong = AtRestCipher(b"w" * KEY_BYTES)
    db = tmp_path / "hub.db"
    Path(f"{db}-wal").write_bytes(b"plain-wal")
    db.write_bytes(cipher.encrypt(b"main"))
    surfaces = full_profile_surfaces(sqlite_event_stores=[db])

    with pytest.raises(ValueError, match="sqlite-wal"):
        require_encrypted_profile(surfaces, cipher)
    Path(f"{db}-wal").write_bytes(cipher.encrypt(b"wal"))
    with pytest.raises(ValueError, match="cannot decrypt"):
        require_encrypted_profile(surfaces, wrong)


def test_inspect_profile_reports_missing_plain_encrypted_and_read_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cipher = _cipher()
    encrypted = tmp_path / "encrypted.bin"
    plain = tmp_path / "plain.bin"
    unreadable = tmp_path / "unreadable.bin"
    encrypted.write_bytes(cipher.encrypt(b"secret"))
    plain.write_bytes(b"plain")
    unreadable.write_bytes(b"x")
    real_read_bytes = Path.read_bytes

    def guarded_read_bytes(path: Path) -> bytes:
        if path == unreadable:
            raise OSError("permission denied")
        return real_read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", guarded_read_bytes)
    surfaces = (
        AtRestSurface("encrypted", encrypted),
        AtRestSurface("plain", plain),
        AtRestSurface("missing", tmp_path / "missing.bin"),
        AtRestSurface("unreadable", unreadable),
    )

    report = inspect_profile(surfaces)

    assert report.total == 4
    assert report.existing == 3
    assert report.missing == 1
    assert report.encrypted == 1
    assert report.plaintext == 2
    assert [status.reason for status in report.statuses] == [
        "encrypted",
        "plaintext",
        "missing",
        "permission denied",
    ]


def test_migrate_profile_skips_missing_and_existing_envelopes(tmp_path: Path) -> None:
    cipher = _cipher()
    encrypted = tmp_path / "already.enc"
    encrypted.write_bytes(cipher.encrypt(b"sealed"))
    surfaces = (
        AtRestSurface("missing", tmp_path / "missing.bin"),
        AtRestSurface("encrypted", encrypted),
    )

    result = migrate_profile(surfaces, cipher)

    assert result.changed == 0
    assert result.skipped == 2


def test_rekey_profile_skips_missing_and_refuses_plaintext(tmp_path: Path) -> None:
    old = AtRestCipher(b"o" * KEY_BYTES)
    new = AtRestCipher(b"n" * KEY_BYTES)
    missing = AtRestSurface("missing", tmp_path / "missing.bin")
    plain_path = tmp_path / "plain.txt"
    plain_path.write_text("plain", encoding="utf-8")

    assert rekey_profile((missing,), old, new).skipped == 1
    with pytest.raises(ValueError, match="run migrate before rekey"):
        rekey_profile((AtRestSurface("plain", plain_path),), old, new)


def test_rekey_profile_rotates_existing_envelope_without_backup(tmp_path: Path) -> None:
    old = AtRestCipher(b"o" * KEY_BYTES)
    new = AtRestCipher(b"n" * KEY_BYTES)
    relay = tmp_path / "feed.ndjson"
    relay.write_bytes(old.encrypt(b"relay"))

    result = rekey_profile((AtRestSurface("relay-log", relay),), old, new)

    assert result.changed == 1
    assert result.skipped == 0
    assert decrypt_file(relay, new) == b"relay"


def test_backup_profile_skips_missing_surfaces(tmp_path: Path) -> None:
    cipher = _cipher()
    relay = tmp_path / "feed.ndjson"
    relay.write_bytes(cipher.encrypt(b"relay"))
    manifest = backup_profile(
        (
            AtRestSurface("relay-log", relay),
            AtRestSurface("cursor-file", tmp_path / "missing.cursor"),
        ),
        tmp_path / "bundle",
        cipher,
    )

    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert [entry["role"] for entry in data["files"]] == ["relay-log"]


def test_backup_profile_cleans_manifest_temp_when_replace_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cipher = _cipher()
    relay = tmp_path / "feed.ndjson"
    relay.write_bytes(cipher.encrypt(b"relay"))
    real_replace = os.replace

    def fail_manifest_replace(src: str | Path, dst: str | Path) -> None:
        if Path(dst).name == "manifest.json":
            raise RuntimeError("replace failed")
        real_replace(src, dst)

    monkeypatch.setattr("synapse_channel.core.at_rest.os.replace", fail_manifest_replace)

    with pytest.raises(RuntimeError, match="replace failed"):
        backup_profile((AtRestSurface("relay-log", relay),), tmp_path / "bundle", cipher)
    assert not list((tmp_path / "bundle").glob(".manifest.json.*.tmp"))


def test_restore_profile_backup_rejects_bad_manifests_and_plaintext_backups(
    tmp_path: Path,
) -> None:
    cipher = _cipher()
    relay = AtRestSurface("relay-log", tmp_path / "feed.ndjson")
    manifest = tmp_path / "manifest.json"
    manifest.write_text('{"schema_version":"wrong","files":[]}', encoding="utf-8")
    with pytest.raises(ValueError, match="not a Synapse at-rest backup manifest"):
        restore_profile_backup(manifest, cipher, surfaces=(relay,))

    manifest.write_text(
        json.dumps({"schema_version": "synapse-at-rest-backup.v2"}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="no file list"):
        restore_profile_backup(manifest, cipher, surfaces=(relay,))

    manifest.write_text(
        json.dumps({"schema_version": "synapse-at-rest-backup.v2", "files": ["bad"]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="malformed file entry"):
        restore_profile_backup(manifest, cipher, surfaces=(relay,))

    manifest.write_text(
        json.dumps({"schema_version": "synapse-at-rest-backup.v2", "files": [{"role": 1}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="malformed file entry"):
        restore_profile_backup(manifest, cipher, surfaces=(relay,))

    manifest.write_text(
        json.dumps({"schema_version": "synapse-at-rest-backup.v2", "files": []}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="not sealed"):
        restore_profile_backup(manifest, cipher, surfaces=(relay,))

    # A plaintext copy, bound and sealed as backup would, is still refused before it is written.
    copy = tmp_path / "0001-feed.ndjson.encrypted"
    copy.write_bytes(b"plain")
    sealed = write_bundle_manifest(tmp_path, (bundle_entry("relay-log", relay.path, copy),), cipher)
    with pytest.raises(ValueError, match="plaintext or corrupt"):
        restore_profile_backup(sealed, cipher, surfaces=(relay,))
    assert not relay.path.exists()


def test_restore_profile_backup_refuses_an_entry_named_twice(tmp_path: Path) -> None:
    cipher = _cipher()
    relay = AtRestSurface("relay-log", tmp_path / "feed.ndjson")
    copy = tmp_path / "0001-feed.ndjson.encrypted"
    copy.write_bytes(cipher.encrypt(b"relay"))
    entry = bundle_entry("relay-log", relay.path, copy)
    manifest = write_bundle_manifest(tmp_path, (entry, entry), cipher)

    with pytest.raises(ValueError, match="twice"):
        restore_profile_backup(manifest, cipher, surfaces=(relay,))
    assert not relay.path.exists()


def _block_import(monkeypatch: pytest.MonkeyPatch, module_name: str) -> None:
    """Make one ``import`` raise ``ImportError`` without touching other modules."""
    real_import = builtins.__import__

    def blocked(name: str, *args: object, **kwargs: object) -> object:
        if name == module_name:
            raise ImportError("blocked for test")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]  # the import hook's arguments are passed through as given

    monkeypatch.setattr(builtins, "__import__", blocked)


def test_require_aes_gcm_names_the_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    _block_import(monkeypatch, "cryptography.hazmat.primitives.ciphers.aead")
    with pytest.raises(RuntimeError, match="optional 'cryptography'"):
        at_rest_format.require_aes_gcm()


def test_key_wrap_names_the_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    _block_import(monkeypatch, "cryptography.hazmat.primitives.keywrap")
    with pytest.raises(RuntimeError, match="key wrapping"):
        wrap_data_key(b"d" * KEY_BYTES, b"k" * KEY_BYTES)


def test_migrate_profile_encrypts_plaintext_without_a_backup(tmp_path: Path) -> None:
    cipher = _cipher()
    plain = tmp_path / "plain.bin"
    plain.write_bytes(b"plain")

    result = migrate_profile((AtRestSurface("plain", plain),), cipher)

    assert (result.changed, result.skipped) == (1, 0)
    assert decrypt_file(plain, cipher) == b"plain"


def test_load_key_file_maps_size_kind_and_other_refusals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from synapse_channel.core.secure_path import SecurePathError, apply_owner_only_file

    short = tmp_path / "short.key"
    short.write_bytes(b"k" * 8)
    apply_owner_only_file(short)
    with pytest.raises(ValueError, match="^key file must hold exactly 32 bytes:"):
        at_rest_keys.load_key_file(short)

    directory = tmp_path / "dir.key"
    directory.mkdir()
    # Linux opens the directory and refuses the kind. Windows refuses the open.
    with pytest.raises(
        ValueError,
        match="^key file is not a regular file:|^key file must not be a symlink:",
    ):
        at_rest_keys.load_key_file(directory)

    def odd(_path: Path, **_kwargs: object) -> bytes:
        raise SecurePathError("key file: something else went wrong")

    monkeypatch.setattr(
        "synapse_channel.core.secure_path.read_owner_only_file_bytes",
        odd,
    )
    with pytest.raises(ValueError, match="something else went wrong"):
        at_rest_keys.load_key_file(tmp_path / "odd.key")


@pytest.mark.skipif(
    sys.platform != "win32",
    reason="the NT DACL is the Windows owner-only key floor",
)
def test_check_key_file_refuses_a_windows_everyone_ace(tmp_path: Path) -> None:
    import subprocess

    key = tmp_path / "loose.key"
    generate_key_file(key)
    granted = subprocess.run(
        ["icacls", str(key), "/grant", "*S-1-1-0:(R)"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert granted.returncode == 0, granted.stderr
    ok, reason = check_key_file(key)
    assert ok is False
    assert "owner-only" in reason
