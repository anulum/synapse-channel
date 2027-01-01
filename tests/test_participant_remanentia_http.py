# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — real-loopback tests for the REMANENTIA memory adapter
"""Pin bounded HTTP, token-file, schema, redaction, and honesty behavior."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

import pytest

from hang_guard import HANG_GUARD_SECONDS
from http_server_helpers import keep_async_failure, unclosed_resources
from invalid_arguments import invalid_arguments
from synapse_channel.participants.remanentia_http import (
    MAX_TOKEN_BYTES,
    RemanentiaHttpRecall,
)


def _advisory(base_url: str, **changes: Any) -> RemanentiaHttpRecall:
    """Build the client in advisory mode, whose transport and parsing these tests cover."""
    return RemanentiaHttpRecall(base_url, mode="advisory", **changes)


@dataclass
class _Plan:
    body: bytes = b'{"query":"q","results":[]}'
    status: int = 200
    content_type: str = "application/json"
    delay: float = 0.0
    location: str | None = None
    requests: list[dict[str, object]] = field(default_factory=list)


@dataclass(frozen=True)
class _LiveServer:
    url: str
    plan: _Plan


@pytest.fixture
def live_server() -> Iterator[_LiveServer]:
    plan = _Plan()

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            plan.requests.append(
                {
                    "path": self.path,
                    "headers": dict(self.headers.items()),
                    "body": body,
                }
            )
            if plan.delay:
                time.sleep(plan.delay)
            self.send_response(plan.status)
            self.send_header("Content-Type", plan.content_type)
            if plan.location is not None:
                self.send_header("Location", plan.location)
            self.send_header("Content-Length", str(len(plan.body)))
            self.end_headers()
            try:
                self.wfile.write(plan.body)
            except BrokenPipeError:
                pass

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield _LiveServer(f"http://127.0.0.1:{server.server_port}", plan)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=HANG_GUARD_SECONDS)


def _response(query: str = "q", results: list[object] | None = None) -> bytes:
    return json.dumps(
        {"query": query, "results": [] if results is None else results},
        ensure_ascii=False,
    ).encode("utf-8")


def _entry(**changes: object) -> dict[str, object]:
    entry: dict[str, object] = {
        "name": "memory.md",
        "type": "semantic",
        "score": 0.75,
        "snippet": "known memory",
        "presentation": "validated",
    }
    entry.update(changes)
    return entry


@pytest.mark.asyncio
async def test_authenticated_recall_uses_fixed_path_and_floors_every_hit(
    live_server: _LiveServer, tmp_path: Path
) -> None:
    token_file = tmp_path / "token"
    token_file.write_text("top-secret\n", encoding="utf-8")
    token_file.chmod(0o600)
    live_server.plan.body = _response("q", [_entry(), _entry(name="second.md", score=None)])
    recall = _advisory(live_server.url, token_file=token_file)

    result = await recall.recall("q", top_k=2)

    assert result.abstained is False
    assert [hit.presentation for hit in result.hits] == ["boundary", "boundary"]
    assert [hit.score for hit in result.hits] == [0.75, None]
    assert "not rights-verified" in result.note
    assert all("advisory" in hit.provenance for hit in result.hits)
    request = live_server.plan.requests[0]
    assert request["path"] == "/recall"
    assert json.loads(cast(bytes, request["body"])) == {"query": "q", "top_k": 2}
    headers = cast(dict[str, str], request["headers"])
    assert headers["Authorization"] == "Bearer top-secret"
    assert "top-secret" not in repr(recall)


@pytest.mark.asyncio
async def test_no_token_and_no_hits_are_an_explicit_abstention(live_server: _LiveServer) -> None:
    result = await _advisory(live_server.url).recall("q", top_k=1)
    assert result.hits == ()
    assert result.abstained is True
    assert "no admissible hits" in result.note
    headers = cast(dict[str, str], live_server.plan.requests[0]["headers"])
    assert "Authorization" not in headers


@pytest.mark.asyncio
async def test_response_hit_count_is_capped_and_nonfinite_scores_disappear(
    live_server: _LiveServer,
) -> None:
    live_server.plan.body = (
        b'{"query":"q","results":['
        b'{"name":"one","type":"trace","score":1e400,"snippet":"a"},'
        b'{"name":"long","type":"trace","score":1' + b"0" * 400 + b',"snippet":"c"},'
        b'{"name":"two","type":"trace","score":0.2,"snippet":"b"}]}'
    )
    result = await _advisory(live_server.url).recall("q", top_k=2)
    assert [hit.score for hit in result.hits] == [None, None]


@pytest.mark.parametrize(
    "url",
    [
        "",
        "ftp://example.test",
        "http:///missing-host",
        "http://memory.example.test",
        "https://user:pass@example.test",
        "https://example.test/base",
        "https://example.test?query=1",
        "https://example.test#fragment",
        "http://example.test:bad-port",
        " http://127.0.0.1:8001",
        "http://127.0.0.1:8001 ",
    ],
)
def test_url_must_be_a_credential_free_origin(url: str) -> None:
    with pytest.raises(ValueError, match="memory URL"):
        _advisory(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.2:8001",
        "http://[::1]:8001",
        "https://memory.example.test",
    ],
)
def test_transport_allows_literal_loopback_http_or_any_https_origin(url: str) -> None:
    assert _advisory(url).endpoint.endswith("/recall")


@pytest.mark.parametrize(
    "changes",
    [
        {"timeout_seconds": True},
        {"timeout_seconds": "2"},
        {"timeout_seconds": 0},
        {"timeout_seconds": 31},
        {"timeout_seconds": float("nan")},
        {"timeout_seconds": 10**400},
        {"max_request_bytes": True},
        {"max_request_bytes": 127},
        {"max_request_bytes": 1024 * 1024 + 1},
        {"max_request_bytes": 128.5},
        {"max_response_bytes": True},
        {"max_response_bytes": 255},
        {"max_response_bytes": 8 * 1024 * 1024 + 1},
        {"max_response_bytes": 256.5},
    ],
)
def test_transport_bounds_are_strict(changes: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        _advisory(
            "http://127.0.0.1:8001",
            **changes,
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "top_k", "expected"),
    [
        ("", 1, ()),
        ("  ", 1, ()),
        (1, 1, ("query",)),
        ("q", True, ()),
        ("q", 0, ()),
        ("q", 21, ()),
        ("q", 1.5, ("top_k",)),
    ],
)
async def test_query_and_top_k_are_strict(
    query: object, top_k: object, expected: tuple[str, ...], pytestconfig: pytest.Config
) -> None:
    recall = _advisory("http://127.0.0.1:8001")
    message = "memory top_k" if query == "q" else "memory query"
    with pytest.raises(ValueError, match=message):
        with invalid_arguments(pytestconfig, "participants.remanentia_http", *expected):
            await recall.recall(cast(str, query), top_k=cast(int, top_k))


@pytest.mark.asyncio
async def test_request_and_response_size_caps_fail_before_unbounded_use(
    live_server: _LiveServer,
) -> None:
    request_limited = _advisory(live_server.url, max_request_bytes=128)
    with pytest.raises(ValueError, match="request exceeds"):
        await request_limited.recall("q" * 1000, top_k=1)
    assert live_server.plan.requests == []

    live_server.plan.body = b"{" + b" " * 300 + b"}"
    response_limited = _advisory(live_server.url, max_response_bytes=256)
    with pytest.raises(ValueError, match="response exceeds"):
        await response_limited.recall("q", top_k=1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("contents", "message"),
    [
        (None, "unavailable"),
        (b"", "empty"),
        (b"x" * (MAX_TOKEN_BYTES + 1), "size"),
        (b"\xff", "UTF-8"),
        (b"two words", "invalid bearer"),
        (b"a\nb", "invalid bearer"),
    ],
)
async def test_token_file_failures_are_bounded_and_never_echo_the_path(
    live_server: _LiveServer,
    tmp_path: Path,
    contents: bytes | None,
    message: str,
) -> None:
    token_file = tmp_path / "sensitive-name-token"
    if contents is not None:
        token_file.write_bytes(contents)
        token_file.chmod(0o600)
    recall = _advisory(live_server.url, token_file=token_file)
    with pytest.raises((ValueError, RuntimeError), match=message) as failure:
        await recall.recall("q", top_k=1)
    assert str(token_file) not in str(failure.value)
    assert live_server.plan.requests == []


@pytest.mark.asyncio
async def test_group_readable_token_file_is_refused_without_path_echo(
    live_server: _LiveServer, tmp_path: Path
) -> None:
    """Owner-only secret floor rejects mode 0644 tokens."""
    token_file = tmp_path / "leaky-token"
    token_file.write_text("still-secret", encoding="utf-8")
    token_file.chmod(0o644)
    recall = _advisory(live_server.url, token_file=token_file)
    with pytest.raises(RuntimeError, match="unavailable") as failure:
        await recall.recall("q", top_k=1)
    assert str(token_file) not in str(failure.value)
    assert live_server.plan.requests == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "content_type", "message"),
    [
        (b"not json", "application/json", "invalid JSON"),
        (b"\xff", "application/json", "invalid JSON"),
        (b'{"query":"q","results":[NaN]}', "application/json", "invalid JSON"),
        (_response(), "text/plain", "non-JSON"),
    ],
)
async def test_response_encoding_and_content_type_are_strict(
    live_server: _LiveServer,
    body: bytes,
    content_type: str,
    message: str,
) -> None:
    live_server.plan.body = body
    live_server.plan.content_type = content_type
    with pytest.raises(ValueError, match=message):
        await _advisory(live_server.url).recall("q", top_k=1)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ([], "mismatched"),
        ({"query": "wrong", "results": []}, "mismatched"),
        ({"query": "q", "results": None}, "results list"),
        ({"query": "q", "results": ["bad"]}, "malformed result"),
        ({"query": "q", "results": [_entry(name="")]}, "malformed result"),
        ({"query": "q", "results": [_entry(type=1)]}, "malformed result"),
        ({"query": "q", "results": [_entry(snippet="  ")]}, "malformed result"),
        ({"query": "q", "results": [_entry(score=True)]}, "malformed score"),
        ({"query": "q", "results": [_entry(score="0.5")]}, "malformed score"),
    ],
)
async def test_response_schema_is_strict(
    live_server: _LiveServer,
    payload: object,
    message: str,
) -> None:
    live_server.plan.body = json.dumps(payload).encode("utf-8")
    with pytest.raises(ValueError, match=message):
        await _advisory(live_server.url).recall("q", top_k=1)


@pytest.mark.asyncio
async def test_server_error_body_url_and_token_are_not_reflected(
    live_server: _LiveServer, tmp_path: Path
) -> None:
    token_file = tmp_path / "token"
    token_file.write_text("hidden-token", encoding="utf-8")
    token_file.chmod(0o600)
    live_server.plan.status = 500
    live_server.plan.body = b"hidden-token https://private.invalid/secret"
    with pytest.raises(RuntimeError, match="memory service request failed") as failure:
        await _advisory(live_server.url, token_file=token_file).recall("q", top_k=1)
    text = str(failure.value)
    assert "hidden-token" not in text
    assert "https://" not in text


@pytest.mark.asyncio
async def test_a_refused_recall_leaves_no_socket_open(live_server: _LiveServer) -> None:
    """A kept recall error holds no open socket: the HTTP error is closed first."""
    live_server.plan.status = 500
    live_server.plan.body = b"busy"
    recall = _advisory(live_server.url)
    with unclosed_resources() as leaked:
        kept = await keep_async_failure(lambda: recall.recall("q", top_k=1), RuntimeError)
    assert kept.text == "memory service request failed"
    assert (kept.http_errors, kept.open_http_errors) == (1, 0)
    assert leaked == []


@pytest.mark.asyncio
async def test_redirect_is_refused_without_a_second_request(live_server: _LiveServer) -> None:
    live_server.plan.status = 302
    live_server.plan.location = live_server.url + "/stolen"
    with pytest.raises(RuntimeError, match="request failed"):
        await _advisory(live_server.url).recall("q", top_k=1)
    assert len(live_server.plan.requests) == 1


@pytest.mark.asyncio
async def test_timeout_becomes_a_generic_request_failure(live_server: _LiveServer) -> None:
    live_server.plan.delay = 0.1
    with pytest.raises(RuntimeError, match="request failed"):
        await _advisory(live_server.url, timeout_seconds=0.01).recall("q", top_k=1)
