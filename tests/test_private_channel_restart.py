# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — a private channel's messages stay out of the public history after a restart
"""Replay and the history surfaces keep a channel's chat out of the public history.

The live route never puts a channel chat into the public history. These tests
restart a journal-backed hub and require the same of the replayed history, of
``history_request`` and of ``resume_request``, including for a journal row in
the shape earlier releases wrote.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hub_e2e_helpers import AgentHandle, close_agents, connect_agent, running_hub
from synapse_channel.core.channels import is_channel_chat
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore


async def _open_channel(alice: AgentHandle, bob: AgentHandle, channel: str) -> None:
    """Create ``channel`` as alice and bring bob in by invitation."""
    await alice.agent.channel_create(channel)
    await alice.recorder.wait_for(
        lambda item: item.get("type") == "channel_result" and item.get("ok") is True
    )
    await alice.agent.channel_invite(channel, "bob")
    await alice.recorder.wait_for(
        lambda item: (
            item.get("type") == "channel_result"
            and item.get("ok") is True
            and "invited" in str(item.get("payload", ""))
        )
    )
    await bob.agent.channel_join(channel)
    await bob.recorder.wait_for(
        lambda item: item.get("type") == "channel_result" and item.get("ok") is True
    )


def _payloads(items: Any) -> list[str]:
    return [str(item.get("payload")) for item in items if isinstance(item, dict)]


async def test_a_channel_chat_stays_out_of_public_history_after_a_restart(tmp_path: Path) -> None:
    """After a restart a non-member is served the public chat, never the channel's."""
    path = tmp_path / "events.db"
    store = EventStore(path)
    hub = SynapseHub(journal=store, max_history=20)
    async with running_hub(hub) as (_, uri):
        alice = await connect_agent("alice", uri)
        bob = await connect_agent("bob", uri)
        try:
            await _open_channel(alice, bob, "ops")
            await alice.agent.chat("channel-secret", channel="ops")
            await bob.recorder.wait_for(
                lambda item: item.get("type") == "chat" and item.get("payload") == "channel-secret"
            )
            await alice.agent.chat("public-hello")
            await bob.recorder.wait_for(
                lambda item: item.get("type") == "chat" and item.get("payload") == "public-hello"
            )
        finally:
            await close_agents(alice, bob)
    store.close()

    reopened = EventStore(path)
    restarted = SynapseHub(journal=reopened, max_history=20)
    try:
        assert "public-hello" in _payloads(restarted.chat_history)
        assert "channel-secret" not in _payloads(restarted.chat_history)
        async with running_hub(restarted) as (_, uri):
            carol = await connect_agent("carol", uri)
            try:
                await carol.agent.request_history(limit=None)
                history = await carol.recorder.wait_for(
                    lambda item: item.get("type") == "history_snapshot"
                )
                await carol.agent.request_resume(since=0)
                resume = await carol.recorder.wait_for(
                    lambda item: item.get("type") == "resume_snapshot"
                )
            finally:
                await close_agents(carol)
    finally:
        reopened.close()
    served = repr(history) + repr(resume)
    assert "public-hello" in served
    assert "channel-secret" not in served


def test_an_older_journal_row_with_a_channel_stays_out_of_public_history(tmp_path: Path) -> None:
    """A channel chat journalled by an earlier release replays into no public history."""
    path = tmp_path / "events.db"
    store = EventStore(path)
    store.append(
        EventKind.CHAT,
        {"type": "chat", "sender": "alice", "channel": "ops", "payload": "old-secret", "msg_id": 7},
    )
    store.append(
        EventKind.CHAT,
        {"type": "chat", "sender": "alice", "target": "all", "payload": "old-public", "msg_id": 8},
    )
    store.close()
    reopened = EventStore(path)
    try:
        hub = SynapseHub(journal=reopened, max_history=20)
        assert _payloads(hub.chat_history) == ["old-public"]
        assert hub.message_seq >= 8
    finally:
        reopened.close()


async def test_history_and_resume_never_serve_a_channel_chat(tmp_path: Path) -> None:
    """The served history filters channel chat even if one reached the in-memory history."""
    hub = SynapseHub(max_history=20)
    hub.chat_history.append(
        {"type": "chat", "sender": "alice", "channel": "ops", "payload": "leaked", "msg_id": 1}
    )
    hub.chat_history.append(
        {"type": "chat", "sender": "alice", "target": "all", "payload": "public", "msg_id": 2}
    )
    async with running_hub(hub) as (_, uri):
        carol = await connect_agent("carol", uri)
        try:
            await carol.agent.request_history(limit=None)
            history = await carol.recorder.wait_for(
                lambda item: item.get("type") == "history_snapshot"
            )
            await carol.agent.request_resume(since=0)
            resume = await carol.recorder.wait_for(
                lambda item: item.get("type") == "resume_snapshot"
            )
        finally:
            await close_agents(carol)
    assert "leaked" not in repr(history) + repr(resume)
    assert "public" in repr(history) and "public" in repr(resume)


def test_the_channel_predicate_reads_the_channel_field() -> None:
    """A blank or missing channel is public; any named channel is not."""
    assert is_channel_chat({"channel": "ops"}) is True
    assert is_channel_chat({"channel": "  "}) is False
    assert is_channel_chat({"channel": None}) is False
    assert is_channel_chat({}) is False
