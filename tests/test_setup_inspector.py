# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — read-only setup inspector tests

from __future__ import annotations

import asyncio
import json
import shutil
from collections.abc import Awaitable
from functools import partial
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any

import pytest

from hub_e2e_helpers import connect_agent, running_hub
from synapse_channel.cli import main
from synapse_channel.cli_query_transport import _query_hub
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.diagnostics import Diagnosis
from synapse_channel.core import process_launch
from synapse_channel.core.protocol import MessageType
from synapse_channel.setup_contract import setup_schema
from synapse_channel.setup_inspector import (
    PlatformSnapshot,
    current_platform,
    inspect_setup,
    systemd_user_hub_pid,
    systemd_user_manager_available,
)
from synapse_channel.setup_profiles import get_setup_profile


def _which(name: str) -> str | None:
    return {"synapse": "/opt/synapse/bin/synapse", "systemctl": "/usr/bin/systemctl"}.get(name)


async def _healthy_diagnose(**_kwargs: Any) -> tuple[int, list[str], list[Diagnosis]]:
    return (
        0,
        [],
        [
            Diagnosis("identity", "pass", "Identity resolves."),
            Diagnosis("hub", "pass", "Hub answers."),
            Diagnosis("waiter", "pass", "Waiter is live."),
        ],
    )


