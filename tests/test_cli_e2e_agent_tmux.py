# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
"""End-to-end journey: the tmux wake transport drives a real tmux pane.

``synapse agent-tmux`` bridges a Synapse wake to a terminal coding agent by safely
pasting a fixed prompt into a verified idle composer. The unit suite exercises the module
with an injected command runner; this journey instead starts real throwaway tmux
sessions, runs ``start``/``status``/``wake`` and the supervised ``wait`` boundary
as the packaged CLI, and captures the pane to prove the fixed, payload-free prompt
actually lands. Ordinary tests use harmless local fixtures and need no provider.
One explicit opt-in smoke test launches the real Codex TUI to cover its asynchronous
startup boundary. The whole file skips when ``tmux`` is not installed.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from typing import Any

import pytest

from _platform_caps import requires_proc
from cli_e2e_helpers import (
    WAIT_FOR_THE_HUB,
    _candidate_environment,
    _release,
    _stop,
    isolated_hub,
    run_cli,
)
from hang_guard import HANG_GUARD_SECONDS
from home_redirect import redirect_home
from synapse_channel.agent_tmux import (
    PANE_CAPTURE_MAX_CHARS,
    build_wake_prompt,
    inject_wake,
    status,
)
from synapse_channel.agent_tmux_registry import registry_path
from synapse_channel.agent_tmux_types import AgentTmuxConfig
from synapse_channel.agent_tmux_wait import wait_and_wake

_TMUX = shutil.which("tmux")
_CODEX = shutil.which("codex")
_OPENCODE = shutil.which("opencode")
pytestmark = pytest.mark.skipif(_TMUX is None, reason="tmux is not installed")

_IDENTITY = "E2EAGENT"


@pytest.fixture
def _tmux_runtime_base(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest, tmp_path: Path
) -> str | None:
    """Return the original runtime root, optionally beside a long temporary root."""
    runtime_base = os.environ.get("XDG_RUNTIME_DIR") or None
    if getattr(request, "param", False):
        runtime_base = runtime_base or tempfile.gettempdir()
        long_tmpdir = tmp_path / ("tmp-" + "x" * 108)
        long_tmpdir.mkdir()
        monkeypatch.setenv("TMPDIR", str(long_tmpdir))
        monkeypatch.setenv("XDG_RUNTIME_DIR", runtime_base)
        monkeypatch.setattr(tempfile, "tempdir", None)
        assert tempfile.gettempdir() == str(long_tmpdir)
    return runtime_base


def _tmux_socket_path(directory: Path) -> Path:
    """Reject paths that would exceed the Unix-domain socket address budget."""
    path = directory / "tmux.sock"
    length = len(os.fsencode(path))
    if length > 100:
        raise ValueError(
            f"Disposable tmux socket path needs {length} bytes (limit 100). "
            "Set XDG_RUNTIME_DIR to a shorter writable directory."
        )
    return path


@pytest.fixture(autouse=True)
def _isolated_pane_runtime(
    monkeypatch: pytest.MonkeyPatch, _tmux_runtime_base: str | None
) -> Iterator[None]:
    """Give each test its own agent registry and tmux server."""
    assert _TMUX is not None
    with tempfile.TemporaryDirectory(prefix="syn-tmux-", dir=_tmux_runtime_base) as runtime:
        directory = Path(runtime)
        socket_path = _tmux_socket_path(directory)
        client = directory / "tmux"
        client.write_text(
            "#!/bin/sh\n"
            f"exec env -u TMUX -u TMUX_PANE {shlex.quote(_TMUX)} "
            f'-S {shlex.quote(str(socket_path))} "$@"\n',
            encoding="utf-8",
        )
        client.chmod(0o700)
        monkeypatch.setattr(sys.modules[__name__], "_TMUX", str(client))
        monkeypatch.setenv("PATH", runtime + os.pathsep + os.environ.get("PATH", ""))
        monkeypatch.setenv("XDG_RUNTIME_DIR", runtime)
        monkeypatch.delenv("TMUX", raising=False)
        monkeypatch.delenv("TMUX_PANE", raising=False)
        try:
            yield
        finally:
            subprocess.run(
                [str(client), "kill-server"],
                capture_output=True,
                check=False,
                timeout=HANG_GUARD_SECONDS,
            )


def _harmless_provider(tmp_path: Path) -> Path:
    """Create a task-owned Codex-shaped idle composer without provider access."""
    provider = tmp_path / "codex-fixture"
    provider.write_text(
        "#!/bin/sh\nprintf '\\033[999B› \\n'\nwhile IFS= read -r line; do\n"
        "  printf '%s\\n› \\n' \"$line\"\ndone\n",
        encoding="utf-8",
    )
    provider.chmod(0o700)
    return provider


def _recording_provider(tmp_path: Path) -> tuple[Path, Path]:
    """Create an idle composer that records each actually submitted line."""
    provider = tmp_path / "codex-fixture-recording"
    submissions = tmp_path / "codex-fixture-recording.submissions"
    provider.write_text(
        "#!/bin/sh\nprintf '\\033[999B› \\n'\nwhile IFS= read -r line; do\n"
        '  printf \'%s\\n\' "$line" >> "$0.submissions"\n'
        "  printf '%s\\n› \\n' \"$line\"\ndone\n",
        encoding="utf-8",
    )
    provider.chmod(0o700)
    return provider, submissions


def _modal_provider(tmp_path: Path) -> Path:
    """Create a task-owned approval chooser that records any submitted key."""
    provider = tmp_path / "codex-fixture-modal"
    provider.write_text(
        "#!/bin/sh\nprintf '\\n\\n\\n\\n\\n\\n\\n\\n\\n\\n"
        "\\n\\n\\n\\n\\n\\nAllow Codex to run this command?\\n› 1. Yes\\n  2. No\\n'\n"
        "if IFS= read -r selection; then printf 'SELECTED=%s\\n' \"$selection\"; fi\n",
        encoding="utf-8",
    )
    provider.chmod(0o700)
    return provider


def _capture_pane(session: str) -> str:
    """Return the visible text of ``session``'s active pane.

    ``-J`` rejoins lines tmux hard-wrapped at the pane width, so a long prompt is
    read back as the single logical line it was typed as rather than split
    mid-word at the 80-column boundary.
    """
    assert _TMUX is not None
    proc = subprocess.run(  # fixed tmux args, test-only
        [_TMUX, "capture-pane", "-t", session, "-p", "-J"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout


def _wait_for_idle_fixture(session: str) -> str:
    """Wait briefly for the task-owned provider to render its idle marker."""
    for _ in range(40):
        pane = _capture_pane(session)
        if "›" in pane:
            return pane
        time.sleep(0.025)
    return _capture_pane(session)


def _kill_session(session: str) -> None:
    """Tear down ``session`` if it still exists, ignoring absence."""
    assert _TMUX is not None
    subprocess.run(  # fixed tmux args, test-only
        [_TMUX, "kill-session", "-t", session],
        capture_output=True,
        text=True,
        check=False,
    )


@contextmanager
def _throwaway_session() -> Iterator[str]:
    """Yield a unique tmux session name and guarantee its teardown."""
    session = f"synapse-e2e-{uuid.uuid4().hex[:12]}"
    try:
        yield session
    finally:
        _kill_session(session)


def _normalise(text: str) -> str:
    """Collapse whitespace so tmux's pane line-wrapping does not defeat matching."""
    return " ".join(text.split())


