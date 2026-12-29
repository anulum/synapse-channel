# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — CLI option-injection and remote model-override guards for headless drivers
"""Verify headless drivers refuse flag-like option values and isolate dash-prefixed prompts."""

from __future__ import annotations

import asyncio
import json
import subprocess
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.participants.envelope import (
    TurnRequest,
    TurnResult,
    build_turn_result,
    turn_request_to_payload,
)
from synapse_channel.participants.headless_agy import AgyParticipant, build_agy_argv
from synapse_channel.participants.headless_claude import (
    HeadlessClaudeParticipant,
    build_claude_argv,
)
from synapse_channel.participants.headless_codex import CodexParticipant, build_codex_argv
from synapse_channel.participants.headless_gemini import GeminiParticipant, build_gemini_argv
from synapse_channel.participants.headless_grok import GrokParticipant, build_grok_argv
from synapse_channel.participants.headless_kernel import (
    CliOptionRefused,
    HeadlessExecutionKernel,
    validate_cli_flag_value,
)
from synapse_channel.participants.headless_kimi import KimiParticipant, build_kimi_argv
from synapse_channel.participants.headless_ollama import OllamaParticipant, build_ollama_argv
from synapse_channel.participants.headless_opencode import (
    OpenCodeParticipant,
    build_opencode_argv,
)
from synapse_channel.participants.headless_pi import PiParticipant
from synapse_channel.participants.participant import ParticipantChannel, ParticipantHealth
from synapse_channel.participants.stream_json import StreamOutcome
from synapse_channel.participants.turn_responder import ResponderSettings, TurnResponder


