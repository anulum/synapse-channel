# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — real owner-local allowance HTTP integration
"""Read actual allowance evidence through the authenticated dashboard route."""

from __future__ import annotations

import json
import os
import re
import selectors
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from _allowance_fixtures import create_allowance_account, record_allowance
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core.allowance_ledger import import_allowance
from synapse_channel.dashboard import DashboardServer, start_dashboard_server
from synapse_channel.dashboard_access import (
    DashboardAccessPolicy,
    DashboardCapabilities,
    DashboardCredential,
    DashboardPrincipal,
)
from synapse_channel.dashboard_allowances import allowance_response
from synapse_channel.participants.allowance import AllowanceIdentity, AllowanceWindow, snapshot

_TOKEN = "disposable-allowance-operator-token"

_DEFAULT_LEDGER_HTTP = r"""
import json
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from synapse_channel.core.allowance_ledger import import_allowance
from synapse_channel.core.entitlement_store import append_event, default_entitlement_store
from synapse_channel.dashboard import start_dashboard_server

now = datetime.now(UTC)
store = default_entitlement_store()
append_event(store, {
    "event_id": "account-a-created", "kind": "account",
    "recorded_at": (now - timedelta(minutes=2)).isoformat(),
    "source": "operator", "confidence": "operator", "account_id": "account-a",
    "label": "PRIVATE-OWNER-LABEL", "status": "active",
    "expires_at": (now + timedelta(days=3)).isoformat(),
    "allowance": {"vendor": "anthropic", "label": "PRIVATE-COLLECTOR-LABEL"},
})
import_allowance(store, "account-a", json.dumps({
    "schema": "synapse.allowance-snapshot.v1", "vendor": "anthropic",
    "account": "PRIVATE-COLLECTOR-LABEL", "seat": "ALLOWANCE-TEST/one",
    "host": "local-test", "source_command": "claude status line",
    "observed_at": (now - timedelta(seconds=30)).isoformat(),
    "cli_version": "1.2.3", "status": "known", "reason": None,
    "windows": [{"bucket": "five_hour", "used_percent": 40,
        "reserved_percent": None, "plan": None, "window_minutes": 300,
        "resets_at": (now + timedelta(hours=2)).isoformat(), "window_started": True}],
}).encode(), now=now)
token = "disposable-owner-allowance-test-token"
server = start_dashboard_server(
    host="127.0.0.1", port=0, uri="ws://127.0.0.1:1", name="allowance-test",
    token=None, ready_timeout=0.01, response_timeout=0.01, refresh_seconds=2,
    allow_non_loopback=False, dashboard_token=token, operator=True,
)
try:
    try:
        response = urlopen(Request(server.url("/allowances.json"),
            headers={"Authorization": "Bearer " + token}), timeout=5)
    except HTTPError as error:
        response = error
    with response:
        raw = response.read()
        assert response.status == 200, (response.status, raw.decode())
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["Vary"] == "Authorization"
        assert b"PRIVATE-OWNER-LABEL" not in raw
        assert b"PRIVATE-COLLECTOR-LABEL" not in raw
        report = json.loads(raw)
        account, = report["accounts"]
        bucket, = account["buckets"]
        assert account["account_id"] == "account-a"
        assert bucket["remaining_percent"] == "60"
        assert bucket["state"] == "fresh"
        print(json.dumps({"status": response.status, "account": account["account_id"],
            "remaining_percent": bucket["remaining_percent"]}))
finally:
    server.close()
"""


