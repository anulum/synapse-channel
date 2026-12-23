# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — durable guardrail records and real workflow gating
"""Verify the CLI, hub, local MCP tool and workflow against one private event store."""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import connect_agent, running_hub
from mcp_server_helpers import start_bridge
from synapse_channel.core.acl import EVIDENCE, OPERATION_EVIDENCE, AclPolicy, AclRule
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.secure_path import apply_owner_only_file
from synapse_channel.dashboard_store_feeds import build_events_tail
from synapse_channel.guardrail_record_client import send_guardrail_record, verdict_record
from synapse_channel.guardrail_text import digest
from synapse_channel.guardrails import evaluate, read_policy
from synapse_channel.mcp.http_views import ProjectMcpViews
from synapse_channel.mcp.server import build_mcp_server

_TASK = "publish/send"
_RECORDER = "LAB/recorder"
_MARKER = "private-example-phrase"
_POLICY: dict[str, Any] = {
    "schema": "synapse.guardrail-policy.v1",
    "name": "local",
    "checks": [{"id": "terms", "kind": "keywords", "terms": [_MARKER], "action": "fail"}],
}


def _policy_file(tmp_path: Path) -> Path:
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(_POLICY), encoding="utf-8")
    apply_owner_only_file(path)
    return path


def _hub(store: EventStore | None, *, allowed: bool = True) -> SynapseHub:
    rules = [
        AclRule(OPERATION_EVIDENCE, "claim", _TASK, "LAB", "record task evidence"),
        AclRule(EVIDENCE, "evidence", "guardrail", "LAB", "record an unbound verdict"),
    ]
    return SynapseHub(
        hub_id="guardrails-test", journal=store, acl_policy=AclPolicy(rules if allowed else [])
    )


async def _cli(*args: str, text: str = "", identity: str = _RECORDER) -> tuple[int, bytes, bytes]:
    command = os.environ.get("SYNAPSE_GUARDRAIL_CLI")
    invocation = (
        [command]
        if command
        else [
            sys.executable,
            "-c",
            "from synapse_channel.cli import main; raise SystemExit(main())",
        ]
    )
    process = await asyncio.create_subprocess_exec(
        *invocation,
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**os.environ, "SYN_IDENTITY": identity},
    )
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        stdout, stderr = await process.communicate(text.encode())
    assert process.returncode is not None
    return process.returncode, stdout, stderr


async def _record(
    uri: str, config: Path, text: str, *, task: str | None = _TASK
) -> tuple[int, bytes, bytes]:
    selection = ["--task", task] if task is not None else []
    return await _cli(
        "guardrail",
        "check",
        "--json",
        "--record",
        "--uri",
        uri,
        "--policy",
        str(config),
        *selection,
        text=text,
    )


@pytest.mark.parametrize(("text", "code"), [("clean text", 0), (_MARKER, 2)])
async def test_cli_records_only_the_safe_verdict(tmp_path: Path, text: str, code: int) -> None:
    """Record a real CLI result while keeping text and labels out of SQLite."""
    config = _policy_file(tmp_path)
    with EventStore(tmp_path / "hub.sqlite3") as store:
        async with running_hub(_hub(store)) as (_, uri):
            observed, stdout, stderr = await _record(uri, config, text)
        assert observed == code and not stderr
        payload = json.loads(stdout)
        rows = list(store.iter_events(kinds=(EventKind.GUARDRAIL_VERDICT,)))
        assert len(rows) == 1
        event = rows[0].payload
        assert event["task_id"] == _TASK and event["sender"] == _RECORDER
        kept = event["verdict"]
        assert kept["input_digest"] == payload["input_digest"] == digest(text.encode())
        assert kept["policy_digest"] == payload["policy_digest"]
        assert kept["outcome"] == payload["outcome"]
        assert all("id" not in check and "error" not in check for check in kept["checks"])
        assert _MARKER not in json.dumps(store.read_all())
    assert _MARKER.encode() not in (tmp_path / "hub.sqlite3").read_bytes()
    feed = build_events_tail(tmp_path / "hub.sqlite3")
    events = feed["events"]
    assert isinstance(events, list)
    projected = [row for row in events if row["kind"] == EventKind.GUARDRAIL_VERDICT]
    assert len(projected) == 1
    assert projected[0]["summary"] == f"guardrail {payload['outcome']}"
    assert projected[0]["actor"] == _RECORDER
    assert _MARKER not in json.dumps(projected)


