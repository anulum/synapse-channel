# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the tmux wake path under a bounded, fail-closed command runner
"""A tmux that does not answer is bounded, never read as absent, and retried.

The production runner of the tmux wake path stops every control command after
``TMUX_COMMAND_TIMEOUT``. These tests hold what each entry point does with that:
the CLI ends with one line and exit 2, the relay adapter is unavailable or
uncertain, the wait loop retries with its capped back-off and keeps a caught wake
pending, and ``start_session`` never creates a session it could not check for.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from synapse_channel import agent_tmux, agent_tmux_types, agent_tmux_wait, cli_agent_tmux
from synapse_channel.agent_tmux_types import (
    TMUX_COMMAND_TIMEOUT,
    AgentTmuxConfig,
    AgentTmuxStatus,
    AgentTmuxWakeResult,
    CommandRunner,
    run_tmux_command,
)
from synapse_channel.core import process_launch
from synapse_channel.wake_adapters import UNCERTAIN, WakeTarget
from synapse_channel.wake_adapters.pane_bridge import PaneBridgeAdapter

SEAT = "PROJ/seat"
SILENT = process_launch.TimeoutExpired(["tmux"], TMUX_COMMAND_TIMEOUT)


def _config(tmp_path: Path, **changes: Any) -> AgentTmuxConfig:
    fields: dict[str, Any] = {
        "identity": SEAT,
        "session": "synapse-proj_seat",
        "cwd": tmp_path,
        "registry_dir": tmp_path / "registry",
        "pane_probe_interval": 0.05,
    }
    fields.update(changes)
    return AgentTmuxConfig(**fields)


def _healthy(config: AgentTmuxConfig) -> AgentTmuxStatus:
    return AgentTmuxStatus(
        identity=config.identity,
        session=config.session,
        session_exists=True,
        pane_command="fish",
        pane_start_command="codex",
        agent_active=True,
        binding_valid=True,
        pane_state="idle",
    )


def _silent(*_args: object, **_kwargs: object) -> Any:
    raise SILENT


# -- the runner ---------------------------------------------------------------


def test_the_production_runner_is_a_command_runner() -> None:
    runner: CommandRunner = run_tmux_command
    assert runner is agent_tmux_types.run_tmux_command
    assert TMUX_COMMAND_TIMEOUT == 10.0


def test_the_runner_closes_input_and_captures_only_when_asked() -> None:
    reader = [sys.executable, "-c", "import sys; print(repr(sys.stdin.read()))"]
    captured = run_tmux_command(reader, capture_output=True)
    assert (captured.returncode, captured.stdout) == (0, "''\n")
    shared = run_tmux_command([sys.executable, "-c", "pass"])
    assert shared.stdout is None and shared.stderr is None


def test_the_runner_stops_a_command_at_its_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_tmux_types, "TMUX_COMMAND_TIMEOUT", 0.2)
    with pytest.raises(process_launch.TimeoutExpired):
        run_tmux_command([sys.executable, "-c", "import time; time.sleep(30)"])


def test_the_runner_reads_tmux_only_as_text() -> None:
    with pytest.raises(ValueError, match="read as text"):
        run_tmux_command([sys.executable, "-c", "pass"], text=False)


# -- start_session ------------------------------------------------------------


def test_start_session_never_creates_a_session_it_could_not_check(tmp_path: Path) -> None:
    calls: list[str] = []

    def runner(args: Sequence[str], **_kwargs: object) -> Any:
        calls.append(args[1])
        raise SILENT

    with pytest.raises(process_launch.TimeoutExpired):
        agent_tmux.start_session(_config(tmp_path), runner=runner)
    assert calls == ["has-session"]


# -- the legacy one-shot wait -------------------------------------------------


def test_the_production_one_shot_wait_has_its_own_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path, synapse_bin=str(tmp_path / "synapse-legacy"))
    monkeypatch.setattr(agent_tmux_wait, "_ONE_SHOT_WAIT_BINARIES", {config.synapse_bin})
    seen: dict[str, Any] = {}

    def launched(argv: Sequence[str], **options: Any) -> Any:
        seen.update(options, argv=list(argv))
        raise process_launch.TimeoutExpired(list(argv), options["timeout"])

    monkeypatch.setattr(process_launch, "run", launched)
    wait, refusal = agent_tmux_wait._bridge_wait(config, runner=run_tmux_command, heartbeat=None)
    assert seen["timeout"] == pytest.approx(0.1 + agent_tmux_wait.ONE_SHOT_WAIT_GRACE)
    assert seen["argv"][:2] == [config.synapse_bin, "wait"]
    assert (wait.returncode, wait.stdout, wait.stderr, refusal) == (2, "", "", 0)


# -- the CLI ------------------------------------------------------------------


def _namespace(command: str, tmp_path: Path) -> argparse.Namespace:
    return argparse.Namespace(
        agent_tmux_command=command,
        identity=SEAT,
        session="synapse-proj_seat",
        cwd=tmp_path,
        agent_command="codex",
        tmux_bin="tmux",
        synapse_bin="synapse",
        uri="ws://localhost:8876",
        submit_delay=0.4,
        max_wakes=1,
        max_wait_failures=None,
        token=None,
    )


@pytest.mark.parametrize("command", ["start", "wake", "status", "wait"])
@pytest.mark.parametrize(
    ("error", "line"),
    [
        (SILENT, "agent-tmux: tmux did not answer within 10 s"),
        (FileNotFoundError(2, "No such file or directory", "tmux"), "No such file or directory"),
    ],
    ids=["silent", "missing"],
)
def test_every_subcommand_ends_with_one_line_and_exit_2(
    command: str,
    error: Exception,
    line: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail(config: AgentTmuxConfig) -> Any:
        raise error

    code = cli_agent_tmux._cmd_agent_tmux(
        _namespace(command, tmp_path), starter=fail, injector=fail, status_runner=fail
    )
    err = capsys.readouterr().err
    assert code == 2
    assert err.count("\n") == 1 and line in err


# -- the relay adapter --------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "detail"),
    [
        (SILENT, "tmux did not answer in time"),
        (FileNotFoundError(2, "No such file or directory", "tmux"), "unavailable"),
    ],
    ids=["silent", "missing"],
)
def test_the_bridge_is_unavailable_never_raising_when_tmux_cannot_answer(
    error: Exception, detail: str, tmp_path: Path
) -> None:
    def runner(args: Sequence[str], **_kwargs: object) -> Any:
        raise error

    adapter = PaneBridgeAdapter(lambda target: _config(tmp_path), runner=runner)
    availability = adapter.available(WakeTarget(SEAT, "session", "host"))
    assert availability.available is False and detail in availability.detail


def test_a_wake_cut_short_by_a_silent_tmux_is_uncertain(tmp_path: Path) -> None:
    adapter = PaneBridgeAdapter(lambda target: _config(tmp_path), runner=_silent)
    prompt = agent_tmux.build_wake_prompt(SEAT)
    outcome = adapter.wake(WakeTarget(SEAT, "session", "host"), 1, prompt, 1.0)
    assert (outcome.state, outcome.proves) == (UNCERTAIN, "")
    assert "may have been typed" in outcome.detail


# -- the wait loop ------------------------------------------------------------


class _Probed:
    """Runs each probed wait by calling its probe once, as a real wait would.

    A loop that never finishes fails after :data:`WAIT_BUDGET` waits instead of hanging.
    """

    WAIT_BUDGET = 20

    def __init__(self, results: list[tuple[int, str]]) -> None:
        self.results = results
        self.waits = 0

    def __call__(
        self,
        command: Sequence[str],
        *,
        env: Mapping[str, str],
        interval: float,
        probe: Callable[[], int],
        heartbeat: Callable[[], None] | None = None,
    ) -> tuple[process_launch.CompletedProcess[str], int]:
        self.waits += 1
        if self.waits > self.WAIT_BUDGET:
            raise AssertionError(f"the wait loop did not finish within {self.WAIT_BUDGET} waits")
        returncode, stdout = self.results.pop(0) if self.results else (2, "")
        refusal = probe() if returncode != 0 else 0
        return process_launch.CompletedProcess(list(command), returncode, stdout, ""), refusal


def _loop(config: AgentTmuxConfig, probed: _Probed, sleeps: list[float], **options: Any) -> int:
    with agent_tmux_wait.wait_executor(probed):
        return agent_tmux_wait.wait_and_wake(
            config,
            runner=run_tmux_command,
            sleeper=sleeps.append,
            rng=lambda: 0.0,
            **options,
        )


def test_a_silent_probe_during_the_wait_is_retried_and_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(agent_tmux_wait, "status", _silent)
    sleeps: list[float] = []
    code = _loop(_config(tmp_path), _Probed([(3, ""), (3, "")]), sleeps, max_wait_failures=2)
    assert code == 2
    assert sleeps == [agent_tmux_types.DEFAULT_WAIT_RETRY_BASE]
    assert "tmux did not answer within 10 s" in capsys.readouterr().err


def test_a_silent_liveness_check_after_a_timed_out_wait_is_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_tmux_wait, "status", _silent)
    sleeps: list[float] = []
    assert _loop(_config(tmp_path), _Probed([]), sleeps, max_wait_failures=3) == 2
    assert len(sleeps) == 2 and all(s <= agent_tmux_types.DEFAULT_WAIT_RETRY_CAP for s in sleeps)
    assert sleeps[1] == 2 * sleeps[0]


def test_a_silent_pending_step_is_retried_and_keeps_the_wake_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(agent_tmux_wait, "_pending_wake", lambda config: True)
    answers: list[Callable[[], AgentTmuxStatus]] = []
    config = _config(tmp_path)
    answers += [_silent, lambda: _healthy(config)]
    monkeypatch.setattr(agent_tmux_wait, "status", lambda config, runner: answers.pop(0)())
    injected = AgentTmuxWakeResult(injected=True, started=False, returncode=0, detail="ok")
    monkeypatch.setattr(agent_tmux_wait, "inject_wake", lambda config, **kw: injected)
    sleeps: list[float] = []
    assert _loop(config, _Probed([]), sleeps, max_wakes=1) == 0
    assert len(sleeps) == 1


def test_a_wake_interrupted_by_a_silent_tmux_stays_pending_and_is_delivered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = _config(tmp_path)
    monkeypatch.setattr(agent_tmux_wait, "status", lambda config, runner: _healthy(config))
    calls: list[str | None] = []

    def inject(config: AgentTmuxConfig, **options: Any) -> AgentTmuxWakeResult:
        calls.append(options.get("unsafe_payload"))
        if len(calls) == 1:
            raise SILENT
        return AgentTmuxWakeResult(injected=True, started=False, returncode=0, detail="ok")

    monkeypatch.setattr(agent_tmux_wait, "inject_wake", inject)
    sleeps: list[float] = []
    assert _loop(config, _Probed([(0, "message")]), sleeps, max_wakes=1) == 0
    assert calls == ["message", None]
    assert len(sleeps) == 1
