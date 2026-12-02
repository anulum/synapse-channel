# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the generic tmux-backed agent wake CLI

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from synapse_channel import cli, cli_agent_tmux
from synapse_channel.agent_tmux_types import (
    AgentTmuxConfig,
    AgentTmuxStatus,
    AgentTmuxWakeResult,
)


def test_parser_registers_agent_tmux_start_with_agent_command() -> None:
    args = cli.build_parser().parse_args(
        [
            "agent-tmux",
            "start",
            "--identity",
            "user/terminal-1135378",
            "--session",
            "synapse-user_terminal-1135378",
            "--cwd",
            "/repo",
            "--agent-command",
            "kimi",
        ]
    )

    assert args.func is cli_agent_tmux._cmd_agent_tmux
    assert args.agent_tmux_command == "start"
    assert args.identity == "user/terminal-1135378"
    assert args.cwd == Path("/repo")
    assert args.agent_command == "kimi"


def test_parser_registers_wait_resilience_options() -> None:
    args = cli.build_parser().parse_args(
        [
            "agent-tmux",
            "wait",
            "--identity",
            "user/terminal-1135378",
            "--session",
            "synapse-user_terminal-1135378",
            "--submit-delay",
            "0.7",
            "--max-wait-failures",
            "4",
            "--token-file",
            "/run/secrets/hub-token",
        ]
    )

    assert args.agent_tmux_command == "wait"
    assert args.submit_delay == 0.7
    assert args.max_wait_failures == 4
    assert args.max_wakes is None
    # Default agent command is codex when the flag is omitted.
    assert args.agent_command == "codex"
    assert args.token_file == "/run/secrets/hub-token"


def test_cmd_start_dispatches_and_splits_agent_command(capsys: Any, tmp_path: Path) -> None:
    captured: dict[str, AgentTmuxConfig] = {}

    def starter(config: AgentTmuxConfig) -> AgentTmuxWakeResult:
        captured["config"] = config
        return AgentTmuxWakeResult(injected=False, started=True, returncode=0, detail="started")

    ns = argparse.Namespace(
        agent_tmux_command="start",
        identity="user/terminal-1135378",
        session="synapse-user_terminal-1135378",
        cwd=tmp_path,
        agent_command="kimi --flag",
        tmux_bin="tmux",
        synapse_bin="synapse",
        uri="ws://localhost:8876",
        submit_delay=0.4,
        max_wakes=1,
        token=None,
    )

    assert cli_agent_tmux._cmd_agent_tmux(ns, starter=starter) == 0
    assert captured["config"].agent_command == ("kimi", "--flag")
    assert "started" in capsys.readouterr().out


def test_cmd_status_dispatches(capsys: Any, tmp_path: Path) -> None:
    def status_runner(config: AgentTmuxConfig) -> AgentTmuxStatus:
        assert config.session == "synapse-user_terminal-1135378"
        return AgentTmuxStatus(
            identity=config.identity,
            session=config.session,
            session_exists=True,
            pane_command="fish",
            pane_start_command="kimi",
            agent_active=True,
            binding_valid=True,
            binding_detail="verified test binding",
            pane_state="idle",
            pending_wake=True,
            pending_since=123.5,
            compatibility_aligned=True,
            compatibility_detail="provider launch and pane profile are aligned",
        )

    ns = argparse.Namespace(
        agent_tmux_command="status",
        identity="user/terminal-1135378",
        session="synapse-user_terminal-1135378",
        cwd=tmp_path,
        agent_command="kimi",
        tmux_bin="tmux",
        synapse_bin="synapse",
        uri="ws://localhost:8876",
        submit_delay=0.4,
        max_wakes=1,
        token=None,
    )

    assert cli_agent_tmux._cmd_agent_tmux(ns, status_runner=status_runner) == 0
    out = capsys.readouterr().out
    assert "tmux session: online" in out
    assert "agent pane: active" in out
    assert "pane readiness: idle" in out
    assert "pending wake: yes" in out
    assert "pending since: 123.500" in out
    assert "provider compatibility: aligned" in out


