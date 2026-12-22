# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the local team launcher

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from cli_e2e_helpers import _candidate_environment
from hang_guard import HANG_GUARD_SECONDS
from http_server_helpers import LocalHttpResponder
from hub_e2e_helpers import free_port
from synapse_channel.client.launcher import (
    FAST_MODEL_PREFERENCES,
    REASON_MODEL_PREFERENCES,
    _shutdown,
    build_hub_command,
    build_worker_command,
    detect_model,
    plan_team,
    run_team,
)


def _provider_of(argv: list[str]) -> str | None:
    """Return the ``--provider`` value in a planned worker argv, if present."""
    if "--provider" not in argv:
        return None
    return argv[argv.index("--provider") + 1]


def _ready(_port: int) -> bool:
    """Hub-ready stub: the launched (fake) hub is treated as listening at once."""
    return True


def _detect_with_models(
    preferred: list[str], models: list[str], *, opener: Callable[..., object] | None = None
) -> str | None:
    body = json.dumps({"models": [{"name": name} for name in models]}).encode("utf-8")
    with LocalHttpResponder(body=body) as server:
        detected = detect_model(preferred, base_url=server.url, opener=opener)
        assert [(request.method, request.path) for request in server.requests] == [
            ("GET", "/api/tags")
        ]
    return detected


def _python_command(source: str) -> list[str]:
    return [sys.executable, "-c", source]


def _launching_popen_factory(
    commands: list[list[str]],
    *,
    process_type: type[subprocess.Popen[str]] = subprocess.Popen,
) -> tuple[Callable[..., subprocess.Popen[str]], list[subprocess.Popen[str]]]:
    """Start a real child for each requested command and retain its process handle."""
    iterator = iter(commands)
    launched: list[subprocess.Popen[str]] = []

    def popen(_argv: list[str], **kwargs: Any) -> subprocess.Popen[str]:
        # Honour the launcher's own stream settings, so a pipe it asked for is real.
        proc = process_type(next(iterator), **kwargs)
        launched.append(proc)
        return proc

    return popen, launched


# --- detect_model ------------------------------------------------------------


@pytest.mark.parametrize("opener", [None, urllib.request.urlopen])
def test_detect_model_match_with_tag_returns_full_name(
    opener: Callable[..., object] | None,
) -> None:
    """Read the same model from a local server through either supported opener."""
    got = _detect_with_models(["gemma3:4b"], ["gemma3:4b", "llama3:latest"], opener=opener)
    assert got == "gemma3:4b"


def test_detect_model_match_without_tag_returns_family() -> None:
    got = _detect_with_models(["llama3"], ["llama3:latest"])
    assert got == "llama3"


def test_detect_model_substring_match() -> None:
    got = _detect_with_models(["gemma"], ["my-gemma:1b"])
    assert got == "my-gemma"


def test_detect_model_falls_back_to_first_installed() -> None:
    got = _detect_with_models(["absent"], ["foo:1b"])
    assert got == "foo"


def test_detect_model_none_when_empty() -> None:
    assert _detect_with_models(["x"], []) is None


def test_detect_model_none_on_error() -> None:
    """Unreachable and refusing local providers both leave the offline path usable."""
    assert detect_model(["x"], base_url=f"http://127.0.0.1:{free_port()}") is None
    refusals: list[urllib.error.HTTPError] = []

    def observe_refusal(url: str, *, timeout: float) -> object:
        """Keep the real HTTP response to check its lifetime after detection."""
        try:
            return urllib.request.urlopen(url, timeout=timeout)
        except urllib.error.HTTPError as refusal:
            refusals.append(refusal)
            raise

    with LocalHttpResponder(body=b"provider unavailable", status=503) as server:
        assert detect_model(["x"], base_url=server.url, opener=observe_refusal) is None
        assert len(refusals) == 1
        assert refusals[0].closed


# --- command builders --------------------------------------------------------


