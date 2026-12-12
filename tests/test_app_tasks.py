# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — private human app task lifecycle tests
"""Exercise durable offer, return, refusal, expiry and usage corrections."""

from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import re
import shlex
import sqlite3
import threading
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from cli_e2e_helpers import run_cli
from synapse_channel.core.app_tasks import (
    VERSION_1_TO_2_MIGRATION,
    AppTaskError,
    advance,
    attach,
    correct_usage,
    get,
    history,
    offer,
    verify,
)
from synapse_channel.core.entitlement_store import append_event

# Version 1 exactly as the development build between releases 0.99.26 and 0.99.27
# created it; that build reports itself as 0.99.26, and no published release wrote it.
_VERSION_1_LAYOUT = (
    "CREATE TABLE tasks (task_id TEXT PRIMARY KEY, state TEXT NOT NULL, "
    "bundle TEXT NOT NULL, allowance TEXT NOT NULL, result TEXT, usage TEXT, "
    "created_at TEXT NOT NULL, updated_at TEXT NOT NULL);"
    "CREATE TABLE events (event_id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "task_id TEXT NOT NULL REFERENCES tasks(task_id), action TEXT NOT NULL, "
    "at TEXT NOT NULL, detail TEXT NOT NULL);"
    "PRAGMA user_version=1;"
)


def _at() -> datetime:
    return datetime(2026, 9, 22, 22, 0, tzinfo=UTC)


def _ledger(path: Path, at: datetime) -> None:
    common = {
        "recorded_at": (at - timedelta(hours=1)).isoformat(),
        "source": "operator:owner",
        "confidence": "operator",
    }
    for event in (
        {
            **common,
            "event_id": "a1",
            "kind": "account",
            "account_id": "a1",
            "label": "Private",
            "status": "active",
        },
        {
            **common,
            "event_id": "p1",
            "kind": "pool",
            "pool_id": "p1",
            "account_id": "a1",
            "unit": "tasks",
        },
        {
            **common,
            "event_id": "w1",
            "kind": "window",
            "window_id": "w1",
            "pool_id": "p1",
            "starts_at": (at - timedelta(days=1)).isoformat(),
            "ends_at": (at + timedelta(days=1)).isoformat(),
            "grant": "5",
            "unit": "tasks",
            "price_revision": "unknown",
        },
    ):
        assert append_event(path, event)


def _bundle(task_id: str, at: datetime, *, seconds: int = 600) -> dict[str, object]:
    return {
        "task_id": task_id,
        "prompt": "Ask the app to produce a reviewed answer.",
        "input": {"question": "Which source?"},
        "window_id": "w1",
        "expires_at": (at + timedelta(seconds=seconds)).isoformat(),
        "verifier": {"field": "reviewed", "equals": True},
    }


def _result(task_id: str, reviewed: bool = True) -> dict[str, object]:
    return {
        "task_id": task_id,
        "payload": {"reviewed": reviewed, "answer": "Untrusted result text"},
        "provenance": "operator:manual-app-upload",
        "usage": {"amount": "1", "measurement": "manual"},
    }


def test_full_lifecycle_and_duplicate_wrong_task_controls(tmp_path: Path) -> None:
    at = _at()
    ledger = tmp_path / "ledger" / "ledger.sqlite3"
    _ledger(ledger, at)
    store = tmp_path / "queue" / "queue.sqlite3"
    first = offer(store, _bundle("task-a", at), ledger=ledger, now=at)
    assert first["state"] == "offered"
    assert first["allowance"]["source"] == "operator:owner"
    assert first["allowance"]["source_age_seconds"] == 3600
    assert offer(store, _bundle("task-a", at), ledger=ledger, now=at)["state"] == "offered"
    with pytest.raises(AppTaskError, match="different bundle"):
        offer(store, {**_bundle("task-a", at), "prompt": "changed"}, ledger=ledger, now=at)
    assert advance(store, "task-a", "accept", now=at)["state"] == "accepted"
    assert advance(store, "task-a", "start", now=at)["state"] == "running"
    with pytest.raises(AppTaskError, match="exactly its task"):
        attach(store, "task-a", _result("task-b"), now=at)
    bad = _result("task-a", reviewed=False)
    assert attach(store, "task-a", bad, now=at)["state"] == "result_attached"
    assert attach(store, "task-a", bad, now=at)["state"] == "result_attached"
    with pytest.raises(AppTaskError, match="cannot attach"):
        attach(store, "task-a", _result("task-a"), now=at)
    with pytest.raises(AppTaskError, match="verifier did not pass"):
        verify(store, "task-a", now=at)
    assert get(store, "task-a", now=at)["state"] == "result_attached"
    assert advance(store, "task-a", "cancel", now=at)["state"] == "cancelled"
    with pytest.raises(AppTaskError, match="cannot verify"):
        verify(store, "task-a", now=at)
    assert os.stat(store).st_mode & 0o777 == 0o600
    assert os.stat(store.parent).st_mode & 0o777 == 0o700


