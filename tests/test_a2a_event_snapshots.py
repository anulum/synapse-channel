# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — durable A2A event snapshot ownership
"""Exercise event ownership across file checkpoints and bounded subscriber replay."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.a2a import JsonMap
from synapse_channel.a2a_errors import A2AStoreError
from synapse_channel.a2a_events import A2ATaskEvents
from synapse_channel.a2a_http import make_a2a_http_server
from synapse_channel.a2a_push_delivery import PushDeliveryAttempt, PushDeliveryState
from synapse_channel.a2a_server import A2ABridge
from synapse_channel.a2a_store import A2ATaskStore
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.protocol import MAX_DOCUMENT_DEPTH


@pytest.mark.parametrize("boundary", ["append", "single", "all"])
def test_editing_an_event_cannot_rewrite_a_later_checkpoint(tmp_path: Path, boundary: str) -> None:
    """A caller can edit nested task data without changing this or the next replay."""
    path = tmp_path / "tasks.json"
    store = A2ATaskStore(path)
    event: JsonMap = {
        "task": {
            "id": "a",
            "status": {"state": "TASK_STATE_WORKING"},
            "parts": [{"text": "original"}],
        }
    }
    store.append_event("a", event)
    expected = A2ATaskStore(path).event_history("a")
    if boundary == "single":
        event = store.event_history("a")[0]
    elif boundary == "all":
        event = store.all_event_history()["a"][0]
    event["task"]["parts"][0]["text"] = "edited"
    event["task"]["status"]["state"] = "TASK_STATE_CANCELED"
    store.append_event("b", {"task": {"id": "b"}})
    reopened = A2ATaskStore(path)
    assert reopened.event_history("a") == expected
    assert store.event_history("a") == expected
    assert A2ATaskEvents(durable_store=reopened).history_for("a") == expected


def test_reseed_replaces_stale_events_and_replays_only_the_retained_tail(tmp_path: Path) -> None:
    """An empty history clears stale replay without losing another task's terminal state."""
    path = tmp_path / "tasks.json"
    writer = A2ATaskEvents(durable_store=A2ATaskStore(path))
    for state in ("TASK_STATE_SUBMITTED", "TASK_STATE_WORKING", "TASK_STATE_COMPLETED"):
        writer.publish("a", {"id": "a", "status": {"state": state}})
    snapshot = A2ATaskStore(path).all_event_history()
    snapshot["b"] = []
    replay = A2ATaskEvents(max_history_events=2)
    replay.publish("b", {"id": "b", "status": {"state": "TASK_STATE_WORKING"}})
    replay.seed_history(snapshot)
    snapshot["a"][-1]["task"]["status"]["state"] = "TASK_STATE_CANCELED"
    current: JsonMap = {"id": "a", "status": {"state": "TASK_STATE_COMPLETED"}}
    received = replay.subscribe("a", current, wait_seconds=0.0, default_wait_seconds=0.0)
    assert [event["task"]["status"]["state"] for event in received] == [
        "TASK_STATE_WORKING",
        "TASK_STATE_COMPLETED",
    ]
    recovered: JsonMap = {"id": "b", "status": {"state": "TASK_STATE_FAILED"}}
    assert replay.subscribe("b", recovered, wait_seconds=0.0, default_wait_seconds=0.0) == [
        {"task": recovered}
    ]
    assert replay.history_for("b") == []
    failed: JsonMap = {"id": "a", "status": {"state": "TASK_STATE_FAILED"}}
    recovery = replay.subscribe("a", failed, wait_seconds=0.0, default_wait_seconds=0.0)
    assert recovery == [*received, {"task": failed}]
    replay.drop(["a"])
    assert replay.history_for("a") == []
    assert replay.subscribe("a", current, wait_seconds=0.0, default_wait_seconds=0.0) == [
        {"task": current}
    ]


def test_event_at_document_limit_survives_a_refused_append(tmp_path: Path) -> None:
    """The checkpoint, history table, task list and event use four nesting levels."""
    path = tmp_path / "tasks.json"
    store = A2ATaskStore(path, max_task_history=1)
    note: object = "kept"
    for _ in range(MAX_DOCUMENT_DEPTH - 4):
        note = [note]
    store.append_event("a", {"note": note})
    before = path.read_bytes()
    with pytest.raises(A2AStoreError, match="nesting"):
        store.append_event("a", {"note": [note]})
    assert path.read_bytes() == before
    reopened = A2ATaskStore(path)
    assert store.event_history("a") == reopened.all_event_history()["a"]
    assert A2ATaskEvents(durable_store=reopened).history_for("a") == [{"note": note}]


