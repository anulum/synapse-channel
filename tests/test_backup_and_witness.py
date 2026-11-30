# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — backup manifest and hub-start witness
"""The backup command and the hub start path exercise the shipped witness decision."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable, Coroutine, Iterable
from contextlib import closing
from pathlib import Path

import pytest

from synapse_channel.cli import main
from synapse_channel.cli_processes_hub import _cmd_hub
from synapse_channel.core.attention_store import default_attention_store
from synapse_channel.core.backup_manifest import BackupError, create_backup, verify_backup
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.persistence_store_format import read_journal_instance
from synapse_channel.core.startup_witness import (
    WitnessReceipt,
    WitnessView,
    read_filesystem_witness,
)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _runner(started: list[bool]) -> Callable[[Coroutine[object, object, None]], None]:
    def run(coroutine: Coroutine[object, object, None]) -> None:
        started.append(True)
        coroutine.close()

    return run


def _start(database: Path, witness: Path, started: list[bool]) -> int:
    from synapse_channel.cli import build_parser

    args = build_parser().parse_args(
        ["hub", "--db", str(database), "--witness", str(witness), "--identity-pins", ""]
    )
    return _cmd_hub(args, runner=_runner(started))


def test_backup_create_and_verify_accept_then_reject_a_tampered_manifest(tmp_path: Path) -> None:
    """The real backup command accepts its own manifest and rejects a changed hash."""
    database = tmp_path / "hub.db"
    EventStore(database).close()
    destination = tmp_path / "backup"
    assert main(["backup", "create", "--db", str(database), "--dest", str(destination)]) == 0
    manifest = destination / "manifest.json"
    assert main(["backup", "verify", "--manifest", str(manifest)]) == 0
    assert main(["backup", "verify", "--manifest", str(manifest)]) == 0
    document = json.loads(manifest.read_text(encoding="utf-8"))
    document["files"][0]["sha256"] = "0" * 64
    manifest.write_text(json.dumps(document), encoding="utf-8")
    assert main(["backup", "verify", "--manifest", str(manifest)]) == 1


def test_backup_create_refuses_a_file_destination(tmp_path: Path) -> None:
    """A destination that is not a directory is a command failure."""
    database = tmp_path / "hub.db"
    EventStore(database).close()
    blocked = tmp_path / "not-a-directory"
    blocked.write_text("x", encoding="utf-8")
    assert main(["backup", "create", "--db", str(database), "--dest", str(blocked)]) == 1


def test_verify_rejects_a_manifest_that_does_not_describe_its_snapshot(tmp_path: Path) -> None:
    """Each recorded field is checked against the snapshot the command wrote."""
    database = tmp_path / "hub.db"
    EventStore(database).close()
    manifest = create_backup(database, tmp_path / "backup")
    verify_backup(manifest)
    document = json.loads(manifest.read_text(encoding="utf-8"))
    document["head_seq"] = int(document["head_seq"]) + 1
    manifest.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(BackupError, match="root"):
        verify_backup(manifest)
    manifest.write_text("{", encoding="utf-8")
    with pytest.raises(BackupError, match="cannot be read"):
        verify_backup(manifest)
    manifest.write_text(json.dumps({"manifest": "other"}), encoding="utf-8")
    with pytest.raises(BackupError, match="not a hub backup"):
        verify_backup(manifest)
    manifest.write_text(
        json.dumps({"manifest": "synapse-backup-manifest.v1", "files": []}), encoding="utf-8"
    )
    with pytest.raises(BackupError, match="names no files"):
        verify_backup(manifest)
    manifest.write_text(
        json.dumps({"manifest": "synapse-backup-manifest.v1", "files": ["nope"]}),
        encoding="utf-8",
    )
    with pytest.raises(BackupError, match="invalid"):
        verify_backup(manifest)
    manifest.write_text(
        json.dumps(
            {
                "manifest": "synapse-backup-manifest.v1",
                "files": [{"name": "../escape", "sha256": "ab"}],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(BackupError, match="escapes"):
        verify_backup(manifest)
    missing = {
        "manifest": "synapse-backup-manifest.v1",
        "files": [{"name": "hub.sqlite3", "sha256": "ab"}],
        "head_seq": 0,
        "journal_instance": "",
        "root": "nope",
    }
    gone = tmp_path / "gone"
    gone.mkdir()
    (gone / "manifest.json").write_text(json.dumps(missing), encoding="utf-8")
    with pytest.raises(BackupError, match="missing"):
        verify_backup(gone / "manifest.json")
    typed = json.loads(manifest.read_text(encoding="utf-8"))
    snapshot = manifest.parent / "hub.sqlite3"
    typed["files"] = [{"name": 1, "sha256": typed["files"][0]["sha256"]}]
    manifest.write_text(json.dumps(typed), encoding="utf-8")
    with pytest.raises(BackupError, match="invalid"):
        verify_backup(manifest)
    outside = tmp_path / "outside"
    outside.mkdir()
    link = manifest.parent / "linked"
    link.symlink_to(outside)
    typed["files"] = [{"name": "linked", "sha256": "ab"}]
    manifest.write_text(json.dumps(typed), encoding="utf-8")
    with pytest.raises(BackupError, match="escapes"):
        verify_backup(manifest)
    link.unlink()
    typed["files"] = [{"name": "hub.sqlite3", "sha256": _sha(snapshot)}]
    typed["journal_instance"] = 1
    manifest.write_text(json.dumps(typed), encoding="utf-8")
    with pytest.raises(BackupError, match="head is invalid"):
        verify_backup(manifest)


def test_a_newer_reachable_receipt_refuses_hub_start(tmp_path: Path) -> None:
    """Hub start stops before serving when the witness is strictly newer."""
    database = tmp_path / "hub.db"
    store = EventStore(database)
    try:
        record = read_journal_instance(store.storage.connection)
        assert record is not None
        instance = record.instance
    finally:
        store.close()
    witness = tmp_path / "witness"
    witness.mkdir()
    (witness / "receipt.json").write_text(
        json.dumps({"root": "abc", "seq": 1, "journal_instance": instance}),
        encoding="utf-8",
    )
    started: list[bool] = []
    assert _start(database, witness, started) == 78
    assert started == []
    reopened = EventStore(database)
    try:
        kinds = [row[0] for row in reopened.storage.connection.execute("SELECT kind FROM events")]
    finally:
        reopened.close()
    assert "witness_unreachable" not in kinds


def test_an_unreachable_witness_allows_start_and_raises_attention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing witness allows the hub to start, journals the gap and raises attention."""
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    database = tmp_path / "hub.db"
    EventStore(database).close()
    started: list[bool] = []
    assert _start(database, tmp_path / "missing-witness", started) == 0
    assert started == [True]
    reopened = EventStore(database)
    try:
        row = reopened.storage.connection.execute(
            "SELECT kind, payload FROM events WHERE kind = 'witness_unreachable'"
        ).fetchone()
    finally:
        reopened.close()
    assert row is not None
    assert json.loads(row[1])["head_seq"] == 0
    with closing(sqlite3.connect(default_attention_store())) as connection:
        alert = connection.execute(
            "SELECT kind, state FROM alerts WHERE key = 'witness_unreachable'"
        ).fetchone()
    assert alert == ("stale_data", "open")