def test_verified_result_manual_correction_and_expiry(tmp_path: Path) -> None:
    at = _at()
    ledger = tmp_path / "ledger" / "ledger.sqlite3"
    _ledger(ledger, at)
    store = tmp_path / "queue" / "queue.sqlite3"
    offer(store, _bundle("done", at), ledger=ledger, now=at)
    advance(store, "done", "accept", now=at)
    advance(store, "done", "start", now=at)
    attach(store, "done", _result("done"), now=at)
    assert verify(store, "done", now=at)["state"] == "verified"
    amended = correct_usage(store, "done", "2.5", "receipt correction", now=at)
    assert amended["usage"]["amount"] == "2.5"
    assert amended["usage"]["measurement"] == "manual"
    assert amended["result"]["usage"]["amount"] == "1"
    attach_event = next(event for event in history(store, "done") if event["action"] == "attach")
    assert attach_event["detail"]["actor"] == "operator:cli"
    assert len(attach_event["detail"]["sha256"]) == 64
    with closing(sqlite3.connect(store)) as db, db:
        assert [r[0] for r in db.execute("SELECT action FROM events WHERE task_id='done'")] == [
            "offer",
            "accept",
            "start",
            "attach",
            "verify",
            "correct_usage",
        ]
    offer(store, _bundle("late", at, seconds=1), ledger=ledger, now=at)
    assert get(store, "late", now=at + timedelta(seconds=2))["state"] == "expired"
    assert (
        offer(store, _bundle("late", at, seconds=1), ledger=ledger, now=at + timedelta(days=2))[
            "state"
        ]
        == "expired"
    )
    with pytest.raises(AppTaskError, match="cannot accept"):
        advance(store, "late", "accept", now=at + timedelta(seconds=2))
    offer(store, _bundle("declined", at), ledger=ledger, now=at)
    assert advance(store, "declined", "decline", now=at)["state"] == "declined"


def test_store_refuses_symlink_and_wrong_version(tmp_path: Path) -> None:
    at = _at()
    ledger = tmp_path / "ledger" / "ledger.sqlite3"
    _ledger(ledger, at)
    store = tmp_path / "queue" / "queue.sqlite3"
    offer(store, _bundle("safe", at), ledger=ledger, now=at)
    alias = store.parent / "alias.sqlite3"
    alias.symlink_to(store)
    with pytest.raises(AppTaskError, match="symlink"):
        get(alias, "safe", now=at)
    with closing(sqlite3.connect(store)) as db, db:
        db.execute("PRAGMA user_version=3")
    with pytest.raises(AppTaskError, match="unsupported"):
        get(store, "safe", now=at)


def test_mcp_offer_binds_its_identity_through_result_attachment(tmp_path: Path) -> None:
    """A second MCP identity cannot take over a private task's result channel."""
    at = _at()
    ledger = tmp_path / "ledger" / "ledger.sqlite3"
    _ledger(ledger, at)
    store = tmp_path / "queue" / "queue.sqlite3"
    bundle = _bundle("bound", at)
    assert offer(store, bundle, ledger=ledger, actor="TEST/first", now=at)["offered_by"] == (
        "TEST/first"
    )
    assert offer(store, bundle, ledger=ledger, actor="TEST/first", now=at)["state"] == "offered"
    with pytest.raises(AppTaskError, match="another offerer"):
        offer(store, bundle, ledger=ledger, actor="TEST/second", now=at)
    advance(store, "bound", "accept", now=at)
    advance(store, "bound", "start", now=at)
    with pytest.raises(AppTaskError, match="only the task offerer"):
        attach(store, "bound", _result("bound"), actor="TEST/second", require_offerer=True, now=at)
    assert get(store, "bound", now=at)["state"] == "running"
    assert (
        attach(store, "bound", _result("bound"), actor="TEST/first", require_offerer=True, now=at)[
            "state"
        ]
        == "result_attached"
    )