def test_refused_publish_never_enters_replay_or_the_live_queue(tmp_path: Path) -> None:
    """Keep a waiting reader on the last commit until a valid retry reaches disk."""
    path = tmp_path / "events.json"
    stream = A2ATaskEvents(durable_store=A2ATaskStore(path))
    working: JsonMap = {"id": "a", "status": {"state": "TASK_STATE_WORKING"}}
    done: JsonMap = {"id": "a", "status": {"state": "TASK_STATE_COMPLETED"}}
    stream.publish("a", working)
    before = path.read_bytes()
    note: object = "too deep"
    for _ in range(MAX_DOCUMENT_DEPTH - 4):
        note = [note]
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(
            stream.subscribe, "a", working, wait_seconds=10.0, default_wait_seconds=0.0
        )
        deadline = time.monotonic() + HANG_GUARD_SECONDS
        registered = False
        while not registered:
            assert time.monotonic() < deadline, "subscriber failed to register"
            time.sleep(0.005)
            registered = stream.has_subscribers("a")
        with pytest.raises(A2AStoreError, match="nesting"):
            stream.publish("a", {**done, "note": note})
        unchanged = stream.history_for("a")
        assert path.read_bytes() == before
        stream.publish("a", done)
        received = pending.result(timeout=HANG_GUARD_SECONDS)
    assert len(unchanged) == 1
    assert unchanged == [{"task": working}]
    assert received == [{"task": working}, {"task": done}]
    assert stream.history_for("a") == A2ATaskStore(path).event_history("a") == received
    assert not stream.has_subscribers("a")


@pytest.mark.parametrize("operation", ["prune", "evict"])
def test_failed_task_removal_restores_all_replay_state(tmp_path: Path, operation: str) -> None:
    """Keep all task records together when a checkpoint directory becomes unavailable."""
    directory = tmp_path / "state"
    path = directory / "tasks.json"
    store = A2ATaskStore(path, max_tasks=1, retention_seconds=10)
    task: JsonMap = {
        "id": "a",
        "status": {"state": "TASK_STATE_COMPLETED"},
        "metadata": {"updatedAt": 1.0},
    }
    store.put(task)
    store.append_event("a", {"task": task})
    config = store.put_push_config("a", {"id": "cfg"})
    store.record_push_delivery_attempt(
        PushDeliveryAttempt(
            task_id="a",
            config_id="cfg",
            delivery_id="delivery",
            attempt=1,
            state=PushDeliveryState.SUCCEEDED,
            occurred_at=2.0,
            retry_window_seconds=0.25,
        )
    )
    attempts = store.list_push_delivery_attempts("a")
    assert store.prune_expired(now=5.0) == []
    saved = directory.rename(tmp_path / "saved")
    directory.write_text("occupied", encoding="utf-8")
    with pytest.raises(FileExistsError):
        if operation == "prune":
            store.prune_expired(now=12.0)
        else:
            store.put({"id": "b"})
    assert directory.read_text(encoding="utf-8") == "occupied"
    directory.unlink()
    saved.rename(directory)
    for view in (store, A2ATaskStore(path)):
        assert view.get("b") is None
        assert view.get("a") == task
        assert view.event_history("a") == [{"task": task}]
        assert view.list_push_configs("a") == [config]
        assert view.list_push_delivery_attempts("a") == attempts
    assert store.prune_expired(now=12.0) == ["a"]
    reopened = A2ATaskStore(path)
    assert reopened.get("a") is None
    assert reopened.event_history("a") == []
    assert reopened.list_push_configs("a") == []
    assert reopened.list_push_delivery_attempts("a") == []


def test_recovered_history_is_readable_but_http_rejects_a_terminal_subscription(
    tmp_path: Path,
) -> None:
    """Replay a working task on restart and check the actual HTTP terminal response."""
    path = tmp_path / "tasks.json"
    first = A2ABridge(
        agent=SynapseAgent("REPLAY/writer", machine_identity=False),
        agent_card={},
        target="WORKER",
        store=A2ATaskStore(path),
    )
    task = first.create_working_task(
        {"messageId": "m1", "role": "ROLE_USER", "parts": [{"text": "work"}]}
    )
    task_id = str(task["id"])
    recovered = A2ABridge(
        agent=SynapseAgent("REPLAY/reader", machine_identity=False),
        allowed_authorities=("127.0.0.1",),
        agent_card={},
        target="WORKER",
        store=A2ATaskStore(path),
    )
    events = recovered.subscribe_task_events(task_id, wait_seconds=0.0)
    assert events is not None
    assert [event["task"]["status"]["state"] for event in events] == [
        "TASK_STATE_WORKING",
        "TASK_STATE_FAILED",
    ]
    with make_a2a_http_server(bridge=recovered, host="127.0.0.1", port=0) as server:
        port = int(server.server_address[1])
        recovered.allowed_authorities = (f"127.0.0.1:{port}",)
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        client = HTTPConnection("127.0.0.1", port, timeout=HANG_GUARD_SECONDS)
        try:
            client.request(
                "POST",
                f"/tasks/{task_id}:subscribe",
                body=b"{}",
                headers={"Content-Type": "application/json"},
            )
            response = client.getresponse()
            assert response.status == 409
            assert b"Task is terminal" in response.read()
        finally:
            client.close()
            server.shutdown()
            worker.join(timeout=HANG_GUARD_SECONDS)
        assert not worker.is_alive()
