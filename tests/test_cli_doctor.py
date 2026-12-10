# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the `synapse doctor` CLI command

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast
from unittest.mock import Mock

import pytest

from _platform_caps import requires_sealed_launch
from _portable_exec import install_posix_tool
from cli_e2e_helpers import run_cli
from hub_e2e_helpers import close_agents, connect_agent, free_port, running_hub
from synapse_channel import cli, cli_doctor
from synapse_channel.client.diagnostics import Diagnosis
from synapse_channel.core.hub import SynapseHub

# --- parser ------------------------------------------------------------------


def test_parser_doctor_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    # SYNAPSE_URI overrides the default hub address; this test reads the built-in one.
    monkeypatch.delenv("SYNAPSE_URI", raising=False)
    args = cli.build_parser().parse_args(["doctor"])
    assert args.func is cli_doctor._cmd_doctor
    assert args.uri.endswith(":8876")
    assert args.project is None
    assert args.id is None
    assert args.send_name is None


def test_parser_doctor_has_token_file_companion() -> None:
    args = cli.build_parser().parse_args(["doctor", "--token-file", "/tmp/tok"])
    assert args.token_file == "/tmp/tok"


def test_parser_accepts_mcp_config_trust_flags() -> None:
    args = cli.build_parser().parse_args(
        [
            "doctor",
            "--mcp-config",
            "/operator/mcp.json",
            "--mcp-config-trust-bundle",
            "/operator/trust.json",
            "--allow-repo-mcp-config",
        ]
    )
    assert args.mcp_config == "/operator/mcp.json"
    assert args.mcp_config_trust_bundle == "/operator/trust.json"
    assert args.allow_repo_mcp_config is True


