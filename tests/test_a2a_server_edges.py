# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — edge-behaviour tests for the A2A HTTP bridge core

from __future__ import annotations

import asyncio
import json
import threading
from contextlib import AsyncExitStack
from typing import Any
from urllib.error import URLError

import pytest
from websockets.protocol import State

from a2a_server_helpers import RecordingAgent
from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import connect_agent, free_port, running_hub
from synapse_channel.a2a_http import make_a2a_http_server, parse_push_config_path
from synapse_channel.a2a_push import http_push_deliverer
from synapse_channel.a2a_server import A2ABridge, SynapseAgentRuntime
from synapse_channel.a2a_store import A2ATaskStore
from synapse_channel.client.agent import MessageCallback, SynapseAgent


def _bridge(**kwargs: Any) -> A2ABridge:
    return A2ABridge(
        agent=kwargs.pop("agent", RecordingAgent()),
        agent_card={"name": "SYNAPSE CHANNEL"},
        target=kwargs.pop("target", "WORKER"),
        store=kwargs.pop("store", A2ATaskStore()),
        **kwargs,
    )


def _message(task_id: str = "task-a", *, parts: list[Any] | None = None) -> dict[str, Any]:
    return {
        "taskId": task_id,
        "messageId": f"message-{task_id}",
        "role": "ROLE_USER",
        "parts": parts if parts is not None else [{"text": "work"}],
    }


def test_http_push_deliverer_blocks_loopback_http_target() -> None:
    with pytest.raises(URLError, match="must not target local networks"):
        http_push_deliverer(
            {
                "url": "http://127.0.0.1:8080/hook",
                "headers": {"Authorization": "Bearer token"},
                "payload": {"task": {"id": "task-a"}},
            }
        )


def test_make_a2a_http_server_serves_agent_card_over_real_http() -> None:
    import http.client

    port = free_port()
    bridge = _bridge(allowed_authorities=(f"127.0.0.1:{port}",))
    server = make_a2a_http_server(bridge=bridge, host="127.0.0.1", port=port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=HANG_GUARD_SECONDS)
        try:
            connection.request("GET", "/.well-known/agent-card.json")
            response = connection.getresponse()
            body = json.loads(response.read().decode("utf-8"))
        finally:
            connection.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=HANG_GUARD_SECONDS)

    assert response.status == 200
    assert body["name"] == "SYNAPSE CHANNEL"


def test_bridge_submitter_path_runs_agent_chat() -> None:
    submitted: list[str] = []

    def submit(coro: Any) -> Any:
        submitted.append(type(coro).__name__)
        coro.close()
        return None

    bridge = _bridge(submit=submit)
    task = bridge.create_working_task(_message())

    assert task["status"]["state"] == "TASK_STATE_WORKING"
    assert submitted == ["coroutine"]


def test_create_working_task_rejects_duplicate_direct_task_id() -> None:
    bridge = _bridge()
    bridge.create_working_task(_message("task-a"))

    with pytest.raises(ValueError, match="message.taskId already exists"):
        bridge.create_working_task(_message("task-a"))


class _ObservedClient(SynapseAgent):
    """Record when the actual SDK connection coroutine leaves the private loop."""

    def __init__(self, name: str, uri: str, callback: MessageCallback | None = None) -> None:
        """Create a loopback client with a thread-safe disconnect signal."""
        super().__init__(name, callback, uri=uri, verbose=False)
        self.disconnected = threading.Event()

    async def connect(self, *, open_timeout: float = 60.0) -> None:
        """Use the real connection and signal completion even when it is cancelled."""
        try:
            await super().connect(open_timeout=open_timeout)
        finally:
            self.disconnected.set()


