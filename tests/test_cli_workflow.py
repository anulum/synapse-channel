# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — workflow CLI regressions

from __future__ import annotations

import argparse
import asyncio
import json
import socket
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from cli_e2e_helpers import run_cli
from cli_query_reply_helpers import query_reply_proxy
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel.cli_workflow import (
    _AgentGateway,
    _cmd_run,
    _drive_run,
    _load_evidence,
    _render_run,
    _snapshot_from_board,
    add_parsers,
)
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.workflow import WorkflowError, compile_to_tasks, parse_workflow
from synapse_channel.core.workflow_driver import WorkflowState
from synapse_channel.core.workflow_run import RunResult

_GOOD = {
    "name": "release",
    "steps": [
        {"id": "build", "title": "Build", "task_class": "ci"},
        {"id": "test", "title": "Test", "depends_on": ["build"]},
    ],
}

_PROOF = {
    "name": "release",
    "steps": [
        {"id": "test", "title": "Test"},
        {
            "id": "publish",
            "title": "Publish",
            "depends_on": ["test"],
            "requires": {"receipt": "verified", "policy": "pass"},
        },
    ],
}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    add_parsers(parser.add_subparsers())
    return parser


def _write(tmp_path: Path, data: object) -> str:
    path = tmp_path / "workflow.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def test_validate_accepts_a_good_workflow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = _parser()
    args = parser.parse_args(["workflow", "validate", _write(tmp_path, _GOOD)])
    assert args.func(args) == 0
    assert "release" in capsys.readouterr().out


