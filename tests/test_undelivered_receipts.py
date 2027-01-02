# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — undelivered receipt outbox retirement, routing, and no-wake regressions
"""Verify receipt outbox lifecycle rules, bounded ``-tx`` replay, and real arm/wait quietness."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel import cli, cli_arm, cli_messaging
from synapse_channel.core.handlers.delivery_feedback import (
    deliver_pending_receipt_notifications,
    deliver_registration_receipt_notifications,
)
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import DeliveryReceiptState, EventStore
from synapse_channel.core.persistence_receipt_outbox import (
    RETIRED_REASON_EPHEMERAL_SENDER,
    RETIRED_REASON_MAILBOX_CLOSED,
    RETIRED_REASON_SUPERSEDED,
)
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.waiter_identity import (
    DEFAULT_UNDELIVERED_RECEIPT_TTL_SECONDS,
    is_ephemeral_send_name,
)


def _assert_plan_indexed(
    connection: sqlite3.Connection, sql: str, params: Sequence[Any] = ()
) -> None:
    """Assert that ``EXPLAIN QUERY PLAN`` for ``sql`` uses an index and performs no full scan."""
    details = [
        str(row[3])
        for row in connection.execute(f"EXPLAIN QUERY PLAN {sql}", tuple(params)).fetchall()
    ]
    assert details, f"empty query plan for: {sql}"
    for detail in details:
        assert not (detail.startswith("SCAN events") and "USING" not in detail), (
            f"unindexed scan on events: {sql} -> {detail}"
        )
        assert not (detail.startswith("SCAN delivery_receipt_outbox") and "USING" not in detail), (
            f"unindexed scan on delivery_receipt_outbox: {sql} -> {detail}"
        )
    assert any(
        token in detail
        for detail in details
        for token in ("USING INDEX", "USING COVERING INDEX", "INTEGER PRIMARY KEY")
    ), f"expected indexed query plan: {sql} -> {details}"


def _seed_pending_receipt(
    store: EventStore,
    *,
    sender: str,
    target: str,
    msg_id: int,
    phase: str = "deferred",
    created_at: float | None = None,
    settle_immediate: bool = True,
) -> tuple[int, str]:
    """Commit one receipt-requested chat and one outbox notification for ``sender``."""
    seq = store.commit_delivery_receipt_request(
        chat={"sender": sender, "target": target, "msg_id": msg_id, "payload": f"m-{msg_id}"},
        requested={"sender": sender, "target": target, "message_id": msg_id},
    )
    imm_id = store.commit_delivery_receipt_transition(
        kind=EventKind.DELIVERY_RECEIPT_IMMEDIATE,
        payload={
            "sender": sender,
            "target": target,
            "message_id": msg_id,
            "message_seq": seq,
            "delivered": False,
        },
        notification={
            "type": MessageType.DELIVERY_RECEIPT,
            "target": sender,
            "message_target": target,
            "message_id": msg_id,
            "message_seq": seq,
            "delivered": False,
            "deferred": False,
        },
        state="pending",
    )
    if settle_immediate:
        store.mark_delivery_notification_attempt(imm_id, delivered=True)
    if phase == "immediate":
        notif_id = imm_id
    else:
        kind = (
            EventKind.DELIVERY_RECEIPT_DEFERRED
            if phase == "deferred"
            else EventKind.DELIVERY_RECEIPT_EXPIRED
        )
        state: DeliveryReceiptState = "deferred" if phase == "deferred" else "expired"
        notif_id = store.commit_delivery_receipt_transition(
            kind=kind,
            payload={
                "sender": sender,
                "target": target,
                "message_id": msg_id,
                "message_seq": seq,
                "delivered": phase == "deferred",
                "deferred": True,
                "expired": phase == "expired",
            },
            notification={
                "type": MessageType.DELIVERY_RECEIPT,
                "target": sender,
                "message_target": target,
                "message_id": msg_id,
                "message_seq": seq,
                "delivered": phase == "deferred",
                "deferred": True,
                "expired": phase == "expired",
            },
            state=state,
        )
    if created_at is not None:
        with store.storage.lock, store.storage.connection:
            store.storage.connection.execute(
                "UPDATE delivery_receipt_outbox SET created_at = ? WHERE notification_id = ?",
                (created_at, notif_id),
            )
    return seq, notif_id


async def _wait_outbox_delivered(store: EventStore, notification_ids: Sequence[str]) -> None:
    """Wait until every notification in ``notification_ids`` has ``delivered_at IS NOT NULL``."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + HANG_GUARD_SECONDS
    while loop.time() < deadline:
        with store.storage.lock:
            rows = [
                store.storage.connection.execute(
                    "SELECT delivered_at FROM delivery_receipt_outbox WHERE notification_id = ?",
                    (nid,),
                ).fetchone()
                for nid in notification_ids
            ]
        if all(row is not None and row[0] is not None for row in rows):
            return
        await asyncio.sleep(0.01)
    raise TimeoutError(f"outbox notifications not delivered: {notification_ids}")


