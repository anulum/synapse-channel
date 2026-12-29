# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — dashboard CLI tests

"""Tests for the dashboard CLI parser and dispatcher."""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from cli_e2e_helpers import _await_listening, free_port
from dashboard_helpers import _feeds_server, _http_get
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel import cli
from synapse_channel.dashboard import DashboardServer
from synapse_channel.dashboard_bind import validate_dashboard_bind


def _dashboard_server(*, token: str | None, generated: bool) -> DashboardServer:
    """Use a running loopback server and the requested CLI announcement policy."""
    handle = _feeds_server(dashboard_token=token)
    return replace(handle, dashboard_token=token, dashboard_token_generated=generated)


class _DashboardArgs(argparse.Namespace):
    """Namespace populated by the dashboard parser, including its registered command."""

    func: Callable[[argparse.Namespace], int]


def _dashboard_args(**overrides: object) -> _DashboardArgs:
    """Parse the dashboard command and apply the options required by the test."""
    args = cli.build_parser().parse_args(["dashboard"], namespace=_DashboardArgs())
    for key, value in overrides.items():
        setattr(args, key, value)
    return args


def _run_dispatcher(
    monkeypatch: pytest.MonkeyPatch,
    server: DashboardServer,
) -> int:
    from synapse_channel import cli_dashboard

    monkeypatch.setattr(cli_dashboard, "start_dashboard_server", lambda **_: server)

    def interrupt(_: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("synapse_channel.cli_dashboard.time.sleep", interrupt)
    args = _dashboard_args()
    handler = args.func
    return int(handler(args))


def test_dashboard_parser_wires_command() -> None:
    args = cli.build_parser().parse_args(
        [
            "dashboard",
            "--host",
            "127.0.0.1",
            "--port",
            "0",
            "--refresh-seconds",
            "7",
            "--dashboard-token",
            "viewer",
        ]
    )

    assert args.command == "dashboard"
    assert args.host == "127.0.0.1"
    assert args.port == 0
    assert args.refresh_seconds == 7
    assert args.dashboard_token == "viewer"


def test_dashboard_parser_collects_repeated_allow_hosts() -> None:
    """``--dashboard-allow-host`` accumulates each approved authority."""
    args = cli.build_parser().parse_args(
        [
            "dashboard",
            "--dashboard-allow-host",
            "dash.internal",
            "--dashboard-allow-host",
            "proxy.example:443",
        ]
    )

    assert args.dashboard_allow_host == ["dash.internal", "proxy.example:443"]


def test_dashboard_parser_defaults_allow_hosts_to_empty() -> None:
    """Without the flag the boundary admits only loopback and the bind host."""
    args = cli.build_parser().parse_args(["dashboard"])

    assert args.dashboard_allow_host == []


def test_dashboard_dispatcher_forwards_allow_hosts(monkeypatch: pytest.MonkeyPatch) -> None:
    """The dispatcher forwards approved hosts to the dashboard server."""
    from synapse_channel import cli_dashboard

    captured: dict[str, object] = {}

    def _capture(**kwargs: object) -> DashboardServer:
        captured.update(kwargs)
        return _dashboard_server(token=None, generated=False)

    monkeypatch.setattr(cli_dashboard, "start_dashboard_server", _capture)
    monkeypatch.setattr(
        "synapse_channel.cli_dashboard.time.sleep",
        lambda _: (_ for _ in ()).throw(KeyboardInterrupt()),
    )
    args = _dashboard_args(dashboard_allow_host=["dash.internal"])
    handler = args.func

    assert int(handler(args)) == 0
    assert captured["allow_hosts"] == ("dash.internal",)


def test_dashboard_parser_wires_principal_access_policy() -> None:
    args = cli.build_parser().parse_args(
        [
            "dashboard",
            "--dashboard-access-file",
            "./dashboard-access.json",
            "--operator",
        ]
    )

    assert args.dashboard_access_file == Path("./dashboard-access.json")
    assert args.dashboard_token is None
    assert args.operator is True
    assert args.operator_name is None


def test_dashboard_refuses_non_loopback_without_override() -> None:
    with pytest.raises(ValueError, match="loopback"):
        validate_dashboard_bind("0.0.0.0", allow_non_loopback=False)
    with pytest.raises(ValueError, match="loopback"):
        validate_dashboard_bind("dashboard.example.invalid", allow_non_loopback=False)

    validate_dashboard_bind("0.0.0.0", allow_non_loopback=True)


def test_dashboard_non_loopback_gets_generated_dashboard_token() -> None:
    from synapse_channel.dashboard import start_dashboard_server

    server = start_dashboard_server(
        host="0.0.0.0",
        port=0,
        uri="ws://127.0.0.1:1",
        name="SYNAPSE-CHANNEL/dashboard",
        token=None,
        ready_timeout=0.01,
        response_timeout=0.01,
        refresh_seconds=5,
        allow_non_loopback=True,
    )
    try:
        assert server.dashboard_token is not None
        assert len(server.dashboard_token) >= 32
        status, content_type, body = _http_get(server.url("/missing"))
    finally:
        server.close()

    assert status == 401
    assert content_type == "text/plain"
    assert body == "dashboard authorization required\n"


def test_dashboard_rejects_empty_dashboard_token() -> None:
    from synapse_channel.dashboard import start_dashboard_server

    with pytest.raises(ValueError, match="must not be empty"):
        start_dashboard_server(
            host="127.0.0.1",
            port=0,
            uri="ws://127.0.0.1:1",
            name="SYNAPSE-CHANNEL/dashboard",
            token=None,
            ready_timeout=0.01,
            response_timeout=0.01,
            refresh_seconds=5,
            allow_non_loopback=False,
            dashboard_token="",
        )


def test_dashboard_url_brackets_an_ipv6_host() -> None:
    """An IPv6 bind renders a bracketed URL that a browser accepts."""
    # URL rendering needs the address alone, even on hosts without IPv6.
    for host, path, expected in (
        ("::1", "/snapshot.json", "http://[::1]:8765/snapshot.json"),
        ("127.0.0.1", "/", "http://127.0.0.1:8765/"),
    ):
        with ThreadingHTTPServer(
            (host, 8765), BaseHTTPRequestHandler, bind_and_activate=False
        ) as http:
            assert DashboardServer(server=http, thread=threading.Thread()).url(path) == expected


def test_cmd_dashboard_serves_until_interrupted_and_closes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The dispatcher prints the URLs, blocks, and closes the server on Ctrl-C."""
    server = _dashboard_server(token=None, generated=False)
    assert _run_dispatcher(monkeypatch, server) == 0
    out = capsys.readouterr().out
    # The package carries the cockpit build: it is the front door, announced first.
    assert out.splitlines()[0] == f"front door (cockpit): http://127.0.0.1:{server.port}/"
    assert "studio (command centre)" not in out
    assert f"studio command: http://127.0.0.1:{server.port}/studio/command" in out
    assert f"classic hub HTML: http://127.0.0.1:{server.port}/classic" in out
    assert f"snapshot JSON: http://127.0.0.1:{server.port}/snapshot.json" in out
    assert "dashboard auth" not in out  # no token configured, nothing to announce
    assert not server.thread.is_alive()
    assert server.server.fileno() == -1


def _served_at(port: int) -> tuple[str, ...]:
    """Return the command that serves a dashboard at ``port`` for a hub that nobody runs."""
    return ("dashboard", "--port", str(port), "--uri", "ws://127.0.0.1:1")


_INTERRUPT_BESIDE_THE_WAIT = """
import signal
import sys
import threading

from synapse_channel.cli import main


def interrupt_this_thread():
    sys.stdin.readline()
    signal.pthread_kill(threading.get_ident(), signal.SIGINT)


threading.Thread(target=interrupt_this_thread, daemon=True).start()
raise SystemExit(main())
"""


def test_dashboard_ends_on_an_interrupt_that_does_not_wake_its_wait() -> None:
    """The command notices an interrupt whose signal did not end the sleep it was in.

    A signal that arrives just before the sleep begins leaves it running. The same happens
    each time when another thread of the process takes the signal, so the program sends it
    to such a thread itself.
    """
    port = free_port()
    with subprocess.Popen(
        [sys.executable, "-u", "-c", _INTERRUPT_BESIDE_THE_WAIT, *_served_at(port)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    ) as dashboard:
        try:
            assert dashboard.stdout is not None
            announced = [dashboard.stdout.readline()]
            while announced[-1] and not announced[-1].startswith("capabilities JSON: "):
                announced.append(dashboard.stdout.readline())
            assert _http_get(f"http://127.0.0.1:{port}/")[0] == 200, announced
            rest, _ = dashboard.communicate("now\n", timeout=HANG_GUARD_SECONDS)
        finally:
            dashboard.kill()
    assert dashboard.returncode == 0, "".join(announced) + rest


def test_dashboard_ends_on_an_interrupt_while_it_still_prints_its_addresses(
    tmp_path: Path,
) -> None:
    """An interrupt before the last address is printed ends the command with status 0 too.

    The pipe that takes the output is full from the start, so the command serves but cannot
    finish its announcement. The test reads the pipe once the interrupt is sent. One that
    came just before the write began is noticed only when the write is over, and a write to
    a full pipe that nobody reads never ends.
    """
    port = free_port()
    unread, full = os.pipe()
    try:
        os.set_blocking(full, False)
        filled = 0
        with pytest.raises(BlockingIOError):
            while True:
                filled += os.write(full, b".")
        os.set_blocking(full, True)
        with (tmp_path / "errors").open("w+", encoding="utf-8") as errors:
            with subprocess.Popen(
                [sys.executable, "-u", "-m", "synapse_channel.cli", *_served_at(port)],
                stdout=full,
                stderr=errors,
            ) as dashboard:
                try:
                    _await_listening(port)
                    dashboard.send_signal(signal.SIGINT)
                    while filled:
                        filled -= len(os.read(unread, filled))
                    dashboard.wait(timeout=HANG_GUARD_SECONDS)
                finally:
                    dashboard.kill()
            errors.seek(0)
            assert (dashboard.returncode, errors.read()) == (0, "")
    finally:
        os.close(unread)
        os.close(full)


def test_cmd_dashboard_keeps_a_generated_token_in_a_file_and_never_prints_it(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """The person needs the generated bearer: the start keeps it owner-only and prints the path."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    server = _dashboard_server(token="generated-secret-bearer", generated=True)
    assert _run_dispatcher(monkeypatch, server) == 0
    out = capsys.readouterr().out
    bearer = tmp_path / "synapse" / "dashboard" / "bearer.token"
    assert "generated-secret-bearer" not in out
    assert f"dashboard bearer: {bearer} (written for this start; a restart writes a new one)" in out
    assert "dashboard auth: Authorization: Bearer <the token in that file>" in out
    assert bearer.read_text(encoding="utf-8") == "generated-secret-bearer\n"
    assert not server.thread.is_alive()
    assert server.server.fileno() == -1


def test_cmd_dashboard_refuses_to_start_when_the_bearer_cannot_be_kept(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    directory = tmp_path / "synapse" / "dashboard"
    directory.mkdir(parents=True, mode=0o755)
    directory.chmod(0o755)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    server = _dashboard_server(token="generated-secret-bearer", generated=True)

    assert _run_dispatcher(monkeypatch, server) == 2
    out = capsys.readouterr().out
    assert out.startswith("refused: the generated dashboard bearer cannot be kept: ")
    assert "accessible by other users" in out
    assert "generated-secret-bearer" not in out
    assert "front door" not in out  # nothing is announced for a server that closes
    assert not server.thread.is_alive()
    assert server.server.fileno() == -1
    assert list(directory.iterdir()) == []


def test_cmd_dashboard_names_the_access_policy_it_read(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from synapse_channel import cli_dashboard

    policy = tmp_path / "dashboard-access.json"

    def interrupt(_: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(
        cli_dashboard,
        "start_dashboard_server",
        lambda **_: _dashboard_server(token=None, generated=False),
    )
    monkeypatch.setattr("synapse_channel.cli_dashboard.time.sleep", interrupt)
    args = _dashboard_args(dashboard_access_file=policy)
    assert int(args.func(args)) == 0
    assert f"dashboard access policy: {policy}" in capsys.readouterr().out


def test_cmd_dashboard_never_echoes_a_supplied_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An operator-supplied token is announced but not echoed back to the terminal."""
    server = _dashboard_server(token="operator-secret", generated=False)
    assert _run_dispatcher(monkeypatch, server) == 0
    out = capsys.readouterr().out
    assert "operator-secret" not in out
    assert "Authorization: Bearer" in out


def test_cmd_dashboard_rejects_an_invalid_bind(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A bind the server refuses (ValueError) exits 2 with the reason printed."""
    from synapse_channel import cli_dashboard

    def refuse(**_: object) -> object:
        msg = "refusing non-loopback bind"
        raise ValueError(msg)

    monkeypatch.setattr(cli_dashboard, "start_dashboard_server", refuse)
    args = _dashboard_args()
    handler = args.func
    assert int(handler(args)) == 2
    assert "refusing non-loopback bind" in capsys.readouterr().out


def test_dashboard_parser_wires_the_reliability_store_flag(
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = cli.build_parser(command="dashboard")

    default = parser.parse_args(["dashboard"])
    assert default.reliability_db is None

    named = parser.parse_args(["dashboard", "--reliability-db", "./hub.db"])
    assert named.reliability_db == Path("./hub.db")
    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args(["dashboard", "--help"])
    assert exc_info.value.code == 0
    help_text = capsys.readouterr().out
    assert "14 read-only feeds" in help_text
    assert "/postmortem.json?task=ID" in help_text


def test_cmd_dashboard_announces_the_reliability_url(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """With --reliability-db the dispatcher names the reliability endpoint."""
    from synapse_channel import cli_dashboard

    server = _dashboard_server(token=None, generated=False)
    monkeypatch.setattr(cli_dashboard, "start_dashboard_server", lambda **_: server)

    def interrupt(_: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("synapse_channel.cli_dashboard.time.sleep", interrupt)
    args = _dashboard_args(reliability_db=Path("./hub.db"))
    handler = args.func

    assert int(handler(args)) == 0
    out = capsys.readouterr().out
    assert f"reliability JSON: http://127.0.0.1:{server.port}/reliability.json" in out


def test_dashboard_parser_wires_the_feed_flags() -> None:
    parser = cli.build_parser(command="dashboard")

    default = parser.parse_args(["dashboard"])
    assert default.reliability_db is None
    assert default.federation_store is None
    assert default.cockpit_dist is None

    named = parser.parse_args(
        [
            "dashboard",
            "--feeds-db",
            "./hub.db",
            "--federation-store",
            "./federation.json",
            "--cockpit-dist",
            "./dist",
        ]
    )
    assert named.reliability_db == Path("./hub.db")
    assert named.federation_store == Path("./federation.json")
    assert named.cockpit_dist == Path("./dist")

    alias = parser.parse_args(["dashboard", "--reliability-db", "./hub.db"])
    assert alias.reliability_db == Path("./hub.db")


def test_dashboard_parser_wires_observed_peer_flags() -> None:
    parser = cli.build_parser(command="dashboard")

    args = parser.parse_args(
        [
            "dashboard",
            "--observed-peer",
            "east=ws://127.0.0.1:8877",
            "--observed-token",
            "secret",
            "--observed-timeout",
            "3.5",
        ]
    )

    assert args.observed_peers[0].hub_id == "east"
    assert args.observed_peers[0].uri == "ws://127.0.0.1:8877"
    assert args.observed_token == "secret"
    assert args.observed_timeout == 3.5


def test_cmd_dashboard_announces_every_configured_feed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from synapse_channel import cli_dashboard

    server = _dashboard_server(token=None, generated=False)
    monkeypatch.setattr(cli_dashboard, "start_dashboard_server", lambda **_: server)

    def interrupt(_: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("synapse_channel.cli_dashboard.time.sleep", interrupt)
    args = _dashboard_args(
        reliability_db=Path("./hub.db"),
        federation_store=Path("./federation.json"),
        cockpit_dist=Path("./dist"),
    )
    handler = args.func

    assert int(handler(args)) == 0
    out = capsys.readouterr().out
    assert f"events tail JSON: http://127.0.0.1:{server.port}/events.json" in out
    assert f"causality JSON: http://127.0.0.1:{server.port}/causality.json" in out
    assert f"federation JSON: http://127.0.0.1:{server.port}/federation.json" in out
    assert f"front door (cockpit): http://127.0.0.1:{server.port}/" in out


def test_cmd_dashboard_announces_operator_write_routes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # With --operator the dispatcher must print the write routes, so an
    # operator sees exactly which mutating endpoints the armed dashboard exposes.
    from synapse_channel import cli_dashboard

    server = _dashboard_server(token=None, generated=False)
    monkeypatch.setattr(cli_dashboard, "start_dashboard_server", lambda **_: server)

    def interrupt(_: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("synapse_channel.cli_dashboard.time.sleep", interrupt)
    args = _dashboard_args(operator=True)
    handler = args.func

    assert int(handler(args)) == 0
    out = capsys.readouterr().out
    assert f"operator write: POST http://127.0.0.1:{server.port}/message" in out
    assert f"operator task: POST http://127.0.0.1:{server.port}/task" in out
    assert f"operator task update: POST http://127.0.0.1:{server.port}/task/update" in out
    assert f"operator approval decision: POST http://127.0.0.1:{server.port}/approval/decide" in out
    assert f"operator stop: POST http://127.0.0.1:{server.port}/operation/stop" in out


def test_dashboard_parser_wires_operator_flags() -> None:
    parser = cli.build_parser()
    args = parser.parse_args(["dashboard", "--operator", "--operator-name", "operator:CEO"])

    assert args.operator is True
    assert args.operator_name == "operator:CEO"
    default = parser.parse_args(["dashboard"])
    assert default.operator is False
    assert default.operator_name is None


def test_cmd_dashboard_refuses_a_stray_observed_pin(capsys: pytest.CaptureFixture[str]) -> None:
    """A pin without a matching --observed-peer exits 2 instead of starting the server."""
    args = cli.build_parser().parse_args(
        ["dashboard", "--observed-pin", "ghost=sha256:" + "a" * 64]
    )
    from synapse_channel import cli_dashboard

    assert cli_dashboard._cmd_dashboard(args) == 2
    assert "does not fetch" in capsys.readouterr().out + capsys.readouterr().err


def test_cmd_dashboard_serves_the_packaged_cockpit_unless_another_build_is_named(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    from synapse_channel import cli_dashboard
    from synapse_channel.dashboard_feed_serving import PACKAGED_COCKPIT

    started: list[object] = []
    ports: list[int] = []

    def start(**kwargs: object) -> DashboardServer:
        started.append(kwargs["cockpit_dist"])
        server = _dashboard_server(token=None, generated=False)
        ports.append(server.port)
        return server

    def interrupt(_: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_dashboard, "start_dashboard_server", start)
    monkeypatch.setattr("synapse_channel.cli_dashboard.time.sleep", interrupt)
    for cockpit_dist in (None, tmp_path):
        named = _dashboard_args(cockpit_dist=cockpit_dist)
        assert int(named.func(named)) == 0
    # A package without a build: the Studio command centre stays at the root.
    monkeypatch.setattr(cli_dashboard, "packaged_cockpit_dist", lambda: None)
    bare = _dashboard_args()
    assert int(bare.func(bare)) == 0

    assert started == [PACKAGED_COCKPIT, tmp_path, None]
    last = capsys.readouterr().out.split("studio command:")[-2].splitlines()[-1]
    assert last == f"studio (command centre): http://127.0.0.1:{ports[-1]}/"


def test_cmd_dashboard_refuses_an_unusable_groups_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A groups file of another shape exits 2 with the reason, before any server starts."""
    from synapse_channel import cli_dashboard

    def served(_: float) -> None:
        # A start that does not refuse reaches the serving loop: fail at once, never serve.
        raise AssertionError("the dashboard started on an unusable groups file")

    monkeypatch.setattr("synapse_channel.cli_dashboard.time.sleep", served)
    groups = tmp_path / "groups.json"
    groups.write_text('{"version": 1, "groups": {"a/b": ["x"]}}')
    groups.chmod(0o600)
    args = cli.build_parser().parse_args(
        ["dashboard", "--port", "0", "--scope-groups", str(groups)]
    )

    assert args.scope_groups_file == groups
    assert cli_dashboard._cmd_dashboard(args) == 2
    assert "--scope-groups: a group name must be" in capsys.readouterr().out


def test_cmd_dashboard_announces_attention_and_no_missing_groups_when_both_are_given(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A start with the attention store and a groups file names neither as missing."""
    server = _dashboard_server(token=None, generated=False)
    from synapse_channel import cli_dashboard

    monkeypatch.setattr(cli_dashboard, "start_dashboard_server", lambda **_: server)

    def interrupt(_: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr("synapse_channel.cli_dashboard.time.sleep", interrupt)
    args = _dashboard_args(
        attention_store=Path("./attention.json"), scope_groups_file=Path("./groups.json")
    )

    assert int(args.func(args)) == 0
    out = capsys.readouterr().out
    assert f"attention JSON: http://127.0.0.1:{server.port}/attention.json" in out
    assert "not served without --attention-store" not in out
    assert "group scopes" not in out
    assert "not served without --feeds-db:" in out
    assert not server.thread.is_alive()
    assert server.server.fileno() == -1