def test_v1_task_store_migrates_with_legacy_operator_custody(tmp_path: Path) -> None:
    """Existing local tasks remain available without becoming MCP-owned."""
    at = _at()
    ledger = tmp_path / "ledger" / "ledger.sqlite3"
    _ledger(ledger, at)
    store = tmp_path / "queue" / "queue.sqlite3"
    offer(store, _bundle("legacy", at), ledger=ledger, now=at)
    with closing(sqlite3.connect(store)) as db, db:
        db.execute("ALTER TABLE tasks DROP COLUMN offered_by")
        db.execute("PRAGMA user_version=1")
    assert get(store, "legacy", now=at)["offered_by"] == "operator:legacy"
    with closing(sqlite3.connect(store)) as db, db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 2


def test_future_dated_allowance_is_not_offered(tmp_path: Path) -> None:
    at = _at()
    ledger = tmp_path / "ledger" / "ledger.sqlite3"
    _ledger(ledger, at + timedelta(hours=2))
    with pytest.raises(AppTaskError, match="dated in the future"):
        offer(tmp_path / "queue" / "queue.sqlite3", _bundle("future", at), ledger=ledger, now=at)


def test_offer_refuses_missing_allowance_and_expired_bundle(tmp_path: Path) -> None:
    at = _at()
    store = tmp_path / "queue" / "queue.sqlite3"
    with pytest.raises(AppTaskError, match="allowance window not found"):
        offer(store, _bundle("missing-ledger", at), ledger=tmp_path / "absent.db", now=at)
    with pytest.raises(AppTaskError, match="already expired"):
        offer(store, _bundle("expired", at, seconds=-1), now=at)
    with closing(sqlite3.connect(store)) as db, db:
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


def test_offer_refuses_corrupt_allowance_ledger_without_accepting_work(tmp_path: Path) -> None:
    at = _at()
    ledger = tmp_path / "corrupt.db"
    ledger.write_bytes(b"not a SQLite entitlement ledger")
    store = tmp_path / "queue.db"
    with pytest.raises(AppTaskError, match="allowance ledger unavailable"):
        offer(store, _bundle("corrupt-ledger", at), ledger=ledger, now=at)
    with closing(sqlite3.connect(store)) as db, db:
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


def test_app_task_rejects_unbounded_offer_and_result_identities(tmp_path: Path) -> None:
    at = _at()
    ledger = tmp_path / "ledger" / "ledger.sqlite3"
    _ledger(ledger, at)
    store = tmp_path / "queue" / "queue.sqlite3"
    with pytest.raises(AppTaskError, match="offer actor must be a bounded identity"):
        offer(store, _bundle("bound", at), ledger=ledger, actor=" ", now=at)
    offer(store, _bundle("bound", at), ledger=ledger, actor="operator:owner", now=at)
    advance(store, "bound", "accept", now=at)
    advance(store, "bound", "start", now=at)
    with pytest.raises(AppTaskError, match="result actor must be a bounded identity"):
        attach(store, "bound", _result("bound"), actor="x" * 129, now=at)
    assert get(store, "bound", now=at)["state"] == "running"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"task_id": "bad space"}, "bounded opaque id"),
        ({"prompt": "   "}, "prompt must be nonempty"),
        ({"input": []}, "input must be a JSON object"),
        ({"input": {"score": float("nan")}}, "finite JSON"),
        ({"input": {"payload": "x" * 1_048_576}}, "exceeds one MiB"),
        ({"verifier": {"field": "bad space", "equals": True}}, "verifier requires"),
        ({"verifier": {"field": "ok", "equals": []}}, "verifier requires"),
    ],
)
def test_offer_rejects_invalid_or_oversized_work_before_store_creation(
    tmp_path: Path, change: dict[str, object], message: str
) -> None:
    at = _at()
    store = tmp_path / "queue" / "queue.sqlite3"
    with pytest.raises(AppTaskError, match=message):
        offer(store, {**_bundle("bad", at), **change}, now=at)
    assert not store.exists()