async def _wait_connected(hub: SynapseHub, agent_name: str) -> None:
    """Wait until ``agent_name`` holds a live socket on ``hub``."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + HANG_GUARD_SECONDS
    while loop.time() < deadline:
        if agent_name in hub.clients.agent_sockets:
            return
        await asyncio.sleep(0.01)
    raise TimeoutError(f"agent did not connect: {agent_name}")


def test_is_ephemeral_send_name_matches_only_send_digits() -> None:
    assert is_ephemeral_send_name("send-12345") is True
    assert is_ephemeral_send_name("send-0") is True
    assert is_ephemeral_send_name("send-") is False
    assert is_ephemeral_send_name("send-helper") is False
    assert is_ephemeral_send_name("P/send-123") is False


def test_legacy_outbox_migration_backfills_retires_and_reopens_without_writes(
    tmp_path: Path,
) -> None:
    """Legacy 7-column outbox migrates once and reopens with zero writes or event scans."""
    db = tmp_path / "legacy.db"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(
            "CREATE TABLE events ("
            "seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, "
            "kind TEXT NOT NULL, payload TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE delivery_receipts ("
            "message_seq INTEGER PRIMARY KEY, sender TEXT NOT NULL, target TEXT NOT NULL, "
            "message_id INTEGER NOT NULL, client_msg_id TEXT NOT NULL, state TEXT NOT NULL, "
            "delivered INTEGER, deferred INTEGER NOT NULL, acked_by TEXT NOT NULL, "
            "updated_event_seq INTEGER NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE delivery_receipt_outbox ("
            "notification_id TEXT PRIMARY KEY, message_seq INTEGER NOT NULL, "
            "phase TEXT NOT NULL, sender TEXT NOT NULL, frame_json TEXT NOT NULL, "
            "attempts INTEGER NOT NULL DEFAULT 0, delivered_at REAL)"
        )
        rows = [
            (1, 100.0, "chat", {"sender": "P/live", "target": "P/dst", "msg_id": 1}),
            (
                2,
                101.0,
                "delivery_receipt_expired",
                {"sender": "P/live", "target": "P/dst", "message_id": 1, "message_seq": 1},
            ),
            (3, 200.0, "chat", {"sender": "send-4242", "target": "P/dst", "msg_id": 2}),
            (
                4,
                201.0,
                "delivery_receipt_expired",
                {"sender": "send-4242", "target": "P/dst", "message_id": 2, "message_seq": 3},
            ),
            (5, 300.0, "chat", {"sender": "P/closed-tx", "target": "P/dst", "msg_id": 3}),
            (
                6,
                301.0,
                "delivery_receipt_deferred",
                {"sender": "P/closed-tx", "target": "P/dst", "message_id": 3, "message_seq": 5},
            ),
            (
                7,
                400.0,
                "mailbox_handover",
                {"action": "close", "from": "P/closed", "to": None, "through_seq": 6},
            ),
            (8, 450.0, "chat", {"sender": "P/closed", "target": "P/dst", "msg_id": 4}),
            (
                9,
                451.0,
                "delivery_receipt_deferred",
                {"sender": "P/closed", "target": "P/dst", "message_id": 4, "message_seq": 8},
            ),
        ]
        for seq, ts, kind, payload in rows:
            conn.execute(
                "INSERT INTO events VALUES (?, ?, ?, ?)", (seq, ts, kind, json.dumps(payload))
            )
        conn.execute(
            "INSERT INTO delivery_receipts VALUES "
            "(1, 'P/live', 'P/dst', 1, '', 'expired', 0, 1, '', 2)"
        )
        conn.execute(
            "INSERT INTO delivery_receipts VALUES "
            "(3, 'send-4242', 'P/dst', 2, '', 'expired', 0, 1, '', 4)"
        )
        conn.execute(
            "INSERT INTO delivery_receipts VALUES "
            "(5, 'P/closed-tx', 'P/dst', 3, '', 'deferred', 1, 1, 'P/dst', 6)"
        )
        conn.execute(
            "INSERT INTO delivery_receipts VALUES "
            "(8, 'P/closed', 'P/dst', 4, '', 'deferred', 1, 1, 'P/dst', 9)"
        )
        frame = json.dumps({"type": "delivery_receipt"})
        conn.executemany(
            "INSERT INTO delivery_receipt_outbox VALUES (?, ?, ?, ?, ?, 0, NULL)",
            [
                ("delivery-receipt:1:pending", 1, "immediate", "P/live", frame),
                ("delivery-receipt:1:expired", 1, "expired", "P/live", frame),
                ("delivery-receipt:3:expired", 3, "expired", "send-4242", frame),
                ("delivery-receipt:5:deferred", 5, "deferred", "P/closed-tx", frame),
                ("delivery-receipt:8:deferred", 8, "deferred", "P/closed", frame),
            ],
        )
        conn.commit()

    with EventStore(db) as store:
        with store.storage.lock:
            outbox = {
                row[0]: (row[1], row[2], row[3])
                for row in store.storage.connection.execute(
                    "SELECT notification_id, created_at, retired_at, retired_reason "
                    "FROM delivery_receipt_outbox"
                ).fetchall()
            }
        # Zero rows deleted on hub open; post-handover row 8 survives open reconciliation.
        assert len(outbox) == 5
        assert outbox["delivery-receipt:1:pending"] == (101.0, 101.0, RETIRED_REASON_SUPERSEDED)
        assert outbox["delivery-receipt:1:expired"] == (101.0, None, None)
        assert outbox["delivery-receipt:3:expired"] == (
            201.0,
            201.0,
            RETIRED_REASON_EPHEMERAL_SENDER,
        )
        assert outbox["delivery-receipt:5:deferred"] == (
            301.0,
            400.0,
            RETIRED_REASON_MAILBOX_CLOSED,
        )
        assert outbox["delivery-receipt:8:deferred"] == (451.0, None, None)
        waiting = store.pending_delivery_notifications()
        assert [row.notification_id for row in waiting] == [
            "delivery-receipt:1:expired",
            "delivery-receipt:8:deferred",
        ]

    with closing(sqlite3.connect(db)) as observer:
        data_before = int(observer.execute("PRAGMA data_version").fetchone()[0])
        schema_before = int(observer.execute("PRAGMA schema_version").fetchone()[0])
        with EventStore(db) as reopened:
            assert int(reopened.storage.connection.total_changes) == 0
            assert reopened.storage.connection.in_transaction is False
            with reopened.storage.lock:
                _assert_plan_indexed(
                    reopened.storage.connection,
                    "SELECT seq, kind, payload FROM events WHERE kind IN ("
                    "'delivery_receipt_deferred', 'delivery_receipt_expired', "
                    "'delivery_receipt_immediate', 'delivery_receipt_requested') "
                    "AND seq > ? ORDER BY seq",
                    (0,),
                )
                _assert_plan_indexed(
                    reopened.storage.connection,
                    "SELECT 1 FROM delivery_receipt_outbox WHERE created_at IS NULL LIMIT 1",
                )
                _assert_plan_indexed(
                    reopened.storage.connection,
                    "SELECT DISTINCT sender FROM delivery_receipt_outbox "
                    "WHERE delivered_at IS NULL AND retired_at IS NULL",
                )
                _assert_plan_indexed(
                    reopened.storage.connection,
                    "SELECT 1 FROM delivery_receipt_outbox AS o "
                    "JOIN delivery_receipts AS r ON r.message_seq = o.message_seq "
                    "WHERE o.delivered_at IS NULL AND o.retired_at IS NULL "
                    "AND o.phase = 'immediate' AND r.state IN ('deferred', 'expired') LIMIT 1",
                )
                _assert_plan_indexed(
                    reopened.storage.connection,
                    "SELECT ts, payload FROM events WHERE kind = 'mailbox_handover' ORDER BY seq",
                )
                _assert_plan_indexed(
                    reopened.storage.connection,
                    "SELECT 1 FROM delivery_receipt_outbox "
                    "WHERE delivered_at IS NULL AND retired_at IS NULL "
                    "AND sender = ? AND created_at <= ? LIMIT 1",
                    ("P/closed", 400.0),
                )
        data_after = int(observer.execute("PRAGMA data_version").fetchone()[0])
        schema_after = int(observer.execute("PRAGMA schema_version").fetchone()[0])

    assert data_after == data_before
    assert schema_after == schema_before

    # Reopening does not block even while another SQLite writer holds BEGIN IMMEDIATE.
    with closing(sqlite3.connect(db)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        with EventStore(db) as reopened:
            assert int(reopened.storage.connection.total_changes) == 0
            assert [row.notification_id for row in reopened.pending_delivery_notifications()] == [
                "delivery-receipt:1:expired",
                "delivery-receipt:8:deferred",
            ]
        writer.rollback()


async def test_eviction_attempts_evicted_sender_and_retires_superseded_immediate(
    tmp_path: Path,
) -> None:
    """Evicting another sender's pending receipt notifies them live and supersedes immediate."""
    store = EventStore(tmp_path / "evict.db")
    try:
        hub = SynapseHub(journal=store)
        hub.pending_receipts.max_entries = 1
        async with running_hub(hub) as (_hub, uri):
            alice = await connect_agent("P/alice", uri)
            bob = await connect_agent("P/bob", uri)
            try:
                await alice.agent.send_message(
                    MessageType.CHAT,
                    target="P/offline-a",
                    payload="first",
                    receipt_requested=True,
                )
                immediate = await alice.recorder.wait_for(
                    lambda frame: (
                        frame.get("type") == MessageType.DELIVERY_RECEIPT
                        and frame.get("message_target") == "P/offline-a"
                        and frame.get("delivered") is False
                        and not frame.get("expired")
                    )
                )
                first_seq = int(immediate["message_seq"])
                # Simulate an undelivered immediate row so supersession on eviction is exercised.
                with store.storage.lock, store.storage.connection:
                    store.storage.connection.execute(
                        "UPDATE delivery_receipt_outbox SET delivered_at = NULL "
                        "WHERE message_seq = ? AND phase = 'immediate'",
                        (first_seq,),
                    )

                await bob.agent.send_message(
                    MessageType.CHAT,
                    target="P/offline-b",
                    payload="evict-trigger",
                    receipt_requested=True,
                )
                expired_frame = await alice.recorder.wait_for(
                    lambda frame: (
                        frame.get("type") == MessageType.DELIVERY_RECEIPT
                        and frame.get("message_seq") == first_seq
                        and frame.get("expired") is True
                    )
                )
                assert expired_frame["reason"] == "pending_window_evicted"
                await _wait_outbox_delivered(store, [f"delivery-receipt:{first_seq}:expired"])
                with store.storage.lock:
                    rows = {
                        row[0]: (row[1], row[2], row[3], row[4])
                        for row in store.storage.connection.execute(
                            "SELECT phase, attempts, delivered_at, retired_at, retired_reason "
                            "FROM delivery_receipt_outbox WHERE message_seq = ?",
                            (first_seq,),
                        ).fetchall()
                    }
                assert rows["expired"][0] >= 1
                assert rows["expired"][1] is not None
                assert rows["immediate"][2] is not None
                assert rows["immediate"][3] == RETIRED_REASON_SUPERSEDED
            finally:
                await close_agents(alice, bob)
    finally:
        store.close()