async def test_synapse_agent_runtime_start_run_and_stop() -> None:
    """A peer receives a chat sent by the agent on the runtime's own event loop."""
    async with running_hub() as (_, uri), AsyncExitStack() as clients:
        peer = await connect_agent("A2A-PEER", uri)
        clients.push_async_callback(peer.close)
        agent = SynapseAgent("A2A-CLIENT", uri=uri, verbose=False)
        runtime = SynapseAgentRuntime(agent)
        clients.push_async_callback(asyncio.to_thread, runtime.stop)

        async def send_chat() -> str:
            """Send a real frame and return a result to the synchronous caller."""
            await agent.chat("runtime delivery", target="A2A-PEER")
            return "ok"

        assert await asyncio.to_thread(runtime.start, ready_timeout=HANG_GUARD_SECONDS)
        assert await asyncio.to_thread(runtime.run, send_chat()) == "ok"
        frame = await peer.recorder.wait_for(lambda m: m.get("payload") == "runtime delivery")
        assert (frame["type"], frame["sender"], frame["target"]) == (
            "chat",
            "A2A-CLIENT",
            "A2A-PEER",
        )

    assert not agent.running
    assert not runtime._thread.is_alive()
    assert runtime.loop.is_closed()
    runtime.stop()


async def test_synapse_agent_runtime_cancels_an_operation_at_its_deadline() -> None:
    """A timed-out operation is cancelled on the live agent's loop."""
    cancelled = threading.Event()

    async def hanging_operation() -> None:
        """Signal when the runtime has cancelled the submitted operation."""
        try:
            await asyncio.Future[None]()
        finally:
            cancelled.set()

    async with running_hub() as (_, uri):
        agent = SynapseAgent("A2A-DEADLINE", uri=uri, verbose=False)
        runtime = SynapseAgentRuntime(agent, operation_timeout_seconds=0.05)
        try:
            assert await asyncio.to_thread(runtime.start, ready_timeout=HANG_GUARD_SECONDS)
            with pytest.raises(TimeoutError, match="A2A operation timed out"):
                await asyncio.to_thread(runtime.run, hanging_operation())
            assert await asyncio.to_thread(cancelled.wait, HANG_GUARD_SECONDS)
        finally:
            await asyncio.to_thread(runtime.stop)

    assert not runtime._thread.is_alive()
    assert runtime.loop.is_closed()


def test_synapse_agent_runtime_rejects_non_finite_operation_deadline() -> None:
    agent = SynapseAgent("A2A-IDLE", verbose=False)
    with pytest.raises(
        ValueError,
        match="operation_timeout_seconds must be finite and > 0",
    ):
        SynapseAgentRuntime(agent, operation_timeout_seconds=float("inf"))


async def test_synapse_agent_runtime_stop_drains_private_loop_tasks() -> None:
    """Shutdown joins both the live socket and an independent task on the same loop."""
    child_started = threading.Event()
    child_stopped = threading.Event()

    async def child() -> None:
        """Expose the lifetime of work submitted alongside the real connection."""
        try:
            child_started.set()
            await asyncio.Future[None]()
        finally:
            child_stopped.set()

    async with running_hub() as (_, uri):
        agent = _ObservedClient("A2A-DRAIN", uri)
        runtime = SynapseAgentRuntime(agent)
        try:
            assert await asyncio.to_thread(runtime.start, ready_timeout=HANG_GUARD_SECONDS)
            pending = asyncio.run_coroutine_threadsafe(child(), runtime.loop)
            assert await asyncio.to_thread(child_started.wait, HANG_GUARD_SECONDS)
        finally:
            await asyncio.to_thread(runtime.stop)

    assert agent.disconnected.is_set()
    assert child_stopped.is_set()
    assert pending.cancelled()
    assert not runtime._thread.is_alive()
    assert runtime.loop.is_closed()


def test_synapse_agent_runtime_stop_closes_unstarted_loop() -> None:
    """An unused runtime can close its loop before its SDK client ever connects."""
    agent = SynapseAgent("A2A-IDLE", verbose=False)
    runtime = SynapseAgentRuntime(agent)
    runtime.stop()
    assert not agent.running
    assert runtime.loop.is_closed()


