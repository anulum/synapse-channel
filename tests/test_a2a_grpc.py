# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — optional gRPC A2A binding tests
"""Exercise shipped gRPC SendMessage + GetTask against a live in-process peer."""

from __future__ import annotations

import asyncio
import importlib
import secrets
import socket
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast

import pytest

from a2a_server_helpers import RecordingAgent, free_port
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.a2a_conformance import conformance_rows
from synapse_channel.a2a_grpc import (
    SERVICE_NAME,
    A2AGrpcClient,
    A2AGrpcPolicy,
    build_a2a_grpc_server,
    grpc_available,
    serve_a2a_grpc,
    start_grpc_in_background,
)
from synapse_channel.a2a_server import A2ABridge
from synapse_channel.a2a_store import A2ATaskStore
from test_execution_outcomes_native import completed_task, live_bridge, request_message

pytestmark = pytest.mark.skipif(not grpc_available(), reason="grpcio not installed")


@pytest.mark.asyncio
async def test_native_grpc_exchange_preserves_operation_observation(tmp_path: Path) -> None:
    """The shipped JSON gRPC subset preserves outcomes across a real hub and peer reply."""
    async with live_bridge(tmp_path / "state.json") as (bridge, worker, http_port):
        port, token = free_port(), secrets.token_urlsafe(24)
        server, thread = start_grpc_in_background(
            bridge, host="127.0.0.1", port=port, policy=A2AGrpcPolicy(bearer_token=token)
        )
        try:
            with A2AGrpcClient(
                f"127.0.0.1:{port}", bearer_token=token, timeout_seconds=3
            ) as client:
                message = request_message("grpc-native")
                del message["taskId"]
                sent = await asyncio.to_thread(client.send_message, {"message": message})
                task_id = sent["task"]["id"]
                observed = sent["task"]["metadata"]["synapseExecutionOutcome"]
                assert observed["state"] == "started"
                request = await worker.recorder.wait_for(
                    lambda row: row.get("metadata", {}).get("a2aTaskId") == task_id
                )
                await worker.agent.chat(
                    "native grpc reply", target="outcome-sender", metadata=request["metadata"]
                )
                await completed_task(http_port, task_id)
                retained = await asyncio.to_thread(client.get_task, task_id)
                assert len(retained["history"]) >= 2
                latest = await asyncio.to_thread(client.get_task, task_id, history_length=1)
                assert latest["history"] == retained["history"][-1:]
                summary = await asyncio.to_thread(client.get_task, task_id, history_length=0)
                assert summary["history"] == []
                assert await asyncio.to_thread(client.get_task, task_id) == retained
                result = retained["metadata"]["synapseExecutionOutcome"]
                assert result["operation_id"] == observed["operation_id"]
                assert result["state"] == "confirmed_done"
                assert result["external_effect"] == "unknown"
                assert not result["stop_confirmed"] and not result["effects_undone"]
        finally:
            server.stop(grace=0).wait(timeout=HANG_GUARD_SECONDS)
            thread.join(timeout=HANG_GUARD_SECONDS)
            assert not thread.is_alive()


def test_grpc_matrix_row_is_partial_not_unsupported() -> None:
    row = next(r for r in conformance_rows() if r.item == "gRPC")
    assert row.status == "partial"
    assert "a2a-grpc" in row.synapse_surface or "grpc" in row.synapse_surface.lower()


def test_grpc_send_message_and_get_task() -> None:
    bridge = A2ABridge(
        agent=RecordingAgent(),
        agent_card={"name": "grpc-bridge", "capabilities": {}},
        target="WORKER",
        store=A2ATaskStore(),
    )
    port = free_port()
    server, _thread = start_grpc_in_background(bridge, host="127.0.0.1", port=port)
    time.sleep(0.05)
    try:
        with A2AGrpcClient(f"127.0.0.1:{port}") as client:
            sent = client.send_message(
                {
                    "message": {
                        "messageId": "grpc-msg-1",
                        "role": "ROLE_USER",
                        "parts": [{"text": "hello-grpc", "mediaType": "text/plain"}],
                    }
                }
            )
            assert "task" in sent
            task_id = str(sent["task"]["id"])
            assert task_id
            got = client.get_task(task_id)
            assert got["id"] == task_id
            blob = str(got)
            assert "hello-grpc" in blob or any(
                "hello-grpc" in text for _t, text in bridge.agent.messages
            )
    finally:
        server.stop(grace=None)


def test_grpc_get_unknown_task_returns_not_found() -> None:
    bridge = A2ABridge(
        agent=RecordingAgent(),
        agent_card={"name": "grpc-bridge"},
        target="WORKER",
        store=A2ATaskStore(),
    )
    port = free_port()
    server, _thread = start_grpc_in_background(bridge, host="127.0.0.1", port=port)
    time.sleep(0.05)
    try:
        with A2AGrpcClient(f"127.0.0.1:{port}") as client:
            caught: object | None = None
            try:
                client.get_task("does-not-exist")
            except Exception as exc:  # gRPC raises transport-specific RpcError
                caught = exc
            assert caught is not None
            code = getattr(caught, "code", None)
            assert callable(code)
            assert code().name == "NOT_FOUND"
            assert cast(Any, caught).details() == "task not found"
    finally:
        server.stop(grace=None)