def test_offer_refuses_incomplete_bundle_before_any_allowance_lookup(tmp_path: Path) -> None:
    at = _at()
    store = tmp_path / "queue.sqlite3"
    bundle = _bundle("incomplete", at)
    del bundle["verifier"]
    with pytest.raises(AppTaskError, match="bundle requires"):
        offer(store, bundle, ledger=tmp_path / "absent.db", now=at)
    assert not store.exists()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"payload": []}, "result requires"),
        ({"provenance": " "}, "result requires"),
        ({"usage": {"amount": "1", "measurement": "estimated"}}, "usage requires"),
        ({"usage": {"amount": "1"}}, "usage requires"),
    ],
)
def test_invalid_result_cannot_replace_running_task(
    tmp_path: Path, change: dict[str, object], message: str
) -> None:
    at = _at()
    ledger = tmp_path / "ledger" / "ledger.sqlite3"
    _ledger(ledger, at)
    store = tmp_path / "queue" / "queue.sqlite3"
    offer(store, _bundle("bound", at), ledger=ledger, now=at)
    advance(store, "bound", "accept", now=at)
    advance(store, "bound", "start", now=at)
    with pytest.raises(AppTaskError, match=message):
        attach(store, "bound", {**_result("bound"), **change}, now=at)
    assert get(store, "bound", now=at)["state"] == "running"


def test_unknown_transition_missing_task_and_unverified_correction_refuse(tmp_path: Path) -> None:
    at = _at()
    ledger = tmp_path / "ledger" / "ledger.sqlite3"
    _ledger(ledger, at)
    store = tmp_path / "queue" / "queue.sqlite3"
    offer(store, _bundle("bound", at), ledger=ledger, now=at)
    with pytest.raises(AppTaskError, match="unknown task transition"):
        advance(store, "bound", "erase", now=at)
    with pytest.raises(AppTaskError, match="task not found"):
        get(store, "absent", now=at)
    with pytest.raises(AppTaskError, match="verified task"):
        correct_usage(store, "bound", "1", "legitimate reason", now=at)
    with pytest.raises(AppTaskError, match="bounded reason"):
        correct_usage(store, "bound", "1", " ", now=at)
    assert get(store, "bound", now=at)["state"] == "offered"


def test_offer_refuses_an_unknown_or_closed_allowance_window(tmp_path: Path) -> None:
    """A window id the ledger lacks, or a window that has ended, accepts no work."""
    at = _at()
    ledger = tmp_path / "ledger" / "ledger.sqlite3"
    _ledger(ledger, at)
    store = tmp_path / "queue" / "queue.sqlite3"
    with pytest.raises(AppTaskError, match="^allowance window not found$"):
        offer(store, {**_bundle("unknown", at), "window_id": "w2"}, ledger=ledger, now=at)
    later = at + timedelta(days=2)
    with pytest.raises(AppTaskError, match="^allowance window is not currently usable$"):
        offer(store, _bundle("closed", later), ledger=ledger, now=later)
    with closing(sqlite3.connect(store)) as db, db:
        assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


def test_store_refuses_foreign_bytes_and_a_failed_integrity_check(tmp_path: Path) -> None:
    """A shared directory, a non-database file and a damaged task index all refuse the store."""
    at = _at()
    shared_dir = tmp_path / "shared"
    shared_dir.mkdir(mode=0o700)
    shared_dir.chmod(0o755)
    with pytest.raises(
        AppTaskError, match=r"app task directory: .* \(mode 755\); must be owner-only"
    ):
        get(shared_dir / "queue.sqlite3", "any", now=at)
    assert list(shared_dir.iterdir()) == []

    foreign_dir = tmp_path / "foreign"
    foreign_dir.mkdir(mode=0o700)
    foreign = foreign_dir / "queue.sqlite3"
    foreign.write_bytes(b"not an app task store " * 8)
    foreign.chmod(0o600)
    with pytest.raises(AppTaskError, match="^cannot open private app task store: file is not"):
        get(foreign, "any", now=at)

    ledger = tmp_path / "ledger" / "ledger.sqlite3"
    _ledger(ledger, at)
    store = tmp_path / "queue" / "queue.sqlite3"
    for index in range(3):
        offer(store, _bundle(f"task-{index}", at), ledger=ledger, now=at)
    with closing(sqlite3.connect(store)) as db, db:
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        (root,) = db.execute(
            "SELECT rootpage FROM sqlite_master WHERE name = 'sqlite_autoindex_tasks_1'"
        ).fetchone()
    db.close()
    damaged = bytearray(store.read_bytes())
    # Offset 3 of a b-tree page header is its cell count; an impossible count is
    # caught by PRAGMA quick_check while the file header still opens normally.
    offset = (root - 1) * page_size + 3
    damaged[offset : offset + 2] = b"\xff\xff"
    store.write_bytes(bytes(damaged))
    with pytest.raises(AppTaskError, match="^app task store integrity check failed$"):
        get(store, "task-1", now=at)