async def test_stop_joins_client_already_waiting_for_close_reply() -> None:
    """Stopping during an unanswered close handshake must release the client socket."""
    async with running_hub() as (hub, uri):
        agent = SynapseAgent("A2A-CLOSING", uri=uri, verbose=False)
        runtime = SynapseAgentRuntime(agent)
        try:
            assert await asyncio.to_thread(runtime.start, ready_timeout=HANG_GUARD_SECONDS)
            connection = agent.connection
            assert connection is not None
            sock = connection.transport.get_extra_info("socket")
            assert sock is not None and sock.fileno() >= 0
            # The welcome can reach the client before the hub binds its name.
            async with asyncio.timeout(HANG_GUARD_SECONDS):
                while (server := hub.agent_sockets.get(agent.name)) is None:
                    await asyncio.sleep(0.01)
            server.transport.pause_reading()
            try:
                agent.running = False
                assert await hub.send_to_agent(agent.name, hub.system("stop listening"))
                async with asyncio.timeout(HANG_GUARD_SECONDS):
                    while connection.state is not State.CLOSING:
                        await asyncio.sleep(0.01)
                await asyncio.to_thread(runtime.stop)
                assert sock.fileno() == -1
                assert runtime.loop.is_closed()
            finally:
                server.transport.resume_reading()
        finally:
            await asyncio.to_thread(runtime.stop)


async def test_stop_aborts_closing_client_transport_with_unread_buffered_bytes() -> None:
    """Stopping must abort a closing client transport whose buffered writes cannot drain."""
    async with running_hub() as (hub, uri):
        agent = SynapseAgent("A2A-BUFFERED-CLOSE", uri=uri, verbose=False)
        runtime = SynapseAgentRuntime(agent)
        try:
            assert await asyncio.to_thread(runtime.start, ready_timeout=HANG_GUARD_SECONDS)
            connection = agent.connection
            assert connection is not None
            sock = connection.transport.get_extra_info("socket")
            assert sock is not None and sock.fileno() >= 0
            async with asyncio.timeout(HANG_GUARD_SECONDS):
                while (server := hub.agent_sockets.get(agent.name)) is None:
                    await asyncio.sleep(0.01)
            server.transport.pause_reading()
            try:

                async def begin_buffered_close() -> None:
                    """Queue unsent bytes on the client transport and initiate a graceful close."""
                    # Queue far more than any loopback socket buffer holds. A few
                    # leftover bytes drain on macOS before the stop is observed.
                    chunk = b"\x00" * 65536
                    for _ in range(512):
                        connection.transport.write(chunk)
                    assert connection.transport.get_write_buffer_size() >= 16 * 1024 * 1024
                    connection.transport.close()
                    assert connection.transport.is_closing()

                await asyncio.to_thread(runtime.run, begin_buffered_close())
                assert sock.fileno() >= 0

                await asyncio.to_thread(runtime.stop)
                assert sock.fileno() == -1
                assert runtime.loop.is_closed()
                assert not runtime._thread.is_alive()
            finally:
                server.transport.resume_reading()
        finally:
            await asyncio.to_thread(runtime.stop)


