# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the compact CLI command

from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any

import pytest

from cli_e2e_helpers import run_cli
from synapse_channel import cli, cli_streams
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore

REPO_ROOT = Path(__file__).resolve().parents[1]


def _compact_ns(**overrides: Any) -> argparse.Namespace:
    base: dict[str, Any] = {
        "db": "events.db",
        "max_checkpoints_per_task": None,
        "finding_grace_seconds": None,
        "drop_corrupt": False,
        "settled_outbox_seconds": None,
        "undelivered_receipt_ttl_seconds": None,
        "floor_seq": None,
        "all": False,
        "past_feed_acks": False,
        "release_feed_consumer": [],
        "vacuum": False,
        "archive_report": None,
        "archive_report_limit": 200,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def _seed_checkpoints(path: Path, task_id: str, count: int) -> None:
    store = EventStore(path)
    for index in range(count):
        store.append("checkpoint", {"task_id": task_id, "checkpoint": f"c{index}"}, ts=float(index))
    store.close()


def _repo_text(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


def test_parser_compact() -> None:
    args = cli.build_parser().parse_args(
        [
            "compact",
            "hub.db",
            "--max-checkpoints-per-task",
            "3",
            "--all",
            "--vacuum",
            "--drop-corrupt",
            "--archive-report",
            "report.html",
            "--archive-report-limit",
            "50",
        ]
    )
    assert args.db == "hub.db"
    assert args.max_checkpoints_per_task == 3
    assert args.all is True
    assert args.vacuum is True
    assert args.drop_corrupt is True
    assert args.archive_report == "report.html"
    assert args.archive_report_limit == 50
    assert args.func is cli_streams._cmd_compact


def test_parser_compact_floor_and_all_are_mutually_exclusive() -> None:
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["compact", "hub.db", "--floor-seq", "5", "--all"])


def test_public_docs_describe_compact_archive_report() -> None:
    combined = " ".join(
        "\n".join(
            [
                _repo_text("README.md"),
                _repo_text("docs/cli.md"),
            ]
        ).split()
    )

    assert "synapse compact ./synapse.db --all --max-checkpoints-per-task 3" in combined
    assert "--archive-report ./compact-report.html" in combined
    assert "pre-compaction event snapshot" in combined


def test_cmd_compact_requires_a_floor(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "events.db"
    _seed_checkpoints(db, "T1", 3)
    rc = cli_streams._cmd_compact(_compact_ns(db=str(db), max_checkpoints_per_task=1))
    assert rc == 2
    assert "needs a floor" in capsys.readouterr().err


def test_cmd_compact_requires_a_retention_knob(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "events.db"
    _seed_checkpoints(db, "T1", 3)
    rc = cli_streams._cmd_compact(_compact_ns(db=str(db), all=True))
    assert rc == 2
    assert "retention knob" in capsys.readouterr().err


def test_cmd_compact_requires_archive_report_for_corrupt_row_removal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "events.db"
    _seed_checkpoints(db, "T1", 1)

    rc = cli_streams._cmd_compact(_compact_ns(db=str(db), all=True, drop_corrupt=True))

    assert rc == 2
    assert "requires --archive-report" in capsys.readouterr().err


def test_cmd_compact_rejects_archive_path_that_is_the_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "events.db"
    _seed_checkpoints(db, "T1", 1)

    rc = cli_streams._cmd_compact(
        _compact_ns(db=str(db), all=True, drop_corrupt=True, archive_report=str(db))
    )

    assert rc == 2
    assert "must not overwrite" in capsys.readouterr().err
    store = EventStore(db)
    assert store.count() == 1
    store.close()


def test_cmd_compact_keeps_corrupt_row_when_predelete_archive_write_fails(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = tmp_path / "events.db"
    store = EventStore(db)
    seq = store.append("claim", {"task_id": "T1"})
    store._conn.execute("UPDATE events SET payload = 'bad' WHERE seq = ?", (seq,))
    store._conn.commit()
    store.close()

    def fail_write(_path: str | Path, _html: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(cli_streams, "write_archive_report", fail_write)
    rc = cli_streams._cmd_compact(
        _compact_ns(
            db=str(db),
            all=True,
            drop_corrupt=True,
            archive_report=str(tmp_path / "report.html"),
        )
    )

    assert rc == 2
    assert "before deletion" in capsys.readouterr().err
    reopened = EventStore(db)
    assert reopened.corrupt_rows()[0].seq == seq
    reopened.close()


def test_cmd_compact_rejects_an_invalid_policy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "events.db"
    _seed_checkpoints(db, "T1", 3)
    rc = cli_streams._cmd_compact(_compact_ns(db=str(db), all=True, max_checkpoints_per_task=0))
    assert rc == 2
    assert "invalid retention policy" in capsys.readouterr().err


def test_cmd_compact_removes_superseded_checkpoints_with_all(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "events.db"
    _seed_checkpoints(db, "T1", 4)
    rc = cli_streams._cmd_compact(_compact_ns(db=str(db), all=True, max_checkpoints_per_task=1))
    assert rc == 0
    assert "removed 3 checkpoint(s), 0 finding(s)" in capsys.readouterr().out
    store = EventStore(db)
    survivors = [e.payload["checkpoint"] for e in store.read_all() if e.kind == "checkpoint"]
    kinds = [e.kind for e in store.read_all()]
    store.close()
    assert survivors == ["c3"]  # only the newest checkpoint per task remains
    assert kinds == ["checkpoint", "compaction_floor"]  # the floor applied is journalled


def test_cmd_compact_honours_an_explicit_floor(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "events.db"
    _seed_checkpoints(db, "T1", 3)
    store = EventStore(db)
    floor = store.read_all()[1].seq  # only the first two checkpoints are settled
    store.close()
    rc = cli_streams._cmd_compact(
        _compact_ns(db=str(db), floor_seq=floor, max_checkpoints_per_task=1)
    )
    assert rc == 0
    assert "removed 1 checkpoint(s)" in capsys.readouterr().out


def test_cmd_compact_with_vacuum_reports_and_reclaims(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "events.db"
    _seed_checkpoints(db, "T1", 4)
    rc = cli_streams._cmd_compact(
        _compact_ns(db=str(db), all=True, max_checkpoints_per_task=1, vacuum=True)
    )
    assert rc == 0
    assert "(vacuumed)" in capsys.readouterr().out
    store = EventStore(db)
    assert [e.kind for e in store.read_all()] == ["checkpoint", "compaction_floor"]
    store.close()


def test_cmd_compact_writes_archive_report_from_pre_compaction_snapshot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "events.db"
    _seed_checkpoints(db, "T1", 3)
    store = EventStore(db)
    store.append(
        "ledger_progress",
        {
            "task_id": "T1",
            "author": "ALPHA",
            "kind": "assessment",
            "text": "release receipt: evidence=pytest tests/test_cli_streams_compact.py -q",
            "posted_at": 10.0,
        },
        ts=10.0,
    )
    store.close()
    report = tmp_path / "archive" / "compact.html"

    rc = cli.main(
        [
            "compact",
            str(db),
            "--all",
            "--max-checkpoints-per-task",
            "1",
            "--archive-report",
            str(report),
            "--archive-report-limit",
            "20",
        ]
    )

    assert rc == 0
    output = capsys.readouterr().out
    assert "removed 2 checkpoint(s)" in output
    assert f"archive report: {report}" in output
    html = report.read_text(encoding="utf-8")
    assert "<dt>Compaction result</dt>" in html
    assert "<dt>Planned compaction</dt>" not in html
    assert "SYNAPSE archive report" in html
    assert "<dt>Total events before compaction</dt><dd>4</dd>" in html
    assert "removed 2 checkpoint(s), 0 finding(s)" in html
    assert "release receipt: evidence=pytest tests/test_cli_streams_compact.py -q" in html
    store = EventStore(db)
    assert [e.kind for e in store.read_all()] == [
        "checkpoint",
        "ledger_progress",
        "compaction_floor",
    ]
    store.close()


def test_cmd_compact_archives_digest_before_removing_settled_corrupt_row(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "events.db"
    store = EventStore(db)
    seq = store.append("claim", {"task_id": "T1"})
    secret = "raw-credential-must-not-survive"
    store._conn.execute("UPDATE events SET payload = ? WHERE seq = ?", (secret, seq))
    store._conn.commit()
    digest = store.corrupt_rows()[0].payload_sha256
    store.close()
    report = tmp_path / "corrupt-recovery.html"

    rc = cli.main(
        [
            "compact",
            str(db),
            "--all",
            "--drop-corrupt",
            "--archive-report",
            str(report),
        ]
    )

    assert rc == 0
    assert "1 corrupt row(s)" in capsys.readouterr().out
    html = report.read_text(encoding="utf-8")
    assert digest in html
    assert "<dt>Compaction result</dt>" in html
    assert "<dt>Planned compaction</dt>" not in html
    assert "reasons=invalid_json" in html
    assert secret not in html
    reopened = EventStore(db)
    assert [e.kind for e in reopened.read_all()] == ["compaction_floor"]
    assert reopened.corrupt_rows() == ()
    reopened.close()


def test_cli_compact_settled_outbox_seconds_prunes_and_reports_counts(tmp_path: Path) -> None:
    """``synapse compact --settled-outbox-seconds`` prunes old settled rows and reports counts."""
    db = tmp_path / "outbox.db"
    report = tmp_path / "outbox-report.html"
    old_ts = 1_000.0
    store = EventStore(db)
    try:
        old_op = store.commit_operation(
            operation_key="P/s\x00claim\x00cli-old",
            request_digest="d" * 64,
            response={"accepted": True, "id": "cli-old"},
            events=((EventKind.CLAIM, {"task_id": "T-cli", "owner": "P/s"}),),
            intent={"family": "claim", "id": "cli-old"},
        )
        store.mark_operation_intent_delivered(old_op.operation.operation_key, "local:cli-old")
        pending_op = store.commit_operation(
            operation_key="P/s\x00claim\x00cli-pending",
            request_digest="e" * 64,
            response={"accepted": True, "id": "cli-pending"},
            events=((EventKind.CLAIM, {"task_id": "T-cli-p", "owner": "P/s"}),),
            intent={"family": "claim", "id": "cli-pending"},
        )
        store._conn.execute(
            "UPDATE operations SET committed_at = ? WHERE operation_key IN (?, ?)",
            (old_ts, old_op.operation.operation_key, pending_op.operation.operation_key),
        )
        store._conn.commit()
        msg_seq = store.commit_delivery_receipt_request(
            chat={"sender": "P/a", "target": "P/b", "payload": "cli-receipt"},
            requested={
                "sender": "P/a",
                "target": "P/b",
                "message_id": 1,
                "client_msg_id": "cli-receipt",
            },
        )
        notif_id = store.commit_delivery_receipt_transition(
            kind="delivery_receipt_immediate",
            payload={
                "message_seq": msg_seq,
                "sender": "P/a",
                "target": "P/b",
                "message_id": 1,
                "delivered": True,
            },
            notification={"type": "delivery_receipt", "target": "P/a", "phase": "immediate"},
            state="immediate_delivered",
        )
        store.mark_delivery_notification_attempt(notif_id, delivered=True)
        store._conn.execute(
            "UPDATE delivery_receipt_outbox SET delivered_at = ? WHERE notification_id = ?",
            (old_ts, notif_id),
        )
        store._conn.commit()
    finally:
        store.close()

    rejected = run_cli("compact", str(db), "--all", "--settled-outbox-seconds", "-5")
    assert rejected.returncode == 2
    assert "settled_outbox_retention_seconds" in rejected.stderr

    ran = run_cli(
        "compact",
        str(db),
        "--all",
        "--settled-outbox-seconds",
        "86400",
        "--archive-report",
        str(report),
    )
    assert ran.returncode == 0, ran.output
    assert "1 settled operation outbox row(s), 1 settled receipt outbox row(s)" in ran.stdout
    html = report.read_text(encoding="utf-8")
    assert "1 settled operation outbox row(s), 1 settled receipt outbox row(s)" in html

    reopened = EventStore(db)
    try:
        assert reopened.pending_operation_outbox_count() == 1
        assert reopened._conn.execute("SELECT COUNT(*) FROM operation_outbox").fetchone()[0] == 1
        assert (
            reopened._conn.execute("SELECT COUNT(*) FROM delivery_receipt_outbox").fetchone()[0]
            == 0
        )
    finally:
        reopened.close()


def test_cli_compact_undelivered_receipt_ttl_retires_and_reports_counts(tmp_path: Path) -> None:
    """``synapse compact --undelivered-receipt-ttl-seconds`` retires old rows and reports counts."""
    parsed = cli.build_parser().parse_args(
        ["compact", "hub.db", "--all", "--undelivered-receipt-ttl-seconds", "604800"]
    )
    assert parsed.undelivered_receipt_ttl_seconds == 604_800.0

    db = tmp_path / "ttl-outbox.db"
    report = tmp_path / "ttl-outbox-report.html"
    old_ts = 1_000.0
    now = time.time()
    store = EventStore(db)
    try:
        ids: dict[str, str] = {}
        for label in ("old-waiting", "recent-waiting", "old-retired"):
            msg_seq = store.commit_delivery_receipt_request(
                chat={"sender": "P/a", "target": "P/b", "payload": label},
                requested={
                    "sender": "P/a",
                    "target": "P/b",
                    "message_id": 1,
                    "client_msg_id": label,
                },
            )
            ids[label] = store.commit_delivery_receipt_transition(
                kind="delivery_receipt_immediate",
                payload={
                    "message_seq": msg_seq,
                    "sender": "P/a",
                    "target": "P/b",
                    "message_id": 1,
                    "delivered": True,
                },
                notification={"type": "delivery_receipt", "target": "P/a", "phase": "immediate"},
                state="immediate_delivered",
            )
        store._conn.execute(
            "UPDATE delivery_receipt_outbox SET created_at = ? WHERE notification_id = ?",
            (old_ts, ids["old-waiting"]),
        )
        store._conn.execute(
            "UPDATE delivery_receipt_outbox SET created_at = ? WHERE notification_id = ?",
            (now, ids["recent-waiting"]),
        )
        store.retire_delivery_notification(
            ids["old-retired"], reason="ephemeral_sender", now=old_ts
        )
        store._conn.commit()
    finally:
        store.close()

    rejected = run_cli("compact", str(db), "--all", "--undelivered-receipt-ttl-seconds", "-5")
    assert rejected.returncode == 2
    assert "undelivered_receipt_ttl_seconds" in rejected.stderr

    ran = run_cli(
        "compact",
        str(db),
        "--all",
        "--undelivered-receipt-ttl-seconds",
        "604800",
        "--settled-outbox-seconds",
        "86400",
        "--archive-report",
        str(report),
    )
    assert ran.returncode == 0, ran.output
    expected_phrase = (
        "0 settled operation outbox row(s), 1 settled receipt outbox row(s), "
        "retired 1 waiting receipt outbox row(s)"
    )
    assert expected_phrase in ran.stdout
    html = report.read_text(encoding="utf-8")
    assert expected_phrase in html

    reopened = EventStore(db)
    try:
        rows = reopened._conn.execute(
            "SELECT notification_id, retired_reason FROM delivery_receipt_outbox"
        ).fetchall()
        assert dict(rows) == {
            ids["old-waiting"]: "sender_inactive_ttl",
            ids["recent-waiting"]: None,
        }
        assert reopened._conn.execute("SELECT COUNT(*) FROM delivery_receipts").fetchone()[0] == 3
    finally:
        reopened.close()


def test_cli_compact_outbox_only_runs_without_floor_and_event_flags_still_require_floor(
    tmp_path: Path,
) -> None:
    """Outbox-only ``synapse compact`` needs no floor; event/feed options still require one."""
    db = tmp_path / "outbox-no-floor.db"
    old_ts = 1_000.0
    now = time.time()
    store = EventStore(db)
    try:
        store.append("checkpoint", {"task_id": "T1", "checkpoint": "c0"}, ts=1.0)
        store.append("checkpoint", {"task_id": "T1", "checkpoint": "c1"}, ts=2.0)
        ids: dict[str, str] = {}
        for label in ("old-waiting", "recent-waiting", "old-retired"):
            msg_seq = store.commit_delivery_receipt_request(
                chat={"sender": "P/a", "target": "P/b", "payload": label},
                requested={
                    "sender": "P/a",
                    "target": "P/b",
                    "message_id": 1,
                    "client_msg_id": label,
                },
            )
            ids[label] = store.commit_delivery_receipt_transition(
                kind="delivery_receipt_immediate",
                payload={
                    "message_seq": msg_seq,
                    "sender": "P/a",
                    "target": "P/b",
                    "message_id": 1,
                    "delivered": True,
                },
                notification={"type": "delivery_receipt", "target": "P/a", "phase": "immediate"},
                state="immediate_delivered",
            )
        store._conn.execute(
            "UPDATE delivery_receipt_outbox SET created_at = ? WHERE notification_id = ?",
            (old_ts, ids["old-waiting"]),
        )
        store._conn.execute(
            "UPDATE delivery_receipt_outbox SET created_at = ? WHERE notification_id = ?",
            (now, ids["recent-waiting"]),
        )
        store.retire_delivery_notification(
            ids["old-retired"], reason="ephemeral_sender", now=old_ts
        )
        store._conn.commit()
    finally:
        store.close()

    # Combining outbox flags with an event knob or feed release still requires a floor.
    needs_floor_event = run_cli(
        "compact",
        str(db),
        "--settled-outbox-seconds",
        "86400",
        "--max-checkpoints-per-task",
        "1",
    )
    assert needs_floor_event.returncode == 2
    assert "needs a floor" in needs_floor_event.stderr

    needs_floor_feed = run_cli(
        "compact",
        str(db),
        "--settled-outbox-seconds",
        "86400",
        "--release-feed-consumer",
        "ghost",
    )
    assert needs_floor_feed.returncode == 2
    assert "needs a floor" in needs_floor_feed.stderr

    # Outbox-only invocation runs without --floor-seq or --all and leaves events intact.
    ran = run_cli(
        "compact",
        str(db),
        "--undelivered-receipt-ttl-seconds",
        "604800",
        "--settled-outbox-seconds",
        "86400",
    )
    assert ran.returncode == 0, ran.output
    assert (
        "compacted below seq 0: removed 0 checkpoint(s), 0 finding(s), 0 corrupt row(s), "
        "0 settled operation outbox row(s), 1 settled receipt outbox row(s), "
        "retired 1 waiting receipt outbox row(s)"
    ) in ran.stdout

    reopened = EventStore(db)
    try:
        checkpoints = [e for e in reopened.read_all() if e.kind == "checkpoint"]
        assert len(checkpoints) == 2
        assert not any(e.kind == "compaction_floor" for e in reopened.read_all())
        rows = dict(
            reopened._conn.execute(
                "SELECT notification_id, retired_reason FROM delivery_receipt_outbox"
            ).fetchall()
        )
        assert rows == {
            ids["old-waiting"]: "sender_inactive_ttl",
            ids["recent-waiting"]: None,
        }
    finally:
        reopened.close()