def test_default_owner_ledger_is_served_through_real_http(tmp_path: Path) -> None:
    """A separate real process owns the default ledger, server and HTTP request."""
    environment = os.environ.copy()
    environment["XDG_STATE_HOME"] = str(tmp_path / "private-state")
    completed = subprocess.run(
        [sys.executable, "-c", _DEFAULT_LEDGER_HTTP],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=HANG_GUARD_SECONDS,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert json.loads(completed.stdout) == {
        "status": 200,
        "account": "account-a",
        "remaining_percent": "60",
    }


def _server(store: Path, *, operator: bool = True, host: str = "127.0.0.1") -> DashboardServer:
    return start_dashboard_server(
        host=host,
        port=0,
        uri="ws://127.0.0.1:1",
        name="allowance-test",
        token=None,
        ready_timeout=0.01,
        response_timeout=0.01,
        refresh_seconds=2,
        allow_non_loopback=host != "127.0.0.1",
        dashboard_token=_TOKEN,
        operator=operator,
        allowances_store=store,
    )


def _request(
    server: DashboardServer, path: str, token: str | None = _TOKEN, *, method: str = "GET"
) -> tuple[int, dict[str, str], bytes]:
    headers = {} if token is None else {"Authorization": "Bearer " + token}
    request = Request(f"http://127.0.0.1:{server.port}" + path, headers=headers, method=method)
    try:
        response = urlopen(request, timeout=HANG_GUARD_SECONDS)
    except HTTPError as error:
        response = error
    with response:
        return int(response.status), dict(response.headers), bytes(response.read())


@pytest.mark.parametrize("token", [None, "disposable-unrecognised-token"])
def test_real_http_requires_a_recognised_credential_before_parsing_the_query(
    tmp_path: Path, token: str | None
) -> None:
    """An invalid request cannot reach private evidence through open read access."""
    store = tmp_path / "absent.sqlite3"
    server = _server(store)
    try:
        status, headers, body = _request(server, "/allowances.json?days=invalid", token)
        assert status == 401 and "Bearer" in headers["WWW-Authenticate"]
        assert headers["Cache-Control"] == "no-store" and headers["Vary"] == "Authorization"
        assert b"accounts" not in body and not store.exists()
    finally:
        server.close()


def test_real_viewer_cannot_read_even_when_the_ledger_is_unavailable(tmp_path: Path) -> None:
    """A viewer's valid read bearer never authorises the owner-only route."""
    store = tmp_path / "not-a-ledger.sqlite3"
    store.write_bytes(b"private unusable evidence")
    store.chmod(0o600)
    server = _server(store, operator=False)
    try:
        status, headers, body = _request(server, "/allowances.json")
        assert status == 403 and headers["Cache-Control"] == "no-store"
        assert b"private unusable evidence" not in body
    finally:
        server.close()


def test_non_loopback_bind_never_serves_private_allowances(tmp_path: Path) -> None:
    """A deliberate LAN dashboard bind does not publish the owner ledger."""
    store = tmp_path / "private" / "ledger.sqlite3"
    now = datetime.now(UTC)
    create_allowance_account(store, "account-a", now - timedelta(days=1))
    record_allowance(store, "account-a", now - timedelta(seconds=30), now)
    server = _server(store, host="0.0.0.0")
    try:
        for token in [_TOKEN, None]:
            status, _, body = _request(server, "/allowances.json", token)
            assert status == 404 and b"account-a" not in body
    finally:
        server.close()


@pytest.mark.parametrize(
    "query",
    ["days=8", "days=7&days=30", "scope=peer", "days=", "days=7.0", "&", "x" * 129],
)
def test_real_http_refuses_duplicate_unknown_or_invalid_history_queries(
    tmp_path: Path, query: str
) -> None:
    """Only declared history windows reach the read-side query."""
    store = tmp_path / "absent.sqlite3"
    server = _server(store)
    try:
        status, _, body = _request(server, "/allowances.json?" + query)
        assert status == 400 and b"accounts" not in body
        assert not store.exists()
    finally:
        server.close()


@pytest.mark.parametrize("days", [7, 30])
def test_real_http_store_override_is_read_only_and_queries_the_selected_window(
    tmp_path: Path, days: int
) -> None:
    """An actual private SQLite ledger supplies the selected account and zero quota."""
    now = datetime.now(UTC)
    store = tmp_path / "private" / "ledger.sqlite3"
    create_allowance_account(store, "account-a", now - timedelta(days=1))
    record_allowance(
        store,
        "account-a",
        now - timedelta(seconds=30),
        now,
        used=100,
        resets_at=now + timedelta(hours=2),
    )
    before = store.read_bytes()
    server = _server(store)
    try:
        status, headers, raw = _request(server, f"/allowances.json?days={days}")
        assert status == 200 and headers["Content-Type"].startswith("application/json")
        report = json.loads(raw)
        assert report["history_days"] == days
        (account,) = report["accounts"]
        (bucket,) = account["buckets"]
        assert bucket["remaining_percent"] == "0" and bucket["state"] == "fresh"
        assert _TOKEN.encode() not in raw and b"PRIVATE-" not in raw
        assert _request(server, "/allowances.json", method="POST")[0] != 200
        assert store.read_bytes() == before
    finally:
        server.close()


def test_real_http_unavailable_evidence_has_no_payload_or_path_disclosure(tmp_path: Path) -> None:
    """A foreign ledger returns a bounded failure instead of its private contents."""
    store = tmp_path / "private-unusable.sqlite3"
    store.write_bytes(b"private foreign database contents")
    store.chmod(0o600)
    server = _server(store)
    try:
        status, headers, raw = _request(server, "/allowances.json")
        assert status == 503 and headers["Cache-Control"] == "no-store"
        assert str(store).encode() not in raw and b"private foreign" not in raw
    finally:
        server.close()


def test_explicit_viewer_operator_and_admin_roles_use_their_declared_access(tmp_path: Path) -> None:
    """The normal operator posture grants private reads only to its owner roles."""
    principals = []
    for role in ["viewer", "operator", "admin"]:
        token = tmp_path / f"{role}.token"
        token.write_text("disposable-allowance-" + role + "-token")
        token.chmod(0o600)
        principal = {"id": role, "role": role, "token_file": token.name}
        if role != "viewer":
            principal["operator_name"] = "operator:allowance-test/" + role
        principals.append(principal)
    access = tmp_path / "access.json"
    access.write_text(json.dumps({"version": 1, "principals": principals}))
    access.chmod(0o600)
    server = start_dashboard_server(
        host="127.0.0.1",
        port=0,
        uri="ws://127.0.0.1:1",
        name="allowance-test",
        token=None,
        ready_timeout=0.01,
        response_timeout=0.01,
        refresh_seconds=2,
        allow_non_loopback=False,
        operator=True,
        dashboard_access_file=access,
        allowances_store=tmp_path / "absent.sqlite3",
    )
    try:
        for role in ["viewer", "operator", "admin"]:
            status, _, raw = _request(
                server, "/allowances.json", "disposable-allowance-" + role + "-token"
            )
            assert status == (403 if role == "viewer" else 200)
            if status == 200:
                assert json.loads(raw)["accounts"] == []
    finally:
        server.close()


def test_operator_without_read_capability_cannot_open_the_ledger(tmp_path: Path) -> None:
    """The public response adapter also honours explicitly withheld read authority."""
    principal = DashboardPrincipal(
        "owner", "operator", DashboardCapabilities(False, False, False, False)
    )
    policy = DashboardAccessPolicy((DashboardCredential(principal, _TOKEN.encode()),), None, False)
    store = tmp_path / "absent.sqlite3"
    decision = allowance_response("", "Bearer " + _TOKEN, policy, store, local=True)
    assert decision.status == 403 and not store.exists()


def test_real_dense_ledger_returns_a_bounded_unavailable_response(tmp_path: Path) -> None:
    """A genuine large observation history never sends a partial or oversized export."""
    now = datetime.now(UTC)
    store = tmp_path / "private" / "ledger.sqlite3"
    create_allowance_account(store, "account-a", now - timedelta(days=2))
    for minute in range(100):
        identity = AllowanceIdentity(
            "PRIVATE-COLLECTOR-account-a",
            "ALLOWANCE-TEST/dense",
            "local-test",
            now - timedelta(minutes=100 - minute),
        )
        payload = snapshot(
            "claude-statusline",
            identity,
            "1.2.3",
            tuple(AllowanceWindow(f"bucket-{index}", minute) for index in range(128)),
        )
        import_allowance(store, "account-a", json.dumps(payload).encode(), now=now)
    server = _server(store)
    try:
        status, headers, raw = _request(server, "/allowances.json?days=30")
        assert status == 503 and raw == b"allowance evidence exceeds limit"
        assert len(raw) < 100 and headers["Cache-Control"] == "no-store"
        assert b"account-a" not in raw and b"PRIVATE-" not in raw
    finally:
        server.close()


def test_actual_cli_passes_the_explicit_owner_ledger_to_http(tmp_path: Path) -> None:
    """The shipped CLI flag selects the actual SQLite store used by the live route."""
    now = datetime.now(UTC)
    store = tmp_path / "private" / "selected.sqlite3"
    create_allowance_account(store, "cli-account", now - timedelta(days=1))
    record_allowance(store, "cli-account", now - timedelta(seconds=10), now, used=25)
    command = [
        sys.executable,
        "-u",
        "-c",
        "from synapse_channel.cli import main; raise SystemExit(main())",
        "dashboard",
        "--port",
        "0",
        "--uri",
        "ws://127.0.0.1:1",
        "--operator",
        "--dashboard-token",
        _TOKEN,
        "--allowances-store",
        str(store),
    ]
    with subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=0
    ) as child:
        assert child.stdout is not None
        transcript = bytearray()
        endpoint = None
        try:
            deadline = time.monotonic() + HANG_GUARD_SECONDS
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout, selectors.EVENT_READ)
                while time.monotonic() < deadline and child.poll() is None:
                    if not selector.select(timeout=0.2):
                        continue
                    transcript.extend(child.stdout.readline())
                    match = re.search(rb"http://127\.0\.0\.1:[0-9]+/", transcript)
                    if match is not None:
                        endpoint = match.group().decode() + "allowances.json?days=7"
                        break
            assert endpoint is not None, bytes(transcript).decode(errors="replace")
            request = Request(endpoint, headers={"Authorization": "Bearer " + _TOKEN})
            with urlopen(request, timeout=HANG_GUARD_SECONDS) as response:
                assert response.status == 200
                (account,) = json.load(response)["accounts"]
            assert account["account_id"] == "cli-account"
            assert account["buckets"][0]["remaining_percent"] == "75"
        finally:
            if child.poll() is None:
                child.send_signal(signal.SIGINT)
            try:
                child.wait(timeout=HANG_GUARD_SECONDS)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=HANG_GUARD_SECONDS)
        assert child.returncode == 0