def test_expiry_refuses_a_task_that_vanishes_inside_the_transition(tmp_path: Path) -> None:
    """A store trigger that deletes the task during expiry cannot yield a stale row."""
    at = _at()
    ledger = tmp_path / "ledger" / "ledger.sqlite3"
    _ledger(ledger, at)
    store = tmp_path / "queue" / "queue.sqlite3"
    offer(store, _bundle("vanishing", at, seconds=60), ledger=ledger, now=at)
    with closing(sqlite3.connect(store)) as db, db:
        db.execute(
            "CREATE TRIGGER vanish AFTER INSERT ON events WHEN NEW.action = 'expire' BEGIN "
            "DELETE FROM events WHERE task_id = NEW.task_id; "
            "DELETE FROM tasks WHERE task_id = NEW.task_id; END"
        )
    db.close()
    with pytest.raises(AppTaskError, match="^task disappeared during expiry transition$"):
        get(store, "vanishing", now=at + timedelta(minutes=5))
    with closing(sqlite3.connect(store)) as db, db:
        assert db.execute("SELECT state FROM tasks WHERE task_id = 'vanishing'").fetchone() == (
            "offered",
        )
    db.close()


def _version_1_store(path: Path, at: datetime) -> None:
    """Leave a store as that development build left it, holding one offered task."""
    path.parent.mkdir(mode=0o700)
    with closing(sqlite3.connect(path)) as db:
        db.executescript(_VERSION_1_LAYOUT)
        bundle = json.dumps(_bundle("legacy", at), sort_keys=True, separators=(",", ":"))
        db.execute(
            "INSERT INTO tasks (task_id, state, bundle, allowance, created_at, updated_at) "
            "VALUES ('legacy', 'offered', ?, '{}', ?, ?)",
            (bundle, at.isoformat(), at.isoformat()),
        )
        db.execute(
            "INSERT INTO events (task_id, action, at, detail) VALUES ('legacy', 'offer', ?, '{}')",
            (at.isoformat(),),
        )
        db.commit()
    path.chmod(0o600)


