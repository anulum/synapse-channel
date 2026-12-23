# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — dashboard POST /operation/stop
"""A dashboard stop is the socket's stop: same journal, own capability, reserved lane."""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

import operation_attempt_scenario as scene
import synapse_channel.dashboard as dashboard_module
import synapse_channel.dashboard_operator_writes as operator_writes_module
from dashboard_helpers import own_origin
from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel.core.acl import OPERATION_STOP, AclPolicy, AclRule
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.dashboard import DashboardServer, start_dashboard_server
from synapse_channel.dashboard_operator import DELIVERED, DENIED, RECORDED, RelayOutcome

_TOKEN = "op-token"
_BEARER = f"Bearer {_TOKEN}"
# A live hub answers each relay in milliseconds; a loaded CI runner has taken over two
# seconds for the second relay's connect and answer. The headroom only delays a failure.
_LIVE_HUB_TIMEOUT = 10.0
_FIELDS = {
    "scope": "installation",
    "reason": "hold the line",
    "idem_key": "stop-1",
}


def _post(
    url: str, body: dict[str, Any], *, authorization: str | None = _BEARER
) -> tuple[int, str]:
    """POST one JSON body with this dashboard's own Origin."""
    raw = json.dumps(body).encode("utf-8")
    headers = {
        "Connection": "close",
        "Content-Type": "application/json",
        "Origin": own_origin(url),
    }
    if authorization is not None:
        headers["Authorization"] = authorization
    request = Request(url, data=raw, headers=headers, method="POST")
    try:
        with urlopen(request, timeout=3 * _LIVE_HUB_TIMEOUT) as response:
            return response.status, response.read().decode("utf-8")
    except HTTPError as exc:
        with exc:
            return exc.code, exc.read().decode("utf-8")


def _server(
    *,
    uri: str = "ws://hub.invalid",
    operator_name: str | None = None,
    relay_timeout: float = HANG_GUARD_SECONDS,
) -> DashboardServer:
    """Start an armed dashboard against ``uri`` whose relay waits ``relay_timeout`` seconds."""
    return start_dashboard_server(
        host="127.0.0.1",
        port=0,
        uri=uri,
        name="DASH",
        token=None,
        ready_timeout=relay_timeout,
        response_timeout=relay_timeout,
        refresh_seconds=5,
        allow_non_loopback=False,
        operator=True,
        operator_name=operator_name,
        dashboard_token=_TOKEN,
    )


class _StopRelay:
    """A relay that records one stop and returns a fixed outcome."""

    def __init__(self, **_kwargs: object) -> None:
        self.calls: list[tuple[str, str, str]] = []

    async def relay_message(self, to: str, text: str) -> RelayOutcome:
        del to, text
        return RelayOutcome(DELIVERED, "delivered")

    async def relay_operation_stop(self, scope: str, reason: str, idem_key: str) -> RelayOutcome:
        self.calls.append((scope, reason, idem_key))
        return RelayOutcome(
            RECORDED,
            "the scope installation is stopped",
            {
                "answer": "stop_recorded",
                "scope": scope,
                "request_key": idem_key,
                "live": {"replayed": False},
            },
        )


def test_a_malformed_stop_is_refused_before_any_relay() -> None:
    server = _server()
    try:
        missing, missing_body = _post(
            server.url("/operation/stop"),
            {"scope": "installation", "reason": "hold the line"},
        )
        foreign_status, foreign_body = _post(
            server.url("/operation/stop"), {**_FIELDS, "sender": "someone"}
        )
    finally:
        server.close()
    assert missing == 400
    assert "idem_key" in missing_body
    assert foreign_status == 400
    assert "unknown field" in foreign_body