async def test_stop_closes_unattached_opening_handshake_socket_after_drain_timeout() -> None:
    """Stopping closes an accepted opening-handshake socket even when drain times out."""
    accepted = asyncio.Event()
    peer_closed = asyncio.Event()
    entered = threading.Event()
    cancelling = threading.Event()
    active_handlers: list[asyncio.Task[None]] = []

    async def hold_handshake(
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """Accept TCP without answering HTTP 101 and wait until the client closes."""
        task = asyncio.current_task()
        if task is not None:
            active_handlers.append(task)
        accepted.set()
        try:
            while await reader.read(65536):
                pass
            peer_closed.set()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    listener = await asyncio.start_server(hold_handshake, "127.0.0.1", 0)
    try:
        port = int(listener.sockets[0].getsockname()[1])
        agent = SynapseAgent("A2A-OPENING-STALL", uri=f"ws://127.0.0.1:{port}", verbose=False)
        runtime = SynapseAgentRuntime(agent)
        try:
            assert not await asyncio.to_thread(runtime.start, ready_timeout=0.1)
            await asyncio.wait_for(accepted.wait(), timeout=HANG_GUARD_SECONDS)
            assert agent.connection is None

            drain = asyncio.run_coroutine_threadsafe(
                _stall_drain(entered, cancelling), runtime.loop
            )
            assert await asyncio.to_thread(entered.wait, HANG_GUARD_SECONDS)

            await asyncio.wait_for(asyncio.to_thread(runtime.stop), timeout=8.0)
            await asyncio.wait_for(peer_closed.wait(), timeout=HANG_GUARD_SECONDS)
            assert cancelling.is_set()
            assert drain.cancelled()
            assert runtime.loop.is_closed()
            assert not runtime._thread.is_alive()
        finally:
            await asyncio.to_thread(runtime.stop)
    finally:
        listener.close()
        await listener.wait_closed()
        for handler in active_handlers:
            if not handler.done():
                handler.cancel()
        if active_handlers:
            await asyncio.gather(*active_handlers, return_exceptions=True)


async def _stall_drain(entered: threading.Event, cancelling: threading.Event) -> None:
    """Hold a private-loop task through its first cancellation."""
    entered.set()
    try:
        await asyncio.Future[None]()
    finally:
        cancelling.set()
        await asyncio.Future[None]()


async def test_synapse_agent_runtime_stop_bounds_drain_timeout() -> None:
    """A real stalled task is reaped at the deadline after the hub disconnects."""
    entered = threading.Event()
    cancelling = threading.Event()

    async with running_hub() as (_, uri), AsyncExitStack() as clients:
        agent = _ObservedClient("A2A-DRAIN-TIMEOUT", uri)
        runtime = SynapseAgentRuntime(agent)
        clients.push_async_callback(asyncio.to_thread, runtime.stop)
        assert await asyncio.to_thread(runtime.start, ready_timeout=HANG_GUARD_SECONDS)
        connection = agent.connection
        assert connection is not None
        socket = connection.transport.get_extra_info("socket")
        assert socket is not None and socket.fileno() >= 0
        await asyncio.to_thread(runtime.run, connection.close())
        assert await asyncio.to_thread(agent.disconnected.wait, HANG_GUARD_SECONDS)
        assert agent.connection is None
        assert socket.fileno() == -1

        drain = asyncio.run_coroutine_threadsafe(_stall_drain(entered, cancelling), runtime.loop)
        assert await asyncio.to_thread(entered.wait, HANG_GUARD_SECONDS)
        await asyncio.wait_for(asyncio.to_thread(runtime.stop), timeout=8.0)
    assert cancelling.is_set()
    assert drain.cancelled()
    assert runtime.loop.is_closed()


async def test_synapse_agent_runtime_stop_closes_live_socket_after_drain_timeout() -> None:
    """Even a stalled chat callback cannot leave its TCP socket on a closed loop."""
    entered = threading.Event()
    cancelling = threading.Event()

    async def stall_chat(message: dict[str, Any]) -> None:
        """Hold the callback during the first cancellation of its task."""
        if message.get("payload") == "observe shutdown":
            await _stall_drain(entered, cancelling)

    async with running_hub() as (_, uri), AsyncExitStack() as clients:
        peer = await connect_agent("A2A-STOP-PEER", uri)
        clients.push_async_callback(peer.close)
        agent = _ObservedClient("A2A-STOP-TIMEOUT", uri, stall_chat)
        runtime = SynapseAgentRuntime(agent)
        clients.push_async_callback(asyncio.to_thread, runtime.stop)
        assert await asyncio.to_thread(runtime.start, ready_timeout=HANG_GUARD_SECONDS)
        connection = agent.connection
        assert connection is not None
        socket = connection.transport.get_extra_info("socket")
        assert socket is not None and socket.fileno() >= 0
        await peer.agent.chat("observe shutdown", target=agent.name)
        assert await asyncio.to_thread(entered.wait, HANG_GUARD_SECONDS)

        await asyncio.to_thread(runtime.stop)

        assert cancelling.is_set()
        assert socket.fileno() == -1, "the live TCP socket survived the cancelled drain"
        assert agent.disconnected.is_set()
        assert runtime.loop.is_closed()
        assert not runtime._thread.is_alive()


def test_push_config_path_rejects_empty_task_id() -> None:
    assert parse_push_config_path("/tasks//pushNotificationConfigs") is None


def test_message_text_renders_supported_part_shapes_and_skips_empty_parts() -> None:
    agent = RecordingAgent()
    bridge = _bridge(agent=agent)
    parts = [
        "bad",
        {"data": {"b": 2, "a": 1}},
        {"url": "https://example.test/item"},
        {"file": {}},
        {"raw": "secret"},
    ]

    bridge.create_working_task(_message(parts=parts))

    sent = agent.messages[0][1]
    assert '{"a": 1, "b": 2}' in sent
    assert "https://example.test/item" in sent
    assert "[raw omitted]" in sent


def test_message_without_rendered_text_still_creates_working_task_without_chat() -> None:
    agent = RecordingAgent()
    bridge = _bridge(agent=agent)

    task = bridge.create_working_task(_message(parts=[{}, "bad"]))

    assert task["status"]["state"] == "TASK_STATE_WORKING"
    assert agent.messages == []


def test_an_allow_listed_caller_seat_replaces_the_bridge_target() -> None:
    agent = RecordingAgent()
    bridge = _bridge(agent=agent, target_allow=("PROJ/specialist",))
    message = _message()
    message["metadata"] = {"synapseTarget": "PROJ/specialist"}
    empty_target = _message("task-c")
    empty_target["metadata"] = {"target": ""}

    bridge.create_working_task(message)
    bridge.create_working_task(_message("task-b"), target="FALLBACK")
    bridge.create_working_task(empty_target)

    assert [target for target, _payload in agent.messages] == [
        "PROJ/specialist",
        "FALLBACK",
        "WORKER",
    ]


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({}, "message must be an object"),
        (
            {"message": {"role": "ROLE_USER", "parts": [{"text": "x"}]}},
            "message.messageId is required",
        ),
        (
            {"message": {"messageId": "m1", "role": "ROLE_AGENT", "parts": [{"text": "x"}]}},
            "message.role must be ROLE_USER",
        ),
    ],
)
def test_send_message_validation_errors(payload: dict[str, Any], expected: str) -> None:
    bridge = _bridge()

    with pytest.raises(ValueError, match=expected):
        bridge.send_message(payload)


