# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — module-owned hub HTTP probe and authentication tests
"""Exercise HTTP response, token extraction, authorization, and route contracts."""

from __future__ import annotations

import asyncio
import contextlib
import json

import pytest
from websockets.asyncio.server import ServerConnection, serve
from websockets.datastructures import Headers
from websockets.http11 import Request, Response

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import http_get, running_hub
from synapse_channel.core import hub_http
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.metrics import HEALTH_CONTENT_TYPE, PROMETHEUS_CONTENT_TYPE


async def test_non_upgrade_callback_refuses_a_real_http_connection() -> None:
    """The legacy callback guard handles an actual HTTP connection without registration."""
    hub = SynapseHub(enable_metrics=True)
    port = 0
    observed: list[tuple[ServerConnection, Response]] = []

    def probe(_connection: ServerConnection, request: Request) -> Response | None:
        """Use the production HTTP boundary on the actual listening address."""
        return hub_http.http_request_response(hub, request, bind_host="127.0.0.1", bind_port=port)

    async def callback(connection: ServerConnection, request: Request, response: Response) -> None:
        """Present the real non-upgrade connection at the public callback boundary."""
        assert connection.request is request
        assert connection.response is response
        assert response.status_code == 200
        await hub.handler(connection)
        observed.append((connection, response))
        assert hub.connected_clients == set()

    try:
        async with serve(
            hub.handler, "127.0.0.1", 0, process_request=probe, process_response=callback
        ) as server:
            port = int(server.sockets[0].getsockname()[1])
            status, _headers, body = await http_get(
                f"ws://127.0.0.1:{port}", "/health", host="127.0.0.1"
            )
            assert status == 200
            assert json.loads(body)["status"] == "ok"
        assert len(observed) == 1
        assert hub.connected_clients == set()
        assert hub.agent_sockets == {}
    finally:
        hub.close()


def _request(path: str, *, authorization: str | None = None) -> Request:
    """Build the HTTP request shape passed to the WebSocket server hook."""
    headers = Headers()
    if authorization is not None:
        headers["Authorization"] = authorization
    return Request(path, headers)


def test_response_builders_pin_status_headers_and_body_lengths() -> None:
    """Success and rejection responses remain complete HTTP/1.1 response objects."""
    body = b'{"status":"ok"}'
    ok = hub_http.http_ok(body, HEALTH_CONTENT_TYPE)
    assert ok.status_code == 200
    assert ok.reason_phrase == "OK"
    assert ok.headers["Content-Type"] == HEALTH_CONTENT_TYPE
    assert ok.headers["Content-Length"] == str(len(body))
    assert ok.body == body

    denied = hub_http.http_unauthorized()
    assert denied.status_code == 401
    assert denied.reason_phrase == "Unauthorized"
    assert denied.headers["Content-Type"] == "text/plain; charset=utf-8"
    assert denied.headers["Content-Length"] == str(len(denied.body))
    assert denied.headers["WWW-Authenticate"] == 'Bearer realm="synapse-metrics"'
    assert denied.body == b"unauthorized\n"


@pytest.mark.parametrize(
    ("path", "authorization", "query_token_ok", "expected"),
    [
        pytest.param(
            "/metrics?token=query",
            "Bearer  header-token  ",
            True,
            "header-token",
            id="bearer-wins-and-strips",
        ),
        pytest.param(
            "/metrics?token=query",
            "Basic ignored",
            False,
            "",
            id="query-disabled",
        ),
        pytest.param(
            "/metrics?step=15&token=query-token",
            None,
            True,
            "query-token",
            id="query-enabled-after-other-field",
        ),
        pytest.param(
            "/metrics?step=15&mode=full",
            None,
            True,
            "",
            id="query-enabled-but-absent",
        ),
    ],
)
def test_request_metrics_token_obeys_header_precedence_and_query_opt_in(
    path: str,
    authorization: str | None,
    query_token_ok: bool,
    expected: str,
) -> None:
    """Bearer tokens take precedence and URL tokens remain explicitly opt-in."""
    request = _request(path, authorization=authorization)
    assert hub_http.request_metrics_token(request, query_token_ok=query_token_ok) == expected


@pytest.mark.parametrize(
    ("metrics_token", "authorization", "query_token_ok", "expected"),
    [
        pytest.param(None, None, False, True, id="unconfigured-is-open"),
        pytest.param("secret", "Bearer secret", False, True, id="matching-bearer"),
        pytest.param("secret", "Bearer wrong", False, False, id="wrong-bearer"),
        pytest.param("secret", None, False, False, id="missing-token"),
    ],
)
def test_metrics_authorised_enforces_only_a_configured_exact_token(
    metrics_token: str | None,
    authorization: str | None,
    query_token_ok: bool,
    expected: bool,
) -> None:
    """A configured token admits only an exact extracted token."""
    request = _request("/metrics", authorization=authorization)
    assert (
        hub_http.metrics_authorised(
            request,
            metrics_token=metrics_token,
            query_token_ok=query_token_ok,
        )
        is expected
    )