def test_cmd_wait_starts_and_verifies_before_registering(tmp_path: Path) -> None:
    captured: dict[str, Any] = {}
    calls: list[str] = []

    def starter(config: AgentTmuxConfig) -> AgentTmuxWakeResult:
        calls.append("start")
        return AgentTmuxWakeResult(injected=False, started=True, returncode=0, detail="started")

    def status_runner(config: AgentTmuxConfig) -> AgentTmuxStatus:
        calls.append("status")
        return AgentTmuxStatus(
            identity=config.identity,
            session=config.session,
            session_exists=True,
            pane_command="kimi",
            pane_start_command="kimi",
            agent_active=True,
            binding_valid=True,
            binding_detail="verified test binding",
        )

    def waiter(
        config: AgentTmuxConfig, *, max_wakes: int | None, max_wait_failures: int | None
    ) -> int:
        calls.append("wait")
        captured["config"] = config
        captured["max_wakes"] = max_wakes
        captured["max_wait_failures"] = max_wait_failures
        return 0

    ns = argparse.Namespace(
        agent_tmux_command="wait",
        identity="user/terminal-1135378",
        session="synapse-user_terminal-1135378",
        cwd=tmp_path,
        agent_command="kimi",
        tmux_bin="tmux",
        synapse_bin="synapse",
        uri="ws://localhost:8876",
        submit_delay=0.4,
        max_wakes=3,
        max_wait_failures=5,
        token=None,
    )

    assert (
        cli_agent_tmux._cmd_agent_tmux(
            ns, starter=starter, status_runner=status_runner, waiter=waiter
        )
        == 0
    )
    assert calls == ["start", "status", "wait"]
    assert captured["config"].agent_command == ("kimi",)
    assert captured["max_wakes"] == 3
    assert captured["max_wait_failures"] == 5


