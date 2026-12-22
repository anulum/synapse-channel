# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — real-surface hub-lifetime event-store writer lock witnesses
"""Prove a live hub exclusively holds ``<db>.writer.lock`` for its serving lifetime."""

from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
import stat
import subprocess
import sys
import time
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.advisory_lock import locked
from synapse_channel.cli import build_parser
from synapse_channel.cli_processes_hub import _cmd_hub
from synapse_channel.core.event_row_mac import row_mac_key_path
from synapse_channel.core.persistence import EventStore
from test_hub_identity_paths_runtime import (
    HUB_START_SECONDS,
    _served_uri,
    _uri_published_by,
    hub_environment,
    owned_cli_hub,
    registered_pin,
)

_WRITER_LOCK_SUFFIX = ".writer.lock"


def _run_refused_hub(home: Path, database: Path, label: str) -> tuple[int, str]:
    """Start a real CLI hub expected to refuse at startup, stopping it if it serves."""
    home.mkdir(parents=True, exist_ok=True)
    log_path = home / f"{label}.log"
    command = [
        sys.executable,
        "-u",
        "-m",
        "synapse_channel.cli",
        "hub",
        "--host",
        "127.0.0.1",
        "--port",
        "0",
        "--db",
        str(database),
    ]
    with log_path.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            command,
            cwd=home,
            env=hub_environment(home),
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + HUB_START_SECONDS
            while time.monotonic() < deadline:
                code = process.poll()
                if code is not None:
                    return code, log_path.read_text(encoding="utf-8")
                if _uri_published_by(log_path) is not None:
                    process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=HANG_GUARD_SECONDS)
                    return 0, log_path.read_text(encoding="utf-8")
                time.sleep(0.05)
            process.kill()
            process.wait(timeout=HANG_GUARD_SECONDS)
            raise AssertionError(
                f"hub did not refuse or serve in {HUB_START_SECONDS:g} s:\n"
                f"{log_path.read_text(encoding='utf-8')}"
            )
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=HANG_GUARD_SECONDS)


def test_second_hub_on_same_db_is_refused_while_first_serves(tmp_path: Path) -> None:
    """A second hub against an active hub's ``--db`` fails closed; the first keeps serving."""
    home = tmp_path / "home"
    database = home / "journals" / "events.db"
    with owned_cli_hub(home, database, "hub-first") as uri:
        registered_pin(uri, home, "P/first-live")
        key_file = row_mac_key_path(database)
        assert key_file.is_file()
        key_digest_before = hashlib.sha256(key_file.read_bytes()).hexdigest()

        code, output = _run_refused_hub(home, database, "hub-second-refused")
        assert code == 2, output
        assert _WRITER_LOCK_SUFFIX in output
        assert "Traceback" not in output

        # The running hub and its row-MAC key remain untouched after the refusal.
        registered_pin(uri, home, "P/still-serving")
        assert hashlib.sha256(key_file.read_bytes()).hexdigest() == key_digest_before


def test_idle_wal_hub_refuses_offline_writer_lock_then_releases_on_clean_stop(
    tmp_path: Path,
) -> None:
    """An idle WAL hub refuses an offline writer lock; stopping releases it immediately."""
    from synapse_channel.hub_writer_lock import (
        HubWriterLockError,
        hold_hub_writer_lock,
        hub_writer_lock_path,
    )

    home = tmp_path / "home"
    database = home / "journals" / "idle-wal.db"
    with owned_cli_hub(home, database, "hub-idle") as uri:
        registered_pin(uri, home, "P/wal-seed")
        # Confirm the live store is genuinely in WAL mode while completely idle.
        probe = sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)
        try:
            mode = probe.execute("PRAGMA journal_mode").fetchone()
            assert mode is not None and str(mode[0]).lower() == "wal"
        finally:
            probe.close()

        key_file = row_mac_key_path(database)
        key_digest_before = hashlib.sha256(key_file.read_bytes()).hexdigest()

        with pytest.raises(HubWriterLockError, match="already held"):
            with hold_hub_writer_lock(database):
                pass
        assert hashlib.sha256(key_file.read_bytes()).hexdigest() == key_digest_before

    # Once the hub exits cleanly, offline tooling and a restarted hub can acquire the lock.
    with hold_hub_writer_lock(database) as lock_path:
        assert lock_path == hub_writer_lock_path(database)
        assert lock_path.is_file()

    with owned_cli_hub(home, database, "hub-restarted") as uri:
        registered_pin(uri, home, "P/restarted")