def test_endpoint_falls_through_and_privately_rejects_missing_credentials() -> None:
    """WebSocket paths fall through while protected probe paths fail with 401."""
    hub = SynapseHub(metrics_token="secret")
    assert hub_http.http_endpoint_response(hub, _request("/socket?token=secret")) is None

    denied = hub_http.http_endpoint_response(hub, _request("/metrics"))
    assert denied is not None
    assert denied.status_code == 401
    assert denied.body == b"unauthorized\n"
    assert b"synapse_up" not in denied.body


def test_endpoint_renders_authorised_metrics_and_health_snapshots() -> None:
    """Both probe routes expose their production payload and content type."""
    hub = SynapseHub(
        hub_id="syn-http-test",
        metrics_token="secret",
        metrics_query_token_ok=True,
        clock=lambda: 100.0,
    )

    metrics = hub_http.http_endpoint_response(
        hub,
        _request("/metrics?step=15&token=secret"),
    )
    assert metrics is not None
    assert metrics.status_code == 200
    assert metrics.headers["Content-Type"] == PROMETHEUS_CONTENT_TYPE
    assert metrics.headers["Content-Length"] == str(len(metrics.body))
    assert b"# TYPE synapse_up gauge" in metrics.body
    assert b"synapse_up 1" in metrics.body

    health = hub_http.http_endpoint_response(
        hub,
        _request("/health?verbose=1", authorization="Bearer secret"),
    )
    assert health is not None
    assert health.status_code == 200
    assert health.headers["Content-Type"] == HEALTH_CONTENT_TYPE
    assert health.headers["Content-Length"] == str(len(health.body))
    snapshot = json.loads(health.body)
    assert snapshot["status"] == "ok"
    assert snapshot["hub_id"] == "syn-http-test"
    assert snapshot["uptime_seconds"] == 0.0


@pytest.mark.parametrize(
    ("path", "query_token_ok"),
    [
        pytest.param("/metrics", False, id="header-only"),
        pytest.param("/metrics?token=secret", True, id="query-fallback-not-consulted"),
    ],
)
def test_repeated_authorization_header_yields_no_token(path: str, query_token_ok: bool) -> None:
    """Two Authorization values are ambiguous even when both carry the right token."""
    headers = Headers()
    headers["Authorization"] = "Bearer secret"
    headers["Authorization"] = "Bearer secret"
    request = Request(path, headers)
    assert hub_http.request_metrics_token(request, query_token_ok=query_token_ok) == ""
    assert not hub_http.metrics_authorised(
        request, metrics_token="secret", query_token_ok=query_token_ok
    )


async def test_live_repeated_authorization_on_metrics_is_401_not_500() -> None:
    """The served probe route refuses the ambiguous request and keeps serving."""
    hub = SynapseHub(hub_id="syn-http", enable_metrics=True, metrics_token="secret")
    async with running_hub(hub) as (_, uri):
        port = int(uri.rsplit(":", 1)[1])
        lines = ["GET /metrics HTTP/1.1", "Host: localhost", "Connection: close"]
        lines += ["Authorization: Bearer secret", "Authorization: Bearer secret"]
        reader, writer = await asyncio.open_connection("localhost", port)
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
        await writer.drain()
        raw = await asyncio.wait_for(reader.read(), timeout=HANG_GUARD_SECONDS)
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()
        assert raw.split(b"\r\n", 1)[0] == b"HTTP/1.1 401 Unauthorized"
        assert raw.endswith(b"\r\n\r\nunauthorized\n")
        status, _, body = await http_get(uri, "/metrics", authorization="Bearer secret")
        assert status == 200
        assert "synapse_up" in body


@pytest.mark.parametrize("path", ["/metrics", "/health"])
async def test_probe_routes_refuse_a_foreign_host_like_the_handshake(path: str) -> None:
    """A DNS-rebinding page names its own host; an open loopback probe must not answer it."""
    async with running_hub(SynapseHub(hub_id="syn-probe", enable_metrics=True)) as (_hub, uri):
        port = int(uri.rsplit(":", 1)[1])
        trusted, _, _ = await http_get(uri, path, host=f"localhost:{port}")
        foreign, _, body = await http_get(uri, path, host=f"attacker.example:{port}")
    assert trusted == 200
    assert foreign == 403
    assert "synapse" not in body and "hub_id" not in body


async def test_an_advertised_host_admits_a_scraper_that_uses_that_name() -> None:
    """Scrapers reaching the hub by another name are admitted through --advertised-host."""
    hub = SynapseHub(hub_id="syn-probe", enable_metrics=True, advertised_host="scraper.internal")
    async with running_hub(hub) as (_hub, uri):
        port = int(uri.rsplit(":", 1)[1])
        status, _, body = await http_get(uri, "/health", host=f"scraper.internal:{port}")
    assert status == 200
    assert json.loads(body)["hub_id"] == "syn-probe"
