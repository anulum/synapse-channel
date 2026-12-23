# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — `synapse mailbox handover` and `close` report the hub's verdict
"""The commands send one request as ``--name`` and map the verdict to an exit code."""

from __future__ import annotations

import argparse
import asyncio
import json
import socket
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel import cli_mailbox_handover as command
from synapse_channel.cli import build_parser
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType


def test_the_parsers_require_an_actor_and_a_reason() -> None:
    parser = build_parser()
    args = parser.parse_args(
        ["mailbox", "handover", "P/old", "--to", "P/new", "--name", "P/boss", "--reason", "ended"]
    )
    assert args.func is command._cmd_handover
    assert command._fields(args, successor=args.to) == {
        "from": "P/old",
        "to": "P/new",
        "reason": "ended",
    }
    closed = parser.parse_args(
        ["mailbox", "close", "P/old", "--name", "P/old", "--reason", "r", "--through", "7"]
    )
    assert closed.func is command._cmd_close
    assert command._fields(closed, successor=None) == {
        "from": "P/old",
        "reason": "r",
        "through_seq": 7,
    }
    with pytest.raises(SystemExit):
        parser.parse_args(["mailbox", "close", "P/old", "--reason", "r"])


@pytest.mark.parametrize(
    "action",
    [
        ["close", "P/old"],
        ["handover", "P/old", "--to", "P/new"],
        ["drain", "hub.db", "--project", "P", "--close"],
    ],
)
def test_mailbox_verdict_deadlines_are_positive_and_finite(action: list[str]) -> None:
    """Allow a slow hub by default and reject unusable bounds before dispatch."""
    parser = build_parser(command="mailbox")
    argv = ["mailbox", *action, "--name", "P/boss", "--reason", "ended"]
    assert parser.parse_args(argv).timeout == 30.0
    assert parser.parse_args([*argv, "--timeout", "0.25"]).timeout == 0.25
    for invalid in ("0", "-1", "inf", "nan", "1e999", "later"):
        with pytest.raises(SystemExit) as refused:
            parser.parse_args([*argv, "--timeout", invalid])
        assert refused.value.code == 2


@pytest.mark.parametrize("text", ["0", "-3", "seven"])
def test_the_through_option_takes_a_positive_sequence(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        command._positive_seq(text)


def test_the_actions_run_one_request_each(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, dict[str, Any]]] = []

    async def fake(*, actor: str, fields: dict[str, Any], **_kwargs: Any) -> int:
        seen.append((actor, fields))
        return 0

    monkeypatch.setattr(command, "mailbox_handover", fake)
    parser = build_parser()
    handover = parser.parse_args(
        ["mailbox", "handover", "P/old", "--to", "P/new", "--name", "P/boss", "--reason", "x"]
    )
    close = parser.parse_args(["mailbox", "close", "P/old", "--name", "P/old", "--reason", "y"])
    assert command._cmd_handover(handover) == 0
    assert command._cmd_close(close) == 0
    assert seen == [
        ("P/boss", {"from": "P/old", "to": "P/new", "reason": "x"}),
        ("P/old", {"from": "P/old", "reason": "y"}),
    ]