@pytest.mark.parametrize(
    "_tmux_runtime_base",
    [pytest.param(False, id="ambient-tmpdir"), pytest.param(True, id="long-tmpdir")],
    indirect=True,
)
def test_agent_tmux_starts_reports_and_injects_the_fixed_prompt(tmp_path: Path) -> None:
    """``agent-tmux`` stands up a pane, reports it live, and wakes it for real."""
    harmless_command = str(_harmless_provider(tmp_path))
    with _throwaway_session() as session:
        common = [
            "--identity",
            _IDENTITY,
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            harmless_command,
        ]

        started = run_cli("agent-tmux", "start", *common)
        assert started.ok(), started.output
        assert "started" in started.stdout
        assert _TMUX is not None
        socket_path = subprocess.run(
            [_TMUX, "display-message", "-p", "-t", session, "#{socket_path}"],
            env={**os.environ, "TMUX": str(tmp_path / "foreign.sock") + ",1,0"},
            capture_output=True,
            text=True,
            check=True,
            timeout=HANG_GUARD_SECONDS,
        ).stdout.strip()
        assert Path(socket_path) == Path(os.environ["XDG_RUNTIME_DIR"]) / "tmux.sock"

        health = run_cli("agent-tmux", "status", *common)
        assert health.ok(), health.output
        assert "online" in health.stdout
        assert "active" in health.stdout
        pane_before = _wait_for_idle_fixture(session)
        assert "›" in pane_before, repr(pane_before)

        woken = run_cli("agent-tmux", "wake", *common, "--submit-delay", "0.1")
        assert woken.ok(), woken.output
        assert "consumption observed" in woken.stdout

        # The pane received the fixed routing prompt — payload-free by design, so a
        # remote sender cannot inject terminal text through the wake path.
        pane = _normalise(_capture_pane(session))
        assert _normalise(build_wake_prompt(_IDENTITY)) in pane
        assert _IDENTITY in pane
        assert "continue any active user-directed task" in pane
        assert "wait only when otherwise idle" in pane
        assert "; stop and wait." not in pane


@pytest.mark.parametrize("argument", ['a "quoted" end"', "it's", "$HOME 'x'", "plain words"])
def test_status_reads_an_agent_command_with_any_argument(tmp_path: Path, argument: str) -> None:
    """The quotes of an argument hide neither the agent nor the state of its pane."""
    provider = str(_harmless_provider(tmp_path))
    with _throwaway_session() as session:
        target = ["--identity", _IDENTITY, "--session", session, "--cwd", str(tmp_path)]
        command = ["--agent-command", shlex.join([provider, argument])]
        started = run_cli("agent-tmux", "start", *target, *command)
        assert started.ok(), started.output
        health = run_cli("agent-tmux", "status", *target, *command)
        assert health.ok(), health.output
        assert "agent pane: active" in health.stdout


def test_status_answers_for_a_command_that_only_a_shell_can_read(tmp_path: Path) -> None:
    """A start command that cannot be split into words shows no agent, and no traceback."""
    assert _TMUX is not None
    provider = str(_harmless_provider(tmp_path))
    with _throwaway_session() as session:
        subprocess.run(
            [_TMUX, "new-session", "-d", "-s", session, "-e", "SYN_PROJECT=" + _IDENTITY]
            + ["-e", "SYN_IDENTITY=" + _IDENTITY, f"sleep 600 # {provider} isn't started"],
            env={**os.environ, "SHELL": "/bin/sh"},
            check=True,
            timeout=HANG_GUARD_SECONDS,
        )
        target = ["--identity", _IDENTITY, "--session", session, "--cwd", str(tmp_path)]
        health = run_cli("agent-tmux", "status", *target, "--agent-command", provider)
        assert health.returncode == 1, health.output
        assert "session binding: verified" in health.stdout, health.output
        assert "agent pane: inactive" in health.stdout
        assert health.stderr == ""


def test_tmux_socket_path_refuses_an_overlong_address(tmp_path: Path) -> None:
    """Fail with an actionable diagnostic before starting a tmux client."""
    with pytest.raises(ValueError, match=r"bytes \(limit 100\).*XDG_RUNTIME_DIR"):
        _tmux_socket_path(tmp_path / ("é" * 70))