def test_abrupt_kill_releases_writer_lock_with_no_stale_lock(tmp_path: Path) -> None:
    """Killing a live hub process abruptly releases the OS advisory lock via the kernel."""
    from synapse_channel.hub_writer_lock import (
        HubWriterLockError,
        hold_hub_writer_lock,
        hub_writer_lock_path,
    )

    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    database = home / "journals" / "crash.db"
    database.parent.mkdir(parents=True, exist_ok=True)
    log_path = home / "crash-hub.log"
    command = [
        sys.executable,
        "-u",
        "-m",
        "synapse_channel.cli",
        "hub",
        "--host",
        "127.0.0.1",
        "--port",
        "0",
        "--db",
        str(database),
    ]
    with log_path.open("w", encoding="utf-8") as output:
        process = subprocess.Popen(
            command,
            cwd=home,
            env=hub_environment(home),
            stdout=output,
            stderr=subprocess.STDOUT,
        )
        try:
            uri = _served_uri(log_path, process)
            registered_pin(uri, home, "P/before-kill")
            with pytest.raises(HubWriterLockError, match="already held"):
                with hold_hub_writer_lock(database):
                    pass
            process.kill()
            process.wait(timeout=HANG_GUARD_SECONDS)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=HANG_GUARD_SECONDS)

    # No manual cleanup required: the kernel dropped the advisory lock on process death.
    with hold_hub_writer_lock(database) as lock_path:
        assert lock_path == hub_writer_lock_path(database)

    with owned_cli_hub(home, database, "hub-after-kill") as uri:
        registered_pin(uri, home, "P/after-kill")


def test_hub_preserves_0755_db_parent_mode_and_admits_shared_tmp_parent(
    tmp_path: Path,
) -> None:
    """A 0755 database parent keeps its mode, and a shared ``/tmp`` parent is admitted."""
    home = tmp_path / "home"
    shared_dir = tmp_path / "shared-parent"
    shared_dir.mkdir()
    if os.name == "posix":
        os.chmod(shared_dir, 0o755)
    database = shared_dir / "events.db"

    with owned_cli_hub(home, database, "hub-0755") as uri:
        registered_pin(uri, home, "P/parent-mode")
        if os.name == "posix":
            assert stat.S_IMODE(shared_dir.stat().st_mode) == 0o755
            lock_path = Path(f"{database.resolve()}{_WRITER_LOCK_SUFFIX}")
            assert lock_path.is_file()
            assert stat.S_IMODE(lock_path.stat().st_mode) == 0o600

    if os.name == "posix" and Path("/tmp").is_dir():
        token = f"synapse-b4u1-test-{os.getpid()}-{secrets.token_hex(6)}"
        tmp_db = Path("/tmp") / f"{token}.db"
        companions = [
            tmp_db,
            Path(f"{tmp_db}-wal"),
            Path(f"{tmp_db}-shm"),
            Path(f"{tmp_db}{_WRITER_LOCK_SUFFIX}"),
            Path(f"{tmp_db}.rowmac.key"),
            Path(f"{tmp_db}.checkpoint.db"),
            Path(f"{tmp_db}.checkpoint.db-wal"),
            Path(f"{tmp_db}.checkpoint.db-shm"),
            Path(f"{tmp_db}.identity-pins.json"),
        ]
        try:
            with owned_cli_hub(home, tmp_db, "hub-tmp") as uri:
                registered_pin(uri, home, "P/tmp-parent")
                code, output = _run_refused_hub(home, tmp_db, "hub-tmp-second")
                assert code == 2, output
                assert _WRITER_LOCK_SUFFIX in output
        finally:
            for item in companions:
                item.unlink(missing_ok=True)