async def test_ephemeral_send_pid_retires_without_pid_reuse_leak(tmp_path: Path) -> None:
    """Connected ``send-<pid>`` hears late verdicts; failed attempts retire gone sockets."""
    store = EventStore(tmp_path / "ephemeral.db")
    try:
        # Transition rows start waiting (not pre-retired) so a live socket can receive them.
        seq_seeded, seeded_id = _seed_pending_receipt(
            store, sender="send-98764", target="P/dst", msg_id=1, phase="expired"
        )
        agg_seeded = store.delivery_receipt_aggregate(seq_seeded)
        assert agg_seeded is not None and agg_seeded.state == "expired"
        assert [
            row.notification_id for row in store.pending_delivery_notifications(sender="send-98764")
        ] == [seeded_id]

        # A non-digit name starting with send- is NOT treated as ephemeral.
        _seq_named, named_id = _seed_pending_receipt(
            store, sender="send-helper", target="P/dst", msg_id=2, phase="expired"
        )
        assert [
            row.notification_id
            for row in store.pending_delivery_notifications(sender="send-helper")
        ] == [named_id]

        hub = SynapseHub(journal=store)
        async with running_hub(hub) as (_hub, uri):
            # 1) A still-connected send-<pid> program hears a late deferred verdict live.
            live_sender = await connect_agent("send-98765", uri)
            try:
                await live_sender.agent.send_message(
                    MessageType.CHAT,
                    target="P/dst-live",
                    payload="stay-connected",
                    receipt_requested=True,
                )
                imm_live = await live_sender.recorder.wait_for(
                    lambda frame: (
                        frame.get("type") == MessageType.DELIVERY_RECEIPT
                        and frame.get("message_target") == "P/dst-live"
                        and not frame.get("deferred")
                    )
                )
                live_seq = int(imm_live["message_seq"])

                dst_live = await connect_agent("P/dst-live", uri)
                try:
                    await dst_live.agent.send_message(MessageType.ACK, seq=live_seq)
                    deferred_frame = await live_sender.recorder.wait_for(
                        lambda frame: (
                            frame.get("type") == MessageType.DELIVERY_RECEIPT
                            and frame.get("message_seq") == live_seq
                            and frame.get("deferred") is True
                            and frame.get("delivered") is True
                        )
                    )
                    assert deferred_frame["recipients"] == ["P/dst-live"]
                finally:
                    await close_agents(dst_live)
            finally:
                await close_agents(live_sender)

            await _wait_outbox_delivered(store, [f"delivery-receipt:{live_seq}:deferred"])
            with store.storage.lock:
                live_row = store.storage.connection.execute(
                    "SELECT delivered_at, retired_at, retired_reason "
                    "FROM delivery_receipt_outbox WHERE notification_id = ?",
                    (f"delivery-receipt:{live_seq}:deferred",),
                ).fetchone()
            assert live_row is not None and live_row[0] is not None
            assert live_row[1] is None and live_row[2] is None

            # 2) Once send-<pid> disconnects, a late verdict fails delivery and retires it.
            gone_sender = await connect_agent("send-98766", uri)
            try:
                await gone_sender.agent.send_message(
                    MessageType.CHAT,
                    target="P/dst-gone",
                    payload="leave-early",
                    receipt_requested=True,
                )
                imm_gone = await gone_sender.recorder.wait_for(
                    lambda frame: (
                        frame.get("type") == MessageType.DELIVERY_RECEIPT
                        and frame.get("message_target") == "P/dst-gone"
                        and not frame.get("deferred")
                    )
                )
                gone_seq = int(imm_gone["message_seq"])
            finally:
                await close_agents(gone_sender)

            dst_gone = await connect_agent("P/dst-gone", uri)
            try:
                await dst_gone.agent.send_message(MessageType.ACK, seq=gone_seq)
                loop = asyncio.get_running_loop()
                deadline = loop.time() + HANG_GUARD_SECONDS
                while loop.time() < deadline:
                    agg_gone = store.delivery_receipt_aggregate(gone_seq)
                    if agg_gone is not None and agg_gone.state == "deferred":
                        if not store.pending_delivery_notifications(sender="send-98766"):
                            break
                    await asyncio.sleep(0.01)
            finally:
                await close_agents(dst_gone)

            agg_gone = store.delivery_receipt_aggregate(gone_seq)
            assert agg_gone is not None and agg_gone.state == "deferred"
            assert store.pending_delivery_notifications(sender="send-98766") == ()
            with store.storage.lock:
                gone_row = store.storage.connection.execute(
                    "SELECT attempts, delivered_at, retired_at, retired_reason "
                    "FROM delivery_receipt_outbox WHERE notification_id = ?",
                    (f"delivery-receipt:{gone_seq}:deferred",),
                ).fetchone()
            assert gone_row is not None
            assert gone_row[0] == 1 and gone_row[1] is None and gone_row[2] is not None
            assert gone_row[3] == RETIRED_REASON_EPHEMERAL_SENDER

            # 3) A later process reusing send-98764 retires any unattempted stale row on connect.
            reused = await connect_agent("send-98764", uri)
            try:
                await asyncio.sleep(0.1)
                receipts = [
                    frame
                    for frame in reused.recorder.messages
                    if frame.get("type") == MessageType.DELIVERY_RECEIPT
                ]
                assert receipts == []
            finally:
                await close_agents(reused)

            assert store.pending_delivery_notifications(sender="send-98764") == ()
            with store.storage.lock:
                reused_row = store.storage.connection.execute(
                    "SELECT delivered_at, retired_at, retired_reason "
                    "FROM delivery_receipt_outbox WHERE notification_id = ?",
                    (seeded_id,),
                ).fetchone()
            assert reused_row is not None and reused_row[0] is None and reused_row[1] is not None
            assert reused_row[2] == RETIRED_REASON_EPHEMERAL_SENDER
    finally:
        store.close()