def test_agent_tmux_status_reports_a_missing_session() -> None:
    """``status`` on a session that was never created reports it missing and fails."""
    with _throwaway_session() as session:
        health = run_cli(
            "agent-tmux",
            "status",
            "--identity",
            _IDENTITY,
            "--session",
            session,
            "--cwd",
            ".",
            "--agent-command",
            "codex-fixture",
        )
        # A missing session is a health failure, so status exits non-zero.
        assert not health.ok(), health.output
        assert "missing" in health.stdout


def test_pending_wake_does_not_start_a_missing_target_or_a_waiter(tmp_path: Path) -> None:
    with _throwaway_session() as session:
        config = AgentTmuxConfig(
            identity="E2E/missing",
            session=session,
            cwd=tmp_path,
            registry_dir=tmp_path / "registry",
        )
        path = registry_path(config)
        path.write_text(json.dumps({"pending_wake": True}), encoding="utf-8")
        assert wait_and_wake(config, max_wakes=1) == 1
        assert json.loads(path.read_text())["pending_wake"] is True


def test_native_environment_wrapper_keeps_provider_recognition_and_single_submit(
    tmp_path: Path,
) -> None:
    provider, submissions = _recording_provider(tmp_path)
    with _throwaway_session() as session:
        common = [
            "--identity",
            _IDENTITY,
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            f"env -- {shlex.quote(str(provider))}",
        ]
        started = run_cli("agent-tmux", "start", *common)
        assert started.ok(), started.output
        assert "›" in _wait_for_idle_fixture(session)
        woken = run_cli("agent-tmux", "wake", *common, "--submit-delay", "0.1")
        assert woken.ok(), woken.output
        assert "consumption observed" in woken.stdout
        pane = _normalise(_capture_pane(session))
        assert _normalise(build_wake_prompt(_IDENTITY)) in pane
        assert submissions.read_text(encoding="utf-8").splitlines() == [
            build_wake_prompt(_IDENTITY)
        ]


def test_pending_wake_keeps_foreign_native_pane_untouched(tmp_path: Path) -> None:
    provider = _harmless_provider(tmp_path)
    with _throwaway_session() as session:
        started = run_cli(
            "agent-tmux",
            "start",
            "--identity",
            "E2E/owner",
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            str(provider),
        )
        assert started.ok(), started.output
        before = _wait_for_idle_fixture(session)
        config = AgentTmuxConfig(
            identity="E2E/other",
            session=session,
            cwd=tmp_path,
            registry_dir=tmp_path / "registry",
            agent_command=(str(provider),),
        )
        path = registry_path(config)
        path.write_text(json.dumps({"pending_wake": True}), encoding="utf-8")

        assert wait_and_wake(config, max_wakes=1) == 4

        assert _capture_pane(session) == before
        assert json.loads(path.read_text())["pending_wake"] is True


def test_pending_wake_preserves_a_bound_pane_without_the_expected_agent(tmp_path: Path) -> None:
    with _throwaway_session() as session:
        started = run_cli(
            "agent-tmux",
            "start",
            "--identity",
            "E2E/owner",
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            "sleep 60",
        )
        assert started.ok(), started.output
        config = AgentTmuxConfig(
            identity="E2E/owner",
            session=session,
            cwd=tmp_path,
            registry_dir=tmp_path / "registry",
            agent_command=("missing-agent",),
        )
        path = registry_path(config)
        path.write_text(json.dumps({"pending_wake": True}), encoding="utf-8")
        assert wait_and_wake(config, max_wakes=1) == 1
        assert json.loads(path.read_text())["pending_wake"] is True