def test_build_hub_command() -> None:
    cmd = build_hub_command(8876)
    assert cmd[1:] == ["-m", "synapse_channel.cli", "hub", "--port", "8876"]


def test_build_worker_command() -> None:
    cmd = build_worker_command("FAST", "llama3", "ws://localhost:8876")
    assert "worker" in cmd
    assert "--name" in cmd and "FAST" in cmd
    assert "--model" in cmd and "llama3" in cmd
    assert "ws://localhost:8876" in cmd


# --- plan_team ---------------------------------------------------------------


def test_plan_team_hub_only_when_no_workers() -> None:
    specs = plan_team(8876, no_workers=True)
    assert [label for label, _ in specs] == ["hub"]


def test_plan_team_single_worker_when_models_match() -> None:
    specs = plan_team(8876, detect=lambda prefs: "m")
    assert [label for label, _ in specs] == ["hub", "FAST"]


def test_plan_team_two_workers_when_models_differ() -> None:
    def detect(prefs: list[str]) -> str:
        return "fast" if prefs == FAST_MODEL_PREFERENCES else "reason"

    specs = plan_team(8876, detect=detect)
    assert [label for label, _ in specs] == ["hub", "FAST", "REASON"]
    reason_cmd = specs[2][1]
    assert "reason" in reason_cmd


def test_plan_team_respects_explicit_models() -> None:
    specs = plan_team(8876, fast_model="x", reason_model="y")
    fast_cmd = specs[1][1]
    reason_cmd = specs[2][1]
    assert "x" in fast_cmd
    assert "y" in reason_cmd


def test_plan_team_falls_back_to_offline_rule_worker_when_no_model() -> None:
    # Ollama offers nothing and no model was requested: one deterministic rule
    # worker, no --model (the rule provider needs none), no dead Ollama worker.
    specs = plan_team(8876, detect=lambda prefs: None)
    assert [label for label, _ in specs] == ["hub", "FAST"]
    argv = specs[1][1]
    assert _provider_of(argv) == "rule"
    assert "--model" not in argv


def test_plan_team_keeps_ollama_when_a_model_is_explicit_despite_empty_detect() -> None:
    # An explicit --model means the operator wants a real Ollama worker even
    # when detection comes back empty; the rule fallback must not hijack it.
    specs = plan_team(8876, fast_model="mistral", detect=lambda prefs: None)
    assert [label for label, _ in specs] == ["hub", "FAST"]
    argv = specs[1][1]
    assert _provider_of(argv) == "ollama"
    assert "--model" in argv and "mistral" in argv


def test_plan_team_prefixes_worker_names() -> None:
    def detect(prefs: list[str]) -> str:
        return "fast" if prefs == FAST_MODEL_PREFERENCES else "reason"

    specs = plan_team(8876, prefix="remanentia/", detect=detect)
    assert [label for label, _ in specs] == ["hub", "remanentia/FAST", "remanentia/REASON"]
    # The prefixed name is also what the worker registers under on the hub.
    assert "remanentia/FAST" in specs[1][1]
    assert "remanentia/REASON" in specs[2][1]
    # The reasoning preference list is still consulted.
    assert REASON_MODEL_PREFERENCES  # sanity: constant is populated


# --- _shutdown ---------------------------------------------------------------


def test_shutdown_terminates_running_kills_stubborn_and_skips_exited(tmp_path: Path) -> None:
    """Wait until the real stubborn child has installed its signal handler."""
    ready = tmp_path / "ignore-term-ready"
    running = subprocess.Popen(_python_command("import time; time.sleep(30)"), text=True)
    stubborn = subprocess.Popen(
        [
            *_python_command(
                "import signal, sys, time; from pathlib import Path; "
                "signal.signal(signal.SIGTERM, signal.SIG_IGN); "
                "Path(sys.argv[1]).touch(); time.sleep(30)"
            ),
            str(ready),
        ],
        text=True,
    )
    already_done = subprocess.Popen(_python_command(""), text=True)

    try:
        already_done.wait(timeout=HANG_GUARD_SECONDS)
        deadline = time.monotonic() + HANG_GUARD_SECONDS
        while not ready.exists() and stubborn.poll() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ready.is_file()
        _shutdown([("a", running), ("b", stubborn), ("c", already_done)], timeout_seconds=0.05)
        assert running.poll() is not None
        assert stubborn.poll() is not None
        if os.name == "posix":
            assert stubborn.returncode == -signal.SIGKILL
        assert already_done.poll() == 0
    finally:
        for proc in (running, stubborn, already_done):
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=HANG_GUARD_SECONDS)