async def test_cli_uses_separate_grants_for_bound_and_unbound_records(tmp_path: Path) -> None:
    """An unscoped deny cannot silently become a recorded verdict."""
    config = _policy_file(tmp_path)
    with EventStore(tmp_path / "hub.sqlite3") as store:
        async with running_hub(_hub(store, allowed=False)) as (_, uri):
            code, stdout, stderr = await _record(uri, config, "clean text")
            assert code == 3 and not stdout and b"did not confirm" in stderr
        async with running_hub(_hub(store)) as (_, uri):
            assert (await _record(uri, config, "clean text", task=None))[0] == 0
        rows = list(store.iter_events(kinds=(EventKind.GUARDRAIL_VERDICT,)))
        assert len(rows) == 1 and rows[0].payload["task_id"] is None


def _driver_files(
    tmp_path: Path, expected: str, *, policy_digest: str = ""
) -> tuple[str, str, str]:
    requires = {"guardrail": "pass"}
    if policy_digest:
        requires["guardrail_policy"] = policy_digest
    documents: tuple[object, ...] = (
        {"name": "publish", "steps": [{"id": "send", "requires": requires}]},
        {"LAB/worker": []},
        {_TASK: {"guardrail_input_digest": expected, "guardrail": "pass"}},
    )
    paths = []
    for name, value in zip(("workflow", "agents", "evidence"), documents, strict=True):
        path = tmp_path / f"{name}.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        paths.append(str(path))
    return paths[0], paths[1], paths[2]


async def _drive(uri: str, files: tuple[str, str, str]) -> dict[str, Any]:
    workflow, agents, evidence = files
    code, stdout, stderr = await _cli(
        "workflow",
        "run",
        workflow,
        "--agents",
        agents,
        "--evidence",
        evidence,
        "--name",
        "LAB/driver",
        "--uri",
        uri,
        "--deadline",
        "2.0",
        "--poll-interval",
        "0.03",
        "--json",
    )
    assert code == 0, stderr.decode()
    result = json.loads(stdout)
    assert isinstance(result, dict)
    return result


async def test_workflow_requires_latest_passing_verdict_for_the_expected_bytes(
    tmp_path: Path,
) -> None:
    """Exercise the real driver and hub for fail, stale digest and matched pass."""
    config = _policy_file(tmp_path)
    expected = "current clean text"
    files = _driver_files(tmp_path, digest(expected.encode()))
    with EventStore(tmp_path / "hub.sqlite3") as store:
        async with running_hub(_hub(store)) as (_, uri):
            for text, expected_code in [(_MARKER, 2), ("old clean text", 0)]:
                assert (await _record(uri, config, text))[0] == expected_code
                state = await _drive(uri, files)
                assert state["assignments"] == []
                assert state["state"]["evidence_blocked"] == [_TASK]
            assert (await _record(uri, config, expected))[0] == 0
            wrong_pin = _driver_files(
                tmp_path, digest(expected.encode()), policy_digest=digest(b"other")
            )
            assert (await _drive(uri, wrong_pin))["state"]["evidence_blocked"] == [_TASK]
            policy_digest = read_policy(config.read_bytes()).digest
            files = _driver_files(tmp_path, digest(expected.encode()), policy_digest=policy_digest)
            state = await _drive(uri, files)
            assert [item["task_id"] for item in state["assignments"]] == [_TASK]
            altered_policy = {**_POLICY, "checks": [{**_POLICY["checks"][0], "terms": [expected]}]}
            config.write_text(json.dumps(altered_policy), encoding="utf-8")
            assert (await _record(uri, config, expected))[0] == 2
            files = _driver_files(tmp_path, digest(expected.encode()))
            assert (await _drive(uri, files))["state"]["evidence_blocked"] == [_TASK]


