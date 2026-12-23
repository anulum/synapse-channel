# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — in-process hub + real client end-to-end integration

from __future__ import annotations

import asyncio
import contextlib
import socket
import time
from collections.abc import Callable
from typing import Any

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.hub import SynapseHub


def free_port() -> int:
    """Reserve and release an ephemeral localhost port."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("localhost", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


async def _await_listening(port: int, timeout: float = HANG_GUARD_SECONDS) -> None:
    """Block until ``port`` accepts a TCP connection or the timeout elapses."""
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        try:
            reader, writer = await asyncio.open_connection("localhost", port)
        except OSError:
            await asyncio.sleep(0.02)
            continue
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
        return
    raise TimeoutError(f"hub did not start listening on {port}")


async def _http_get(port: int, path: str, timeout: float = HANG_GUARD_SECONDS) -> tuple[int, str]:
    """Send one HTTP/1.1 GET to the hub port and return ``(status, body)``."""
    reader, writer = await asyncio.open_connection("localhost", port)
    writer.write(f"GET {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n".encode())
    await writer.drain()
    raw = await asyncio.wait_for(reader.read(), timeout=timeout)
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()
    head, _, body = raw.partition(b"\r\n\r\n")
    status = int(head.split(b"\r\n", 1)[0].split()[1])
    return status, body.decode("utf-8")


class Recorder:
    """Collects every message a client receives for assertion helpers."""

    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def __call__(self, data: dict[str, Any]) -> None:
        self.messages.append(data)

    async def wait_for(
        self, predicate: Callable[[dict[str, Any]], bool], timeout: float = HANG_GUARD_SECONDS
    ) -> dict[str, Any]:
        loop = asyncio.get_event_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            for message in list(self.messages):
                if predicate(message):
                    return message
            await asyncio.sleep(0.01)
        raise TimeoutError("expected message did not arrive")


async def test_hub_and_clients_full_roundtrip() -> None:
    port = free_port()
    hub = SynapseHub(hub_id="syn-itest")
    server = asyncio.create_task(hub.serve("localhost", port))
    uri = f"ws://localhost:{port}"

    alpha_rx = Recorder()
    beta_rx = Recorder()
    alpha = SynapseAgent("ALPHA", alpha_rx, uri=uri, verbose=False)
    beta = SynapseAgent("BETA", beta_rx, uri=uri, verbose=False)
    alpha_conn: asyncio.Task[None] | None = None
    beta_conn: asyncio.Task[None] | None = None

    try:
        await _await_listening(port)
        alpha_conn = asyncio.create_task(alpha.connect())
        beta_conn = asyncio.create_task(beta.connect())
        assert await alpha.wait_until_ready(HANG_GUARD_SECONDS)
        assert await beta.wait_until_ready(HANG_GUARD_SECONDS)
        assert alpha.hub_id == "syn-itest"

        # A claim by ALPHA is granted and broadcast to BETA.
        await alpha.claim("TASK-1", note="integration")
        granted = await beta_rx.wait_for(
            lambda m: m.get("type") == "claim_granted" and m.get("task_id") == "TASK-1"
        )
        assert granted["owner"] == "ALPHA"

        # A chat from BETA reaches ALPHA with a round-trip below one second.
        start = time.monotonic()
        await beta.chat("hello alpha", target="all")
        relayed = await alpha_rx.wait_for(
            lambda m: m.get("type") == "chat" and m.get("payload") == "hello alpha"
        )
        assert relayed["sender"] == "BETA"
        assert time.monotonic() - start < 1.0

        # The roster query returns both connected agents.
        await alpha.request_who()
        roster = await alpha_rx.wait_for(lambda m: m.get("type") == "who_snapshot")
        assert set(roster["online_agents"]) == {"ALPHA", "BETA"}

        # History records the relayed chat.
        await alpha.request_history(limit=10)
        history = await alpha_rx.wait_for(lambda m: m.get("type") == "history_snapshot")
        assert any(item.get("payload") == "hello alpha" for item in history["history"])

        # Releasing the task is broadcast as a grant-release.
        await alpha.release("TASK-1")
        await beta_rx.wait_for(
            lambda m: m.get("type") == "release_granted" and m.get("task_id") == "TASK-1"
        )
    finally:
        alpha.running = False
        beta.running = False
        for task in (alpha_conn, beta_conn, server):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task


async def test_duplicate_name_is_rejected_end_to_end() -> None:
    port = free_port()
    hub = SynapseHub()
    server = asyncio.create_task(hub.serve("localhost", port))
    uri = f"ws://localhost:{port}"

    first_rx = Recorder()
    second_rx = Recorder()
    first = SynapseAgent("DUP", first_rx, uri=uri, verbose=False)
    second = SynapseAgent("DUP", second_rx, uri=uri, verbose=False)
    first_conn: asyncio.Task[None] | None = None
    second_conn: asyncio.Task[None] | None = None

    try:
        await _await_listening(port)
        first_conn = asyncio.create_task(first.connect())
        assert await first.wait_until_ready(HANG_GUARD_SECONDS)
        # Let the first registration settle so the name is taken.
        await first.chat("present", target="all")
        await asyncio.sleep(0.1)

        second_conn = asyncio.create_task(second.connect())
        assert await second.wait_until_ready(HANG_GUARD_SECONDS)
        await second.chat("intruder", target="all")
        conflict = await second_rx.wait_for(lambda m: m.get("type") == "name_conflict")
        assert "already online" in conflict["payload"]
    finally:
        first.running = False
        second.running = False
        for task in (first_conn, second_conn, server):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task


async def test_file_scope_overlap_is_rejected_end_to_end() -> None:
    port = free_port()
    hub = SynapseHub()
    server = asyncio.create_task(hub.serve("localhost", port))
    uri = f"ws://localhost:{port}"

    alpha_rx = Recorder()
    beta_rx = Recorder()
    alpha = SynapseAgent("ALPHA", alpha_rx, uri=uri, verbose=False)
    beta = SynapseAgent("BETA", beta_rx, uri=uri, verbose=False)
    alpha_conn: asyncio.Task[None] | None = None
    beta_conn: asyncio.Task[None] | None = None

    try:
        await _await_listening(port)
        alpha_conn = asyncio.create_task(alpha.connect())
        beta_conn = asyncio.create_task(beta.connect())
        assert await alpha.wait_until_ready(HANG_GUARD_SECONDS)
        assert await beta.wait_until_ready(HANG_GUARD_SECONDS)

        # ALPHA owns the whole src/ subtree.
        await alpha.claim("EDIT-SRC", paths=["src"])
        await alpha_rx.wait_for(lambda m: m.get("type") == "claim_granted")

        # BETA tries to take a file inside src/ — must be refused.
        await beta.claim("EDIT-APP", paths=["src/app.py"])
        denied = await beta_rx.wait_for(lambda m: m.get("type") == "claim_denied")
        assert "file scope conflicts" in denied["payload"]

        # A disjoint claim by BETA is allowed.
        await beta.claim("EDIT-TESTS", paths=["tests"])
        await beta_rx.wait_for(
            lambda m: m.get("type") == "claim_granted" and m.get("task_id") == "EDIT-TESTS"
        )
    finally:
        alpha.running = False
        beta.running = False
        for task in (alpha_conn, beta_conn, server):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task


async def test_reconnect_resume_catches_up_end_to_end() -> None:
    port = free_port()
    hub = SynapseHub()
    server = asyncio.create_task(hub.serve("localhost", port))
    uri = f"ws://localhost:{port}"

    rx = Recorder()
    agent = SynapseAgent("ALPHA", rx, uri=uri, verbose=False)
    conn: asyncio.Task[None] | None = None

    try:
        await _await_listening(port)
        conn = asyncio.create_task(agent.connect())
        assert await agent.wait_until_ready(HANG_GUARD_SECONDS)

        await agent.chat("one", target="all")
        await agent.chat("two", target="all")
        # Same connection is FIFO, so the chats are in history before this runs.
        await agent.request_resume(since=0)
        snap = await rx.wait_for(lambda m: m.get("type") == "resume_snapshot")
        assert [m["payload"] for m in snap["messages"]] == ["one", "two"]
    finally:
        agent.running = False
        for task in (conn, server):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task


async def test_metrics_and_health_endpoints_end_to_end() -> None:
    port = free_port()
    hub = SynapseHub(hub_id="syn-metrics", enable_metrics=True)
    server = asyncio.create_task(hub.serve("localhost", port))
    uri = f"ws://localhost:{port}"

    rx = Recorder()
    agent = SynapseAgent("ALPHA", rx, uri=uri, verbose=False)
    conn: asyncio.Task[None] | None = None

    try:
        await _await_listening(port)
        conn = asyncio.create_task(agent.connect())
        assert await agent.wait_until_ready(HANG_GUARD_SECONDS)
        await agent.claim("TASK-1")
        await rx.wait_for(lambda m: m.get("type") == "claim_granted")

        # The live WebSocket session is reflected in the scraped Prometheus text.
        status, body = await _http_get(port, "/metrics")
        assert status == 200
        assert "synapse_up 1" in body
        assert "synapse_active_claims 1" in body

        # The health probe answers over plain HTTP on the same port.
        health_status, health_body = await _http_get(port, "/health")
        assert health_status == 200
        assert '"status": "ok"' in health_body
        assert '"hub_id": "syn-metrics"' in health_body
    finally:
        agent.running = False
        for task in (conn, server):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task


async def test_circular_wait_is_refused_end_to_end() -> None:
    port = free_port()
    hub = SynapseHub()
    server = asyncio.create_task(hub.serve("localhost", port))
    uri = f"ws://localhost:{port}"

    a_rx = Recorder()
    b_rx = Recorder()
    a = SynapseAgent("ALPHA", a_rx, uri=uri, verbose=False)
    b = SynapseAgent("BETA", b_rx, uri=uri, verbose=False)
    a_conn: asyncio.Task[None] | None = None
    b_conn: asyncio.Task[None] | None = None

    try:
        await _await_listening(port)
        a_conn = asyncio.create_task(a.connect())
        b_conn = asyncio.create_task(b.connect())
        assert await a.wait_until_ready(HANG_GUARD_SECONDS)
        assert await b.wait_until_ready(HANG_GUARD_SECONDS)

        await a.claim("EDIT-SRC", paths=["src"])
        await a_rx.wait_for(
            lambda m: (
                m.get("type") == "claim_granted"
                and m.get("task_id") == "EDIT-SRC"
                and m.get("owner") == "ALPHA"
            )
        )
        await b.claim("EDIT-TESTS", paths=["tests"])
        await b_rx.wait_for(
            lambda m: (
                m.get("type") == "claim_granted"
                and m.get("task_id") == "EDIT-TESTS"
                and m.get("owner") == "BETA"
            )
        )

        # ALPHA waits for BETA's task — allowed.
        await a.request_wait("EDIT-TESTS")
        await a_rx.wait_for(
            lambda m: (
                m.get("type") == "wait_granted"
                and m.get("task_id") == "EDIT-TESTS"
                and m.get("holder") == "BETA"
                and m.get("target") == "ALPHA"
            )
        )
        # BETA waiting for ALPHA's task would close the cycle — refused.
        await b.request_wait("EDIT-SRC")
        denied = await b_rx.wait_for(
            lambda m: (
                m.get("type") == "wait_denied"
                and m.get("task_id") == "EDIT-SRC"
                and m.get("holder") == "ALPHA"
                and m.get("target") == "BETA"
            )
        )
        assert "deadlock" in denied["payload"]
    finally:
        a.running = False
        b.running = False
        for task in (a_conn, b_conn, server):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