def test_cmd_wait_fails_before_registration_when_start_fails(capsys: Any, tmp_path: Path) -> None:
    def starter(config: AgentTmuxConfig) -> AgentTmuxWakeResult:
        return AgentTmuxWakeResult(
            injected=False,
            started=False,
            returncode=9,
            detail=f"could not start {config.session}",
        )

    def unreachable(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("status and waiter must not run after start failure")

    ns = argparse.Namespace(
        agent_tmux_command="wait",
        identity="user/terminal-1135378",
        session="synapse-user_terminal-1135378",
        cwd=tmp_path,
        agent_command="kimi",
        tmux_bin="tmux",
        synapse_bin="synapse",
        uri="ws://localhost:8876",
        submit_delay=0.4,
        max_wakes=3,
        max_wait_failures=5,
        token=None,
    )

    assert (
        cli_agent_tmux._cmd_agent_tmux(
            ns, starter=starter, status_runner=unreachable, waiter=unreachable
        )
        == 9
    )
    assert "could not start" in capsys.readouterr().out


def test_cmd_wait_fails_before_registration_when_agent_pane_is_inactive(
    capsys: Any, tmp_path: Path
) -> None:
    calls: list[str] = []

    def starter(config: AgentTmuxConfig) -> AgentTmuxWakeResult:
        calls.append("start")
        return AgentTmuxWakeResult(
            injected=False, started=False, returncode=0, detail="already exists"
        )

    def status_runner(config: AgentTmuxConfig) -> AgentTmuxStatus:
        calls.append("status")
        return AgentTmuxStatus(
            identity=config.identity,
            session=config.session,
            session_exists=True,
            pane_command="bash",
            pane_start_command="bash",
            agent_active=False,
        )

    def waiter(*args: Any, **kwargs: Any) -> int:
        raise AssertionError("waiter must not register an inactive pane bridge")

    ns = argparse.Namespace(
        agent_tmux_command="wait",
        identity="user/terminal-1135378",
        session="synapse-user_terminal-1135378",
        cwd=tmp_path,
        agent_command="kimi",
        tmux_bin="tmux",
        synapse_bin="synapse",
        uri="ws://localhost:8876",
        submit_delay=0.4,
        max_wakes=3,
        max_wait_failures=5,
        token=None,
    )

    assert (
        cli_agent_tmux._cmd_agent_tmux(
            ns, starter=starter, status_runner=status_runner, waiter=waiter
        )
        == 1
    )
    assert calls == ["start", "status"]
    out = capsys.readouterr().out
    assert "tmux session: online" in out
    assert "agent pane: inactive" in out


def test_cmd_wait_fails_before_registration_when_started_session_disappears(
    capsys: Any, tmp_path: Path
) -> None:
    def starter(config: AgentTmuxConfig) -> AgentTmuxWakeResult:
        return AgentTmuxWakeResult(injected=False, started=True, returncode=0, detail="started")

    def status_runner(config: AgentTmuxConfig) -> AgentTmuxStatus:
        return AgentTmuxStatus(
            identity=config.identity,
            session=config.session,
            session_exists=False,
            pane_command=None,
            pane_start_command=None,
            agent_active=False,
        )

    def waiter(*args: Any, **kwargs: Any) -> int:
        raise AssertionError("waiter must not register a missing pane bridge")

    ns = argparse.Namespace(
        agent_tmux_command="wait",
        identity="user/terminal-1135378",
        session="synapse-user_terminal-1135378",
        cwd=tmp_path,
        agent_command="kimi",
        tmux_bin="tmux",
        synapse_bin="synapse",
        uri="ws://localhost:8876",
        submit_delay=0.4,
        max_wakes=3,
        max_wait_failures=5,
        token=None,
    )

    assert (
        cli_agent_tmux._cmd_agent_tmux(
            ns, starter=starter, status_runner=status_runner, waiter=waiter
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "tmux session: missing" in out
    assert "agent pane: inactive" in out


def test_cmd_wake_dispatches(capsys: Any, tmp_path: Path) -> None:
    """The wake subcommand injects into the live session and reports the result."""

    def injector(config: AgentTmuxConfig) -> AgentTmuxWakeResult:
        assert config.session == "synapse-user_terminal-1135378"
        return AgentTmuxWakeResult(injected=True, started=False, returncode=0, detail="woken")

    ns = argparse.Namespace(
        agent_tmux_command="wake",
        identity="user/terminal-1135378",
        session="synapse-user_terminal-1135378",
        cwd=tmp_path,
        agent_command="kimi",
        tmux_bin="tmux",
        synapse_bin="synapse",
        uri="ws://localhost:8876",
        submit_delay=0.4,
        max_wakes=1,
        token=None,
    )

    assert cli_agent_tmux._cmd_agent_tmux(ns, injector=injector) == 0
    assert "woken" in capsys.readouterr().out


def test_cmd_without_a_subcommand_exits_two(capsys: Any, tmp_path: Path) -> None:
    ns = argparse.Namespace(
        agent_tmux_command=None,
        identity="user/terminal-1135378",
        session=None,
        cwd=tmp_path,
        agent_command="kimi",
        tmux_bin="tmux",
        synapse_bin="synapse",
        uri="ws://localhost:8876",
        submit_delay=0.4,
        max_wakes=1,
        token=None,
    )
    assert cli_agent_tmux._cmd_agent_tmux(ns) == 2
    assert "requires a subcommand" in capsys.readouterr().out


def test_a_guarded_wait_joins_an_existing_session_and_never_starts_one(tmp_path: Path) -> None:
    args = cli.build_parser().parse_args(
        [
            "agent-tmux",
            "wait",
            "--identity",
            "user/terminal-1135378",
            "--session",
            "synapse-user_terminal-1135378",
            "--cwd",
            str(tmp_path),
            "--agent-command",
            "kimi",
            "--first-no-takeover",
        ]
    )
    calls: list[str] = []
    captured: dict[str, AgentTmuxConfig] = {}

    def starter(config: AgentTmuxConfig) -> AgentTmuxWakeResult:
        raise AssertionError("a guarded waiter never starts a session")

    def status_runner(config: AgentTmuxConfig) -> AgentTmuxStatus:
        calls.append("status")
        return AgentTmuxStatus(
            identity=config.identity,
            session=config.session,
            session_exists=False,
            pane_command=None,
            pane_start_command=None,
            agent_active=False,
            binding_valid=False,
            binding_detail="no session",
        )

    def waiter(config: AgentTmuxConfig, **_options: Any) -> int:
        captured["config"] = config
        return 0

    code = cli_agent_tmux._cmd_agent_tmux(
        args, starter=starter, status_runner=status_runner, waiter=waiter
    )
    assert code == 1 and calls == ["status"] and not captured
    assert cli_agent_tmux._config_from_args(args).first_no_takeover is True


def test_cmd_status_prints_last_wake_outcome_and_submit_retried(
    capsys: Any, tmp_path: Path
) -> None:
    def exhausted_status(config: AgentTmuxConfig) -> AgentTmuxStatus:
        return AgentTmuxStatus(
            identity=config.identity,
            session=config.session,
            session_exists=True,
            pane_command="grok",
            pane_start_command="grok",
            agent_active=True,
            binding_valid=True,
            binding_detail="verified test binding",
            pane_state="unknown",
            pending_wake=True,
            pending_since=50.0,
            compatibility_aligned=True,
            compatibility_detail="aligned",
            last_wake_outcome="retry-exhausted",
            submit_retried=True,
        )

    ns = argparse.Namespace(
        agent_tmux_command="status",
        identity="SYNAPSE-CHANNEL/grok-cli",
        session="synapse-grok",
        cwd=tmp_path,
        agent_command="grok",
        tmux_bin="tmux",
        synapse_bin="synapse",
        uri="ws://localhost:8876",
        submit_delay=0.4,
        max_wakes=1,
        token=None,
    )
    assert cli_agent_tmux._cmd_agent_tmux(ns, status_runner=exhausted_status) == 0
    out = capsys.readouterr().out
    assert "last wake outcome: retry-exhausted" in out
    assert "submit retried: yes" in out

    def clean_status(config: AgentTmuxConfig) -> AgentTmuxStatus:
        return AgentTmuxStatus(
            identity=config.identity,
            session=config.session,
            session_exists=True,
            pane_command="grok",
            pane_start_command="grok",
            agent_active=True,
            binding_valid=True,
            binding_detail="verified test binding",
            pane_state="idle",
            compatibility_aligned=True,
            compatibility_detail="aligned",
        )

    assert cli_agent_tmux._cmd_agent_tmux(ns, status_runner=clean_status) == 0
    clean_out = capsys.readouterr().out
    assert "last wake outcome:" not in clean_out
    assert "submit retried: no" in clean_out
