# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — module-owned A2A interoperability CLI tests
"""Exercise the A2A interoperability CLI through its production parser and HTTP edge."""

from __future__ import annotations

import argparse
import json
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from a2a_server_helpers import _default_bridge, free_port
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel import cli, cli_a2a_interop
from synapse_channel.a2a_http import make_a2a_http_server
from synapse_channel.a2a_interop_trace import RECEIPT_SCHEMA
from synapse_channel.a2a_outbound_response import A2AReceiptWriteError
from synapse_channel.a2a_server import A2ABridge


@pytest.fixture
def live_bridge() -> Iterator[tuple[A2ABridge, int]]:
    """Run the production A2A HTTP handler on a disposable loopback port."""
    bridge = _default_bridge()
    server = make_a2a_http_server(bridge=bridge, host="127.0.0.1", port=free_port())
    bridge.allowed_authorities = (f"127.0.0.1:{server.server_port}",)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield bridge, server.server_port
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=HANG_GUARD_SECONDS)


def test_add_parsers_registers_defaults_and_operator_overrides() -> None:
    """The module-owned parser exposes every interoperability control with stable defaults."""
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    cli_a2a_interop.add_parsers(subparsers)

    defaults = parser.parse_args(["a2a-interop-trace"])
    assert defaults.func is cli_a2a_interop._cmd_a2a_interop_trace
    assert defaults.endpoint_url is None
    assert defaults.host == "127.0.0.1"
    assert defaults.port == 8877
    assert defaults.a2a_token is None
    assert defaults.a2a_token_file is None
    assert defaults.a2a_allow_insecure_http is False
    assert defaults.message == "synapse interop probe"
    assert defaults.timeout == 5.0
    assert defaults.output is None

    configured = parser.parse_args(
        [
            "a2a-interop-trace",
            "--endpoint-url",
            "http://127.0.0.1:9000/a2a",
            "--host",
            "ignored.example",
            "--port",
            "9001",
            "--a2a-token",
            "fixture-token",
            "--a2a-token-file",
            "/run/secrets/a2a",
            "--a2a-allow-insecure-http",
            "--message",
            "contract probe",
            "--timeout",
            "1.5",
            "--output",
            "receipt.json",
        ]
    )
    assert configured.endpoint_url == "http://127.0.0.1:9000/a2a"
    assert configured.host == "ignored.example"
    assert configured.port == 9001
    assert configured.a2a_token == "fixture-token"
    assert configured.a2a_token_file == "/run/secrets/a2a"
    assert configured.a2a_allow_insecure_http is True
    assert configured.message == "contract probe"
    assert configured.timeout == 1.5
    assert configured.output == "receipt.json"


def test_cli_endpoint_url_prints_live_interop_receipt(
    live_bridge: tuple[A2ABridge, int], capsys: pytest.CaptureFixture[str]
) -> None:
    """The full CLI discovers, sends, and reads a task through a live bridge URL."""
    bridge, port = live_bridge

    code = cli.main(
        [
            "a2a-interop-trace",
            "--endpoint-url",
            f"http://127.0.0.1:{port}",
            "--message",
            "module-owned endpoint probe",
        ]
    )

    assert code == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["schema"] == RECEIPT_SCHEMA
    assert receipt["discovery"]["http_status"] == 200
    assert receipt["task_lifecycle"]["send_http_status"] == 200
    assert receipt["task_lifecycle"]["get_http_status"] == 200
    assert any("module-owned endpoint probe" in text for _target, text in bridge.agent.messages)


def test_cli_host_port_writes_live_receipt(
    live_bridge: tuple[A2ABridge, int],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The host/port path writes the same real receipt contract to an operator file."""
    _bridge, port = live_bridge
    output = tmp_path / "interop-receipt.json"

    code = cli.main(
        [
            "a2a-interop-trace",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--output",
            str(output),
        ]
    )

    assert code == 0
    assert capsys.readouterr().out.strip() == f"wrote interop receipt: {output}"
    receipt = json.loads(output.read_text(encoding="utf-8"))
    assert receipt["schema"] == RECEIPT_SCHEMA
    assert receipt["task_lifecycle"]["task_id"]


def test_cli_reports_bounded_receipt_write_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        cli_a2a_interop,
        "run_local_interop_trace",
        lambda **_kwargs: {"task_lifecycle": {"task_id": "peer-secret-task"}},
    )
    monkeypatch.setattr(
        cli_a2a_interop,
        "write_interop_receipt",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            A2AReceiptWriteError("A2A receipt write failed")
        ),
    )

    code = cli.main(
        [
            "a2a-interop-trace",
            "--output",
            str(tmp_path / "receipt.json"),
        ]
    )
    assert code == 1
    error = capsys.readouterr().err
    assert error == "a2a-interop-trace: A2A receipt write failed\n"
    assert "peer-secret-task" not in error


def test_cli_rejects_non_finite_stdout_receipt(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        cli_a2a_interop,
        "run_local_interop_trace",
        lambda **_kwargs: {
            "task_lifecycle": {"task_id": "peer-secret-task"},
            "value": -float("inf"),
        },
    )

    code = cli.main(["a2a-interop-trace"])

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert captured.err == "a2a-interop-trace: A2A receipt serialization failed\n"
    assert "peer-secret-task" not in captured.err


def test_cli_contains_pre_temp_receipt_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        cli_a2a_interop,
        "run_local_interop_trace",
        lambda **_kwargs: {"task_lifecycle": {"task_id": "peer-secret-task"}},
    )
    occupied = tmp_path / "occupied"
    occupied.write_text("unchanged", encoding="utf-8")

    code = cli.main(["a2a-interop-trace", "--output", str(occupied / "receipt.json")])

    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    assert captured.err == "a2a-interop-trace: A2A receipt write failed\n"
    assert "peer-secret-task" not in captured.err
    assert occupied.read_text(encoding="utf-8") == "unchanged"


@pytest.mark.parametrize(
    ("arguments", "diagnostic"),
    [
        (
            ["--endpoint-url", "ftp://peer.example/a2a"],
            "supports http:// and https:// endpoints only",
        ),
        # Windows often surfaces a closed loopback port as a short-timeout rather
        # than the POSIX "connection refused" wording; accept either form.
        (
            ["--host", "127.0.0.1", "--port", "1", "--timeout", "0.1"],
            "connection refused|timed out",
        ),
    ],
)
def test_cli_reports_invalid_or_unreachable_bridge(
    arguments: list[str], diagnostic: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Invalid configuration and a refused live connection fail through the CLI boundary."""
    import re

    assert cli.main(["a2a-interop-trace", *arguments]) == 1
    error = capsys.readouterr().err
    assert error.startswith("a2a-interop-trace:")
    assert re.search(diagnostic, error.lower()) is not None