def test_hub_refuses_precreated_loose_symlink_and_foreign_writer_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Pre-created 0666, symlinked, or foreign-owned lock paths refuse hub startup."""
    if os.name != "posix":
        return

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))

    # 1. Pre-created 0666 lock file via real CLI subprocess.
    loose_db = home / "loose" / "events.db"
    loose_db.parent.mkdir()
    loose_lock = Path(f"{loose_db.resolve()}{_WRITER_LOCK_SUFFIX}")
    loose_lock.write_bytes(b"")
    os.chmod(loose_lock, 0o666)
    code_loose, out_loose = _run_refused_hub(home, loose_db, "hub-loose-refused")
    assert code_loose == 2, out_loose
    assert "accessible by other users" in out_loose
    assert "Traceback" not in out_loose
    assert not loose_db.exists()

    # 2. Pre-created symlink lock path via real CLI subprocess (O_NOFOLLOW).
    sym_db = home / "symlink" / "events.db"
    sym_db.parent.mkdir()
    sentinel = home / "sentinel.txt"
    sentinel.write_text("keep-me", encoding="utf-8")
    os.chmod(sentinel, 0o600)
    sym_lock = Path(f"{sym_db.resolve()}{_WRITER_LOCK_SUFFIX}")
    sym_lock.symlink_to(sentinel)
    code_sym, out_sym = _run_refused_hub(home, sym_db, "hub-sym-refused")
    assert code_sym == 2, out_sym
    assert _WRITER_LOCK_SUFFIX in out_sym
    assert "Traceback" not in out_sym
    assert sentinel.read_text(encoding="utf-8") == "keep-me"
    assert not sym_db.exists()

    # 3. Pre-created foreign-owned lock file via real _cmd_hub startup path.
    foreign_db = home / "foreign" / "events.db"
    foreign_db.parent.mkdir()
    foreign_lock = Path(f"{foreign_db.resolve()}{_WRITER_LOCK_SUFFIX}")
    foreign_lock.write_bytes(b"")
    os.chmod(foreign_lock, 0o600)
    foreign_uid = foreign_lock.stat().st_uid + 1
    monkeypatch.setattr("synapse_channel.core.secure_path.os.geteuid", lambda: foreign_uid)
    args = build_parser().parse_args(["hub", "--db", str(foreign_db), "--identity-pins", ""])
    assert _cmd_hub(args) == 2
    err = capsys.readouterr().err
    assert "not owned by the effective user" in err
    assert not foreign_db.exists()


def test_hub_holds_writer_lock_until_after_journal_closes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LIFO resource unwind keeps ``<db>.writer.lock`` held through ``journal.close()``."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    database = home / "events.db"
    lock_path = Path(f"{database.resolve()}{_WRITER_LOCK_SUFFIX}")
    observations: list[tuple[str, bool]] = []

    def _probe_locked() -> bool:
        with locked(
            lock_path,
            blocking=False,
            purpose="hub event store writer lock probe",
            private_parent=False,
        ) as acquired:
            return not acquired

    class ObservingStore(EventStore):
        def close(self) -> None:
            observations.append(("during_journal_close", _probe_locked()))
            super().close()

    def runner(coroutine: Coroutine[Any, Any, None]) -> None:
        observations.append(("during_serve", _probe_locked()))
        coroutine.close()

    args = build_parser().parse_args(["hub", "--db", str(database)])
    assert _cmd_hub(args, store_factory=ObservingStore, runner=runner) == 0
    assert observations == [
        ("during_serve", True),
        ("during_journal_close", True),
    ]
    assert _probe_locked() is False


def test_relative_and_symlink_db_paths_contend_on_same_writer_lock(tmp_path: Path) -> None:
    """A symlink pointing at a running hub's DB resolves to the same writer lock."""
    if os.name != "posix":
        return
    home = tmp_path / "home"
    real_db = home / "real" / "events.db"
    link_dir = home / "alias"
    link_dir.mkdir(parents=True, exist_ok=True)
    alias_db = link_dir / "linked.db"
    with owned_cli_hub(home, real_db, "hub-real") as uri:
        registered_pin(uri, home, "P/real-owner")
        alias_db.symlink_to(real_db)
        code, output = _run_refused_hub(home, alias_db, "hub-alias-refused")
        assert code == 2, output
        assert _WRITER_LOCK_SUFFIX in output


def test_memory_db_and_direct_event_stores_take_no_writer_lock(tmp_path: Path) -> None:
    """Option (i): ``:memory:`` hubs and direct ``EventStore`` callers take no writer lock."""
    from synapse_channel.hub_writer_lock import hub_writer_lock_path

    with pytest.raises(ValueError, match="in-memory"):
        hub_writer_lock_path(":memory:")
    with pytest.raises(ValueError, match="in-memory"):
        hub_writer_lock_path("")

    home = tmp_path / "home"
    flags = ("--row-mac-key-file", str(home / "row.key"))
    with owned_cli_hub(home, Path(":memory:"), "hub-memory", extra_args=flags) as uri:
        registered_pin(uri, home, "P/mem-hub")
    assert not (home / f":memory:{_WRITER_LOCK_SUFFIX}").exists()

    # Non-hub EventStore callers keep existing concurrent SQLite behaviour untouched.
    direct_db = tmp_path / "direct.db"
    with EventStore(direct_db) as first, EventStore(direct_db) as second:
        assert first.count() == 0
        assert second.count() == 0
        assert not hub_writer_lock_path(direct_db).exists()


def _run_synapse_cmd(home: Path, argv: list[str]) -> subprocess.CompletedProcess[str]:
    """Run one real ``synapse`` CLI subcommand in the isolated test environment."""
    return subprocess.run(
        [sys.executable, "-m", "synapse_channel.cli", *argv],
        cwd=home,
        env=hub_environment(home),
        capture_output=True,
        text=True,
        timeout=HUB_START_SECONDS,
    )


def _start_killable_hub(
    home: Path,
    database: Path,
    label: str,
    *,
    extra_args: tuple[str, ...] = (),
) -> tuple[subprocess.Popen[bytes], str]:
    """Start a real CLI hub subprocess ready to be terminated via ``SIGKILL``."""
    home.mkdir(parents=True, exist_ok=True)
    database.parent.mkdir(parents=True, exist_ok=True)
    log_path = home / f"{label}.log"
    command = [
        sys.executable,
        "-u",
        "-m",
        "synapse_channel.cli",
        "hub",
        "--host",
        "127.0.0.1",
        "--port",
        "0",
        "--db",
        str(database),
        *extra_args,
    ]
    output = log_path.open("w", encoding="utf-8")
    try:
        process = subprocess.Popen(
            command,
            cwd=home,
            env=hub_environment(home),
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    except BaseException:
        output.close()
        raise
    output.close()
    try:
        uri = _served_uri(log_path, process)
    except BaseException:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=HANG_GUARD_SECONDS)
        raise
    return process, uri


