# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — messaging CLI listen command
"""Streaming listen command for the ``synapse`` CLI."""

from __future__ import annotations

import argparse
import asyncio
import sqlite3
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Final

from synapse_channel.cli_messaging_types import AgentFactory, AsyncRunner, ListenRunner
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.connection_protocols import ObservableConnection
from synapse_channel.connect_failures import (
    WAITER_WELCOME_SECONDS,
    describe_attempt_failure,
    describe_connect_failure,
    registration_failure_exit_code,
    welcomed,
)
from synapse_channel.core.payload_crypto import (
    PayloadContext,
    PayloadCryptoError,
    load_payload_key,
)
from synapse_channel.core.payload_replay import (
    PayloadReplayGuard,
    default_payload_replay_ledger,
    open_payload,
)
from synapse_channel.core.protocol import MessageType, is_recipient
from synapse_channel.core.wake_capability import WAKE_PASSIVE
from synapse_channel.terminal_text import terminal_chat_line, terminal_text

LISTENER_OPTIONS: Final[Mapping[str, object]] = MappingProxyType(
    {"verbose": True, "wake_capability": WAKE_PASSIVE}
)
"""How ``synapse listen`` connects. A listener prints frames and never acts on them,
so it declares itself ``passive``: the hub, ``synapse who`` and the dashboard read it
as presence, not as an agent to wake."""


def _closed_by_the_hub(agent: ObservableConnection, name: str, uri: str) -> int:
    """Print why the hub closed the connection and return the exit code for it."""
    code, reason = agent.last_close_code, agent.last_close_reason
    print(describe_connect_failure(name, uri, close_code=code, close_reason=reason))
    return registration_failure_exit_code(code, reason)


async def _listen(
    *,
    uri: str,
    name: str,
    agent_factory: AgentFactory = SynapseAgent,
    token: str | None = None,
    for_name: str | None = None,
    ready_timeout: float = WAITER_WELCOME_SECONDS,
    max_messages: int | None = None,
    decrypt_key_file: str | None = None,
    replay_ledger: str | None = None,
    require_replay_protection: bool = False,
) -> int:
    """Stream chat and presence updates to stdout until the connection ends.

    Parameters
    ----------
    uri : str
        Hub endpoint to connect to.
    name : str
        Display name the listener connects as.
    agent_factory : AgentFactory, default=SynapseAgent
        Factory for the client agent; injectable for testing.
    token : str | None, default=None
        Shared-secret token of a secured hub; ``None`` for an open hub.
    for_name : str | None, default=None
        When set, show only chats addressed to that name (or broadcast) and
        suppress presence updates — a focused per-agent inbox view.
    ready_timeout : float, default=WAITER_WELCOME_SECONDS
        Seconds to wait for the hub's welcome while the connection attempt goes on.
    max_messages : int | None, default=None
        Stop after printing this many messages; ``None`` listens until the
        connection ends. Zero checks readiness through the post-welcome
        interval without rendering chat or presence.
    decrypt_key_file : str | None, default=None
        Local 32-byte payload key used to decrypt encrypted chat envelopes.
    replay_ledger : str | None, default=None
        Replay ledger for decrypted envelopes; ``None`` uses the per-listener
        default under ``$XDG_DATA_HOME``. Used only with ``decrypt_key_file``.
    require_replay_protection : bool, default=False
        Refuse version 1 envelopes, which carry no replay identity.

    Returns
    -------
    int
        ``0`` when the listener stops intentionally (message cap or a clean
        client-side close after a successful session start with
        ``max_messages=0``). ``78`` when the hub refused the registration in a
        way that needs a changed configuration (a name held by a live socket,
        an invalid or reserved name, a refused identity proof), including a
        post-welcome close ``4009`` name conflict. ``1`` when the hub was
        unreachable or the connection died for any other hub-initiated reason,
        such as another session taking the name over. A lost socket always
        exits nonzero, with the close code and reason when the hub supplied them.
    """
    try:
        decrypt_key = load_payload_key(decrypt_key_file) if decrypt_key_file else None
    except (OSError, PayloadCryptoError) as exc:
        print(f"decryption key failed: {exc}")
        return 1
    replay_guard: PayloadReplayGuard | None = None
    if decrypt_key is not None:
        ledger = replay_ledger or default_payload_replay_ledger(name)
        try:
            replay_guard = PayloadReplayGuard(ledger)
        except (OSError, sqlite3.Error) as exc:
            print(f"replay ledger failed: {exc}")
            return 1
    printed = 0
    intentional_stop = False

    async def show(data: dict[str, Any]) -> None:
        nonlocal printed, intentional_stop
        if max_messages == 0:
            return
        msg_type = data.get("type")
        if msg_type == MessageType.CHAT:
            if for_name and not is_recipient(str(data.get("target", "all")), for_name):
                return
            rendered = _render_chat_payload(
                data,
                decrypt_key,
                replay_guard=replay_guard,
                require_replay_protection=require_replay_protection,
            )
            print(terminal_chat_line(data.get("sender"), rendered))
        elif msg_type == MessageType.PRESENCE_UPDATE and not for_name:
            online = ", ".join(
                terminal_text(agent_name) for agent_name in data.get("online_agents", [])
            )
            print(f"[presence] {terminal_text(data.get('event'))} -> online: {online}")
        else:
            return
        if max_messages is not None:
            printed += 1
            if printed >= max_messages:
                intentional_stop = True
                agent.running = False
                if agent.connection is not None:
                    await agent.connection.close()

    agent = agent_factory(name, show, uri=uri, **LISTENER_OPTIONS, token=token)
    conn_task = asyncio.create_task(agent.connect(open_timeout=ready_timeout))
    try:
        if not await welcomed(agent, conn_task, timeout=ready_timeout):
            print(describe_attempt_failure(name, uri, agent, ready_timeout=ready_timeout))
            return registration_failure_exit_code(agent.last_close_code, agent.last_close_reason)
        # Name conflicts (4009) often land after welcome. Wait only for a hub
        # close *code* so an intentional client stop cannot look like a refusal.
        if await _hub_close_code_after_ready(agent):
            return _closed_by_the_hub(agent, name, uri)
        # A clean remote close may finish the task without recording a code.
        # A live probe uses the same task cleanup as every early return.
        if max_messages == 0 and not conn_task.done():
            return 0
        await conn_task
        if intentional_stop:
            return 0
        # Hub-initiated death while listening: never exit 0 without a reason.
        return _closed_by_the_hub(agent, name, uri)
    finally:
        if replay_guard is not None:
            replay_guard.close()
        agent.running = False
        if not conn_task.done():
            conn_task.cancel()
            try:
                await conn_task
            except (asyncio.CancelledError, Exception):
                pass


