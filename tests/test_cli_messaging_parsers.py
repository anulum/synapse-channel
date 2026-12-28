# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — dedicated tests for messaging CLI parser registration

from __future__ import annotations

import argparse

import pytest

from synapse_channel import cli_messaging_parsers
from synapse_channel.cli_messaging_listen import _cmd_listen
from synapse_channel.cli_messaging_send import _cmd_send
from synapse_channel.cli_messaging_wait import _cmd_wait
from synapse_channel.client.agent import default_hub_uri
from synapse_channel.core.outbound_send import DEFAULT_RECEIPT_TIMEOUT
from synapse_channel.core.wake_capability import WAKE_PASSIVE


def _parser() -> argparse.ArgumentParser:
    """Return a parser whose send/wait/listen subcommands are registered."""
    parser = argparse.ArgumentParser(prog="synapse")
    subparsers = parser.add_subparsers()
    cli_messaging_parsers.add_parsers(subparsers)
    return parser


def _choices() -> list[str]:
    """Return the registered subcommand names."""
    parser = argparse.ArgumentParser(prog="synapse")
    subparsers = parser.add_subparsers()
    cli_messaging_parsers.add_parsers(subparsers)
    return list(subparsers.choices)


def test_all_three_commands_are_registered() -> None:
    choices = _choices()
    assert {"send", "wait", "listen"} <= set(choices)


class TestSendParser:
    """Cover the ``send`` argument surface."""

    def test_defaults_and_func_binding(self) -> None:
        args = _parser().parse_args(["send", "hello"])
        assert args.func is _cmd_send
        assert args.message == "hello"
        assert args.uri == default_hub_uri()
        # send must NOT default to the literal "USER": a quickstart terminal that
        # listens as USER and a send that also claims USER trip the hub's
        # one-owner-per-name rule. A None default resolves to a unique ephemeral.
        assert args.name is None
        assert args.target == "all"
        assert args.channel == ""
        assert args.wait_seconds == pytest.approx(2.0)
        assert args.priority is False
        assert args.require_recipient is False
        assert args.receipt_timeout == pytest.approx(DEFAULT_RECEIPT_TIMEOUT)
        assert args.encrypt_key_file is None
        assert args.encrypt_key_id == ""
        assert args.encrypt_recipients is None
        assert args.token is None
        assert args.ready_timeout == pytest.approx(5.0)

    def test_no_name_resolves_to_a_unique_ephemeral_sender(self) -> None:
        # A bare `send` resolves its None name to a unique ephemeral sender that
        # is stable within the process, carries the send prefix, and is never the
        # literal "USER" that would collide with a listener of that name.
        from synapse_channel.cli_messaging_send import ephemeral_send_name

        name = ephemeral_send_name()
        assert name != "USER"
        assert name.startswith("send-")
        assert name == ephemeral_send_name()

    def test_flags_types_and_appended_recipients(self) -> None:
        args = _parser().parse_args(
            [
                "send",
                "--target",
                "AGENT-A",
                "--channel",
                "ops",
                "--wait-seconds",
                "0.5",
                "--priority",
                "--require-recipient",
                "--receipt-timeout",
                "1.5",
                "--encrypt-recipient",
                "AGENT-A",
                "--encrypt-recipient",
                "AGENT-B",
                "payload",
            ]
        )
        assert args.target == "AGENT-A"
        assert args.channel == "ops"
        assert args.wait_seconds == pytest.approx(0.5)
        assert args.priority is True
        assert args.require_recipient is True
        assert args.receipt_timeout == pytest.approx(1.5)
        assert args.encrypt_recipients == ["AGENT-A", "AGENT-B"]
        assert args.message == "payload"

    @pytest.mark.parametrize(
        ("argv", "expected"),
        [
            (["--target", "A"], "A"),
            (["--target", "A", "--target", "B"], "A,B"),
            (["--target", "A,B", "--target", "C"], "A,B,C"),
            (["--target", "", "--target", "B"], "B"),
            (["--target", "A", "--target", " "], "A"),
            (["--target", "all"], "all"),
            (["--target", "A,", "--target", "B"], "A,,B"),
        ],
    )
    def test_repeated_targets_are_all_kept(self, argv: list[str], expected: str) -> None:
        """Every repeated ``--target`` reaches the comma list, never only the last one."""
        args = _parser().parse_args(["send", "hello", *argv])
        assert args.target == expected

    @pytest.mark.parametrize(
        "argv",
        [
            ["--target", "all", "--target", "B"],
            ["--target", "A", "--target", "all"],
            ["--target", "A", "--target", " all "],
            ["--target", "A", "--target", "B,all"],
            ["--target", "A, all"],
            ["--target", "all,B"],
            ["--target", "all,all"],
        ],
    )
    def test_broadcast_mixed_with_recipients_is_refused(
        self, argv: list[str], capsys: pytest.CaptureFixture[str]
    ) -> None:
        """``all`` beside any recipient, in one value or across flags, is refused."""
        with pytest.raises(SystemExit) as exc:
            _parser().parse_args(["send", "hello", *argv])
        assert exc.value.code == 2
        assert "--target all broadcasts on its own" in capsys.readouterr().err

    def test_message_is_required(self) -> None:
        with pytest.raises(SystemExit):
            _parser().parse_args(["send"])