def test_request_push_config_ignores_missing_or_malformed_configuration() -> None:
    bridge = _bridge()
    task = bridge.create_working_task(_message())

    assert bridge._notifier.store_request_config({}, task_id=str(task["id"])) is None
    assert (
        bridge._notifier.store_request_config({"configuration": "bad"}, task_id=str(task["id"]))
        is None
    )
    assert (
        bridge._notifier.store_request_config(
            {"configuration": {"taskPushNotificationConfig": "bad"}},
            task_id=str(task["id"]),
        )
        is None
    )
    assert (
        bridge._notifier.store_request_config(
            {"configuration": {"taskPushNotificationConfig": {"pushNotificationConfig": "bad"}}},
            task_id=str(task["id"]),
        )
        is None
    )
    assert (
        bridge._notifier.store_request_config(
            {
                "configuration": {
                    "taskPushNotificationConfig": {
                        "pushNotificationConfig": {"webhookUrl": "https://example.test/hook"}
                    }
                }
            },
            task_id="missing",
        )
        is None
    )


def test_push_delivery_suppresses_network_errors_and_omits_incomplete_auth() -> None:
    deliveries: list[dict[str, Any]] = []

    def deliver(delivery: dict[str, Any]) -> None:
        deliveries.append(delivery)
        raise URLError("offline")

    bridge = _bridge(push_deliverer=deliver)
    task = bridge.create_working_task(_message())

    bridge._notifier.deliver(
        task=task,
        config={
            "webhookUrl": "https://example.test/hook",
            "authentication": {"scheme": "Bearer", "credentials": ""},
        },
    )

    assert deliveries[0]["headers"] == {}


def test_status_update_handles_non_mapping_metadata() -> None:
    bridge = _bridge()
    task = bridge.create_working_task(_message())
    task["metadata"] = "bad"

    updated = bridge._set_task_status(task, state="TASK_STATE_COMPLETED")

    assert updated["status"] == {"state": "TASK_STATE_COMPLETED"}