async def test_record_retries_return_one_durable_verdict(tmp_path: Path) -> None:
    """A repeated request receives its original journal receipt."""
    policy = read_policy(json.dumps(_POLICY).encode())
    verdict = verdict_record(evaluate(policy, "clean", evaluated_at_ms=1))
    with EventStore(tmp_path / "hub.sqlite3") as store:
        async with running_hub(_hub(store)) as (_, uri):
            handle = await connect_agent(_RECORDER, uri)
            try:
                observed = []
                for _ in range(2):
                    handle.recorder.messages.clear()
                    await send_guardrail_record(handle.agent, "fixed-request", _TASK, verdict)
                    receipt = await handle.recorder.wait_for(
                        lambda row: (
                            row.get("type") == MessageType.GUARDRAIL_RECEIPT
                            and row.get("request_id") == "fixed-request"
                        )
                    )
                    assert receipt["guardrail"]["recorded"] is True
                    observed.append(receipt["audit_seq"])
            finally:
                await handle.close()
        (event,) = store.iter_events(kinds=(EventKind.GUARDRAIL_VERDICT,))
        assert observed == [event.seq, event.seq]


async def test_record_requires_a_durable_hub_and_exact_task_grant(tmp_path: Path) -> None:
    """A positive local verdict cannot be recorded against an ungranted task."""
    config = _policy_file(tmp_path)
    async with running_hub(_hub(None)) as (_, uri):
        code, stdout, stderr = await _record(uri, config, "clean")
        assert code == 3 and not stdout and b"did not confirm" in stderr
    with EventStore(tmp_path / "hub.sqlite3") as store:
        async with running_hub(_hub(store)) as (_, uri):
            code, stdout, stderr = await _record(uri, config, "clean", task="publish/other")
            assert code == 3 and not stdout and b"did not confirm" in stderr
        assert list(store.iter_events(kinds=(EventKind.GUARDRAIL_VERDICT,))) == []


async def test_record_cli_refuses_missing_configuration(
    tmp_path: Path, unused_tcp_port: int
) -> None:
    config = _policy_file(tmp_path)
    base = ("guardrail", "check", "--policy", str(config))
    bad_task, _, task_diagnostic = await _cli(*base, "--task", _TASK)
    no_identity, _, identity_diagnostic = await _cli(*base, "--record", identity="")
    no_hub, _, hub_diagnostic = await _cli(
        *base, "--record", "--uri", f"ws://127.0.0.1:{unused_tcp_port}"
    )
    assert bad_task == 1 and b"requires --record" in task_diagnostic
    assert no_identity == 1 and b"needs a Synapse identity" in identity_diagnostic
    assert no_hub == 3 and b"did not confirm" in hub_diagnostic