def test_grpc_policy_requires_bearer_before_any_bridge_effect() -> None:
    agent = RecordingAgent()
    bridge = A2ABridge(
        agent=agent,
        agent_card={"name": "grpc-bridge"},
        target="WORKER",
        store=A2ATaskStore(),
    )
    port = free_port()
    server, _thread = start_grpc_in_background(
        bridge,
        host="127.0.0.1",
        port=port,
        policy=A2AGrpcPolicy(bearer_token="correct"),
    )
    time.sleep(0.05)
    payload = {
        "message": {
            "messageId": "grpc-auth-1",
            "role": "ROLE_USER",
            "parts": [{"text": "protected", "mediaType": "text/plain"}],
        }
    }
    try:
        for supplied in (None, "wrong"):
            caught: object | None = None
            try:
                with A2AGrpcClient(
                    f"127.0.0.1:{port}",
                    bearer_token=supplied,
                ) as client:
                    client.send_message(payload)
            except Exception as exc:
                caught = exc
            assert caught is not None
            code = getattr(caught, "code", None)
            assert callable(code)
            assert code().name == "UNAUTHENTICATED"
            assert cast(Any, caught).details() == "authentication required"
            assert bridge.store.list_tasks() == []
            assert agent.messages == []
            with pytest.raises(Exception) as read_error:
                with A2AGrpcClient(
                    f"127.0.0.1:{port}",
                    bearer_token=supplied,
                ) as client:
                    client.get_task("known-or-unknown")
            assert cast(Any, read_error.value).code().name == "UNAUTHENTICATED"
            assert cast(Any, read_error.value).details() == "authentication required"

        with A2AGrpcClient(
            f"127.0.0.1:{port}",
            bearer_token="correct",
        ) as client:
            sent = client.send_message(payload)
        assert sent["task"]["id"]
        assert len(bridge.store.list_tasks()) == 1
        assert agent.messages == [("WORKER", "protected")]
    finally:
        server.stop(grace=None)


def test_grpc_policy_refuses_non_positive_limits() -> None:
    with pytest.raises(ValueError, match="bearer_token must not be empty"):
        A2AGrpcPolicy(bearer_token="")
    with pytest.raises(ValueError, match="max_receive_message_bytes must be >= 1"):
        A2AGrpcPolicy(max_receive_message_bytes=0)
    with pytest.raises(ValueError, match="max_send_message_bytes must be >= 1"):
        A2AGrpcPolicy(max_send_message_bytes=0)
    with pytest.raises(ValueError, match="max_concurrent_rpcs must be >= 1"):
        A2AGrpcPolicy(max_concurrent_rpcs=0)
    with pytest.raises(ValueError, match="max_rpc_seconds must be finite and > 0"):
        A2AGrpcPolicy(max_rpc_seconds=0.0)
    with pytest.raises(ValueError, match="max_rpc_seconds must be finite and > 0"):
        A2AGrpcPolicy(max_rpc_seconds=float("inf"))


def test_grpc_client_refuses_non_positive_timeout() -> None:
    with pytest.raises(ValueError, match="timeout_seconds must be finite and > 0"):
        A2AGrpcClient("127.0.0.1:1", timeout_seconds=0.0)
    with pytest.raises(ValueError, match="timeout_seconds must be finite and > 0"):
        A2AGrpcClient("127.0.0.1:1", timeout_seconds=float("nan"))
    with pytest.raises(ValueError, match="bearer_token must not be empty"):
        A2AGrpcClient("127.0.0.1:1", bearer_token="")


@pytest.mark.parametrize("body", [b"", b"{}"])
@pytest.mark.parametrize("method", ["SendMessage", "GetTask"])
def test_grpc_success_requires_a_nonempty_result(method: str, body: bytes) -> None:
    """An OK transport status alone cannot confirm a send or a task lookup."""
    grpc = importlib.import_module("grpc")
    requests: list[bytes] = []

    def empty_result(request: bytes, context: Any) -> bytes:
        """Record the actual wire request and send the selected empty reply."""
        requests.append(request)
        return body

    with ThreadPoolExecutor(max_workers=1) as executor:
        server = grpc.server(executor)
        handlers = {method: grpc.unary_unary_rpc_method_handler(empty_result)}
        server.add_generic_rpc_handlers(
            (grpc.method_handlers_generic_handler(SERVICE_NAME, handlers),)
        )
        port = server.add_insecure_port("127.0.0.1:0")
        server.start()
        try:
            with A2AGrpcClient(f"127.0.0.1:{port}", timeout_seconds=5) as client:
                with pytest.raises(
                    TypeError, match=rf"^{method} response must be a non-empty JSON object$"
                ):
                    if method == "SendMessage":
                        client.send_message({"message": request_message("pending")})
                    else:
                        client.get_task("pending")
            assert len(requests) == 1
            assert b"pending" in requests[0]
        finally:
            assert server.stop(grace=0).wait(timeout=HANG_GUARD_SECONDS)


