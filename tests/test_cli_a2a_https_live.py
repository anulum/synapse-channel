# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — CLI receipts from a live HTTPS bridge and a connected worker
"""Match independent client receipts to the tasks delivered by a real hub."""

from __future__ import annotations

import asyncio
import json
import threading
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.serialization import Encoding

from hub_e2e_helpers import AgentHandle, connect_agent, running_hub
from multihub_tls_helpers import certificate_authority, issue_identity
from synapse_channel import cli
from synapse_channel.a2a import agent_card_from_manifest
from synapse_channel.a2a_http import make_a2a_http_server
from synapse_channel.a2a_interop_trace import RECEIPT_SCHEMA
from synapse_channel.a2a_server import A2ABridge, SynapseAgentRuntime
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.tls import build_server_ssl_context


@pytest.fixture
async def https_worker(tmp_path: Path) -> AsyncIterator[tuple[AgentHandle, int, Path]]:
    """Bind a private loopback listener and route its tasks to a live worker."""
    key, ca = certificate_authority("Local trace issuer")
    trust = tmp_path / "issuer.pem"
    trust.write_bytes(ca.public_bytes(Encoding.PEM))
    pair = issue_identity(tmp_path, "bridge", ca_key=key, ca_cert=ca, server=True)
    context = build_server_ssl_context(certfile=pair.cert, keyfile=pair.key)
    assert context is not None
    async with running_hub() as (_, uri), AsyncExitStack() as clients:
        worker = await connect_agent("WORKER", uri)
        clients.push_async_callback(worker.close)
        agent = SynapseAgent("A2A-BRIDGE", uri=uri, verbose=False)
        runtime = SynapseAgentRuntime(agent)
        clients.push_async_callback(asyncio.to_thread, runtime.stop)
        assert await asyncio.to_thread(runtime.start)
        bridge = A2ABridge(
            agent=agent,
            agent_card=agent_card_from_manifest([], endpoint_url="https://127.0.0.1"),
            target="WORKER",
            submit=runtime.run,
        )
        server = make_a2a_http_server(bridge=bridge, host="127.0.0.1", port=0, ssl_context=context)
        clients.push_async_callback(asyncio.to_thread, server.server_close)
        authority = f"127.0.0.1:{server.server_port}"
        bridge.allowed_authorities = (authority,)
        bridge.agent_card.update(agent_card_from_manifest([], endpoint_url=f"https://{authority}"))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        clients.push_async_callback(asyncio.to_thread, thread.join, 5.0)
        clients.push_async_callback(asyncio.to_thread, server.shutdown)
        yield worker, server.server_port, trust


async def test_https_trace_matches_the_delivered_task(
    https_worker: tuple[AgentHandle, int, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A rejected issuer publishes nothing, then the trusted trace names the worker's task."""
    worker, port, trust = https_worker
    output = tmp_path / "receipt.json"
    args = [
        "a2a-interop-trace",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--scheme",
        "https",
        "--output",
        str(output),
    ]
    assert await asyncio.to_thread(cli.main, [*args, "--message", "untrusted trace"]) == 1
    rejected = capsys.readouterr()
    assert rejected.out == ""
    assert "a2a-interop-trace:" in rejected.err
    assert not output.exists()

    assert (
        await asyncio.to_thread(
            cli.main, [*args, "--ca-file", str(trust), "--message", "deliver this trace"]
        )
        == 0
    )
    receipt = json.loads(output.read_text(encoding="utf-8"))
    assert receipt["schema"] == RECEIPT_SCHEMA
    assert receipt["endpoint"]["url"] == f"https://127.0.0.1:{port}"
    assert receipt["discovery"]["url_scheme"] == "https"
    assert receipt["discovery"]["http_status"] == 200
    lifecycle = receipt["task_lifecycle"]
    assert lifecycle["send_http_status"] == lifecycle["get_http_status"] == 200
    frame = await worker.recorder.wait_for(
        lambda item: item.get("type") == "chat" and item.get("sender") == "A2A-BRIDGE"
    )
    assert frame["target"] == "WORKER"
    assert frame["payload"] == lifecycle["message_text"] == "deliver this trace"
    assert frame["metadata"]["a2aTaskId"] == lifecycle["task_id"]


async def test_receipt_write_failure_after_live_delivery(
    https_worker: tuple[AgentHandle, int, Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A local output error cannot roll back the already delivered remote task."""
    worker, port, trust = https_worker
    occupied = tmp_path / "occupied"
    occupied.write_text("retain", encoding="utf-8")
    args = [
        "a2a-interop-trace",
        "--endpoint-url",
        f"https://127.0.0.1:{port}",
        "--ca-file",
        str(trust),
    ]
    code = await asyncio.to_thread(
        cli.main, [*args, "--message", "first dispatch", "--output", str(occupied / "trace.json")]
    )
    assert code == 1
    result = capsys.readouterr()
    assert result.out == ""
    assert "A2A receipt write failed" in result.err
    assert occupied.read_text(encoding="utf-8") == "retain"
    first = await worker.recorder.wait_for(lambda item: item.get("payload") == "first dispatch")

    assert await asyncio.to_thread(cli.main, [*args, "--message", "second dispatch"]) == 0
    receipt = json.loads(capsys.readouterr().out)
    second = await worker.recorder.wait_for(lambda item: item.get("payload") == "second dispatch")
    task_id = receipt["task_lifecycle"]["task_id"]
    assert second["metadata"]["a2aTaskId"] == task_id
    assert first["metadata"]["a2aTaskId"] != task_id


def test_missing_trace_input_leaves_previous_receipt_intact(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An absent required file stops the command before it replaces an earlier result."""
    output = tmp_path / "receipt.json"
    previous = b'{"previous":true}\n'
    output.write_bytes(previous)
    code = cli.main(
        [
            "a2a-interop-trace",
            "--scheme",
            "https",
            "--a2a-token-file",
            str(tmp_path / "missing"),
            "--output",
            str(output),
        ]
    )
    assert code == 2
    result = capsys.readouterr()
    assert result.out == ""
    assert "--a2a-token-file" in result.err
    assert output.read_bytes() == previous
