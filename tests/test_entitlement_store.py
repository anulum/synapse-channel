# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — owner-local entitlement persistence tests
"""Verify durable append, replay refusal and private SQLite custody."""

from __future__ import annotations

import json
import os
import sqlite3
from collections import UserString
from contextlib import closing
from enum import Enum
from pathlib import Path

import pytest

from synapse_channel.cli import main
from synapse_channel.core.allowance_ledger import bound_allowance_accounts
from synapse_channel.core.entitlement_store import (
    EntitlementStoreError,
    append_event,
    default_entitlement_store,
    open_entitlement_store,
    read_events,
)


def _account() -> dict[str, object]:
    return {
        "event_id": "account-record-1",
        "kind": "account",
        "recorded_at": "2026-09-19T10:00:00Z",
        "source": "operator:owner",
        "confidence": "operator",
        "account_id": "opaque-1",
        "label": "Private account",
        "status": "active",
    }


def test_private_durable_record_and_duplicate_replay(tmp_path: Path) -> None:
    path = tmp_path / "private" / "ledger.sqlite3"
    assert read_events(path) == ()
    assert bound_allowance_accounts(path) == {}
    assert not path.exists()
    assert append_event(path, _account()) is True
    assert append_event(path, _account()) is False
    assert read_events(path) == (_account(),)
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o600
        assert path.parent.stat().st_mode & 0o777 == 0o700
    changed = {**_account(), "label": "Other private account"}
    with pytest.raises(EntitlementStoreError, match="different content"):
        append_event(path, changed)


def test_version_mismatch_and_unversioned_file_fail_closed(tmp_path: Path) -> None:
    path = tmp_path / "private" / "ledger.sqlite3"
    append_event(path, _account())
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("PRAGMA user_version=2")
    with pytest.raises(EntitlementStoreError, match="unsupported.*version"):
        read_events(path)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("PRAGMA user_version=0")
    with pytest.raises(EntitlementStoreError, match="unversioned"):
        read_events(path)


def test_corrupt_record_and_restricted_path_fail_closed(tmp_path: Path) -> None:
    path = tmp_path / "private" / "ledger.sqlite3"
    append_event(path, _account())
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("UPDATE events SET payload='not-json'")
    with pytest.raises(EntitlementStoreError, match="corrupt"):
        read_events(path)
    if os.name == "posix":
        path.chmod(0o644)
        with pytest.raises(EntitlementStoreError, match="owner-only"):
            read_events(path)


def test_symlink_store_refused(tmp_path: Path) -> None:
    real = tmp_path / "real"
    real.mkdir(mode=0o700)
    path = real / "ledger.sqlite3"
    append_event(path, _account())
    alias = real / "alias.sqlite3"
    alias.symlink_to(path)
    with pytest.raises(EntitlementStoreError, match="symlink"):
        append_event(alias, _account())


def test_private_directory_and_corrupt_database_are_refused(tmp_path: Path) -> None:
    private = tmp_path / "private"
    private.mkdir(mode=0o700)
    alias = tmp_path / "alias"
    alias.symlink_to(private, target_is_directory=True)
    with pytest.raises(EntitlementStoreError, match="symlink"):
        append_event(alias / "ledger.sqlite3", _account())
    if os.name == "posix":
        private.chmod(0o755)
        with pytest.raises(EntitlementStoreError, match="owner-only"):
            append_event(private / "ledger.sqlite3", _account())
        private.chmod(0o700)
    path = private / "ledger.sqlite3"
    path.write_bytes(b"not a SQLite database")
    path.chmod(0o600)
    with pytest.raises(EntitlementStoreError, match="cannot open"):
        read_events(path)


def test_read_refuses_an_inaccessible_private_directory(tmp_path: Path) -> None:
    """Refuse a read through a path the owner ledger cannot use as a directory."""
    path = tmp_path / "private" / "entitlements.sqlite3"
    path.parent.write_text("existing local file", encoding="utf-8")

    with pytest.raises(EntitlementStoreError, match="entitlement directory"):
        open_entitlement_store(path, read_only=True)

    assert path.parent.read_text(encoding="utf-8") == "existing local file"


def test_invalid_event_does_not_create_store(tmp_path: Path) -> None:
    path = tmp_path / "private" / "ledger.sqlite3"
    with pytest.raises(EntitlementStoreError, match="status"):
        append_event(path, {**_account(), "status": "unknown"})
    assert not path.exists()


def test_default_store_is_private_and_independent_of_shared_syn_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("SYN_HOME", str(tmp_path / "shared-synapse"))
    path = default_entitlement_store()
    assert state in path.parents
    assert "shared-synapse" not in str(path)
    assert append_event(path, _account())
    assert read_events(path) == (_account(),)
    if os.name == "posix":
        assert path.parent.stat().st_mode & 0o777 == 0o700
        assert path.parent.parent.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("metadata_only", [False, True])
def test_corrupt_domain_record_cannot_be_replayed_as_valid(
    tmp_path: Path, metadata_only: bool
) -> None:
    """Reject incomplete events even when their indexed fields agree."""
    path = tmp_path / "private" / "ledger.sqlite3"
    append_event(path, _account())
    with closing(sqlite3.connect(path)) as connection, connection:
        event = _account()
        body = {k: event[k] for k in ("event_id", "recorded_at")} if metadata_only else {}
        connection.execute("UPDATE events SET payload=?", (json.dumps(body),))
    with pytest.raises(EntitlementStoreError, match="stored entitlement event is invalid"):
        append_event(path, _account())