def test_a_reached_witness_that_is_not_newer_lets_the_hub_start(tmp_path: Path) -> None:
    """An empty witness and a same-instance receipt at the head both allow startup."""
    database = tmp_path / "hub.db"
    store = EventStore(database)
    try:
        record = read_journal_instance(store.storage.connection)
        assert record is not None
        instance = record.instance
    finally:
        store.close()
    empty = tmp_path / "empty-witness"
    empty.mkdir()
    started: list[bool] = []
    assert _start(database, empty, started) == 0
    same = tmp_path / "same-witness"
    same.mkdir()
    (same / "receipt.json").write_text(
        json.dumps({"root": "abc", "seq": 0, "journal_instance": instance}),
        encoding="utf-8",
    )
    assert _start(database, same, started) == 0
    other = tmp_path / "other-witness"
    other.mkdir()
    (other / "receipt.json").write_text(
        json.dumps({"root": "abc", "seq": 9, "journal_instance": "other-instance"}),
        encoding="utf-8",
    )
    assert _start(database, other, started) == 0
    assert started == [True, True, True]


def test_a_store_without_an_instance_still_records_an_unreachable_witness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A journal that has not recorded an instance journals an empty instance name."""
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    database = tmp_path / "hub.db"

    def open_store(
        path: str,
        key_file: str | Path | None = None,
        aef_outbox_kinds: Iterable[str] = (),
    ) -> EventStore:
        store = EventStore(path, key_file=key_file, aef_outbox_kinds=aef_outbox_kinds)
        store.storage.connection.execute(
            "UPDATE store_format SET journal_instance = NULL WHERE id = 1"
        )
        store.storage.connection.commit()
        return store

    from synapse_channel.cli import build_parser

    args = build_parser().parse_args(
        ["hub", "--db", str(database), "--witness", str(tmp_path / "absent"), "--identity-pins", ""]
    )
    started: list[bool] = []
    assert _cmd_hub(args, runner=_runner(started), store_factory=open_store) == 0
    reopened = EventStore(database)
    try:
        payload = json.loads(
            reopened.storage.connection.execute(
                "SELECT payload FROM events WHERE kind = 'witness_unreachable'"
            ).fetchone()[0]
        )
    finally:
        reopened.close()
    assert payload["journal_instance"] == ""


def test_a_second_snapshot_replaces_the_first_and_an_unset_instance_is_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replacing a snapshot unlinks the previous file, and a missing instance is empty."""
    database = tmp_path / "hub.db"
    EventStore(database).close()
    destination = tmp_path / "backup"
    create_backup(database, destination)
    create_backup(database, destination)
    monkeypatch.setattr(
        "synapse_channel.core.backup_manifest.read_journal_instance", lambda _connection: None
    )
    manifest = create_backup(database, destination)
    document = json.loads(manifest.read_text(encoding="utf-8"))
    assert document["journal_instance"] == ""