async def test_invalid_or_failed_record_writes_leave_no_verdict(tmp_path: Path) -> None:
    """Use a real SQLite write refusal to check the rollback receipt."""
    path = tmp_path / "hub.sqlite3"
    policy = read_policy(json.dumps(_POLICY).encode())
    verdict = verdict_record(evaluate(policy, "clean", evaluated_at_ms=1))
    with EventStore(path) as store:
        async with running_hub(_hub(store)) as (_, uri):
            handle = await connect_agent(_RECORDER, uri)
            try:
                await handle.agent.send_message(
                    MessageType.GUARDRAIL_RECORD,
                    target="System",
                    idem_key="missing-correlation",
                    task_id=_TASK,
                    verdict=verdict,
                )
                receipt = await handle.recorder.wait_for(
                    lambda row: row.get("type") == MessageType.GUARDRAIL_RECEIPT
                )
                assert receipt["guardrail"]["reason"] == "request_identity_required"
                await send_guardrail_record(
                    handle.agent, "invalid-verdict", _TASK, {**verdict, "input_digest": "invalid"}
                )
                receipt = await handle.recorder.wait_for(
                    lambda row: row.get("request_id") == "invalid-verdict"
                )
                assert receipt["guardrail"]["reason"] == "invalid_verdict"
                with closing(sqlite3.connect(path)) as conn, conn:
                    conn.execute(
                        "CREATE TRIGGER refuse_verdict BEFORE INSERT ON events "
                        "WHEN NEW.kind = 'guardrail_verdict' "
                        "BEGIN SELECT RAISE(ABORT, 'test disk write refusal'); END"
                    )
                await send_guardrail_record(handle.agent, "failed-write", _TASK, verdict)
                receipt = await handle.recorder.wait_for(
                    lambda row: row.get("request_id") == "failed-write"
                )
                assert receipt["guardrail"]["reason"] == "journal_unavailable"
                assert receipt["audit_seq"] == 0
            finally:
                await handle.close()
        assert list(store.iter_events(kinds=(EventKind.GUARDRAIL_VERDICT,))) == []


async def test_guardrail_record_quota_refuses_an_extra_valid_verdict(tmp_path: Path) -> None:
    """Enforce the durable write budget on a connected recorder."""
    policy = read_policy(json.dumps(_POLICY).encode())
    verdict = verdict_record(evaluate(policy, "clean", evaluated_at_ms=1))
    with EventStore(tmp_path / "hub.sqlite3") as store:
        async with running_hub(_hub(store)) as (_, uri):
            handle = await connect_agent(_RECORDER, uri)
            try:
                for index in range(121):
                    request = f"verdict-{index}"
                    handle.recorder.messages.clear()
                    await send_guardrail_record(handle.agent, request, _TASK, verdict)
                    receipt = await handle.recorder.wait_for(
                        lambda row: row.get("type") == MessageType.GUARDRAIL_RECEIPT
                    )
                    assert receipt["request_id"] == request
                    assert receipt["guardrail"]["recorded"] is (index < 120)
                assert receipt["guardrail"]["reason"] == "rate_limited"
            finally:
                await handle.close()
        assert len(list(store.iter_events(kinds=(EventKind.GUARDRAIL_VERDICT,)))) == 120


async def test_local_mcp_tool_can_check_then_record_the_same_verdict(tmp_path: Path) -> None:
    """Use the tool's real registration with a durable loopback hub."""
    config = _policy_file(tmp_path)
    with EventStore(tmp_path / "hub.sqlite3") as store:
        async with running_hub(_hub(store)) as (_, uri):
            handle = await start_bridge(uri, name="LAB/mcp")
            try:
                server = build_mcp_server(handle.bridge)
                args = {"policy": str(config), "text": _MARKER}
                invalid = await server.call_tool(
                    "synapse_guardrail_check", {**args, "task_id": _TASK}
                )
                assert "could not validate" in str(invalid)
                local = await server.call_tool("synapse_guardrail_check", args)
                assert '"outcome": "fail"' in str(local)
                assert list(store.iter_events(kinds=(EventKind.GUARDRAIL_VERDICT,))) == []
                views = ProjectMcpViews(handle.bridge, "LAB")
                remote = build_mcp_server(handle.bridge, views=views)
                assert "synapse_guardrail_check" not in {
                    tool.name for tool in await remote.list_tools()
                }
                saved = await server.call_tool(
                    "synapse_guardrail_check", {**args, "record": True, "task_id": _TASK}
                )
                assert '"recorded": true' in str(saved)
            finally:
                await handle.close()
        (event,) = store.iter_events(kinds=(EventKind.GUARDRAIL_VERDICT,))
        assert event.payload["verdict"]["input_digest"] == digest(_MARKER.encode())
        assert _MARKER not in json.dumps(event.payload)