def test_pending_and_sender_matching_edge_paths() -> None:
    class _HideMissing(A2ATaskStore):
        """Return no task once the edge asks for a pending id the store lost."""

        hide = False

        def get(self, task_id: str) -> dict[str, Any] | None:
            if self.hide:
                return None
            return super().get(task_id)

    store = _HideMissing()
    bridge = _bridge(store=store)
    correlator = bridge._correlator
    assert correlator.pending_for_sender("WORKER") is None
    bridge.create_working_task(_message())
    store.hide = True
    assert correlator.pending_for_sender("WORKER") is None
    assert correlator.sender_matches({"metadata": "bad"}, "ANY") is False


def test_synapse_frame_ignores_unmatched_or_invalid_frames() -> None:
    bridge = _bridge()
    task = bridge.create_working_task(_message(), target="WORKER")

    frames: list[dict[str, Any]] = [
        {"type": "presence", "sender": "WORKER", "payload": "ignored"},
        {"type": "chat", "sender": "OTHER", "payload": "ignored"},
        {
            "type": "chat",
            "sender": "OTHER",
            "payload": "ignored",
            "metadata": {"trace": "not-a2a-correlation"},
        },
        {
            "type": "chat",
            "sender": "WORKER",
            "payload": "reply",
            "metadata": {"a2aTaskId": "missing", "a2aContextId": "x"},
        },
        {
            "type": "chat",
            "sender": "WORKER",
            "payload": "reply",
            "metadata": {"a2aTaskId": "../bad", "a2aContextId": task["contextId"]},
        },
        {
            "type": "chat",
            "sender": "WORKER",
            "payload": "reply",
            "metadata": {"a2aTaskId": task["id"]},
        },
        {
            "type": "chat",
            "sender": "WORKER",
            "payload": "reply",
            "metadata": {"a2aTaskId": task["id"], "a2aContextId": "wrong"},
        },
    ]
    for frame in frames:
        bridge.handle_synapse_frame(frame)

    stored = bridge.store.get(str(task["id"]))
    assert stored is not None
    assert stored["status"]["state"] == "TASK_STATE_WORKING"

    bridge.handle_synapse_frame(
        {
            "type": "chat",
            "sender": "WORKER",
            "payload": "done",
            "metadata": {"a2aTaskId": task["id"], "a2aContextId": task["contextId"]},
        }
    )
    bridge.handle_synapse_frame(
        {
            "type": "chat",
            "sender": "WORKER",
            "payload": "again",
            "metadata": {"a2aTaskId": task["id"], "a2aContextId": task["contextId"]},
        }
    )
    completed = bridge.store.get(str(task["id"]))
    assert completed is not None
    assert completed["status"]["state"] == "TASK_STATE_COMPLETED"


def test_synapse_frame_treats_inline_a2a_markers_as_reply_text() -> None:
    bridge = _bridge()
    first = bridge.create_working_task(_message("task-a"), target="WORKER")
    second = bridge.create_working_task(_message("task-b"), target="WORKER")

    bridge.handle_synapse_frame(
        {
            "type": "chat",
            "sender": "WORKER",
            "payload": f"done [A2A-TASK:{second['id']} contextId={second['contextId']}]",
        }
    )

    stored_first = bridge.store.get(str(first["id"]))
    stored_second = bridge.store.get(str(second["id"]))
    assert stored_first is not None
    assert stored_second is not None
    assert stored_first["status"]["state"] == "TASK_STATE_COMPLETED"
    assert stored_second["status"]["state"] == "TASK_STATE_WORKING"
    artifact = stored_first["artifacts"][0]
    assert artifact["parts"][0]["text"] == (
        f"done [A2A-TASK:{second['id']} contextId={second['contextId']}]"
    )


def test_timeout_edge_paths() -> None:
    disabled = _bridge(task_timeout_seconds=0.0)
    assert disabled.expire_timed_out_tasks(now=999.0) == []

    bridge = _bridge(task_timeout_seconds=10.0)
    open_task = bridge.create_working_task(_message())
    open_task["metadata"] = "bad"
    bridge.store.put(open_task)
    fresh = bridge.create_working_task(_message("task-b"))
    fresh["metadata"]["updatedAt"] = 100.0
    bridge.store.put(fresh)

    failed = bridge.expire_timed_out_tasks(now=105.0)

    assert [task["id"] for task in failed] == ["task-a"]
    stored_fresh = bridge.store.get("task-b")
    assert stored_fresh is not None
    assert stored_fresh["status"]["state"] == "TASK_STATE_WORKING"


