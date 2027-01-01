# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — row-MAC key ring, bounded anti-downgrade, live/offline rotation
"""Verify ``synapse.rowmac-ring.v1`` end-to-end across Core, CLI, and federation API.

Covers:
* A5: bounded ``until_seq`` anti-downgrade (historical rows verify; forged post-cutoff
  rows under an older ``verify_only`` key are quarantined with ``row_mac_out_of_window``).
* C1: concurrent live rotation under ``EventStore.rotate_row_mac`` with zero quarantined
  rows and exact key generation boundaries.
* C1-a: offline CLI ``synapse row-mac rotate`` refuses loudly with
  ``store_in_use_use_live_rotate`` while an idle WAL hub holds ``<db>.writer.lock``
  (leaving ``<db>.rowmac.key`` byte-identical), then succeeds once the hub stops.
* C1-b: crash-safe reconciliation appends a missing ``row_mac_rotated`` audit row with
  ``recovered_after_crash=True`` on restart after a crash between ring persist and commit.
* C3: honest symmetric security boundary — a compromised historical ``verify_only`` key
  can rewrite a row inside its past window, cannot forge after ``until_seq``, and
  Merkle commitment verification catches the historical rewrite.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import sqlite3
import threading
from pathlib import Path
from typing import Any, cast

import pytest

from synapse_channel import cli, federation_api
from synapse_channel.core.at_rest_escrow import EscrowIntegrityError, split_key_file
from synapse_channel.core.event_row_mac import (
    LEGACY_V1_KID,
    ROW_MAC_RING_SCHEMA,
    ROW_MAC_ROTATED_KIND,
    RowMacError,
    RowMacKey,
    RowMacRing,
    RowMacRingEntry,
    load_or_create_row_mac_key,
    load_row_mac_key,
    load_row_mac_ring,
    rotate_row_mac_material,
    row_mac_key_path,
    save_row_mac_ring,
)
from synapse_channel.core.event_row_mac_ring import (
    parse_row_mac_ring,
    parse_v2_row_mac,
    v1_row_mac_digest,
    v2_row_mac_tag,
    validate_row_mac_kid,
)
from synapse_channel.core.event_row_recovery import (
    CORRUPT_EVENT_KIND,
    CorruptEventReason,
    CorruptEventRow,
    unauthenticated_row,
)
from synapse_channel.core.journal import EventKind, record_claim
from synapse_channel.core.journal_export import export_store
from synapse_channel.core.merkle import build_root, verify_root
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import JSONDepthError
from synapse_channel.core.record_keeping_source import iter_record_source
from synapse_channel.core.state import TaskClaim
from synapse_channel.hub_writer_lock import hold_hub_writer_lock


def _claim(task_id: str, owner: str = "P/owner") -> TaskClaim:
    return TaskClaim(
        task_id=task_id,
        owner=owner,
        note="",
        claimed_at=1000.0,
        lease_expires_at=9_999_999_999.0,
        status="claimed",
        data_ref="",
        worktree="wt",
        paths=("src",),
        epoch=1,
    )


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_v2_ring(
    *,
    k1: bytes = b"1" * 32,
    k2: bytes = b"2" * 32,
    cutoff: int = 100,
) -> RowMacRing:
    e1 = RowMacRingEntry(
        kid="rmk-1",
        format="v2",
        since_seq=0,
        until_seq=cutoff,
        state="verify_only",
        key=k1,
    )
    e2 = RowMacRingEntry(
        kid="rmk-2",
        format="v2",
        since_seq=cutoff,
        until_seq=None,
        state="active",
        key=k2,
    )
    return RowMacRing(current_kid="rmk-2", keys=(e1, e2))


def test_ring_invariants_and_strict_validation(tmp_path: Path) -> None:
    """Validate kid grammar, entry bounds, contiguous windows, and JSON parsing."""
    assert validate_row_mac_kid("rmk-2026.12_a") == "rmk-2026.12_a"
    for bad_kid in ("", "has:colon", "has space", "a" * 65):
        with pytest.raises(RowMacError):
            validate_row_mac_kid(bad_kid)
    assert parse_v2_row_mac("v2:rmk-1:" + "a" * 64) == ("rmk-1", "a" * 64)
    for bad_mac in (
        "v1:rmk-1:" + "a" * 64,
        "v2:bad:kid:" + "a" * 64,
        "v2:rmk-1:short",
        "v2::" + "a" * 64,
    ):
        assert parse_v2_row_mac(bad_mac) is None

    good_key = b"a" * 32
    with pytest.raises(RowMacError, match="format"):
        RowMacRingEntry("k1", cast(Any, "v3"), 0, None, "active", good_key)
    with pytest.raises(RowMacError, match="state"):
        RowMacRingEntry("k1", "v2", 0, None, cast(Any, "pending"), good_key)
    with pytest.raises(RowMacError, match="32 secret bytes"):
        RowMacRingEntry("k1", "v2", 0, None, "active", b"short")
    with pytest.raises(RowMacError, match="invalid since_seq"):
        RowMacRingEntry("k1", "v2", -1, None, "active", good_key)
    with pytest.raises(RowMacError, match="until_seq=None"):
        RowMacRingEntry("k1", "v2", 0, 10, "active", good_key)
    with pytest.raises(RowMacError, match="format 'v2'"):
        RowMacRingEntry("k1", "v1", 0, None, "active", good_key)
    with pytest.raises(RowMacError, match="until_seq >= since_seq"):
        RowMacRingEntry("k1", "v2", 10, 5, "verify_only", good_key)
    with pytest.raises(RowMacError, match="until_seq >= since_seq"):
        RowMacRingEntry("k1", "v2", 10, None, "verify_only", good_key)

    e_act = RowMacRingEntry("k1", "v2", 0, None, "active", good_key)
    e_old = RowMacRingEntry("k0", "v1", 0, 5, "verify_only", good_key)
    with pytest.raises(RowMacError, match="at least one key"):
        RowMacRing("k1", ())
    with pytest.raises(RowMacError, match="duplicate"):
        RowMacRing(
            "k1",
            (
                RowMacRingEntry("k1", "v2", 0, 5, "verify_only", good_key),
                RowMacRingEntry("k1", "v2", 5, None, "active", good_key),
            ),
        )
    with pytest.raises(RowMacError, match="exactly one active"):
        RowMacRing("k0", (e_old,))
    with pytest.raises(RowMacError, match="does not match active"):
        RowMacRing("other", (e_act,))
    with pytest.raises(RowMacError, match="at most one legacy v1"):
        RowMacRing(
            "k2",
            (
                RowMacRingEntry("l1", "v1", 0, 5, "verify_only", good_key),
                RowMacRingEntry("l2", "v1", 5, 10, "verify_only", good_key),
                RowMacRingEntry("k2", "v2", 10, None, "active", good_key),
            ),
        )
    with pytest.raises(RowMacError, match="newest generation"):
        RowMacRing("k1", (e_act, RowMacRingEntry("k2", "v2", 5, 10, "verify_only", good_key)))
    with pytest.raises(RowMacError, match="contiguous"):
        RowMacRing(
            "k2",
            (
                RowMacRingEntry("k1", "v2", 0, 5, "verify_only", good_key),
                RowMacRingEntry("k2", "v2", 6, None, "active", good_key),
            ),
        )

    # Malformed ring JSON checks
    ring_path = tmp_path / "bad.key"
    for bad_json in (
        "{not-json",
        json.dumps({"schema": "wrong", "current_kid": "k1", "keys": []}),
        json.dumps({"schema": ROW_MAC_RING_SCHEMA, "current_kid": "k1", "keys": []}),
        json.dumps({"schema": ROW_MAC_RING_SCHEMA, "current_kid": "k1", "keys": ["not-obj"]}),
        json.dumps({"schema": ROW_MAC_RING_SCHEMA, "current_kid": "k1", "keys": [{"kid": 1}]}),
        json.dumps(
            {
                "schema": ROW_MAC_RING_SCHEMA,
                "current_kid": "k1",
                "keys": [
                    {
                        "kid": "k1",
                        "key_b64": "!!!",
                        "format": "v2",
                        "state": "active",
                        "since_seq": 0,
                        "until_seq": None,
                    }
                ],
            }
        ),
        json.dumps(
            {
                "schema": ROW_MAC_RING_SCHEMA,
                "current_kid": "k1",
                "keys": [
                    {
                        "kid": "k1",
                        "key_b64": base64.b64encode(good_key).decode(),
                        "format": "v9",
                        "state": "active",
                        "since_seq": 0,
                        "until_seq": None,
                    }
                ],
            }
        ),
        json.dumps(
            {
                "schema": ROW_MAC_RING_SCHEMA,
                "current_kid": "k1",
                "keys": [
                    {
                        "kid": "k1",
                        "key_b64": base64.b64encode(good_key).decode(),
                        "format": "v2",
                        "state": "bad",
                        "since_seq": 0,
                        "until_seq": None,
                    }
                ],
            }
        ),
        json.dumps(
            {
                "schema": ROW_MAC_RING_SCHEMA,
                "current_kid": "k1",
                "keys": [
                    {
                        "kid": "k1",
                        "key_b64": base64.b64encode(good_key).decode(),
                        "format": "v2",
                        "state": "active",
                        "since_seq": -1,
                        "until_seq": None,
                    }
                ],
            }
        ),
        json.dumps(
            {
                "schema": ROW_MAC_RING_SCHEMA,
                "current_kid": "k1",
                "keys": [
                    {
                        "kid": "k1",
                        "key_b64": base64.b64encode(good_key).decode(),
                        "format": "v2",
                        "state": "verify_only",
                        "since_seq": 0,
                        "until_seq": "bad",
                    }
                ],
            }
        ),
    ):
        with pytest.raises(RowMacError):
            parse_row_mac_ring(bad_json, ring_path)


def test_a5_bounded_until_seq_anti_downgrade_and_strict_kid_dispatch() -> None:
    """A5: row > until_seq under rmk-1 fails; row <= until_seq verifies."""
    k1, k2 = b"1" * 32, b"2" * 32
    ring = _make_v2_ring(k1=k1, k2=k2, cutoff=100)

    # Historical row 50 under rmk-1 verifies cleanly, and kid is cryptographically bound!
    mac_50 = v2_row_mac_tag(k1, "rmk-1", 50, 1.5, "claim", "{}")
    mac_50_other_kid = v2_row_mac_tag(k1, "rmk-other", 50, 1.5, "claim", "{}")
    assert mac_50.split(":")[2] != mac_50_other_kid.split(":")[2]
    assert ring.verify(50, 1.5, "claim", "{}", mac_50) is True
    assert ring.diagnose(50, 1.5, "claim", "{}", mac_50) is None

    # Active row 101 under rmk-2 verifies cleanly.
    mac_101_good = ring.mac(101, 2.5, "claim", "{}")
    assert mac_101_good.startswith("v2:rmk-2:")
    assert ring.verify(101, 2.5, "claim", "{}", mac_101_good) is True

    # A5: row 101 signed with compromised rmk-1 (> until_seq=100) MUST fail with out_of_window!
    mac_101_forged = v2_row_mac_tag(k1, "rmk-1", 101, 2.5, "claim", "{}")
    assert ring.verify(101, 2.5, "claim", "{}", mac_101_forged) is False
    assert ring.diagnose(101, 2.5, "claim", "{}", mac_101_forged) == "row_mac_out_of_window"

    # Row 50 signed with rmk-2 (<= rmk-2.since_seq=100) also fails out_of_window!
    mac_50_wrong_gen = v2_row_mac_tag(k2, "rmk-2", 50, 1.5, "claim", "{}")
    assert ring.diagnose(50, 1.5, "claim", "{}", mac_50_wrong_gen) == "row_mac_out_of_window"

    # Unknown kid, missing MAC, malformed fields, bare v1 hex with no v1 key, bad digest.
    assert ring.diagnose(101, 2.5, "claim", "{}", None) == "row_mac_missing"
    assert ring.diagnose(101, True, "claim", "{}", mac_101_good) == "row_mac_invalid"
    assert ring.diagnose(101, 10**400, "claim", "{}", mac_101_good) == "row_mac_invalid"
    assert ring.diagnose(101, 2.5, "claim", "{}", "v2:bad") == "row_mac_invalid"
    assert ring.diagnose(101, 2.5, "claim", "{}", "not-hex") == "row_mac_invalid"
    assert (
        ring.diagnose(
            101, 2.5, "claim", "{}", v2_row_mac_tag(k2, "unknown-kid", 101, 2.5, "claim", "{}")
        )
        == "row_mac_unknown_kid"
    )
    assert (
        ring.diagnose(50, 1.5, "claim", "{}", v1_row_mac_digest(k1, 50, 1.5, "claim", "{}"))
        == "row_mac_unknown_kid"
    )
    assert ring.diagnose(101, 2.5, "claim", "{}", "v2:rmk-2:" + "0" * 64) == "row_mac_invalid"

    # Cross-format mismatch: v2 tag naming legacy-v1 entry must fail!
    v1_ring, _, _ = rotate_row_mac_material(
        RowMacKey(key=k1, since_seq=0), cutoff_seq=10, new_kid="rmk-2"
    )
    assert (
        v1_ring.verify(5, 1.0, "claim", "{}", v1_row_mac_digest(k1, 5, 1.0, "claim", "{}")) is True
    )
    assert (
        v1_ring.diagnose(
            5, 1.0, "claim", "{}", v2_row_mac_tag(k1, LEGACY_V1_KID, 5, 1.0, "claim", "{}")
        )
        == "row_mac_invalid"
    )

    # Retire rmk-1 -> row 50 now fails with row_mac_retired_kid; cannot retire active or unknown.
    retired = ring.retire("rmk-1")
    assert retired.diagnose(50, 1.5, "claim", "{}", mac_50) == "row_mac_retired_kid"
    with pytest.raises(RowMacError, match="cannot retire active"):
        retired.retire("rmk-2")
    with pytest.raises(RowMacError, match="unknown row-MAC ring key"):
        retired.retire("rmk-missing")


def test_ring_rotate_bounds_persistence_and_quarantine_diagnostics(tmp_path: Path) -> None:
    """Verify monotonic cutoff, duplicate kid rejection, atomic 0600 save, and detail."""
    v1 = RowMacKey(key=b"a" * 32, since_seq=10)
    with pytest.raises(RowMacError, match="cutoff_seq"):
        rotate_row_mac_material(v1, cutoff_seq=9)

    ring1, old1, new1 = rotate_row_mac_material(v1, cutoff_seq=15, new_kid="rmk-1")
    assert (old1, new1) == (LEGACY_V1_KID, "rmk-1")
    assert ring1.since_seq == 10
    assert ring1.previous_entry is not None
    assert ring1.previous_entry.kid == LEGACY_V1_KID
    with pytest.raises(RowMacError, match="cutoff_seq"):
        ring1.rotate(cutoff_seq=14)
    with pytest.raises(RowMacError, match="already contains kid"):
        ring1.rotate(cutoff_seq=20, new_kid="rmk-1")

    ring2, old2, new2 = rotate_row_mac_material(ring1, cutoff_seq=20)
    assert old2 == "rmk-1"
    assert new2.startswith("rmk-")
    assert ring2.summary()["key_count"] == 3
    assert "key_b64" not in json.dumps(ring2.summary())

    # Atomic save + strict ring loader vs single v1 key rejection + symlink refusal.
    ring_file = tmp_path / "hub.db.rowmac.key"
    save_row_mac_ring(ring_file, ring2)
    if os.name == "posix":
        assert os.stat(ring_file).st_mode & 0o777 == 0o600
    assert load_row_mac_ring(ring_file) == ring2
    assert load_row_mac_key(ring_file) == ring2

    v1_file = tmp_path / "v1.key"
    load_or_create_row_mac_key(v1_file, current_max_seq=0, log_has_macs=False)
    with pytest.raises(RowMacError, match="single v1 key"):
        load_row_mac_ring(v1_file)

    link = tmp_path / "link.key"
    link.symlink_to(ring_file)
    with pytest.raises(RowMacError, match="symlink"):
        save_row_mac_ring(link, ring2)
    with pytest.raises(RowMacError, match="cannot write"):
        save_row_mac_ring(tmp_path / "missing-dir" / "ring.key", ring2)

    # Escrow refuses splitting a multi-key ring as a single v1 key.
    with pytest.raises(EscrowIntegrityError, match="multiple generations"):
        split_key_file(
            ring_file,
            threshold=2,
            share_count=3,
            out_dir=tmp_path / "shares",
            key_kind="row_mac_key",
        )

    # CorruptEventRow detail round-trip and validation.
    marker = unauthenticated_row(7, "claim", "{}", mac_present=True, detail="row_mac_out_of_window")
    payload = marker.as_payload()
    assert payload["detail"] == "row_mac_out_of_window"
    assert CorruptEventRow.from_payload(7, payload) == marker
    bad_payload = dict(payload)
    bad_payload["detail"] = "not_allowlisted"
    with pytest.raises(ValueError, match="invalid corrupt-event detail"):
        CorruptEventRow.from_payload(7, bad_payload)


def test_c1_concurrent_live_rotation_and_quarantine_out_of_window(tmp_path: Path) -> None:
    """C1 + A5 on a real SQLite store: concurrent writes + live rotate -> zero quarantine."""
    db = tmp_path / "hub.db"
    key_file = row_mac_key_path(db)
    store = EventStore(db)
    try:
        # Cannot rotate before enabling row MAC.
        with pytest.raises(RowMacError, match="must be enabled"):
            store.rotate_row_mac(key_file)

        v1 = load_or_create_row_mac_key(key_file, current_max_seq=0, log_has_macs=False)
        assert isinstance(v1, RowMacKey)
        assert store.enable_row_mac(v1) == ()
        for i in range(5):
            record_claim(store, _claim(f"PRE-{i}"))

        errors: list[BaseException] = []
        rotations: list[int] = []

        def _writer() -> None:
            try:
                for i in range(25):
                    record_claim(store, _claim(f"CONC-{i}"))
            except BaseException as exc:
                errors.append(exc)

        worker = threading.Thread(target=_writer)
        worker.start()
        res1 = store.rotate_row_mac(key_file, new_kid="rmk-live-1")
        rotations.append(res1.cutoff_seq)
        res2 = store.rotate_row_mac(key_file, new_kid="rmk-live-2")
        rotations.append(res2.cutoff_seq)
        worker.join()

        assert not errors
        assert res1.old_kid == LEGACY_V1_KID
        assert res1.new_kid == "rmk-live-1"
        assert res1.audit_seq == res1.cutoff_seq + 1
        assert res2.old_kid == "rmk-live-1"
        assert res2.new_kid == "rmk-live-2"
        assert res2.audit_seq == res2.cutoff_seq + 1
    finally:
        store.close()

    # Reopen and verify every single row across all three generations, plus export & record_keeping!
    ring = load_row_mac_ring(key_file)
    reopened = EventStore(db)
    try:
        assert reopened.enable_row_mac(ring) == ()
        conn = sqlite3.connect(str(db))
        rows = conn.execute("SELECT seq, kind, mac FROM events ORDER BY seq").fetchall()
        conn.close()
        for seq, kind, mac in rows:
            if seq <= res1.cutoff_seq:
                assert not mac.startswith("v2:")
            elif seq <= res2.cutoff_seq:
                assert mac.startswith("v2:rmk-live-1:")
            else:
                assert mac.startswith("v2:rmk-live-2:")
            if seq in (res1.audit_seq, res2.audit_seq):
                assert kind == EventKind.ROW_MAC_ROTATED
    finally:
        reopened.close()

    # Downstream readers verify rotated journals seamlessly!
    exported = export_store(db, tmp_path / "export-out", row_key=ring)
    assert exported["quarantined_count"] == 0
    assert exported["row_mac_counts"] == {"verified": len(rows)}
    rec_events = list(iter_record_source(db, row_mac=ring))
    assert len(rec_events) == len(rows)
    assert all(item.authenticated for item in rec_events)

    # A5 end-to-end: forge a new row at tip using old rmk-live-1 (> until_seq).
    old_entry = ring.entry_for_kid("rmk-live-1")
    assert old_entry is not None
    conn = sqlite3.connect(str(db))
    cur = conn.execute(
        "INSERT INTO events (ts, kind, payload) VALUES (?, ?, ?)", (2000.0, "recall", "{}")
    )
    forged_seq = int(cur.lastrowid or 0)
    forged_mac = v2_row_mac_tag(old_entry.key, old_entry.kid, forged_seq, 2000.0, "recall", "{}")
    conn.execute("UPDATE events SET mac = ? WHERE seq = ?", (forged_mac, forged_seq))
    conn.commit()
    conn.close()

    check_store = EventStore(db)
    try:
        quarantined = check_store.enable_row_mac(ring)
        assert len(quarantined) == 1
        assert quarantined[0].seq == forged_seq
        assert quarantined[0].reasons == (CorruptEventReason.ROW_MAC_INVALID,)
        assert quarantined[0].detail == "row_mac_out_of_window"
        with pytest.raises(RowMacError, match="quarantined rows"):
            check_store.rotate_row_mac(key_file, new_kid="rmk-blocked")
        events = list(check_store.iter_events())
        assert events[-1].kind == CORRUPT_EVENT_KIND
        assert events[-1].payload["detail"] == "row_mac_out_of_window"
    finally:
        check_store.close()


def test_c1_a_offline_cli_refuses_idle_wal_hub_and_succeeds_after_stop(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """C1-a: idle WAL hub holding writer lock blocks offline rotate cleanly."""
    db = tmp_path / "hub.db"
    key_file = row_mac_key_path(db)

    # Create a real WAL store + v1 key.
    store = EventStore(db)
    key = load_or_create_row_mac_key(key_file, current_max_seq=0, log_has_macs=False)
    store.enable_row_mac(key)
    record_claim(store, _claim("TASK-1"))
    store.close()

    # Check status CLI on v1 key (non-secret output).
    assert cli.main(["row-mac", "status", "--db", str(db), "--json"]) == 0
    status_v1 = json.loads(capsys.readouterr().out)
    assert status_v1["schema"] == "synapse-row-mac-v1"
    assert status_v1["current_kid"] == LEGACY_V1_KID
    assert "key_b64" not in json.dumps(status_v1)

    before_sha = _sha256_file(key_file)

    # Simulate an idle serving WAL hub holding <db>.writer.lock (zero SQLite tx).
    with hold_hub_writer_lock(db):
        rc = cli.main(["row-mac", "rotate", "--db", str(db), "--kid", "rmk-offline-1"])
        assert rc == 1
        err = capsys.readouterr().err
        assert "store_in_use_use_live_rotate" in err
        assert _sha256_file(key_file) == before_sha

    # Hub stopped -> offline rotation succeeds and upgrades key to ring-v1!
    rc = cli.main(["row-mac", "rotate", "--db", str(db), "--kid", "rmk-offline-1", "--json"])
    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    assert report["old_kid"] == LEGACY_V1_KID
    assert report["new_kid"] == "rmk-offline-1"
    assert report["cutoff_seq"] == 1
    assert report["audit_seq"] == 2
    assert _sha256_file(key_file) != before_sha

    # Human & JSON status on rotated ring.
    assert cli.main(["row-mac", "status", "--db", str(db)]) == 0
    out_human = capsys.readouterr().out
    assert "rmk-offline-1" in out_human
    assert cli.main(["row-mac", "status", "--db", str(db), "--json"]) == 0
    status_v2 = json.loads(capsys.readouterr().out)
    assert status_v2["schema"] == ROW_MAC_RING_SCHEMA
    assert status_v2["key_count"] == 2

    # Missing db / missing key error paths.
    assert cli.main(["row-mac", "rotate", "--db", str(tmp_path / "missing.db")]) == 1
    assert "event store not found" in capsys.readouterr().err
    assert cli.main(["row-mac", "status", "--db", str(tmp_path / "missing.db")]) == 1
    assert "cannot read" in capsys.readouterr().err


def test_c1_a_legacy_store_requires_force_hub_stopped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Offline rotate refuses a store with store_format=0 unless --force-hub-stopped is passed."""
    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db))
    conn.execute("CREATE TABLE events (seq INTEGER PRIMARY KEY, ts REAL, kind TEXT, payload TEXT)")
    conn.execute("INSERT INTO events VALUES (1, 1.0, 'recall', '{}')")
    conn.commit()
    conn.close()

    assert cli.main(["row-mac", "rotate", "--db", str(db), "--kid", "rmk-leg"]) == 1
    assert "legacy_store_requires_force_hub_stopped" in capsys.readouterr().err
    assert not row_mac_key_path(db).exists()

    assert (
        cli.main(["row-mac", "rotate", "--db", str(db), "--kid", "rmk-leg", "--force-hub-stopped"])
        == 0
    )
    assert "rmk-leg" in capsys.readouterr().out