def test_a_stop_is_admitted_while_the_write_window_is_full(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The shared window refuses an ordinary write and still admits a stop."""
    relay = _StopRelay()
    monkeypatch.setattr(dashboard_module, "OPERATOR_RATE_MAX", 1)
    monkeypatch.setattr(operator_writes_module, "OperatorRelay", lambda **_kwargs: relay)
    server = _server()
    try:
        filled, _ = _post(server.url("/message"), {"to": "x", "text": "hi"})
        limited, limited_body = _post(server.url("/message"), {"to": "x", "text": "hi"})
        status, body = _post(server.url("/operation/stop"), _FIELDS)
    finally:
        server.close()
    assert filled == 200
    assert limited == 429
    assert "rate limit" in limited_body
    assert status == 200
    document = json.loads(body)
    assert document["answer"] == "stop_recorded"
    assert document["replayed"] is False
    assert relay.calls == [("installation", "hold the line", "stop-1")]


def test_a_hub_grant_refusal_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Denied:
        def __init__(self, **_kwargs: object) -> None:
            pass

        async def relay_operation_stop(
            self, scope: str, reason: str, idem_key: str
        ) -> RelayOutcome:
            del scope, reason, idem_key
            return RelayOutcome(DENIED, "access denied: operation-stop on stop-scope:installation")

    monkeypatch.setattr(operator_writes_module, "OperatorRelay", _Denied)
    server = _server()
    try:
        status, body = _post(server.url("/operation/stop"), _FIELDS)
    finally:
        server.close()
    assert status == 403
    assert json.loads(body)["ok"] is False


def _rows(store: EventStore, kind: str) -> list[dict[str, Any]]:
    return [dict(row.payload) for row in store.read_since(0) if row.kind == kind]


async def _posted(url: str, body: dict[str, Any]) -> tuple[int, str]:
    """POST from a side thread so the hub's loop can answer the relay."""
    box: dict[str, tuple[int, str]] = {}

    def run() -> None:
        box["result"] = _post(url, body)

    thread = threading.Thread(target=run)
    thread.start()
    while thread.is_alive():
        await asyncio.sleep(0.02)
    thread.join()
    return box["result"]


async def test_a_dashboard_stop_is_journaled_as_a_socket_stop(tmp_path: Path) -> None:
    """The endpoint's row has the socket row's fields, and a repeat adds none."""
    store = EventStore(tmp_path / "hub.db")
    try:
        async with running_hub(SynapseHub(journal=store)) as (_hub, uri):
            server = _server(uri=uri, operator_name="H/operator", relay_timeout=HANG_GUARD_SECONDS)
            try:
                url = server.url("/operation/stop")
                first_status, first_body = await _posted(url, _FIELDS)
                second_status, second_body = await _posted(url, _FIELDS)
                handle = await connect_agent("H/socket", uri)
                try:
                    socket = await scene.answer(
                        handle,
                        lambda: handle.agent.send_message(
                            MessageType.OPERATION_STOP,
                            target="System",
                            scope="project:P",
                            reason="from the socket",
                            idem_key="socket-1",
                        ),
                        lambda frame: (
                            frame.get("type") == MessageType.OPERATION_STOP_RESULT
                            and frame.get("request_key") == "socket-1"
                        ),
                    )
                finally:
                    await close_agents(handle)
            finally:
                server.close()
        stopped = _rows(store, EventKind.OPERATION_STOPPED)
    finally:
        store.close()
    first, second = json.loads(first_body), json.loads(second_body)
    assert first_status == 200
    assert first["answer"] == "stop_recorded"
    assert first["replayed"] is False
    assert second_status == 200
    assert second["answer"] == "stop_recorded"
    assert second["replayed"] is True
    assert socket["answer"] == "stop_recorded"
    by_key = {row["request_key"]: row for row in stopped}
    assert set(by_key) == {"stop-1", "socket-1"}
    assert set(by_key["stop-1"]) == set(by_key["socket-1"])
    assert by_key["stop-1"]["scope"] == "installation"
    assert by_key["socket-1"]["scope"] == "project:P"
    assert by_key["stop-1"]["stopper"] == "H/operator"


async def test_an_enforcing_hub_refuses_a_dashboard_stop_without_the_grant(
    tmp_path: Path,
) -> None:
    """The hub gate refuses the relayed frame and journals nothing."""
    store = EventStore(tmp_path / "hub.db")
    policy = AclPolicy(
        [AclRule(OPERATION_STOP, "stop-scope", "installation", "OTHER", "not this principal")]
    )
    try:
        async with running_hub(SynapseHub(journal=store, acl_policy=policy, require_acl=True)) as (
            _hub,
            uri,
        ):
            server = _server(uri=uri, operator_name="H/operator", relay_timeout=HANG_GUARD_SECONDS)
            try:
                status, body = await _posted(server.url("/operation/stop"), _FIELDS)
            finally:
                server.close()
        rows = _rows(store, EventKind.OPERATION_STOPPED)
    finally:
        store.close()
    assert status == 403
    assert "no rule grants this access" in body
    assert rows == []
