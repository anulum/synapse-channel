# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — OpenCode session isolation and real HTTP failures
"""Exercise the public OpenCode API against independently gated loopback sessions."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

import pytest

from cli_e2e_helpers import run_cli
from hang_guard import HANG_GUARD_SECONDS
from http_server_helpers import LocalHttpResponder
from synapse_channel.participants.envelope import TurnRequest
from synapse_channel.participants.opencode_api import OpenCodeApiParticipant
from synapse_channel.participants.opencode_stream import OPENCODE_SCHEMA_VERSION

_HEALTH = json.dumps({"healthy": True, "version": OPENCODE_SCHEMA_VERSION}).encode()


def _reply(session: str) -> bytes:
    """Encode a successful assistant reply for one session."""
    return json.dumps(
        {
            "info": {"role": "assistant", "sessionID": session},
            "parts": [{"type": "text", "text": "answer for " + session}],
        }
    ).encode()


class _Server:
    """Serve the API over real sockets with per-route signalling and release gates."""

    def __init__(self) -> None:
        """Collect the received paths and install a valid default route set."""
        self.url = ""
        self.paths: list[str] = []
        self.wire: dict[str, bytes] = {}
        self.responses = {
            "/global/health": _HEALTH,
            "/session": b'{"id":"A"}',
            "/session/A/message": _reply("A"),
            "/session/B/message": _reply("B"),
            "/session/A/abort": b"true",
            "/session/B/abort": b"true",
        }
        self.gates: dict[str, tuple[threading.Event, threading.Event]] = {}

    def hold(self, path: str) -> tuple[threading.Event, threading.Event]:
        """Expose request arrival and response release as distinct events."""
        self.gates[path] = threading.Event(), threading.Event()
        return self.gates[path]

    @contextmanager
    def participant(self) -> Iterator[OpenCodeApiParticipant]:
        """Bind a kernel-assigned port, then join the serving thread on exit."""
        owner = self

        class Handler(BaseHTTPRequestHandler):
            """Reply only to declared OpenCode API routes."""

            def do_GET(self) -> None:
                """Read the request fully before signalling its arrival."""
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                path = urlsplit(self.path).path
                owner.paths.append(path)
                if path in owner.gates:
                    seen, release = owner.gates[path]
                    seen.set()
                    release.wait(HANG_GUARD_SECONDS)
                if path in owner.wire:
                    self.wfile.write(owner.wire[path])
                    return
                body = owner.responses[path]
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_POST = do_GET

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            self.url = f"http://127.0.0.1:{server.server_port}"
            thread = threading.Thread(target=server.serve_forever, args=(0.02,))
            thread.start()
            try:
                yield OpenCodeApiParticipant(
                    "seat/api", endpoint=self.url, timeout=HANG_GUARD_SECONDS
                )
            finally:
                for _, release in self.gates.values():
                    release.set()
                server.shutdown()
                thread.join()


@pytest.mark.parametrize("path", ["/global/health", "/session"])
def test_cancellation_before_dispatch_prevents_a_late_prompt(path: str) -> None:
    """Drain the executor after cancellation so a late request cannot escape observation."""
    server = _Server()
    arrived, release = server.hold(path)

    async def exercise(api: OpenCodeApiParticipant) -> None:
        """Cancel while the server still holds the selected response."""
        task = asyncio.create_task(api.take_turn(TurnRequest("topic", "cancel")))
        try:
            assert await asyncio.to_thread(arrived.wait, HANG_GUARD_SECONDS)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            release.set()

    with server.participant() as api:
        asyncio.run(exercise(api))
    assert server.paths == (
        ["/global/health"] if path == "/global/health" else ["/global/health", "/session"]
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("abort_body", [b"true", b"broken"])
async def test_only_the_cancelled_session_is_aborted(abort_body: bytes) -> None:
    """An overlapping turn must finish normally even if the first abort fails."""
    server = _Server()
    server.responses["/session/A/abort"] = abort_body
    first, release_first = server.hold("/session/A/message")
    second, release_second = server.hold("/session/B/message")
    with server.participant() as api:
        a = asyncio.create_task(api.take_turn(TurnRequest("a", "one", resume_session="A")))
        try:
            assert await asyncio.to_thread(first.wait, HANG_GUARD_SECONDS)
            b = asyncio.create_task(api.take_turn(TurnRequest("b", "two", resume_session="B")))
            assert await asyncio.to_thread(second.wait, HANG_GUARD_SECONDS)
            a.cancel()
            with pytest.raises(asyncio.CancelledError):
                await a
        finally:
            release_first.set()
            release_second.set()
        result = await b
        assert result["session"] == "B"
        assert result["answer"] == "answer for B"
    assert [path for path in server.paths if path.endswith("/abort")] == ["/session/A/abort"]


@pytest.mark.parametrize(
    "body",
    [
        b'{"info":{"role":"assistant","sessionID":"A","cost":1e309},"parts":[]}',
        _reply("B"),
        b'{"info":{"role":"assistant","sessionID":"A"},"parts":[{"type":[]}]}',
        b'{"info":{"role":"assistant","sessionID":"A","cost":' + b"9" * 400 + b'},"parts":[]}',
    ],
    ids=["infinite-cost", "foreign-session", "invalid-part", "unrepresentable-cost"],
)
def test_unusable_replies_fail_without_returning_an_answer(body: bytes) -> None:
    """Reject another session's text and malformed metadata through the public driver."""
    server = _Server()
    server.responses["/session/A/message"] = body
    with server.participant() as api:
        result = api.run_turn(TurnRequest("topic", "prompt"))
    assert result["is_error"]
    assert result["answer"] == result["rationale"] == ""
    assert "answer for B" not in result["reason"]
    assert result["session"] != "B"


