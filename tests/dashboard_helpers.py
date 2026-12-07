# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — dashboard test helpers

"""Shared helpers for the dashboard HTTP/CLI test suite."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

if TYPE_CHECKING:
    from synapse_channel.dashboard import DashboardServer

_READ_TIMEOUT_SECONDS = 30
"""How long one GET may wait before the test fails as hung.

The tests assert what a response says, never how fast it came. A server's cold
first request on a host at load 15 took over 3 seconds, so this is a guard
against a hang, not a latency budget.
"""


def own_origin(url: str) -> str:
    """Return the ``Origin`` a page served at ``url`` sends: ``http://`` and its authority."""
    return f"http://{urlsplit(url).netloc}"


def _http_get(url: str, *, authorization: str | None = None) -> tuple[int, str, str]:
    headers = {"Connection": "close"}
    if authorization is not None:
        headers["Authorization"] = authorization
    request = Request(url, headers=headers)
    try:
        with urlopen(request, timeout=_READ_TIMEOUT_SECONDS) as response:
            return (
                response.status,
                response.headers.get_content_type(),
                response.read().decode("utf-8"),
            )
    except HTTPError as exc:
        with exc:
            return exc.code, exc.headers.get_content_type(), exc.read().decode("utf-8")


def _authorized_get(
    server: DashboardServer,
    path: str,
    *,
    authorization: str | None = None,
    unauthenticated: bool = False,
) -> tuple[int, str, str]:
    """GET ``path`` on ``server``, presenting its generated read token by default.

    Live/page reads are gated by a bearer in every posture, so a read against a
    server the caller left tokenless must present the token the server generated.
    Pass ``authorization`` to present a specific (for example wrong) bearer, or
    ``unauthenticated=True`` to exercise the no-bearer path.
    """
    if not unauthenticated and authorization is None:
        token = server.dashboard_token
        authorization = None if token is None else f"Bearer {token}"
    return _http_get(server.url(path), authorization=authorization)


def _feeds_server(
    *,
    reliability_db: Path | None = None,
    federation_store: Path | None = None,
    cockpit_dist: Path | None = None,
    dashboard_token: str | None = None,
    scope_groups_file: Path | None = None,
) -> DashboardServer:
    """Start a dashboard with store feeds against an unreachable hub."""
    from synapse_channel.dashboard import start_dashboard_server

    return start_dashboard_server(
        host="127.0.0.1",
        port=0,
        uri="ws://127.0.0.1:1",
        name="SYNAPSE-CHANNEL/dashboard",
        token=None,
        dashboard_token=dashboard_token,
        ready_timeout=0.01,
        response_timeout=0.01,
        refresh_seconds=5,
        allow_non_loopback=False,
        reliability_db=reliability_db,
        federation_store=federation_store,
        cockpit_dist=cockpit_dist,
        scope_groups_file=scope_groups_file,
    )