def test_encrypt_key_migrate_rekey_and_restore_refuse_while_hub_serves_then_succeed(
    tmp_path: Path,
) -> None:
    """Offline profile migrate, rekey and restore refuse while a hub serves, then succeed."""
    from synapse_channel.core.at_rest import is_envelope
    from synapse_channel.core.at_rest_keys import generate_key_file

    home = tmp_path / "home"
    home.mkdir()
    key1 = generate_key_file(home / "key1.key")
    key2 = generate_key_file(home / "key2.key")
    database = home / "journals" / "profile.db"

    with owned_cli_hub(home, database, "hub-profile-live") as uri:
        registered_pin(uri, home, "P/profile-live")
        assert not is_envelope(database.read_bytes())

        refused_migrate = _run_synapse_cmd(
            home,
            ["encrypt-key", "migrate", "--key", str(key1), "--sqlite-db", str(database)],
        )
        assert refused_migrate.returncode == 1, refused_migrate.stdout + refused_migrate.stderr
        assert _WRITER_LOCK_SUFFIX in refused_migrate.stdout
        assert not is_envelope(database.read_bytes())

        refused_rekey = _run_synapse_cmd(
            home,
            [
                "encrypt-key",
                "rekey",
                "--old-key",
                str(key1),
                "--new-key",
                str(key2),
                "--sqlite-db",
                str(database),
            ],
        )
        assert refused_rekey.returncode == 1, refused_rekey.stdout + refused_rekey.stderr
        assert _WRITER_LOCK_SUFFIX in refused_rekey.stdout
        registered_pin(uri, home, "P/profile-still-live")

    # After clean stop, migrate -> rekey -> backup all succeed.
    migrated = _run_synapse_cmd(
        home,
        ["encrypt-key", "migrate", "--key", str(key1), "--sqlite-db", str(database)],
    )
    assert migrated.returncode == 0, migrated.stdout + migrated.stderr
    assert is_envelope(database.read_bytes())

    rekeyed = _run_synapse_cmd(
        home,
        [
            "encrypt-key",
            "rekey",
            "--old-key",
            str(key1),
            "--new-key",
            str(key2),
            "--sqlite-db",
            str(database),
        ],
    )
    assert rekeyed.returncode == 0, rekeyed.stdout + rekeyed.stderr

    bundle_dir = home / "bundle"
    backed_up = _run_synapse_cmd(
        home,
        [
            "encrypt-key",
            "backup",
            "--key",
            str(key2),
            "--sqlite-db",
            str(database),
            "--backup-dir",
            str(bundle_dir),
        ],
    )
    assert backed_up.returncode == 0, backed_up.stdout + backed_up.stderr
    manifest = bundle_dir / "manifest.json"
    assert manifest.is_file()

    # Replace the encrypted file with a fresh live hub on the exact same DB path,
    # then verify restore refuses while serving and succeeds after SIGKILL.
    for sidecar in (database, Path(f"{database}-wal"), Path(f"{database}-shm")):
        sidecar.unlink(missing_ok=True)
    for companion in (
        Path(f"{database}.rowmac.key"),
        Path(f"{database}.checkpoint.db"),
        Path(f"{database}.checkpoint.db-wal"),
        Path(f"{database}.checkpoint.db-shm"),
    ):
        companion.unlink(missing_ok=True)

    process, uri = _start_killable_hub(home, database, "hub-restore-target")
    try:
        registered_pin(uri, home, "P/restore-live")
        refused_restore = _run_synapse_cmd(
            home,
            [
                "encrypt-key",
                "restore",
                "--key",
                str(key2),
                "--manifest",
                str(manifest),
                "--sqlite-db",
                str(database),
            ],
        )
        assert refused_restore.returncode == 1, refused_restore.stdout + refused_restore.stderr
        assert _WRITER_LOCK_SUFFIX in refused_restore.stdout
        assert not is_envelope(database.read_bytes())
        registered_pin(uri, home, "P/restore-still-live")
        process.kill()
        process.wait(timeout=HANG_GUARD_SECONDS)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=HANG_GUARD_SECONDS)

    restored = _run_synapse_cmd(
        home,
        [
            "encrypt-key",
            "restore",
            "--key",
            str(key2),
            "--manifest",
            str(manifest),
            "--sqlite-db",
            str(database),
        ],
    )
    assert restored.returncode == 0, restored.stdout + restored.stderr
    assert is_envelope(database.read_bytes())


