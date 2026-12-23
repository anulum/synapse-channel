# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — strict setup verification runtime tests

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import json
import os
import platform
import socket
import sqlite3
import stat
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import cast

import pytest

import synapse_channel.setup_verifier as setup_verifier
from hang_guard import HANG_GUARD_SECONDS
from home_redirect import redirect_home
from hub_e2e_helpers import close_agents, connect_agent
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.journal import EventKind
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.wake_capability import WAKE_PASSIVE
from synapse_channel.setup_contract import setup_schema
from synapse_channel.setup_verification import SetupVerificationError
from synapse_channel.setup_verifier import (
    CanaryEvidence,
    SystemdVerificationAdapter,
    VerificationAgent,
    VerificationProbeError,
    verify_setup,
    write_verification_receipt,
)
from synapse_channel.shell_integration import pid_is_live_process
from test_setup_verification import inspection, setup_documents

HUB_START_LIMIT = 60.0
"""Seconds a real hub process may take to serve; every wait ends as soon as it does."""


class RecordingAdapter:
    """Deterministic public adapter for transaction-state tests."""

    def __init__(self, *, failure: str | None = None) -> None:
        self.failure = failure
        self.restarted = False
        self.calls: list[str] = []

    def current_hub_pid(self, systemctl: str) -> int | None:
        """Report the simulated PID through the selected systemctl executable."""
        assert systemctl == "/usr/bin/true"
        self.calls.append("pid")
        return 9876 if self.restarted else 4321

    async def issue_canary(
        self,
        *,
        target: dict[str, str],
        canary_id: str,
        database: Path,
        timeout: float,
    ) -> CanaryEvidence:
        self.calls.append("canary")
        assert target["identity"] == "DEMO/codex-one"
        assert canary_id and database.name == "hub.db" and timeout == 10.0
        if self.failure in {"verification_canary_failed", "unknown_verification_failure"}:
            raise VerificationProbeError(self.failure)
        return CanaryEvidence(10, "a" * 64, 12, "b" * 64)

    def restart_hub(self, systemctl: str) -> None:
        """Record the requested restart or reproduce the selected failure."""
        assert systemctl == "/usr/bin/true"
        self.calls.append("restart")
        if self.failure == "verification_restart_failed":
            raise VerificationProbeError(self.failure)
        self.restarted = True

    async def prove_replay(
        self,
        *,
        target: dict[str, str],
        canary_id: str,
        database: Path,
        evidence: CanaryEvidence,
        old_pid: int,
        systemctl: str,
        timeout: float,
    ) -> int:
        self.calls.append("replay")
        assert target["project"] == "DEMO"
        assert canary_id and database.name == "hub.db"
        assert evidence.message_seq == 10 and old_pid == 4321
        assert systemctl == "/usr/bin/true" and timeout == 10.0
        if self.failure == "verification_replay_failed":
            raise VerificationProbeError(self.failure)
        return 9876


def inspection_runner(document: dict[str, object]) -> Callable[..., Awaitable[dict[str, object]]]:
    async def run(*_args: object, **kwargs: object) -> dict[str, object]:
        environment = kwargs["env"]
        assert isinstance(environment, dict)
        assert environment["SYN_PROJECT"] == "DEMO"
        assert environment["SYN_IDENTITY"] == "DEMO/codex-one"
        return document

    return run


def run_verification(
    tmp_path: Path,
    *,
    adapter: RecordingAdapter,
    inspection_document: dict[str, object] | None = None,
    probe: Callable[[int], bool] = lambda _pid: True,
    receipt: Path | None = None,
) -> dict[str, object]:
    if platform.system() != "Linux":
        pytest.skip("Linux/systemd-user verifier contract: docs/machine-readable-setup.md")
    _plan, _authorization, _receipt, verification_plan, verification_authorization = (
        setup_documents()
    )
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    return asyncio.run(
        verify_setup(
            verification_plan,
            verification_authorization,
            confirm_digest=cast(str, verification_plan["verification_plan_digest"]),
            protected_pids=(7777,),
            receipt_path=receipt,
            env={"HOME": str(home)},
            ledger_directory=tmp_path / "ledger",
            adapter=adapter,
            inspection_runner=inspection_runner(
                inspection(waiter="pass", hub_pid=9876)
                if inspection_document is None
                else inspection_document
            ),
            probe=probe,
            wall_clock=lambda: 201.0,
        )
    )


@pytest.mark.skipif(platform.system() == "Linux", reason="Native non-Linux refusal contract")
def test_verify_on_unsupported_host_is_inert(tmp_path: Path) -> None:
    _plan, _authorization, _receipt, plan, authorization = setup_documents()
    with pytest.raises(SetupVerificationError, match="application_platform_unsupported"):
        asyncio.run(
            verify_setup(
                plan,
                authorization,
                confirm_digest=cast(str, plan["verification_plan_digest"]),
                env={"HOME": str(tmp_path / "home")},
                ledger_directory=tmp_path / "ledger",
                receipt_path=tmp_path / "receipt.json",
                wall_clock=lambda: 201.0,
            )
        )
    assert list(tmp_path.iterdir()) == []


def test_verify_transaction_binds_all_evidence_and_is_schema_valid(tmp_path: Path) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    target = tmp_path / "verification.json"
    adapter = RecordingAdapter()
    receipt = run_verification(tmp_path, adapter=adapter, receipt=target)
    assert receipt["outcome"] == "verified"
    assert receipt["message_seq"] == 10
    assert receipt["hub_pid_before"] == 4321
    assert receipt["hub_pid_after"] == 9876
    assert receipt["failure_code"] is None
    assert adapter.calls == ["pid", "canary", "restart", "replay", "pid"]
    assert json.loads(target.read_text(encoding="utf-8")) == receipt
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    jsonschema.validate(receipt, setup_schema())


