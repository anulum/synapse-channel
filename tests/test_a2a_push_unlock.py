# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — concurrency tests proving A2A push delivery runs outside the correlation lock
"""Verify webhook publication never holds the A2A correlation lock across network I/O."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import TypeVar

from a2a_server_helpers import RecordingAgent
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.a2a import JsonMap
from synapse_channel.a2a_correlation import (
    A2A_METADATA_CONTEXT_ID,
    A2A_METADATA_TASK_ID,
    A2AFrameCorrelator,
)
from synapse_channel.a2a_server import A2ABridge
from synapse_channel.a2a_store import A2ATaskStore

_T = TypeVar("_T")


def _run_while_blocked(
    fn: Callable[[], _T],
    peers: list[threading.Thread],
    *,
    timeout: float = HANG_GUARD_SECONDS / 2,
) -> _T:
    """Return what ``fn`` gives in a thread of its own while a delivery is held.

    The held delivery gives up after the whole guard. Half of it ends earlier, so a
    lock that is held across the delivery is still held when this wait gives up.
    """
    result: list[_T] = []
    errors: list[BaseException] = []

    def target() -> None:
        try:
            result.append(fn())
        except BaseException as exc:
            errors.append(exc)

    peer = threading.Thread(target=target)
    peers.append(peer)
    peer.start()
    peer.join(timeout=timeout)
    assert not peer.is_alive(), "correlation lock was held across push delivery"
    if errors:
        raise errors[0]
    return result[0]


def _create_working_with_webhook(
    bridge: A2ABridge, *, message_id: str, webhook_url: str
) -> JsonMap:
    task = bridge.send_message(
        {
            "message": {
                "messageId": message_id,
                "role": "ROLE_USER",
                "parts": [{"text": f"work {message_id}"}],
            },
            "configuration": {
                "taskPushNotificationConfig": {
                    "pushNotificationConfig": {"webhookUrl": webhook_url}
                }
            },
        }
    )["task"]
    assert isinstance(task, dict)
    return task


def _blocking_bridge(
    *, block_task_id_holder: list[str], entered: threading.Event, release: threading.Event
) -> tuple[A2ABridge, list[str]]:
    delivered: list[str] = []

    def deliver(delivery: JsonMap) -> None:
        task_id = str(delivery["payload"]["task"]["id"])
        delivered.append(task_id)
        if block_task_id_holder and task_id == block_task_id_holder[0]:
            entered.set()
            assert release.wait(timeout=HANG_GUARD_SECONDS)

    bridge = A2ABridge(
        agent=RecordingAgent(),
        agent_card={},
        target="PROJ/worker",
        store=A2ATaskStore(),
        push_deliverer=deliver,
        task_timeout_seconds=10.0,
    )
    return bridge, delivered


def test_handle_synapse_frame_releases_correlation_lock_before_push_delivery() -> None:
    """A slow webhook during reply completion cannot block concurrent task cancellation."""
    entered = threading.Event()
    release = threading.Event()
    block_ids: list[str] = []
    peers: list[threading.Thread] = []
    bridge, delivered = _blocking_bridge(
        block_task_id_holder=block_ids, entered=entered, release=release
    )
    task_a = _create_working_with_webhook(bridge, message_id="m-a", webhook_url="https://a.test/h")
    task_b = _create_working_with_webhook(bridge, message_id="m-b", webhook_url="https://b.test/h")
    block_ids.append(str(task_a["id"]))

    worker = threading.Thread(
        target=bridge.handle_synapse_frame,
        args=(
            {
                "type": "chat",
                "sender": "PROJ/worker",
                "payload": "done",
                "metadata": {
                    A2A_METADATA_TASK_ID: task_a["id"],
                    A2A_METADATA_CONTEXT_ID: task_a["contextId"],
                },
            },
        ),
    )
    worker.start()
    try:
        assert entered.wait(timeout=HANG_GUARD_SECONDS), "blocking webhook did not start"
        cancelled = _run_while_blocked(lambda: bridge.cancel_task(str(task_b["id"])), peers)
        assert cancelled is not None
        assert cancelled["status"]["state"] == "TASK_STATE_CANCELED"
    finally:
        release.set()
        worker.join(timeout=HANG_GUARD_SECONDS)
        for peer in peers:
            peer.join(timeout=HANG_GUARD_SECONDS)
    assert not worker.is_alive()
    assert str(task_a["id"]) in delivered
    assert str(task_b["id"]) in delivered


def test_cancel_task_releases_correlation_lock_before_push_delivery() -> None:
    """A slow webhook during cancel_task cannot block concurrent completion of another task."""
    entered = threading.Event()
    release = threading.Event()
    block_ids: list[str] = []
    peers: list[threading.Thread] = []
    bridge, delivered = _blocking_bridge(
        block_task_id_holder=block_ids, entered=entered, release=release
    )
    task_a = _create_working_with_webhook(bridge, message_id="m-a", webhook_url="https://a.test/h")
    task_b = _create_working_with_webhook(bridge, message_id="m-b", webhook_url="https://b.test/h")
    block_ids.append(str(task_a["id"]))

    worker = threading.Thread(target=bridge.cancel_task, args=(str(task_a["id"]),))
    worker.start()
    try:
        assert entered.wait(timeout=HANG_GUARD_SECONDS), "blocking webhook did not start"
        _run_while_blocked(
            lambda: bridge.handle_synapse_frame(
                {
                    "type": "chat",
                    "sender": "PROJ/worker",
                    "payload": "reply-b",
                    "metadata": {
                        A2A_METADATA_TASK_ID: task_b["id"],
                        A2A_METADATA_CONTEXT_ID: task_b["contextId"],
                    },
                }
            ),
            peers,
        )
        completed = bridge.get_task(str(task_b["id"]))
        assert completed is not None
        assert completed["status"]["state"] == "TASK_STATE_COMPLETED"
    finally:
        release.set()
        worker.join(timeout=HANG_GUARD_SECONDS)
        for peer in peers:
            peer.join(timeout=HANG_GUARD_SECONDS)
    assert not worker.is_alive()
    assert str(task_a["id"]) in delivered
    assert str(task_b["id"]) in delivered


def test_expire_timed_out_tasks_releases_correlation_lock_before_push_delivery() -> None:
    """A slow webhook during timeout expiry cannot block concurrent cancellation of another task."""
    entered = threading.Event()
    release = threading.Event()
    block_ids: list[str] = []
    peers: list[threading.Thread] = []
    bridge, delivered = _blocking_bridge(
        block_task_id_holder=block_ids, entered=entered, release=release
    )
    task_a = _create_working_with_webhook(bridge, message_id="m-a", webhook_url="https://a.test/h")
    task_b = _create_working_with_webhook(bridge, message_id="m-b", webhook_url="https://b.test/h")
    stored_a = bridge.store.get(str(task_a["id"]))
    assert stored_a is not None
    stored_a["metadata"]["updatedAt"] = time.time() - 60.0
    bridge.store.put(stored_a)
    block_ids.append(str(task_a["id"]))

    worker = threading.Thread(target=bridge.expire_timed_out_tasks)
    worker.start()
    try:
        assert entered.wait(timeout=HANG_GUARD_SECONDS), "blocking webhook did not start"
        cancelled = _run_while_blocked(lambda: bridge.cancel_task(str(task_b["id"])), peers)
        assert cancelled is not None
        assert cancelled["status"]["state"] == "TASK_STATE_CANCELED"
    finally:
        release.set()
        worker.join(timeout=HANG_GUARD_SECONDS)
        for peer in peers:
            peer.join(timeout=HANG_GUARD_SECONDS)
    assert not worker.is_alive()
    assert str(task_a["id"]) in delivered
    assert str(task_b["id"]) in delivered


def test_correlator_without_separate_publisher_keeps_inline_write_status_publish() -> None:
    """Direct A2AFrameCorrelator callers omitting ``publish`` keep publishing via write_status."""
    store = A2ATaskStore()
    task: JsonMap = {
        "id": "t-direct",
        "contextId": "ctx-1",
        "status": {"state": "TASK_STATE_WORKING"},
        "metadata": {"synapseTarget": "PROJ/worker"},
        "history": [],
    }
    store.put(task)
    publish_flags: list[bool] = []

    def write_status(
        task: JsonMap,
        *,
        state: str,
        message: JsonMap | None = None,
        publish: bool = True,
    ) -> JsonMap:
        publish_flags.append(publish)
        task["status"] = {"state": state, **({"message": message} if message else {})}
        return store.put(task)

    correlator = A2AFrameCorrelator(
        agent=RecordingAgent(),
        store=store,
        run=lambda coro, **_kw: coro.close(),
        write_status=write_status,
    )
    correlator.handle_frame(
        {
            "type": "chat",
            "sender": "PROJ/worker",
            "payload": "inline",
            "metadata": {A2A_METADATA_TASK_ID: "t-direct", A2A_METADATA_CONTEXT_ID: "ctx-1"},
        }
    )
    assert publish_flags == [True]