async def test_a_live_hub_applies_a_handover_and_then_reports_nothing_left(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = EventStore(tmp_path / "hub.db")
    hub = SynapseHub(journal=store, mailbox_custodians={"P": "P/boss"})
    try:
        async with running_hub(hub) as (_hub, uri):
            peer = await connect_agent("X/peer", uri)
            try:
                await peer.agent.send_message(MessageType.CHAT, target="P/old", payload="hello")
                loop = asyncio.get_running_loop()
                deadline = loop.time() + HANG_GUARD_SECONDS
                while not store.read_since(0, kinds=(EventKind.CHAT,)):
                    assert loop.time() < deadline
                    await asyncio.sleep(0.01)
            finally:
                await close_agents(peer)
            options: dict[str, Any] = {
                "uri": uri,
                "actor": "P/boss",
                "fields": {"from": "P/old", "to": "P/new", "reason": "ended"},
                "token": None,
                "ready_timeout": 3.0,
                "result_timeout": 3.0,
            }
            assert await command.mailbox_handover(**options, json_output=False) == 0
            assert "handed 1 message(s) from P/old to P/new" in capsys.readouterr().out
            assert await command.mailbox_handover(**options, json_output=True) == 1
            verdict = json.loads(capsys.readouterr().out)
            assert (verdict["status"], verdict["reason"]) == ("refused", "nothing_pending")
    finally:
        store.close()


class _VerdictHub(SynapseHub):
    """Send a selected response over a real connection after a mailbox request."""

    def __init__(self, outcome: dict[str, Any] | None) -> None:
        """Retain the wire case and count requests that reached the handler."""
        super().__init__()
        self.outcome = outcome
        self.verdicts = 0

    async def send_json(self, websocket: Any, data: dict[str, Any]) -> None:
        """Change only the final reply, preserving registration and request handling."""
        if data.get("type") == MessageType.MAILBOX_HANDOVER_RESULT:
            self.verdicts += 1
            if self.outcome is None:
                return
            data = self.outcome
        await super().send_json(websocket, data)


async def _close(
    uri: str,
    *,
    json_output: bool = False,
    ready_timeout: float = HANG_GUARD_SECONDS,
    result_timeout: float = HANG_GUARD_SECONDS,
) -> int:
    """Submit one close as the same actor in each wire case."""
    return await command.mailbox_handover(
        uri=uri,
        actor="P/boss",
        fields={"from": "P/old", "reason": "r"},
        token=None,
        ready_timeout=ready_timeout,
        result_timeout=result_timeout,
        json_output=json_output,
    )


async def _run(outcome: dict[str, Any] | None, *, json_output: bool = False) -> int:
    """Verify that exactly one request reaches the hub even if the verdict is lost."""
    hub = _VerdictHub(outcome)
    async with running_hub(hub) as (_, uri):
        patience = 1.0 if outcome is None else HANG_GUARD_SECONDS
        status = await _close(uri, json_output=json_output, result_timeout=patience)
    assert hub.verdicts == 1
    return status


async def test_more_remaining_exits_three(capsys: pytest.CaptureFixture[str]) -> None:
    outcome = {
        "type": MessageType.MAILBOX_HANDOVER_RESULT,
        "status": "applied",
        "remaining": True,
        "forwarded": 200,
        "payload": "handed 200 message(s); more mail remains",
    }
    assert await _run(outcome) == command.EXIT_MORE_REMAINS
    assert "more mail remains" in capsys.readouterr().out


async def test_a_hub_error_is_a_refusal(capsys: pytest.CaptureFixture[str]) -> None:
    outcome = {"type": MessageType.ERROR, "payload": "access denied: message"}
    assert await _run(outcome, json_output=True) == command.EXIT_REFUSED
    rendered = json.loads(capsys.readouterr().out)
    assert (rendered["reason"], rendered["detail"]) == ("hub_error", "access denied: message")
    assert await _run({"type": MessageType.ERROR}) == command.EXIT_REFUSED
    assert "the hub refused the request" in capsys.readouterr().out


async def test_a_bare_result_is_read_as_a_refusal(capsys: pytest.CaptureFixture[str]) -> None:
    assert await _run({"type": MessageType.MAILBOX_HANDOVER_RESULT}) == command.EXIT_REFUSED
    assert "mailbox handover refused ()" in capsys.readouterr().out


async def test_no_verdict_and_no_connection_exit_two(capsys: pytest.CaptureFixture[str]) -> None:
    """Distinguish a lost reply from an offline hub and a live name conflict."""
    assert await _run(None) == command.EXIT_NO_VERDICT
    warning = capsys.readouterr().out
    assert "no verdict" in warning and "may already have applied" in warning
    assert await _run(None, json_output=True) == command.EXIT_NO_VERDICT
    unknown = json.loads(capsys.readouterr().out)
    assert (unknown["mailbox"], unknown["status"]) == ("P/old", "no_verdict")
    assert "may already have applied" in unknown["detail"]
    with socket.socket() as offline:
        offline.bind(("127.0.0.1", 0))
        uri = f"ws://127.0.0.1:{offline.getsockname()[1]}"
        assert await _close(uri, ready_timeout=0.3) == command.EXIT_NO_VERDICT
    assert "Could not reach hub" in capsys.readouterr().out
    async with running_hub() as (_, uri):
        holder = await connect_agent("P/boss", uri)
        try:
            assert await _close(uri) == command.EXIT_NO_VERDICT
        finally:
            await close_agents(holder)
    assert "P/boss" in capsys.readouterr().out