def test_sqlcipher_migrate_commands_refuse_while_hub_serves_then_succeed(
    tmp_path: Path,
) -> None:
    """Both SQLCipher migrate commands refuse while a hub serves, and succeed after stop/SIGKILL."""
    from synapse_channel.core.at_rest_keys import generate_key_file
    from synapse_channel.core.persistence_sqlcipher import sqlcipher_available

    if not sqlcipher_available():
        return

    home = tmp_path / "home"
    home.mkdir()
    key = generate_key_file(home / "sqlcipher.key")
    source = home / "journals" / "plain.db"
    dest_clean = home / "journals" / "enc-clean.db"
    dest_kill = home / "journals" / "enc-kill.db"

    with owned_cli_hub(home, source, "hub-sqlcipher-migrate-live") as uri:
        registered_pin(uri, home, "P/mig-live")

        refused_cli = _run_synapse_cmd(
            home,
            [
                "sqlcipher",
                "migrate",
                "--key",
                str(key),
                "--source",
                str(source),
                "--destination",
                str(dest_clean),
            ],
        )
        assert refused_cli.returncode == 1, refused_cli.stdout + refused_cli.stderr
        assert _WRITER_LOCK_SUFFIX in refused_cli.stderr
        assert not dest_clean.exists()

        refused_profile = _run_synapse_cmd(
            home,
            [
                "encrypt-key",
                "migrate-sqlcipher",
                "--key",
                str(key),
                "--source",
                str(source),
                "--destination",
                str(dest_kill),
            ],
        )
        assert refused_profile.returncode == 1, refused_profile.stdout + refused_profile.stderr
        assert _WRITER_LOCK_SUFFIX in refused_profile.stdout
        assert not dest_kill.exists()
        registered_pin(uri, home, "P/mig-still-live")

    # After clean stop, `synapse sqlcipher migrate` succeeds.
    ok_clean = _run_synapse_cmd(
        home,
        [
            "sqlcipher",
            "migrate",
            "--key",
            str(key),
            "--source",
            str(source),
            "--destination",
            str(dest_clean),
        ],
    )
    assert ok_clean.returncode == 0, ok_clean.stdout + ok_clean.stderr
    with EventStore(dest_clean, key_file=key) as enc:
        assert enc.count() >= 0

    # After abrupt SIGKILL, `synapse encrypt-key migrate-sqlcipher` succeeds too.
    process, uri = _start_killable_hub(home, source, "hub-sqlcipher-migrate-kill")
    try:
        registered_pin(uri, home, "P/mig-before-kill")
        process.kill()
        process.wait(timeout=HANG_GUARD_SECONDS)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=HANG_GUARD_SECONDS)

    ok_kill = _run_synapse_cmd(
        home,
        [
            "encrypt-key",
            "migrate-sqlcipher",
            "--key",
            str(key),
            "--source",
            str(source),
            "--destination",
            str(dest_kill),
        ],
    )
    assert ok_kill.returncode == 0, ok_kill.stdout + ok_kill.stderr
    with EventStore(dest_kill, key_file=key) as enc:
        assert enc.count() >= 0


def test_sqlcipher_rekey_commands_refuse_while_hub_serves_then_succeed(
    tmp_path: Path,
) -> None:
    """Both SQLCipher rekey commands refuse while a hub serves, and succeed after stop/SIGKILL."""
    from synapse_channel.core.at_rest_keys import generate_key_file
    from synapse_channel.core.persistence_sqlcipher import SqlCipherKeyError, sqlcipher_available

    if not sqlcipher_available():
        return

    home = tmp_path / "home"
    home.mkdir()
    key1 = generate_key_file(home / "k1.key")
    key2 = generate_key_file(home / "k2.key")
    key3 = generate_key_file(home / "k3.key")
    enc_db = home / "journals" / "encrypted.db"
    enc_db.parent.mkdir(parents=True, exist_ok=True)
    with EventStore(enc_db, key_file=key1) as store:
        store.append("chat", {"via": "sqlcipher-rekey-witness"})

    with owned_cli_hub(
        home, enc_db, "hub-sqlcipher-rekey-live", extra_args=("--db-key-file", str(key1))
    ) as uri:
        registered_pin(uri, home, "P/rekey-live")

        refused_cli = _run_synapse_cmd(
            home,
            [
                "sqlcipher",
                "rekey",
                "--db",
                str(enc_db),
                "--old-key",
                str(key1),
                "--new-key",
                str(key2),
            ],
        )
        assert refused_cli.returncode == 1, refused_cli.stdout + refused_cli.stderr
        assert _WRITER_LOCK_SUFFIX in refused_cli.stderr

        refused_profile = _run_synapse_cmd(
            home,
            [
                "encrypt-key",
                "rekey-sqlcipher",
                "--db",
                str(enc_db),
                "--old-key",
                str(key1),
                "--new-key",
                str(key2),
            ],
        )
        assert refused_profile.returncode == 1, refused_profile.stdout + refused_profile.stderr
        assert _WRITER_LOCK_SUFFIX in refused_profile.stdout
        registered_pin(uri, home, "P/rekey-still-live")

    # After clean stop, `synapse sqlcipher rekey` rotates key1 -> key2.
    ok_clean = _run_synapse_cmd(
        home,
        [
            "sqlcipher",
            "rekey",
            "--db",
            str(enc_db),
            "--old-key",
            str(key1),
            "--new-key",
            str(key2),
        ],
    )
    assert ok_clean.returncode == 0, ok_clean.stdout + ok_clean.stderr
    with pytest.raises(SqlCipherKeyError):
        EventStore(enc_db, key_file=key1)

    # Start hub under key2, kill via SIGKILL, then rotate key2 -> key3 via encrypt-key.
    process, uri = _start_killable_hub(
        home, enc_db, "hub-sqlcipher-rekey-kill", extra_args=("--db-key-file", str(key2))
    )
    try:
        registered_pin(uri, home, "P/rekey-before-kill")
        process.kill()
        process.wait(timeout=HANG_GUARD_SECONDS)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=HANG_GUARD_SECONDS)

    ok_kill = _run_synapse_cmd(
        home,
        [
            "encrypt-key",
            "rekey-sqlcipher",
            "--db",
            str(enc_db),
            "--old-key",
            str(key2),
            "--new-key",
            str(key3),
        ],
    )
    assert ok_kill.returncode == 0, ok_kill.stdout + ok_kill.stderr
    with pytest.raises(SqlCipherKeyError):
        EventStore(enc_db, key_file=key2)
    with EventStore(enc_db, key_file=key3) as rotated:
        assert any(e.payload.get("via") == "sqlcipher-rekey-witness" for e in rotated.read_all())