async def test_seat_connect_drains_at_most_100_recent_tx_notices_oldest_first(
    tmp_path: Path,
) -> None:
    """Condition (a): seat gets at most 100 ``-tx`` notices younger than 7d, oldest first."""
    store = EventStore(tmp_path / "noflood.db")
    try:
        now = time.time()
        old_base = now - DEFAULT_UNDELIVERED_RECEIPT_TTL_SECONDS - 3600.0
        recent_base = now - 3600.0
        old_ids: list[str] = []
        recent_msg_ids: list[int] = []
        for index in range(15):
            _seq, nid = _seed_pending_receipt(
                store,
                sender="P/seat-tx",
                target="P/other",
                msg_id=1000 + index,
                phase="expired",
                created_at=old_base + index,
            )
            old_ids.append(nid)
        for index in range(120):
            msg_id = 2000 + index
            _seed_pending_receipt(
                store,
                sender="P/seat-tx",
                target="P/other",
                msg_id=msg_id,
                phase="expired",
                created_at=recent_base + index,
            )
            recent_msg_ids.append(msg_id)

        async with running_hub(SynapseHub(journal=store)) as (_hub, uri):
            # A waiter sidecar does not drain -tx notices.
            rx = await connect_agent("P/seat-rx", uri)
            try:
                await asyncio.sleep(0.1)
                rx_receipts = [
                    frame
                    for frame in rx.recorder.messages
                    if frame.get("type") == MessageType.DELIVERY_RECEIPT
                ]
                assert rx_receipts == []
            finally:
                await close_agents(rx)

            # First seat connect receives strictly the oldest 100 recent (< 7d) notices.
            seat = await connect_agent("P/seat", uri)
            try:
                await seat.recorder.wait_for(
                    lambda _frame: (
                        len(
                            [
                                item
                                for item in seat.recorder.messages
                                if item.get("type") == MessageType.DELIVERY_RECEIPT
                            ]
                        )
                        >= 100
                    )
                )
                await asyncio.sleep(0.1)
                first_batch = [
                    int(item["message_id"])
                    for item in seat.recorder.messages
                    if item.get("type") == MessageType.DELIVERY_RECEIPT
                ]
                assert first_batch == recent_msg_ids[:100]
            finally:
                await close_agents(seat)

            # Second connect receives the remaining 20 recent notices; the 15 old ones wait.
            seat_again = await connect_agent("P/seat", uri)
            try:
                await seat_again.recorder.wait_for(
                    lambda _frame: (
                        len(
                            [
                                item
                                for item in seat_again.recorder.messages
                                if item.get("type") == MessageType.DELIVERY_RECEIPT
                            ]
                        )
                        >= 20
                    )
                )
                await asyncio.sleep(0.1)
                second_batch = [
                    int(item["message_id"])
                    for item in seat_again.recorder.messages
                    if item.get("type") == MessageType.DELIVERY_RECEIPT
                ]
                assert second_batch == recent_msg_ids[100:]
            finally:
                await close_agents(seat_again)

        still_waiting = [
            row.notification_id for row in store.pending_delivery_notifications(sender="P/seat-tx")
        ]
        assert still_waiting == old_ids
    finally:
        store.close()