def test_validate_rejects_a_cycle(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    cyclic = {
        "name": "w",
        "steps": [{"id": "a", "depends_on": ["b"]}, {"id": "b", "depends_on": ["a"]}],
    }
    parser = _parser()
    args = parser.parse_args(["workflow", "validate", _write(tmp_path, cyclic)])
    assert args.func(args) == 2
    assert "cycle" in capsys.readouterr().err


def test_validate_reports_a_missing_file(capsys: pytest.CaptureFixture[str]) -> None:
    parser = _parser()
    args = parser.parse_args(["workflow", "validate", "/no/such/workflow.json"])
    assert args.func(args) == 2
    assert "could not read" in capsys.readouterr().err


def test_validate_reports_invalid_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    parser = _parser()
    args = parser.parse_args(["workflow", "validate", str(path)])
    assert args.func(args) == 2
    assert "not valid JSON" in capsys.readouterr().err


def test_compile_human_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    parser = _parser()
    args = parser.parse_args(["workflow", "compile", _write(tmp_path, _GOOD)])
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert "release/build [ci] <- (none)" in out
    assert "release/test <- release/build" in out


def test_compile_json_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    parser = _parser()
    args = parser.parse_args(["workflow", "compile", "--json", _write(tmp_path, _GOOD)])
    assert args.func(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["task_id"] == "release/build"
    assert payload[0]["task_class"] == "ci"
    assert payload[1]["depends_on"] == ["release/build"]


def test_compile_json_includes_evidence_requirements(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = _parser()
    args = parser.parse_args(["workflow", "compile", "--json", _write(tmp_path, _PROOF)])

    assert args.func(args) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload[1]["requires"] == {"policy": "pass", "receipt": "verified"}


def test_compile_human_output_shows_evidence_requirements(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = _parser()
    args = parser.parse_args(["workflow", "compile", _write(tmp_path, _PROOF)])

    assert args.func(args) == 0

    out = capsys.readouterr().out
    assert "release/publish <- release/test requires policy=pass, receipt=verified" in out


def test_compile_reports_a_malformed_workflow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = _parser()
    args = parser.parse_args(["workflow", "compile", _write(tmp_path, {"name": "w"})])
    assert args.func(args) == 2
    assert "steps" in capsys.readouterr().err


def _write_named(tmp_path: Path, name: str, data: object) -> str:
    path = tmp_path / name
    path.write_text(json.dumps(data), encoding="utf-8")
    return str(path)


def test_plan_routes_ready_tasks(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    wf = _write(tmp_path, _GOOD)
    status = _write_named(tmp_path, "status.json", {"release/build": "done"})
    agents = _write_named(tmp_path, "agents.json", {"alpha": ["ci"]})
    parser = _parser()
    args = parser.parse_args(["workflow", "plan", wf, "--status", status, "--agents", agents])
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert "1 done" in out
    assert "release/test -> alpha" in out


def test_plan_waits_for_evidence_before_assignment(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    wf = _write(tmp_path, _PROOF)
    status = _write_named(tmp_path, "status.json", {"release/test": "done"})
    agents = _write_named(tmp_path, "agents.json", {"alpha": []})
    parser = _parser()

    blocked = parser.parse_args(["workflow", "plan", wf, "--status", status, "--agents", agents])
    assert blocked.func(blocked) == 0
    assert "0 ready, 0 blocked, 1 waiting for evidence" in capsys.readouterr().out

    evidence = _write_named(
        tmp_path,
        "evidence.json",
        {"release/publish": {"receipt": "verified", "policy": "pass"}},
    )
    ready = parser.parse_args(
        ["workflow", "plan", wf, "--status", status, "--agents", agents, "--evidence", evidence]
    )
    assert ready.func(ready) == 0
    assert "release/publish -> alpha" in capsys.readouterr().out


def test_plan_json_includes_evidence_blocked(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = _write_named(tmp_path, "status.json", {"release/test": "done"})
    parser = _parser()
    args = parser.parse_args(
        ["workflow", "plan", _write(tmp_path, _PROOF), "--status", status, "--json"]
    )

    assert args.func(args) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["state"]["evidence_blocked"] == ["release/publish"]
    assert payload["plan"] == []


def test_plan_json_with_no_files_uses_defaults(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = _parser()
    args = parser.parse_args(["workflow", "plan", _write(tmp_path, _GOOD), "--json"])
    assert args.func(args) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["state"]["ready"] == ["release/build"]
    assert payload["plan"] == []  # no agents available


def test_plan_reports_no_assignments(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    parser = _parser()
    args = parser.parse_args(["workflow", "plan", _write(tmp_path, _GOOD)])
    assert args.func(args) == 0
    assert "no assignments" in capsys.readouterr().out


def test_plan_rejects_a_non_object_status_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = _write_named(tmp_path, "status.json", [1, 2])
    parser = _parser()
    args = parser.parse_args(["workflow", "plan", _write(tmp_path, _GOOD), "--status", status])
    assert args.func(args) == 2
    assert "status file must be a JSON object" in capsys.readouterr().err


def test_plan_rejects_a_non_object_agents_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    agents = _write_named(tmp_path, "agents.json", "nope")
    parser = _parser()
    args = parser.parse_args(["workflow", "plan", _write(tmp_path, _GOOD), "--agents", agents])
    assert args.func(args) == 2
    assert "agents file must be a JSON object" in capsys.readouterr().err


def test_plan_rejects_agent_without_a_class_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    agents = _write_named(tmp_path, "agents.json", {"alpha": "ci"})
    parser = _parser()
    args = parser.parse_args(["workflow", "plan", _write(tmp_path, _GOOD), "--agents", agents])
    assert args.func(args) == 2
    assert "list of task classes" in capsys.readouterr().err


def test_load_evidence_rejects_non_object_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = _parser()
    evidence = _write_named(tmp_path, "evidence.json", [])
    args = parser.parse_args(["workflow", "plan", _write(tmp_path, _GOOD), "--evidence", evidence])

    assert args.func(args) == 2
    assert "evidence file must be a JSON object" in capsys.readouterr().err


def test_load_evidence_rejects_non_mapping_task_value(tmp_path: Path) -> None:
    evidence = _write_named(tmp_path, "evidence.json", {"release/build": "verified"})

    with pytest.raises(WorkflowError, match="predicate map"):
        _load_evidence(evidence)


# --- workflow run: gateway, rendering, and the live loop ---------------------


def test_snapshot_from_board_keeps_status_and_owner_and_skips_blank_ids() -> None:
    board = {
        "tasks": [
            {"task_id": "w/a", "status": "done", "suggested_owner": "alpha"},
            {"task_id": "w/b", "status": "open"},
            {"task_id": "  ", "status": "open"},
        ]
    }
    snapshot = _snapshot_from_board(board)
    assert snapshot.status == {"w/a": "done", "w/b": "open"}
    assert snapshot.suggested_owner == {"w/a": "alpha"}


def test_snapshot_ignores_verdicts_without_valid_outcomes_and_digests() -> None:
    digest = "sha256:" + "0" * 64
    pass_record = {"outcome": "pass", "policy_digest": digest, "input_digest": digest}
    board = {
        "guardrail_verdicts": {
            "w/a": pass_record,
            "w/b": {"outcome": "pass"},
            42: pass_record,
        }
    }
    assert _snapshot_from_board(board).guardrails == {"w/a": pass_record}


@asynccontextmanager
async def _connected_gateway(
    uri: str,
    *,
    evidence_path: str | None = None,
    attempts: int = 80,
) -> AsyncIterator[tuple[_AgentGateway, list[Mapping[str, Any]]]]:
    """Connect a workflow gateway and expose its received board snapshots."""
    handle = await connect_agent("DRIVER", uri)
    boards: list[Mapping[str, Any]] = []

    async def collect_board(message: dict[str, Any]) -> None:
        """Record the board delivered by the Hub."""
        if message.get("type") == MessageType.BOARD_SNAPSHOT:
            boards.append(message["board"])

    handle.agent.callback = collect_board
    try:
        yield (
            _AgentGateway(handle.agent, boards, evidence_path=evidence_path, attempts=attempts),
            boards,
        )
    finally:
        await close_agents(handle)


async def test_gateway_posts_reads_and_assigns() -> None:
    """Read declared tasks, ownership and cancellation back from the Hub."""
    tasks = compile_to_tasks(parse_workflow(_GOOD))
    async with running_hub() as (_, uri), _connected_gateway(uri) as (gateway, boards):
        await gateway.post_tasks(tasks)
        declared = await gateway.read_board()
        assert declared.status == {"release/build": "open", "release/test": "open"}
        assert declared.suggested_owner == {}
        assert [
            (task["task_id"], task["title"], task["depends_on"]) for task in boards[-1]["tasks"]
        ] == [("release/build", "Build", []), ("release/test", "Test", ["release/build"])]

        await gateway.assign("release/build", "alpha")
        assigned = await gateway.read_board()
        assert assigned.status == declared.status
        assert assigned.suggested_owner == {"release/build": "alpha"}

        await gateway.cancel("release/test")
        cancelled = await gateway.read_board()
        assert cancelled.status == {"release/build": "open", "release/test": "cancelled"}
        assert cancelled.suggested_owner == assigned.suggested_owner


async def test_gateway_read_board_returns_empty_when_no_snapshot_arrives() -> None:
    """Return an empty fallback when a real snapshot is lost in transit."""
    async with (
        running_hub() as (_, uri),
        query_reply_proxy(uri, response_type=MessageType.BOARD_SNAPSHOT, lose_reply=True) as (
            proxy_uri,
            trace,
        ),
        _connected_gateway(proxy_uri, attempts=20) as (gateway, boards),
    ):
        snapshot = await gateway.read_board()
        assert trace.requests.count(MessageType.BOARD_REQUEST) == 1
        assert trace.replies.count(MessageType.BOARD_SNAPSHOT) == 1
        assert boards == []
        assert snapshot.status == {}
        assert snapshot.suggested_owner == {}


async def test_gateway_rereads_evidence_file_on_each_board_poll(tmp_path: Path) -> None:
    """Combine fresh evidence with the actual board on successive reads."""
    task_id = "release/build"
    evidence = tmp_path / "evidence.json"
    evidence.write_text(json.dumps({task_id: {"policy": "fail"}}), encoding="utf-8")
    async with (
        running_hub() as (_, uri),
        _connected_gateway(uri, evidence_path=str(evidence)) as (gateway, _),
    ):
        await gateway.post_tasks(compile_to_tasks(parse_workflow(_GOOD)))
        first = await gateway.read_board()
        evidence.write_text(json.dumps({task_id: {"policy": "pass"}}), encoding="utf-8")
        second = await gateway.read_board()

    assert first.status == second.status == {"release/build": "open", "release/test": "open"}
    assert first.evidence == {task_id: {"policy": "fail"}}
    assert second.evidence == {task_id: {"policy": "pass"}}


def _empty_state() -> WorkflowState:
    return WorkflowState(done=(), in_flight=(), ready=(), blocked=())


def test_render_run_human_lists_assignments_and_retirements(
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = RunResult(
        complete=True,
        timed_out=False,
        polls=2,
        assignments=(("w/a", "alpha"),),
        cancellations=("w/rollback",),
        state=_empty_state(),
    )
    _render_run(result, json_out=False)
    out = capsys.readouterr().out
    assert "workflow complete after 2 board reads" in out
    assert "w/a -> alpha" in out
    assert "retired (branch not taken):" in out
    assert "w/rollback" in out


def test_render_run_human_makes_board_controls_visible(
    capsys: pytest.CaptureFixture[str],
) -> None:
    hostile = "remote\x1b]52;c;YQ==\x07\nforged\u202e"
    result = RunResult(
        complete=True,
        timed_out=False,
        polls=1,
        assignments=((hostile, hostile),),
        cancellations=(hostile,),
        state=_empty_state(),
    )

    _render_run(result, json_out=False)

    rendered = capsys.readouterr().out
    assert "remote\\x1b]52;c;YQ==\\x07\\nforged\\u202e" in rendered
    assert "\x1b" not in rendered
    assert "\x07" not in rendered
    assert "\u202e" not in rendered


def test_render_run_human_reports_no_assignments(capsys: pytest.CaptureFixture[str]) -> None:
    result = RunResult(
        complete=False,
        timed_out=True,
        polls=5,
        assignments=(),
        cancellations=(),
        state=_empty_state(),
    )
    _render_run(result, json_out=False)
    out = capsys.readouterr().out
    assert "incomplete (deadline reached)" in out
    assert "no assignments made" in out


def test_render_run_json(capsys: pytest.CaptureFixture[str]) -> None:
    result = RunResult(
        complete=True,
        timed_out=False,
        polls=1,
        assignments=(),
        cancellations=(),
        state=_empty_state(),
    )
    _render_run(result, json_out=True)
    assert json.loads(capsys.readouterr().out)["complete"] is True


def test_run_command_reports_a_malformed_workflow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = _parser()
    args = parser.parse_args(["workflow", "run", _write(tmp_path, {"name": "w"})])
    assert _cmd_run(args) == 2
    assert "steps" in capsys.readouterr().err


def test_run_command_reports_an_unreachable_hub(tmp_path: Path) -> None:
    """Report a refused loopback connection through the workflow CLI."""
    with socket.socket() as unserved:
        unserved.bind(("127.0.0.1", 0))
        port = unserved.getsockname()[1]
        result = run_cli(
            "workflow",
            "run",
            _write(tmp_path, _GOOD),
            "--name",
            "WORKFLOW",
            uri=f"ws://127.0.0.1:{port}",
        )

    assert result.returncode == 1
    assert "Could not reach hub" in result.output
    assert "WORKFLOW" in result.stdout


async def _complete_owned_tasks(handle: Any, *, rounds: int = 60) -> None:
    """A worker that marks any advised task done, until every task is terminal."""
    agent = handle.agent
    terminal = {"done", "cancelled"}
    for _ in range(rounds):
        handle.recorder.messages.clear()
        await agent.request_board()
        message = await handle.recorder.wait_for(lambda m: m.get("type") == "board_snapshot")
        tasks = message.get("board", {}).get("tasks", [])
        if tasks and all(task.get("status") in terminal for task in tasks):
            return
        for task in tasks:
            if task.get("suggested_owner") and task.get("status") not in terminal:
                await agent.update_ledger_task(task["task_id"], status="done")
        await asyncio.sleep(0.05)


async def test_drive_run_completes_against_a_live_hub(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        worker = await connect_agent("WORKER", uri)
        parser = _parser()
        args = parser.parse_args(
            [
                "workflow",
                "run",
                "ignored.json",
                "--uri",
                uri,
                "--name",
                "DRIVER",
                "--poll-interval",
                "0.05",
                "--deadline",
                "10",
            ]
        )
        tasks = compile_to_tasks(parse_workflow(_GOOD))
        agents = {"alpha": frozenset({"ci"}), "beta": frozenset[str]()}
        try:
            code, _ = await asyncio.gather(
                _drive_run(args, tasks, agents),
                _complete_owned_tasks(worker),
            )
        finally:
            await close_agents(worker)
    assert code == 0
    assert "workflow complete" in capsys.readouterr().out


async def test_drive_run_reports_a_name_conflict(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        blocker = await connect_agent("DRIVER", uri)
        parser = _parser()
        args = parser.parse_args(
            ["workflow", "run", "ignored.json", "--uri", uri, "--name", "DRIVER"]
        )
        tasks = compile_to_tasks(parse_workflow(_GOOD))
        try:
            code = await _drive_run(args, tasks, {})
        finally:
            await close_agents(blocker)
    assert code == 1
    assert "DRIVER" in capsys.readouterr().out


# --- contention (workflow-scoped yield advice) ---------------------------------------


def _seed_claims(db: Path, *claims: tuple[str, str, list[str]]) -> None:
    """Append live claims as (task_id, owner, paths) triples in one worktree."""
    store = EventStore(db)
    try:
        for task_id, owner, paths in claims:
            store.append(
                EventKind.CLAIM,
                {
                    "task_id": task_id,
                    "owner": owner,
                    "status": "claimed",
                    "paths": paths,
                    "worktree": "repo",
                },
            )
    finally:
        store.close()


def test_contention_reports_a_pair_involving_a_workflow_task(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "hub.db"
    _seed_claims(
        db,
        ("release/build", "alice", ["src/build.py"]),
        ("hotfix", "bob", ["src/build.py"]),
    )
    parser = _parser()
    args = parser.parse_args(["workflow", "contention", _write(tmp_path, _GOOD), str(db)])
    assert args.func(args) == 1
    out = capsys.readouterr().out
    assert "1 overlapping live claim pair(s)" in out
    assert "release/build" in out
    assert "advisory only" in out


def test_contention_ignores_pairs_outside_the_workflow_and_notes_them(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "hub.db"
    _seed_claims(
        db,
        ("stray-one", "alice", ["src/other.py"]),
        ("stray-two", "bob", ["src/other.py"]),
    )
    parser = _parser()
    args = parser.parse_args(["workflow", "contention", _write(tmp_path, _GOOD), str(db)])
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert "No live claims involving this workflow's tasks overlap" in out
    assert "1 other overlapping pair(s) do not involve this workflow" in out


def test_contention_quiet_log_prints_no_note(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "hub.db"
    _seed_claims(db, ("release/build", "alice", ["src/build.py"]))
    parser = _parser()
    args = parser.parse_args(["workflow", "contention", _write(tmp_path, _GOOD), str(db)])
    assert args.func(args) == 0
    out = capsys.readouterr().out
    assert "No live claims involving this workflow's tasks overlap" in out
    assert "other overlapping" not in out


def test_contention_json_carries_only_the_scoped_pairs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "hub.db"
    _seed_claims(
        db,
        ("release/build", "alice", ["src/build.py"]),
        ("hotfix", "bob", ["src/build.py"]),
        ("stray-one", "carol", ["src/other.py"]),
        ("stray-two", "dave", ["src/other.py"]),
    )
    parser = _parser()
    args = parser.parse_args(["workflow", "contention", _write(tmp_path, _GOOD), str(db), "--json"])
    assert args.func(args) == 1
    payload = json.loads(capsys.readouterr().out)
    assert len(payload) == 1
    assert payload[0]["holder"]["task_id"] == "release/build"
    assert payload[0]["yielder"]["task_id"] == "hotfix"


def test_contention_json_scoped_empty_is_an_empty_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "hub.db"
    _seed_claims(
        db,
        ("stray-one", "alice", ["src/other.py"]),
        ("stray-two", "bob", ["src/other.py"]),
    )
    parser = _parser()
    args = parser.parse_args(["workflow", "contention", _write(tmp_path, _GOOD), str(db), "--json"])
    assert args.func(args) == 0
    assert json.loads(capsys.readouterr().out) == []


def test_contention_rejects_a_malformed_workflow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "hub.db"
    _seed_claims(db, ("release/build", "alice", ["src/build.py"]))
    parser = _parser()
    args = parser.parse_args(["workflow", "contention", _write(tmp_path, {"name": "w"}), str(db)])
    assert args.func(args) == 2
    assert "steps" in capsys.readouterr().err


def test_contention_missing_store_exits_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    parser = _parser()
    args = parser.parse_args(
        ["workflow", "contention", _write(tmp_path, _GOOD), str(tmp_path / "absent.db")]
    )
    assert args.func(args) == 2
    assert "missing event store" in capsys.readouterr().err


def test_contention_honours_the_node_ceiling(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "hub.db"
    _seed_claims(
        db,
        ("release/build", "alice", ["src/build.py"]),
        ("hotfix", "bob", ["src/build.py"]),
    )
    parser = _parser()
    args = parser.parse_args(
        ["workflow", "contention", _write(tmp_path, _GOOD), str(db), "--max-nodes", "1"]
    )
    assert args.func(args) == 2
    assert "would exceed" in capsys.readouterr().err


def test_render_run_human_reports_unknown_state_and_interrupted_operations(
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = RunResult(
        complete=False,
        timed_out=True,
        polls=0,
        assignments=(),
        cancellations=(),
        state=None,
        interrupted=("read_board", "assign:w/a\x1b[31m:alpha"),
    )
    _render_run(result, json_out=False)
    out = capsys.readouterr().out
    assert "incomplete (deadline reached) after 0 board reads" in out
    assert "no board reading completed before the deadline; board state unknown" in out
    assert "interrupted by the deadline (effect on the board unknown):" in out
    assert "assign:w/a\\x1b[31m:alpha" in out and "\x1b" not in out
    _render_run(result, json_out=True)
    document = json.loads(capsys.readouterr().out)
    assert document["state"] is None
    assert document["interrupted"] == ["read_board", "assign:w/a\x1b[31m:alpha"]