@pytest.mark.parametrize(
    "headers",
    [
        {"Content-Length": str(len(_HEALTH) + 1)},
        {"Content-Length": "-1"},
        {"Transfer-Encoding": "chunked"},
    ],
)
def test_incomplete_health_response_never_authorizes_a_prompt(headers: dict[str, str]) -> None:
    """An apparently healthy prefix is not a complete health response."""
    with LocalHttpResponder(body=_HEALTH, response_headers=headers) as server:
        api = OpenCodeApiParticipant("seat/api", endpoint=server.url)
        assert not api.health().available
        result = api.run_turn(TurnRequest("topic", "unsubmitted"))
    assert result["is_error"]
    assert [r.path for r in server.requests] == ["/global/health"] * 2


@pytest.mark.asyncio
async def test_one_prompt_at_a_time_per_session_and_reuse_after_completion() -> None:
    """Avoid a second dispatch to a busy session, then allow it after the first finishes."""
    server = _Server()
    started, release = server.hold("/session/A/message")
    with server.participant() as api:
        request = TurnRequest("topic", "one", resume_session="A")
        first = asyncio.create_task(api.take_turn(request))
        try:
            assert await asyncio.to_thread(started.wait, HANG_GUARD_SECONDS)
            other = await api.take_turn(request)
            assert other["is_error"]
            assert "active turn" in other["reason"]
            assert server.paths.count("/session/A/message") == 1
        finally:
            release.set()
        assert (await first)["answer"] == "answer for A"
        assert (await api.take_turn(request))["answer"] == "answer for A"
    assert server.paths.count("/session/A/message") == 2


@pytest.mark.parametrize("timeout", [float("inf"), float("nan"), 0.0])
def test_invalid_timeout_is_refused_before_dispatch(timeout: float) -> None:
    """An invalid socket deadline must be caught at configuration time."""
    with pytest.raises(ValueError, match="timeout"):
        OpenCodeApiParticipant("seat/api", timeout=timeout)