async def test_mailbox_handover_close_retires_seat_and_tx_notices(tmp_path: Path) -> None:
    """Rule 4: closing a mailbox retires waiting receipt notices for seat and ``-tx``."""
    store = EventStore(tmp_path / "handover.db")
    try:
        _s1, old_id = _seed_pending_receipt(
            store, sender="P/old", target="P/dst", msg_id=1, phase="expired"
        )
        _s2, old_tx_id = _seed_pending_receipt(
            store, sender="P/old-tx", target="P/dst", msg_id=2, phase="deferred"
        )
        _s3, keep_id = _seed_pending_receipt(
            store, sender="P/keep", target="P/dst", msg_id=3, phase="expired"
        )
        hub = SynapseHub(journal=store, mailbox_custodians={"P": "P/boss"})
        async with running_hub(hub) as (_hub, uri):
            peer = await connect_agent("X/peer", uri)
            boss = await connect_agent("P/boss", uri)
            try:
                await peer.agent.send_message(MessageType.CHAT, target="P/old", payload="pending")
                # Wait until the directed chat is journalled so close covers it.
                loop = asyncio.get_running_loop()
                deadline = loop.time() + HANG_GUARD_SECONDS
                while loop.time() < deadline:
                    if any(
                        ev.payload.get("target") == "P/old"
                        for ev in store.read_since(0, kinds=(EventKind.CHAT,))
                    ):
                        break
                    await asyncio.sleep(0.01)
                handover_fields: dict[str, Any] = {"from": "P/old", "reason": "seat ended"}
                await boss.agent.send_message(MessageType.MAILBOX_HANDOVER, **handover_fields)
                verdict = await boss.recorder.wait_for(
                    lambda frame: frame.get("type") == MessageType.MAILBOX_HANDOVER_RESULT
                )
                assert verdict["status"] == "applied"
            finally:
                await close_agents(peer, boss)

        assert [row.notification_id for row in store.pending_delivery_notifications()] == [keep_id]
        with store.storage.lock:
            retired = dict(
                store.storage.connection.execute(
                    "SELECT notification_id, retired_reason FROM delivery_receipt_outbox "
                    "WHERE notification_id IN (?, ?)",
                    (old_id, old_tx_id),
                ).fetchall()
            )
        assert retired == {
            old_id: RETIRED_REASON_MAILBOX_CLOSED,
            old_tx_id: RETIRED_REASON_MAILBOX_CLOSED,
        }
    finally:
        store.close()