@pytest.mark.asyncio
async def test_inspection_is_ready_deterministic_and_schema_valid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both inspections issue the bounded read-only queries and report the same PID."""
    jsonschema = pytest.importorskip("jsonschema")
    profile = get_setup_profile("local-single-user")
    assert profile is not None

    commands: list[list[str]] = []

    def read_service(argv: list[str], **options: object) -> CompletedProcess[str]:
        """Record the exact query and return a successful systemd response."""
        assert options == {
            "timeout": 2.0,
            "text": True,
            "stdout": process_launch.PIPE,
            "stderr": process_launch.PIPE,
        }
        commands.append(argv)
        return CompletedProcess(argv, 0, stdout="4321\n")

    monkeypatch.setattr("synapse_channel.setup_inspector.process_launch.run", read_service)

    async def inspect() -> dict[str, object]:
        return await inspect_setup(
            profile,
            uri="ws://localhost:8876",
            project="DEMO",
            agent_id="codex-1",
            env={},
            executable_probe=_which,
            platform_probe=lambda: PlatformSnapshot("Linux", "6.8", "x86_64"),
            diagnose_runner=_healthy_diagnose,
        )

    first = await inspect()
    second = await inspect()

    assert (
        commands
        == [
            ["/usr/bin/systemctl", "--user", "show-environment"],
            [
                "/usr/bin/systemctl",
                "--user",
                "show",
                "--property=MainPID",
                "--value",
                "--",
                "synapse-hub.service",
            ],
        ]
        * 2
    )
    assert first == second
    assert first["ready"] is True
    assert first["read_only"] is True
    assert first["target"] == {
        "uri": "ws://localhost:8876",
        "project": "DEMO",
        "identity": "DEMO/claude-codex-1",
    }
    checks = first["checks"]
    assert isinstance(checks, list)
    service_manager = next(check for check in checks if check["id"] == "service_manager")
    service_value = service_manager["value"]
    assert isinstance(service_value, dict)
    assert service_value["hub_pid"] == 4321
    jsonschema.validate(first, setup_schema())


@pytest.mark.asyncio
async def test_probe_failure_is_bounded_and_never_echoes_secret() -> None:
    async def fail(**_kwargs: Any) -> tuple[int, list[str], list[Diagnosis]]:
        raise RuntimeError("Bearer super-secret")

    profile = get_setup_profile("local-single-user")
    assert profile is not None
    document = await inspect_setup(
        profile,
        uri="ws://localhost:8876",
        project="DEMO",
        agent_id="codex-1",
        env={"SYNAPSE_TOKEN": "super-secret"},
        executable_probe=_which,
        platform_probe=lambda: PlatformSnapshot("Linux", "6.8", "x86_64"),
        service_manager_probe=lambda _executable: True,
        hub_service_pid_probe=lambda _executable: None,
        diagnose_runner=fail,
    )

    assert document["ready"] is False
    assert "super-secret" not in str(document)
    checks = document["checks"]
    assert isinstance(checks, list)
    by_id = {check["id"]: check for check in checks}
    assert by_id["hub"]["status"] == "unavailable"
    assert by_id["waiter"]["status"] == "unavailable"


def test_diagnose_runner_shape_remains_awaitable() -> None:
    result = _healthy_diagnose()
    assert isinstance(result, Awaitable)
    result.close()


def test_current_platform_returns_nonempty_standard_library_facts() -> None:
    snapshot = current_platform()
    assert snapshot.system
    assert snapshot.release
    assert snapshot.machine


def test_unlaunchable_service_probe_never_reports_a_hub_pid(tmp_path: Path) -> None:
    """A missing executable or a directory in its place must not yield service evidence."""
    program = tmp_path / "systemctl"
    assert systemd_user_manager_available(str(program)) is False
    assert systemd_user_hub_pid(str(program)) is None
    assert not program.exists()

    program.mkdir()
    assert systemd_user_manager_available(str(program)) is False
    assert systemd_user_hub_pid(str(program)) is None
    assert list(program.iterdir()) == []


@pytest.mark.asyncio
async def test_live_inspection_separates_missing_tools_from_hub_reachability(
    tmp_path: Path,
) -> None:
    """An empty executable search path leaves the live hub and waiter verdicts intact."""
    profile = get_setup_profile("local-single-user")
    assert profile is not None
    tools = tmp_path / "bin"
    tools.mkdir()
    async with running_hub() as (_, uri):
        waiter = await connect_agent("CHECK/claude-probe-rx", uri)
        try:
            report = await inspect_setup(
                profile,
                uri=uri,
                project="CHECK",
                agent_id="probe",
                env={"HOME": str(tmp_path), "SYN_HOME": str(tmp_path)},
                executable_probe=partial(shutil.which, path=str(tools)),
            )
        finally:
            await waiter.close()

    assert report["read_only"] is True
    assert report["ready"] is False
    checks = report["checks"]
    assert isinstance(checks, list)
    by_id = {check["id"]: check for check in checks}
    assert by_id["hub"]["status"] == by_id["waiter"]["status"] == "pass"
    assert by_id["executable"]["status"] == "fail"
    assert by_id["executable"]["required"] is True
    manager = by_id["service_manager"]
    assert manager["required"] is False
    assert manager["status"] == "unavailable"
    assert manager["value"] == {"kind": "systemd-user", "executable": "", "hub_pid": 0}
    assert list(tools.iterdir()) == []


@pytest.mark.asyncio
async def test_malformed_hub_address_preserves_local_inspection(tmp_path: Path) -> None:
    """A URI parsing failure leaves the independent local facts in the report."""
    profile = get_setup_profile("local-single-user")
    assert profile is not None
    report = await inspect_setup(
        profile,
        uri="ws://[::1",
        project="CHECK",
        agent_id="probe",
        env={"HOME": str(tmp_path), "SYN_HOME": str(tmp_path)},
        executable_probe=partial(shutil.which, path=str(tmp_path)),
    )
    assert report["ready"] is False
    checks = report["checks"]
    assert isinstance(checks, list)
    by_id = {check["id"]: check for check in checks}
    assert by_id["package"]["status"] == by_id["python"]["status"] == "pass"
    for name in ("identity", "hub", "waiter"):
        assert by_id[name]["status"] == "unavailable"
        assert by_id[name]["required"] is True


def test_systemd_probe_reports_success_nonzero_and_execution_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "synapse_channel.setup_inspector.process_launch.run",
        lambda *_args, **_kwargs: CompletedProcess([], 0),
    )
    assert systemd_user_manager_available("/usr/bin/systemctl") is True
    monkeypatch.setattr(
        "synapse_channel.setup_inspector.process_launch.run",
        lambda *_args, **_kwargs: CompletedProcess([], 1),
    )
    assert systemd_user_manager_available("/usr/bin/systemctl") is False

    def unavailable(*_args: Any, **_kwargs: Any) -> CompletedProcess[str]:
        raise OSError("not executable")

    monkeypatch.setattr("synapse_channel.setup_inspector.process_launch.run", unavailable)
    assert systemd_user_manager_available("/usr/bin/systemctl") is False


def test_systemd_hub_pid_probe_requires_a_successful_positive_pid(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "synapse_channel.setup_inspector.process_launch.run",
        lambda *_args, **_kwargs: CompletedProcess([], 0, stdout="4321\n"),
    )
    assert systemd_user_hub_pid("/usr/bin/systemctl") == 4321
    monkeypatch.setattr(
        "synapse_channel.setup_inspector.process_launch.run",
        lambda *_args, **_kwargs: CompletedProcess([], 1, stdout="4321\n"),
    )
    assert systemd_user_hub_pid("/usr/bin/systemctl") is None
    monkeypatch.setattr(
        "synapse_channel.setup_inspector.process_launch.run",
        lambda *_args, **_kwargs: CompletedProcess([], 0, stdout="0\n"),
    )
    assert systemd_user_hub_pid("/usr/bin/systemctl") is None
    monkeypatch.setattr(
        "synapse_channel.setup_inspector.process_launch.run",
        lambda *_args, **_kwargs: CompletedProcess([], 0, stdout="invalid\n"),
    )
    assert systemd_user_hub_pid("/usr/bin/systemctl") is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("agent_id", "with_waiter", "refused"),
    [("probe", True, False), ("probe", False, False), ("CHECK/probe", False, True)],
)
async def test_setup_inspect_emits_one_json_document_with_a_live_hub(
    agent_id: str,
    with_waiter: bool,
    refused: bool,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Inspection reserves stdout for a document on success and on probe failures."""
    monkeypatch.setenv("SYN_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.delenv("SYNAPSE_TOKEN", raising=False)
    async with running_hub() as (_, uri):
        waiter = await connect_agent("CHECK/claude-probe-rx", uri) if with_waiter else None
        try:
            code = await asyncio.to_thread(
                main,
                [
                    "setup",
                    "inspect",
                    "--profile",
                    "local-single-user",
                    "--uri",
                    uri,
                    "--project",
                    "CHECK",
                    "--id",
                    agent_id,
                    "--json",
                ],
            )
        finally:
            if waiter is not None:
                await waiter.close()

    captured = capsys.readouterr()
    document = json.loads(captured.out)
    assert document["document_kind"] == "inspection"
    assert document["ready"] is with_waiter
    assert code == (0 if with_waiter else 1)
    assert ("not a valid agent identifier" in captured.err) is refused


@pytest.mark.asyncio
async def test_roster_connection_close_uses_the_selected_diagnostic_sink(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Route an actual socket close between registration and the roster request."""
    diagnostics: list[str] = []
    snapshots: list[object] = []

    async def close_before_request(agent: SynapseAgent) -> None:
        """Close the real connection, then let the normal write raise ConnectionClosed."""
        connection = agent.connection
        assert connection is not None
        await connection.close()
        await connection.send(json.dumps({"type": MessageType.WHO_REQUEST}))

    async with running_hub() as (_, uri):
        status = await _query_hub(
            uri=uri,
            name="CHECK/close-probe",
            token=None,
            response_type=MessageType.WHO_SNAPSHOT,
            request=close_before_request,
            render=snapshots.append,
            report_connect_failure=diagnostics.append,
        )

    assert status == 1
    assert snapshots == []
    assert len(diagnostics) == 1
    assert diagnostics[0].startswith("[CHECK/close-probe] ")
    assert capsys.readouterr().out == ""
