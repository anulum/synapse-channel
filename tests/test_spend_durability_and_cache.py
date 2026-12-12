# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — spend-ledger WAL durability, sidecar permissions and incremental fold cache
"""Verify WAL+FULL posture, owner-only sidecars, O(1) post-commit fold and failover truncation."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import threading
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from synapse_channel.core import spend_ledger as spend_ledger_mod
from synapse_channel.core import spend_ledger_storage as storage_mod
from synapse_channel.core.identity_keys import generate_signing_key, public_key_b64
from synapse_channel.core.spend_epoch import sign_owner_revocation
from synapse_channel.core.spend_ledger import SpendLedger, SpendLedgerError
from synapse_channel.core.spend_pool import PoolState, apply_event
from test_spend_ledger import OWNER, PEER, T0, _config, _ledger, _request, _settle
from test_spend_review_fixes import _open_handles, _restored_legacy_ledger


def test_wal_and_synchronous_full_hold_for_new_existing_and_migrated_ledgers(
    tmp_path: Path,
) -> None:
    """New, reopened and v1->v2 migrated ledgers all run in WAL mode with synchronous=FULL."""
    ledger = _ledger(tmp_path)
    with closing(ledger._connect()) as connection:
        assert str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
        assert int(connection.execute("PRAGMA synchronous").fetchone()[0]) == 2
    reopened = SpendLedger(ledger.path, owner_hub_id=OWNER)
    with closing(reopened._connect()) as connection:
        assert str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
        assert int(connection.execute("PRAGMA synchronous").fetchone()[0]) == 2

    legacy_path, _dump = _restored_legacy_ledger(tmp_path)
    migrated = SpendLedger(legacy_path, owner_hub_id=OWNER)
    with closing(migrated._connect()) as connection:
        assert int(connection.execute("PRAGMA user_version").fetchone()[0]) == 2
        assert str(connection.execute("PRAGMA journal_mode").fetchone()[0]).lower() == "wal"
        assert int(connection.execute("PRAGMA synchronous").fetchone()[0]) == 2


def test_refused_ledgers_stay_unchanged_before_wal_and_fail_closed_if_wal_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refused foreign/future ledgers are untouched; non-WAL pragma result fails closed."""
    home = tmp_path / "refused"
    home.mkdir(mode=0o700)
    foreign = home / "foreign.sqlite3"
    with closing(sqlite3.connect(foreign)) as connection, connection:
        connection.execute("CREATE TABLE other (x)")
    foreign.chmod(0o600)
    before = hashlib.sha256(foreign.read_bytes()).hexdigest()
    with pytest.raises(SpendLedgerError, match="unversioned"):
        SpendLedger(foreign, owner_hub_id=OWNER)
    assert hashlib.sha256(foreign.read_bytes()).hexdigest() == before
    assert not Path(f"{foreign}-wal").exists()
    assert not Path(f"{foreign}-shm").exists()
    assert _open_handles(foreign) == 0

    ledger = _ledger(tmp_path)

    class _NonWalConnection(sqlite3.Connection):
        """Keep the real ledger in rollback mode when startup requests WAL."""

        def execute(self, sql: str, /, *args: Any, **kwargs: Any) -> sqlite3.Cursor:
            """Use SQLite's own journal-mode result and normal cursor lifecycle."""
            if sql == "PRAGMA journal_mode=WAL":
                sql = "PRAGMA journal_mode=DELETE"
            return super().execute(sql, *args, **kwargs)

    real_connect = sqlite3.connect

    def rollback_connect(*args: Any, **kwargs: Any) -> sqlite3.Connection:
        """Open the actual file with rollback-only journal behavior."""
        return real_connect(*args, factory=_NonWalConnection, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", rollback_connect)
    with pytest.raises(SpendLedgerError, match="cannot enable WAL"):
        SpendLedger(ledger.path, owner_hub_id=OWNER)
    assert _open_handles(ledger.path) == 0


def test_wal_and_shm_sidecars_are_owner_only_and_chmod_or_symlink_errors_refuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Present -wal/-shm sidecars get 0o600; symlinks and chmod failures refuse the connection."""
    ledger = _ledger(tmp_path)
    # Keep one reader open so -wal and -shm persist on disk while inspecting permissions.
    with closing(sqlite3.connect(ledger.path)) as reader:
        reader.execute("SELECT COUNT(*) FROM events").fetchone()
        wal = Path(f"{ledger.path}-wal")
        shm = Path(f"{ledger.path}-shm")
        wal.touch()
        wal.chmod(0o644)
        shm.chmod(0o644)
        assert ledger.status("pool-a", now=T0)["pool_id"] == "pool-a"
        assert stat.S_IMODE(wal.stat().st_mode) == 0o600
        assert stat.S_IMODE(shm.stat().st_mode) == 0o600

        real_chmod = os.chmod

        def fail_wal_chmod(target: os.PathLike[str] | str, mode: int) -> None:
            if str(target).endswith("-wal"):
                raise PermissionError("chmod refused")
            real_chmod(target, mode)

        monkeypatch.setattr(os, "chmod", fail_wal_chmod)
        with pytest.raises(SpendLedgerError, match="chmod refused"):
            ledger.status("pool-a", now=T0)
        monkeypatch.setattr(os, "chmod", real_chmod)

    # Refuse symlinked -wal sidecar cleanly without following it.
    decoy = tmp_path / "decoy.txt"
    decoy.write_text("decoy", encoding="utf-8")
    decoy.chmod(0o644)
    wal_link = Path(f"{ledger.path}-wal")
    wal_link.symlink_to(decoy)
    with pytest.raises(SpendLedgerError, match="symlink"):
        ledger.status("pool-a", now=T0)
    assert stat.S_IMODE(decoy.stat().st_mode) == 0o644
    wal_link.unlink()

    # Transaction-time sidecar chmod failure (pre-COMMIT) rolls back and refuses cleanly.
    wal_path = Path(f"{ledger.path}-wal")

    def fail_on_tx_restrict(path: Path) -> None:
        raise PermissionError("tx sidecar chmod failed")

    with (
        patch.object(spend_ledger_mod, "restrict_wal_sidecars", side_effect=fail_on_tx_restrict),
        pytest.raises(SpendLedgerError, match="tx sidecar chmod failed"),
    ):
        ledger.reserve(PEER, _request(key="tx-fail"), now=T0)
    assert not wal_path.exists()
    # Rolled-back reservation must not exist in SQLite or in cache.
    assert ledger.status("pool-a", now=T0)["outstanding"] == "0"
    assert ledger.query(
        PEER,
        {
            "pool_id": "pool-a",
            "seat": "PROJ/alice",
            "task": "t1",
            "operation": "call-1",
            "key": "tx-fail",
        },
    ) == {"found": False}


def test_post_commit_sidecar_chmod_failure_evicts_cache_and_raises(
    tmp_path: Path,
) -> None:
    """A post-COMMIT sidecar chmod error still raises SpendLedgerError and invalidates cache."""
    ledger = _ledger(tmp_path)
    calls = [0]

    def fail_after_commit(path: Path) -> None:
        calls[0] += 1
        if calls[0] == 2:
            raise PermissionError("post-commit chmod failed")
        storage_mod.restrict_wal_sidecars(path)

    with (
        patch.object(spend_ledger_mod, "restrict_wal_sidecars", side_effect=fail_after_commit),
        pytest.raises(SpendLedgerError, match="post-commit chmod failed"),
    ):
        ledger.reserve(PEER, _request(key="post-commit-k"), now=T0)
    # COMMIT already landed; cache was invalidated so next read reflects SQLite truthfully.
    assert ledger.status("pool-a", now=T0)["outstanding"] == "11"


def test_steady_state_operations_avoid_event_replay_and_match_cold_reopen(tmp_path: Path) -> None:
    """Steady-state ops read zero historical event rows and match a cold reopen."""
    ledger = _ledger(
        tmp_path,
        hard_bound="1000",
        limits={"max_depth": 2, "max_agents": 100, "max_wall_seconds": 3600},
    )
    ledger.configure(_config(pool_id="pool-b", hard_bound="500", cause="second pool"), now=T0)
    events_calls = [0]
    orig_events = SpendLedger._events

    def spy_events(conn: sqlite3.Connection, pool_id: str) -> list[dict[str, Any]]:
        events_calls[0] += 1
        return orig_events(conn, pool_id)

    with patch.object(SpendLedger, "_events", side_effect=spy_events):
        rids: list[str] = []
        for idx in range(25):
            grant = ledger.reserve(
                PEER, _request(seat=f"PROJ/s{idx}", key=f"k{idx}", upper_bound="5"), now=T0
            )
            assert grant["admitted"] is True
            rids.append(str(grant["reservation_id"]))
        # Trigger a refusal too so refusal rows stay synchronized with cache counts.
        refused = ledger.reserve(PEER, _request(key="too-big", upper_bound="9999"), now=T0)
        assert refused["admitted"] is False
        # Idempotent retry hits operations without appending.
        assert (
            ledger.reserve(PEER, _request(seat="PROJ/s0", key="k0", upper_bound="5"), now=T0)[
                "admitted"
            ]
            is True
        )
        # Interleave writes on pool-b and confirm pool-a stays cached too.
        grant_b = ledger.reserve(
            PEER, _request(pool_id="pool-b", seat="PROJ/sb", key="kb1", upper_bound="10"), now=T0
        )
        assert grant_b["admitted"] is True
        # Settle, reconcile, status, peer_status and query on warm cache.
        assert ledger.settle(PEER, _settle(rids[0], amount="4", final=True), now=T0)["settled"]
        assert ledger.reconcile(
            {
                "pool_id": "pool-a",
                "reservation_id": rids[1],
                "amount": "2",
                "evidence_ref": "ev-1",
                "cause": "exact invoice",
            },
            now=T0,
        )["reconciled"]
        warm_a = ledger.status("pool-a", now=T0)
        warm_b = ledger.status("pool-b", now=T0)
        peer_a = ledger.peer_status(PEER, {"pool_id": "pool-a"}, now=T0)
        queried = ledger.query(
            PEER,
            {
                "pool_id": "pool-a",
                "seat": "PROJ/s0",
                "task": "t1",
                "operation": "call-1",
                "key": "k0",
            },
        )
        assert peer_a["found"] is True and queried["found"] is True

    assert events_calls[0] == 0
    cold = SpendLedger(ledger.path, owner_hub_id=OWNER)
    assert warm_a == cold.status("pool-a", now=T0)
    assert warm_b == cold.status("pool-b", now=T0)


def test_peer_status_reads_one_connection_without_calling_status(tmp_path: Path) -> None:
    """peer_status opens exactly one connection and never delegates to a second status() fold."""
    ledger = _ledger(tmp_path)
    ledger.reserve(PEER, _request(), now=T0)
    connects = [0]
    orig_connect = ledger._connect

    def spy_connect() -> sqlite3.Connection:
        connects[0] += 1
        return orig_connect()

    with (
        patch.object(ledger, "_connect", side_effect=spy_connect),
        patch.object(ledger, "status", side_effect=AssertionError("must not call status()")),
    ):
        reading = ledger.peer_status(PEER, {"pool_id": "pool-a"}, now=T0)
        stranger = ledger.peer_status("hub-stranger", {"pool_id": "pool-a"}, now=T0)
    assert reading["found"] is True
    assert stranger == {"found": False}
    assert connects[0] == 2  # 1 connection per peer_status call


def test_cache_refolds_on_external_insert_update_delete_and_open_wal_writer(
    tmp_path: Path,
) -> None:
    """Any external SQLite mutation (INSERT, equal-length UPDATE, DELETE, open WAL) re-folds."""
    ledger = _ledger(tmp_path)
    grant = ledger.reserve(PEER, _request(upper_bound="10"), now=T0)  # exposure 11
    rid = str(grant["reservation_id"])
    assert ledger.status("pool-a", now=T0)["outstanding"] == "11"

    # 1. External closed equal-length UPDATE on events.body (11 -> 22, same byte length!).
    with closing(sqlite3.connect(ledger.path)) as ext, ext:
        seq, raw = ext.execute("SELECT seq, body FROM events WHERE kind = 'grant'").fetchone()
        body = json.loads(raw)
        assert body["exposure"] == "11"
        body["exposure"] = "22"
        updated = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        assert len(updated) == len(raw)
        ext.execute("UPDATE events SET body = ? WHERE seq = ?", (updated, seq))
    assert ledger.status("pool-a", now=T0)["outstanding"] == "22"

    # 2. External open WAL writer performing an equal-length UPDATE (WAL stays uncheckpointed!).
    open_ext = sqlite3.connect(ledger.path)
    try:
        seq, raw = open_ext.execute("SELECT seq, body FROM events WHERE kind = 'grant'").fetchone()
        body = json.loads(raw)
        body["exposure"] = "33"
        updated = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        assert len(updated) == len(raw)
        open_ext.execute("UPDATE events SET body = ? WHERE seq = ?", (updated, seq))
        open_ext.commit()
        assert ledger.status("pool-a", now=T0)["outstanding"] == "33"
        # Warm read while open_ext still holds the exact same WAL state hits cache cleanly.
        assert ledger.status("pool-a", now=T0)["outstanding"] == "33"
        # Second equal-length UPDATE on the same open WAL writer invalidates via WAL tail/size!
        body["exposure"] = "44"
        updated2 = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        open_ext.execute("UPDATE events SET body = ? WHERE seq = ?", (updated2, seq))
        open_ext.commit()
        assert ledger.status("pool-a", now=T0)["outstanding"] == "44"
    finally:
        open_ext.close()

    # 3. External INSERT of a settlement row triggers re-fold.
    with closing(sqlite3.connect(ledger.path)) as ext, ext:
        ext.execute(
            "INSERT INTO events (pool_id, kind, recorded_at, body) VALUES (?, ?, ?, ?)",
            (
                "pool-a",
                "settlement",
                T0.isoformat(),
                json.dumps(
                    {
                        "reservation_id": rid,
                        "usage_ref": "ext-u1",
                        "amount": "4",
                        "provenance": "billed",
                        "final": True,
                    }
                ),
            ),
        )
    status = ledger.status("pool-a", now=T0)
    assert status["settled"] == "4" and status["outstanding"] == "0"

    # 4. External DELETE of that settlement row triggers re-fold.
    with closing(sqlite3.connect(ledger.path)) as ext, ext:
        ext.execute("DELETE FROM events WHERE kind = 'settlement'")
    status_after_del = ledger.status("pool-a", now=T0)
    assert status_after_del["settled"] == "0" and status_after_del["outstanding"] == "44"


def test_rollback_never_mutates_cached_pool_state(tmp_path: Path) -> None:
    """An exception before COMMIT leaves both SQLite and the in-memory cache unchanged."""
    ledger = _ledger(tmp_path, epoch=2)
    assert ledger.status("pool-a", now=T0)["revision"] == 1
    with pytest.raises(SpendLedgerError, match="backwards"):
        ledger.configure(_config(epoch=1, cause="rollback"), now=T0)
    # Fail right after _append before COMMIT succeeds.
    with (
        patch.object(SpendLedger, "_store", side_effect=RuntimeError("boom before commit")),
        pytest.raises(RuntimeError, match="boom before commit"),
    ):
        ledger.reserve(PEER, _request(key="rolled-back"), now=T0)
    assert "pool-a" not in ledger._pool_cache
    assert ledger.status("pool-a", now=T0)["outstanding"] == "0"
    assert ledger.audit("pool-a")[-1]["kind"] == "pool_config"


def test_checkpoint_truncates_wal_after_digest_for_single_file_failover(tmp_path: Path) -> None:
    """checkpoint() computes the digest first, then truncates WAL for single-file failover."""
    op_key = generate_signing_key()
    keys = [{"key_id": "op-1", "public_key": public_key_b64(op_key)}]
    old_home = tmp_path / "old"
    old_home.mkdir(mode=0o700)
    old = SpendLedger(old_home / "ledger.sqlite3", owner_hub_id=OWNER)
    old.configure(_config(revocation_keys=keys), now=T0)

    # Hold a passive reader open (no active read transaction) so close() does not delete -wal.
    with closing(sqlite3.connect(old.path)) as idle_peer:
        idle_peer.execute("PRAGMA journal_mode=WAL").fetchone()
        old.reserve(PEER, _request(upper_bound="25"), now=T0)
        wal = Path(f"{old.path}-wal")
        assert wal.exists() and wal.stat().st_size > 0
        ckpt = old.checkpoint("pool-a")
        # WAL was truncated to 0 bytes, so main file alone carries the grant!
        assert not wal.exists() or wal.stat().st_size == 0
        new_home = tmp_path / "new"
        new_home.mkdir(mode=0o700)
        shutil.copy2(old.path, new_home / "ledger.sqlite3")
        new_ledger = SpendLedger(new_home / "ledger.sqlite3", owner_hub_id="hub-new")
        signed = sign_owner_revocation(
            {
                "pool_id": "pool-a",
                "revoked_epoch": ckpt["epoch"],
                "new_epoch": 2,
                "new_owner_hub_id": "hub-new",
                "ledger_sequence": ckpt["sequence"],
                "ledger_digest": ckpt["digest"],
                "attestation": "host_retired",
                "cause": "planned handover",
                "issued_at": "2026-10-01T13:00:00Z",
            },
            op_key,
            "op-1",
        )
        assert new_ledger.fail_over("pool-a", signed, now=T0)["epoch"] == 2
        assert new_ledger.status("pool-a", now=T0)["outstanding"] == "26"


def test_shared_ledger_instance_threads_never_grant_past_bound(tmp_path: Path) -> None:
    """Concurrent threads sharing one SpendLedger instance keep exact cache and bound invariants."""
    ledger = _ledger(
        tmp_path,
        hard_bound="50",
        limits={"max_depth": 2, "max_agents": 99, "max_wall_seconds": 3600},
    )
    results: list[dict[str, object]] = []
    lock = threading.Lock()

    def worker(idx: int) -> None:
        resp = ledger.reserve(
            PEER, _request(seat=f"PROJ/t{idx}", key=f"tk{idx}", upper_bound="9"), now=T0
        )
        with lock:
            results.append(resp)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    admitted = [r for r in results if r["admitted"]]
    assert len(admitted) == 5
    warm = ledger.status("pool-a", now=T0)
    cold = SpendLedger(ledger.path, owner_hub_id=OWNER).status("pool-a", now=T0)
    assert warm == cold
    assert warm["outstanding"] == "50" and warm["headroom"] == "0"


def test_storage_stamp_and_apply_event_edge_paths(tmp_path: Path) -> None:
    """Cover fail-closed stamp edges, large WAL tail hashing, and unknown/malformed apply_event."""
    missing = tmp_path / "missing.sqlite3"
    assert storage_mod.capture_storage_stamp(missing) is None

    large_base = tmp_path / "big.sqlite3"
    large_base.write_bytes(b"\x00" * 128)
    large_wal = Path(f"{large_base}-wal")
    large_wal.write_bytes(b"A" * 5000)
    stamp_a = storage_mod.capture_storage_stamp(large_base)
    large_wal.write_bytes(b"A" * 4999 + b"B")
    stamp_b = storage_mod.capture_storage_stamp(large_base)
    assert stamp_a is not None and stamp_b is not None
    assert not storage_mod.stamp_matches_live(stamp_a, stamp_b)
    assert not storage_mod.stamp_matches_live(stamp_a, None)

    # Exercise cache-commit fallback branches: missing stamp, missing snapshot, stale sibling.
    ledger = _ledger(tmp_path)
    ledger.configure(_config(pool_id="pool-b", cause="b"), now=T0)
    with patch.object(spend_ledger_mod, "capture_storage_stamp", return_value=None):
        ledger.reserve(PEER, _request(key="k-nostamp"), now=T0)
    assert "pool-a" not in ledger._pool_cache
    assert ledger.status("pool-a", now=T0)["outstanding"] == "11"

    # Stale sibling eviction when pre_stamp differs from sibling's stamp.
    ledger.status("pool-b", now=T0)
    stale_entry = ledger._pool_cache["pool-b"]
    ledger._pool_cache["pool-b"] = storage_mod.CachedPool(
        stamp=stamp_a,
        row_count=stale_entry.row_count,
        max_seq=stale_entry.max_seq,
        state=stale_entry.state,
    )
    ledger.reserve(PEER, _request(key="k-evict-sibling"), now=T0)
    assert "pool-b" not in ledger._pool_cache

    # _commit_cache drops pool when appended without a loaded snapshot.
    ledger.status("pool-a", now=T0)
    with closing(ledger._connect()) as conn:
        fake_session = spend_ledger_mod._TxSession(
            connection=conn,
            pre_stamp=storage_mod.capture_storage_stamp(ledger.path),
            loaded={},
            appended={"pool-a": [(999, "refusal", {})]},
        )
    ledger._commit_cache(fake_session)
    assert "pool-a" not in ledger._pool_cache

    # Direct _pool and _checked_apply error path.
    with closing(ledger._connect()) as conn:
        assert SpendLedger._pool(conn, "pool-a").config is not None
    state = PoolState()
    apply_event(state, {"kind": "refusal", "body": {}})
    assert state.config is None
    with pytest.raises(SpendLedgerError, match="cannot evaluate exactly"):
        spend_ledger_mod._checked_apply(state, {"kind": "grant", "body": {}})

    # Also test double _session_pool call in same transaction returns cached session snapshot.
    with ledger._transaction() as session:
        first = ledger._session_pool(session, "pool-a")
        second = ledger._session_pool(session, "pool-a")
        assert first is second
    # Ensure naive timestamp check still runs on status/peer_status after refactor.
    with pytest.raises(SpendLedgerError, match="UTC offset"):
        ledger.status("pool-a", now=T0.replace(tzinfo=None))
    # Verify query with stamp unavailable skips caching safely.
    with patch.object(spend_ledger_mod, "capture_storage_stamp", return_value=None):
        assert (
            ledger.query(
                PEER,
                {
                    "pool_id": "pool-a",
                    "seat": "PROJ/alice",
                    "task": "t1",
                    "operation": "call-1",
                    "key": "k-nostamp",
                },
            )["found"]
            is True
        )
    # Verify checkpoint with stamp unavailable skips caching safely.
    with patch.object(spend_ledger_mod, "capture_storage_stamp", return_value=None):
        assert ledger.checkpoint("pool-a")["pool_id"] == "pool-a"
    # Verify load_pool with stamp unavailable skips caching safely.
    with patch.object(spend_ledger_mod, "capture_storage_stamp", return_value=None):
        assert ledger.status("pool-a", now=T0)["pool_id"] == "pool-a"
    # Verify post-commit non-empty window rollover preserves exact state.
    next_t = T0 + timedelta(days=32)
    ledger.configure(
        _config(
            window_starts_at="2026-11-01T00:00:00Z",
            window_ends_at="2026-12-01T00:00:00Z",
            cause="roll window",
        ),
        now=next_t,
    )
    assert (
        ledger.status("pool-a", now=next_t)["window"]
        == "2026-11-01T00:00:00+00:00/2026-12-01T00:00:00+00:00"
    )