def _loopback_bridge() -> A2ABridge:
    """Create an isolated bridge whose task store shows any dispatch."""
    return A2ABridge(
        agent=RecordingAgent(),
        agent_card={"name": "grpc-bridge"},
        target="WORKER",
        store=A2ATaskStore(),
    )


def test_grpc_bind_refusal_reported_as_port_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed socket bind must still abort startup if the backend returns zero."""
    grpc = importlib.import_module("grpc")
    create = grpc.server

    def reporting_server(*args: Any, **kwargs: Any) -> Any:
        """Expose an actual address conflict using the zero-port convention."""
        server = create(*args, **kwargs)
        bind = server.add_insecure_port

        def bind_port(address: str) -> int:
            """Convert a bind exception to the alternate failure result."""
            try:
                return int(bind(address))
            except RuntimeError:
                return 0

        server.add_insecure_port = bind_port
        return server

    monkeypatch.setattr(grpc, "server", reporting_server)
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        port = occupied.getsockname()[1]
        with pytest.raises(RuntimeError, match="gRPC listener could not bind"):
            build_a2a_grpc_server(_loopback_bridge(), port=port)
    server = build_a2a_grpc_server(_loopback_bridge(), port=port)
    try:
        with A2AGrpcClient(f"127.0.0.1:{port}", timeout_seconds=5) as client:
            with pytest.raises(grpc.RpcError) as caught:
                client.get_task("absent")
            assert caught.value.code() == grpc.StatusCode.NOT_FOUND
    finally:
        assert server.stop(grace=0).wait(timeout=HANG_GUARD_SECONDS)


def test_grpc_foreground_interrupt_releases_listener(monkeypatch: pytest.MonkeyPatch) -> None:
    """Serve a real request, interrupt the foreground wait and verify shutdown."""
    grpc = importlib.import_module("grpc")
    create = grpc.server
    port = free_port()
    bridge = _loopback_bridge()

    waits: list[Callable[[float], bool]] = []

    def interruptible_server(*args: Any, **kwargs: Any) -> Any:
        """Interrupt only the blocking wait after the server returns a task."""
        server = create(*args, **kwargs)

        waits.append(server.wait_for_termination)

        def interrupt() -> None:
            """Model a supervisor interrupt while the listener is active."""
            with A2AGrpcClient(f"127.0.0.1:{port}", timeout_seconds=5) as client:
                message = request_message("foreground")
                del message["taskId"]
                sent = client.send_message({"message": message})
                assert client.get_task(sent["task"]["id"]) == sent["task"]
            assert waits[0](0.01)
            raise KeyboardInterrupt

        server.wait_for_termination = interrupt
        return server

    monkeypatch.setattr(grpc, "server", interruptible_server)
    with pytest.raises(KeyboardInterrupt):
        serve_a2a_grpc(bridge, port=port)
    assert not waits[0](5)
    assert len(bridge.store.list_tasks()) == 1
    with socket.socket() as probe:
        probe.settimeout(2)
        assert probe.connect_ex(("127.0.0.1", port)) != 0


def test_grpc_deadline_expires_between_admission_and_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A client deadline can expire just after the server admits a real request."""
    grpc = importlib.import_module("grpc")
    unary = grpc.unary_unary_rpc_method_handler
    expired = threading.Event()
    finished = threading.Event()
    samples: list[float] = []

    def paused_handler(behavior: Any, **kwargs: Any) -> Any:
        """Pause the handler after it samples the live RPC's admission budget."""

        def dispatch(request: Any, context: Any) -> Any:
            """Resume on the same context only after the client sees expiry."""
            remaining = context.time_remaining

            def sample() -> float:
                """Keep both readings real and hold only the first one."""
                seconds = float(remaining())
                samples.append(seconds)
                if len(samples) == 1:
                    assert expired.wait(timeout=HANG_GUARD_SECONDS)
                    # The server may round the wire deadline beyond the client deadline.
                    time.sleep(float(remaining()))
                return seconds

            context.time_remaining = sample
            try:
                return behavior(request, context)
            finally:
                finished.set()

        return unary(dispatch, **kwargs)

    monkeypatch.setattr(grpc, "unary_unary_rpc_method_handler", paused_handler)
    bridge = _loopback_bridge()
    port = free_port()
    server = build_a2a_grpc_server(bridge, port=port)
    try:
        with A2AGrpcClient(f"127.0.0.1:{port}", timeout_seconds=2) as client:
            message = request_message("expires")
            del message["taskId"]
            with pytest.raises(grpc.RpcError) as caught:
                client.send_message({"message": message})
            assert caught.value.code() == grpc.StatusCode.DEADLINE_EXCEEDED
            expired.set()
            assert finished.wait(timeout=HANG_GUARD_SECONDS)
        assert samples[0] > 0 and samples[-1] == 0
        assert bridge.store.list_tasks() == []
        assert bridge.agent.messages == []
    finally:
        expired.set()
        assert server.stop(grace=0).wait(timeout=HANG_GUARD_SECONDS)
