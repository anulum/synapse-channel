# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — file records for directed messages the hub could not deliver
"""A directed message no recipient received also lands as a file, only when configured."""

from __future__ import annotations

import argparse
import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import running_hub
from synapse_channel import cli_messaging, cli_messaging_send
from synapse_channel.core.directed_delivery_liveness import (
    NO_LIVE_RECIPIENT,
    NO_ONLINE_RECIPIENT,
    RECIPIENT_TRANSPORT_UNAVAILABLE,
)
from synapse_channel.core.hub import SynapseHub
from synapse_channel.undelivered_records import (
    UNDELIVERED_DIR_ENV,
    UNDELIVERED_REASONS,
    record_path,
    write_undelivered_record,
)

AT = datetime(2026, 12, 8, 22, 15, 30, tzinfo=UTC)


def _write(folder: Path, **changes: Any) -> Path:
    options: dict[str, Any] = {
        "sender": "SYNAPSE-CHANNEL/claude-f636-tx",
        "target": "CEO/claude-a21597a3",
        "message": "f636 -> CEO: ack",
        "client_msg_id": "cli-0123456789abcdef",
        "reason": NO_ONLINE_RECIPIENT,
        "at": AT,
        "encrypted": False,
    }
    options.update(changes)
    return write_undelivered_record(folder, **options)


def test_the_missing_recipient_reasons_are_exactly_three() -> None:
    assert (
        frozenset({NO_ONLINE_RECIPIENT, NO_LIVE_RECIPIENT, RECIPIENT_TRANSPORT_UNAVAILABLE})
        == UNDELIVERED_REASONS
    )
    assert UNDELIVERED_DIR_ENV == "SYNAPSE_UNDELIVERED_DIR"


@pytest.mark.parametrize(
    ("sender", "target", "expected"),
    [
        (
            "SYNAPSE-CHANNEL/claude-f636-tx",
            "CEO/claude-a21597a3",
            "CEO/NOTE_20261208T221530Z_claude-f636-tx_to_claude-a21597a3_undelivered_89abcdef.md",
        ),
        ("USER", "MISSING", "direct/NOTE_20261208T221530Z_USER_to_MISSING_undelivered_89abcdef.md"),
        ("a b", "../x y/..", "x-y/NOTE_20261208T221530Z_a-b_to_unnamed_undelivered_89abcdef.md"),
    ],
)
def test_the_record_path_is_safe_unique_and_addressed(
    tmp_path: Path, sender: str, target: str, expected: str
) -> None:
    path = record_path(
        tmp_path, sender=sender, target=target, client_msg_id="cli-0123456789abcdef", at=AT
    )
    assert path == tmp_path / expected


def test_a_record_carries_the_message_its_metadata_and_a_digest(tmp_path: Path) -> None:
    path = _write(tmp_path, message="ack ```code``` inside")
    text = path.read_text(encoding="utf-8")
    assert text.splitlines()[:7] == [
        "# NOTE: a directed hub message no recipient received",
        "",
        "- From: `SYNAPSE-CHANNEL/claude-f636-tx`",
        "- To: `CEO/claude-a21597a3`",
        "- UTC: 2026-12-08T22:15:30Z",
        "- Hub reason: `no_online_recipient`",
        "- client_msg_id: `cli-0123456789abcdef`",
    ]
    assert "````text\nack ```code``` inside\n````" in text
    sidecar = path.with_name(path.name + ".sha256").read_text(encoding="utf-8")
    assert sidecar == f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"


def test_plain_text_uses_the_shortest_fence(tmp_path: Path) -> None:
    assert "```text\nhello\n```" in _write(tmp_path, message="hello").read_text(encoding="utf-8")


def test_an_encrypted_message_is_not_written_in_the_clear(tmp_path: Path) -> None:
    text = _write(tmp_path, message="secret", encrypted=True).read_text(encoding="utf-8")
    assert "secret" not in text
    assert "The message was sent encrypted, so its text is not written here." in text


def test_no_record_for_another_reason_and_nothing_is_overwritten(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="'acl_denied' is not a missing-recipient reason"):
        _write(tmp_path, reason="acl_denied")
    assert not any(tmp_path.iterdir())
    first = _write(tmp_path)
    original = first.read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        _write(tmp_path, message="a different text")
    assert first.read_text(encoding="utf-8") == original


