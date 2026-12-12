# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — crash-ordering durability tests for Merkle checkpoints
"""Merkle checkpoints must never advance ahead of durable event-store storage.

The WAL event store commits ordinary appends at ``synchronous=NORMAL``, whereas
the external checkpoint database commits at ``synchronous=FULL``. Without a
durability barrier before folding and appending a checkpoint, power loss can
discard unsynced WAL frames while keeping the newer checkpoint, causing the
next startup to fail closed with :class:`AntiRollbackError`.
"""

from __future__ import annotations

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from synapse_channel.core.errors import error_code
from synapse_channel.core.hub_checkpoint import HubCheckpoint, open_checkpoint
from synapse_channel.core.journal import EventKind
from synapse_channel.core.merkle import build_root
from synapse_channel.core.merkle_checkpoint import (
    AntiRollbackError,
    CheckpointAnchorBlockedError,
    MerkleCheckpoint,
    MerkleCheckpointStore,
    checkpoint_path_for,
)
from synapse_channel.core.persistence import EventStore


def _simulate_wal_loss_copy(db: Path, ckpt: Path, target_dir: Path) -> tuple[Path, Path]:
    """Copy only main ``db`` (dropping ``-wal``/``-shm``) beside durable ``ckpt``."""
    target_dir.mkdir(parents=True, exist_ok=True)
    crashed_db = target_dir / db.name
    crashed_ckpt = target_dir / ckpt.name
    crashed_db.write_bytes(db.read_bytes())
    crashed_ckpt.write_bytes(ckpt.read_bytes())
    return crashed_db, crashed_ckpt


def test_live_checkpoint_startup_anchor_survives_wal_loss(tmp_path: Path) -> None:
    """Startup anchoring flushes WAL frames into the main DB before committing."""
    db = tmp_path / "hub.db"
    ckpt_path = checkpoint_path_for(db)
    store = EventStore(db)
    try:
        for seq in range(1, 6):
            store.append(EventKind.RECALL, {"actor": "alice", "seq": seq}, ts=float(seq))
        live = open_checkpoint(store, ckpt_path)
        try:
            latest = live.store.latest()
            assert latest is not None and latest.seq == 5
            crashed_db, crashed_ckpt = _simulate_wal_loss_copy(db, ckpt_path, tmp_path / "crash")
        finally:
            live.close()
    finally:
        store.close()

    with EventStore(crashed_db) as reopened, closing(MerkleCheckpointStore(crashed_ckpt)) as chain:
        assert reopened.max_seq() == 5
        chain.verify(reopened)


def test_live_checkpoint_periodic_and_shutdown_anchors_survive_wal_loss(tmp_path: Path) -> None:
    """Both passive periodic anchors and full shutdown anchors survive WAL loss."""
    db = tmp_path / "hub.db"
    ckpt_path = checkpoint_path_for(db)
    store = EventStore(db)
    try:
        live = open_checkpoint(store, ckpt_path)
        try:
            for seq in range(1, 6):
                store.append(EventKind.RECALL, {"actor": "alice", "seq": seq}, ts=float(seq))
            periodic = live.anchor(wait=False)
            assert periodic is not None and periodic.seq == 5
            db1, ckpt1 = _simulate_wal_loss_copy(db, ckpt_path, tmp_path / "crash_periodic")

            for seq in range(6, 11):
                store.append(EventKind.RECALL, {"actor": "bob", "seq": seq}, ts=float(seq))
            shutdown = live.anchor(wait=True)
            assert shutdown is not None and shutdown.seq == 10
            db2, ckpt2 = _simulate_wal_loss_copy(db, ckpt_path, tmp_path / "crash_shutdown")
        finally:
            live.close()
    finally:
        store.close()

    with EventStore(db1) as s1, closing(MerkleCheckpointStore(ckpt1)) as c1:
        assert s1.max_seq() == 5
        c1.verify(s1)
    with EventStore(db2) as s2, closing(MerkleCheckpointStore(ckpt2)) as c2:
        assert s2.max_seq() == 10
        c2.verify(s2)