def test_get_subscribe_and_push_config_unknown_paths() -> None:
    bridge = _bridge()

    assert bridge.get_task("missing") is None
    assert bridge.subscribe_task("missing") is None
    assert bridge.subscribe_task_events("missing") is None
    assert (
        bridge.create_push_notification_config("missing", {"webhookUrl": "https://example.test"})
        is None
    )
    task = bridge.create_working_task(_message())
    with pytest.raises(ValueError, match="webhookUrl is required"):
        bridge.create_push_notification_config(str(task["id"]), {})


def test_list_tasks_runs_retention_gc_and_drops_replay_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = A2ATaskStore(retention_seconds=1.0)
    bridge = _bridge(store=store)
    old_task = {
        "id": "old-task",
        "status": {"state": "TASK_STATE_COMPLETED"},
        "metadata": {"updatedAt": 1.0},
    }
    store.put(old_task)
    bridge._events.publish("old-task", old_task)
    monkeypatch.setattr("synapse_channel.a2a_server.time.time", lambda: 3.0)

    listed = bridge.list_tasks()

    assert listed["tasks"] == []
    assert bridge.store.get("old-task") is None
    assert "old-task" not in bridge._events._history


def test_get_task_trims_only_list_history() -> None:
    bridge = _bridge()
    task = bridge.create_working_task(_message())
    task["history"] = "bad"
    bridge.store.put(task)

    fetched = bridge.get_task(str(task["id"]), history_length=1)

    assert fetched is not None
    assert fetched["history"] == "bad"


def test_json_rpc_accepts_null_params_and_successful_push_config_set() -> None:
    bridge = _bridge()
    task = bridge.create_working_task(_message())

    null_params = bridge.handle_json_rpc(
        {"jsonrpc": "2.0", "id": "none", "method": "tasks/list", "params": None}
    )
    created = bridge.handle_json_rpc(
        {
            "jsonrpc": "2.0",
            "id": "set-push",
            "method": "tasks/pushNotificationConfig/set",
            "params": {
                "taskId": str(task["id"]),
                "pushNotificationConfig": {"webhookUrl": "https://example.test/hook-2"},
            },
        }
    )

    assert null_params["result"]["totalSize"] >= 1
    assert created["result"]["webhookUrl"] == "https://example.test/hook-2"