def test_pending_modal_wake_stops_after_real_connection_failures(tmp_path: Path) -> None:
    """A refused hub connection cannot clear a hint or select a native approval modal."""
    provider = _modal_provider(tmp_path)
    waits: list[int] = []

    def run(args: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        """Observe the actual wait child without changing its result."""
        result = subprocess.run(args, **kwargs, timeout=HANG_GUARD_SECONDS)
        if args[1] == "wait":
            waits.append(result.returncode)
        return result

    with _throwaway_session() as session, socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        started = run_cli(
            "agent-tmux",
            "start",
            "--identity",
            _IDENTITY,
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            str(provider),
        )
        assert started.ok(), started.output
        before = _wait_for_idle_fixture(session)
        assert "Allow Codex" in before
        config = AgentTmuxConfig(
            identity=_IDENTITY,
            session=session,
            cwd=tmp_path,
            agent_command=(str(provider),),
            synapse_bin=str(Path(sys.executable).parent / "synapse"),
            uri=f"ws://127.0.0.1:{reserved.getsockname()[1]}",
            registry_dir=tmp_path / "registry",
        )
        path = registry_path(config)
        path.write_text(json.dumps({"pending_wake": True}), encoding="utf-8")

        result = wait_and_wake(
            config,
            runner=run,
            max_wakes=1,
            max_wait_failures=2,
            retry_base=0.01,
            retry_cap=0.01,
            retry_jitter=0,
        )

        assert len(waits) == 2 and all(code not in {0, 2} for code in waits)
        assert result == waits[-1]
        assert json.loads(path.read_text())["pending_wake"] is True
        assert _capture_pane(session) == before


def test_pending_wake_keeps_its_hint_when_native_paste_loses_the_target(tmp_path: Path) -> None:
    """A real pane disappearance propagates paste failure without claiming consumption."""
    provider, submissions = _recording_provider(tmp_path)
    identity = "E2ERACE/" + uuid.uuid4().hex
    buffers: list[str] = []
    with _throwaway_session() as session:
        started = run_cli(
            "agent-tmux",
            "start",
            "--identity",
            identity,
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            str(provider),
        )
        assert started.ok(), started.output
        assert "›" in _wait_for_idle_fixture(session)
        config = AgentTmuxConfig(
            identity=identity,
            session=session,
            cwd=tmp_path,
            agent_command=(str(provider),),
            registry_dir=tmp_path / "registry",
        )
        path = registry_path(config)
        path.write_text(json.dumps({"pending_wake": True}), encoding="utf-8")

        def run(args: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
            """Remove only this fixture's target immediately before the real paste."""
            if args[1] == "paste-buffer":
                buffers.append(args[args.index("-b") + 1])
                _kill_session(session)
            return subprocess.run(args, **kwargs, timeout=HANG_GUARD_SECONDS)

        try:
            result = wait_and_wake(config, runner=run, max_wakes=1)
            assert result != 0
            assert len(buffers) == 1
            assert json.loads(path.read_text())["pending_wake"] is True
            assert not submissions.exists()
        finally:
            assert _TMUX is not None
            for name in buffers:
                subprocess.run(
                    [_TMUX, "delete-buffer", "-b", name],
                    capture_output=True,
                    check=False,
                    timeout=HANG_GUARD_SECONDS,
                )


def _holds_all_oversized_output(capture: str) -> bool:
    """Return whether the pane is over the bound and ends with the provider's last line.

    Crossing the bound is not enough: output still arriving after the capture
    would change the pane, and the test compares the pane before and after a wake.
    """
    return len(capture) > PANE_CAPTURE_MAX_CHARS and capture.rstrip().endswith("›")


def test_oversized_native_capture_keeps_the_wake_pending_without_input(tmp_path: Path) -> None:
    """An actual oversized viewport cannot authorize a paste or an idle classification."""
    provider = tmp_path / "codex-fixture-large"
    provider.write_text(
        f"#!{sys.executable}\nimport sys\n"
        f"print('x' * {PANE_CAPTURE_MAX_CHARS + 1000}, flush=True)\n"
        "print('› ', flush=True)\nsys.stdin.read()\n",
        encoding="utf-8",
    )
    provider.chmod(0o700)
    with _throwaway_session() as session:
        started = run_cli(
            "agent-tmux",
            "start",
            "--identity",
            _IDENTITY,
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            str(provider),
        )
        assert started.ok(), started.output
        assert _TMUX is not None
        subprocess.run(
            [_TMUX, "resize-window", "-t", session, "-x", "1000", "-y", "100"],
            capture_output=True,
            check=True,
            timeout=HANG_GUARD_SECONDS,
        )
        deadline = time.monotonic() + HANG_GUARD_SECONDS
        while not _holds_all_oversized_output(before := _capture_pane(session)):
            assert time.monotonic() < deadline, before[-200:]
            time.sleep(0.025)
        config = AgentTmuxConfig(
            identity=_IDENTITY,
            session=session,
            cwd=tmp_path,
            agent_command=(str(provider),),
            registry_dir=tmp_path / "registry",
        )

        registry_path(config).write_text("[]", encoding="utf-8")
        snapshot = status(config)
        refused = inject_wake(config)

        assert snapshot.agent_active and snapshot.binding_valid
        assert snapshot.pane_state == "unknown"
        assert refused.returncode == 0 and not refused.injected
        assert "capture exceeded the safety bound" in refused.detail
        assert json.loads(registry_path(config).read_text())["pending_wake"] is True
        assert _capture_pane(session) == before


def test_agent_tmux_wake_queues_without_selecting_a_real_tmux_modal(tmp_path: Path) -> None:
    """A deterministic approval chooser receives no paste and no submit key."""
    modal_command = str(_modal_provider(tmp_path))
    with _throwaway_session() as session:
        common = [
            "--identity",
            _IDENTITY,
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            modal_command,
        ]
        started = run_cli("agent-tmux", "start", *common)
        assert started.ok(), started.output
        pane = _wait_for_idle_fixture(session)
        assert "Allow Codex" in pane

        woken = run_cli("agent-tmux", "wake", *common, "--submit-delay", "0")

        assert woken.ok(), woken.output
        assert "wake queued:" in woken.stdout
        pane = _capture_pane(session)
        assert "SELECTED=" not in pane
        assert _normalise(build_wake_prompt(_IDENTITY)) not in _normalise(pane)


def test_agent_tmux_refuses_cross_identity_reuse_of_a_live_session(tmp_path: Path) -> None:
    """Start, status, and wake all fail closed for a foreign live pane."""
    harmless_command = str(_harmless_provider(tmp_path))
    with _throwaway_session() as session:
        owner = [
            "--identity",
            "CORE/agent-a",
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            harmless_command,
        ]
        foreign = [
            "--identity",
            "FLEET/agent-b",
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            harmless_command,
        ]

        started = run_cli("agent-tmux", "start", *owner)
        assert started.ok(), started.output

        second_start = run_cli("agent-tmux", "start", *foreign)
        foreign_status = run_cli("agent-tmux", "status", *foreign)
        foreign_wake = run_cli("agent-tmux", "wake", *foreign, "--submit-delay", "0")

        assert not second_start.ok()
        assert "binding mismatch" in second_start.stdout
        assert not foreign_status.ok()
        assert "session binding: refused" in foreign_status.stdout
        assert not foreign_wake.ok()
        assert "refusing wake injection" in foreign_wake.stdout
        pane = _normalise(_capture_pane(session))
        assert _normalise(build_wake_prompt("FLEET/agent-b")) not in pane


def test_agent_tmux_wait_starts_and_verifies_a_missing_provider(tmp_path: Path) -> None:
    """``wait`` establishes its provider before it can register with the hub."""
    harmless_command = str(_harmless_provider(tmp_path))
    with _throwaway_session() as session:
        waited = run_cli(
            "agent-tmux",
            "wait",
            "--identity",
            _IDENTITY,
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            harmless_command,
            "--max-wakes",
            "0",
        )
        assert waited.ok(), waited.output

        health = run_cli(
            "agent-tmux",
            "status",
            "--identity",
            _IDENTITY,
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            harmless_command,
        )
        assert health.ok(), health.output
        assert "tmux session: online" in health.stdout
        assert "agent pane: active" in health.stdout


def test_isolated_hub_reports_the_actual_startup_refusal(tmp_path: Path) -> None:
    """Expose the real CLI error if the fixture cannot start a hub."""
    with (
        pytest.raises(
            RuntimeError, match=r"exited with code 2 before publishing[\s\S]+invalid choice"
        ),
        ExitStack() as stack,
    ):
        stack.enter_context(
            isolated_hub(tmp_path, extra_args=("--log-format", "invalid-format"), ready_timeout=30)
        )


def test_isolated_hub_reports_a_live_startup_timeout(tmp_path: Path) -> None:
    """Distinguish an exhausted readiness budget from a process exit."""
    with (
        pytest.raises(TimeoutError, match="did not publish a loopback port within 0 seconds"),
        ExitStack() as stack,
    ):
        stack.enter_context(isolated_hub(tmp_path, ready_timeout=0))


def test_agent_tmux_wait_ignores_priority_broadcast_before_exact_wake(tmp_path: Path) -> None:
    """A real hub and tmux pane prove global priority traffic cannot inject."""
    provider, submissions = _recording_provider(tmp_path)
    harmless_command = str(provider)
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    with _throwaway_session() as session, isolated_hub(tmp_path) as hub:
        common = [
            "--identity",
            _IDENTITY,
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            harmless_command,
            "--submit-delay",
            "0",
            "--uri",
            hub.uri,
        ]
        waiter = subprocess.Popen(  # candidate CLI, test-only
            [
                sys.executable,
                "-u",
                "-m",
                "synapse_channel.cli",
                "agent-tmux",
                "wait",
                *common,
                # Keep the receiver registered while this test sends two messages;
                # bounded probe/re-registration has its own dedicated tests.
                "--pane-probe-interval",
                "30",
                "--max-wakes",
                "1",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env=_candidate_environment({"XDG_RUNTIME_DIR": str(runtime)}),
        )
        try:
            deadline = time.monotonic() + HANG_GUARD_SECONDS
            while time.monotonic() < deadline:
                who = run_cli("who", uri=hub.uri)
                if f"{_IDENTITY}-pane-rx" in who.stdout and "›" in _capture_pane(session):
                    break
                time.sleep(0.05)
            else:
                raise AssertionError("pane bridge did not become ready")

            broadcast = run_cli(
                "send",
                *WAIT_FOR_THE_HUB,
                "global priority",
                "--name",
                "A",
                "--target",
                "all",
                "--priority",
                uri=hub.uri,
            )
            assert broadcast.ok(), broadcast.output
            time.sleep(0.25)
            assert waiter.poll() is None
            assert "Synapse wake for" not in _capture_pane(session)
            assert not submissions.exists()

            directed = run_cli(
                "send",
                *WAIT_FOR_THE_HUB,
                "exact wake",
                "--name",
                "A",
                "--target",
                _IDENTITY,
                uri=hub.uri,
            )
            assert directed.ok(), directed.output
            output, _ = waiter.communicate(timeout=HANG_GUARD_SECONDS)
            assert waiter.returncode == 0, output
            pane = _normalise(_capture_pane(session))
            assert _normalise(build_wake_prompt(_IDENTITY)) in pane
            submitted = submissions.read_text(encoding="utf-8").splitlines()
            assert submitted == [build_wake_prompt(_IDENTITY)]
        finally:
            _release(waiter)


def test_agent_tmux_wait_submits_a_persisted_staged_prompt_without_repasting(
    tmp_path: Path,
) -> None:
    """A real tmux pane and CLI prove retry is at-most-once after paste."""
    assert _TMUX is not None
    provider, submissions = _recording_provider(tmp_path)
    harmless_command = str(provider)
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    cli_env = {"XDG_RUNTIME_DIR": str(runtime)}
    with _throwaway_session() as session:
        common = [
            "--identity",
            _IDENTITY,
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            harmless_command,
            "--submit-delay",
            "0",
        ]
        started = run_cli("agent-tmux", "start", *common, env=cli_env)
        assert started.ok(), started.output
        assert "›" in _wait_for_idle_fixture(session)

        prompt = build_wake_prompt(_IDENTITY)
        buffer_name = f"synapse-e2e-staged-{uuid.uuid4().hex[:8]}"
        set_buffer = subprocess.run(  # fixed tmux args, test-only
            [_TMUX, "set-buffer", "-b", buffer_name, "--", prompt],
            capture_output=True,
            text=True,
            check=False,
        )
        assert set_buffer.returncode == 0, set_buffer.stderr
        paste_buffer = subprocess.run(  # fixed tmux args, test-only
            [_TMUX, "paste-buffer", "-b", buffer_name, "-d", "-p", "-t", session],
            capture_output=True,
            text=True,
            check=False,
        )
        assert paste_buffer.returncode == 0, paste_buffer.stderr
        assert _normalise(prompt) in _normalise(_capture_pane(session))

        config = AgentTmuxConfig(
            identity=_IDENTITY,
            session=session,
            cwd=tmp_path,
            agent_command=(harmless_command,),
            registry_dir=runtime / "synapse-agent-tmux",
            submit_delay=0,
        )
        registry_path(config).write_text(
            json.dumps(
                {
                    "identity": _IDENTITY,
                    "session": session,
                    "cwd": str(tmp_path),
                    "pending_wake": True,
                    "wake_prompt_staged": True,
                }
            ),
            encoding="utf-8",
        )

        waited = run_cli(
            "agent-tmux",
            "wait",
            *common,
            "--max-wakes",
            "1",
            env=cli_env,
        )

        assert waited.ok(), waited.output
        assert submissions.read_text(encoding="utf-8").splitlines() == [prompt]
        payload = json.loads(registry_path(config).read_text(encoding="utf-8"))
        assert payload["pending_wake"] is False
        assert payload["wake_prompt_staged"] is False


@pytest.mark.skipif(
    os.environ.get("SYNAPSE_REAL_OPENCODE_TMUX_SMOKE") != "1" or _OPENCODE is None,
    reason="set SYNAPSE_REAL_OPENCODE_TMUX_SMOKE=1 with OpenCode and a real model configured",
)
def test_agent_tmux_submits_the_wake_in_a_real_opencode_mini_composer(tmp_path: Path) -> None:
    """A real mini TUI consumes the paste after hiding its empty placeholder."""
    assert _OPENCODE is not None
    identity = "E2E/opencode-mini"
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    cli_env = {"XDG_RUNTIME_DIR": str(runtime)}
    for variable, directory in (
        ("XDG_DATA_HOME", "data"),
        ("XDG_STATE_HOME", "state"),
        ("XDG_CACHE_HOME", "cache"),
        ("TMPDIR", "tmp"),
        ("SYN_HOME", "synapse"),
    ):
        path = tmp_path / directory
        path.mkdir(mode=0o700)
        cli_env[variable] = str(path)
    cli_env.update(
        OPENCODE_DISABLE_EXTERNAL_SKILLS="1",
        OPENCODE_DISABLE_CLAUDE_CODE_SKILLS="1",
        OPENCODE_DISABLE_CLAUDE_CODE_PROMPT="1",
    )
    if "OPENCODE_CONFIG" in os.environ:
        cli_env["OPENCODE_CONFIG"] = os.environ["OPENCODE_CONFIG"]
    # Existing tmux servers retain their startup environment. Set this profile
    # in the actual vendor launcher rather than relying on the CLI parent's env.
    launcher = tmp_path / "opencode-live"
    launcher.write_text(
        "#!/bin/sh\n"
        + "".join(f"export {key}={shlex.quote(value)}\n" for key, value in cli_env.items())
        + f"exec {shlex.quote(_OPENCODE)} {shlex.quote(str(tmp_path))} --mini --auto\n",
        encoding="utf-8",
    )
    launcher.chmod(0o700)
    (tmp_path / "AGENTS.md").write_text(
        "Transport test: no task is assigned. Read no files or inboxes. "
        "Answer a routing hint with READY, without tools.\n",
        encoding="utf-8",
    )
    with _throwaway_session() as session:
        common = [
            "--identity",
            identity,
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            str(launcher),
        ]
        started = run_cli("agent-tmux", "start", *common, env=cli_env)
        assert started.ok(), started.output
        assert _TMUX is not None
        subprocess.run(  # fixed args, resize only this owned native test
            [_TMUX, "resize-window", "-t", session, "-x", "80", "-y", "24"],
            check=True,
            capture_output=True,
        )
        deadline = time.monotonic() + HANG_GUARD_SECONDS
        while "Ask anything..." not in _capture_pane(session):
            assert time.monotonic() < deadline, "real OpenCode composer did not become idle"
            time.sleep(0.1)
        prompt = _normalise(build_wake_prompt(identity))
        deadline = time.monotonic() + 180
        while True:
            result = run_cli("agent-tmux", "wake", *common, "--submit-delay", "0.4", env=cli_env)
            assert result.ok(), result.output
            if "consumption observed" in result.stdout:
                break
            (tmp_path / "last-pane.txt").write_text(_capture_pane(session), encoding="utf-8")
            assert time.monotonic() < deadline, result.output + _capture_pane(session)
            time.sleep(0.1)
        pane = _normalise(_capture_pane(session))
        assert prompt in pane and pane.count(prompt) == 1
        record = json.loads((runtime / "synapse-agent-tmux/E2E_opencode-mini.json").read_text())
        assert record["pending_wake"] is False
        assert record["wake_prompt_staged"] is False


@pytest.mark.skipif(
    os.environ.get("SYNAPSE_REAL_CODEX_TMUX_SMOKE") != "1" or _CODEX is None,
    reason="set SYNAPSE_REAL_CODEX_TMUX_SMOKE=1 with Codex installed",
)
def test_agent_tmux_submits_the_wake_in_a_real_codex_composer(tmp_path: Path) -> None:
    """A real Codex TUI consumes the fixed prompt and restores its composer."""
    assert _CODEX is not None
    repository = Path(__file__).resolve().parents[1]
    identity = "SYNAPSE-CHANNEL/codex-real-tmux-smoke"
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    cli_env = {"XDG_RUNTIME_DIR": str(runtime)}
    with _throwaway_session() as session:
        common = [
            "--identity",
            identity,
            "--session",
            session,
            "--cwd",
            str(repository),
            "--agent-command",
            f"{_CODEX} --no-alt-screen",
        ]
        started = run_cli("agent-tmux", "start", *common, env=cli_env)
        assert started.ok(), started.output

        deadline = time.monotonic() + HANG_GUARD_SECONDS
        while time.monotonic() < deadline:
            if "› Ask Codex to do anything" in _capture_pane(session):
                break
            time.sleep(0.05)
        else:
            raise AssertionError("real Codex composer did not become idle")

        woken = run_cli(
            "agent-tmux",
            "wake",
            *common,
            "--submit-delay",
            "0.4",
            env=cli_env,
        )
        assert woken.ok(), woken.output
        if "consumption observed" not in woken.stdout:
            assert "queued" in woken.stdout or "unacknowledged" in woken.stdout
            recovered = run_cli(
                "agent-tmux",
                "wait",
                *common,
                "--submit-delay",
                "0.2",
                "--pane-probe-interval",
                "0.2",
                "--max-wakes",
                "1",
                env=cli_env,
                timeout=60.0,
            )
            assert recovered.ok(), recovered.output

        prompt = _normalise(build_wake_prompt(identity))
        deadline = time.monotonic() + HANG_GUARD_SECONDS
        while time.monotonic() < deadline:
            pane = _capture_pane(session)
            normalised_pane = _normalise(pane)
            if prompt in normalised_pane and "› Ask Codex to do anything" in pane:
                assert normalised_pane.count(prompt) == 1
                break
            time.sleep(0.05)
        else:
            raise AssertionError("real Codex did not consume the wake and restore its composer")

        config = AgentTmuxConfig(
            identity=identity,
            session=session,
            cwd=repository,
            agent_command=(_CODEX, "--no-alt-screen"),
            registry_dir=runtime / "synapse-agent-tmux",
        )
        payload = json.loads(registry_path(config).read_text(encoding="utf-8"))
        assert payload["last_inject_returncode"] == 0
        assert payload["pending_wake"] is False
        assert payload["wake_prompt_staged"] is False


def test_codex_tmux_alias_injects_the_same_fixed_prompt(tmp_path: Path) -> None:
    """``codex-tmux`` is the compatibility alias and wakes a pane identically.

    The Codex-named surface spells the launch override ``--codex-command`` rather
    than ``--agent-command``, but the fixed wake prompt it injects is identical.
    """
    harmless_command = str(_harmless_provider(tmp_path))
    with _throwaway_session() as session:
        common = [
            "--identity",
            _IDENTITY,
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--codex-command",
            harmless_command,
        ]

        started = run_cli("codex-tmux", "start", *common)
        assert started.ok(), started.output
        pane_before = _wait_for_idle_fixture(session)
        assert "›" in pane_before, repr(pane_before)

        woken = run_cli("codex-tmux", "wake", *common, "--submit-delay", "0.1")
        assert woken.ok(), woken.output
        assert "injected" in woken.stdout

        pane = _normalise(_capture_pane(session))
        assert _normalise(build_wake_prompt(_IDENTITY)) in pane


def _start_long_bridge(
    tmp_path: Path, session: str, uri: str, *, interval: float
) -> tuple[subprocess.Popen[str], Path]:
    """Start a pane bridge on the candidate ``synapse`` and wait until it is registered.

    The candidate executable next to the test interpreter accepts
    ``wait --exit-with-parent``, so the bridge runs its long, probed wait.
    """
    provider, submissions = _recording_provider(tmp_path)
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700, exist_ok=True)
    bridge = subprocess.Popen(  # candidate CLI, test-only
        [
            sys.executable,
            "-u",
            "-m",
            "synapse_channel.cli",
            "agent-tmux",
            "wait",
            "--identity",
            _IDENTITY,
            "--session",
            session,
            "--cwd",
            str(tmp_path),
            "--agent-command",
            str(provider),
            "--submit-delay",
            "0",
            "--uri",
            uri,
            "--pane-probe-interval",
            str(interval),
            "--synapse-bin",
            str(Path(sys.executable).parent / "synapse"),
            "--max-wakes",
            "1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=_candidate_environment({"XDG_RUNTIME_DIR": str(runtime)}),
    )
    deadline = time.monotonic() + HANG_GUARD_SECONDS
    while f"{_IDENTITY}-pane-rx" not in run_cli("who", uri=uri).stdout:
        if time.monotonic() > deadline or bridge.poll() is not None:
            _stop(bridge)
            raise AssertionError(f"pane bridge did not register: {bridge.communicate()[0]}")
        time.sleep(0.05)
    return bridge, submissions


def _receiver_gone(uri: str) -> bool:
    """Return whether the pane receiver leaves the hub at all."""
    deadline = time.monotonic() + HANG_GUARD_SECONDS
    while time.monotonic() < deadline:
        if f"{_IDENTITY}-pane-rx" not in run_cli("who", uri=uri).stdout:
            return True
        time.sleep(0.05)
    return False


def _wait_children(pid: int) -> set[int]:
    """Return the pids of ``pid``'s live child processes that run ``synapse wait``.

    A thread or child can exit between listing and reading. Its ``/proc`` entry
    then raises ``FileNotFoundError`` or, for a process that is exiting,
    ``ProcessLookupError``. Either way it is no longer a live child, so it is
    skipped.
    """
    children: set[int] = set()
    for task in Path(f"/proc/{pid}/task").iterdir():
        try:
            listed = (task / "children").read_text().split()
        except (FileNotFoundError, ProcessLookupError):
            continue
        for child in listed:
            try:
                argv = Path(f"/proc/{child}/cmdline").read_bytes().split(b"\0")
            except (FileNotFoundError, ProcessLookupError):
                continue
            if b"wait" in argv and b"--exit-with-parent" in argv:
                children.add(int(child))
    return children


def test_a_lost_pane_ends_the_long_wait_within_the_probe_interval(tmp_path: Path) -> None:
    """Killing the pane makes the bridge stop its wait, leave the hub and exit without input."""
    with _throwaway_session() as session, isolated_hub(tmp_path) as hub:
        bridge, submissions = _start_long_bridge(tmp_path, session, hub.uri, interval=0.5)
        try:
            _kill_session(session)
            # The loss is the event. The bridge is already registered, so this
            # budget does not include the time spent starting the watch.
            event_start = time.monotonic()
            output, _ = bridge.communicate(timeout=HANG_GUARD_SECONDS)
            assert bridge.returncode != 0, output
            assert time.monotonic() - event_start < 5.0
            assert _receiver_gone(hub.uri)
            assert not submissions.exists()
        finally:
            _release(bridge)


@requires_proc
def test_one_wait_process_serves_many_probe_intervals(tmp_path: Path) -> None:
    """Across many probe intervals the bridge keeps one parent-bound wait child."""
    with _throwaway_session() as session, isolated_hub(tmp_path) as hub:
        bridge, _ = _start_long_bridge(tmp_path, session, hub.uri, interval=0.2)
        try:
            seen: set[int] = set()
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                seen |= _wait_children(bridge.pid)
                time.sleep(0.05)
            assert len(seen) == 1, seen
            (child,) = seen
            argv = Path(f"/proc/{child}/cmdline").read_bytes().split(b"\0")
            assert argv[argv.index(b"--exit-with-parent") + 1] == str(bridge.pid).encode()
        finally:
            _release(bridge)


@requires_proc
def test_a_killed_bridge_takes_its_wait_and_hub_presence_with_it(tmp_path: Path) -> None:
    """``SIGKILL`` on the bridge leaves no wait process and no pane receiver behind."""
    with _throwaway_session() as session, isolated_hub(tmp_path) as hub:
        bridge, _ = _start_long_bridge(tmp_path, session, hub.uri, interval=5.0)
        (child,) = _wait_children(bridge.pid)
        bridge.kill()
        bridge.wait(timeout=HANG_GUARD_SECONDS)
        _release(bridge)
        deadline = time.monotonic() + HANG_GUARD_SECONDS
        while Path(f"/proc/{child}").exists() and b"Z" not in _state(child):
            assert time.monotonic() < deadline, "the wait outlived its bridge"
            time.sleep(0.05)
        assert _receiver_gone(hub.uri)


def _state(pid: int) -> bytes:
    """Return the scheduler state letter of ``pid``, or ``Z`` once it is gone."""
    try:
        return Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()[0]
    except (FileNotFoundError, IndexError):
        return b"Z"


def test_a_wake_for_a_lost_pane_is_not_injected_and_stays_in_the_hub(tmp_path: Path) -> None:
    """A message that arrives after the pane is gone is never typed and is not lost."""
    with _throwaway_session() as session, isolated_hub(tmp_path) as hub:
        bridge, submissions = _start_long_bridge(tmp_path, session, hub.uri, interval=30.0)
        try:
            _kill_session(session)
            sent = run_cli(
                "send",
                *WAIT_FOR_THE_HUB,
                "wake for a gone pane",
                "--name",
                "A",
                "--target",
                _IDENTITY,
                uri=hub.uri,
            )
            assert sent.ok(), sent.output
            output, _ = bridge.communicate(timeout=HANG_GUARD_SECONDS)
            assert bridge.returncode != 0, output
            assert not submissions.exists()
        finally:
            _release(bridge)
        with closing(sqlite3.connect(f"file:{hub.db_path}?mode=ro", uri=True)) as journal, journal:
            payloads = [
                json.loads(row[0])
                for row in journal.execute("SELECT payload FROM events WHERE kind = 'chat'")
            ]
        assert any(
            entry.get("target") == _IDENTITY and entry.get("payload") == "wake for a gone pane"
            for entry in payloads
        )
        # A fresh home has no cursor file. The arm anchors at the tip, names the
        # one message already addressed to this identity, and waits for live mail.
        home = tmp_path / "reader-home"
        home.mkdir()
        # Retain the process output for diagnostics if the bounded wait fails.
        output_path = home / "arm-stdout.txt"
        with output_path.open("w", encoding="utf-8") as stdout_file:
            fresh = subprocess.Popen(
                [
                    sys.executable,
                    "-u",
                    "-m",
                    "synapse_channel.cli",
                    "arm",
                    "--name",
                    _IDENTITY,
                    "--for",
                    _IDENTITY,
                    "--mailbox",
                    "--max-wakes",
                    "1",
                    "--uri",
                    hub.uri,
                ],
                stdout=stdout_file,
                stderr=subprocess.PIPE,
                text=True,
                env=_candidate_environment(redirect_home({}, home)),
            )
        try:
            deadline = time.monotonic() + HANG_GUARD_SECONDS
            while "mailbox cursor starts at" not in output_path.read_text(encoding="utf-8"):
                assert time.monotonic() < deadline, "the fresh arm did not establish its cursor"
                assert fresh.poll() is None, "the fresh arm ended before establishing its cursor"
                time.sleep(0.05)
            live = run_cli(
                "send",
                *WAIT_FOR_THE_HUB,
                "live after the anchor",
                "--name",
                "A",
                "--target",
                _IDENTITY,
                uri=hub.uri,
            )
            assert live.ok(), live.output
            _, fresh_err = fresh.communicate(timeout=HANG_GUARD_SECONDS)
        finally:
            if fresh.poll() is None:
                fresh.kill()
                fresh.communicate()
        fresh_out = output_path.read_text(encoding="utf-8")
        assert fresh.returncode == 0, fresh_err
        assert "mailbox cursor starts at" in fresh_out
        assert f"1 earlier message addressed to {_IDENTITY}" in fresh_out
        assert "wake for a gone pane" not in fresh_out
        assert "live after the anchor" in fresh_out
        # The journal still holds the earlier message. An explicit resume reads it.
        inbox = run_cli(
            "arm",
            "--name",
            _IDENTITY,
            "--for",
            _IDENTITY,
            "--mailbox",
            "--since",
            "0",
            "--max-wakes",
            "1",
            uri=hub.uri,
            env=redirect_home({}, home),
        )
        assert inbox.ok(), inbox.output
        assert "wake for a gone pane" in inbox.stdout