def test_blocked_reader_defers_live_anchor_without_advancing_past_unsynced_wal(
    tmp_path: Path,
) -> None:
    """A reader pinning an older WAL snapshot defers anchoring instead of outrunning disk."""
    db = tmp_path / "hub.db"
    ckpt_path = checkpoint_path_for(db)
    store = EventStore(db)
    reader = sqlite3.connect(str(db))
    try:
        live = open_checkpoint(store, ckpt_path)
        try:
            reader.execute("BEGIN")
            assert reader.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()[0] == 0

            for seq in range(1, 6):
                store.append(EventKind.RECALL, {"actor": "alice", "seq": seq}, ts=float(seq))

            # PASSIVE returns (busy=0, log>0, checkpointed<log): must defer cleanly.
            deferred = live.anchor(wait=False)
            assert deferred is not None and deferred.seq == 0
            latest = live.store.latest()
            assert latest is not None and latest.seq == 0

            # Releasing the reader allows the next tick to flush and advance to seq 5.
            reader.rollback()
            reader.close()
            advanced = live.anchor(wait=False)
            assert advanced is not None and advanced.seq == 5
            crashed_db, crashed_ckpt = _simulate_wal_loss_copy(db, ckpt_path, tmp_path / "crash")
        finally:
            live.close()
    finally:
        store.close()

    with EventStore(crashed_db) as reopened, closing(MerkleCheckpointStore(crashed_ckpt)) as chain:
        assert reopened.max_seq() == 5
        chain.verify(reopened)


def test_live_checkpoint_folds_strictly_through_durable_tip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Events appended after the durability barrier are never folded past durable_tip."""
    db = tmp_path / "hub.db"
    ckpt_path = checkpoint_path_for(db)
    store = EventStore(db)
    try:
        live = open_checkpoint(store, ckpt_path)
        try:
            for seq in range(1, 5):
                store.append(EventKind.RECALL, {"actor": "alice", "seq": seq}, ts=float(seq))
            real_sync = store.sync_durable_tip

            def bounded_sync(*, wait: bool = True) -> int | None:
                flushed = real_sync(wait=wait)
                assert flushed == 4
                return 3

            monkeypatch.setattr(store, "sync_durable_tip", bounded_sync)
            partial = live.anchor(wait=True)
            assert partial is not None
            assert partial.seq == 3
            assert partial.root == build_root(store.read_all(), through_seq=3).root

            monkeypatch.setattr(store, "sync_durable_tip", real_sync)
            full = live.anchor(wait=True)
            assert full is not None
            assert full.seq == 4
            assert full.root == build_root(store.read_all()).root
        finally:
            live.close()
    finally:
        store.close()


def test_offline_anchor_syncs_wal_bounds_fold_and_raises_distinct_error_when_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Offline anchor flushes WAL, bounds root, and raises CheckpointAnchorBlockedError."""
    db = tmp_path / "hub.db"
    ckpt_path = checkpoint_path_for(db)
    store = EventStore(db)
    try:
        # Open reader snapshot BEFORE appending so its WAL read mark stays behind new frames.
        reader = sqlite3.connect(str(db))
        try:
            reader.execute("BEGIN")
            assert reader.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()[0] == 0
            for seq in range(1, 6):
                store.append(EventKind.RECALL, {"actor": "alice", "seq": seq}, ts=float(seq))
            store._conn.execute("PRAGMA busy_timeout=20")
            with closing(MerkleCheckpointStore(ckpt_path)) as chain:
                with pytest.raises(
                    CheckpointAnchorBlockedError, match="WAL checkpoint"
                ) as exc_info:
                    chain.anchor(store)
                assert not isinstance(exc_info.value, AntiRollbackError)
                assert error_code(exc_info.value) == "checkpoint_anchor_blocked"
                assert chain.latest() is None
            store._conn.execute("PRAGMA busy_timeout=5000")
        finally:
            reader.rollback()
            reader.close()

        # Bounded TOCTOU check: sync_durable_tip returning 3 anchors seq 3 and root(3).
        real_sync = store.sync_durable_tip
        monkeypatch.setattr(store, "sync_durable_tip", lambda *, wait=True: 3)
        with closing(MerkleCheckpointStore(ckpt_path)) as chain:
            anchored_3 = chain.anchor(store)
            assert anchored_3.seq == 3
            assert anchored_3.root == build_root(store.read_all(), through_seq=3).root

        # Unblocked real sync survives WAL loss at seq 5.
        monkeypatch.setattr(store, "sync_durable_tip", real_sync)
        with closing(MerkleCheckpointStore(ckpt_path)) as chain:
            anchored_5 = chain.anchor(store)
            assert anchored_5.seq == 5
            crashed_db, crashed_ckpt = _simulate_wal_loss_copy(db, ckpt_path, tmp_path / "crash")
    finally:
        store.close()

    with EventStore(crashed_db) as reopened, closing(MerkleCheckpointStore(crashed_ckpt)) as chain:
        assert reopened.max_seq() == 5
        chain.verify(reopened)