def test_json_rpc_success_and_error_methods() -> None:
    bridge = _bridge()
    task = bridge.create_working_task(_message())
    config = bridge.create_push_notification_config(
        str(task["id"]), {"webhookUrl": "https://example.test/hook"}
    )
    assert config is not None

    assert bridge.handle_json_rpc({"jsonrpc": "2.0", "id": "bad"})["error"]["code"] == -32600
    assert (
        bridge.handle_json_rpc(
            {"jsonrpc": "2.0", "id": "bad", "method": "tasks/list", "params": []}
        )["error"]["code"]
        == -32602
    )
    assert (
        bridge.handle_json_rpc(
            {
                "jsonrpc": "2.0",
                "id": "stream",
                "method": "message/stream",
                "params": {"message": _message("stream")},
            }
        )["result"]["task"]["id"]
        == "stream"
    )
    assert (
        bridge.handle_json_rpc(
            {
                "jsonrpc": "2.0",
                "id": "get",
                "method": "tasks/get",
                "params": {"taskId": str(task["id"]), "historyLength": "bad"},
            }
        )["result"]["id"]
        == task["id"]
    )
    assert (
        bridge.handle_json_rpc(
            {
                "jsonrpc": "2.0",
                "id": "get-missing",
                "method": "tasks/get",
                "params": {"taskId": "missing"},
            }
        )["error"]["message"]
        == "Unknown task: missing"
    )
    assert (
        bridge.handle_json_rpc(
            {
                "jsonrpc": "2.0",
                "id": "list",
                "method": "tasks/list",
                "params": {"status": "TASK_STATE_WORKING", "pageSize": "bad"},
            }
        )["result"]["totalSize"]
        >= 1
    )
    assert (
        bridge.handle_json_rpc(
            {
                "jsonrpc": "2.0",
                "id": "cancel",
                "method": "tasks/cancel",
                "params": {"taskId": str(task["id"])},
            }
        )["result"]["status"]["state"]
        == "TASK_STATE_CANCELED"
    )
    assert (
        bridge.handle_json_rpc(
            {
                "jsonrpc": "2.0",
                "id": "cancel-missing",
                "method": "tasks/cancel",
                "params": {"taskId": "missing"},
            }
        )["error"]["message"]
        == "Unknown task: missing"
    )
    assert (
        bridge.handle_json_rpc(
            {
                "jsonrpc": "2.0",
                "id": "set-missing-config",
                "method": "tasks/pushNotificationConfig/set",
                "params": {"taskId": str(task["id"])},
            }
        )["error"]["message"]
        == "pushNotificationConfig is required"
    )
    assert (
        bridge.handle_json_rpc(
            {
                "jsonrpc": "2.0",
                "id": "set-missing-task",
                "method": "tasks/pushNotificationConfig/set",
                "params": {
                    "taskId": "missing",
                    "pushNotificationConfig": {"webhookUrl": "https://example.test/hook"},
                },
            }
        )["error"]["message"]
        == "Unknown task: missing"
    )
    assert bridge.handle_json_rpc(
        {
            "jsonrpc": "2.0",
            "id": "list-push",
            "method": "tasks/pushNotificationConfig/list",
            "params": {"taskId": str(task["id"])},
        }
    )["result"] == [config]
    assert (
        bridge.handle_json_rpc(
            {
                "jsonrpc": "2.0",
                "id": "get-push",
                "method": "tasks/pushNotificationConfig/get",
                "params": {"taskId": str(task["id"]), "configId": str(config["id"])},
            }
        )["result"]
        == config
    )
    assert (
        bridge.handle_json_rpc(
            {
                "jsonrpc": "2.0",
                "id": "get-push-missing",
                "method": "tasks/pushNotificationConfig/get",
                "params": {"taskId": str(task["id"]), "configId": "missing"},
            }
        )["error"]["message"]
        == "Unknown push notification config: missing"
    )
    assert bridge.handle_json_rpc(
        {
            "jsonrpc": "2.0",
            "id": "delete-push",
            "method": "tasks/pushNotificationConfig/delete",
            "params": {"taskId": str(task["id"]), "configId": str(config["id"])},
        }
    )["result"] == {"deleted": True}
    assert bridge.handle_json_rpc(
        {"jsonrpc": "2.0", "id": "card", "method": "agent/getAuthenticatedExtendedCard"}
    )["result"] == {"name": "SYNAPSE CHANNEL"}
    assert (
        bridge.handle_json_rpc({"jsonrpc": "2.0", "id": "nope", "method": "unknown"})["error"][
            "code"
        ]
        == -32601
    )


def test_non_negative_int_falls_back_on_unparsable_values() -> None:
    from synapse_channel.a2a_http import non_negative_int

    assert non_negative_int("not-a-number", default=7) == 7
    assert non_negative_int(None, default=3) == 3
    assert non_negative_int("-4") == 0  # clamped, not negative
    assert non_negative_int("12") == 12


def test_timeout_sweep_survives_hostile_metadata_stamps() -> None:
    """Unusable ``updatedAt`` stamps read as stale: the sweep neither crashes nor parks a task."""
    bridge = _bridge(task_timeout_seconds=10.0)
    poisoned = bridge.create_working_task(_message())
    poisoned["metadata"]["updatedAt"] = {"bad": 1}
    bridge.store.put(poisoned)
    huge = bridge.create_working_task(_message("task-b"))
    huge["metadata"]["updatedAt"] = 10**400
    bridge.store.put(huge)
    fresh = bridge.create_working_task(_message("task-c"))
    fresh["metadata"]["updatedAt"] = 100.0
    bridge.store.put(fresh)

    failed = bridge.expire_timed_out_tasks(now=105.0)

    assert sorted(str(task["id"]) for task in failed) == ["task-a", "task-b"]
    stored_fresh = bridge.store.get("task-c")
    assert stored_fresh is not None
    assert stored_fresh["status"]["state"] == "TASK_STATE_WORKING"