def _documented_verification(store: Path) -> list[str]:
    """Return the guide's migration check as CLI arguments, pointed at ``store``."""
    guide = (Path(__file__).resolve().parents[1] / "docs" / "app-tasks.md").read_text(
        encoding="utf-8"
    )
    block = re.search(r"```bash\n(synapse verify-result migration .*?)\n```", guide, re.DOTALL)
    assert block is not None, "the guide shows how to verify a migrated queue"
    words = shlex.split(block.group(1).replace("\\\n", " "))
    words[words.index("--database") + 1] = str(store)
    return words[1:]


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_version_1_store_takes_the_declared_migration_and_verifies(
    tmp_path: Path,
) -> None:
    """The open migrates a real version 1 layout once; the verifier confirms the result."""
    at = _at()
    store = tmp_path / "queue" / "queue.sqlite3"
    _version_1_store(store, at)

    legacy = get(store, "legacy", now=at)
    assert (legacy["state"], legacy["offered_by"]) == ("offered", "operator:legacy")
    assert history(store, "legacy")[0]["action"] == "offer"

    with closing(sqlite3.connect(store)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 2
        assert db.execute("SELECT version FROM schema_migrations").fetchall() == [("app-tasks-2",)]
        assert db.execute("SELECT * FROM store_migration_attempts").fetchall() == [
            ("app-tasks-2", "app-tasks-2", "applied")
        ]
    documented = _documented_verification(store)
    assert documented[documented.index("--migration") + 1] == VERSION_1_TO_2_MIGRATION.identity
    assert (
        documented[documented.index("--schema-sha256") + 1]
        == VERSION_1_TO_2_MIGRATION.schema_sha256
    )
    verified = run_cli(*documented)
    assert verified.returncode == 0, verified.output
    assert json.loads(verified.stdout)["result"] == "verified"


def test_a_version_1_store_with_a_changed_layout_is_refused_unchanged(tmp_path: Path) -> None:
    """An operator's extra index is not a layout the migration was declared for."""
    at = _at()
    store = tmp_path / "queue" / "queue.sqlite3"
    _version_1_store(store, at)
    with closing(sqlite3.connect(store)) as db:
        db.execute("CREATE INDEX tasks_by_state ON tasks(state)")
        db.commit()
    before = _digest(store)

    with pytest.raises(
        AppTaskError, match="cannot migrate the app task store: .*base_schema_differs"
    ):
        get(store, "legacy", now=at)

    assert _digest(store) == before


def _open_concurrently(store: str, task_id: str, barrier: threading.Barrier) -> None:
    barrier.wait()
    history(Path(store), task_id)


def _concurrent(
    target: Callable[..., None], *argument_sets: tuple[object, ...]
) -> list[int | None]:
    """Start one spawned process per argument set behind a common barrier; return exit codes."""
    context = multiprocessing.get_context("spawn")
    barrier = context.Barrier(len(argument_sets))
    processes = [
        context.Process(target=target, args=(*arguments, barrier)) for arguments in argument_sets
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=60)
    return [process.exitcode for process in processes]


def test_concurrent_openers_of_a_version_1_store_both_succeed(tmp_path: Path) -> None:
    """Before the declared migration the second opener failed on a duplicate column."""
    at = _at()
    for round_number in range(3):
        store = tmp_path / f"queue-{round_number}" / "queue.sqlite3"
        _version_1_store(store, at)

        assert _concurrent(_open_concurrently, (str(store), "legacy"), (str(store), "legacy")) == [
            0,
            0,
        ]
        with closing(sqlite3.connect(store)) as db:
            assert db.execute("SELECT count(*) FROM store_migration_attempts").fetchone() == (1,)


def _offer_concurrently(
    store: str, ledger: str, task_id: str, at: str, barrier: threading.Barrier
) -> None:
    moment = datetime.fromisoformat(at)
    barrier.wait()
    offer(Path(store), _bundle(task_id, moment), ledger=Path(ledger), now=moment)


def test_concurrent_first_offers_create_the_store_once(tmp_path: Path) -> None:
    """Two first uses of a new store no longer collide on its tables."""
    at = _at()
    ledger = tmp_path / "ledger" / "ledger.sqlite3"
    _ledger(ledger, at)
    for round_number in range(3):
        store = tmp_path / f"queue-{round_number}" / "queue.sqlite3"
        arguments = [
            (str(store), str(ledger), f"first-{index}", at.isoformat()) for index in range(2)
        ]

        assert _concurrent(_offer_concurrently, *arguments) == [0, 0]
        assert [get(store, f"first-{index}", now=at)["state"] for index in range(2)] == [
            "offered",
            "offered",
        ]


def test_a_store_file_of_another_layout_at_version_0_is_refused_unchanged(tmp_path: Path) -> None:
    """A version 0 database that already holds tables is not taken over."""
    directory = tmp_path / "queue"
    directory.mkdir(mode=0o700)
    store = directory / "queue.sqlite3"
    with closing(sqlite3.connect(store)) as db:
        db.execute("CREATE TABLE notes (body TEXT)")
        db.commit()
    store.chmod(0o600)
    before = _digest(store)

    with pytest.raises(AppTaskError, match="^unsupported app task store version 0$"):
        get(store, "any", now=_at())

    assert _digest(store) == before


def test_an_empty_store_file_becomes_a_version_2_store(tmp_path: Path) -> None:
    """The file a racing first opener created, still empty, is completed, not refused."""
    at = _at()
    ledger = tmp_path / "ledger" / "ledger.sqlite3"
    _ledger(ledger, at)
    directory = tmp_path / "queue"
    directory.mkdir(mode=0o700)
    store = directory / "queue.sqlite3"
    store.touch(mode=0o600)

    offer(store, _bundle("first", at), ledger=ledger, now=at)

    with closing(sqlite3.connect(store)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 2


def test_overdepth_bundle_cannot_materialise_expiry(tmp_path: Path) -> None:
    """A refused bundle leaves its expired offer and transition history untouched."""
    now = _at()
    ledger = tmp_path / "ledger" / "ledger.sqlite3"
    _ledger(ledger, now)
    path = tmp_path / "queue" / "queue.sqlite3"
    offer(path, _bundle("deep", now, seconds=1), ledger=ledger, now=now)
    with closing(sqlite3.connect(path)) as db:
        events = "SELECT action, at, detail FROM events ORDER BY event_id"
        before = db.execute(events).fetchall()
        assert [row[0] for row in before] == ["offer"]
        original = db.execute("SELECT bundle FROM tasks").fetchone()[0]
        raw = original[:-1] + ',"note":' + "[" * 512 + "0" + "]" * 512 + "}"
        with db:
            db.execute("UPDATE tasks SET bundle=?", (raw,))
        with pytest.raises(json.JSONDecodeError, match="nested deeper than 512"):
            get(path, "deep", now=now + timedelta(seconds=2))
        assert db.execute("SELECT state,bundle FROM tasks").fetchone() == ("offered", raw)
        assert db.execute(events).fetchall() == before
