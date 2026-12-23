# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for bounded outbound HTTP response reads
"""Exercise the bounded HTTP response reader: ceilings, headers, and refusals."""

from __future__ import annotations

from contextlib import closing
from http.client import HTTPConnection
from urllib.error import HTTPError

import pytest

from hang_guard import HANG_GUARD_SECONDS
from http_server_helpers import LocalHttpResponder, keep_failure
from synapse_channel.core.http_response import (
    DEFAULT_RESPONSE_LIMIT,
    BoundedReadError,
    fetch_http_bounded,
    read_bounded,
    read_framed,
)


def test_http_fetch_requires_explicit_cleartext_permission() -> None:
    """The real server receives only the explicitly permitted request."""
    with LocalHttpResponder(body=b"answer") as server:
        with pytest.raises(ValueError, match="https"):
            fetch_http_bounded(server.url, timeout=1)
        assert server.requests == []
        assert (
            fetch_http_bounded(server.url, timeout=HANG_GUARD_SECONDS, allow_http=True) == b"answer"
        )
        assert len(server.requests) == 1


@pytest.mark.parametrize(
    ("url", "timeout", "limit", "reason"),
    [
        ("https://localhost", 0.0, 8, "timeout"),
        ("https://localhost", float("inf"), 8, "timeout"),
        ("https://localhost", 1.0, -1, "byte limit"),
        ("https:///missing", 1.0, 8, "host"),
    ],
)
def test_http_fetch_rejects_invalid_parameters(
    url: str, timeout: float, limit: int, reason: str
) -> None:
    """Reject an invalid request before opening a connection."""
    with pytest.raises(ValueError, match=reason):
        fetch_http_bounded(url, timeout=timeout, limit=limit)


def test_http_fetch_follows_local_http_redirect_and_closes_refusal() -> None:
    """A permitted redirect reaches its destination and releases the refusal."""
    with LocalHttpResponder(body=b"offline", status=503) as destination:
        with LocalHttpResponder(
            body=b"", status=307, response_headers={"Location": destination.url}
        ) as redirect:
            failure = keep_failure(
                lambda: fetch_http_bounded(
                    redirect.url, timeout=HANG_GUARD_SECONDS, allow_http=True
                ),
                HTTPError,
            )
            assert failure.http_errors == 1 and failure.open_http_errors == 0
            assert len(redirect.requests) == len(destination.requests) == 1


class _Response:
    """Minimal ``read(int)`` + optional ``headers`` mapping response double."""

    def __init__(self, body: bytes, *, content_length: object = None, with_headers: bool = True):
        self._body = body
        self._pos = 0
        if with_headers:
            self.headers: dict[str, object] = {}
            if content_length is not None:
                self.headers["Content-Length"] = content_length

    def read(self, amount: int) -> bytes:
        chunk = self._body[self._pos : self._pos + amount]
        self._pos += len(chunk)
        return chunk


class _HeaderlessResponse:
    """A response object that exposes no ``headers`` attribute at all."""

    def __init__(self, body: bytes):
        self._body = body

    def read(self, amount: int) -> bytes:
        return self._body[:amount]


def test_returns_a_body_within_the_limit() -> None:
    result = read_bounded(_Response(b"hello"), limit=1024)
    assert result == b"hello"
    assert isinstance(result, bytes)


def test_accepts_a_body_exactly_at_the_limit() -> None:
    assert read_bounded(_Response(b"x" * 10), limit=10) == b"x" * 10


def test_reads_when_the_response_has_no_headers_attribute() -> None:
    assert read_bounded(_HeaderlessResponse(b"hi"), limit=64) == b"hi"


def test_reads_when_headers_carry_no_content_length() -> None:
    assert read_bounded(_Response(b"body", with_headers=True), limit=64) == b"body"


def test_rejects_an_oversized_declared_content_length_without_reading() -> None:
    response = _Response(b"x" * 3, content_length="9999")
    with pytest.raises(BoundedReadError, match="declared 9999 bytes exceeds"):
        read_bounded(response, limit=10)
    # The pre-check fired before any body was consumed.
    assert response._pos == 0


def test_rejects_a_malformed_content_length() -> None:
    with pytest.raises(BoundedReadError, match="invalid Content-Length"):
        read_bounded(_Response(b"x", content_length="not-a-number"), limit=10)


def test_rejects_a_streamed_body_over_the_limit() -> None:
    with pytest.raises(BoundedReadError, match="exceeds the 10-byte limit"):
        read_bounded(_Response(b"x" * 20), limit=10)


def test_rejects_a_body_that_lies_below_its_content_length() -> None:
    # A truthful-looking small Content-Length passes the pre-check, but the
    # streamed body still gets bounded and refused.
    response = _Response(b"x" * 20, content_length="5")
    with pytest.raises(BoundedReadError, match="exceeds the 10-byte limit"):
        read_bounded(response, limit=10)


def test_names_the_purpose_in_the_error() -> None:
    with pytest.raises(BoundedReadError, match="ollama tags: response exceeds"):
        read_bounded(_Response(b"x" * 5), limit=2, purpose="ollama tags")


def test_default_limit_is_eight_mebibytes() -> None:
    assert DEFAULT_RESPONSE_LIMIT == 8 * 1_048_576


def test_bounded_read_error_is_a_value_error() -> None:
    # Existing broad ``except ValueError`` handlers around provider calls must
    # keep catching the refusal.
    assert issubclass(BoundedReadError, ValueError)


def test_framed_reader_validates_byte_limit_before_consuming_input() -> None:
    """Reject an invalid limit before reading, then accept the exact six-byte response."""
    with LocalHttpResponder(body=b"answer") as server:
        with closing(
            HTTPConnection("127.0.0.1", server.port, timeout=HANG_GUARD_SECONDS)
        ) as connection:
            connection.request("GET", "/")
            with connection.getresponse() as response:
                with pytest.raises(ValueError, match="nonnegative"):
                    read_framed(response, limit=-1)
                assert read_framed(response, limit=6) == b"answer"
    assert len(server.requests) == 1