def test_sync_durable_tip_sets_full_sync_restores_normal_and_supports_memory(
    tmp_path: Path,
) -> None:
    """``sync_durable_tip`` enforces FULL sync around WAL checkpoint and handles ``:memory:``."""
    with EventStore(":memory:") as mem:
        mem.append(EventKind.RECALL, {"actor": "alice", "seq": 1}, ts=1.0)
        assert mem.sync_durable_tip(wait=True) == 1
        assert mem.sync_durable_tip(wait=False) == 1

    db = tmp_path / "hub.db"
    executed: list[str] = []

    class _SpyConnection:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self._inner = inner

        def execute(self, sql: str, *args: Any, **kwargs: Any) -> Any:
            executed.append(sql)
            return self._inner.execute(sql, *args, **kwargs)

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

    with EventStore(db) as store:
        store.append(EventKind.RECALL, {"actor": "alice", "seq": 1}, ts=1.0)
        real_conn = store.storage.connection
        store.storage.connection = _SpyConnection(real_conn)
        try:
            assert store.sync_durable_tip(wait=True) == 1
        finally:
            store.storage.connection = real_conn

    full_idx = executed.index("PRAGMA synchronous=FULL")
    ckpt_idx = executed.index("PRAGMA wal_checkpoint(FULL)")
    norm_idx = executed.index("PRAGMA synchronous=NORMAL")
    assert full_idx < ckpt_idx < norm_idx


def test_checkpoint_store_explicitly_enforces_synchronous_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Opening ``MerkleCheckpointStore`` explicitly sets ``PRAGMA synchronous=FULL``."""
    executed: list[str] = []
    real_connect = sqlite3.connect

    class _SpyConnection:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self._inner = inner

        def execute(self, sql: str, *args: Any, **kwargs: Any) -> Any:
            executed.append(sql)
            return self._inner.execute(sql, *args, **kwargs)

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

    def spy_connect(*args: Any, **kwargs: Any) -> Any:
        conn = real_connect(*args, **kwargs)
        conn.execute("PRAGMA synchronous=NORMAL")
        return _SpyConnection(conn)

    monkeypatch.setattr("synapse_channel.core.merkle_checkpoint.sqlite3.connect", spy_connect)
    ckpt = MerkleCheckpointStore(tmp_path / "ckpt.db")
    try:
        assert "PRAGMA synchronous=FULL" in executed
        assert ckpt._conn.execute("PRAGMA synchronous").fetchone()[0] == 2
    finally:
        ckpt.close()


def test_live_anchor_skips_sync_when_idle_and_hub_loop_uses_passive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Idle ticks skip WAL syncs; periodic loop uses wait=False and close uses wait=True."""
    db = tmp_path / "hub.db"
    ckpt_path = checkpoint_path_for(db)
    with EventStore(db) as store:
        store.append(EventKind.RECALL, {"actor": "alice", "seq": 1}, ts=1.0)
        live = open_checkpoint(store, ckpt_path)
        sync_calls: list[bool] = []
        real_sync = store.sync_durable_tip

        def spy_sync(*, wait: bool = True) -> int | None:
            sync_calls.append(wait)
            return real_sync(wait=wait)

        monkeypatch.setattr(store, "sync_durable_tip", spy_sync)
        # Idle tick: nothing appended since startup anchor -> zero WAL syncs.
        idle_result = live.anchor(wait=False)
        assert idle_result is not None and idle_result.seq == 1
        assert sync_calls == []
        live.close()

    # Empty pragma result returns None cleanly (fail-safe deferral).
    class _EmptyPragmaCursor:
        def fetchone(self) -> None:
            return None

    class _EmptyPragmaConnection:
        def __init__(self, inner: sqlite3.Connection) -> None:
            self._inner = inner

        def execute(self, sql: str, *args: Any, **kwargs: Any) -> Any:
            if sql.startswith("PRAGMA wal_checkpoint("):
                return _EmptyPragmaCursor()
            return self._inner.execute(sql, *args, **kwargs)

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

    with EventStore(db) as store:
        real_conn = store.storage.connection
        store.storage.connection = _EmptyPragmaConnection(real_conn)
        try:
            assert store.sync_durable_tip(wait=False) is None
        finally:
            store.storage.connection = real_conn

    # Verify HubCheckpoint.anchor_loop calls wait=False while close() calls wait=True.
    anchor_waits: list[bool] = []

    with EventStore(db) as store:
        active = open_checkpoint(store, ckpt_path)
        real_anchor = active.anchor

        def record_anchor(*, wait: bool = True) -> MerkleCheckpoint | None:
            anchor_waits.append(wait)
            result = real_anchor(wait=wait)
            if not wait:
                raise asyncio.CancelledError
            return result

        monkeypatch.setattr(active, "anchor", record_anchor)
        hub_ckpt = HubCheckpoint(path=ckpt_path, live=active, interval=0.001)

        async def _run_once() -> None:
            with pytest.raises(asyncio.CancelledError):
                await hub_ckpt.anchor_loop(active)

        try:
            asyncio.run(_run_once())
        finally:
            hub_ckpt.close()
        assert anchor_waits == [False, True]
