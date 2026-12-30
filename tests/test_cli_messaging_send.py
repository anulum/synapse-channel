# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the messaging CLI commands (send/wait/listen)

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path

import pytest
from websockets.asyncio.server import ServerConnection, serve

from cli_e2e_helpers import WAIT_FOR_THE_HUB
from hang_guard import HANG_GUARD_SECONDS, HUB_ANSWER_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, free_port, running_hub
from synapse_channel import cli_messaging, cli_messaging_send
from synapse_channel.cli import main as cli_main
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.payload_crypto import PAYLOAD_PLACEHOLDER
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.wake_capability import WAKE_PANE_BRIDGE, WAKE_PASSIVE

REPO_ROOT = Path(__file__).resolve().parents[1]


async def _answer_who(websocket: ServerConnection, message: str | bytes) -> None:
    """Answer a roster request the way a hub that accepted the sender does."""
    if json.loads(message).get("type") == MessageType.WHO_REQUEST:
        await websocket.send(json.dumps({"type": MessageType.WHO_SNAPSHOT, "sender": "Hub"}))


async def _scripted_verdict_hub(
    frames: list[dict[str, object]], *, accept: bool
) -> tuple[str, Callable[[], Awaitable[None]]]:
    """Start a hub that gives its verdict on the sender only after a delay.

    It records every frame it receives. Half a second after the roster request
    it either answers it (``accept``) or refuses the identity proof the way the
    hub's identity gate does: an ``ERROR`` with ``verification_result``, then a
    ``4013`` close with the identity reason. The delay is longer than the old
    fixed post-welcome grace window, which read silence as acceptance.
    """

    async def hub(websocket: ServerConnection) -> None:
        await websocket.send(json.dumps({"type": "welcome", "sender": "Hub", "target": "self"}))
        async for message in websocket:
            frame = json.loads(message)
            frames.append(frame)
            if frame.get("type") != MessageType.WHO_REQUEST:
                continue
            await asyncio.sleep(0.5)
            if accept:
                await _answer_who(websocket, message)
                continue
            await websocket.send(
                json.dumps(
                    {
                        "type": MessageType.ERROR,
                        "sender": "Hub",
                        "payload": "identity pin mismatch",
                        "verification_result": "pin_mismatch",
                    }
                )
            )
            await websocket.close(4013, "identity pin mismatch")
            return

    port = free_port()
    server = await serve(hub, "localhost", port)

    async def stop() -> None:
        server.close()
        await server.wait_closed()

    return f"ws://localhost:{port}", stop


async def test_send_reports_an_identity_refusal_that_comes_after_the_welcome(
    capsys: pytest.CaptureFixture[str],
) -> None:
    frames: list[dict[str, object]] = []
    uri, stop = await _scripted_verdict_hub(frames, accept=False)
    try:
        code = await cli_messaging._send(
            uri=uri,
            name="P/pinned",
            target="all",
            message="must not count as sent",
            wait_seconds=0.0,
            ready_timeout=HANG_GUARD_SECONDS,
        )
    finally:
        await stop()

    assert code == 1
    out = capsys.readouterr().out
    assert "identity proof refused" in out
    assert "code 4013" in out
    assert [frame["type"] for frame in frames] == [MessageType.HEARTBEAT, MessageType.WHO_REQUEST]


async def test_send_goes_out_once_the_hub_accepts_the_sender_after_the_welcome(
    capsys: pytest.CaptureFixture[str],
) -> None:
    frames: list[dict[str, object]] = []
    uri, stop = await _scripted_verdict_hub(frames, accept=True)
    try:
        code = await cli_messaging._send(
            uri=uri,
            name="P/pinned",
            target="all",
            message="accepted",
            wait_seconds=0.0,
            ready_timeout=HANG_GUARD_SECONDS,
        )
    finally:
        await stop()

    assert code == 0
    assert "identity" not in capsys.readouterr().out
    chats = [frame for frame in frames if frame["type"] == MessageType.CHAT]
    assert [frame["payload"] for frame in chats] == ["accepted"]


