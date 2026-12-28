# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — bounded reads for outbound HTTP responses
"""Open HTTP(S) and read response bodies under strict byte ceilings.

An outbound call to a model provider, an Ollama endpoint, or any operator-
configured HTTP service returns a body the process must buffer. Reading it with
a bare ``response.read()`` trusts the peer to be well-behaved: a compromised or
merely misconfigured endpoint can stream an arbitrarily large body and exhaust
memory even when the content is ultimately discarded.

This is the shared response floor. It pre-rejects an oversized ``Content-Length``
without reading a byte, then reads at most ``limit + 1`` bytes so it can prove
the body is within the ceiling before returning it — the same bounded pattern
the OpenCode client already uses, in one reusable place so every provider path
inherits it. It caps size; content-type and structural validation stay with the
caller that knows the expected shape.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from http.client import HTTPMessage, HTTPResponse
from typing import IO, Protocol
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.url_parts import names_a_host

DEFAULT_RESPONSE_LIMIT = 8 * 1_048_576
"""Default ceiling (8 MiB) for one buffered outbound HTTP response body."""


class BoundedReadError(SynapseError, ValueError):
    """Raised when an HTTP response exceeds, or misdeclares, its byte ceiling.

    A :class:`ValueError` subclass so existing ``except ValueError`` and broad
    handlers around provider calls keep catching it. The message names the
    purpose and the limit, never the response body.
    """

    code = "bounded_read"


def _declared_size(response: HTTPResponse, limit: int) -> int | None:
    """Require a single unambiguous byte count when the provider declares one."""
    codings = response.headers.get_all("Transfer-Encoding", [])
    if codings and (len(codings) != 1 or not response.chunked):
        raise BoundedReadError("invalid_transfer_encoding")
    lengths = response.headers.get_all("Content-Length", [])
    if not lengths:
        return None
    if len(lengths) != 1 or codings:
        raise BoundedReadError("invalid_content_length")
    value = lengths[0].strip(" \t")
    if not value.isascii() or not value.isdecimal():
        raise BoundedReadError("invalid_content_length")
    digits = value.lstrip("0") or "0"
    if len(digits) > len(str(limit)) or int(digits) > limit:
        raise BoundedReadError("response_too_large")
    return int(digits)


def read_framed(
    response: HTTPResponse,
    *,
    limit: int = DEFAULT_RESPONSE_LIMIT,
    checkpoint: Callable[[], None] | None = None,
) -> bytes:
    """Read one complete, unambiguous HTTP response under a byte ceiling.

    Parameters
    ----------
    response : HTTPResponse
        Open response. The caller retains ownership and must close it.
    limit : int, default=DEFAULT_RESPONSE_LIMIT
        Maximum decoded body size in bytes.
    checkpoint : Callable[[], None] | None, default=None
        Called before reading and after each read. Raise to interrupt the transfer.

    Returns
    -------
    bytes
        Complete body. Without a length or chunked coding, EOF is the boundary.

    Raises
    ------
    BoundedReadError
        A stable reason code for an invalid length, coding, size or early EOF.
    http.client.IncompleteRead
        The chunked transfer ended before its terminating chunk.
    """
    if limit < 0:
        raise ValueError("HTTP response limit must be nonnegative")
    if checkpoint is not None:
        checkpoint()
    expected = _declared_size(response, limit)
    body = bytearray()
    while True:
        chunk = response.read1(min(8192, limit + 1 - len(body)))
        if checkpoint is not None:
            checkpoint()
        if not chunk:
            break
        body.extend(chunk)
        if len(body) > limit:
            raise BoundedReadError("response_too_large")
    if expected is not None and len(body) != expected:
        raise BoundedReadError("incomplete_response")
    return bytes(body)


class _Readable(Protocol):
    """The minimal response surface the bounded reader needs."""

    def read(self, amount: int, /) -> bytes: ...


def read_bounded(
    response: _Readable,
    *,
    limit: int = DEFAULT_RESPONSE_LIMIT,
    purpose: str = "HTTP response",
) -> bytes:
    """Return the response body, or raise if it exceeds ``limit`` bytes.

    Parameters
    ----------
    response : _Readable
        An open HTTP response (``http.client.HTTPResponse``,
        ``urllib.error.HTTPError``, or any object with ``read(int)`` and an
        optional ``headers`` mapping).
    limit : int, default=DEFAULT_RESPONSE_LIMIT
        Maximum bytes accepted; defaults to :data:`DEFAULT_RESPONSE_LIMIT`.
    purpose : str, default="HTTP response"
        Human name for the call, placed in every error (e.g. ``"chat backend
        response"``).

    Returns
    -------
    bytes
        The response body, guaranteed to be at most ``limit`` bytes.

    Raises
    ------
    BoundedReadError
        If the declared ``Content-Length`` exceeds ``limit``, the header is
        malformed, or the streamed body exceeds ``limit``.
    """
    headers = getattr(response, "headers", None)
    declared_raw = headers.get("Content-Length") if headers is not None else None
    if declared_raw is not None:
        try:
            declared = int(declared_raw)
        except (TypeError, ValueError) as exc:
            raise BoundedReadError(f"{purpose}: invalid Content-Length header") from exc
        if declared > limit:
            raise BoundedReadError(
                f"{purpose}: declared {declared} bytes exceeds the {limit}-byte limit"
            )
    data = response.read(limit + 1)
    if len(data) > limit:
        raise BoundedReadError(f"{purpose}: response exceeds the {limit}-byte limit")
    return bytes(data)


def _check_url(url: str, schemes: tuple[str, ...]) -> None:
    """Require an allowed HTTP scheme and a network host."""
    if not names_a_host(url, schemes):
        raise ValueError(f"expected a URL with a host and one of: {', '.join(schemes)}")


class _BoundedRedirect(HTTPRedirectHandler):
    """Discard the intermediate body and validate the next connection.

    The constructor keeps the caller's explicit HTTP allowance for this
    request.
    """

    def __init__(self, schemes: tuple[str, ...]) -> None:
        super().__init__()
        self._schemes = schemes

    def http_error_302(
        self, req: Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage
    ) -> HTTPResponse | None:
        """Close the intermediate body before urllib attempts to drain it."""
        fp.close()
        response: HTTPResponse | None = super().http_error_302(req, fp, code, msg, headers)
        return response

    http_error_301 = http_error_302
    http_error_303 = http_error_302
    http_error_307 = http_error_302
    http_error_308 = http_error_302

    def redirect_request(
        self, req: Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str
    ) -> Request | None:
        """Validate the next scheme and keep HTTPS connections on HTTPS."""
        schemes = ("https",) if urlsplit(req.full_url).scheme == "https" else self._schemes
        _check_url(newurl, schemes)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_http_bounded(
    request: str | Request,
    *,
    timeout: float,
    limit: int = DEFAULT_RESPONSE_LIMIT,
    allow_http: bool = False,
    purpose: str = "HTTP response",
) -> bytes:
    """Fetch a bounded, unauthenticated response and close it before returning.

    Parameters
    ----------
    request : str | Request
        URL or request including its method, body and content headers.
    timeout : float
        Positive, finite socket timeout in seconds.
    limit : int, default=DEFAULT_RESPONSE_LIMIT
        Maximum response bytes to accept.
    allow_http : bool, default=False
        Permit cleartext HTTP. HTTPS connections keep HTTPS on redirect.
    purpose : str, default="HTTP response"
        Human name for the response in size errors.

    Returns
    -------
    bytes
        The complete response body within the limit.

    Raises
    ------
    ValueError
        An invalid limit, timeout or URL, or an oversized response.
    OSError
        A transport failure, including an HTTP refusal.
    """
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("HTTP socket timeout must be positive and finite")
    if limit < 0:
        raise ValueError("HTTP byte limit must be non-negative")
    schemes = ("https", "http") if allow_http else ("https",)
    _check_url(request.full_url if isinstance(request, Request) else request, schemes)
    opener = build_opener(_BoundedRedirect(schemes))
    try:
        with opener.open(request, timeout=timeout) as response:
            return read_bounded(response, limit=limit, purpose=purpose)
    except HTTPError as refusal:
        refusal.close()
        raise