def test_non_object_record_and_missing_table_fail_closed(tmp_path: Path) -> None:
    path = tmp_path / "private" / "ledger.sqlite3"
    append_event(path, _account())
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("UPDATE events SET payload='42'")
    with pytest.raises(EntitlementStoreError, match="JSON object"):
        read_events(path)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("DROP TABLE events")
    with pytest.raises(EntitlementStoreError, match="cannot append"):
        append_event(path, _account())
    with pytest.raises(EntitlementStoreError, match="records are corrupt"):
        read_events(path)


def test_missing_parent_and_store_symlink_fail_closed(tmp_path: Path) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    with pytest.raises(EntitlementStoreError, match="cannot create private entitlement home"):
        append_event(blocker / "deep" / "private" / "ledger.sqlite3", _account())
    actual = tmp_path / "actual"
    append_event(actual / "ledger.sqlite3", _account())
    alias = actual / "alias.sqlite3"
    alias.symlink_to(actual / "ledger.sqlite3")
    with pytest.raises(EntitlementStoreError, match="symlink"):
        read_events(alias)


@pytest.mark.parametrize(
    "damage",
    ["id", "time", "duplicate", "blob", "null-id"],
)
def test_inconsistent_event_refuses_every_ledger_path(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], damage: str
) -> None:
    """A valid SQLite file can still disagree with its immutable event body."""
    path = tmp_path / "private" / "ledger.sqlite3"
    account = _account()
    assert append_event(path, account)
    second = {**account, "event_id": "a2", "account_id": "second"}
    assert append_event(path, second)
    with closing(sqlite3.connect(path)) as connection, connection:
        if damage == "id":
            connection.execute("UPDATE events SET event_id='renamed' WHERE event_id='a2'")
        elif damage == "time":
            connection.execute(
                "UPDATE events SET recorded_at='2026-09-19T08:00:00Z' WHERE event_id='a2'"
            )
        elif damage == "duplicate":
            payload = json.dumps(second).replace(
                '"event_id":', r'"event\u005fid":"other","event_id":'
            )
            connection.execute("UPDATE events SET payload=? WHERE event_id='a2'", (payload,))
        elif damage == "blob":
            connection.execute(
                "UPDATE events SET payload=CAST(payload AS BLOB) WHERE event_id='a2'"
            )
        else:
            connection.execute("UPDATE events SET event_id=NULL WHERE event_id='a2'")
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
    before = path.read_bytes()

    with pytest.raises(EntitlementStoreError):
        read_events(path)
    with pytest.raises(EntitlementStoreError):
        bound_allowance_accounts(path, include_unbound=True)
    with pytest.raises(EntitlementStoreError):
        append_event(path, account)
    with pytest.raises(EntitlementStoreError):
        append_event(path, {**account, "event_id": "a3", "account_id": "third"})
    for command in ("history", "show"):
        assert main(["entitlements", command, "--store", str(path)]) == 2
        output = capsys.readouterr()
        assert output.out == ""
        assert "entitlements:" in output.err
        assert "Private account" not in output.err
    assert path.read_bytes() == before


def test_record_rejects_duplicate_fields_before_creating_a_ledger(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Do not let a repeated field silently choose the identity of a new event."""
    path = tmp_path / "private" / "ledger.sqlite3"
    source = tmp_path / "account.json"
    document = json.dumps(_account()).replace('"event_id":', '"event_id":"other","event_id":')
    source.write_text(document, encoding="utf-8")
    source.chmod(0o600)
    result = main(["entitlements", "record", "--file", str(source), "--store", str(path)])
    output = capsys.readouterr()
    assert result == 2
    assert output.out == ""
    assert "duplicate JSON field" in output.err
    assert not path.parent.exists()


def test_index_and_replay_use_the_serialized_event_id(tmp_path: Path) -> None:
    """String enums serialize by value even when their display name differs."""

    EventId = Enum("EventId", {"ACCOUNT": "account-record-1"}, type=str)
    assert str(EventId.ACCOUNT) != EventId.ACCOUNT.value
    path = tmp_path / "private" / "ledger.sqlite3"
    assert append_event(path, {**_account(), "event_id": EventId.ACCOUNT})
    assert read_events(path) == (_account(),)
    assert append_event(path, _account()) is False
    assert append_event(path, {**_account(), "event_id": EventId.ACCOUNT}) is False
    assert read_events(path) == (_account(),)


def test_unencodable_pool_metadata_leaves_the_account_intact(tmp_path: Path) -> None:
    """A string-like Python key can pass lookup and still be invalid as a JSON key."""
    path = tmp_path / "private" / "ledger.sqlite3"
    assert append_event(path, _account())
    pool = {
        "kind": "pool",
        "event_id": "pool-1",
        "account_id": "opaque-1",
        "recorded_at": "2026-09-19T10:01:00Z",
        "source": "operator",
        "confidence": "operator",
        "pool_id": "compute",
        "unit": "gpu_seconds",
        "resource_kind": "gpu_time",
        "capabilities": ["cuda"],
        "eligible_projects": ["P"],
        "data_classes": ["internal"],
    }
    idle = {"amount_per_hour": "0.4", UserString("currency"): "USD"}
    before = path.read_bytes()
    with pytest.raises(EntitlementStoreError, match="event is not finite JSON"):
        append_event(path, {**pool, "idle_cost": idle})
    assert path.read_bytes() == before
    assert read_events(path) == (_account(),)
    assert append_event(path, {**pool, "idle_cost": {str(k): v for k, v in idle.items()}})