@pytest.mark.parametrize(
    "failure",
    [
        "verification_canary_failed",
        "verification_restart_failed",
        "verification_replay_failed",
    ],
)
def test_verify_transaction_records_failures_without_claiming_recovery(
    tmp_path: Path,
    failure: str,
) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    receipt = run_verification(tmp_path, adapter=RecordingAdapter(failure=failure))
    assert receipt["outcome"] == "failed"
    assert receipt["ledger_state"] == "failed"
    assert receipt["failure_code"] == failure
    assert any(item["status"] == "fail" for item in cast(list[dict[str, str]], receipt["checks"]))
    jsonschema.validate(receipt, setup_schema())


class _PreparedVerification:
    """Documents and directories one verifier refusal proof consumes."""

    def __init__(self, tmp_path: Path) -> None:
        documents = setup_documents()
        self.plan = documents[3]
        self.authorization = documents[4]
        self.env = {"HOME": str(tmp_path)}
        self.ledger = tmp_path / "ledger"
        self.runner = inspection_runner(inspection(waiter="pass", hub_pid=9876))
        self.digest = cast(str, self.plan["verification_plan_digest"])


@pytest.fixture
def prepared_verification(tmp_path: Path) -> _PreparedVerification:
    """Build the documents shared by the verifier refusal proofs."""
    return _PreparedVerification(tmp_path)


def _refuse(
    prepared: _PreparedVerification,
    confirm: str,
    *,
    adapter: RecordingAdapter | None = None,
    probe: Callable[[int], bool] | None = None,
) -> dict[str, object]:
    """Run one verification against the prepared documents."""

    def alive(_pid: int) -> bool:
        return True

    def wall_clock() -> float:
        return 201.0

    return asyncio.run(
        verify_setup(
            prepared.plan,
            prepared.authorization,
            confirm_digest=confirm,
            env=prepared.env,
            ledger_directory=prepared.ledger,
            adapter=adapter if adapter is not None else RecordingAdapter(),
            inspection_runner=prepared.runner,
            probe=probe if probe is not None else alive,
            wall_clock=wall_clock,
        )
    )


def test_verify_refuses_a_digest_mismatch(prepared_verification: _PreparedVerification) -> None:
    """A confirm digest that is not the plan digest is refused."""
    with pytest.raises(SetupVerificationError, match="digest_mismatch"):
        _refuse(prepared_verification, "a" * 64)