def test_hold_hub_writer_locks_deduplicates_and_skips_memory_paths(tmp_path: Path) -> None:
    """Multi-store lock helper deduplicates spellings, skips ``:memory:``, and sorts locks."""
    from synapse_channel.core.at_rest import (
        AtRestCipher,
        backup_manifest_sqlite_stores,
        full_profile_surfaces,
    )
    from synapse_channel.core.at_rest_bundle import bundle_entry, write_bundle_manifest
    from synapse_channel.core.at_rest_format import KEY_BYTES
    from synapse_channel.hub_writer_lock import (
        HubWriterLockError,
        hold_hub_writer_lock,
        hold_hub_writer_locks,
        hub_writer_lock_path,
    )

    first = tmp_path / "b.db"
    second = tmp_path / "a.db"
    with hold_hub_writer_locks(("", ":memory:", first, second, str(first))) as held:
        assert held == (hub_writer_lock_path(second), hub_writer_lock_path(first))
        with pytest.raises(HubWriterLockError, match="already held"):
            with hold_hub_writer_lock(first):
                pass
        with pytest.raises(HubWriterLockError, match="already held"):
            with hold_hub_writer_lock(second):
                pass

    cipher = AtRestCipher(b"m" * KEY_BYTES)
    bundle = tmp_path / "sidecar-bundle"
    bundle.mkdir()
    wal_db = tmp_path / "wal-only.db"
    shm_db = tmp_path / "shm-only.db"
    relay = tmp_path / "feed.ndjson"
    b1 = bundle / "0001-wal-only.db-wal.encrypted"
    b2 = bundle / "0002-shm-only.db-shm.encrypted"
    b3 = bundle / "0003-feed.ndjson.encrypted"
    for copy, payload in ((b1, b"wal"), (b2, b"shm"), (b3, b"relay")):
        copy.write_bytes(cipher.encrypt(payload))
    manifest = write_bundle_manifest(
        bundle,
        (
            bundle_entry("sqlite-wal", Path(f"{wal_db}-wal"), b1),
            bundle_entry("sqlite-shm", Path(f"{shm_db}-shm"), b2),
            bundle_entry("relay-log", relay, b3),
        ),
        cipher,
    )
    surfaces = full_profile_surfaces(sqlite_event_stores=[wal_db, shm_db], relay_logs=[relay])
    assert backup_manifest_sqlite_stores(manifest, cipher, surfaces=surfaces) == (wal_db, shm_db)