def test_witness_without_a_database_is_refused() -> None:
    """A witness path with no journal cannot be compared, and no witness is a no-op."""
    from synapse_channel.cli import build_parser

    absent = build_parser().parse_args(["hub", "--witness", "witness-dir", "--identity-pins", ""])
    assert _cmd_hub(absent, runner=_runner([])) == 2
    plain = build_parser().parse_args(["hub"])
    started: list[bool] = []
    assert _cmd_hub(plain, runner=_runner(started)) == 0
    assert started == [True]


def test_filesystem_witness_reports_each_unusable_receipt(tmp_path: Path) -> None:
    """A witness file that is not a receipt cannot be reached."""
    assert read_filesystem_witness(tmp_path / "missing").reachable is False
    plain = tmp_path / "file"
    plain.write_text("x", encoding="utf-8")
    assert read_filesystem_witness(plain).reachable is False
    broken = tmp_path / "broken"
    broken.mkdir()
    (broken / "receipt.json").write_text("{", encoding="utf-8")
    assert read_filesystem_witness(broken).reachable is False
    listed = tmp_path / "listed"
    listed.mkdir()
    (listed / "receipt.json").write_text("[]", encoding="utf-8")
    assert read_filesystem_witness(listed).reachable is False
    bad_seq = tmp_path / "bad-seq"
    bad_seq.mkdir()
    (bad_seq / "receipt.json").write_text(
        json.dumps({"root": "abc", "seq": True, "journal_instance": "j"}),
        encoding="utf-8",
    )
    assert read_filesystem_witness(bad_seq).reachable is False
    negative = tmp_path / "negative"
    negative.mkdir()
    (negative / "receipt.json").write_text(
        json.dumps({"root": "abc", "seq": -1, "journal_instance": "j"}),
        encoding="utf-8",
    )
    assert read_filesystem_witness(negative).reachable is False
    nameless = tmp_path / "nameless"
    nameless.mkdir()
    (nameless / "receipt.json").write_text(json.dumps({"root": 1, "seq": 1}), encoding="utf-8")
    assert read_filesystem_witness(nameless).reachable is False
    held = WitnessView(
        reachable=True, receipt=WitnessReceipt(root="abc", seq=1, journal_instance="j")
    )
    assert held.receipt is not None and held.receipt.seq == 1