async def test_send_delivers_message_and_prints_replies(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        fast = await connect_agent("FAST", uri)
        send_task = asyncio.create_task(
            cli_messaging._send(
                uri=uri,
                name="USER",
                target="FAST",
                message="ping",
                wait_seconds=HUB_ANSWER_SECONDS,
            )
        )
        try:
            await fast.recorder.wait_for(
                lambda message: (
                    message.get("type") == "chat"
                    and message.get("sender") == "USER"
                    and message.get("payload") == "ping"
                )
            )
            await fast.agent.chat("pong", target="USER")
            code = await send_task
        finally:
            await close_agents(fast)

    assert code == 0
    out = capsys.readouterr().out
    assert "FAST: pong" in out


async def test_send_neutralises_terminal_controls_in_replies(
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = "pong\x1b]52;c;YQ==\x07\nspoof"
    async with running_hub(SynapseHub()) as (_hub, uri):
        fast = await connect_agent("FAST", uri)
        send_task = asyncio.create_task(
            cli_messaging._send(
                uri=uri,
                name="USER",
                target="FAST",
                message="ping",
                wait_seconds=HUB_ANSWER_SECONDS,
            )
        )
        try:
            await fast.recorder.wait_for(
                lambda message: message.get("type") == "chat" and message.get("sender") == "USER"
            )
            await fast.agent.chat(payload, target="USER")
            code = await send_task
        finally:
            await close_agents(fast)

    out = capsys.readouterr().out
    assert code == 0
    assert r"FAST: pong\x1b]52;c;YQ==\x07\nspoof" in out
    assert "\x1b" not in out
    assert "\x07" not in out


async def test_send_waits_but_prints_nothing_without_replies(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        code = await cli_messaging._send(
            uri=uri,
            name="USER",
            target="all",
            message="ping",
            wait_seconds=0.01,
        )

    assert code == 0
    assert capsys.readouterr().out == ""


async def test_send_skips_wait_when_zero() -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        try:
            code = await cli_messaging._send(
                uri=uri,
                name="USER",
                target="all",
                message="ping",
                wait_seconds=0.0,
            )
            message = await observer.recorder.wait_for(
                lambda item: item.get("type") == "chat" and item.get("sender") == "USER"
            )
        finally:
            await close_agents(observer)

    assert code == 0
    assert message["target"] == "all"
    assert message["payload"] == "ping"


async def test_send_reports_unreachable_hub(capsys: pytest.CaptureFixture[str]) -> None:
    code = await cli_messaging._send(
        uri=f"ws://127.0.0.1:{free_port()}",
        name="USER",
        target="all",
        message="ping",
        wait_seconds=0.0,
        ready_timeout=0.1,
    )
    assert code == 1
    assert "Could not reach hub" in capsys.readouterr().out


async def test_send_reports_connected_hub_without_welcome(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def wait_for_client(websocket: ServerConnection) -> None:
        await websocket.wait_closed()

    async with serve(wait_for_client, "127.0.0.1", 0) as server:
        uri = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        code = await cli_messaging._send(
            uri=uri,
            name="USER",
            target="all",
            message="ping",
            wait_seconds=0.0,
            ready_timeout=HUB_ANSWER_SECONDS,
        )

    assert code == 1
    said = f"Connected to hub at {uri}. No welcome arrived within {HUB_ANSWER_SECONDS:g}s."
    assert said in capsys.readouterr().out


async def test_send_reports_hub_at_capacity_distinctly(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # A real hub that is up but full must read as capacity, not as an absent hub.
    async with running_hub(SynapseHub(max_clients=1)) as (_hub, uri):
        filler = await connect_agent("FILLER", uri)
        try:
            code = await cli_messaging._send(
                uri=uri,
                name="USER",
                target="all",
                message="ping",
                wait_seconds=0.0,
                ready_timeout=HANG_GUARD_SECONDS / 30,
            )
        finally:
            await close_agents(filler)

    assert code == 1
    out = capsys.readouterr().out
    assert "hub at capacity" in out
    assert "code 4013" in out
    assert "Could not reach hub" not in out


async def test_send_reports_name_conflict_instead_of_dropping_silently(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # A name conflict (4009) is only reported after the welcome handshake, so a
    # "ready" connection can already be doomed. The send must surface it instead of
    # writing the message into a dying socket and losing it silently — the failure
    # that read as "messages between terminals never arrive".
    async with running_hub(SynapseHub()) as (_hub, uri):
        holder = await connect_agent("DUP", uri)
        try:
            code = await cli_messaging._send(
                uri=uri,
                name="DUP",
                target="all",
                message="lost?",
                wait_seconds=0.0,
                ready_timeout=HANG_GUARD_SECONDS,
            )
        finally:
            await close_agents(holder)

    assert code == 1
    out = capsys.readouterr().out
    assert "code 4009" in out or "name conflict" in out


def test_cmd_send_dispatches_real_command(capsys: pytest.CaptureFixture[str]) -> None:
    ns = argparse.Namespace(
        uri=f"ws://127.0.0.1:{free_port()}",
        name="USER",
        target="all",
        message="hi",
        wait_seconds=0.0,
        priority=False,
        token=None,
        ready_timeout=0.1,
    )
    assert cli_messaging._cmd_send(ns) == 1
    assert "Could not reach hub" in capsys.readouterr().out


async def test_send_threads_token_to_agent() -> None:
    token = "s3cret"
    async with running_hub(SynapseHub(authenticator=TokenAuthenticator([token]))) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri, token=token)
        try:
            code = await cli_messaging._send(
                uri=uri,
                name="U",
                target="all",
                message="hi",
                wait_seconds=0.0,
                token=token,
            )
            message = await observer.recorder.wait_for(
                lambda item: item.get("type") == "chat" and item.get("sender") == "U"
            )
        finally:
            await close_agents(observer)

    assert code == 0
    assert message["payload"] == "hi"


async def test_send_marks_priority() -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        try:
            code = await cli_messaging._send(
                uri=uri,
                name="U",
                target="all",
                message="!",
                wait_seconds=0.0,
                priority=True,
            )
            message = await observer.recorder.wait_for(
                lambda item: item.get("type") == "chat" and item.get("sender") == "U"
            )
        finally:
            await close_agents(observer)

    assert code == 0
    assert message["priority"] is True


async def test_send_normalizes_waiter_identity_before_connecting() -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        waiter = await connect_agent("api-dev-rx", uri)
        observer = await connect_agent("OBSERVER", uri)
        try:
            code = await cli_messaging._send(
                uri=uri,
                name="api-dev-rx",
                target="OBSERVER",
                message="ready",
                wait_seconds=0.0,
            )
            message = await observer.recorder.wait_for(
                lambda item: item.get("type") == "chat" and item.get("payload") == "ready"
            )
        finally:
            await close_agents(waiter, observer)

    assert code == 0
    assert message["sender"] == "api-dev"
    assert message["target"] == "OBSERVER"


async def test_send_require_recipient_succeeds_with_receipt(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        try:
            code = await cli_messaging._send(
                uri=uri,
                name="USER",
                target="OBSERVER",
                message="ping",
                wait_seconds=0.0,
                require_recipient=True,
            )
        finally:
            await close_agents(observer)

    assert code == 0
    assert "delivered to OBSERVER" in capsys.readouterr().out


async def test_send_require_recipient_counts_live_waiter_for_logical_identity(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with running_hub(SynapseHub(private_directed_messages=True)) as (_hub, uri):
        waiter = await connect_agent(
            "user/terminal-38253-rx", uri, wake_capability=WAKE_PANE_BRIDGE
        )
        try:
            code = await cli_messaging._send(
                uri=uri,
                name="COORDINATOR",
                target="user/terminal-38253",
                message="wake",
                wait_seconds=0.0,
                require_recipient=True,
            )
            message = await waiter.recorder.wait_for(
                lambda item: item.get("type") == "chat" and item.get("payload") == "wake"
            )
        finally:
            await close_agents(waiter)

    assert code == 0
    assert message["target"] == "user/terminal-38253"
    assert "delivered to user/terminal-38253 (pane bridge)" in capsys.readouterr().out


async def test_send_require_recipient_counts_project_waiter_as_logical_seat(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with running_hub(SynapseHub(private_directed_messages=True)) as (_hub, uri):
        waiter = await connect_agent(
            "SYNAPSE-CHANNEL/kimi-3dcd-rx", uri, wake_capability=WAKE_PASSIVE
        )
        try:
            code = await cli_messaging._send(
                uri=uri,
                name="COORDINATOR",
                target="SYNAPSE-CHANNEL",
                message="wake",
                wait_seconds=0.0,
                require_recipient=True,
            )
            message = await waiter.recorder.wait_for(
                lambda item: item.get("type") == "chat" and item.get("payload") == "wake"
            )
        finally:
            await close_agents(waiter)

    assert code == 0
    assert message["target"] == "SYNAPSE-CHANNEL"
    assert "delivered to SYNAPSE-CHANNEL/kimi-3dcd (passive receiver)" in capsys.readouterr().out


async def test_concurrent_cli_processes_keep_receipts_and_output_associated() -> None:
    """Independent send processes cannot exchange receipt or stdout identity."""

    async def run_send(uri: str, *, sender: str, target: str, message: str) -> tuple[int, str, str]:
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "synapse_channel.cli",
            "send",
            "--uri",
            uri,
            "--name",
            sender,
            "--target",
            target,
            "--require-recipient",
            "--wait-seconds",
            "0.2",
            *WAIT_FOR_THE_HUB,
            message,
            cwd=REPO_ROOT,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=HANG_GUARD_SECONDS
            )
        finally:
            if process.returncode is None:
                process.kill()
                await asyncio.wait_for(process.wait(), timeout=HANG_GUARD_SECONDS)
        assert process.returncode is not None
        return process.returncode, stdout.decode(), stderr.decode()

    async with running_hub(SynapseHub()) as (_hub, uri):
        alpha = await connect_agent("ALPHA-TARGET", uri)
        beta = await connect_agent("BETA-TARGET", uri)
        try:
            alpha_result, beta_result = await asyncio.gather(
                run_send(
                    uri,
                    sender="ALPHA-SENDER",
                    target="ALPHA-TARGET",
                    message="alpha-body",
                ),
                run_send(
                    uri,
                    sender="BETA-SENDER",
                    target="BETA-TARGET",
                    message="beta-body",
                ),
            )
            alpha_message = await alpha.recorder.wait_for(
                lambda item: item.get("payload") == "alpha-body"
            )
            beta_message = await beta.recorder.wait_for(
                lambda item: item.get("payload") == "beta-body"
            )
        finally:
            await close_agents(alpha, beta)

    assert alpha_result[0] == 0
    assert alpha_result[2] == ""
    assert "delivered to ALPHA-TARGET" in alpha_result[1]
    assert "BETA-SENDER" not in alpha_result[1]
    assert "beta-body" not in alpha_result[1]
    assert beta_result[0] == 0
    assert beta_result[2] == ""
    assert "delivered to BETA-TARGET" in beta_result[1]
    assert "ALPHA-SENDER" not in beta_result[1]
    assert "alpha-body" not in beta_result[1]
    assert alpha_message["sender"] == "ALPHA-SENDER"
    assert beta_message["sender"] == "BETA-SENDER"
    assert alpha_message["client_msg_id"] != beta_message["client_msg_id"]


async def test_concurrent_directed_sends_reject_each_others_chat_as_replies(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The in-process callback evidence covers the foreign-target rejection."""
    async with running_hub(SynapseHub()) as (_hub, uri):
        alpha = await connect_agent("ALPHA-TARGET", uri)
        beta = await connect_agent("BETA-TARGET", uri)
        try:
            codes = await asyncio.gather(
                cli_messaging._send(
                    uri=uri,
                    name="ALPHA-SENDER",
                    target="ALPHA-TARGET",
                    message="alpha-body",
                    wait_seconds=0.1,
                    require_recipient=True,
                ),
                cli_messaging._send(
                    uri=uri,
                    name="BETA-SENDER",
                    target="BETA-TARGET",
                    message="beta-body",
                    wait_seconds=0.1,
                    require_recipient=True,
                ),
            )
        finally:
            await close_agents(alpha, beta)

    output = capsys.readouterr().out
    assert tuple(codes) == (0, 0)
    assert "delivered to ALPHA-TARGET" in output
    assert "delivered to BETA-TARGET" in output
    assert "ALPHA-SENDER:" not in output
    assert "BETA-SENDER:" not in output


async def test_channel_send_prints_only_replies_from_its_channel(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A public chat observed during a channel reply window is not a reply."""
    async with running_hub(SynapseHub()) as (_hub, uri):
        owner = await connect_agent("OWNER", uri)
        await owner.agent.channel_create("ops")
        await owner.recorder.wait_for(
            lambda item: item.get("type") == "channel_result" and item.get("channel") == "ops"
        )
        await owner.agent.channel_invite("ops", "USER")
        await owner.recorder.wait_for(
            lambda item: (
                item.get("type") == "channel_result" and "invited" in str(item.get("payload"))
            )
        )
        member = await connect_agent("USER", uri)
        await member.agent.channel_join("ops")
        await member.recorder.wait_for(
            lambda item: item.get("type") == "channel_result" and item.get("channel") == "ops"
        )
        await close_agents(member)

        send_task = asyncio.create_task(
            cli_messaging._send(
                uri=uri,
                name="USER",
                target="all",
                message="request",
                channel="ops",
                wait_seconds=HUB_ANSWER_SECONDS,
            )
        )
        try:
            await owner.recorder.wait_for(
                lambda item: item.get("type") == "chat" and item.get("payload") == "request"
            )
            await owner.agent.chat("channel-reply", channel="ops")
            await owner.agent.chat("public-noise")
            code = await send_task
        finally:
            await close_agents(owner)

    output = capsys.readouterr().out
    assert code == 0
    assert "OWNER: channel-reply" in output
    assert "public-noise" not in output


@pytest.mark.parametrize(
    ("target", "explicit_recipients", "expected_recipients"),
    [
        ("ENCRYPTED", None, ["ENCRYPTED"]),
        ("all", None, []),
        ("ENCRYPTED", ["ARCHIVE", "ENCRYPTED"], ["ARCHIVE", "ENCRYPTED"]),
    ],
)
async def test_send_builds_each_supported_encrypted_recipient_route(
    tmp_path: Path,
    target: str,
    explicit_recipients: list[str] | None,
    expected_recipients: list[str],
) -> None:
    """Encryption covers directed, broadcast, and explicit recipient routes."""
    key_file = tmp_path / "payload.key"
    key_file.write_bytes(b"k" * 32)
    key_file.chmod(0o600)
    async with running_hub(SynapseHub()) as (_hub, uri):
        receiver = await connect_agent("ENCRYPTED", uri)
        try:
            code = await cli_messaging._send(
                uri=uri,
                name="USER",
                target=target,
                message="secret",
                wait_seconds=0.0,
                encrypt_key_file=str(key_file),
                encrypt_recipients=explicit_recipients,
            )
            delivered = await receiver.recorder.wait_for(
                lambda item: item.get("type") == "chat" and item.get("sender") == "USER"
            )
        finally:
            await close_agents(receiver)

    assert code == 0
    assert delivered["payload"] == PAYLOAD_PLACEHOLDER
    assert delivered["encrypted"]["recipients"] == expected_recipients
    assert str(delivered["encrypted"]["key_id"]).startswith("payload:")


def test_ephemeral_send_name_contains_the_process_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(os, "getpid", lambda: 1729)
    assert cli_messaging_send.ephemeral_send_name() == "send-1729"


async def test_send_ignores_an_older_replayed_receipt_for_the_same_sender(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A reconnect receipt cannot be mistaken for the new send's verdict."""
    store = EventStore(tmp_path / "events.db")
    old_seq = store.commit_delivery_receipt_request(
        chat={
            "sender": "USER",
            "target": "OLD-TARGET",
            "msg_id": 1,
            "payload": "old",
            "client_msg_id": "old-client-message",
        },
        requested={
            "sender": "USER",
            "target": "OLD-TARGET",
            "message_id": 1,
            "client_msg_id": "old-client-message",
        },
    )
    store.commit_delivery_receipt_transition(
        kind="delivery_receipt_immediate",
        payload={
            "sender": "USER",
            "target": "OLD-TARGET",
            "message_id": 1,
            "message_seq": old_seq,
            "client_msg_id": "old-client-message",
            "delivered": False,
            "deferred": False,
        },
        notification={
            "type": "delivery_receipt",
            "sender": "Hub",
            "target": "USER",
            "message_target": "OLD-TARGET",
            "payload": "delivery failed: no online recipient matched OLD-TARGET",
            "client_msg_id": "old-client-message",
            "delivered": False,
            "deferred": False,
        },
        state="pending",
    )

    async with running_hub(SynapseHub(journal=store)) as (_hub, uri):
        receiver = await connect_agent("NEW-TARGET", uri)
        try:
            code = await cli_messaging._send(
                uri=uri,
                name="USER",
                target="NEW-TARGET",
                message="new",
                wait_seconds=0.0,
                require_recipient=True,
            )
            message = await receiver.recorder.wait_for(
                lambda item: item.get("type") == "chat" and item.get("payload") == "new"
            )
        finally:
            await close_agents(receiver)

    output = capsys.readouterr().out
    assert code == 0
    assert str(message["client_msg_id"]).startswith("cli-")
    assert message["client_msg_id"] != "old-client-message"
    assert "delivered to NEW-TARGET" in output
    assert "OLD-TARGET" not in output
    store.close()


async def test_send_require_recipient_fails_without_online_recipient(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        code = await cli_messaging._send(
            uri=uri,
            name="USER",
            target="MISSING",
            message="ping",
            wait_seconds=0.0,
            require_recipient=True,
            receipt_timeout=HANG_GUARD_SECONDS,
        )

    assert code == 1
    assert "delivery failed: no online recipient matched MISSING" in capsys.readouterr().out


async def test_directed_send_fails_without_online_recipient_by_default(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        code = await cli_messaging._send(
            uri=uri,
            name="USER",
            target="MISSING",
            message="ping",
            wait_seconds=0.0,
            receipt_timeout=HANG_GUARD_SECONDS,
        )

    assert code == 1
    assert "delivery failed: no online recipient matched MISSING" in capsys.readouterr().out


async def test_directed_send_fails_by_default_when_only_a_stale_socket_matches(
    capsys: pytest.CaptureFixture[str],
) -> None:
    now = [0.0]
    hub = SynapseHub(recipient_liveness_window=1.0, clock=lambda: now[0])
    async with running_hub(hub) as (_hub, uri):
        observer = await connect_agent("OBSERVER", uri)
        try:
            now[0] = 2.0
            code = await cli_messaging._send(
                uri=uri,
                name="USER",
                target="OBSERVER",
                message="ping",
                wait_seconds=0.0,
                receipt_timeout=HANG_GUARD_SECONDS,
            )
        finally:
            await close_agents(observer)

    assert code == 1
    out = capsys.readouterr().out
    assert "no live recipient matched OBSERVER" in out
    assert "stale sockets: OBSERVER" in out


async def test_send_require_recipient_fails_without_hub_receipt(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def receiptless_hub(websocket: ServerConnection) -> None:
        await websocket.send(json.dumps({"type": "welcome", "sender": "Hub", "target": "self"}))
        async for message in websocket:
            await _answer_who(websocket, message)

    port = free_port()
    server = await serve(receiptless_hub, "localhost", port)
    try:
        code = await cli_messaging._send(
            uri=f"ws://localhost:{port}",
            name="USER",
            target="MISSING",
            message="ping",
            wait_seconds=0.0,
            require_recipient=True,
            receipt_timeout=0.03,
        )
    finally:
        server.close()
        await server.wait_closed()

    assert code == 3
    assert "delivery unknown: no matching receipt from hub for MISSING" in capsys.readouterr().out


async def test_default_directed_receipt_reports_unknown_for_an_older_hub(
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def receiptless_hub(websocket: ServerConnection) -> None:
        await websocket.send(json.dumps({"type": "welcome", "sender": "Hub", "target": "self"}))
        async for message in websocket:
            await _answer_who(websocket, message)

    port = free_port()
    server = await serve(receiptless_hub, "localhost", port)
    try:
        code = await cli_messaging._send(
            uri=f"ws://localhost:{port}",
            name="USER",
            target="LEGACY",
            message="ping",
            wait_seconds=0.0,
            receipt_timeout=0.03,
        )
    finally:
        server.close()
        await server.wait_closed()

    assert code == 3
    assert "delivery unknown: no matching receipt from hub for LEGACY" in capsys.readouterr().out


def test_send_waiter_identity_normalization_is_documented() -> None:
    readme = " ".join((REPO_ROOT / "README.md").read_text(encoding="utf-8").split())
    cli_docs = " ".join((REPO_ROOT / "docs" / "cli.md").read_text(encoding="utf-8").split())

    assert "synapse send --name api-dev-rx ..." in readme
    assert "sends as `api-dev`" in readme
    assert "one-shot send accidentally uses a waiter name" in cli_docs
    assert "avoids the hub's duplicate-name refusal" in cli_docs
    assert "synapse send --require-recipient" in cli_docs


async def test_send_reports_a_failed_encryption(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A key file of the wrong shape fails the send before anything leaves."""
    bad_key = tmp_path / "payload.key"
    bad_key.write_bytes(b"short")  # a valid file, but not a 32-byte key
    async with running_hub(SynapseHub()) as (_hub, uri):
        code = await cli_messaging._send(
            uri=uri,
            name="USER",
            target="FAST",
            message="secret",
            wait_seconds=0.0,
            encrypt_key_file=str(bad_key),
        )
    assert code == 1
    assert "encryption failed:" in capsys.readouterr().out


@pytest.mark.parametrize("timeout", ["0", "-1", "301", "nan", "inf"])
def test_send_refuses_a_receipt_timeout_outside_the_bound(
    timeout: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """The send command rejects a deadline it cannot honour before it connects."""
    code = cli_main(
        [
            "send",
            "--uri",
            "ws://127.0.0.1:9",
            "--wait-seconds",
            "0",
            "--ready-timeout",
            "0.1",
            "--receipt-timeout",
            timeout,
            "ping",
        ]
    )
    assert code == 1
    captured = capsys.readouterr()
    assert "invalid receipt timeout" in captured.out
    assert "Could not reach hub" not in captured.out


async def test_unknown_send_does_not_abort_a_socket_that_is_already_gone(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A vanished socket is reported unknown without touching a missing transport."""

    class Gone(SynapseAgent):
        """A connected client whose chat socket disappears before the write."""

        async def send_message(
            self,
            msg_type: str,
            *,
            target: str = "all",
            payload: str = "",
            sign_identity: bool = False,
            **extra: object,
        ) -> None:
            if msg_type == MessageType.CHAT:
                self.transport.connection = None
                raise OSError("socket already gone")
            await super().send_message(
                msg_type,
                target=target,
                payload=payload,
                sign_identity=sign_identity,
                **extra,
            )

    async with running_hub(SynapseHub()) as (_hub, uri):
        code = await cli_messaging._send(
            uri=uri,
            name="USER",
            target="all",
            message="ping",
            wait_seconds=0.0,
            ready_timeout=HANG_GUARD_SECONDS,
            agent_factory=Gone,
        )
    assert code == 3
    captured = capsys.readouterr().out
    assert "delivery unknown: send was not confirmed for all" in captured
    assert "client_msg_id=" in captured
    assert "socket already gone" not in captured