def test_sqlcipher_family_rekey_refuses_while_hub_serves_leaving_both_members_untouched(
    tmp_path: Path,
) -> None:
    """Family rekey refuses under a live hub leaving <db> and <db>.message-auth.db untouched."""
    from synapse_channel.core.at_rest_keys import generate_key_file
    from synapse_channel.core.message_auth_durable import DurableMessageAuthReplayStore
    from synapse_channel.core.persistence_sqlcipher import (
        MESSAGE_AUTH_STORE_SUFFIX,
        SqlCipherKeyError,
        sqlcipher_available,
    )

    if not sqlcipher_available():
        return

    home = tmp_path / "home"
    home.mkdir()
    key1 = generate_key_file(home / "k1.key")
    key2 = generate_key_file(home / "k2.key")
    key3 = generate_key_file(home / "k3.key")
    enc_db = home / "journals" / "family.db"
    replay_db = Path(f"{enc_db}{MESSAGE_AUTH_STORE_SUFFIX}")
    enc_db.parent.mkdir(parents=True, exist_ok=True)
    with EventStore(enc_db, key_file=key1) as store:
        store.append("chat", {"via": "family-rekey-witness"})

    with owned_cli_hub(
        home,
        enc_db,
        "hub-family-rekey-live",
        extra_args=("--db-key-file", str(key1), "--require-message-auth"),
    ) as uri:
        registered_pin(uri, home, "P/family-rekey-live")
        assert replay_db.is_file()

        for args, stream in (
            (
                [
                    "sqlcipher",
                    "rekey",
                    "--db",
                    str(enc_db),
                    "--old-key",
                    str(key1),
                    "--new-key",
                    str(key2),
                ],
                "stderr",
            ),
            (
                [
                    "encrypt-key",
                    "rekey-sqlcipher",
                    "--db",
                    str(enc_db),
                    "--old-key",
                    str(key1),
                    "--new-key",
                    str(key2),
                ],
                "stdout",
            ),
        ):
            refused = _run_synapse_cmd(home, args)
            assert refused.returncode == 1, refused.stdout + refused.stderr
            assert _WRITER_LOCK_SUFFIX in getattr(refused, stream)

        # Both family members remain readable only with key1.
        with EventStore(enc_db, key_file=key1) as live_ev:
            assert any(e.payload.get("via") == "family-rekey-witness" for e in live_ev.read_all())
        with pytest.raises(SqlCipherKeyError):
            EventStore(enc_db, key_file=key2)
        live_replay = DurableMessageAuthReplayStore(
            replay_db, max_entries=64, window_seconds=300.0, key_file=key1
        )
        live_replay.close()
        with pytest.raises(SqlCipherKeyError):
            DurableMessageAuthReplayStore(
                replay_db, max_entries=64, window_seconds=300.0, key_file=key2
            )

    # Lock free: `synapse sqlcipher rekey` rotates both <db>.message-auth.db and <db>.
    ok_cli = _run_synapse_cmd(
        home,
        [
            "sqlcipher",
            "rekey",
            "--db",
            str(enc_db),
            "--old-key",
            str(key1),
            "--new-key",
            str(key2),
        ],
    )
    assert ok_cli.returncode == 0, ok_cli.stdout + ok_cli.stderr
    assert f"sqlcipher rekeyed: {replay_db}" in ok_cli.stdout
    assert f"sqlcipher rekeyed: {enc_db}" in ok_cli.stdout
    for member in (enc_db, replay_db):
        with pytest.raises(SqlCipherKeyError):
            EventStore(member, key_file=key1)
    with EventStore(enc_db, key_file=key2) as rotated_ev:
        assert any(e.payload.get("via") == "family-rekey-witness" for e in rotated_ev.read_all())
    rotated_replay = DurableMessageAuthReplayStore(
        replay_db, max_entries=64, window_seconds=300.0, key_file=key2
    )
    rotated_replay.close()

    # Lock free: `synapse encrypt-key rekey-sqlcipher` rotates both members key2 -> key3.
    ok_profile = _run_synapse_cmd(
        home,
        [
            "encrypt-key",
            "rekey-sqlcipher",
            "--db",
            str(enc_db),
            "--old-key",
            str(key2),
            "--new-key",
            str(key3),
        ],
    )
    assert ok_profile.returncode == 0, ok_profile.stdout + ok_profile.stderr
    assert f"sqlcipher rekeyed: {replay_db}" in ok_profile.stdout
    assert f"sqlcipher rekeyed: {enc_db}" in ok_profile.stdout
    with EventStore(enc_db, key_file=key3) as rotated_ev3:
        assert any(e.payload.get("via") == "family-rekey-witness" for e in rotated_ev3.read_all())
    rotated_replay3 = DurableMessageAuthReplayStore(
        replay_db, max_entries=64, window_seconds=300.0, key_file=key3
    )
    rotated_replay3.close()


