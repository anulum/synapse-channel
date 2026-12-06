# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — process import boundaries and command result compatibility
"""Keep the process boundary and the standard types used by callers stable."""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path
from typing import Never, get_type_hints

import pytest

import synapse_channel
from synapse_channel import (
    agent_tmux_types,
    cli,
    cli_verify_result,
    result_verification,
    service_dependencies,
    terminal_label_tmux,
    tmux_server,
    waker_service,
)
from synapse_channel.terminal_label import TerminalDetails

# Removing a direct import needs no change here. A new importer requires review.
_ALLOWED_SUBPROCESS_IMPORTERS = {
    "agent_tmux.py",
    "agent_tmux_types.py",
    "agent_tmux_wait.py",
    "build_identity.py",
    "cli_attention.py",
    "cli_claude_plugin.py",
    "cli_cross_repo.py",
    "cli_doctor.py",
    "cli_doctor_mcp_hosts.py",
    "cli_integration_catalog.py",
    "cli_label.py",
    "cli_ledger_restore.py",
    "client/diagnostics.py",
    # The audited launcher; tests/test_process_launch_guard.py holds the exact set.
    "core/process_launch.py",
    "client/launcher.py",
    "codex_mcp_package.py",
    "core/release_verification.py",
    "core/review_feedback.py",
    "demo_runtime.py",
    "ergonomics.py",
    "git/attested_history.py",
    "git/contract_conflicts.py",
    "git/git_runtime.py",
    "git/semantic_diff.py",
    "host_sessions_accounting.py",
    "host_sessions_tmux.py",
    "hub_restart.py",
    "mutation_governance.py",
    "operations/runner.py",
    "pane_bridge_wait.py",
    "participants/headless_kernel.py",
    "participants/headless_opencode.py",
    "participants/headless_pi.py",
    "participants/pty_participant.py",
    "result_verification.py",
    "seat_hold.py",
    "seat_restore.py",
    "service_dependencies.py",
    "service_setup.py",
    "session_ledger_collect.py",
    "setup_executor.py",
    "setup_inspector.py",
    "setup_verifier.py",
    "terminal_label_tmux.py",
    "tmux_server.py",
    "wake_adapters/codex_queue.py",
    "wake_adapters/pane_bridge.py",
    "waker_commands.py",
    "work_state.py",
    "worker_session.py",
}


def _imports_subprocess(path: Path) -> bool:
    """Recognize absolute subprocess imports, including aliases and nested imports."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        if isinstance(node, ast.Import) and any(alias.name == "subprocess" for alias in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "subprocess":
            return True
    return False


def test_subprocess_imports_stay_within_reviewed_modules() -> None:
    """Report package-relative paths that gained an unreviewed direct import."""
    root = Path(synapse_channel.__file__).parent
    importers = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if _imports_subprocess(path)
    }
    unexpected = importers - _ALLOWED_SUBPROCESS_IMPORTERS
    assert not unexpected, sorted(unexpected)


def test_import_check_distinguishes_nested_absolute_and_relative_imports(tmp_path: Path) -> None:
    """Only the absolute from-import grants access to the standard process module."""
    module = tmp_path / "consumer.py"
    for source, expected in ((".subprocess", False), ("subprocess", True)):
        module.write_text(
            f"def result_type():\n    from {source} import CompletedProcess as Result\n"
            "    return Result\n",
            encoding="utf-8",
        )
        assert _imports_subprocess(module) is expected


def test_runner_contracts_retain_standard_process_types() -> None:
    """Runtime introspection and exception matching retain their stdlib identities."""
    assert agent_tmux_types.CompletedProcess is subprocess.CompletedProcess
    assert agent_tmux_types.TimeoutExpired is subprocess.TimeoutExpired
    assert result_verification.TimeoutExpired is subprocess.TimeoutExpired
    for run in (
        agent_tmux_types.CommandRunner.__call__,
        terminal_label_tmux.CommandRunner.__call__,
        tmux_server.CommandRunner.__call__,
        service_dependencies.CommandRunner.__call__,
        waker_service.CommandRunner.__call__,
    ):
        assert get_type_hints(run)["return"] == subprocess.CompletedProcess[str]


def test_label_and_verify_result_handle_only_expected_failures(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A runner timeout maps to the public fallback and programming errors propagate."""
    error: Exception = subprocess.TimeoutExpired("fixture", 1)

    def fail(*args: object, **kwargs: object) -> Never:
        """Raise the selected downstream exception."""
        raise error

    environ = {"TMUX": "fixture", "TMUX_PANE": "%1"}
    monkeypatch.setattr(cli_verify_result, "verify_file_change", fail)
    argv = [
        "verify-result",
        "file",
        "--path",
        "fixture",
        "--sha256",
        "0" * 64,
        "--operation-id",
        "test",
    ]
    with pytest.raises(terminal_label_tmux.OwnSessionError):
        terminal_label_tmux.own_session("tmux", runner=fail, environ=environ)
    assert terminal_label_tmux.stored_details("tmux", "fixture", runner=fail) == TerminalDetails()
    assert cli.main(argv) == 2
    assert "timed out" in capsys.readouterr().err

    error = RuntimeError("caller bug")
    with pytest.raises(RuntimeError, match="caller bug"):
        terminal_label_tmux.own_session("tmux", runner=fail, environ=environ)
    with pytest.raises(RuntimeError, match="caller bug"):
        terminal_label_tmux.stored_details("tmux", "fixture", runner=fail)
    with pytest.raises(RuntimeError, match="caller bug"):
        cli.main(argv)