class TestWaitParser:
    """Cover the ``wait`` argument surface."""

    def test_defaults_and_func_binding(self) -> None:
        args = _parser().parse_args(["wait"])
        assert args.func is _cmd_wait
        assert args.uri == default_hub_uri()
        assert args.name == "USER"
        assert args.for_name is None
        assert args.timeout == pytest.approx(0.0)
        assert args.directed_only is False
        assert args.role is None
        assert args.wake_jitter == pytest.approx(8.0)
        assert args.token is None
        assert args.wake_capability == WAKE_PASSIVE
        assert args.ready_timeout == pytest.approx(60.0)

    def test_for_dest_directed_flag_and_role_append(self) -> None:
        args = _parser().parse_args(
            [
                "wait",
                "--for",
                "TEAM/*",
                "--directed-only",
                "--role",
                "proj/lead",
                "--role",
                "proj/second",
                "--wake-jitter",
                "0.0",
            ]
        )
        assert args.for_name == "TEAM/*"
        assert args.directed_only is True
        assert args.role == ["proj/lead", "proj/second"]
        assert args.wake_jitter == pytest.approx(0.0)

    def test_wake_capability_accepts_a_valid_choice(self) -> None:
        args = _parser().parse_args(["wait", "--wake-capability", "direct"])
        assert args.wake_capability == "direct"

    def test_wake_capability_rejects_an_unknown_choice(self) -> None:
        with pytest.raises(SystemExit):
            _parser().parse_args(["wait", "--wake-capability", "telepathy"])

    def test_no_takeover_is_off_by_default_and_set_by_its_flag(self) -> None:
        assert _parser().parse_args(["wait"]).no_takeover is False
        assert _parser().parse_args(["wait", "--no-takeover"]).no_takeover is True


class TestListenParser:
    """Cover the ``listen`` argument surface."""

    def test_defaults_and_func_binding(self) -> None:
        args = _parser().parse_args(["listen"])
        assert args.func is _cmd_listen
        assert args.uri == default_hub_uri()
        assert args.name == "USER"
        assert args.token is None
        assert args.ready_timeout == pytest.approx(60.0)
        assert args.for_name is None
        assert args.decrypt_key_file is None

    def test_for_dest_and_decrypt_key_override(self) -> None:
        args = _parser().parse_args(
            ["listen", "--for", "AGENT-A", "--decrypt-key-file", "/keys/chat.key"]
        )
        assert args.for_name == "AGENT-A"
        assert args.decrypt_key_file == "/keys/chat.key"