def test_verify_refuses_a_non_linux_platform(
    prepared_verification: _PreparedVerification,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verification runs only on Linux."""
    monkeypatch.setattr("synapse_channel.setup_verifier.platform.system", lambda: "Darwin")
    with pytest.raises(SetupVerificationError, match="application_platform_unsupported"):
        _refuse(prepared_verification, prepared_verification.digest)


def test_verify_refuses_a_changed_hub_pid(
    prepared_verification: _PreparedVerification,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A hub pid that is not the plan pid is refused on the one platform that verifies."""
    monkeypatch.setattr("synapse_channel.setup_verifier.platform.system", lambda: "Linux")
    adapter = RecordingAdapter()
    adapter.restarted = True
    with pytest.raises(SetupVerificationError, match="verification_target_changed"):
        _refuse(prepared_verification, prepared_verification.digest, adapter=adapter)


def test_verify_refuses_a_missing_protected_process(
    prepared_verification: _PreparedVerification,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A protected process that is not alive is refused on the one platform that verifies."""
    monkeypatch.setattr("synapse_channel.setup_verifier.platform.system", lambda: "Linux")

    def missing(_pid: int) -> bool:
        return False

    with pytest.raises(SetupVerificationError, match="verification_protected_process_missing"):
        _refuse(prepared_verification, prepared_verification.digest, probe=missing)


def test_verify_records_reinspection_and_late_process_failure(tmp_path: Path) -> None:
    not_ready = inspection(waiter="fail", hub_pid=9876)
    receipt = run_verification(
        tmp_path / "reinspect",
        adapter=RecordingAdapter(),
        inspection_document=not_ready,
    )
    assert receipt["failure_code"] == "verification_target_changed"

    probes = iter([True, True, True, False, False])

    def dies(_pid: int) -> bool:
        return next(probes, False)

    receipt = run_verification(
        tmp_path / "process",
        adapter=RecordingAdapter(),
        probe=dies,
    )
    assert receipt["failure_code"] == "verification_protected_process_missing"


def test_verification_authorization_is_single_use(tmp_path: Path) -> None:
    adapter = RecordingAdapter()
    first = run_verification(tmp_path, adapter=adapter)
    assert first["outcome"] == "verified"
    with pytest.raises(SetupVerificationError, match="verification_authorization_replayed"):
        run_verification(tmp_path, adapter=RecordingAdapter())


def test_verification_receipt_writer_refuses_unsafe_targets(tmp_path: Path) -> None:
    receipt: dict[str, object] = {"document_kind": "verification_receipt"}
    with pytest.raises(SetupVerificationError, match="verification_receipt_unavailable"):
        write_verification_receipt(tmp_path / "missing" / "receipt.json", receipt)
    regular = tmp_path / "regular"
    regular.write_text("old", encoding="utf-8")
    link = tmp_path / "link"
    link.symlink_to(regular)
    with pytest.raises(SetupVerificationError, match="verification_receipt_unavailable"):
        write_verification_receipt(link, receipt)

    output = tmp_path / "receipt.json"
    write_verification_receipt(output, receipt)
    write_verification_receipt(output, receipt)


class PidRunner:
    def __init__(self, pid: int) -> None:
        self.pid = pid
        self.fail_restart = False
        self.commands: list[list[str]] = []

    def __call__(
        self,
        args: list[str],
        *,
        capture_output: bool,
        text: bool,
        check: bool,
        timeout: float,
    ) -> subprocess.CompletedProcess[str]:
        assert capture_output and text and not check and timeout == 10.0
        self.commands.append(args)
        if "show" in args:
            return subprocess.CompletedProcess(args, 0, f"{self.pid}\n", "")
        return subprocess.CompletedProcess(args, 1 if self.fail_restart else 0, "", "")


def test_systemd_adapter_uses_fixed_commands_and_live_pid() -> None:
    runner = PidRunner(4321)
    adapter = SystemdVerificationAdapter(runner=runner, probe=lambda pid: pid == 4321)
    assert adapter.current_hub_pid("/usr/bin/systemctl") == 4321
    adapter.restart_hub("/usr/bin/systemctl")
    assert runner.commands[-1] == [
        "/usr/bin/systemctl",
        "--user",
        "restart",
        "--",
        "synapse-hub.service",
    ]
    runner.fail_restart = True
    with pytest.raises(VerificationProbeError, match="verification_restart_failed"):
        adapter.restart_hub("/usr/bin/systemctl")
    runner.pid = 1
    assert adapter.current_hub_pid("/usr/bin/systemctl") is None


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return cast(int, sock.getsockname()[1])


async def _await_listening(port: int, process: subprocess.Popen[bytes]) -> None:
    """Wait until the hub listens or exits; a loaded host needs many times an idle one's time."""
    deadline = time.monotonic() + HUB_START_LIMIT
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise ChildProcessError(f"disposable hub exited with {process.returncode}")
        try:
            _reader, writer = await asyncio.open_connection("127.0.0.1", port)
        except OSError:
            await asyncio.sleep(0.02)
            continue
        writer.close()
        await writer.wait_closed()
        return
    raise TimeoutError(f"disposable hub did not listen within {HUB_START_LIMIT:g} s")


async def _close_agent(agent: SynapseAgent, task: asyncio.Task[None]) -> None:
    agent.running = False
    if agent.connection is not None:
        await agent.connection.close()
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task


def _start_disposable_hub(
    *, port: int, database: Path, startup_delay: float = 0.0
) -> subprocess.Popen[bytes]:
    executable = Path(sys.executable).with_name("synapse")
    isolated_home = database.parent / "home"
    isolated_home.mkdir(mode=0o700, exist_ok=True)
    return subprocess.Popen(  # fixed local test executable and argv
        [
            sys.executable,
            "-c",
            "import os,sys,time; time.sleep(float(sys.argv[1])); "
            "os.execv(sys.argv[2], sys.argv[2:])",
            str(startup_delay),
            str(executable),
            "hub",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--db",
            str(database),
            "--insecure-plaintext-at-rest",
            "--identity-pins",
            "",
            # The replay case writes over 1 MiB of chat history within seconds on purpose;
            # the default durable-ingress quota would (correctly) refuse that flood.
            "--no-durable-ingress-quota",
        ],
        env=redirect_home(os.environ, isolated_home),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


async def _start_ready_disposable_hub(
    *,
    database: Path,
) -> tuple[int, subprocess.Popen[bytes]]:
    for _attempt in range(5):
        port = free_port()
        process = _start_disposable_hub(port=port, database=database)
        try:
            await _await_listening(port, process)
        except ChildProcessError:
            continue  # another process took the port between the probe and the bind
        except BaseException:
            _stop_process(process)
            raise
        return port, process
    raise RuntimeError("could not allocate an isolated disposable hub port")


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5.0)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=HANG_GUARD_SECONDS)


@pytest.mark.skipif(platform.system() != "Linux", reason="Requires Linux /proc process identity")
@pytest.mark.parametrize("startup_delay", [0.0, 0.25])
async def test_systemd_adapter_real_canary_consumption_and_restart_replay(
    tmp_path: Path,
    startup_delay: float,
) -> None:
    database = tmp_path / "hub.db"
    port, first_hub = await _start_ready_disposable_hub(database=database)
    uri = f"ws://127.0.0.1:{port}"
    target = {"uri": uri, "project": "DEMO", "identity": "DEMO/verified"}
    protected = subprocess.Popen(  # fixed interpreter and inert sleep script
        [sys.executable, "-c", "import time; time.sleep(60)"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        assert pid_is_live_process(protected.pid)
        waiter = SynapseAgent(
            "DEMO/verified-rx",
            uri=uri,
            verbose=False,
            mailbox=True,
            mailbox_for="DEMO/verified",
            wake_capability=WAKE_PASSIVE,
            machine_identity=False,
        )
        waiter_task = asyncio.create_task(waiter.connect())
        assert await waiter.wait_until_ready(HUB_START_LIMIT)
        pid_file = tmp_path / "main-pid"
        pid_file.write_text(str(first_hub.pid), encoding="ascii")
        restart_marker = tmp_path / "restart-requested"
        systemctl = tmp_path / "systemctl"
        systemctl.write_text(
            f"#!{sys.executable}\n"
            "import sys\n"
            "from pathlib import Path\n"
            "assert sys.stdin.buffer.read() == b''\n"
            "args = sys.argv[1:]\n"
            "show = ['--user', 'show', '--property=MainPID', '--value']\n"
            "unit = ['--', 'synapse-hub.service']\n"
            "if args == show + unit:\n"
            f"    print(Path({str(pid_file)!r}).read_text(encoding='ascii'))\n"
            "else:\n"
            "    assert args == ['--user', 'restart'] + unit\n"
            f"    Path({str(restart_marker)!r}).write_text('requested', encoding='ascii')\n",
            encoding="utf-8",
        )
        systemctl.chmod(0o700)
        adapter = SystemdVerificationAdapter(probe=pid_is_live_process)
        assert adapter.current_hub_pid(str(systemctl)) == first_hub.pid
        evidence = await adapter.issue_canary(
            target=target,
            canary_id="0123456789abcdef0123456789abcdef",
            database=database,
            timeout=HUB_START_LIMIT,
        )
        assert evidence.message_seq > 0
        writer = await connect_agent("DEMO/history-writer", uri)
        try:
            for index in range(80):
                await writer.agent.send_message(
                    MessageType.CHAT, target="DEMO/unrelated", payload=f"{index}:" + "x" * 16384
                )
            await writer.agent.send_message(
                MessageType.HISTORY_REQUEST,
                target="System",
                limit=1,
                history_target="DEMO/unrelated",
            )
            await writer.recorder.wait_for(
                lambda m: m.get("type") == MessageType.HISTORY_SNAPSHOT, timeout=HUB_START_LIMIT
            )
            with contextlib.closing(sqlite3.connect(database)) as connection, connection:
                size = connection.execute(
                    "SELECT sum(length(payload)) FROM events WHERE kind = ?", (EventKind.CHAT,)
                ).fetchone()[0]
            assert size > 1048576
        finally:
            await close_agents(writer)
        await _close_agent(waiter, waiter_task)
        adapter.restart_hub(str(systemctl))
        assert restart_marker.read_text(encoding="ascii") == "requested"
        old_pid = first_hub.pid
        _stop_process(first_hub)

        replay_hub = _start_disposable_hub(
            port=port, database=database, startup_delay=startup_delay
        )
        try:
            pid_file.write_text(str(replay_hub.pid), encoding="ascii")
            new_pid = await adapter.prove_replay(
                target=target,
                canary_id="0123456789abcdef0123456789abcdef",
                database=database,
                evidence=evidence,
                old_pid=old_pid,
                systemctl=str(systemctl),
                timeout=HUB_START_LIMIT,
            )
            assert new_pid == replay_hub.pid
            assert new_pid != old_pid
            assert pid_is_live_process(protected.pid)
        finally:
            _stop_process(replay_hub)
    finally:
        _stop_process(first_hub)
        _stop_process(protected)


def test_systemd_adapter_replay_refuses_unchanged_pid(tmp_path: Path) -> None:
    runner = PidRunner(4321)
    ticks = iter([0.0, 0.0, 2.0])

    async def no_sleep(_delay: float) -> None:
        return None

    adapter = SystemdVerificationAdapter(
        runner=runner,
        probe=lambda _pid: True,
        clock=lambda: next(ticks, 2.0),
        sleeper=no_sleep,
    )
    with pytest.raises(VerificationProbeError, match="verification_restart_failed"):
        asyncio.run(
            adapter.prove_replay(
                target={
                    "uri": "ws://127.0.0.1:1",
                    "project": "DEMO",
                    "identity": "DEMO/x",
                },
                canary_id="0" * 32,
                database=tmp_path / "missing.db",
                evidence=CanaryEvidence(1, "a" * 64, 2, "b" * 64),
                old_pid=4321,
                systemctl="/usr/bin/systemctl",
                timeout=1.0,
            )
        )


@pytest.mark.parametrize("cancel", [False, True])
@pytest.mark.skipif(platform.system() != "Linux", reason="Requires Linux /proc process identity")
async def test_replay_closed_listener_deadline_and_cancellation_reap_tasks(
    tmp_path: Path, cancel: bool
) -> None:
    before = asyncio.all_tasks()
    adapter = SystemdVerificationAdapter(runner=PidRunner(os.getpid()))
    operation = asyncio.create_task(
        adapter.prove_replay(
            target={
                "uri": f"ws://127.0.0.1:{free_port()}",
                "project": "DEMO",
                "identity": "DEMO/x",
            },
            canary_id="0" * 32,
            database=tmp_path / "unused.db",
            evidence=CanaryEvidence(1, "a" * 64, 2, "b" * 64),
            old_pid=1,
            systemctl="/usr/bin/systemctl",
            timeout=0.15,
        )
    )
    if cancel:
        await asyncio.sleep(0.05)
        operation.cancel()
        with pytest.raises(asyncio.CancelledError):
            await operation
    else:
        with pytest.raises(VerificationProbeError, match="verification_replay_failed"):
            await asyncio.wait_for(operation, timeout=1.0)
    assert asyncio.all_tasks() == before


class ScriptedAgent:
    """Small protocol double for public adapter refusal paths."""

    def __init__(
        self,
        _identity: str,
        handler: Callable[[dict[str, object]], Awaitable[None]],
        *,
        ready: bool,
        history: object = None,
        receipts: list[dict[str, object]] | None = None,
        **_kwargs: object,
    ) -> None:
        self.handler = handler
        self.ready = ready
        self.history = history
        self.receipts = [] if receipts is None else receipts
        self.running = True

    async def connect(self) -> None:
        await asyncio.sleep(3600)

    async def wait_until_ready(self, timeout: float = 5.0) -> bool:
        """Require a positive connection budget and return the configured outcome."""
        assert timeout > 0
        return self.ready

    async def send_message(self, *args: object, **kwargs: object) -> None:
        if args == (MessageType.HISTORY_REQUEST,):
            assert kwargs["limit"] == 1
            assert kwargs["history_target"] == "DEMO/x"
            await self.handler({"type": MessageType.HISTORY_SNAPSHOT, "history": self.history})
        for receipt in self.receipts:
            await self.handler(receipt)

    async def request_history(self, limit: int | None = 20) -> None:
        assert limit == 1000
        await self.handler({"type": MessageType.HISTORY_SNAPSHOT, "history": self.history})


def _scripted_factory(
    *,
    ready: bool,
    history: object = None,
    receipts: list[dict[str, object]] | None = None,
) -> Callable[..., VerificationAgent]:
    def factory(*args: object, **kwargs: object) -> VerificationAgent:
        return cast(
            VerificationAgent,
            ScriptedAgent(
                cast(str, args[0]),
                cast(Callable[[dict[str, object]], Awaitable[None]], args[1]),
                ready=ready,
                history=history,
                receipts=receipts,
                **kwargs,
            ),
        )

    return factory


def _event_database(
    path: Path,
    *,
    canary_id: str,
    chat_kind: str = EventKind.CHAT,
    chat_payload: object | None = None,
    ack_payload: object | None = None,
) -> None:
    expected_chat = {
        "target": "DEMO/x",
        "client_msg_id": f"setup-{canary_id}",
        "payload": f"synapse-setup-canary:{canary_id}",
    }
    expected_ack = {"identity": "DEMO/x", "through_seq": 1, "source": "ack"}
    with contextlib.closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE events (seq INTEGER, kind TEXT, payload TEXT)")
        connection.execute(
            "INSERT INTO events VALUES (1, ?, ?)",
            (chat_kind, json.dumps(expected_chat if chat_payload is None else chat_payload)),
        )
        if ack_payload is not False:
            connection.execute(
                "INSERT INTO events VALUES (2, ?, ?)",
                (
                    EventKind.MAILBOX_WATERMARK,
                    json.dumps(expected_ack if ack_payload is None else ack_payload),
                ),
            )


@pytest.mark.parametrize("payload", [7, "[1]", "{", "x" * 1_048_577])
def test_adapter_json_decoder_rejects_unbounded_or_non_object_payload(payload: object) -> None:
    with pytest.raises(VerificationProbeError, match="verification_replay_failed"):
        setup_verifier._json_object(payload)


def test_adapter_event_store_evidence_failures_are_bounded(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    canary_id = "0" * 32
    missing_chat = tmp_path / "missing-chat.db"
    with contextlib.closing(sqlite3.connect(missing_chat)) as connection, connection:
        connection.execute("CREATE TABLE events (seq INTEGER, kind TEXT, payload TEXT)")
    assert (
        setup_verifier._read_canary_evidence(
            missing_chat,
            target="DEMO/x",
            canary_id=canary_id,
            message_seq=1,
        )
        is None
    )

    cases = (
        ("wrong-kind.db", "wrong", None, None),
        ("wrong-chat.db", EventKind.CHAT, {"target": "DEMO/other"}, None),
        (
            "wrong-ack.db",
            EventKind.CHAT,
            None,
            {"identity": "DEMO/other", "through_seq": 1, "source": "ack"},
        ),
    )
    for name, kind, chat, ack in cases:
        path = tmp_path / name
        _event_database(
            path,
            canary_id=canary_id,
            chat_kind=kind,
            chat_payload=chat,
            ack_payload=ack,
        )
        if name == "wrong-ack.db":
            assert (
                setup_verifier._read_canary_evidence(
                    path,
                    target="DEMO/x",
                    canary_id=canary_id,
                    message_seq=1,
                )
                is None
            )
        else:
            with pytest.raises(VerificationProbeError, match="verification_replay_failed"):
                setup_verifier._read_canary_evidence(
                    path,
                    target="DEMO/x",
                    canary_id=canary_id,
                    message_seq=1,
                )

    no_table = tmp_path / "no-table.db"
    sqlite3.connect(no_table).close()
    with pytest.raises(VerificationProbeError, match="verification_replay_failed"):
        setup_verifier._read_canary_evidence(
            no_table,
            target="DEMO/x",
            canary_id=canary_id,
            message_seq=1,
        )
    for unsafe in (tmp_path / "absent.db", tmp_path):
        with pytest.raises(VerificationProbeError, match="verification_replay_failed"):
            setup_verifier._open_read_only_store(unsafe)

    class BadCheck:
        closed = False

        def execute(self, _sql: str) -> BadCheck:
            return self

        def fetchone(self) -> tuple[str]:
            return ("damaged",)

        def close(self) -> None:
            self.closed = True

    bad = BadCheck()
    regular = tmp_path / "regular.db"
    regular.touch()
    monkeypatch.setattr(
        "synapse_channel.setup_verifier.sqlite3.connect",
        lambda *_args, **_kwargs: bad,
    )
    with pytest.raises(VerificationProbeError, match="verification_replay_failed"):
        setup_verifier._open_read_only_store(regular)
    assert bad.closed

    class FailingCheck(BadCheck):
        def execute(self, _sql: str) -> BadCheck:
            raise sqlite3.DatabaseError("file is not a database")

    failing = FailingCheck()
    monkeypatch.setattr(
        "synapse_channel.setup_verifier.sqlite3.connect",
        lambda *_args, **_kwargs: failing,
    )
    with pytest.raises(VerificationProbeError, match="verification_replay_failed"):
        setup_verifier._open_read_only_store(regular)
    assert failing.closed


def test_reading_canary_evidence_closes_the_store_it_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The read-only event store is closed after every read, found or not."""
    database = tmp_path / "events.db"
    with contextlib.closing(sqlite3.connect(database)) as connection, connection:
        connection.execute("CREATE TABLE events (seq INTEGER, kind TEXT, payload TEXT)")
    opened: list[sqlite3.Connection] = []
    real_open = setup_verifier._open_read_only_store

    def tracked(path: Path) -> sqlite3.Connection:
        connection = real_open(path)
        opened.append(connection)
        return connection

    monkeypatch.setattr(setup_verifier, "_open_read_only_store", tracked)
    assert (
        setup_verifier._read_canary_evidence(
            database, target="DEMO/x", canary_id="0" * 32, message_seq=1
        )
        is None
    )
    [connection] = opened
    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        connection.execute("SELECT 1")


def test_adapter_command_and_canary_refusals_are_bounded(tmp_path: Path) -> None:
    def unavailable(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise OSError("unavailable")

    adapter = SystemdVerificationAdapter(runner=unavailable)
    with pytest.raises(VerificationProbeError, match="verification_restart_failed"):
        adapter.current_hub_pid("/usr/bin/systemctl")

    runner = PidRunner(4321)
    runner.pid = 4321
    runner_output = subprocess.CompletedProcess([], 0, "not-a-pid", "")
    unparsable = SystemdVerificationAdapter(runner=lambda *_args, **_kwargs: runner_output)
    assert unparsable.current_hub_pid("/usr/bin/systemctl") is None

    target = {"uri": "ws://127.0.0.1:1", "project": "DEMO", "identity": "DEMO/x"}
    captured: dict[str, object] = {}
    base_factory = _scripted_factory(ready=False)

    def capturing_factory(*args: object, **kwargs: object) -> VerificationAgent:
        captured.update(kwargs)
        return base_factory(*args, **kwargs)

    not_ready = SystemdVerificationAdapter(
        agent_factory=capturing_factory,
        token="existing-secret",
    )
    with pytest.raises(VerificationProbeError, match="verification_canary_failed"):
        asyncio.run(
            not_ready.issue_canary(
                target=target,
                canary_id="0" * 32,
                database=tmp_path / "missing.db",
                timeout=0.1,
            )
        )
    assert captured["token"] == "existing-secret"
    assert captured["machine_identity"] is False

    ticks = iter([0.0, 0.0, 2.0])

    async def no_sleep(_delay: float) -> None:
        return None

    timed_out = SystemdVerificationAdapter(
        agent_factory=_scripted_factory(
            ready=True,
            receipts=[{"type": MessageType.DELIVERY_RECEIPT, "delivered": False}],
        ),
        clock=lambda: next(ticks, 2.0),
        sleeper=no_sleep,
    )
    with pytest.raises(VerificationProbeError, match="verification_canary_failed"):
        asyncio.run(
            timed_out.issue_canary(
                target=target,
                canary_id="0" * 32,
                database=tmp_path / "missing.db",
                timeout=1.0,
            )
        )


def test_adapter_replay_refuses_bad_history_timeout_and_changed_evidence(tmp_path: Path) -> None:
    target = {"uri": "ws://127.0.0.1:1", "project": "DEMO", "identity": "DEMO/x"}
    evidence = CanaryEvidence(1, "a" * 64, 2, "b" * 64)
    runner = PidRunner(9876)

    for factory in (
        _scripted_factory(ready=False),
        _scripted_factory(ready=True, history="bad"),
        _scripted_factory(ready=True, history=[{}]),
    ):
        adapter = SystemdVerificationAdapter(
            runner=runner,
            agent_factory=factory,
            probe=lambda _pid: True,
        )
        with pytest.raises(VerificationProbeError, match="verification_replay_failed"):
            asyncio.run(
                adapter.prove_replay(
                    target=target,
                    canary_id="0" * 32,
                    database=tmp_path / "missing.db",
                    evidence=evidence,
                    old_pid=4321,
                    systemctl="/usr/bin/systemctl",
                    timeout=0.1,
                )
            )

    database = tmp_path / "events.db"
    _event_database(database, canary_id="0" * 32)
    adapter = SystemdVerificationAdapter(
        runner=runner,
        agent_factory=_scripted_factory(
            ready=True,
            history=[{"client_msg_id": f"setup-{'0' * 32}", "target": "DEMO/x"}],
        ),
        probe=lambda _pid: True,
    )
    with pytest.raises(VerificationProbeError, match="verification_replay_failed"):
        asyncio.run(
            adapter.prove_replay(
                target=target,
                canary_id="0" * 32,
                database=database,
                evidence=evidence,
                old_pid=4321,
                systemctl="/usr/bin/systemctl",
                timeout=1.0,
            )
        )


def test_replay_ignores_an_unrelated_frame_and_refuses_changed_evidence(tmp_path: Path) -> None:
    """A chat frame does not prove replay, and a changed digest refuses a match."""
    canary_id = "0" * 32
    database = tmp_path / "events.db"
    _event_database(database, canary_id=canary_id)
    stored = setup_verifier._read_canary_evidence(
        database,
        target="DEMO/x",
        canary_id=canary_id,
        message_seq=1,
    )
    assert stored is not None
    before = database.read_bytes()
    target = {"uri": "ws://127.0.0.1:1", "project": "DEMO", "identity": "DEMO/x"}
    delivered: list[str] = []
    script = ["chat", "snapshot"]

    class ReplayFrames(ScriptedAgent):
        """Replay a selected mix of unrelated frames and matching snapshots."""

        async def send_message(self, *args: object, **kwargs: object) -> None:
            assert args == (MessageType.HISTORY_REQUEST,)
            assert kwargs["limit"] == 1
            assert kwargs["history_target"] == "DEMO/x"
            if "chat" in script:
                await self.handler(
                    {
                        "type": MessageType.CHAT,
                        "history": [
                            {"client_msg_id": f"setup-{canary_id}", "target": "DEMO/x"},
                        ],
                    }
                )
                delivered.append("chat")
            if "snapshot" in script:
                await self.handler(
                    {
                        "type": MessageType.HISTORY_SNAPSHOT,
                        "history": [
                            {"client_msg_id": f"setup-{canary_id}", "target": "DEMO/x"},
                        ],
                    }
                )
                delivered.append("snapshot")

    def factory(
        identity: str, handler: Callable[[dict[str, object]], Awaitable[None]], **kwargs: object
    ) -> VerificationAgent:
        """Connect the scripted frames to the verification callback."""
        assert kwargs["uri"] == target["uri"]
        return ReplayFrames(identity, handler, ready=True)

    adapter = SystemdVerificationAdapter(
        runner=PidRunner(9876),
        agent_factory=factory,
        probe=lambda _pid: True,
    )
    changed = CanaryEvidence(
        stored.message_seq,
        "f" * 64,
        stored.ack_event_seq,
        stored.ack_digest,
    )
    assert changed != stored
    script[:] = ["chat"]
    with pytest.raises(VerificationProbeError, match="verification_replay_failed"):
        asyncio.run(
            adapter.prove_replay(
                target=target,
                canary_id=canary_id,
                database=database,
                evidence=stored,
                old_pid=4321,
                systemctl="/usr/bin/systemctl",
                # The same budget as the other cases: a loaded runner once spent
                # 0.3 s before the request was sent, so no frame was delivered.
                timeout=1.0,
            )
        )
    assert delivered == ["chat"]
    assert database.read_bytes() == before
    delivered.clear()
    script[:] = ["chat", "snapshot"]
    with pytest.raises(VerificationProbeError, match="verification_replay_failed"):
        asyncio.run(
            adapter.prove_replay(
                target=target,
                canary_id=canary_id,
                database=database,
                evidence=changed,
                old_pid=4321,
                systemctl="/usr/bin/systemctl",
                timeout=1.0,
            )
        )
    assert delivered == ["chat", "snapshot"]
    assert database.read_bytes() == before
    delivered.clear()
    accepted = asyncio.run(
        adapter.prove_replay(
            target=target,
            canary_id=canary_id,
            database=database,
            evidence=stored,
            old_pid=4321,
            systemctl="/usr/bin/systemctl",
            timeout=HANG_GUARD_SECONDS,
        )
    )
    assert accepted == 9876
    assert delivered == ["chat", "snapshot"]
    assert database.read_bytes() == before


def _prepared_verification(tmp_path: Path) -> tuple[dict[str, object], dict[str, object], Path]:
    """Return a verification plan, its authorization, and a prepared home."""
    _plan, _authorization, _receipt, verification_plan, verification_authorization = (
        setup_documents()
    )
    home = tmp_path / "home"
    home.mkdir()
    return verification_plan, verification_authorization, home


def _refuse_verification(
    verification_plan: dict[str, object],
    verification_authorization: dict[str, object],
    *,
    home: Path,
    ledger_directory: Path,
    wall_clock: Callable[[], float],
    env_home: str | None = None,
) -> None:
    """Run one verification that the caller expects to refuse."""
    asyncio.run(
        verify_setup(
            verification_plan,
            verification_authorization,
            confirm_digest=cast(str, verification_plan["verification_plan_digest"]),
            env={"HOME": str(home) if env_home is None else env_home},
            ledger_directory=ledger_directory,
            adapter=RecordingAdapter(),
            inspection_runner=inspection_runner(inspection(waiter="pass", hub_pid=9876)),
            probe=lambda _pid: True,
            wall_clock=wall_clock,
        )
    )


@pytest.mark.skipif(platform.system() != "Linux", reason="Requires Linux setup verification")
def test_verify_refuses_a_clock_that_is_not_a_finite_instant(tmp_path: Path) -> None:
    """A non-finite or negative clock refuses the verification target."""
    plan, authorization, home = _prepared_verification(tmp_path)
    for clock in (lambda: float("nan"), lambda: -1.0):
        with pytest.raises(SetupVerificationError, match="verification_target_changed"):
            _refuse_verification(
                plan,
                authorization,
                home=home,
                ledger_directory=tmp_path / "ledger",
                wall_clock=clock,
            )


@pytest.mark.skipif(platform.system() != "Linux", reason="Requires Linux setup verification")
def test_verify_refuses_a_relative_home(tmp_path: Path) -> None:
    """A relative home directory refuses the verification target."""
    plan, authorization, home = _prepared_verification(tmp_path)
    with pytest.raises(SetupVerificationError, match="verification_target_changed"):
        _refuse_verification(
            plan,
            authorization,
            home=home,
            ledger_directory=tmp_path / "ledger",
            wall_clock=lambda: 201.0,
            env_home="relative",
        )


@pytest.mark.skipif(platform.system() != "Linux", reason="Requires Linux setup verification")
def test_verify_refuses_a_lock_that_is_not_a_regular_file(tmp_path: Path) -> None:
    """A symlink or fifo in place of the verification lock is refused."""
    plan, authorization, home = _prepared_verification(tmp_path)
    ledger = tmp_path / "lock-ledger"
    ledger.mkdir(mode=0o700)
    victim = tmp_path / "victim"
    victim.touch()
    (ledger / "setup-verify.lock").symlink_to(victim)
    with pytest.raises(SetupVerificationError, match="verification_lock_unavailable"):
        _refuse_verification(
            plan,
            authorization,
            home=home,
            ledger_directory=ledger,
            wall_clock=lambda: 201.0,
        )

    fifo_ledger = tmp_path / "fifo-lock"
    fifo_ledger.mkdir(mode=0o700)
    os.mkfifo(fifo_ledger / "setup-verify.lock", 0o600)
    with pytest.raises(SetupVerificationError, match="verification_lock_unavailable"):
        _refuse_verification(
            plan,
            authorization,
            home=home,
            ledger_directory=fifo_ledger,
            wall_clock=lambda: 201.0,
        )


@pytest.mark.skipif(platform.system() != "Linux", reason="Requires Linux setup verification")
def test_verify_refuses_a_receipt_that_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A receipt that cannot be created is returned to the caller unwritten."""
    receipt = tmp_path / "receipt.json"
    monkeypatch.setattr(
        "synapse_channel.setup_verifier.tempfile.mkstemp",
        lambda **_kwargs: (_ for _ in ()).throw(OSError("unavailable")),
    )
    carried: dict[str, object] = {"outcome": "failed"}
    with pytest.raises(SetupVerificationError, match="verification_receipt_unavailable") as error:
        write_verification_receipt(receipt, carried)
    assert error.value.receipt is carried


@pytest.mark.skipif(platform.system() != "Linux", reason="Requires Linux setup verification")
def test_verify_covers_default_construction_unknown_failure_and_failure_clock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _plan, _authorization, _receipt, verification_plan, verification_authorization = (
        setup_documents()
    )
    monkeypatch.setattr(
        setup_verifier,
        "SystemdVerificationAdapter",
        lambda **_kwargs: RecordingAdapter(failure="unknown_verification_failure"),
    )
    clocks = iter([201.0, float("nan")])
    receipt = asyncio.run(
        verify_setup(
            verification_plan,
            verification_authorization,
            confirm_digest=cast(str, verification_plan["verification_plan_digest"]),
            env={"HOME": str(tmp_path), "XDG_STATE_HOME": str(tmp_path / "state")},
            adapter=None,
            inspection_runner=inspection_runner(inspection(waiter="pass", hub_pid=9876)),
            probe=lambda _pid: True,
            wall_clock=lambda: next(clocks),
        )
    )
    assert receipt["failure_code"] == "verification_replay_failed"
    checks = cast(list[dict[str, str]], receipt["checks"])
    assert checks[2]["status"] == "fail"
    assert receipt["completed_at"] == 201
    assert all(
        item["status"] == "not_run"
        for item in setup_verifier._check_rows("unknown_verification_failure")
    )


def test_adapter_canary_skips_invalid_receipts_and_waits_for_durable_ack(tmp_path: Path) -> None:
    canary_id = "0" * 32
    target = {"uri": "ws://127.0.0.1:1", "project": "DEMO", "identity": "DEMO/x"}
    database = tmp_path / "events.db"
    _event_database(database, canary_id=canary_id)
    adapter = SystemdVerificationAdapter(
        agent_factory=_scripted_factory(
            ready=True,
            receipts=[
                {
                    "type": MessageType.DELIVERY_RECEIPT,
                    "client_msg_id": f"setup-{canary_id}",
                    "delivered": False,
                    "message_seq": "bad",
                },
                {
                    "type": MessageType.DELIVERY_RECEIPT,
                    "client_msg_id": f"setup-{canary_id}",
                    "delivered": True,
                    "message_seq": 1,
                },
            ],
        )
    )
    evidence = asyncio.run(
        adapter.issue_canary(
            target=target,
            canary_id=canary_id,
            database=database,
            timeout=HANG_GUARD_SECONDS,
        )
    )
    assert evidence.message_seq == 1

    empty = tmp_path / "empty.db"
    with contextlib.closing(sqlite3.connect(empty)) as connection, connection:
        connection.execute("CREATE TABLE events (seq INTEGER, kind TEXT, payload TEXT)")
    ticks = iter([0.0, 0.0, 2.0])

    async def no_sleep(_delay: float) -> None:
        return None

    adapter = SystemdVerificationAdapter(
        agent_factory=_scripted_factory(
            ready=True,
            receipts=[
                {
                    "type": MessageType.DELIVERY_RECEIPT,
                    "client_msg_id": f"setup-{canary_id}",
                    "delivered": True,
                    "message_seq": 1,
                }
            ],
        ),
        clock=lambda: next(ticks, 2.0),
        sleeper=no_sleep,
    )
    with pytest.raises(VerificationProbeError, match="verification_canary_failed"):
        asyncio.run(
            adapter.issue_canary(
                target=target,
                canary_id=canary_id,
                database=empty,
                timeout=1.0,
            )
        )


def test_verification_host_lock_refuses_contention(tmp_path: Path) -> None:
    directory = tmp_path / "ledger"
    directory.mkdir()
    lock_path = directory / "setup-verify.lock"
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(SetupVerificationError, match="verification_lock_unavailable"):
            with setup_verifier._host_lock(directory):
                pass
    finally:
        os.close(descriptor)


def test_verify_malformed_reinspection_and_true_late_process_loss(tmp_path: Path) -> None:
    malformed = {**inspection(waiter="pass", hub_pid=9876), "checks": "bad"}
    receipt = run_verification(
        tmp_path / "generation",
        adapter=RecordingAdapter(),
        inspection_document=malformed,
    )
    assert receipt["failure_code"] == "verification_target_changed"

    probes = iter([True, True, True, True, True, False, False])
    receipt = run_verification(
        tmp_path / "late-process",
        adapter=RecordingAdapter(),
        probe=lambda _pid: next(probes, False),
    )
    assert receipt["failure_code"] == "verification_protected_process_missing"
