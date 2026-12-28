# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the private-channel CLI

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import running_hub
from synapse_channel import cli, cli_channels
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.at_rest_keys import generate_key_file
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.protocol import MessageType


def test_parser_registers_channel_subcommands() -> None:
    parser = cli.build_parser()
    create = parser.parse_args(["channel", "create", "ops", "--name", "A", "--label", "Ops"])
    assert create.func is cli_channels._cmd_channel
    assert create.channel_command == "create"
    assert create.channel == "ops"
    assert create.label == "Ops"
    listing = parser.parse_args(["channel", "list", "--name", "A"])
    assert listing.channel_command == "list"
    history = parser.parse_args(["channel", "history", "ops", "--name", "A", "--limit", "7"])
    assert history.channel_command == "history"
    assert history.channel == "ops"
    assert history.limit == 7


def test_parser_registers_channel_key_check() -> None:
    args = cli.build_parser().parse_args(["channel", "key-check", "payload.key"])

    assert args.channel_command == "key-check"
    assert args.key_file == "payload.key"
    assert args.func is cli_channels._cmd_channel_key_check


def test_send_parser_accepts_channel_flag() -> None:
    args = cli.build_parser().parse_args(["send", "hi", "--channel", "ops", "--name", "A"])
    assert args.channel == "ops"