@pytest.mark.parametrize(
    "flag_args",
    [
        ["--mcp-config-trust-bundle", "/operator/trust.json"],
        ["--allow-repo-mcp-config"],
    ],
)
def test_doctor_mcp_dependent_flags_require_config(
    flag_args: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    """Dependent MCP flags exit 2 and never start diagnostics."""
    args = cli.build_parser().parse_args(["doctor", *flag_args])
    diagnose = Mock()

    assert cli_doctor._cmd_doctor(args, diagnose_runner=cast(Any, diagnose)) == 2
    diagnose.assert_not_called()
    assert "requires --mcp-config" in capsys.readouterr().err


def test_parser_doctor_fix_flags() -> None:
    args = cli.build_parser().parse_args(
        ["doctor", "--fix", "--install-user-services", "--identity", "repo/ux"]
    )
    assert args.fix is True
    assert args.install_user_services is True
    assert args.identity == "repo/ux"


def test_parser_accepts_doctor_federation_flags() -> None:
    args = cli.build_parser().parse_args(
        [
            "doctor",
            "--federation-peer",
            "alpha=ws://peer-a",
            "--federation-cursor",
            "alpha=42",
            "--federation-path",
            "alpha=tls-passthrough",
            "--federation-store",
            "/tmp/federation.json",
            "--federation-token",
            "secret",
            "--federation-skew-warn-seconds",
            "2.5",
            "--federation-cert-warn-days",
            "14",
        ]
    )
    assert args.federation_peer == ["alpha=ws://peer-a"]
    assert args.federation_cursor == ["alpha=42"]
    assert args.federation_path == ["alpha=tls-passthrough"]
    assert args.federation_store == "/tmp/federation.json"
    assert args.federation_token == "secret"
    assert args.federation_skew_warn_seconds == 2.5
    assert args.federation_cert_warn_days == 14


# --- _diagnose logic ---------------------------------------------------------


async def test_diagnose_reachable_with_waiter_passes() -> None:
    async with running_hub(SynapseHub()) as (_, uri):
        waiter = await connect_agent("demorepo-rx", uri)
        try:
            code, lines, _ = await cli_doctor._diagnose(
                feed_tail_reader=lambda _env: [],
                cursor_names_reader=lambda _env: [],
                uri=uri,
                project="demorepo",
                agent_id=None,
                token=None,
            )
        finally:
            await close_agents(waiter)
    text = "\n".join(lines)
    assert "[ok] hub:" in text
    assert "[ok] waiter:" in text
    assert "[ok] deaf-agents:" in text
    assert "demorepo-doctor" not in text
    assert code == 0


async def test_diagnose_reachable_without_waiter_warns() -> None:
    async with running_hub(SynapseHub()) as (_, uri):
        code, lines, _ = await cli_doctor._diagnose(
            feed_tail_reader=lambda _env: [],
            cursor_names_reader=lambda _env: [],
            uri=uri,
            project="demorepo",
            agent_id=None,
            token=None,
        )
    text = "\n".join(lines)
    assert "no waiter 'demorepo-rx'" in text
    assert code == 0  # a missing waiter warns but does not fail


async def test_diagnose_unreachable_fails() -> None:
    code, lines, diagnoses = await cli_doctor._diagnose(
        feed_tail_reader=lambda _env: [],
        cursor_names_reader=lambda _env: [],
        uri=f"ws://127.0.0.1:{free_port()}",
        project="demorepo",
        agent_id=None,
        token=None,
        ready_timeout=0.1,
    )
    text = "\n".join(lines)
    assert "did not answer" in text
    assert "[warn] waiter:" in text  # unreachable also blocks the waiter check
    assert code == 1
    assert [d.check for d in diagnoses if d.status == "fail"] == ["hub"]


async def test_a2a_policy_includes_webhook_redirect_credential_boundary() -> None:
    async def no_roster(**_: Any) -> list[str]:
        return []

    code, lines, diagnoses = await cli_doctor._diagnose(
        feed_tail_reader=lambda _env: [],
        cursor_names_reader=lambda _env: [],
        uri="ws://127.0.0.1:8876",
        project="demorepo",
        agent_id=None,
        token=None,
        roster_probe=no_roster,
        a2a_policy=True,
    )

    assert code == 0
    assert "a2a_webhook_redirect_policy" in {diagnosis.check for diagnosis in diagnoses}
    assert any("sensitive headers stay on exact origin" in line for line in lines)


async def test_diagnose_flags_off_loopback_without_token_and_disk_pressure(
    tmp_path: Path,
) -> None:
    async def no_roster(**_: Any) -> list[str] | None:
        return []

    code, lines, _ = await cli_doctor._diagnose(
        feed_tail_reader=lambda _env: [],
        cursor_names_reader=lambda _env: [],
        uri="ws://10.0.0.5:8876",
        project="demorepo",
        agent_id=None,
        token=None,
        roster_probe=no_roster,
        disk_path=tmp_path,
        disk_warn_used_percent=0.0,
        disk_warn_free_mib=1,
    )
    assert code == 0
    assert any("off loopback with no token" in line for line in lines)
    assert any("[warn] disk:" in line for line in lines)
    # Path display may use native separators or a resolved form; match on the
    # path stem that is unique to this fixture.
    assert any(
        str(tmp_path) in line or tmp_path.as_posix() in line or tmp_path.name in line
        for line in lines
        if "disk" in line
    )


async def test_diagnose_warns_on_hyphen_send_identity() -> None:
    async with running_hub(SynapseHub()) as (_, uri):
        _, lines, _ = await cli_doctor._diagnose(
            feed_tail_reader=lambda _env: [],
            cursor_names_reader=lambda _env: [],
            uri=uri,
            project="demorepo",
            agent_id=None,
            token=None,
            send_name="demorepo-keeper",
        )
    assert any("hyphen child" in line for line in lines)


@requires_sealed_launch
async def test_diagnose_reports_outbound_mcp_config_trust(tmp_path: Path) -> None:
    async def no_roster(**_: Any) -> list[str]:
        return []

    executable = tmp_path / "mcp-server"
    # The tightened launch policy rejects shebang scripts outright, so the
    # trust fixture must be a native executable (the stack's own pattern).
    install_posix_tool(executable)
    config = tmp_path / "mcp.json"
    config.write_text(
        json.dumps(
            {
                "version": 1,
                "servers": [
                    {
                        "name": "echo",
                        "command": str(executable),
                        "cwd": str(tmp_path),
                        "allowed_tools": ["echo"],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    config.chmod(0o600)

    code, lines, diagnoses = await cli_doctor._diagnose(
        uri="ws://127.0.0.1:8876",
        project="demorepo",
        agent_id=None,
        token=None,
        roster_probe=no_roster,
        feed_tail_reader=lambda _env: [],
        cursor_names_reader=lambda _env: [],
        mcp_config=config,
    )

    assert code == 0
    assert any("[warn] mcp-config:" in line and "unsigned manifest" in line for line in lines)
    assert next(item for item in diagnoses if item.check == "mcp-config").status == "warn"


@pytest.mark.skipif(
    os.name != "posix",
    reason="POSIX mode-bit loosen path; Windows uses NT DACL owner-only floor",
)
async def test_diagnose_fails_closed_on_loose_mcp_config(tmp_path: Path) -> None:
    """A group-readable MCP config fails closed where POSIX mode bits apply."""

    async def no_roster(**_: Any) -> list[str]:
        return []

    config = tmp_path / "mcp.json"
    config.write_text('{"version":1,"servers":[]}', encoding="utf-8")
    config.chmod(0o644)

    code, lines, _diagnoses = await cli_doctor._diagnose(
        uri="ws://127.0.0.1:8876",
        project="demorepo",
        agent_id=None,
        token=None,
        roster_probe=no_roster,
        feed_tail_reader=lambda _env: [],
        cursor_names_reader=lambda _env: [],
        mcp_config=config,
    )

    assert code == 1
    assert any("[FAIL] mcp-config:" in line for line in lines)


async def test_diagnose_appends_federation_diagnoses(tmp_path: Path) -> None:
    captured: dict[str, Any] = {}

    async def no_roster(**_: Any) -> list[str] | None:
        return []

    async def federation_runner(**kwargs: Any) -> list[Diagnosis]:
        captured.update(kwargs)
        return [Diagnosis(check="federation-peer:alpha", status="warn", detail="lag=2")]

    code, lines, diagnoses = await cli_doctor._diagnose(
        feed_tail_reader=lambda _env: [],
        cursor_names_reader=lambda _env: [],
        uri="ws://127.0.0.1:8876",
        project="demorepo",
        agent_id="coordinator",
        token="main-token",
        roster_probe=no_roster,
        federation_peers=("alpha=ws://peer",),
        federation_cursors=("alpha=3",),
        federation_paths=("alpha=tls-passthrough",),
        federation_store=tmp_path / "federation.json",
        federation_token="peer-token",
        federation_skew_warn_seconds=2.0,
        federation_cert_warn_days=9,
        federation_diagnose_runner=federation_runner,
    )

    assert code == 0
    assert any("[warn] federation-peer:alpha: lag=2" in line for line in lines)
    assert diagnoses[-1].check == "federation-peer:alpha"
    assert captured["peer_specs"] == ("alpha=ws://peer",)
    assert captured["cursor_specs"] == ("alpha=3",)
    assert captured["path_specs"] == ("alpha=tls-passthrough",)
    assert captured["local_id"].startswith("demorepo/")
    assert captured["local_id"].endswith("coordinator-doctor")
    assert captured["token"] == "peer-token"
    assert captured["store_path"] == tmp_path / "federation.json"
    assert captured["skew_warn_seconds"] == 2.0
    assert captured["cert_warn_days"] == 9


# --- dispatch ----------------------------------------------------------------


def _doctor_ns(**overrides: Any) -> argparse.Namespace:
    base: dict[str, Any] = {
        "uri": "ws://h",
        "project": None,
        "id": None,
        "token": None,
        "send_name": None,
        "disk_path": "/",
        "disk_warn_used_percent": 95.0,
        "disk_warn_free_mib": 1024,
        "fix": False,
        "install_user_services": False,
        "start_user_services": False,
        "identity": None,
        "synapse_bin": None,
    }
    base.update(overrides)
    return argparse.Namespace(**base)


def _fail(check: str) -> Diagnosis:
    return Diagnosis(check=check, status="fail", detail="nope")


def _warn(check: str) -> Diagnosis:
    return Diagnosis(check=check, status="warn", detail="wobbly")


def _pass(check: str) -> Diagnosis:
    return Diagnosis(check=check, status="pass", detail="fine")


def test_cmd_doctor_prints_lines_and_returns_code(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def diagnose(**_: Any) -> tuple[int, list[str], list[Diagnosis]]:
        return (1, ["[FAIL] hub: nope", "synapse doctor: FAILED"], [_fail("hub")])

    ns = _doctor_ns()
    assert cli_doctor._cmd_doctor(ns, diagnose_runner=diagnose) == 1
    assert "synapse doctor: FAILED" in capsys.readouterr().out


# --- --fix auto-repair ---------------------------------------------------------


def test_service_repairable_checks_selects_hub_fail_and_waiter_warn() -> None:
    diagnoses = [_pass("identity"), _fail("hub"), _warn("waiter"), _warn("disk")]
    assert cli_doctor.service_repairable_checks(diagnoses, uri="ws://localhost:8876") == [
        "hub",
        "waiter",
    ]
    assert cli_doctor.service_repairable_checks(diagnoses, uri="ws://127.0.0.1:8876") == [
        "hub",
        "waiter",
    ]


def test_service_repairable_checks_is_empty_off_the_default_local_hub() -> None:
    diagnoses = [_fail("hub"), _warn("waiter")]
    # local systemd units cannot repair a remote or non-default hub
    assert cli_doctor.service_repairable_checks(diagnoses, uri="ws://10.0.0.5:8876") == []
    assert cli_doctor.service_repairable_checks(diagnoses, uri="ws://localhost:9999") == []


def test_service_repairable_checks_is_empty_when_everything_passes() -> None:
    diagnoses = [_pass("hub"), _pass("waiter"), _warn("disk"), _fail("identity")]
    assert cli_doctor.service_repairable_checks(diagnoses, uri="ws://localhost:8876") == []


def test_cmd_doctor_fix_repairs_the_default_hub_and_rechecks(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """--fix installs+starts the services, re-runs the checks, and reports the new state."""
    runs: list[int] = []
    installed: dict[str, Any] = {}

    async def diagnose(**_: Any) -> tuple[int, list[str], list[Diagnosis]]:
        runs.append(1)
        if len(runs) == 1:
            return (1, ["[FAIL] hub: down", "synapse doctor: FAILED"], [_fail("hub")])
        return (0, ["[ok] hub: answered", "synapse doctor: all clear"], [_pass("hub")])

    def install_services(**kwargs: Any) -> list[str]:
        installed.update(kwargs)
        return ["ok: systemctl --user enable --now synapse-hub.service"]

    ns = _doctor_ns(uri="ws://localhost:8876", project="repo", identity="repo/ux", fix=True)
    assert (
        cli_doctor._cmd_doctor(ns, diagnose_runner=diagnose, service_installer=install_services)
        == 0
    )
    out = capsys.readouterr().out
    assert "[fix] auto-repairing hub" in out
    assert "[fix] re-check:" in out
    assert "synapse doctor: all clear" in out
    assert installed["start"] is True
    assert installed["project"] == "repo"
    assert installed["identity"] == "repo/ux"
    assert len(runs) == 2  # the exit code comes from the post-repair run


def test_cmd_doctor_fix_exit_code_reflects_a_repair_that_did_not_take(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def diagnose(**_: Any) -> tuple[int, list[str], list[Diagnosis]]:
        return (1, ["[FAIL] hub: down"], [_fail("hub")])

    ns = _doctor_ns(uri="ws://localhost:8876", project="repo", fix=True)
    assert (
        cli_doctor._cmd_doctor(ns, diagnose_runner=diagnose, service_installer=lambda **_: []) == 1
    )
    assert "[fix] re-check:" in capsys.readouterr().out


def test_cmd_doctor_fix_never_touches_a_non_default_hub(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Against a remote hub --fix explains the gate and prints manual guidance only."""

    async def diagnose(**_: Any) -> tuple[int, list[str], list[Diagnosis]]:
        return (1, ["[FAIL] hub: down"], [_fail("hub")])

    installer = Mock(return_value=[])
    ns = _doctor_ns(uri="ws://10.0.0.5:8876", project="repo", fix=True)
    assert (
        cli_doctor._cmd_doctor(
            ns,
            diagnose_runner=diagnose,
            service_installer=cast(Callable[..., list[str]], installer),
        )
        == 1
    )
    out = capsys.readouterr().out
    installer.assert_not_called()
    assert "not the default local hub" in out
    assert "synapse-arm@.service" in out  # manual setup commands still offered


def test_cmd_doctor_fix_reports_nothing_to_repair_when_healthy(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A healthy ``--fix`` run reports that and does not install services."""

    async def diagnose(**_: Any) -> tuple[int, list[str], list[Diagnosis]]:
        return (0, ["synapse doctor: all clear"], [_pass("hub"), _pass("waiter")])

    installer = Mock(return_value=[])
    ns = _doctor_ns(project="repo", identity="repo/ux", synapse_bin="/bin/synapse", fix=True)
    assert (
        cli_doctor._cmd_doctor(
            ns,
            diagnose_runner=diagnose,
            service_installer=cast(Callable[..., list[str]], installer),
        )
        == 0
    )
    out = capsys.readouterr().out
    installer.assert_not_called()
    assert "[fix] nothing to auto-repair" in out


def test_cmd_doctor_installs_user_services(
    capsys: pytest.CaptureFixture[str], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, Any] = {}

    async def diagnose(**_: Any) -> tuple[int, list[str], list[Diagnosis]]:
        return (0, ["synapse doctor: all clear"], [])

    def install_services(**kwargs: Any) -> list[str]:
        captured.update(kwargs)
        return ["wrote synapse-hub.service", "ok: systemctl --user daemon-reload"]

    ns = _doctor_ns(
        project="repo",
        install_user_services=True,
        start_user_services=True,
        identity="repo/ux",
        synapse_bin="/bin/synapse",
    )

    assert (
        cli_doctor._cmd_doctor(
            ns,
            diagnose_runner=diagnose,
            service_installer=install_services,
        )
        == 0
    )
    assert captured == {
        "project": "repo",
        "identity": "repo/ux",
        "synapse_bin": "/bin/synapse",
        "start": True,
    }
    assert "systemctl --user daemon-reload" in capsys.readouterr().out

    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    code = cli.main(
        [
            "doctor",
            "--uri",
            "ws://127.0.0.1:1",
            "--install-user-services",
            "--synapse-bin",
            "+/usr/bin/synapse",
        ]
    )
    captured_io = capsys.readouterr()
    assert code == 2
    assert "ExecStart control prefix" in captured_io.err
    assert "Traceback" not in captured_io.out + captured_io.err
    assert not home.exists()


def test_cmd_doctor_reports_an_unsafe_detected_service_executable(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refuse install when the detected executable is not a systemd token."""

    def unsafe() -> str:
        """Return an executable path systemd must refuse."""
        return "*unsafe"

    monkeypatch.setattr("synapse_channel.service_setup.default_synapse_bin", unsafe)

    async def diagnose(**_: Any) -> tuple[int, list[str], list[Diagnosis]]:
        """Return a healthy doctor report so the refusal is the only failure."""
        return (0, ["synapse doctor: all clear"], [])

    namespace = _doctor_ns(project="repo", install_user_services=True)
    assert cli_doctor._cmd_doctor(namespace, diagnose_runner=diagnose) == 2
    error = capsys.readouterr().err
    assert error.startswith("synapse doctor: ")
    assert "glob metacharacters" in error


def test_cmd_doctor_fix_reports_an_unsafe_detected_service_executable(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Refuse --fix repair before any unit file is written."""

    def unsafe() -> str:
        """Return an executable path systemd must refuse."""
        return "*unsafe"

    monkeypatch.setattr("synapse_channel.service_setup.default_synapse_bin", unsafe)

    async def diagnose(**_: Any) -> tuple[int, list[str], list[Diagnosis]]:
        """Return a failing hub check so repair would run if the path were safe."""
        return (1, ["[FAIL] hub: down"], [_fail("hub")])

    namespace = _doctor_ns(uri="ws://localhost:8876", project="repo", fix=True)
    assert cli_doctor._cmd_doctor(namespace, diagnose_runner=diagnose) == 2
    captured = capsys.readouterr()
    assert "[fix] auto-repairing hub" in captured.out
    assert "re-check" not in captured.out
    assert "glob metacharacters" in captured.err


def test_doctor_mcp_policy_prints_the_posture(capsys: pytest.CaptureFixture[str]) -> None:
    """``synapse doctor --mcp-policy`` reports claim-tool posture on the real CLI."""
    code = cli.main(["doctor", "--mcp-policy", "--uri", "ws://127.0.0.1:1", "--project", "repo"])
    report = capsys.readouterr().out
    assert code == 1
    assert "mcp_posture:" in report
    assert "claim tools" in report


def test_main_routes_to_doctor(
    capsys: pytest.CaptureFixture[str],
) -> None:
    port = free_port()
    assert cli.main(["doctor", "--uri", f"ws://127.0.0.1:{port}", "--project", "repo"]) == 1
    assert "did not answer" in capsys.readouterr().out


def test_public_main_continues_when_a_real_console_refuses_utf8(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``main(None)`` survives a real closed stdout that refuses reconfigure.

    The refusal is ``TextIOWrapper.reconfigure`` raising ``ValueError`` on a
    closed file. The private console helper is not called directly.
    """
    stdout = (tmp_path / "stdout.txt").open("w", encoding="utf-8")
    stderr_path = tmp_path / "stderr.txt"
    stderr = stderr_path.open("w+", encoding="utf-8")
    stdout.close()
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)
    monkeypatch.setattr(sys, "argv", ["synapse", "--not-a-real-flag"])
    try:
        with pytest.raises(SystemExit) as caught:
            cli.main(None)
    finally:
        stderr.close()
    assert caught.value.code == 2
    assert "unrecognized arguments" in stderr_path.read_text(encoding="utf-8")


def test_module_console_entry_prints_help() -> None:
    """The CLI module's console guard runs in a traced child and prints help."""
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join([str(root / "src"), env.get("PYTHONPATH", "")]).rstrip(
        os.pathsep
    )
    env["SYNAPSE_NO_UPDATE_CHECK"] = "1"
    completed = subprocess.run(  # fixed interpreter and module argv
        [sys.executable, "-m", "synapse_channel.cli", "--help"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0
    assert "usage:" in completed.stdout.lower()


# --- --json -------------------------------------------------------------------


def test_cmd_doctor_json_reports_every_verdict(capsys: pytest.CaptureFixture[str]) -> None:
    async def diagnose(**_: Any) -> tuple[int, list[str], list[Diagnosis]]:
        return (0, ["unused text report"], [_pass("hub"), _warn("disk")])

    ns = _doctor_ns(json=True)
    assert cli_doctor._cmd_doctor(ns, diagnose_runner=diagnose) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["healthy"] is True
    assert payload["diagnoses"] == [
        {"check": "hub", "status": "pass", "detail": "fine", "remedy": ""},
        {"check": "disk", "status": "warn", "detail": "wobbly", "remedy": ""},
    ]


def test_cmd_doctor_json_mirrors_a_failing_exit(capsys: pytest.CaptureFixture[str]) -> None:
    async def diagnose(**_: Any) -> tuple[int, list[str], list[Diagnosis]]:
        return (1, ["unused"], [_fail("hub")])

    ns = _doctor_ns(json=True)
    assert cli_doctor._cmd_doctor(ns, diagnose_runner=diagnose) == 1
    assert json.loads(capsys.readouterr().out)["healthy"] is False


def test_cmd_doctor_json_refuses_mutating_flags(capsys: pytest.CaptureFixture[str]) -> None:
    ns = _doctor_ns(json=True, fix=True, start_user_services=True)
    assert cli_doctor._cmd_doctor(ns) == 2
    err = capsys.readouterr().err
    assert "plain diagnostic" in err
    assert "--fix" in err and "--start-user-services" in err


def test_parser_accepts_doctor_json() -> None:
    args = cli.build_parser().parse_args(["doctor", "--json"])
    assert args.json is True


async def test_diagnose_surfaces_directed_messages_nobody_reads() -> None:
    """The addressee check rides the doctor: unread directed traffic warns."""
    lines = [json.dumps({"v": 1, "ty": "chat", "s": "A", "to": "GHOST/coordinator", "p": "hi"})]
    async with running_hub(SynapseHub()) as (_, uri):
        code, report, _ = await cli_doctor._diagnose(
            feed_tail_reader=lambda _env: lines,
            cursor_names_reader=lambda _env: [],
            uri=uri,
            project="demorepo",
            agent_id=None,
            token=None,
        )
    text = "\n".join(report)
    assert "GHOST/coordinator (1 msg)" in text
    assert "syn inbox --as=GHOST/coordinator" in text
    assert code == 0  # a blackhole warns; it does not fail the doctor


def test_feed_tail_and_cursor_readers_use_the_syn_home(tmp_path: Path) -> None:
    home = tmp_path / "synapse"
    home.mkdir()
    (home / "feed.ndjson").write_text("line-1\nline-2\n", encoding="utf-8")
    (home / "ACME.cursor").write_text("0", encoding="utf-8")
    (home / "ACME__coordinator.cursor").write_text("0", encoding="utf-8")
    env = {"SYN_HOME": str(home)}

    assert cli_doctor._read_feed_tail(env) == ["line-1", "line-2"]
    assert sorted(cli_doctor._read_cursor_names(env)) == ["ACME", "ACME__coordinator"]

    absent = {"SYN_HOME": str(tmp_path / "nowhere")}
    assert cli_doctor._read_feed_tail(absent) == []
    assert cli_doctor._read_cursor_names(absent) == []


def test_cursor_reader_swallows_an_unreadable_home(monkeypatch: pytest.MonkeyPatch) -> None:
    # pathlib.glob answers [] for a missing home; this guards the uglier
    # case - a home directory the process cannot iterate (permissions)
    import synapse_channel.ergonomics as ergonomics_module

    class _HostileHome:
        def glob(self, _pattern: str) -> list[Path]:
            raise OSError("permission denied")

    monkeypatch.setattr(ergonomics_module, "syn_home", lambda _env: _HostileHome())
    assert cli_doctor._read_cursor_names({}) == []


# --- --notify-cmd ---------------------------------------------------------------


def test_finding_lines_render_non_pass_verdicts_with_remedy() -> None:
    diagnoses = [
        _pass("identity"),
        Diagnosis(check="hub", status="fail", detail="no answer", remedy="synapse hub"),
        Diagnosis(check="waiter", status="warn", detail="not armed", remedy="syn-wait"),
    ]

    lines = cli_doctor.finding_lines(diagnoses)

    assert lines == [
        "fail hub: no answer | remedy: synapse hub",
        "warn waiter: not armed | remedy: syn-wait",
    ]


def test_finding_lines_are_empty_for_a_healthy_report() -> None:
    assert cli_doctor.finding_lines([_pass("hub"), _pass("waiter")]) == []


def test_run_doctor_notify_pipes_findings_and_uri_to_the_sink(tmp_path: Path) -> None:
    capture = tmp_path / "captured.txt"
    sink = (
        "import os,sys,pathlib; pathlib.Path(sys.argv[1]).write_text("
        "sys.stdin.read() + os.environ['SYNAPSE_DOCTOR_URI'], encoding='utf-8')"
    )

    cli_doctor.run_doctor_notify(
        f'{sys.executable} -c "{sink}" {capture}',
        ["fail hub: no answer | remedy: synapse hub"],
        uri="ws://h:1",
    )

    assert capture.read_text(encoding="utf-8") == (
        "fail hub: no answer | remedy: synapse hub\nws://h:1"
    )


@pytest.mark.parametrize("json_report", [True, False])
async def test_doctor_notify_sink_preserves_the_report_stream(
    tmp_path: Path, json_report: bool
) -> None:
    """Deliver a live finding to a real sink and keep its output apart from JSON."""
    sink = tmp_path / "notification sink.py"
    sink.write_text(
        "import json, os, pathlib, sys\n"
        "pathlib.Path(sys.argv[1]).write_text(json.dumps({\n"
        "    'uri': os.environ['SYNAPSE_DOCTOR_URI'], 'findings': sys.stdin.read(),\n"
        "}), encoding='utf-8')\n"
        "print('notification delivered')\n",
        encoding="utf-8",
    )
    receipt = tmp_path / "notification receipt.json"
    args = [
        "doctor",
        "--project",
        "DIAGNOSTIC",
        "--identity",
        "DIAGNOSTIC/reporter",
        "--notify-cmd",
        shlex.join([sys.executable, str(sink), str(receipt)]),
    ]
    if json_report:
        args.append("--json")
    async with running_hub(SynapseHub()) as (_, uri):
        result = await asyncio.to_thread(run_cli, *args, uri=uri)

    assert result.returncode == 0, result.output
    observed = json.loads(receipt.read_text(encoding="utf-8"))
    assert observed["uri"] == uri
    assert "warn waiter:" in observed["findings"]
    assert " | remedy: " in observed["findings"]
    if json_report:
        payload = json.loads(result.stdout)
        assert payload["healthy"] is True
        assert "notification delivered" in result.stderr
    else:
        assert "notification delivered" in result.stdout
        assert "notification delivered" not in result.stderr


def test_run_doctor_notify_reports_a_missing_sink_without_raising(
    capsys: pytest.CaptureFixture[str],
) -> None:
    cli_doctor.run_doctor_notify("/definitely/not/a/binary", ["fail hub: x | remedy: y"], uri="u")
    assert "notify command failed" in capsys.readouterr().err


def test_run_doctor_notify_reports_an_unparsable_command(
    capsys: pytest.CaptureFixture[str],
) -> None:
    cli_doctor.run_doctor_notify("sink 'unbalanced", ["fail hub: x | remedy: y"], uri="u")
    assert "notify command failed" in capsys.readouterr().err


def test_run_doctor_notify_reports_a_nonzero_sink_exit(
    capsys: pytest.CaptureFixture[str],
) -> None:
    cli_doctor.run_doctor_notify(
        f'{sys.executable} -c "raise SystemExit(3)"',
        ["fail hub: x | remedy: y"],
        uri="u",
    )
    assert "notify command exited 3" in capsys.readouterr().err


def test_cmd_doctor_notify_fires_on_findings(capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[tuple[str, list[str], str]] = []

    async def diagnose(**_: Any) -> tuple[int, list[str], list[Diagnosis]]:
        return (1, ["[FAIL] hub: nope"], [_fail("hub"), _pass("waiter")])

    ns = _doctor_ns(notify_cmd="pager")
    code = cli_doctor._cmd_doctor(
        ns,
        diagnose_runner=diagnose,
        notify_runner=lambda cmd, findings, *, uri: calls.append((cmd, findings, uri)),
    )

    assert code == 1
    assert calls == [("pager", ["fail hub: nope | remedy: "], "ws://h")]
    capsys.readouterr()


def test_cmd_doctor_notify_stays_silent_when_healthy(
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[str] = []

    async def diagnose(**_: Any) -> tuple[int, list[str], list[Diagnosis]]:
        return (0, ["synapse doctor: all clear"], [_pass("hub")])

    ns = _doctor_ns(notify_cmd="pager")
    code = cli_doctor._cmd_doctor(
        ns,
        diagnose_runner=diagnose,
        notify_runner=lambda cmd, *_a, **_k: calls.append(cmd),
    )

    assert code == 0
    assert calls == []
    capsys.readouterr()


def test_cmd_doctor_notify_composes_with_json(capsys: pytest.CaptureFixture[str]) -> None:
    calls: list[list[str]] = []

    async def diagnose(**_: Any) -> tuple[int, list[str], list[Diagnosis]]:
        return (1, ["[FAIL] hub: nope"], [_fail("hub")])

    ns = _doctor_ns(notify_cmd="pager", json=True)
    code = cli_doctor._cmd_doctor(
        ns,
        diagnose_runner=diagnose,
        notify_runner=lambda _cmd, findings, *, uri, stdout_to_stderr=False: calls.append(findings),
    )

    assert code == 1
    # stdout stays exactly one JSON document; the sink got the findings
    document = json.loads(capsys.readouterr().out)
    assert document["healthy"] is False
    assert calls == [["fail hub: nope | remedy: "]]


def test_cmd_doctor_notify_reports_the_state_after_a_fix(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A repaired fleet sends nothing — the sink sees post-repair reality."""
    runs: list[int] = []
    calls: list[list[str]] = []

    async def diagnose(**_: Any) -> tuple[int, list[str], list[Diagnosis]]:
        runs.append(1)
        if len(runs) == 1:
            return (1, ["[FAIL] hub: down"], [_fail("hub")])
        return (0, ["[ok] hub: answered"], [_pass("hub")])

    ns = _doctor_ns(
        uri="ws://localhost:8876", project="r", identity="r/x", fix=True, notify_cmd="pager"
    )
    code = cli_doctor._cmd_doctor(
        ns,
        diagnose_runner=diagnose,
        service_installer=lambda **_: ["ok"],
        notify_runner=lambda _cmd, findings, *, uri: calls.append(findings),
    )

    assert code == 0
    assert len(runs) == 2
    assert calls == []  # healthy after the repair: nothing to page
    capsys.readouterr()


def test_cmd_doctor_notify_pages_a_repair_that_did_not_take(
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[list[str]] = []

    async def diagnose(**_: Any) -> tuple[int, list[str], list[Diagnosis]]:
        return (
            1,
            ["[FAIL] hub: still down"],
            [Diagnosis(check="hub", status="fail", detail="still down", remedy="look")],
        )

    ns = _doctor_ns(
        uri="ws://localhost:8876", project="r", identity="r/x", fix=True, notify_cmd="pager"
    )
    code = cli_doctor._cmd_doctor(
        ns,
        diagnose_runner=diagnose,
        service_installer=lambda **_: ["ok"],
        notify_runner=lambda _cmd, findings, *, uri: calls.append(findings),
    )

    assert code == 1
    assert calls == [["fail hub: still down | remedy: look"]]
    capsys.readouterr()


def test_each_a2a_check_runs_only_for_the_flags_that_ask_for_it() -> None:
    def checks(**flags: Any) -> list[str]:
        base: dict[str, Any] = {
            "policy": False,
            "allow_origins": (),
            "bind_host": None,
            "bearer_auth": False,
            "tls": False,
            "insecure_off_loopback": False,
            "endpoint_url": None,
        }
        return [d.check for d in cli_doctor._a2a_diagnoses(**{**base, **flags})]

    assert checks() == []
    origin_only = checks(allow_origins=("https://a.example",))
    assert len(origin_only) == 1 and "origin" in origin_only[0]
    for flag, value in (
        ("bind_host", "0.0.0.0"),
        ("bearer_auth", True),
        ("tls", True),
        ("insecure_off_loopback", True),
        ("endpoint_url", "https://a.example"),
    ):
        (bind_only,) = checks(**{flag: value})
        assert "bind" in bind_only, flag
    assert len(checks(policy=True)) == 3