def test_c1_b_crash_reconciliation_appends_recovered_rotation_audit(tmp_path: Path) -> None:
    """C1-b: crash between ring persist and commit reconciles row_mac_rotated on restart."""
    db = tmp_path / "crash.db"
    key_file = row_mac_key_path(db)
    store = EventStore(db)
    v1 = load_or_create_row_mac_key(key_file, current_max_seq=0, log_has_macs=False)
    store.enable_row_mac(v1)
    record_claim(store, _claim("BEFORE-CRASH"))
    tip = store.max_seq()
    store.close()

    # Simulate crash: persist rotated ring on disk WITHOUT committing row_mac_rotated to SQLite!
    ring, _, _ = rotate_row_mac_material(v1, cutoff_seq=tip, new_kid="rmk-after-crash")
    save_row_mac_ring(key_file, ring)

    # Reopen and enable_row_mac -> must reconcile missing audit row with recovered_after_crash=True!
    reopened = EventStore(db)
    try:
        assert reopened.enable_row_mac(ring) == ()
        events = list(reopened.iter_events())
        assert events[-1].kind == ROW_MAC_ROTATED_KIND
        assert events[-1].seq == tip + 1
        assert events[-1].payload == {
            "old_kid": LEGACY_V1_KID,
            "new_kid": "rmk-after-crash",
            "cutoff_seq": tip,
            "recovered_after_crash": True,
        }
        # Idempotent: calling enable_row_mac again does NOT append a duplicate audit row!
        count_before = reopened.max_seq()
        assert reopened.enable_row_mac(ring) == ()
        assert reopened.max_seq() == count_before
    finally:
        reopened.close()

    # Fresh restart verifies the recovered audit row cleanly under active rmk-after-crash!
    verify_store = EventStore(db)
    try:
        assert verify_store.enable_row_mac(load_row_mac_ring(key_file)) == ()
    finally:
        verify_store.close()