@pytest.mark.parametrize(
    ("folder", "channel", "target", "reason"),
    [
        (None, "", "TEAM/missing", NO_ONLINE_RECIPIENT),
        ("set", "ops", "TEAM/missing", NO_ONLINE_RECIPIENT),
        ("set", "", "all", NO_ONLINE_RECIPIENT),
        ("set", "", "TEAM/missing", "acl_denied"),
        ("set", "", "TEAM/missing", ""),
    ],
)
def test_only_a_configured_directed_send_without_a_recipient_is_recorded(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    folder: str | None,
    channel: str,
    target: str,
    reason: str,
) -> None:
    cli_messaging_send._record_undelivered(
        str(tmp_path) if folder else None,
        {"reason": reason} if reason else {},
        "USER",
        "cli-1",
        target=target,
        message="m",
        channel=channel,
        encrypted=False,
    )
    assert not any(tmp_path.iterdir())
    assert capsys.readouterr().out == ""


def test_a_record_that_cannot_be_written_is_reported_and_the_send_still_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    cli_messaging_send._record_undelivered(
        str(blocker),
        {"reason": NO_ONLINE_RECIPIENT},
        "USER",
        "cli-1",
        target="TEAM/missing",
        message="m",
        channel="",
        encrypted=False,
    )
    assert capsys.readouterr().out.startswith("undelivered record not written: ")


async def test_a_directed_send_without_a_recipient_leaves_a_file_record(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        code = await cli_messaging._send(
            uri=uri,
            name="TEAM/sender",
            target="OTHER/missing",
            message="please review",
            wait_seconds=0.0,
            receipt_timeout=HANG_GUARD_SECONDS,
            on_refusal=cli_messaging_send.undelivered_hook(
                str(tmp_path),
                target="OTHER/missing",
                message="please review",
                channel="",
                encrypted=False,
            ),
        )
    assert code == 1
    records = sorted((tmp_path / "OTHER").glob("NOTE_*_sender_to_missing_undelivered_*.md"))
    assert len(records) == 1
    assert "please review" in records[0].read_text(encoding="utf-8")
    out = capsys.readouterr().out
    assert "delivery failed: no online recipient matched OTHER/missing" in out
    assert f"undelivered: recorded for OTHER/missing in {records[0]}" in out


async def test_without_a_records_folder_the_send_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    for folder in (None, ""):
        assert (
            cli_messaging_send.undelivered_hook(
                folder, target="OTHER/missing", message="m", channel="", encrypted=False
            )
            is None
        )
    async with running_hub(SynapseHub()) as (_hub, uri):
        code = await cli_messaging._send(
            uri=uri,
            name="TEAM/sender",
            target="OTHER/missing",
            message="m",
            wait_seconds=0.0,
            receipt_timeout=HANG_GUARD_SECONDS,
        )
    assert code == 1
    assert not any(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("option", "environment", "expected"),
    [
        ("/opt/records", "/env/records", "/opt/records"),
        (None, "/env/records", "/env/records"),
        (None, "", None),
        (None, None, None),
    ],
)
def test_the_option_wins_over_the_environment(
    monkeypatch: pytest.MonkeyPatch,
    option: str | None,
    environment: str | None,
    expected: str | None,
) -> None:
    seen: dict[str, Any] = {}

    async def fake_send(**options: Any) -> int:
        seen.update(options)
        return 1

    monkeypatch.setattr(cli_messaging_send, "_send", fake_send)
    if environment is None:
        monkeypatch.delenv(UNDELIVERED_DIR_ENV, raising=False)
    else:
        monkeypatch.setenv(UNDELIVERED_DIR_ENV, environment)
    args = argparse.Namespace(
        uri="ws://127.0.0.1:1",
        name="USER",
        target="OTHER/missing",
        message="m",
        wait_seconds=0.0,
        priority=False,
        token=None,
        ready_timeout=1.0,
        undelivered_dir=option,
    )
    assert cli_messaging_send._cmd_send(args) == 1
    hook = seen["on_refusal"]
    if expected is None:
        assert hook is None
    else:
        assert hook.args == (expected,)
        assert hook.keywords == {
            "target": "OTHER/missing",
            "message": "m",
            "channel": "",
            "encrypted": False,
        }


def test_the_send_parser_offers_the_records_folder() -> None:
    from synapse_channel.cli import build_parser

    args = build_parser().parse_args(["send", "--undelivered-dir", "/r", "--target", "A/b", "hi"])
    assert args.undelivered_dir == "/r"
    assert build_parser().parse_args(["send", "hi"]).undelivered_dir is None