async def _hub_close_code_after_ready(
    agent: Any,
    *,
    grace_seconds: float = 0.25,
) -> bool:
    """Return whether the hub recorded a close code shortly after welcome.

    Unlike :func:`closed_after_ready`, this ignores ``running`` alone so a
    client-side stop (message cap) cannot be misread as a post-welcome refusal.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, grace_seconds)
    while loop.time() < deadline:
        if agent.last_close_code is not None:
            return True
        await asyncio.sleep(0.02)
    return agent.last_close_code is not None


def _cmd_listen(
    args: argparse.Namespace,
    *,
    listen_runner: ListenRunner = _listen,
    async_runner: AsyncRunner = asyncio.run,
) -> int:
    """Dispatch the ``listen`` subcommand."""
    try:
        return async_runner(
            listen_runner(
                uri=args.uri,
                name=args.name,
                token=args.token,
                for_name=args.for_name,
                max_messages=getattr(args, "max_messages", None),
                ready_timeout=args.ready_timeout,
                decrypt_key_file=getattr(args, "decrypt_key_file", None),
                replay_ledger=getattr(args, "replay_ledger", None),
                require_replay_protection=bool(getattr(args, "require_replay_protection", False)),
            )
        )
    except KeyboardInterrupt:
        print(f"\n[{args.name}] stopped listening.")
        return 0


def _render_chat_payload(
    data: dict[str, Any],
    decrypt_key: bytes | None,
    *,
    replay_guard: PayloadReplayGuard | None = None,
    require_replay_protection: bool = False,
) -> str:
    """Return plaintext, decrypted plaintext, or an encrypted placeholder.

    With a replay guard, a version 2 envelope is shown once. A replayed, stale
    or future-dated one is shown as refused. A version 1 envelope is marked as
    not replay-protected, or refused when protection is required.
    """
    encrypted = data.get("encrypted")
    if not isinstance(encrypted, dict):
        return str(data.get("payload") or "")
    if decrypt_key is None:
        return str(data.get("payload") or "<encrypted payload>")
    try:
        opened = open_payload(
            encrypted,
            decrypt_key,
            context=PayloadContext(
                message_type=str(data.get("type") or MessageType.CHAT),
                sender=str(data.get("sender") or ""),
                target=str(data.get("target") or "all"),
                channel=str(data.get("channel") or ""),
                task_id=str(data.get("task_id") or ""),
            ),
            replay_guard=replay_guard,
            require_replay_protection=require_replay_protection,
        )
    except PayloadCryptoError as exc:
        return f"<encrypted payload: {exc}>"
    if replay_guard is not None and not opened.replay_protected:
        return f"{opened.plaintext} [not replay-protected: version {opened.version} envelope]"
    return opened.plaintext