def test_c3_symmetric_bound_and_merkle_catches_compromised_historical_key(tmp_path: Path) -> None:
    """C3: compromised verify_only key can rewrite inside past window, but Merkle catches it."""
    db = tmp_path / "c3.db"
    key_file = row_mac_key_path(db)
    store = EventStore(db)
    v1 = load_or_create_row_mac_key(key_file, current_max_seq=0, log_has_macs=False)
    store.enable_row_mac(v1)
    # First rotate to v2 rmk-old, write rows, anchor Merkle root, then rotate to rmk-new.
    store.rotate_row_mac(key_file, new_kid="rmk-old")
    record_claim(store, _claim("HISTORICAL-1"))
    record_claim(store, _claim("HISTORICAL-2"))
    anchor_root = build_root(list(store.iter_events(apply_row_quarantine=False)))
    res_new = store.rotate_row_mac(key_file, new_kid="rmk-new")
    record_claim(store, _claim("POST-ROTATION"))
    store.close()

    ring = load_row_mac_ring(key_file)
    old_entry = ring.entry_for_kid("rmk-old")
    assert old_entry is not None and old_entry.state == "verify_only"
    assert res_new.cutoff_seq == old_entry.until_seq

    # Compromise of rmk-old: rewrite row 2's payload inside rmk-old's (since_seq, until_seq] window.
    conn = sqlite3.connect(str(db))
    seq_target, ts_target, kind_target, _old_payload = conn.execute(
        "SELECT seq, ts, kind, payload FROM events WHERE seq = 2"
    ).fetchone()
    tampered_payload = '{"tampered":true,"task_id":"HISTORICAL-1"}'
    forged_valid_mac = v2_row_mac_tag(
        old_entry.key,
        old_entry.kid,
        int(seq_target),
        float(ts_target),
        str(kind_target),
        tampered_payload,
    )
    conn.execute(
        "UPDATE events SET payload = ?, mac = ? WHERE seq = ?",
        (tampered_payload, forged_valid_mac, seq_target),
    )
    conn.commit()
    conn.close()

    # (a) Symmetric row-MAC bound (honest): RowMacRing passes for row 2 inside past window.
    reopened = EventStore(db)
    try:
        assert reopened.enable_row_mac(ring) == ()
        # (b) Merkle commitment over the anchored prefix catches the tampered historical row!
        recomputed = build_root(
            list(reopened.iter_events(apply_row_quarantine=False)),
            through_seq=anchor_root.through_seq,
        )
        assert verify_root(recomputed.root, anchor_root.root) is False
    finally:
        reopened.close()


