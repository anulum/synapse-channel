# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — provider response framing over loopback
"""Check the public provider transport against real HTTP responses."""

from __future__ import annotations

import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from hang_guard import HANG_GUARD_SECONDS
from http_server_helpers import LocalHttpResponder
from synapse_channel.client.provider_http import ProviderHTTPClient, ProviderHTTPError
from synapse_channel.client.provider_profiles import PROFILES
from synapse_channel.core.http_response import DEFAULT_RESPONSE_LIMIT

_JSON = b'{"choices":[{"message":{"content":"private"}}]}'
_SSE = b'data: {"choices":[{"delta":{"content":"private"}}]}\n\n'


def _complete(url: str, stream: bool, cancel: threading.Event | None = None) -> str:
    """Request a completion from the test's loopback endpoint."""
    client = ProviderHTTPClient(PROFILES["openai"], api_key="private-key", base_url=url)
    return client.complete(
        model="m",
        system_prompt="s",
        user_prompt="u",
        max_output_tokens=8,
        stream=stream,
        cancel=cancel,
    ).text


@pytest.mark.parametrize("timeout", [float("nan"), float("inf"), -1.0])
def test_provider_rejects_unusable_socket_deadlines(timeout: float) -> None:
    """Reject unbounded or invalid waits before opening a socket."""
    with pytest.raises(ValueError, match="timeout must be positive"):
        ProviderHTTPClient(PROFILES["ollama"], api_key="", timeout=timeout)


def test_connection_refusal_is_a_redacted_provider_error() -> None:
    """A reserved, non-listening loopback port refuses connections without a race."""
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        with pytest.raises(ProviderHTTPError) as caught:
            _complete(f"http://127.0.0.1:{reserved.getsockname()[1]}", False)
    assert str(caught.value) == "provider connection_error"


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize(
    ("length", "code"),
    [
        ("4096", "incomplete_response"),
        (str(DEFAULT_RESPONSE_LIMIT + 1), "response_too_large"),
        ("-1", "invalid_content_length"),
        ("private", "invalid_content_length"),
    ],
)
def test_valid_payload_cannot_hide_invalid_framing(stream: bool, length: str, code: str) -> None:
    """A parseable body cannot excuse premature EOF or an unacceptable length."""
    with LocalHttpResponder(
        body=_SSE if stream else _JSON, response_headers={"Content-Length": length}
    ) as server:
        with pytest.raises(ProviderHTTPError) as caught:
            _complete(server.url, stream)
    assert str(caught.value) == f"provider {code}"
    assert len(server.requests) == 1


def _wire_reply(
    headers: bytes | None, body: bytes, *, stream: bool, cancel: threading.Event | None = None
) -> str:
    """Serve one POST with exact framing, including duplicate headers and early EOF."""

    class Handler(BaseHTTPRequestHandler):
        """Serve one exact response or disconnect before sending headers."""

        def do_POST(self) -> None:
            """Read the dispatch before releasing the response or signalling cancellation."""
            self.rfile.read(int(self.headers["Content-Length"]))
            if cancel is not None:
                cancel.set()
            if headers is None:
                return
            self.wfile.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\n" + headers + b"\r\n" + body)

    with HTTPServer(("127.0.0.1", 0), Handler) as server, ThreadPoolExecutor(1) as pool:
        server.timeout = 5
        response = pool.submit(server.handle_request)
        try:
            return _complete(f"http://127.0.0.1:{server.server_port}", stream, cancel)
        finally:
            response.result(timeout=HANG_GUARD_SECONDS)


@pytest.mark.parametrize("stream", [False, True])
def test_cancellation_after_dispatch_discards_the_reply(stream: bool) -> None:
    """Cancel a real in-flight turn only after its POST has reached the provider."""
    cancel = threading.Event()
    with pytest.raises(ProviderHTTPError) as caught:
        _wire_reply(b"", _SSE if stream else _JSON, stream=stream, cancel=cancel)
    assert cancel.is_set()
    assert str(caught.value) == "provider cancelled"


@pytest.mark.parametrize(
    "headers",
    [
        b"Content-Length: 1\r\nContent-Length: 2\r\n",
        b"Content-Length: 1\r\nTransfer-Encoding: chunked\r\n",
    ],
)
def test_ambiguous_response_lengths_are_refused(headers: bytes) -> None:
    """Refuse ambiguous framing before interpreting any provider data."""
    with pytest.raises(ProviderHTTPError) as caught:
        _wire_reply(headers, b"0\r\n\r\n", stream=False)
    assert str(caught.value) == "provider invalid_content_length"


@pytest.mark.parametrize("stream", [False, True])
def test_chunked_completion_requires_a_terminal_chunk(stream: bool) -> None:
    """Chunk boundaries may split JSON, but a missing terminator invalidates it."""
    headers = b"Transfer-Encoding: chunked\r\n"
    body = _SSE if stream else _JSON
    chunks = b"".join(b"%x\r\n" % len(part) + part + b"\r\n" for part in (body[:11], body[11:]))
    assert _wire_reply(headers, chunks + b"0\r\n\r\n", stream=stream) == "private"
    with pytest.raises(ProviderHTTPError) as caught:
        _wire_reply(headers, chunks, stream=stream)
    assert str(caught.value) == "provider incomplete_response"


@pytest.mark.parametrize("stream", [False, True])
def test_close_delimited_reply_obeys_the_same_byte_limit(stream: bool) -> None:
    """Without Content-Length accept exactly the limit and refuse the next byte."""
    payload = (_SSE if stream else _JSON).ljust(DEFAULT_RESPONSE_LIMIT)
    assert _wire_reply(b"", payload, stream=stream) == "private"
    with pytest.raises(ProviderHTTPError) as caught:
        _wire_reply(b"", payload + b" ", stream=stream)
    assert str(caught.value) == "provider response_too_large"


@pytest.mark.parametrize(
    "headers",
    [
        b"Transfer-Encoding: gzip\r\n",
        b"Transfer-Encoding: chunked\r\nTransfer-Encoding: chunked\r\n",
    ],
)
def test_unsupported_transfer_codings_cannot_masquerade_as_json(headers: bytes) -> None:
    """Do not parse a representation the transport has not unambiguously decoded."""
    with pytest.raises(ProviderHTTPError) as caught:
        _wire_reply(headers, _JSON, stream=False)
    assert str(caught.value) == "provider invalid_transfer_encoding"


def test_cancelled_request_stays_cancelled_when_the_connection_drops() -> None:
    """The provider hangs up after dispatch while the client is cancelling."""
    cancel = threading.Event()
    with pytest.raises(ProviderHTTPError) as caught:
        _wire_reply(None, b"", stream=True, cancel=cancel)
    assert cancel.is_set()
    assert str(caught.value) == "provider cancelled"
