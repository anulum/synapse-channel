# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the PTY-channel participant
"""Tests for :mod:`synapse_channel.participants.pty_participant`.

The relay and injection tests use controlled bus and tmux responses. The deadline test runs a
real Hub and a slow child at the tmux command boundary. The suite also checks structured replies,
optional session startup, and how health reports the available binaries.
"""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import running_hub
from synapse_channel import agent_tmux, agent_tmux_types
from synapse_channel.agent_tmux_types import AgentTmuxConfig
from synapse_channel.participants.envelope import (
    TurnRequest,
    build_turn_result,
    turn_result_to_payload,
)
from synapse_channel.participants.participant import ParticipantChannel
from synapse_channel.participants.pty_participant import PtyParticipant
from synapse_channel.participants.stream_json import StreamOutcome
from synapse_channel.participants.turn_relay import RelaySettings

_TOPIC = "topic-pty"
_PEER = "peer/agent"
_SENDER = "fabric/pty-relay"


def _structured_payload(answer: str = "from the pane") -> str:
    result = build_turn_result(
        participant=_PEER,
        channel=ParticipantChannel.PTY,
        request=TurnRequest(topic_id=_TOPIC, prompt="x"),
        outcome=StreamOutcome(
            answer=answer,
            rationale="",
            session_id="sp",
            is_error=False,
            subtype="success",
            cost_usd=0.0,
            num_turns=1,
            stop_reason="end_turn",
        ),
    )
    return turn_result_to_payload(result)


class _FakeAgent:
    """A bus client stand-in: records sends and exposes the relay's message callback."""

    def __init__(
        self,
        name: str,
        on_message_callback: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        *,
        uri: str = "",
        verbose: bool = True,
        token: str | None = None,
    ) -> None:
        self.name = name
        self.callback = on_message_callback
        self.running = True
        self.sent: list[dict[str, Any]] = []

    async def connect(self) -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            raise

    async def wait_until_ready(self, timeout: float) -> bool:
        return True

    async def send_message(
        self, msg_type: str, *, target: str = "all", payload: str = "", **extra: Any
    ) -> None:
        self.sent.append({"type": msg_type, "target": target, "payload": payload, **extra})

    async def deliver(self, msg: dict[str, Any]) -> None:
        assert self.callback is not None
        await self.callback(msg)