def test_edge_paths_rollbacks_and_full_branch_coverage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Exercise collision retry, retired parse, replace failure, rollback, and CLI guards."""
    from synapse_channel.core import event_row_mac_ring as ring_mod
    from synapse_channel.core.persistence_event_authentication import _matches_rotation_audit

    # 1. choose_new_kid collision retry loop.
    tokens = iter(["aaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbb"])
    with monkeypatch.context() as mp:
        mp.setattr(secrets, "token_hex", lambda _n: next(tokens))
        assert ring_mod.choose_new_kid(None, {"rmk-aaaaaaaaaaaaaaaa"}) == "rmk-bbbbbbbbbbbbbbbb"

    # 2. Retired entry JSON round-trip and os.replace failure cleanup (target is directory).
    retired_ring = _make_v2_ring().retire("rmk-1")
    parsed_retired = parse_row_mac_ring(retired_ring.to_json_text(), tmp_path / "r.key")
    assert parsed_retired == retired_ring
    target_dir = tmp_path / "dir-as-key"
    target_dir.mkdir()
    with pytest.raises(RowMacError, match="cannot replace"):
        save_row_mac_ring(target_dir, retired_ring)
    assert list(tmp_path.glob(".dir-as-key.*.tmp")) == []

    # 3. _matches_rotation_audit malformed payloads + single-entry ring enable_row_mac.
    assert _matches_rotation_audit(123, new_kid="k", cutoff_seq=1) is False
    assert _matches_rotation_audit("{bad", new_kid="k", cutoff_seq=1) is False
    assert _matches_rotation_audit("[]", new_kid="k", cutoff_seq=1) is False

    db = tmp_path / "edge.db"
    store = EventStore(db)
    try:
        single_ring = RowMacRing(
            current_kid="rmk-solo",
            keys=(RowMacRingEntry("rmk-solo", "v2", 0, None, "active", b"z" * 32),),
        )
        assert store.enable_row_mac(single_ring) == ()
        # Persistence failure during rotate_row_mac rolls back without changing memory!
        with pytest.raises(RowMacError, match="cannot replace"):
            store.rotate_row_mac(target_dir, new_kid="rmk-fail")
        assert store.storage.row_mac == single_ring

        # Crash reconciliation inside an active SQLite transaction and rollback on error.
        two_ring = single_ring.rotate(cutoff_seq=0, new_kid="rmk-two")
        store.storage.connection.execute("BEGIN IMMEDIATE")
        assert store.enable_row_mac(two_ring) == ()
        store.storage.connection.execute("COMMIT")

        three_ring = two_ring.rotate(cutoff_seq=store.max_seq(), new_kid="rmk-three")
        orig_insert = store._families.authentication.insert_event

        def _boom(_ts: float, _kind: str, _payload: str) -> int:
            raise RuntimeError("simulated crash during reconciliation")

        monkeypatch.setattr(store._families.authentication, "insert_event", _boom)
        with pytest.raises(RuntimeError, match="simulated crash"):
            store.enable_row_mac(three_ring)
        assert not store.storage.connection.in_transaction
        # Error while caller already holds a transaction leaves rollback to the caller.
        store.storage.connection.execute("BEGIN IMMEDIATE")
        with pytest.raises(RuntimeError, match="simulated crash"):
            store.enable_row_mac(three_ring)
        assert store.storage.connection.in_transaction
        store.storage.connection.execute("ROLLBACK")
        monkeypatch.setattr(store._families.authentication, "insert_event", orig_insert)
    finally:
        store.close()

    # 4. v1 row-MAC key still splits cleanly via escrow (single-key path unaffected).
    v1_path = tmp_path / "v1-escrow.key"
    load_or_create_row_mac_key(v1_path, current_max_seq=0, log_has_macs=False)
    shares = split_key_file(
        v1_path, threshold=2, share_count=3, out_dir=tmp_path / "v1-shares", key_kind="row_mac_key"
    )
    assert len(shares) == 3

    # 5. Offline CLI: SQLite busy without writer lock -> store_in_use_use_live_rotate;
    #    and quarantined journal -> journal_has_quarantined_rows.
    db2 = tmp_path / "busy.db"
    k2 = row_mac_key_path(db2)
    s2 = EventStore(db2)
    v1_k2 = load_or_create_row_mac_key(k2, current_max_seq=0, log_has_macs=False)
    s2.enable_row_mac(v1_k2)
    record_claim(s2, _claim("BUSY-1"))
    s2.close()

    ext = sqlite3.connect(str(db2), isolation_level=None)
    ext.execute("BEGIN IMMEDIATE")
    try:
        assert cli.main(["row-mac", "rotate", "--db", str(db2), "--kid", "rmk-busy"]) == 1
        assert "store_in_use_use_live_rotate" in capsys.readouterr().err
    finally:
        ext.execute("ROLLBACK")
        ext.close()

    # Append forged row -> offline rotate refuses without modifying key file!
    conn = sqlite3.connect(str(db2))
    conn.execute("INSERT INTO events (ts, kind, payload) VALUES (1.0, 'recall', '{}')")
    conn.commit()
    conn.close()
    assert cli.main(["row-mac", "rotate", "--db", str(db2), "--kid", "rmk-q"]) == 1
    assert "journal_has_quarantined_rows" in capsys.readouterr().err


def test_federation_api_exports_row_mac_ring_surface() -> None:
    """Additive federation_api exports match defining objects in event_row_mac."""
    assert federation_api.RowMacRing is RowMacRing
    assert federation_api.RowMacRingEntry is RowMacRingEntry
    assert federation_api.load_row_mac_ring is load_row_mac_ring


def test_ring_nested_past_the_document_bound_is_refused_as_invalid_json(tmp_path: Path) -> None:
    """A ring document deeper than the bound fails the same way on every interpreter."""
    deep = '{"schema":' + "[" * 512 + "]" * 512 + "}"
    with pytest.raises(RowMacError, match="is not valid JSON") as refused:
        parse_row_mac_ring(deep, tmp_path / "ring.key")
    assert isinstance(refused.value.__cause__, JSONDepthError)