async def test_returning_seat_after_mailbox_handover_keeps_new_notices_across_reopen(
    tmp_path: Path,
) -> None:
    """B1 regression: post-handover notices for a returning seat survive hub restart."""
    db = tmp_path / "handover_return.db"
    store = EventStore(db)
    try:
        _pre_seq, pre_id = _seed_pending_receipt(
            store, sender="P/ann", target="P/dst", msg_id=1, phase="deferred"
        )
        hub = SynapseHub(journal=store, mailbox_custodians={"P": "P/boss"})
        async with running_hub(hub) as (_hub, uri):
            peer = await connect_agent("X/peer", uri)
            boss = await connect_agent("P/boss", uri)
            try:
                await peer.agent.send_message(
                    MessageType.CHAT,
                    target="P/ann",
                    payload="before-close",
                    receipt_requested=True,
                )
                await peer.recorder.wait_for(
                    lambda frame: (
                        frame.get("type") == MessageType.DELIVERY_RECEIPT
                        and frame.get("message_target") == "P/ann"
                    )
                )
                handover_fields: dict[str, Any] = {"from": "P/ann", "reason": "seat rotated"}
                await boss.agent.send_message(MessageType.MAILBOX_HANDOVER, **handover_fields)
                verdict = await boss.recorder.wait_for(
                    lambda frame: frame.get("type") == MessageType.MAILBOX_HANDOVER_RESULT
                )
                assert verdict["status"] == "applied"
            finally:
                await close_agents(peer, boss)

            # P/ann and P/ann-tx return after the handover and send receipt-requested chats.
            ann = await connect_agent("P/ann", uri)
            ann_tx = await connect_agent("P/ann-tx", uri)
            try:
                await ann.agent.send_message(
                    MessageType.CHAT,
                    target="P/later",
                    payload="after-close-seat",
                    receipt_requested=True,
                )
                imm_ann = await ann.recorder.wait_for(
                    lambda frame: (
                        frame.get("type") == MessageType.DELIVERY_RECEIPT
                        and frame.get("message_target") == "P/later"
                    )
                )
                ann_seq = int(imm_ann["message_seq"])

                await ann_tx.agent.send_message(
                    MessageType.CHAT,
                    target="P/later",
                    payload="after-close-tx",
                    receipt_requested=True,
                )
                imm_tx = await ann_tx.recorder.wait_for(
                    lambda frame: (
                        frame.get("type") == MessageType.DELIVERY_RECEIPT
                        and frame.get("message_target") == "P/later"
                    )
                )
                ann_tx_seq = int(imm_tx["message_seq"])
            finally:
                await close_agents(ann, ann_tx)

            later = await connect_agent("P/later", uri)
            try:
                await later.agent.send_message(MessageType.ACK, seq=ann_seq)
                await later.agent.send_message(MessageType.ACK, seq=ann_tx_seq)
                loop = asyncio.get_running_loop()
                deadline = loop.time() + HANG_GUARD_SECONDS
                expected_ids = {
                    f"delivery-receipt:{ann_seq}:deferred",
                    f"delivery-receipt:{ann_tx_seq}:deferred",
                }
                while loop.time() < deadline:
                    waiting_ids = {
                        row.notification_id for row in store.pending_delivery_notifications()
                    }
                    if expected_ids <= waiting_ids:
                        break
                    await asyncio.sleep(0)
            finally:
                await close_agents(later)
    finally:
        store.close()

    # Reopen the store twice: pre-handover notice stays retired, post-handover notices stay waiting.
    ann_def_id = f"delivery-receipt:{ann_seq}:deferred"
    ann_tx_def_id = f"delivery-receipt:{ann_tx_seq}:deferred"
    with EventStore(db) as reopened_once:
        assert int(reopened_once.storage.connection.total_changes) == 0
        reopened_waiting = [
            row.notification_id for row in reopened_once.pending_delivery_notifications()
        ]
        assert reopened_waiting == [ann_def_id, ann_tx_def_id]
        with reopened_once.storage.lock:
            rows = dict(
                reopened_once.storage.connection.execute(
                    "SELECT notification_id, retired_reason FROM delivery_receipt_outbox "
                    "WHERE notification_id IN (?, ?, ?)",
                    (pre_id, ann_def_id, ann_tx_def_id),
                ).fetchall()
            )
        assert rows == {
            pre_id: RETIRED_REASON_MAILBOX_CLOSED,
            ann_def_id: None,
            ann_tx_def_id: None,
        }

    with EventStore(db) as reopened_twice:
        assert int(reopened_twice.storage.connection.total_changes) == 0
        async with running_hub(SynapseHub(journal=reopened_twice)) as (_hub, uri):
            ann_again = await connect_agent("P/ann", uri)
            try:
                await ann_again.recorder.wait_for(
                    lambda _frame: (
                        {
                            int(item["message_seq"])
                            for item in ann_again.recorder.messages
                            if item.get("type") == MessageType.DELIVERY_RECEIPT
                            and item.get("deferred") is True
                        }
                        == {ann_seq, ann_tx_seq}
                    )
                )
            finally:
                await close_agents(ann_again)
        await _wait_outbox_delivered(reopened_twice, [ann_def_id, ann_tx_def_id])


