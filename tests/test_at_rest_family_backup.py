# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — witnesses for stopped-hub whole-family at-rest backup and restore
"""Verify that encrypt-key backup requires a stopped hub and covers the full store family."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core.at_rest import (
    AtRestCipher,
    decrypt_file,
    full_profile_surfaces,
    is_envelope,
    sqlite_sidecar_surfaces,
)
from synapse_channel.core.at_rest_bundle import bundle_entry, write_bundle_manifest
from synapse_channel.core.at_rest_format import KEY_BYTES
from synapse_channel.core.at_rest_keys import generate_key_file
from synapse_channel.core.event_row_mac import row_mac_key_path
from synapse_channel.core.merkle_checkpoint import checkpoint_path_for
from synapse_channel.core.persistence_sqlcipher import MESSAGE_AUTH_STORE_SUFFIX
from test_hub_identity_paths_runtime import owned_cli_hub, registered_pin

_WRITER_LOCK_SUFFIX = ".writer.lock"
_REPO_ROOT = Path(__file__).resolve().parents[1]


def _run_synapse(home: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "XDG_STATE_HOME": str(home / ".local" / "state"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "PYTHONPATH": str(_REPO_ROOT / "src"),
    }
    return subprocess.run(
        [sys.executable, "-m", "synapse_channel.cli", *args],
        cwd=str(home),
        env=env,
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )


def test_sqlite_sidecar_surfaces_cover_whole_hub_store_family(tmp_path: Path) -> None:
    """Every companion store of a hub event store is included in its profile surfaces."""
    db = tmp_path / "hub.db"
    checkpoint = checkpoint_path_for(db)
    message_auth = Path(f"{db}{MESSAGE_AUTH_STORE_SUFFIX}")
    row_mac = row_mac_key_path(db)

    surfaces = sqlite_sidecar_surfaces(db)
    assert [(s.role, s.path) for s in surfaces] == [
        ("sqlite-event-store", db),
        ("sqlite-wal", Path(f"{db}-wal")),
        ("sqlite-shm", Path(f"{db}-shm")),
        ("sqlite-checkpoint-store", checkpoint),
        ("sqlite-checkpoint-wal", Path(f"{checkpoint}-wal")),
        ("sqlite-checkpoint-shm", Path(f"{checkpoint}-shm")),
        ("sqlite-message-auth-store", message_auth),
        ("sqlite-message-auth-wal", Path(f"{message_auth}-wal")),
        ("sqlite-message-auth-shm", Path(f"{message_auth}-shm")),
        ("row-mac-key", row_mac),
    ]


def test_encrypt_key_backup_refuses_while_hub_serves_then_backs_up_and_restores_whole_family(
    tmp_path: Path,
) -> None:
    """Backup refuses a live hub, then backs up and restores the full family after wipe."""
    home = tmp_path / "home"
    home.mkdir()
    key = generate_key_file(home / "profile.key")
    cipher = AtRestCipher.from_key_file(key)
    db = home / "journals" / "hub.db"
    checkpoint = checkpoint_path_for(db)
    message_auth = Path(f"{db}{MESSAGE_AUTH_STORE_SUFFIX}")
    row_mac = row_mac_key_path(db)
    bundle_dir = home / "bundle"

    with owned_cli_hub(
        home,
        db,
        "hub-family-backup-live",
        extra_args=("--require-message-auth",),
    ) as uri:
        registered_pin(uri, home, "P/family-live")
        assert db.is_file()
        assert checkpoint.is_file()
        assert message_auth.is_file()
        assert row_mac.is_file()

        refused = _run_synapse(
            home,
            [
                "encrypt-key",
                "backup",
                "--key",
                str(key),
                "--backup-dir",
                str(bundle_dir),
                "--sqlite-db",
                str(db),
            ],
        )
        assert refused.returncode == 1, refused.stdout + refused.stderr
        assert _WRITER_LOCK_SUFFIX in refused.stdout
        assert not (bundle_dir / "manifest.json").exists()

    # Hub is stopped: snapshot exact original plaintext bytes of the four core family members.
    original_db = db.read_bytes()
    original_checkpoint = checkpoint.read_bytes()
    original_message_auth = message_auth.read_bytes()
    original_row_mac = row_mac.read_bytes()

    # Migrate the stopped hub store family into cold AES-GCM envelopes.
    migrated = _run_synapse(
        home,
        ["encrypt-key", "migrate", "--key", str(key), "--sqlite-db", str(db)],
    )
    assert migrated.returncode == 0, migrated.stdout + migrated.stderr
    for member in (db, checkpoint, message_auth, row_mac):
        assert is_envelope(member.read_bytes()), f"expected encrypted envelope for {member}"

    # Verify profile --require-encrypted passes for the encrypted family.
    checked = _run_synapse(
        home,
        [
            "encrypt-key",
            "profile",
            "--key",
            str(key),
            "--require-encrypted",
            "--sqlite-db",
            str(db),
        ],
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr

    # Backup the whole family while stopped.
    backed_up = _run_synapse(
        home,
        [
            "encrypt-key",
            "backup",
            "--key",
            str(key),
            "--backup-dir",
            str(bundle_dir),
            "--sqlite-db",
            str(db),
        ],
    )
    assert backed_up.returncode == 0, backed_up.stdout + backed_up.stderr
    manifest_path = bundle_dir / "manifest.json"
    assert manifest_path.is_file()
    manifest_data = json.loads(manifest_path.read_text(encoding="utf-8"))
    backed_roles = {entry["role"] for entry in manifest_data["files"]}
    assert {
        "sqlite-event-store",
        "sqlite-checkpoint-store",
        "sqlite-message-auth-store",
        "row-mac-key",
    }.issubset(backed_roles)

    # Full disk wipe of the store family, then confined restore recovers every member.
    for surface in sqlite_sidecar_surfaces(db):
        surface.path.unlink(missing_ok=True)
    for member in (db, checkpoint, message_auth, row_mac):
        assert not member.exists()

    restored = _run_synapse(
        home,
        [
            "encrypt-key",
            "restore",
            "--key",
            str(key),
            "--manifest",
            str(manifest_path),
            "--sqlite-db",
            str(db),
        ],
    )
    assert restored.returncode == 0, restored.stdout + restored.stderr
    assert decrypt_file(db, cipher) == original_db
    assert decrypt_file(checkpoint, cipher) == original_checkpoint
    assert decrypt_file(message_auth, cipher) == original_message_auth
    assert decrypt_file(row_mac, cipher) == original_row_mac
    if os.name == "posix":
        for member in (db, checkpoint, message_auth, row_mac):
            assert stat.S_IMODE(member.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    ("role", "suffix"),
    [
        ("sqlite-checkpoint-store", ".checkpoint.db"),
        ("sqlite-checkpoint-wal", ".checkpoint.db-wal"),
        ("sqlite-checkpoint-shm", ".checkpoint.db-shm"),
        ("sqlite-message-auth-store", MESSAGE_AUTH_STORE_SUFFIX),
        ("sqlite-message-auth-wal", f"{MESSAGE_AUTH_STORE_SUFFIX}-wal"),
        ("sqlite-message-auth-shm", f"{MESSAGE_AUTH_STORE_SUFFIX}-shm"),
        ("row-mac-key", ".rowmac.key"),
    ],
)
def test_backup_manifest_sqlite_stores_maps_every_companion_role_to_base_db(
    tmp_path: Path, role: str, suffix: str
) -> None:
    """A manifest holding only a companion member still locks the owning <db>."""
    from synapse_channel.core.at_rest import backup_manifest_sqlite_stores

    cipher = AtRestCipher(b"c" * KEY_BYTES)
    db = tmp_path / "hub.db"
    companion = Path(f"{db}{suffix}")
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    copy = bundle / f"0001-{companion.name}.encrypted"
    copy.write_bytes(cipher.encrypt(b"companion-payload"))
    manifest = write_bundle_manifest(
        bundle,
        (bundle_entry(role, companion, copy),),
        cipher,
    )
    surfaces = full_profile_surfaces(sqlite_event_stores=[db])
    assert backup_manifest_sqlite_stores(manifest, cipher, surfaces=surfaces) == (db,)


@pytest.mark.parametrize(
    "plain_companion",
    [
        ".checkpoint.db",
        MESSAGE_AUTH_STORE_SUFFIX,
        ".rowmac.key",
    ],
)
def test_backup_refuses_plaintext_family_companion_when_hub_is_stopped(
    tmp_path: Path, plain_companion: str
) -> None:
    """Backup fails closed if any companion file beside an encrypted <db> is plaintext."""
    home = tmp_path / "home"
    home.mkdir()
    key = generate_key_file(home / "profile.key")
    cipher = AtRestCipher.from_key_file(key)
    db = home / "hub.db"
    db.write_bytes(cipher.encrypt(b"encrypted-db"))
    companion = Path(f"{db}{plain_companion}")
    companion.write_bytes(b"plaintext-companion")
    bundle_dir = home / "bundle"

    refused = _run_synapse(
        home,
        [
            "encrypt-key",
            "backup",
            "--key",
            str(key),
            "--backup-dir",
            str(bundle_dir),
            "--sqlite-db",
            str(db),
        ],
    )
    assert refused.returncode == 1, refused.stdout + refused.stderr
    assert "plaintext" in refused.stdout
    assert not (bundle_dir / "manifest.json").exists()