class _Harness:
    """Captures the relay's agent and records every tmux command the wake runs."""

    def __init__(self) -> None:
        self.agent: _FakeAgent | None = None
        self.tmux_calls: list[list[str]] = []
        self.buffer_text = ""
        self.buffer_pasted = False

    def factory(
        self,
        name: str,
        on_message_callback: Callable[[dict[str, Any]], Awaitable[None]] | None = None,
        **kwargs: Any,
    ) -> Any:
        self.agent = _FakeAgent(name, on_message_callback, **kwargs)
        return self.agent

    def tmux_runner(
        self,
        args: Any,
        *,
        capture_output: bool = False,
        text: bool = False,
        check: bool = False,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        del capture_output, text, check, env
        self.tmux_calls.append(list(args))
        if len(args) > 1 and args[1] == "show-environment":
            return subprocess.CompletedProcess(
                list(args),
                returncode=0,
                stdout="SYN_PROJECT=peer\nSYN_IDENTITY=peer/agent\n",
                stderr="",
            )
        if len(args) > 1 and args[1] == "capture-pane":
            screen = "• Turn completed\n\n› \n"
            if self.buffer_pasted:
                screen += self.buffer_text
            return subprocess.CompletedProcess(list(args), 0, screen, "")
        if len(args) > 1 and args[1] == "set-buffer":
            self.buffer_text = args[-1]
        if len(args) > 1 and args[1] == "paste-buffer":
            self.buffer_pasted = True
        # returncode 0 to has-session means start_session finds the session and does not
        # create one; the bracketed paste and final Enter also succeed.
        return subprocess.CompletedProcess(list(args), returncode=0, stdout="", stderr="")


async def _wait_until(
    predicate: Callable[[], bool], *, timeout: float = HANG_GUARD_SECONDS
) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError("condition was not met in time")
        await asyncio.sleep(0.005)


def _config(tmp_path: Path) -> AgentTmuxConfig:
    return AgentTmuxConfig(
        identity=_PEER,
        session="agent-sess",
        cwd=tmp_path,
        agent_command=("codex",),
        submit_delay=0.0,
        registry_dir=tmp_path,
    )


def _injected_prompt(harness: _Harness) -> bool:
    wanted = agent_tmux.build_wake_prompt(_PEER)
    return any(call[1:2] == ["set-buffer"] and wanted in call for call in harness.tmux_calls)


async def test_turn_is_relayed_and_woken_through_the_pane(tmp_path: Path) -> None:
    h = _Harness()
    seat = PtyParticipant(
        config=_config(tmp_path),
        sender_identity=_SENDER,
        settings=RelaySettings(
            ready_timeout=HANG_GUARD_SECONDS, reply_timeout=HANG_GUARD_SECONDS, freetext_grace=0.05
        ),
        agent_factory=h.factory,
        tmux_runner=h.tmux_runner,
    )
    assert seat.identity == _PEER
    assert seat.channel is ParticipantChannel.PTY
    task = asyncio.create_task(seat.take_turn(TurnRequest(topic_id=_TOPIC, prompt="say pong")))
    # The relay connected under the sender identity, published to the peer, and the wake
    # injected the fixed prompt into the pane.
    await _wait_until(lambda: h.agent is not None and bool(h.agent.sent) and _injected_prompt(h))
    assert h.agent is not None
    assert h.agent.name == _SENDER
    sent = h.agent.sent[0]
    assert sent["target"] == _PEER
    assert "participant.turn_request" in sent["payload"]
    # The session was probed before injecting (ensure_session default).
    assert any("has-session" in call for call in h.tmux_calls)
    await h.agent.deliver({"sender": _PEER, "payload": _structured_payload("from the pane")})
    result = await task
    assert result["answer"] == "from the pane"
    assert result["channel"] == ParticipantChannel.PTY.value


async def test_ensure_session_false_skips_session_start(tmp_path: Path) -> None:
    h = _Harness()
    seat = PtyParticipant(
        config=_config(tmp_path),
        sender_identity=_SENDER,
        settings=RelaySettings(
            ready_timeout=HANG_GUARD_SECONDS, reply_timeout=HANG_GUARD_SECONDS, freetext_grace=0.05
        ),
        agent_factory=h.factory,
        tmux_runner=h.tmux_runner,
        ensure_session=False,
    )
    task = asyncio.create_task(seat.take_turn(TurnRequest(topic_id=_TOPIC, prompt="hi")))
    await _wait_until(lambda: _injected_prompt(h))
    # No session probe or creation — only the modal-safe bracketed delivery.
    assert not any("has-session" in call for call in h.tmux_calls)
    assert not any("new-session" in call for call in h.tmux_calls)
    assert h.agent is not None
    await h.agent.deliver({"sender": _PEER, "payload": _structured_payload()})
    await task


async def test_tmux_deadline_returns_a_correlated_turn_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real slow child hits the default deadline and leaves no late completion."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(agent_tmux_types, "TMUX_COMMAND_TIMEOUT", 1.0)
    (tmp_path / "has-session").write_text(
        "import time\n"
        "from pathlib import Path\n"
        "Path('probe-started').touch()\n"
        "time.sleep(2)\n"
        "Path('probe-finished').touch()\n",
        encoding="utf-8",
    )
    request = TurnRequest(topic_id=_TOPIC, prompt="report", model="declared-model")
    async with running_hub() as (_hub, uri):
        seat = PtyParticipant(
            config=replace(_config(tmp_path), tmux_bin=sys.executable),
            sender_identity=_SENDER,
            settings=RelaySettings(uri=uri, ready_timeout=HANG_GUARD_SECONDS, reply_timeout=0.1),
        )
        result = await seat.take_turn(request)

    assert result["is_error"] and result["topic_id"] == _TOPIC
    assert result["participant"] == _PEER and result["channel"] == ParticipantChannel.PTY.value
    assert result["model"] == request.model
    assert result["reason"] == "tmux did not answer within 1 s; pane delivery unconfirmed"
    assert (tmp_path / "probe-started").is_file()
    assert not (tmp_path / "probe-finished").exists()


def test_health_available_when_both_binaries_resolve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    seat = PtyParticipant(config=_config(tmp_path), sender_identity=_SENDER)
    health = seat.health()
    assert health.available is True
    assert health.channel is ParticipantChannel.PTY
    assert "tmux at" in health.detail and "codex" in health.detail


def test_health_unavailable_when_tmux_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        shutil, "which", lambda name: None if name == "tmux" else f"/usr/bin/{name}"
    )
    seat = PtyParticipant(config=_config(tmp_path), sender_identity=_SENDER)
    health = seat.health()
    assert health.available is False
    assert "tmux binary" in health.detail


def test_health_unavailable_when_agent_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        shutil,
        "which",
        lambda name: "/usr/bin/tmux" if name == "tmux" else None,
    )
    seat = PtyParticipant(config=_config(tmp_path), sender_identity=_SENDER)
    health = seat.health()
    assert health.available is False
    assert "agent binary" in health.detail
