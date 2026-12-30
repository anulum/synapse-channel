# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — declare an operation and publish its evidence from the command line
"""``synapse operation`` sends one record and reports the hub's verdict by exit code."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import io
import json
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS, HUB_ANSWER_SECONDS, OUTLASTS_THE_GUARD_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel import cli_operation as command
from synapse_channel.cli import build_parser
from synapse_channel.core.acl import CLAIM, MESSAGE, OPERATION_EVIDENCE, AclPolicy, AclRule
from synapse_channel.core.authorisation_intent import INTENT_SCHEMA
from synapse_channel.core.execution_outcome import ExecutionOutcome, OutcomeState
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.result_verification_record import ResultVerification

SHA = "d" * 64


def _args(*argv: str) -> argparse.Namespace:
    return build_parser().parse_args(["operation", *argv])


def _write(path: Path, document: object) -> Path:
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_declare_builds_the_exact_effect_target(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each effect sends only its identifiers; a missing identifier is refused locally."""
    seen: list[dict[str, Any]] = []

    async def fake(*, fields: dict[str, Any], **_kwargs: Any) -> int:
        seen.append(fields)
        return 0

    monkeypatch.setattr(command, "publish_operation_record", fake)
    common = ["--task", "T1", "--name", "P/worker", "--operation-id", "op-1", "--epoch", "2"]
    args = _args("declare", *common, "--effect", "file", "--path", "a", "--sha256", SHA)
    assert command._cmd_declare(args) == 0
    migration = _args(
        "declare",
        *common,
        "--effect",
        "migration",
        "--database",
        "app.db",
        "--migration",
        "0042",
        "--schema-sha256",
        SHA,
        "--budget",
        "0",
    )
    assert command._cmd_declare(migration) == 0
    assert seen[0]["effect_target"] == {"path": "a", "sha256": SHA}
    assert seen[1]["effect_target"] == {
        "database": "app.db",
        "migration": "0042",
        "schema_sha256": SHA,
    }
    assert seen[1]["budget_remaining"] == 0 and "budget_remaining" not in seen[0]
    missing = _args("declare", *common, "--effect", "git_publication", "--branch", "main")
    assert command._cmd_declare(missing) == command.EXIT_UNREADABLE
    for budget in ("-1", "many"):
        with pytest.raises(SystemExit):
            _args("declare", *common, "--effect", "file", "--budget", budget)