async def test_real_wait_and_arm_commands_never_wake_on_evicted_or_tx_receipt_notices(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Condition (b): real ``wait`` and ``arm`` ignore replayed ``-tx`` and evicted notices."""
    store = EventStore(tmp_path / "nowake.db")
    try:
        hub = SynapseHub(journal=store)
        hub.pending_receipts.max_entries = 2
        # Seed recent -tx deferred and expired notices waiting for P/seat connect.
        _s_tx_def, tx_def_id = _seed_pending_receipt(
            store, sender="P/seat-tx", target="P/other", msg_id=10, phase="deferred"
        )
        _s_tx_exp, tx_exp_id = _seed_pending_receipt(
            store, sender="P/seat-tx", target="P/other", msg_id=11, phase="expired"
        )

        async with running_hub(hub) as (live_hub, uri):
            sender_tx = await connect_agent("P/seat-tx", uri)
            sender_other = await connect_agent("P/other-sender", uri)
            try:
                # Queue two pending receipts (one from P/seat-tx, one from P/seat via store+hub).
                await sender_tx.agent.send_message(
                    MessageType.CHAT,
                    target="P/offline-1",
                    payload="tx-evict-me",
                    receipt_requested=True,
                )
                imm_tx = await sender_tx.recorder.wait_for(
                    lambda frame: (
                        frame.get("type") == MessageType.DELIVERY_RECEIPT
                        and frame.get("message_target") == "P/offline-1"
                    )
                )
                evict_tx_seq = int(imm_tx["message_seq"])
                await close_agents(sender_tx)

                # Connect P/seat briefly to enqueue a second pending receipt under P/seat itself.
                seat_once = await connect_agent("P/seat", uri)
                try:
                    await seat_once.agent.send_message(
                        MessageType.CHAT,
                        target="P/offline-2",
                        payload="seat-evict-me",
                        receipt_requested=True,
                    )
                    imm_seat = await seat_once.recorder.wait_for(
                        lambda frame: (
                            frame.get("type") == MessageType.DELIVERY_RECEIPT
                            and frame.get("message_target") == "P/offline-2"
                        )
                    )
                    evict_seat_seq = int(imm_seat["message_seq"])
                finally:
                    await close_agents(seat_once)

                # Re-seed two fresh waiting -tx notices so the real `wait` receives them on connect.
                _s_tx_new, tx_wait_id = _seed_pending_receipt(
                    store, sender="P/seat-tx", target="P/other", msg_id=12, phase="deferred"
                )
                assert tx_def_id and tx_exp_id

                # 1) Real `wait` parser + runner connected as P/seat itself.
                wait_args = cli.build_parser().parse_args(
                    [
                        "wait",
                        "--uri",
                        uri,
                        "--name",
                        "P/seat",
                        "--for",
                        "P/seat",
                        "--directed-only",
                        "--timeout",
                        str(HANG_GUARD_SECONDS),
                    ]
                )
                wait_task = asyncio.create_task(
                    cli_messaging._wait(
                        uri=wait_args.uri,
                        name=wait_args.name,
                        for_name=wait_args.for_name,
                        timeout=wait_args.timeout,
                        directed_only=wait_args.directed_only,
                        poll_interval=0.02,
                    )
                )
                await _wait_connected(live_hub, "P/seat")
                # Trigger eviction of BOTH P/seat-tx and P/seat while `wait` holds P/seat.
                await sender_other.agent.send_message(
                    MessageType.CHAT,
                    target="P/offline-3",
                    payload="evict-1",
                    receipt_requested=True,
                )
                await sender_other.agent.send_message(
                    MessageType.CHAT,
                    target="P/offline-4",
                    payload="evict-2",
                    receipt_requested=True,
                )
                await _wait_outbox_delivered(
                    store,
                    [
                        tx_wait_id,
                        f"delivery-receipt:{evict_tx_seq}:expired",
                        f"delivery-receipt:{evict_seat_seq}:expired",
                    ],
                )
                # It still waits. A chat would stay in the seat's mailbox and wake `arm` below.
                await asyncio.sleep(0.15)
                assert not wait_task.done()
                assert capsys.readouterr().out == ""
                wait_task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await wait_task

                # 2) Real `arm` parser + runner on P/seat (and a paired P/seat-rx waiter).
                _s_arm_tx, arm_tx_id = _seed_pending_receipt(
                    store, sender="P/seat-tx", target="P/other", msg_id=13, phase="expired"
                )
                arm_args = cli.build_parser().parse_args(
                    [
                        "arm",
                        "--uri",
                        uri,
                        "--name",
                        "P/seat",
                        "--for",
                        "P/seat",
                        "--directed-only",
                        "--max-wakes",
                        "1",
                        "--reconnect-delay",
                        "0",
                    ]
                )
                arm_seat = asyncio.create_task(
                    cli_arm._arm(
                        uri=arm_args.uri,
                        name=arm_args.name,
                        for_name=arm_args.for_name,
                        directed_only=arm_args.directed_only,
                        max_wakes=arm_args.max_wakes,
                        reconnect_delay=arm_args.reconnect_delay,
                    )
                )
                arm_rx = asyncio.create_task(
                    cli_arm._arm(
                        uri=uri,
                        name="P/seat-rx",
                        for_name="P/seat",
                        directed_only=True,
                        max_wakes=1,
                        reconnect_delay=0.0,
                        mailbox=True,
                    )
                )
                try:
                    await _wait_connected(live_hub, "P/seat")
                    await _wait_connected(live_hub, "P/seat-rx")
                    await _wait_outbox_delivered(store, [arm_tx_id])
                    # Also deliver a live deferred receipt for P/seat-tx while arm holds P/seat.
                    _s_live, live_tx_id = _seed_pending_receipt(
                        store, sender="P/seat-tx", target="P/other", msg_id=14, phase="deferred"
                    )
                    await deliver_pending_receipt_notifications(hub, sender="P/seat-tx")
                    await _wait_outbox_delivered(store, [live_tx_id])
                    await asyncio.sleep(0.15)
                    assert not arm_seat.done()
                    assert not arm_rx.done()
                    assert capsys.readouterr().out == ""

                    # Only a genuine directed chat wakes the armed sessions.
                    await sender_other.agent.chat("real wake", target="P/seat")
                    seat_code = await asyncio.wait_for(arm_seat, timeout=HANG_GUARD_SECONDS)
                    rx_code = await asyncio.wait_for(arm_rx, timeout=HANG_GUARD_SECONDS)
                    assert seat_code == 0
                    assert rx_code == 0
                    assert "P/other-sender: real wake" in capsys.readouterr().out
                finally:
                    for task in (arm_seat, arm_rx):
                        if not task.done():
                            task.cancel()
                            with pytest.raises(asyncio.CancelledError):
                                await task
            finally:
                await close_agents(sender_other)
    finally:
        store.close()


async def test_a_seat_leaves_the_notices_of_its_live_send_connection(tmp_path: Path) -> None:
    """While ``<seat>-tx`` is connected, its notices are its own; the seat gets them afterwards."""
    with closing(EventStore(tmp_path / "live-tx.db")) as store:
        async with running_hub(SynapseHub(journal=store)) as (hub, uri):
            sidecar = await connect_agent("P/seat-tx", uri)
            _seq, notice = _seed_pending_receipt(
                store, sender="P/seat-tx", target="P/b", msg_id=7, phase="expired"
            )
            seat = await connect_agent("P/seat", uri)
            await _wait_connected(hub, "P/seat")
            await seat.agent.send_message(MessageType.WHO_REQUEST)
            await seat.recorder.wait_for(
                lambda frame: frame.get("type") == MessageType.WHO_SNAPSHOT
            )
            assert [
                row.notification_id
                for row in store.pending_delivery_notifications(sender="P/seat-tx")
            ] == [notice]
            await close_agents(seat, sidecar)
            seat = await connect_agent("P/seat", uri)
            try:
                await _wait_outbox_delivered(store, [notice])
            finally:
                await close_agents(seat)


async def test_an_age_named_by_the_caller_counts_before_the_usual_one(tmp_path: Path) -> None:
    """A caller that asks for the last hour gets no older notice of a send-only name."""
    with closing(EventStore(tmp_path / "age.db")) as store:
        now = time.time()
        _old_seq, old = _seed_pending_receipt(
            store, sender="P/seat-tx", target="P/b", msg_id=1, created_at=now - 7200
        )
        _new_seq, new = _seed_pending_receipt(
            store, sender="P/seat-tx", target="P/b", msg_id=2, created_at=now - 60
        )
        async with running_hub(SynapseHub(journal=store)) as (hub, uri):
            sidecar = await connect_agent("P/seat-tx", uri)
            try:
                await _wait_connected(hub, "P/seat-tx")
                await _wait_outbox_delivered(store, [old, new])
                _late_seq, late = _seed_pending_receipt(
                    store, sender="P/seat-tx", target="P/b", msg_id=3, created_at=now - 7200
                )
                _next_seq, fresh = _seed_pending_receipt(
                    store, sender="P/seat-tx", target="P/b", msg_id=4, created_at=now - 60
                )
                await deliver_pending_receipt_notifications(
                    hub, sender="P/seat-tx", min_created_at=now - 3600
                )
                await _wait_outbox_delivered(store, [fresh])
                assert [
                    row.notification_id
                    for row in store.pending_delivery_notifications(sender="P/seat-tx")
                ] == [late]
            finally:
                await close_agents(sidecar)


async def test_a_one_shot_sender_connects_to_a_hub_without_a_journal() -> None:
    """Without a journal there is nothing to end, and the connection works as usual."""
    async with running_hub(SynapseHub()) as (hub, uri):
        sender = await connect_agent("send-4242", uri)
        try:
            await _wait_connected(hub, "send-4242")
            await sender.agent.send_message(MessageType.WHO_REQUEST)
            snapshot = await sender.recorder.wait_for(
                lambda frame: frame.get("type") == MessageType.WHO_SNAPSHOT
            )
            assert "send-4242" in str(snapshot)
            before = len(sender.recorder.messages)
            await deliver_registration_receipt_notifications(
                hub, sender="send-4242", websocket=hub.clients.agent_sockets["send-4242"]
            )
            await sender.agent.send_message(MessageType.WHO_REQUEST)
            await sender.recorder.wait_for(lambda _frame: len(sender.recorder.messages) > before)
            assert sender.recorder.messages[before].get("type") == MessageType.WHO_SNAPSHOT
        finally:
            await close_agents(sender)