def test_sqlcipher_family_rekey_holds_writer_lock_across_both_members_and_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``<db>.writer.lock`` stays held across sibling rotation, main failure, and rollback."""
    import synapse_channel.core.persistence_sqlcipher as persistence_sqlcipher
    from synapse_channel.cli_sqlcipher import run_locked_sqlcipher_rekey
    from synapse_channel.core.at_rest_keys import generate_key_file
    from synapse_channel.core.message_auth_durable import DurableMessageAuthReplayStore
    from synapse_channel.core.persistence_sqlcipher import (
        MESSAGE_AUTH_STORE_SUFFIX,
        SqlCipherKeyError,
        sqlcipher_available,
    )
    from synapse_channel.hub_writer_lock import HubWriterLockError, hold_hub_writer_lock

    if not sqlcipher_available():
        return

    key1 = generate_key_file(tmp_path / "k1.key")
    key2 = generate_key_file(tmp_path / "k2.key")
    enc_db = tmp_path / "family.db"
    replay_db = Path(f"{enc_db}{MESSAGE_AUTH_STORE_SUFFIX}")
    with EventStore(enc_db, key_file=key1) as store:
        store.append("chat", {"via": "rollback-lock-witness"})
    seed_replay = DurableMessageAuthReplayStore(
        replay_db, max_entries=64, window_seconds=300.0, key_file=key1
    )
    seed_replay.close()

    real_rekey = persistence_sqlcipher.rekey_sqlcipher_store
    phases: list[tuple[Path, bool]] = []

    def observed_rekey(
        path: str | Path,
        *,
        old_key: bytes | None = None,
        old_key_file: str | Path | None = None,
        new_key: bytes | None = None,
        new_key_file: str | Path | None = None,
    ) -> object:
        target = Path(path)
        lock_held = False
        try:
            with hold_hub_writer_lock(enc_db):
                lock_held = False
        except HubWriterLockError:
            lock_held = True
        phases.append((target, lock_held))
        if target == enc_db:
            raise SqlCipherKeyError("injected main-store failure")
        return real_rekey(
            target,
            old_key=old_key,
            old_key_file=old_key_file,
            new_key=new_key,
            new_key_file=new_key_file,
        )

    monkeypatch.setattr(persistence_sqlcipher, "rekey_sqlcipher_store", observed_rekey)

    with pytest.raises(SqlCipherKeyError, match="injected main-store failure"):
        run_locked_sqlcipher_rekey(enc_db, old_key_file=key1, new_key_file=key2)

    # Observed: (1) sibling rotate, (2) main fail, (3) sibling rollback — ALL under writer lock.
    assert phases == [(replay_db, True), (enc_db, True), (replay_db, True)]

    # Lock is cleanly released afterward, and both members remain on key1.
    with hold_hub_writer_lock(enc_db):
        pass
    with EventStore(enc_db, key_file=key1):
        pass
    check_replay = DurableMessageAuthReplayStore(
        replay_db, max_entries=64, window_seconds=300.0, key_file=key1
    )
    check_replay.close()
    with pytest.raises(SqlCipherKeyError):
        DurableMessageAuthReplayStore(
            replay_db, max_entries=64, window_seconds=300.0, key_file=key2
        )


def test_confined_restore_locks_only_manifest_stores_and_refuses_out_of_profile_without_locking(
    tmp_path: Path,
) -> None:
    """Confined restore locks only manifest stores and refuses foreign profiles before locking."""
    from synapse_channel.core.at_rest import AtRestCipher, decrypt_file
    from synapse_channel.core.at_rest_keys import generate_key_file
    from synapse_channel.hub_writer_lock import hub_writer_lock_path

    home = tmp_path / "home"
    home.mkdir()
    key = generate_key_file(home / "restore.key")
    cipher = AtRestCipher.from_key_file(key)
    db_in = home / "in.db"
    db_out = home / "out.db"
    relay = home / "feed.ndjson"
    db_in.write_bytes(cipher.encrypt(b"in-db-bytes"))
    relay.write_bytes(cipher.encrypt(b"relay-bytes"))
    bundle_dir = home / "bundle"

    backed = _run_synapse_cmd(
        home,
        [
            "encrypt-key",
            "backup",
            "--key",
            str(key),
            "--backup-dir",
            str(bundle_dir),
            "--sqlite-db",
            str(db_in),
            "--relay-log",
            str(relay),
        ],
    )
    assert backed.returncode == 0, backed.stdout + backed.stderr
    manifest = bundle_dir / "manifest.json"
    db_in.unlink()
    relay.unlink()
    hub_writer_lock_path(db_in).unlink(missing_ok=True)
    hub_writer_lock_path(db_out).unlink(missing_ok=True)

    # Out-of-profile restore refuses BEFORE creating any writer lock file.
    refused_scope = _run_synapse_cmd(
        home,
        [
            "encrypt-key",
            "restore",
            "--key",
            str(key),
            "--manifest",
            str(manifest),
            "--sqlite-db",
            str(db_out),
            "--relay-log",
            str(relay),
        ],
    )
    assert refused_scope.returncode == 1, refused_scope.stdout + refused_scope.stderr
    assert "not in the profile given to restore" in refused_scope.stdout
    assert not hub_writer_lock_path(db_in).exists()
    assert not hub_writer_lock_path(db_out).exists()
    assert not db_in.exists()

    # Passing both --sqlite-db flags while a live hub holds ONLY db_out (not in manifest)
    # still succeeds because backup_manifest_sqlite_stores locks only db_in.
    with owned_cli_hub(home, db_out, "hub-unrelated-db-out") as uri:
        registered_pin(uri, home, "P/unrelated-out")
        restored = _run_synapse_cmd(
            home,
            [
                "encrypt-key",
                "restore",
                "--key",
                str(key),
                "--manifest",
                str(manifest),
                "--sqlite-db",
                str(db_in),
                "--sqlite-db",
                str(db_out),
                "--relay-log",
                str(relay),
            ],
        )
        assert restored.returncode == 0, restored.stdout + restored.stderr
        assert decrypt_file(db_in, cipher) == b"in-db-bytes"
        assert decrypt_file(relay, cipher) == b"relay-bytes"