# --- run_team ----------------------------------------------------------------


def test_run_team_returns_exit_code_of_first_dead_child(
    capsys: pytest.CaptureFixture[str],
) -> None:
    popen, launched = _launching_popen_factory(
        [
            _python_command("import time; time.sleep(30)"),
            _python_command("import sys; sys.exit(3)"),
        ]
    )
    result = run_team(
        9999,
        prefix="--help$(touch injected)",
        popen=popen,
        sleep=lambda _seconds: time.sleep(0.05),
        detect=lambda prefs: "m",
        is_hub_ready=_ready,
    )
    assert result == 3
    assert all(proc.poll() is not None for proc in launched)
    out = capsys.readouterr().out
    assert "--uri=ws://localhost:9999 --name=USER" in out
    assert "--target='--help$(touch injected)FAST' -- \"status?\"" in out


def test_default_team_children_have_closed_input_and_unblocked_output() -> None:
    """The default launcher leaves caller input alone and forwards a chatty child's output."""
    child = (
        "import sys; data = sys.stdin.buffer.read(1); "
        "sys.stdout.write('x' * 1_000_000); "
        "sys.stderr.write('child diagnostic\\n'); sys.exit(5 if data else 4)"
    )
    driver = f"""
import sys
import time
from unittest.mock import patch
from synapse_channel import run_team

with patch(
    "synapse_channel.client.launcher.plan_team",
    return_value=[("hub", [sys.executable, "-c", {child!r}])],
):
    raise SystemExit(run_team(
        9999,
        no_workers=True,
        is_hub_ready=lambda _: True,
        sleep=lambda _: time.sleep(0.05),
    ))
"""
    result = subprocess.run(
        _python_command(driver),
        env=_candidate_environment(None),
        input="caller input\n",
        capture_output=True,
        text=True,
        check=False,
        timeout=HANG_GUARD_SECONDS,
    )
    assert result.returncode == 4, result.stderr
    assert "x" * 1_000_000 in result.stdout
    assert result.stderr == "child diagnostic\n"