@pytest.mark.parametrize(
    "wire",
    [
        b"private-payload\r\n\r\n",
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nabc",
    ],
)
def test_invalid_http_reply_does_not_escape_the_participant(wire: bytes) -> None:
    """A malformed status line or incomplete chunk must produce a redacted failure."""
    server = _Server()
    server.wire["/session/A/message"] = wire
    with server.participant() as api:
        result = api.run_turn(TurnRequest("topic", "prompt"))
    assert result["is_error"]
    assert result["reason"] == "OpenCode HTTP request failed."
    assert not result["answer"]


def test_session_remains_busy_until_a_pending_abort_finishes() -> None:
    """Hold the abort past the worker exit so a new prompt cannot race a late abort."""
    server = _Server()
    started, release_prompt = server.hold("/session/A/message")
    aborting, release_abort = server.hold("/session/A/abort")
    request = TurnRequest("topic", "prompt", resume_session="A")

    async def exercise(api: OpenCodeApiParticipant, watch: ThreadPoolExecutor) -> None:
        """Leave one default worker for prompts and observe HTTP arrivals independently."""
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
        turn = asyncio.create_task(api.take_turn(request))
        try:
            assert await loop.run_in_executor(watch, started.wait, 5)
            turn.cancel()
            assert await loop.run_in_executor(watch, aborting.wait, 5)
            release_prompt.set()
            # Only the prompt worker can start the next turn. The abort must
            # have reached the server independently while that worker was busy.
            other = await api.take_turn(request)
            assert other["is_error"]
            assert "active turn" in other["reason"]
            assert server.paths.count("/session/A/message") == 1
        finally:
            release_prompt.set()
            release_abort.set()
        with pytest.raises(asyncio.CancelledError):
            await turn
        assert (await api.take_turn(request))["answer"] == "answer for A"

    with server.participant() as api, ThreadPoolExecutor(1) as watch:
        asyncio.run(exercise(api, watch))


def test_cli_does_not_print_another_sessions_answer() -> None:
    """Run the public ask command through health, creation and a misrouted reply."""
    server = _Server()
    server.responses["/session/A/message"] = _reply("B")
    with server.participant():
        result = run_cli(
            "participant",
            "ask",
            "opencode-api",
            "hello",
            "--opencode-endpoint",
            server.url,
            "--json",
        )
    assert result.returncode == 1
    verdict = json.loads(result.stdout)
    assert verdict["is_error"]
    assert "another session" in verdict["reason"]
    assert verdict["session"] == verdict["answer"] == ""
    assert "answer for B" not in result.stdout + result.stderr


@pytest.mark.parametrize("error", ["private", {}, {"name": ""}])
def test_provider_failure_without_a_name_has_a_stable_reason(error: object) -> None:
    """Do not echo a provider's arbitrary error message to the caller."""
    server = _Server()
    info = {"role": "assistant", "sessionID": "A", "error": error}
    server.responses["/session/A/message"] = json.dumps({"info": info, "parts": []}).encode()
    with server.participant() as api:
        result = api.run_turn(TurnRequest("topic", "prompt"))
    assert result["is_error"]
    assert result["reason"] == "opencode_error"


def test_invalid_authority_is_a_redacted_failure() -> None:
    """A malformed authority must not expose a raw HTTP exception or its input."""
    client = OpenCodeApiParticipant("seat/api", endpoint="https://bad host")
    health = client.health()
    assert not health.available
    assert health.detail == "OpenCode HTTP request failed."
    result = client.run_turn(TurnRequest("topic", "prompt"))
    assert result["is_error"]
    assert result["reason"] == health.detail


def test_cli_invalid_deadline_is_a_configuration_refusal() -> None:
    """Reject a non-finite wait before attempting any connection."""
    with LocalHttpResponder(body=_HEALTH) as server:
        result = run_cli(
            "participant",
            "ask",
            "opencode-api",
            "hello",
            "--opencode-endpoint",
            server.url,
            "--timeout",
            "nan",
        )
    assert result.returncode == 2
    assert "timeout" in result.stdout
    assert server.requests == []