class _NoCallRunner:
    """Fails if a rejected turn ever attempts to launch a subprocess."""

    def __init__(self, *, opencode_version: str = "1.18.32") -> None:
        self.calls: list[list[str]] = []
        self._opencode_version = opencode_version

    def __call__(self, args: Sequence[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        argv = list(args)
        self.calls.append(argv)
        if argv[1:] == ["--version"]:
            return subprocess.CompletedProcess(argv, 0, self._opencode_version + "\n", "")
        raise AssertionError(f"subprocess must not run for rejected argv: {argv!r}")


def test_positional_prompt_builders_insert_option_terminator_for_dash_prompts(
    tmp_path: Path,
) -> None:
    """Codex, OpenCode, and Ollama terminate options with '--' before a dash-prefixed prompt."""
    codex_fresh = build_codex_argv(prompt="--dangerously-bypass-approvals-and-sandbox")
    assert codex_fresh[-2:] == ["--", "--dangerously-bypass-approvals-and-sandbox"]

    codex_resume = build_codex_argv(prompt="--sandbox=danger-full-access", resume_session="sess-1")
    assert codex_resume[-3:] == ["--", "sess-1", "--sandbox=danger-full-access"]

    opencode_argv = build_opencode_argv(prompt="--auto", directory=tmp_path)
    assert opencode_argv[-2:] == ["--", "--auto"]

    ollama_argv = build_ollama_argv(prompt="--verbose", model="gemma3:1b")
    assert ollama_argv[-2:] == ["--", "--verbose"]


def test_flag_prompt_builders_bind_dash_prompts_without_option_ambiguity() -> None:
    """Claude, Agy, Gemini, Grok, and Kimi never pass a raw '-...' token after a prompt flag."""
    claude_argv = build_claude_argv(prompt="--dangerously-skip-permissions")
    assert claude_argv[-2:] == ["--", "--dangerously-skip-permissions"]

    agy_argv = build_agy_argv(prompt="--mode=yolo")
    assert "--print=--mode=yolo" in agy_argv

    gemini_argv = build_gemini_argv(prompt="--yolo")
    assert "--prompt=--yolo" in gemini_argv

    grok_argv = build_grok_argv(prompt="--permission-mode=yolo")
    assert "--single=--permission-mode=yolo" in grok_argv

    kimi_argv = build_kimi_argv(prompt="--yolo")
    assert "-p--yolo" in kimi_argv


def test_context_flag_builders_bind_dash_prefixed_context_without_option_ambiguity() -> None:
    """Claude --append-system-prompt and Grok --rules bind dash-leading context with '='."""
    claude_dash = build_claude_argv(
        prompt="hi", append_system_prompt="--dangerously-skip-permissions"
    )
    assert "--append-system-prompt=--dangerously-skip-permissions" in claude_dash
    assert "--append-system-prompt" not in claude_dash

    claude_plain = build_claude_argv(prompt="hi", append_system_prompt="role: reviewer")
    assert claude_plain[claude_plain.index("--append-system-prompt") + 1] == "role: reviewer"

    grok_dash = build_grok_argv(prompt="hi", rules="--permission-mode=bypass")
    assert "--rules=--permission-mode=bypass" in grok_dash
    assert "--rules" not in grok_dash

    grok_plain = build_grok_argv(prompt="hi", rules="role: reviewer")
    assert grok_plain[grok_plain.index("--rules") + 1] == "role: reviewer"


def test_run_built_turn_catches_only_cli_option_refused_and_never_leaks_generic_value_error(
    tmp_path: Path,
) -> None:
    """Only CliOptionRefused turns into a remote reason; unrelated ValueError propagates."""
    with pytest.raises(CliOptionRefused, match="model"):
        validate_cli_flag_value("--bad", field="model")
    with pytest.raises(CliOptionRefused, match="resume_session"):
        validate_cli_flag_value("sess\n--bad", field="resume_session")

    kernel = HeadlessExecutionKernel(
        identity="p/test",
        provider="test",
        model="",
        binary="test-bin",
        runner=_NoCallRunner(),
        timeout=5.0,
    )
    request = TurnRequest(topic_id="t", prompt="hi")

    refused = kernel.run_built_turn(
        request=request,
        build_argv=lambda: [validate_cli_flag_value("--injected", field="resume_session")],
        parser=lambda _completed: StreamOutcome(
            answer="",
            rationale="",
            session_id="",
            is_error=False,
            subtype="success",
            cost_usd=0.0,
            num_turns=1,
            stop_reason="end_turn",
        ),
        empty_stdin=False,
    )
    assert refused["is_error"] is True
    assert "resume_session" in refused["reason"]

    def _boom() -> list[str]:
        raise ValueError("internal host detail must never leak")

    with pytest.raises(ValueError, match="internal host detail must never leak"):
        kernel.run_built_turn(
            request=request,
            build_argv=_boom,
            parser=lambda _completed: StreamOutcome(
                answer="",
                rationale="",
                session_id="",
                is_error=False,
                subtype="success",
                cost_usd=0.0,
                num_turns=1,
                stop_reason="end_turn",
            ),
            empty_stdin=False,
        )

    opencode = OpenCodeParticipant("p/opencode", directory=tmp_path, runner=_NoCallRunner())
    oc_refused = opencode.run_turn(TurnRequest(topic_id="t", prompt="hi", resume_session="--auto"))
    assert oc_refused["is_error"] is True
    assert "resume_session" in oc_refused["reason"]


def test_builders_reject_flag_like_resume_session_and_model_values(tmp_path: Path) -> None:
    """Leading '-' or control characters in option values raise ValueError before spawn."""
    with pytest.raises(ValueError, match="resume_session"):
        build_codex_argv(prompt="hi", resume_session="--dangerously-bypass-approvals-and-sandbox")
    with pytest.raises(ValueError, match="model"):
        build_codex_argv(prompt="hi", model="--sandbox=danger-full-access")
    with pytest.raises(ValueError, match="resume_session"):
        build_opencode_argv(prompt="hi", directory=tmp_path, resume_session="--auto")
    with pytest.raises(ValueError, match="attach"):
        build_opencode_argv(prompt="hi", directory=tmp_path, attach="--auto")
    with pytest.raises(ValueError, match="model"):
        build_ollama_argv(prompt="hi", model="--insecure")
    with pytest.raises(ValueError, match="resume_session"):
        build_claude_argv(prompt="hi", resume_session="--dangerously-skip-permissions")
    with pytest.raises(ValueError, match="model"):
        build_agy_argv(prompt="hi", model="--mode=yolo")
    with pytest.raises(ValueError, match="conversation"):
        build_agy_argv(prompt="hi", conversation="conv\n--bad")
    with pytest.raises(ValueError, match="resume_session"):
        build_gemini_argv(prompt="hi", resume_session="--yolo")
    with pytest.raises(ValueError, match="resume_session"):
        build_grok_argv(prompt="hi", resume_session="--yolo")
    with pytest.raises(ValueError, match="resume_session"):
        build_kimi_argv(prompt="hi", resume_session="--yolo")


def test_headless_participants_return_error_result_without_spawning_on_bad_resume(
    tmp_path: Path,
) -> None:
    """Every headless driver converts rejected resume_session/model into an error TurnResult."""
    bad_req = TurnRequest(topic_id="t", prompt="hi", resume_session="--injected-flag")
    bad_model_req = TurnRequest(topic_id="t", prompt="hi")
    drivers: list[tuple[Any, TurnRequest]] = [
        (CodexParticipant("p/codex", runner=_NoCallRunner()), bad_req),
        (HeadlessClaudeParticipant("p/claude", runner=_NoCallRunner()), bad_req),
        (GeminiParticipant("p/gemini", runner=_NoCallRunner()), bad_req),
        (GrokParticipant("p/grok", runner=_NoCallRunner()), bad_req),
        (KimiParticipant("p/kimi", runner=_NoCallRunner()), bad_req),
        (AgyParticipant("p/agy", model="--bad", runner=_NoCallRunner()), bad_model_req),
        (OllamaParticipant("p/ollama", model="--bad", runner=_NoCallRunner()), bad_model_req),
        (OpenCodeParticipant("p/opencode", directory=tmp_path, runner=_NoCallRunner()), bad_req),
    ]
    for driver, req in drivers:
        result = driver.run_turn(req)
        assert result["is_error"] is True
        assert result["reason"]


def _fake_pi_binary(tmp_path: Path) -> Path:
    script = tmp_path / "fake_pi"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "if sys.argv[1:] == ['--version']:\n"
        "    print('0.87.1')\n"
        "    raise SystemExit(0)\n"
        "raise SystemExit(99)\n",
        encoding="utf-8",
    )
    script.chmod(0o700)
    return script


async def test_pi_participant_refuses_remote_model_override_and_flag_like_model(
    tmp_path: Path,
) -> None:
    """PiParticipant never lets request.model override a pinned model or inject CLI flags."""
    binary = _fake_pi_binary(tmp_path)
    pinned = PiParticipant(
        "p/pi",
        directory=tmp_path,
        model="ollama/local",
        binary=str(binary),
        session_dir=tmp_path / "sessions",
        timeout=HANG_GUARD_SECONDS,
    )
    override = await pinned.take_turn(
        TurnRequest(topic_id="t", prompt="hi", model="provider/expensive")
    )
    assert override["is_error"] is True
    assert "override" in override["reason"]

    unpinned = PiParticipant(
        "p/pi-unpinned",
        directory=tmp_path,
        model="",
        binary=str(binary),
        session_dir=tmp_path / "sessions2",
        timeout=HANG_GUARD_SECONDS,
    )
    flag_model = await unpinned.take_turn(
        TurnRequest(topic_id="t", prompt="hi", model="--extension")
    )
    assert flag_model["is_error"] is True
    assert "model" in flag_model["reason"]


class _CaptureInner:
    identity = "inner/pi"
    channel = ParticipantChannel.HEADLESS

    def __init__(self) -> None:
        self.seen: list[TurnRequest] = []

    async def take_turn(self, request: TurnRequest) -> TurnResult:
        self.seen.append(request)
        return build_turn_result(
            participant=self.identity,
            channel=self.channel,
            request=request,
            outcome=StreamOutcome(
                answer="ok",
                rationale="",
                session_id="",
                is_error=False,
                subtype="success",
                cost_usd=0.0,
                num_turns=1,
                stop_reason="end_turn",
            ),
        )

    def health(self) -> ParticipantHealth:
        return ParticipantHealth(self.identity, self.channel, True, "")


class _CaptureAgent:
    def __init__(
        self,
        _name: str,
        on_msg: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        **_kw: Any,
    ) -> None:
        self.cb = on_msg
        self.sent: list[dict[str, Any]] = []
        self.running = True

    async def connect(self) -> None:
        await asyncio.Event().wait()

    async def wait_until_ready(self, timeout: float = 5.0) -> bool:
        del timeout
        return True

    async def send_message(self, msg_type: str, **extra: Any) -> None:
        self.sent.append({"type": msg_type, **extra})


async def test_turn_responder_strips_untrusted_remote_model_before_inner_turn() -> None:
    """TurnResponder strips request.model from bus frames so remote peers cannot steer models."""
    inner = _CaptureInner()
    holder: list[_CaptureAgent] = []

    def _factory(name: str, cb: Any, **kw: Any) -> Any:
        agent = _CaptureAgent(name, cb, **kw)
        holder.append(agent)
        return agent

    responder = TurnResponder(
        inner,
        identity="peer/r",
        settings=ResponderSettings(ready_timeout=HANG_GUARD_SECONDS),
        agent_factory=_factory,
    )
    stop = asyncio.Event()
    task = asyncio.create_task(responder.serve(stop=stop))
    while not holder:
        await asyncio.sleep(0.005)
    payload = turn_request_to_payload(
        TurnRequest(topic_id="t1", prompt="hi", model="attacker/expensive")
    )
    assert holder[0].cb is not None
    await holder[0].cb({"sender": "peer/caller", "target": "peer/r", "payload": payload})
    stop.set()
    await task

    assert len(inner.seen) == 1
    assert inner.seen[0].model == ""
    assert json.loads(holder[0].sent[0]["payload"])["answer"] == "ok"