def test_ready_banner_does_not_bind_two_USER_names(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The listener owns the name USER; the one-shot send must NOT also bind USER
    # (two owners of one name → hub 4009). Regression for the quickstart blocker.
    popen, _launched = _launching_popen_factory([_python_command("import sys; sys.exit(0)")])
    run_team(
        9999,
        no_workers=True,
        popen=popen,
        sleep=lambda _seconds: time.sleep(0.02),
        is_hub_ready=_ready,
    )
    lines = capsys.readouterr().out.splitlines()
    listen_line = next(line for line in lines if "synapse listen" in line)
    send_line = next(line for line in lines if "synapse send" in line)
    assert "--name=USER" in listen_line
    assert "--name" not in send_line


def test_run_team_warns_and_uses_rule_worker_when_ollama_absent(
    capsys: pytest.CaptureFixture[str],
) -> None:
    popen, launched = _launching_popen_factory(
        [
            _python_command("import time; time.sleep(30)"),  # hub
            _python_command("import sys; sys.exit(0)"),  # offline rule worker
        ]
    )
    result = run_team(
        9999,
        popen=popen,
        sleep=lambda _seconds: time.sleep(0.05),
        detect=lambda prefs: None,  # Ollama offers nothing
        is_hub_ready=_ready,
    )
    assert result == 1  # the worker's zero exit maps to one
    out = capsys.readouterr().out
    assert "No Ollama model detected" in out
    assert "rule-based worker" in out
    assert all(proc.poll() is not None for proc in launched)


def test_run_team_polls_again_while_children_alive() -> None:
    popen, launched = _launching_popen_factory(
        [
            _python_command("import time; time.sleep(30)"),
            _python_command("import sys, time; time.sleep(0.08); sys.exit(5)"),
        ]
    )
    result = run_team(
        9999,
        popen=popen,
        sleep=lambda _seconds: time.sleep(0.05),
        detect=lambda prefs: "m",
        is_hub_ready=_ready,
    )
    assert result == 5
    assert all(proc.poll() is not None for proc in launched)


def test_run_team_maps_zero_exit_to_one() -> None:
    popen, launched = _launching_popen_factory([_python_command("")])
    result = run_team(
        9999,
        no_workers=True,
        popen=popen,
        sleep=lambda _seconds: time.sleep(0.02),
        is_hub_ready=_ready,
    )
    assert result == 1
    assert all(proc.poll() is not None for proc in launched)


def test_run_team_handles_keyboard_interrupt() -> None:
    popen, launched = _launching_popen_factory([_python_command("import time; time.sleep(30)")])

    def interrupting_sleep(seconds: float) -> None:
        raise KeyboardInterrupt

    result = run_team(
        9999,
        no_workers=True,
        popen=popen,
        sleep=interrupting_sleep,
        is_hub_ready=_ready,
    )
    assert result == 0
    assert all(proc.poll() is not None for proc in launched)


def test_run_team_aborts_when_the_hub_never_binds(capsys: pytest.CaptureFixture[str]) -> None:
    # An honest READY banner: if the hub never starts listening, don't print
    # join instructions for a dead hub — report the failure and exit non-zero.
    popen, launched = _launching_popen_factory([_python_command("import time; time.sleep(30)")])
    result = run_team(
        9999,
        no_workers=True,
        popen=popen,
        sleep=lambda _seconds: time.sleep(0.001),
        is_hub_ready=lambda _port: False,
    )
    assert result == 1
    captured = capsys.readouterr()
    assert "failed to start listening" in captured.err
    assert "--- READY ---" not in captured.out
    assert all(proc.poll() is not None for proc in launched)  # the dead hub was shut down


def test_hub_is_listening_reports_connect_success_and_failure() -> None:
    from synapse_channel.client.launcher import _hub_is_listening

    class _Socket:
        def __enter__(self) -> _Socket:
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

    assert _hub_is_listening(1234, connect=lambda _addr, timeout: _Socket()) is True

    def _refuse(_addr: object, timeout: float) -> _Socket:
        raise OSError("connection refused")

    assert _hub_is_listening(1234, connect=_refuse) is False


def test_run_team_kills_and_reaps_a_child_after_an_unexpected_terminate_error() -> None:
    """A failed termination still leaves the launcher's actual child reaped on return."""
    attempts: list[int] = []

    class RefusesTerminate(subprocess.Popen[str]):
        """Keep OS-backed kill and wait operations, forcing only the termination error."""

        def terminate(self) -> None:
            """Record the launcher's first attempt and raise an unexpected error."""
            attempts.append(self.pid)
            raise RuntimeError("terminate failed")

    def interrupt(_seconds: float) -> None:
        """Ask the launcher to shut down after its hub is ready."""
        raise KeyboardInterrupt

    popen, launched = _launching_popen_factory(
        [_python_command("import time; time.sleep(30)")], process_type=RefusesTerminate
    )
    try:
        assert run_team(no_workers=True, popen=popen, sleep=interrupt, is_hub_ready=_ready) == 0
        (child,) = launched
        assert attempts == [child.pid]
        assert child.returncode is not None and child.returncode != 0
    finally:
        for child in launched:
            child.kill()
            child.wait(timeout=HANG_GUARD_SECONDS)
