# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — read one public source over HTTPS, within a size and on its own host
"""Read a public source for a tool of this repository, over HTTPS alone.

``urllib.request.urlopen`` also opens files and FTP addresses, and it follows a redirect
to plain HTTP. The opener here has the HTTPS handler alone, and it refuses a redirect to
another host or another scheme before it sends anything there.
"""

from __future__ import annotations

import ssl
from http.client import HTTPMessage, HTTPResponse
from typing import IO, cast
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import (
    HTTPDefaultErrorHandler,
    HTTPErrorProcessor,
    HTTPRedirectHandler,
    HTTPSHandler,
    OpenerDirector,
    ProxyHandler,
    Request,
)


class FetchRefusedError(ValueError):
    """The address, its redirect or the size of its answer is not acceptable."""


class _SameHostOverHttps(HTTPRedirectHandler):
    """Follow a redirect only over HTTPS and only on the host that was asked."""

    def redirect_request(
        self, req: Request, fp: IO[bytes], code: int, msg: str, headers: HTTPMessage, newurl: str
    ) -> Request | None:
        """Return the next request, or refuse it and close the answer that asked for it."""
        target = urlsplit(newurl)
        if target.scheme != "https" or target.hostname != urlsplit(req.full_url).hostname:
            fp.close()
            raise FetchRefusedError("the source redirected to another host or away from HTTPS")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_https(
    source: str | Request, *, limit: int, timeout: float, context: ssl.SSLContext | None = None
) -> bytes:
    """Return the body of one public source.

    A refusal of the server is raised as :class:`urllib.error.HTTPError` with its response
    closed. An unacceptable address, redirect or size is a :class:`FetchRefusedError`.

    Parameters
    ----------
    source : str or urllib.request.Request
        The address, or a request that carries headers.
    limit : int
        The most bytes the body may have.
    timeout : float
        Seconds that one network operation may take.
    context : ssl.SSLContext or None, default=None
        The trust to use; the default is that of the system.

    Returns
    -------
    bytes
        The whole body.
    """
    request = source if isinstance(source, Request) else Request(source)
    if urlsplit(request.full_url).scheme != "https":
        raise FetchRefusedError("only an HTTPS address is read")
    opener = OpenerDirector()
    for handler in (
        ProxyHandler(),
        HTTPSHandler(context=context),
        _SameHostOverHttps(),
        HTTPDefaultErrorHandler(),
        HTTPErrorProcessor(),
    ):
        opener.add_handler(handler)
    try:
        with cast(HTTPResponse, opener.open(request, timeout=timeout)) as response:
            body = response.read(limit + 1)
    except HTTPError as refusal:
        # Close the refused response's socket now, not at garbage collection.
        refusal.close()
        raise
    if len(body) > limit:
        raise FetchRefusedError(f"the source sent more than {limit} bytes")
    return body
