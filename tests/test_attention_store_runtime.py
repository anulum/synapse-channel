# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — local attention store and notification lifecycle
"""Exercise owner-local SQLite transactions and desktop receipt races."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from synapse_channel.cli import main
from synapse_channel.core.attention import AttentionEvidence, project_hub_attention
from synapse_channel.core.attention_store import (
    AttentionStoreError,
    mark_notified,
    queue_view,
    set_alert_state,
    sync_evidence,
)
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.dashboard_attention import serve_attention


def test_preview_receipts_follow_the_exact_revision_and_state(tmp_path: Path) -> None:
    """A pending preview acknowledges unchanged rows without consuming a recovery."""
    queue = tmp_path / "private" / "queue.db"
    with EventStore(tmp_path / "hub.db") as hub:
        for number in (4, 5):
            hub.append(
                EventKind.DELIVERY_RECEIPT_IMMEDIATE,
                {"message_seq": number, "delivered": False},
                durable=True,
            )
        first = project_hub_attention(hub.iter_events(), now=100)
        sync_evidence(queue, source="hub", evidence=first, now=100)
        rows = queue_view(queue, now=101)["alerts"]
        preview = {r["key"]: f"{r['source_revision']}:{r['state']}" for r in rows}
        assert set(preview) == {"delivery:4", "delivery:5"}
        hub.append(
            EventKind.DELIVERY_RECEIPT_DEFERRED,
            {"message_seq": 4, "delivered": True},
            durable=True,
        )
        next_pass = project_hub_attention(hub.iter_events(), now=102)
    # Replaying a correction under the old revision cannot reissue that receipt.
    assert (
        mark_notified(
            queue, ["delivery:4"], now=101, expected={"delivery:4": preview["delivery:4"]}
        )
        == 1
    )
    prior = next(item for item in first if item.key == "delivery:4")
    corrected = replace(prior, kind="recovery", state="resolved")
    assert sync_evidence(queue, source="hub", evidence=[corrected], now=101)["unchanged"] == 1
    preserved = next(
        row for row in queue_view(queue, now=101)["alerts"] if row["key"] == "delivery:4"
    )
    assert preserved["notified_revision"] == preview["delivery:4"]
    sync_evidence(queue, source="hub", evidence=next_pass, now=102)
    keys = list(preview)
    with pytest.raises(AttentionStoreError, match="notification batch"):
        mark_notified(queue, keys, now=103, expected={})
    assert mark_notified(queue, keys, now=103, expected=preview) == 1
    assert mark_notified(queue, keys, now=104, expected=preview) == 0
    remaining, recovered = queue_view(queue, now=105)["alerts"]
    assert remaining["notified_revision"] == preview["delivery:5"]
    assert recovered["kind"] == "recovery"
    assert recovered["notified_revision"] is None
    assert mark_notified(queue, ["delivery:4"], now=106) == 1


def test_overdue_approval_has_a_separate_receipt(tmp_path: Path) -> None:
    """A state transition within the same source revision needs a new preview."""
    queue = tmp_path / "private" / "queue.db"
    item = AttentionEvidence(
        key="approval:sample",
        kind="approval",
        subject="sample",
        severity="warning",
        state="open",
        action="Review",
        source_revision="abc:12",
        observed_at=10,
        expires_at=20,
    )
    sync_evidence(queue, source="hub", evidence=(item,), now=10)
    assert mark_notified(queue, [item.key], now=12) == 1
    assert queue_view(queue, now=12)["alerts"][0]["notified_revision"] == "abc:12:open"
    overdue = replace(item, state="expired", severity="critical")
    sync_evidence(queue, source="hub", evidence=(overdue,), now=20)
    stale = {item.key: "abc:12:open"}
    assert mark_notified(queue, [item.key], now=21, expected=stale) == 0
    assert queue_view(queue, now=21)["alerts"][0]["notified_revision"] is None
    current = {item.key: "abc:12:expired"}
    assert mark_notified(queue, [item.key], now=22, expected=current) == 1
    assert queue_view(queue, now=22)["alerts"][0]["notified_revision"] == current[item.key]


def test_disappearing_quota_alerts_reconcile_once(tmp_path: Path) -> None:
    """A complete quota pass resolves absent active items and preserves the others."""
    queue = tmp_path / "private" / "queue.db"
    alert = AttentionEvidence(
        key="quota:first",
        kind="stale_data",
        subject="first",
        severity="warning",
        state="open",
        action="Refresh",
        source_revision="window:2",
        observed_at=10,
        expires_at=None,
    )
    other = replace(alert, key="quota:other", subject="other")
    sync_evidence(queue, source="quota", evidence=[alert, other], now=10)
    set_alert_state(queue, alert.key, action="snooze", now=11, until=30)
    assert sync_evidence(queue, source="quota", evidence=[other], now=12) == {
        "changed": 1,
        "created": 0,
        "unchanged": 1,
    }
    assert sync_evidence(queue, source="quota", evidence=[other], now=13)["changed"] == 0
    view = queue_view(queue, now=14)
    assert view["snoozed_count"] == 0
    assert [row["key"] for row in view["alerts"]] == [other.key]
    assert view["observers"] == {"quota": 13}


def test_expired_snoozes_leave_the_queue_and_desktop_batch(tmp_path: Path) -> None:
    """An elapsed recovery has no pending snooze and cannot receive a late receipt."""
    queue = tmp_path / "private" / "queue.db"
    now = time.time()
    item = AttentionEvidence(
        key="delivery:13",
        kind="recovery",
        subject="13",
        severity="info",
        state="open",
        action="Inspect",
        source_revision="182",
        observed_at=now - 100,
        expires_at=now - 1,
    )
    sync_evidence(queue, source="hub", evidence=[item], now=now - 100)
    set_alert_state(queue, item.key, action="snooze", now=now - 99, until=now + 3600)
    assert queue_view(queue, now=now - 2)["snoozed_count"] == 1
    report = json.loads(serve_attention(queue).body)
    assert report["state"] == "quiet"
    assert report["alerts"] == []
    assert report["snoozed_count"] == 0
    assert mark_notified(queue, [item.key], now=now + 3601) == 0


def test_sqlite_integrity_failures_stay_visible(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A database with broken constraints cannot be reported as a quiet queue."""
    queue = tmp_path / "private" / "queue.db"
    queue_view(queue, now=100)
    with closing(sqlite3.connect(queue)) as db, db:
        db.execute("CREATE TABLE sample (n INTEGER CHECK (n >= 0))")
        db.execute("PRAGMA ignore_check_constraints=ON")
        db.execute("INSERT INTO sample VALUES(-1)")
    with pytest.raises(AttentionStoreError, match="integrity check failed"):
        queue_view(queue, now=100)
    assert main(["attention", "list", "--json", "--store", str(queue)]) == 2
    output = capsys.readouterr()
    assert "integrity check failed" in output.err and not output.out
    assert serve_attention(queue).status == 503
    queue.write_bytes(b"not a database" * 16)
    with pytest.raises(AttentionStoreError, match="cannot open private attention store"):
        queue_view(queue, now=100)
    with pytest.raises(AttentionStoreError, match="cannot open private attention store"):
        queue_view(queue / "another.db", now=100)


def test_disappearing_alert_rolls_back_local_transition(tmp_path: Path) -> None:
    """An update trigger that removes the row must roll back with the transition."""
    queue = tmp_path / "private" / "queue.db"
    with EventStore(tmp_path / "hub.db") as hub:
        hub.append(EventKind.DELIVERY_RECEIPT_EXPIRED, {"message_seq": 8}, durable=True)
        evidence = project_hub_attention(hub.iter_events(), now=10)
    sync_evidence(queue, source="hub", evidence=evidence, now=10)
    before = queue_view(queue, now=10)
    with closing(sqlite3.connect(queue)) as db, db:
        db.execute(
            "CREATE TRIGGER remove_alert AFTER UPDATE ON alerts "
            "BEGIN DELETE FROM alerts WHERE key=NEW.key; END"
        )
    with pytest.raises(AttentionStoreError, match="disappeared"):
        set_alert_state(queue, "delivery:8", action="resolve", now=11)
    assert queue_view(queue, now=11) == before