def test_print_reply_renders_results_and_lists(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_channels._print_reply({"type": MessageType.CHANNEL_RESULT, "ok": False}) == 1
    assert "failed" in capsys.readouterr().out

    ok = cli_channels._print_reply(
        {"type": MessageType.CHANNEL_RESULT, "ok": True, "payload": "joined", "members": ["A", "B"]}
    )
    out = capsys.readouterr().out
    assert ok == 0
    assert "joined" in out
    assert "members: A, B" in out

    assert cli_channels._print_reply({"type": MessageType.CHANNEL_LIST, "channels": []}) == 0
    assert "(none)" in capsys.readouterr().out


def test_print_reply_renders_channel_history_with_non_dict_rows(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = cli_channels._print_reply(
        {
            "type": MessageType.CHANNEL_HISTORY,
            "channel": "ops",
            "messages": [{"sender": "alice", "payload": "one"}, "legacy"],
        }
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "history ops: 2 message(s)" in out
    assert "alice: one" in out
    assert "legacy" not in out


def test_print_reply_neutralises_channel_history_controls(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = cli_channels._print_reply(
        {
            "type": MessageType.CHANNEL_HISTORY,
            "channel": "ops\x1b",
            "messages": [{"sender": "alice\x07", "payload": "one\nspoof"}],
        }
    )

    out = capsys.readouterr().out
    assert code == 0
    assert r"history ops\x1b" in out
    assert r"alice\x07: one\nspoof" in out
    assert "\x1b" not in out
    assert "\x07" not in out


async def test_channel_cli_create_then_list_against_real_hub(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        created = await cli_channels._run_channel_command(
            uri=uri,
            name="alice",
            token=None,
            command="create",
            channel="release",
            label="Release",
            ready_timeout=HANG_GUARD_SECONDS,
            response_timeout=HANG_GUARD_SECONDS,
        )
        assert created == 0
        assert "created channel 'release'" in capsys.readouterr().out

        listed = await cli_channels._run_channel_command(
            uri=uri,
            name="alice",
            token=None,
            command="list",
            channel="",
            label="",
            ready_timeout=HANG_GUARD_SECONDS,
            response_timeout=HANG_GUARD_SECONDS,
        )
        assert listed == 0
        assert "release" in capsys.readouterr().out


class _ChannelRecorder(SynapseAgent):
    """Retain the real channel encoders and record their outgoing frames."""

    def __init__(self) -> None:
        """Keep this CLI client independent of local identity and lease state."""
        super().__init__("P/alice", machine_identity=False, persist_lease_epochs=False)
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def send_message(self, msg_type: str, **fields: Any) -> None:
        """Capture the full channel request before transport."""
        self.sent.append((msg_type, fields))


async def test_send_channel_op_dispatches_history_request() -> None:
    """Request the default history page on the named channel."""
    agent = _ChannelRecorder()
    await cli_channels._send_channel_op(agent, "history", "ops", "", "")
    assert agent.sent == [(MessageType.CHANNEL_HISTORY_REQUEST, {"channel": "ops", "limit": 20})]


async def test_send_channel_op_dispatches_invite() -> None:
    """Address an invitation to the requested participant on the named channel."""
    agent = _ChannelRecorder()
    await cli_channels._send_channel_op(agent, "invite", "ops", "", "P/bob")
    assert agent.sent == [(MessageType.CHANNEL_INVITE, {"channel": "ops", "invitee": "P/bob"})]


def test_print_reply_ok_without_members(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli_channels._print_reply(
        {"type": MessageType.CHANNEL_RESULT, "ok": True, "payload": "left 'ops'", "members": []}
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "left 'ops'" in out
    assert "members:" not in out


async def test_channel_cli_join_and_leave_against_real_hub(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        await cli_channels._run_channel_command(
            uri=uri,
            name="alice",
            token=None,
            command="create",
            channel="ops",
            label="",
            ready_timeout=HANG_GUARD_SECONDS,
            response_timeout=HANG_GUARD_SECONDS,
        )
        capsys.readouterr()
        invited = await cli_channels._run_channel_command(
            uri=uri,
            name="alice",
            token=None,
            command="invite",
            channel="ops",
            label="",
            invitee="bob",
            ready_timeout=HANG_GUARD_SECONDS,
            response_timeout=HANG_GUARD_SECONDS,
        )
        assert invited == 0
        capsys.readouterr()
        joined = await cli_channels._run_channel_command(
            uri=uri,
            name="bob",
            token=None,
            command="join",
            channel="ops",
            label="",
            ready_timeout=HANG_GUARD_SECONDS,
            response_timeout=HANG_GUARD_SECONDS,
        )
        assert joined == 0
        assert "joined 'ops'" in capsys.readouterr().out
        left = await cli_channels._run_channel_command(
            uri=uri,
            name="bob",
            token=None,
            command="leave",
            channel="ops",
            label="",
            ready_timeout=HANG_GUARD_SECONDS,
            response_timeout=HANG_GUARD_SECONDS,
        )
        assert left == 0
        assert "left 'ops'" in capsys.readouterr().out


async def test_cmd_channel_dispatches_through_real_hub(capsys: pytest.CaptureFixture[str]) -> None:
    import argparse

    async with running_hub(SynapseHub()) as (_hub, uri):
        args = argparse.Namespace(
            channel_command="create",
            channel="dispatch",
            label="",
            uri=uri,
            name="alice",
            token=None,
            ready_timeout=HANG_GUARD_SECONDS,
            response_timeout=HANG_GUARD_SECONDS,
        )
        # _cmd_channel wraps the runner in asyncio.run; call it off the loop.
        import asyncio

        code = await asyncio.to_thread(cli_channels._cmd_channel, args)
        assert code == 0
        assert "created channel 'dispatch'" in capsys.readouterr().out


async def test_channel_cli_reports_no_reply_from_silent_hub(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Time out when a registered channel client receives no response."""

    class _SilentAgent(SynapseAgent):
        """Stay connected without delivering a reply to the channel query."""

        async def connect(self, *, open_timeout: float = 60.0) -> None:
            while self.running:
                import asyncio

                await asyncio.sleep(0.01)

        async def wait_until_ready(self, timeout: float = 5.0) -> bool:
            return True

        async def request_channels(self) -> None:
            return None

    code = await cli_channels._run_channel_command(
        uri="ws://localhost:1",
        name="alice",
        token=None,
        command="list",
        channel="",
        label="",
        ready_timeout=0.2,
        response_timeout=0.1,
        agent_factory=_SilentAgent,
    )
    assert code == 1
    assert "did not answer" in capsys.readouterr().out


async def test_channel_cli_reports_unreachable_hub(capsys: pytest.CaptureFixture[str]) -> None:
    from hub_e2e_helpers import free_port

    code = await cli_channels._run_channel_command(
        uri=f"ws://127.0.0.1:{free_port()}",
        name="alice",
        token=None,
        command="list",
        channel="",
        label="",
        ready_timeout=0.1,
        response_timeout=0.2,
    )
    assert code == 1
    assert "Could not reach hub" in capsys.readouterr().out


def test_channel_key_check_validates_payload_key_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    key_path = generate_key_file(tmp_path / "payload.key")

    code = cli_channels._cmd_channel_key_check(
        argparse.Namespace(channel_command="key-check", key_file=str(key_path))
    )

    assert code == 0
    out = capsys.readouterr().out
    assert "payload key ok" in out
    assert "fingerprint=" in out


def test_channel_key_check_reports_invalid_payload_key_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    missing = tmp_path / "missing.key"

    code = cli_channels._cmd_channel_key_check(
        argparse.Namespace(channel_command="key-check", key_file=str(missing))
    )

    assert code == 1
    assert "payload key invalid" in capsys.readouterr().out