def test_declare_takes_the_operation_id_worker_session_gives_its_provider(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Without --operation-id the declaration names SYN_OPERATION_ID; with neither it is refused."""
    seen: list[dict[str, Any]] = []

    async def fake(*, fields: dict[str, Any], **_kwargs: Any) -> int:
        seen.append(fields)
        return 0

    monkeypatch.setattr(command, "publish_operation_record", fake)
    common = ["--task", "T1", "--name", "P/worker", "--epoch", "2", "--effect", "file"]
    file_target = ["--path", "a", "--sha256", SHA]
    monkeypatch.setenv("SYN_OPERATION_ID", "worker-0a1b")
    assert command._cmd_declare(_args("declare", *common, *file_target)) == 0
    explicit = _args("declare", *common, *file_target, "--operation-id", "op-2")
    assert command._cmd_declare(explicit) == 0
    assert [fields["operation_id"] for fields in seen] == ["worker-0a1b", "op-2"]
    monkeypatch.delenv("SYN_OPERATION_ID")
    assert command._cmd_declare(_args("declare", *common, *file_target)) == command.EXIT_UNREADABLE
    assert "name --operation-id or set SYN_OPERATION_ID" in capsys.readouterr().out
    assert len(seen) == 2


def test_evidence_files_are_read_but_never_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The record's own operation id is used unless one is given; bad files exit five."""
    seen: list[dict[str, Any]] = []

    async def fake(*, fields: dict[str, Any], **_kwargs: Any) -> int:
        seen.append(fields)
        return 0

    monkeypatch.setattr(command, "publish_operation_record", fake)
    report = _write(tmp_path / "run.json", {"operation_id": "op-7", "state": "unknown"})
    before = report.read_bytes()
    assert command._cmd_outcome(_args("outcome", str(report), "--task", "T", "--name", "X")) == 0
    verification = _write(tmp_path / "v.json", {"operation_id": "op-7"})
    named = _args(
        "verification", str(verification), "--task", "T", "--name", "X", "--operation-id", "op-8"
    )
    assert command._cmd_verification(named) == 0
    assert [(f["record"], f["operation_id"]) for f in seen] == [
        ("outcome", "op-7"),
        ("verification", "op-8"),
    ]
    assert seen[0]["report"] == {"operation_id": "op-7", "state": "unknown"}
    assert report.read_bytes() == before
    for bad in (
        tmp_path / "absent.json",
        _write(tmp_path / "list.json", []),
        _write(tmp_path / "anon.json", {"state": "unknown"}),
    ):
        assert command._cmd_outcome(_args("outcome", str(bad), "--task", "T", "--name", "X")) == 5
    big = tmp_path / "big.json"
    big.write_text(json.dumps({"operation_id": "op", "pad": "x" * (64 * 1024)}), encoding="utf-8")
    assert command._cmd_outcome(_args("outcome", str(big), "--task", "T", "--name", "X")) == 5
    assert "cannot read" in capsys.readouterr().out


def _policy() -> AclPolicy:
    return AclPolicy(
        [
            AclRule(CLAIM, "claim", "*", "", "anyone may claim"),
            AclRule(MESSAGE, "agent", "*", "", "anyone may message"),
            AclRule(OPERATION_EVIDENCE, "claim", "T*", "Q", "checker project"),
        ]
    )


async def test_a_live_hub_accepts_a_declaration_and_its_evidence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The commands drive a real hub end to end and map its verdicts to exit codes."""
    store = EventStore(tmp_path / "hub.db")
    outcome = _write(
        tmp_path / "run.json",
        ExecutionOutcome(
            "op-1", "worker_process", OutcomeState.CONFIRMED_DONE, "provider_process_exited"
        ).to_json(),
    )
    verified = _write(
        tmp_path / "verify.json",
        ResultVerification(
            "op-1", "file_change", "confirmed_done", "observed", "verified", "content_matches"
        ).to_json(),
    )
    try:
        async with running_hub(SynapseHub(journal=store, acl_policy=_policy())) as (_hub, uri):
            worker = await connect_agent("P/worker", uri)
            try:
                await worker.agent.claim("T1", note="cli test")
                grant = await worker.recorder.wait_for(
                    lambda frame: frame.get("type") == MessageType.CLAIM_GRANTED
                )
                options: dict[str, Any] = {
                    "uri": uri,
                    "token": None,
                    "ready_timeout": 3.0,
                    "result_timeout": 3.0,
                }
                declaration = {
                    "record": "declare",
                    "task_id": "T1",
                    "operation_id": "op-1",
                    "epoch": grant["epoch"],
                    "effect": "file",
                    "effect_target": {"path": "out.txt", "sha256": SHA},
                }
                code = await command.publish_operation_record(
                    actor="P/worker-cli", fields=declaration, json_output=True, **options
                )
                assert code == command.EXIT_REFUSED
                assert json.loads(capsys.readouterr().out)["reason"] == "not_claim_holder"
            finally:
                await close_agents(worker)
            # A fresh connection under the worker's own name holds the same claim.
            code = await command.publish_operation_record(
                actor="P/worker", fields=declaration, json_output=False, **options
            )
            assert code == command.EXIT_ACCEPTED
            assert "declare recorded for op-1 at seq" in capsys.readouterr().out
            for path, record, key in (
                (outcome, "outcome", "report"),
                (verified, "verification", "verification"),
            ):
                fields = {
                    "record": record,
                    "task_id": "T1",
                    "operation_id": "op-1",
                    key: json.loads(path.read_text(encoding="utf-8")),
                }
                code = await command.publish_operation_record(
                    actor="Q/checker", fields=fields, json_output=True, **options
                )
                assert code == command.EXIT_ACCEPTED, capsys.readouterr().out
                assert json.loads(capsys.readouterr().out)["status"] == "accepted"
        kinds = (
            EventKind.OPERATION_DECLARED,
            EventKind.OPERATION_OUTCOME,
            EventKind.OPERATION_VERIFIED,
        )
        assert [row.kind for row in store.read_since(0, kinds=kinds)] == list(kinds)
    finally:
        store.close()


class _FakeAgent:
    """A client that answers a request with a fixed frame, or with nothing."""

    def __init__(
        self,
        callback: Any,
        *,
        reply: dict[str, Any] | None,
        ready: bool,
        close_code: int | None = None,
        close_reason: str | None = None,
        wait_delay: float = 0.0,
    ) -> None:
        self.callback = callback
        self.reply = reply
        self.ready = ready
        self.running = True
        self.last_close_code = close_code
        self.last_close_reason = (
            "" if close_code is None else ("name in use" if close_reason is None else close_reason)
        )
        self.wait_delay = wait_delay
        self.sent: list[str] = []

    async def connect(self) -> None:
        """Stay connected until the command cancels this task, as it always does."""
        await asyncio.Event().wait()

    async def wait_until_ready(self, timeout: float = 5.0) -> bool:
        if self.wait_delay:
            await asyncio.sleep(min(self.wait_delay, max(timeout, 0.0)))
        return self.ready

    async def request_who(self, hub: str | None = None) -> None:
        """Answer the acceptance check the way an accepting hub does."""
        del hub
        if self.running and self.last_close_code is None:
            await self.callback({"type": MessageType.WHO_SNAPSHOT})

    async def send_message(self, _msg_type: str, **fields: Any) -> None:
        self.sent.append(_msg_type)
        if self.reply is not None:
            frame = dict(self.reply)
            if frame.get("type") == MessageType.OPERATION_RECORD_RESULT:
                frame["request_id"] = fields["request_id"]
            await self.callback({"type": "presence_update"})
            await self.callback(frame)


def _factory(reply: dict[str, Any] | None, *, ready: bool, close_code: int | None = None) -> Any:
    def factory(_name: str, callback: Any, **_kwargs: Any) -> _FakeAgent:
        return _FakeAgent(callback, reply=reply, ready=ready, close_code=close_code)

    return factory


async def _run(
    reply: dict[str, Any] | None, *, ready: bool = True, close_code: int | None = None
) -> int:
    factory = _factory(reply, ready=ready, close_code=close_code)

    return await command.publish_operation_record(
        uri="ws://hub",
        actor="P/worker",
        fields={"record": "outcome", "task_id": "T", "operation_id": "op"},
        token=None,
        ready_timeout=0.1,
        result_timeout=0.1,
        json_output=False,
        agent_factory=factory,
    )


async def test_hub_errors_silence_and_old_hubs_have_their_own_exit_codes(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An old hub that does not know the verb is told apart from a refusal."""
    unknown = {"type": MessageType.ERROR, "payload": "Unknown message type 'operation_record'."}
    assert await _run(unknown) == command.EXIT_UNSUPPORTED
    assert "unsupported_by_hub" in capsys.readouterr().out
    assert await _run({"type": MessageType.ERROR}) == command.EXIT_REFUSED
    assert "the hub refused the request" in capsys.readouterr().out
    assert await _run({"type": MessageType.OPERATION_RECORD_RESULT}) == command.EXIT_REFUSED
    assert await _run(None) == command.EXIT_NO_VERDICT
    assert "no verdict" in capsys.readouterr().out
    assert await _run(None, ready=False) == command.EXIT_NO_VERDICT


async def test_a_hub_that_closes_after_its_welcome_gets_no_record(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A sender the hub refuses after the welcome sends nothing and is told why."""
    record = {"type": MessageType.OPERATION_RECORD_RESULT, "status": "accepted"}
    assert await _run(record, close_code=4009) == command.EXIT_NO_VERDICT
    assert capsys.readouterr().out == (
        "[P/worker] name already online from another session. Reconnect with a unique"
        " --name (code 4009) (hub said: name in use).\n"
    )


async def test_retiring_name_conflicts_retry_before_send_while_permanent_refusals_do_not(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Retry only transient live-name conflicts within budget, preserving 4009 diagnostics."""
    accepted = {"type": MessageType.OPERATION_RECORD_RESULT, "status": "accepted", "seq": 9}
    fields = {"record": "outcome", "task_id": "T", "operation_id": "op"}

    def scripted(specs: list[dict[str, Any]], attempts: list[_FakeAgent]) -> Any:
        queue = list(specs)

        def factory(_name: str, callback: Any, **_kwargs: Any) -> _FakeAgent:
            spec = queue.pop(0) if len(queue) > 1 else queue[0]
            agent = _FakeAgent(callback, **spec)
            attempts.append(agent)
            return agent

        return factory

    transient: list[_FakeAgent] = []
    code = await command.publish_operation_record(
        uri="ws://hub",
        actor="P/worker",
        fields=fields,
        token=None,
        ready_timeout=HANG_GUARD_SECONDS,
        result_timeout=0.1,
        json_output=False,
        agent_factory=scripted(
            [
                {
                    "reply": accepted,
                    "ready": True,
                    "close_code": 4009,
                    "close_reason": "name conflict",
                },
                {"reply": accepted, "ready": True},
            ],
            transient,
        ),
    )
    assert code == command.EXIT_ACCEPTED
    assert len(transient) == 2
    assert transient[0].sent == []
    assert transient[1].sent == [MessageType.OPERATION_RECORD]
    capsys.readouterr()

    reserved: list[_FakeAgent] = []
    code = await command.publish_operation_record(
        uri="ws://hub",
        actor="System",
        fields=fields,
        token=None,
        ready_timeout=HANG_GUARD_SECONDS,
        result_timeout=0.1,
        json_output=False,
        agent_factory=scripted(
            [
                {
                    "reply": accepted,
                    "ready": True,
                    "close_code": 4009,
                    "close_reason": "reserved identity",
                }
            ],
            reserved,
        ),
    )
    reserved_out = capsys.readouterr().out
    assert code == command.EXIT_NO_VERDICT
    assert len(reserved) == 1
    assert reserved[0].sent == []
    assert "reserved" in reserved_out and "code 4009" in reserved_out

    expired: list[_FakeAgent] = []
    code = await command.publish_operation_record(
        uri="ws://hub",
        actor="P/worker",
        fields=fields,
        token=None,
        ready_timeout=HUB_ANSWER_SECONDS,
        result_timeout=0.1,
        json_output=False,
        agent_factory=scripted(
            [
                {
                    "reply": accepted,
                    "ready": True,
                    "close_code": 4009,
                    "close_reason": "name conflict",
                },
                {"reply": None, "ready": False, "wait_delay": OUTLASTS_THE_GUARD_SECONDS},
            ],
            expired,
        ),
    )
    expired_out = capsys.readouterr().out
    assert code == command.EXIT_NO_VERDICT
    assert len(expired) == 2
    assert "code 4009" in expired_out
    assert "Could not reach hub" not in expired_out


def _intent_document(**changes: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "schema": INTENT_SCHEMA,
        "pre_state": "absent",
        "recovery_class": "reversible",
        "deadline": int(time.time()) + 3600,
        "budget": "not_applicable",
        "egress": [],
        "tool": {"name": "writer", "version": "1"},
        "arguments_sha256": SHA,
        "rule_generation": "prose-rules:2026-11-12T06:16:35Z",
        "required_assurance": "cooperative",
    }
    document.update(changes)
    return document


def test_declare_sends_an_intent_file_read_strictly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A valid file rides with the declaration; a malformed one exits five before connecting."""
    seen: list[dict[str, Any]] = []

    async def fake(*, fields: dict[str, Any], **_kwargs: Any) -> int:
        seen.append(fields)
        return 0

    monkeypatch.setattr(command, "publish_operation_record", fake)
    common = ["--task", "T1", "--name", "P/worker", "--operation-id", "op-1", "--epoch", "2"]
    target = ["--effect", "file", "--path", "a", "--sha256", SHA]
    good = _write(tmp_path / "intent.json", _intent_document())
    assert command._cmd_declare(_args("declare", *common, *target, "--intent", str(good))) == 0
    assert seen[0]["intent"] == json.loads(good.read_text(encoding="utf-8"))
    duplicate = tmp_path / "duplicate.json"
    duplicate.write_text('{"schema": "a", "schema": "b"}', encoding="utf-8")
    fractional = _write(tmp_path / "fractional.json", {"deadline": 1.5})
    listed = _write(tmp_path / "list.json", [_intent_document()])
    large = _write(tmp_path / "large.json", {"pad": "x" * (64 * 1024)})
    for bad in (duplicate, fractional, listed, large, tmp_path / "absent.json"):
        code = command._cmd_declare(_args("declare", *common, *target, "--intent", str(bad)))
        assert code == command.EXIT_UNREADABLE
        assert "cannot read the intent" in capsys.readouterr().out
    assert len(seen) == 1


async def test_a_live_hub_names_the_digest_of_the_intent_it_kept(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command prints the digest the hub journalled with the declaration."""
    store = EventStore(tmp_path / "hub.db")
    try:
        async with running_hub(SynapseHub(journal=store, acl_policy=_policy())) as (_hub, uri):
            worker = await connect_agent("P/worker", uri)
            try:
                await worker.agent.claim("T1", note="intent test")
                grant = await worker.recorder.wait_for(
                    lambda frame: frame.get("type") == MessageType.CLAIM_GRANTED
                )
            finally:
                await close_agents(worker)
            options: dict[str, Any] = {
                "uri": uri,
                "token": None,
                "ready_timeout": 3.0,
                "result_timeout": 3.0,
            }
            base = {
                "record": "declare",
                "task_id": "T1",
                "epoch": grant["epoch"],
                "effect": "file",
                "effect_target": {"path": "out.txt", "sha256": SHA},
                "intent": _intent_document(),
            }
            code = await command.publish_operation_record(
                actor="P/worker",
                fields={**base, "operation_id": "op-1"},
                json_output=False,
                **options,
            )
            assert code == command.EXIT_ACCEPTED
            text = capsys.readouterr().out
            code = await command.publish_operation_record(
                actor="P/worker",
                fields={**base, "operation_id": "op-2"},
                json_output=True,
                **options,
            )
            assert code == command.EXIT_ACCEPTED
            rendered = json.loads(capsys.readouterr().out)
        first, second = store.read_since(0, kinds=(EventKind.OPERATION_DECLARED,))
        assert f"intent sha256:{first.payload['intent_sha256']}" in text
        assert rendered["intent_sha256"] == second.payload["intent_sha256"]
    finally:
        store.close()


async def test_a_hub_that_drops_the_intent_is_reported_as_unsupported(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """An older hub accepts the declaration without the intent; the command says so."""
    accepted = {"type": MessageType.OPERATION_RECORD_RESULT, "status": "accepted", "seq": 4}
    fields = {
        "record": "declare",
        "task_id": "T",
        "operation_id": "op",
        "intent": _intent_document(),
    }
    for json_output in (False, True):
        code = await command.publish_operation_record(
            uri="ws://hub",
            actor="P/worker",
            fields=fields,
            token=None,
            ready_timeout=0.1,
            result_timeout=0.1,
            json_output=json_output,
            agent_factory=_factory(accepted, ready=True),
        )
        assert code == command.EXIT_UNSUPPORTED
    text, document = capsys.readouterr().out.split("\n", 1)
    assert "kept the declaration without its intent" in text
    assert "operation id op is used" in text
    assert json.loads(document)["reason"] == "intent_not_kept"


def _commits(repo: Path, object_format: str) -> tuple[str, str]:
    """Return the base and the tip of two commits in a throwaway repository."""
    arguments = ["git", "init", "-q", "-b", "main", str(repo)]
    if object_format == "sha256":
        arguments[3:3] = ["--object-format=sha256"]
    subprocess.run(arguments, check=True)
    for key, value in (("user.email", "t@example.com"), ("user.name", "Test")):
        subprocess.run(["git", "-C", str(repo), "config", key, value], check=True)
    note = repo / "note.txt"
    note.write_text("one\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "note.txt"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "one"], check=True)
    base = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    note.write_text("two\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-am", "two"], check=True)
    revision = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True
    ).strip()
    return base, revision


def _declare_publication(
    uri: str, epoch: int, revision: str, intent: Path, operation_id: str
) -> tuple[int, str]:
    """Run ``synapse operation declare`` on its own loop and return code and text."""
    args = _args(
        "declare",
        "--task",
        "T1",
        "--name",
        "P/worker",
        "--uri",
        uri,
        "--epoch",
        str(epoch),
        "--operation-id",
        operation_id,
        "--effect",
        "git_publication",
        "--repository",
        "origin",
        "--branch",
        "main",
        "--revision",
        revision,
        "--intent",
        str(intent),
        "--ready-timeout",
        "5",
        "--timeout",
        "5",
    )
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = command._cmd_declare(args)
    return code, buffer.getvalue()


async def _claimed_epoch(uri: str) -> int:
    """Claim ``T1`` as ``P/worker`` and return the epoch a later connection still holds."""
    worker = await connect_agent("P/worker", uri)
    try:
        await worker.agent.claim("T1", note="commit format")
        grant = await worker.recorder.wait_for(
            lambda frame: frame.get("type") == MessageType.CLAIM_GRANTED
        )
    finally:
        await close_agents(worker)
    return int(grant["epoch"])


@pytest.mark.parametrize("object_format", ["sha1", "sha256"])
async def test_either_object_format_declares_through_the_command(
    tmp_path: Path, object_format: str
) -> None:
    """Commit names from a real repository declare, and the row records the format."""
    base, revision = _commits(tmp_path / "repo", object_format)
    assert len(revision) == len(base) == (64 if object_format == "sha256" else 40)
    intent = _write(
        tmp_path / "intent.json",
        _intent_document(pre_state=base, changed_files=[{"path": "note.txt", "mode": "100644"}]),
    )
    store = EventStore(tmp_path / "hub.db")
    try:
        async with running_hub(SynapseHub(journal=store, acl_policy=_policy())) as (_hub, uri):
            epoch = await _claimed_epoch(uri)
            code, text = await asyncio.to_thread(
                _declare_publication, uri, epoch, revision, intent, f"op-{object_format}"
            )
        assert code == 0, text
        (row,) = store.read_since(0, kinds=(EventKind.OPERATION_DECLARED,))
        assert row.payload["revision"] == revision
        assert row.payload["intent"]["pre_state"] == base
        assert row.payload["object_format"] == object_format
    finally:
        store.close()


async def test_a_mixed_commit_length_is_refused(tmp_path: Path) -> None:
    """A 40-hex base with a 64-hex revision is refused and journals nothing."""
    base, _revision = _commits(tmp_path / "sha1", "sha1")
    _base, revision = _commits(tmp_path / "sha256", "sha256")
    intent = _write(
        tmp_path / "intent.json",
        _intent_document(pre_state=base, changed_files=[{"path": "note.txt", "mode": "100644"}]),
    )
    store = EventStore(tmp_path / "hub.db")
    try:
        async with running_hub(SynapseHub(journal=store, acl_policy=_policy())) as (_hub, uri):
            epoch = await _claimed_epoch(uri)
            code, text = await asyncio.to_thread(
                _declare_publication, uri, epoch, revision, intent, "op-mixed"
            )
        assert code == command.EXIT_REFUSED
        assert "different object formats" in text
        assert not store.read_since(0, kinds=(EventKind.OPERATION_DECLARED,))
    finally:
        store.close()


async def test_declare_accepts_chained_deployment_and_prestate_migration_targets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """CLI declares chained deployment and pre-state migration targets and refuses mixtures."""
    zeros = "0" * 64
    next_sha = "e" * 64
    store = EventStore(tmp_path / "hub.db")
    try:
        async with running_hub(SynapseHub(journal=store, acl_policy=_policy())) as (hub, uri):
            epoch = await _claimed_epoch(uri)
            common = ["--uri", uri, "--task", "T1", "--name", "P/worker", "--epoch", str(epoch)]

            mixed = _args(
                "declare",
                *common,
                "--operation-id",
                "op-mix",
                "--effect",
                "deployment",
                "--report",
                "/srv/app/health.json",
                "--chain",
                "/srv/app/generations",
                "--revision",
                "v1",
            )
            assert await asyncio.to_thread(command._cmd_declare, mixed) == command.EXIT_UNREADABLE
            assert "either --report or --chain" in capsys.readouterr().out

            incomplete = _args(
                "declare",
                *common,
                "--operation-id",
                "op-inc",
                "--effect",
                "deployment",
                "--chain",
                "/srv/app/generations",
                "--revision",
                "v1",
            )
            assert (
                await asyncio.to_thread(command._cmd_declare, incomplete) == command.EXIT_UNREADABLE
            )
            missing_out = capsys.readouterr().out
            assert "--start-record" in missing_out
            assert "--base-generation" in missing_out

            chained = _args(
                "declare",
                *common,
                "--operation-id",
                "op-chain",
                "--effect",
                "deployment",
                "--chain",
                "/srv/app/generations",
                "--start-record",
                "/srv/app/started.json",
                "--base-generation",
                "0",
                "--base-artefact-sha256",
                zeros,
                "--artefact-sha256",
                SHA,
                "--revision",
                "v2.0.0",
            )
            assert await asyncio.to_thread(command._cmd_declare, chained) == command.EXIT_ACCEPTED

            migration = _args(
                "declare",
                *common,
                "--operation-id",
                "op-mig-pre",
                "--effect",
                "migration",
                "--database",
                "/srv/app.db",
                "--migration",
                "0043",
                "--base-schema-sha256",
                SHA,
                "--schema-sha256",
                next_sha,
            )
            assert await asyncio.to_thread(command._cmd_declare, migration) == command.EXIT_ACCEPTED
            live_dep = hub.operation_records.target_of("op-chain")
            live_mig = hub.operation_records.target_of("op-mig-pre")
    finally:
        store.close()

    assert live_dep == {
        "chain": "/srv/app/generations",
        "start_record": "/srv/app/started.json",
        "base_generation": "0",
        "base_artefact_sha256": zeros,
        "artefact_sha256": SHA,
        "revision": "v2.0.0",
    }
    assert live_mig == {
        "database": "/srv/app.db",
        "migration": "0043",
        "base_schema_sha256": SHA,
        "schema_sha256": next_sha,
    }
