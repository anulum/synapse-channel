# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — messaging CLI send command
"""One-shot chat send command for the ``synapse`` CLI."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import math
import os
import sys
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

from websockets.exceptions import ConnectionClosed

from synapse_channel.cli_messaging_types import AgentFactory
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.connect_failures import (
    closed_after_ready,
    describe_attempt_failure,
    describe_connect_failure,
    welcomed,
)
from synapse_channel.core.dead_letters import is_directed_target
from synapse_channel.core.outbound_send import DEFAULT_RECEIPT_TIMEOUT
from synapse_channel.core.payload_crypto import (
    PAYLOAD_PLACEHOLDER,
    PayloadContext,
    PayloadCryptoError,
    PayloadEnvelope,
    encrypt_payload,
    load_payload_key,
    payload_key_fingerprint,
)
from synapse_channel.core.protocol import SENDER_HUB, MessageType
from synapse_channel.core.wake_marks import ACK_FIELD, NOTICE_FIELD
from synapse_channel.terminal_text import terminal_chat_line, terminal_text
from synapse_channel.undelivered_records import (
    UNDELIVERED_DIR_ENV,
    UNDELIVERED_REASONS,
    write_undelivered_record,
)
from synapse_channel.waiter_identity import waiter_owner
from synapse_channel.wake_observations import WAKE_OBSERVATIONS_DIR_ENV


def _one_shot_sender_name(name: str) -> str:
    """Return the sender identity used by one-shot ``send`` connections.

    Parameters
    ----------
    name : str
        Identity supplied through ``synapse send --name``.

    Returns
    -------
    str
        ``name`` unchanged unless it looks like the common waiter identity
        ``<agent>-rx``. In that case the one-shot command sends as ``<agent>`` so
        it does not collide with the persistent wake socket.
    """
    return waiter_owner(name)


def _unknown_write_result(agent: SynapseAgent, target: str, client_msg_id: str) -> int:
    """Abort a stalled write and report uncertainty without replaying it.

    Parameters
    ----------
    agent : SynapseAgent
        Client that attempted the write; its socket may already be closed.
    target : str
        Original recipient, named for journal reconciliation.
    client_msg_id : str
        Message identity, named for journal reconciliation.

    Returns
    -------
    int
        Unknown-outcome exit code, including when local buffers are discarded.
    """
    if agent.connection is not None:
        agent.connection.transport.abort()
    print(
        terminal_text(
            f"delivery unknown: send was not confirmed for {target}; "
            f"client_msg_id={client_msg_id}. Check the hub journal before retrying."
        )
    )
    return 3


def _receipt_line(receipt: dict[str, Any], target: str) -> str:
    """Return what a receipt says, and for a kept message that it needs no second copy.

    A hub with a journal keeps a message that reaches nobody now and names its event;
    the recipient reads it from its mailbox. A room has no mailbox of its own, so its
    line stays as the hub wrote it.
    """
    said = str(receipt.get("payload") or "delivery receipt received")
    event = receipt.get("message_seq")
    kept = isinstance(event, int) and not isinstance(event, bool)
    if not _receipt_status(receipt) or not kept or not is_directed_target(target):
        return said
    owner = "each name not reached" if receipt["delivered"] else "the recipient"
    return (
        f"{said}; the hub kept the message as event {event} for the mailbox of {owner}, "
        "do not send it again"
    )


def _receipt_status(receipt: dict[str, Any]) -> int:
    """Return the exit status for a receipt: 0 all reached, 1 nobody, 4 not everybody."""
    if not receipt["delivered"]:
        return 1
    return 4 if receipt.get("unreached_targets") else 0


def _report_receipt(receipt: dict[str, Any] | None, target: str, *, always: bool) -> int:
    """Print what a receipt says, unless all is well and nobody asked; return its status."""
    if receipt is None:
        return 0
    status = _receipt_status(receipt)
    if status or always:
        print(terminal_text(_receipt_line(receipt, target)))
    return status


RefusalHook = Callable[[dict[str, Any], str, str], None]
"""Called with a negative receipt, the sender name and the client message id."""


def _record_undelivered(
    folder: str | None,
    receipt: dict[str, Any],
    sender: str,
    client_msg_id: str,
    *,
    target: str,
    message: str,
    channel: str,
    encrypted: bool,
) -> None:
    """Write the file record of a directed message no recipient received, when configured."""
    reason = str(receipt.get("reason") or "")
    if not folder or channel or not is_directed_target(target) or reason not in UNDELIVERED_REASONS:
        return
    try:
        path = write_undelivered_record(
            Path(folder),
            sender=sender,
            target=target,
            message=message,
            client_msg_id=client_msg_id,
            reason=reason,
            at=datetime.now(UTC),
            encrypted=encrypted,
        )
    except OSError as exc:
        print(terminal_text(f"undelivered record not written: {exc}"))
        return
    print(terminal_text(f"undelivered: recorded for {target} in {path}"))


def undelivered_hook(
    folder: str | None, *, target: str, message: str, channel: str, encrypted: bool
) -> RefusalHook | None:
    """Return the refusal hook that records undelivered messages, or None when not configured.

    Parameters
    ----------
    folder : str | None
        The records folder (``--undelivered-dir`` or ``SYNAPSE_UNDELIVERED_DIR``).
    target : str
        Recipient of the send.
    message : str
        Text of the send.
    channel : str
        Channel of the send.
    encrypted : bool
        Whether the message is sent encrypted; its text is then withheld.

    Returns
    -------
    RefusalHook | None
        A hook for :func:`_send`, or ``None`` when no folder is configured.
    """
    if not folder:
        return None
    return partial(
        _record_undelivered,
        folder,
        target=target,
        message=message,
        channel=channel,
        encrypted=encrypted,
    )


def _encrypted_envelope(
    message: str,
    *,
    key_file: str,
    key_id: str,
    recipients: list[str] | None,
    sender: str,
    target: str,
    channel: str,
) -> PayloadEnvelope:
    """Return the encrypted envelope of one chat message.

    Parameters
    ----------
    message : str
        Plain chat text to encrypt.
    key_file : str
        Payload key file used for encryption.
    key_id : str
        Key id recorded on the envelope; empty derives one from the key.
    recipients : list[str] | None
        Recipients able to decrypt; ``None`` means ``target``, or everyone for
        ``all``.
    sender : str
        Sender bound into the envelope.
    target : str
        Recipient bound into the envelope.
    channel : str
        Channel bound into the envelope.

    Returns
    -------
    PayloadEnvelope
        The encrypted envelope.

    Raises
    ------
    OSError, PayloadCryptoError, RuntimeError
        When the key cannot be loaded or used.
    """
    key = load_payload_key(key_file)
    return encrypt_payload(
        message,
        key,
        key_id=key_id or f"payload:{payload_key_fingerprint(key)}",
        recipients=recipients or ([] if target == "all" else [target]),
        context=PayloadContext(
            message_type=MessageType.CHAT, sender=sender, target=target, channel=channel
        ),
    )


def _chat_extras(
    client_msg_id: str,
    target: str,
    channel: str,
    priority: bool,
    require_recipient: bool,
    mark: str,
) -> tuple[dict[str, Any], bool]:
    """Return the chat frame's extra fields and whether a delivery receipt is requested."""
    extra: dict[str, Any] = {"client_msg_id": client_msg_id}
    if priority:
        extra["priority"] = True
    request_receipt = require_recipient or (not channel and is_directed_target(target))
    if request_receipt:
        extra["receipt_requested"] = True
    if channel:
        extra["channel"] = channel
    if mark:
        extra[mark] = True
    return extra, request_receipt


async def _send(
    *,
    uri: str,
    name: str,
    target: str,
    message: str,
    wait_seconds: float,
    channel: str = "",
    priority: bool = False,
    require_recipient: bool = False,
    receipt_timeout: float = DEFAULT_RECEIPT_TIMEOUT,
    encrypt_key_file: str | None = None,
    encrypt_key_id: str = "",
    encrypt_recipients: list[str] | None = None,
    agent_factory: AgentFactory = SynapseAgent,
    token: str | None = None,
    ready_timeout: float = 5.0,
    on_refusal: RefusalHook | None = None,
    mark: str = "",
) -> int:
    """Send one chat message and optionally print replies for a window.

    Parameters
    ----------
    uri : str
        Hub endpoint to connect to.
    name : str
        Sender name; a one-shot connection name is derived from it.
    target : str
        Recipient of the message.
    message : str
        Message body.
    wait_seconds : float
        Seconds to keep listening for replies after sending (``0`` to skip).
    channel : str, default=""
        Private channel to route through. Without ``require_recipient``, channel
        sends report submission rather than confirmed recipient delivery.
    priority : bool, default=False
        Mark the message as priority so it wakes even directed-only waiters.
    require_recipient : bool, default=False
        Request and print a positive hub receipt, including for broadcasts and
        channels. Directed sends already request receipts by default.
    receipt_timeout : float, default=DEFAULT_RECEIPT_TIMEOUT
        Finite positive deadline for the entire send and receipt exchange,
        at most 300 seconds. Missing confirmation returns ``3`` on every hub, and
        at once when the connection ends before it.
    encrypt_key_file : str | None, default=None
        Local 32-byte payload key file used to encrypt ``message`` before send.
    encrypt_key_id : str, default=""
        Visible key id carried in the encrypted payload envelope.
    encrypt_recipients : list[str] | None, default=None
        Intended recipient identities bound into encrypted payload AAD.
    agent_factory : AgentFactory, default=SynapseAgent
        Factory for the client agent; injectable for testing.
    token : str | None, default=None
        Shared-secret token for a secured hub.
    ready_timeout : float, default=5.0
        Seconds to wait for the hub connection readiness event.
    on_refusal : RefusalHook | None, default=None
        Called with a negative receipt; :func:`undelivered_hook` builds the one that
        writes a file record (see :mod:`synapse_channel.undelivered_records`). The
        exit status stays ``1``: a file record is not a delivery.
    mark : str, default=""
        Field that says what the sender needs from the receiver:
        :data:`~synapse_channel.core.wake_marks.ACK_FIELD` for a reply,
        :data:`~synapse_channel.core.wake_marks.NOTICE_FIELD` for nothing. Empty
        sends the message without a mark.

    Returns
    -------
    int
        ``0`` for a confirmed delivery, or submission when no receipt was
        requested; ``1`` for local/admission failure or explicit negative receipt;
        ``3`` when a send attempt has no confirmed outcome; ``4`` when a message to
        several names reached some of them. No message is retried.
    """
    if not math.isfinite(receipt_timeout) or not 0 < receipt_timeout <= 300:
        print("invalid receipt timeout: use a finite number greater than 0 and at most 300")
        return 1
    sender_name = _one_shot_sender_name(name)
    client_msg_id = f"cli-{uuid.uuid4().hex}"
    replies: list[dict[str, Any]] = []
    receipts: list[dict[str, Any]] = []

    async def collect(data: dict[str, Any]) -> None:
        if data.get("type") == MessageType.CHAT and data.get("sender") != sender_name:
            if channel:
                if data.get("channel") == channel:
                    replies.append(data)
            elif not is_directed_target(target) or data.get("target") == sender_name:
                replies.append(data)
        elif (
            data.get("type") == MessageType.DELIVERY_RECEIPT
            and data.get("sender") == SENDER_HUB
            and data.get("target") == sender_name
            and data.get("client_msg_id") == client_msg_id
            and data.get("message_target") in (target, waiter_owner(target))
            and isinstance(data.get("delivered"), bool)
        ):
            receipts.append(data)

    agent = agent_factory(sender_name, collect, uri=uri, verbose=False, token=token)
    conn_task = asyncio.create_task(agent.connect())
    try:
        if not await welcomed(agent, conn_task, timeout=ready_timeout):
            print(describe_attempt_failure(sender_name, uri, agent, ready_timeout=ready_timeout))
            return 1
        # The hub judges the sender only after the welcome: a name that conflicts
        # with a live identity (4009) or an identity proof it refuses (4013)
        # closes a ready connection. Wait for its verdict before sending,
        # otherwise the message is written into a dying socket and silently lost,
        # which reads as "messages between terminals don't arrive".
        if await closed_after_ready(agent, timeout=ready_timeout):
            print(
                describe_connect_failure(
                    sender_name,
                    uri,
                    close_code=agent.last_close_code,
                    close_reason=agent.last_close_reason,
                )
            )
            return 1
        extra, request_receipt = _chat_extras(
            client_msg_id, target, channel, priority, require_recipient, mark
        )
        outbound_payload = message
        if encrypt_key_file:
            try:
                extra["encrypted"] = _encrypted_envelope(
                    message,
                    key_file=encrypt_key_file,
                    key_id=encrypt_key_id,
                    recipients=encrypt_recipients,
                    sender=sender_name,
                    target=target,
                    channel=channel,
                )
            except (OSError, PayloadCryptoError, RuntimeError) as exc:
                print(f"encryption failed: {exc}")
                return 1
            outbound_payload = PAYLOAD_PLACEHOLDER
        deadline = asyncio.get_running_loop().time() + receipt_timeout
        receipt = None
        try:
            await asyncio.wait_for(
                agent.send_message(
                    MessageType.CHAT, target=target, payload=outbound_payload, **extra
                ),
                timeout=receipt_timeout,
            )
            if request_receipt:
                receipt = await _wait_for_delivery_receipt(
                    receipts, conn_task, timeout=deadline - asyncio.get_running_loop().time()
                )
        except (TimeoutError, ConnectionClosed, OSError):
            return _unknown_write_result(agent, target, client_msg_id)
        if request_receipt and receipt is None:
            print(
                terminal_text(
                    f"delivery unknown: no matching receipt from hub for {target}; "
                    f"client_msg_id={client_msg_id}. Check the hub journal before retrying."
                )
            )
            return 3
        status = _report_receipt(receipt, target, always=require_recipient)
        if receipt is not None and status == 1 and on_refusal is not None:
            on_refusal(receipt, sender_name, client_msg_id)
        if wait_seconds > 0 and status != 1:
            await asyncio.sleep(wait_seconds)
            for reply in replies:
                print(terminal_chat_line(reply.get("sender"), reply.get("payload")))
        return status
    finally:
        agent.running = False
        conn_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await conn_task


async def _wait_for_delivery_receipt(
    receipts: list[dict[str, Any]], connection: asyncio.Task[None], *, timeout: float
) -> dict[str, Any] | None:
    """Return the collected receipt, or ``None`` when time or the connection ended first."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(float(timeout), 0.0)
    while not receipts and not connection.done() and loop.time() <= deadline:
        await asyncio.sleep(0.01)
    return receipts[-1] if receipts else None


def ephemeral_send_name() -> str:
    """Return a unique one-shot sender name for a ``send`` without ``--name``.

    A ``send`` is a short-lived one-shot, so it needs no persistent identity. The
    process id is unique among the live send processes that could run at once, so
    the sender never collides with a listener (or another send) that the hub has
    already bound under the same name.
    """
    return f"send-{os.getpid()}"


_UNMARKED_HINT = (
    "synapse send: no mark; add --expect-ack when you need a reply, "
    "--notice when you expect nothing"
)
"""Asks for a mark where the operator counts wakes; the message is sent all the same."""


def _cmd_send(args: argparse.Namespace) -> int:
    """Dispatch the ``send`` subcommand."""
    expect_ack = bool(getattr(args, "expect_ack", False))
    notice = bool(getattr(args, "notice", False))
    channel = str(getattr(args, "channel", "") or "")
    directed = not channel and is_directed_target(args.target)
    if expect_ack and not directed:
        print("--expect-ack needs a directed target: a reply is owed by one seat, not a room")
        return 1
    if notice and (expect_ack or args.priority):
        print("--notice expects nothing of the receiver: leave out --expect-ack and --priority")
        return 1
    if directed and not (expect_ack or notice) and os.environ.get(WAKE_OBSERVATIONS_DIR_ENV):
        print(_UNMARKED_HINT, file=sys.stderr)
    return asyncio.run(
        _send(
            uri=args.uri,
            name=args.name or ephemeral_send_name(),
            target=args.target,
            message=args.message,
            wait_seconds=args.wait_seconds,
            channel=getattr(args, "channel", ""),
            priority=args.priority,
            require_recipient=getattr(args, "require_recipient", False),
            receipt_timeout=getattr(args, "receipt_timeout", DEFAULT_RECEIPT_TIMEOUT),
            encrypt_key_file=getattr(args, "encrypt_key_file", None),
            encrypt_key_id=getattr(args, "encrypt_key_id", ""),
            encrypt_recipients=getattr(args, "encrypt_recipients", None),
            token=args.token,
            ready_timeout=args.ready_timeout,
            on_refusal=undelivered_hook(
                getattr(args, "undelivered_dir", None) or os.environ.get(UNDELIVERED_DIR_ENV),
                target=args.target,
                message=args.message,
                channel=getattr(args, "channel", ""),
                encrypted=bool(getattr(args, "encrypt_key_file", None)),
            ),
            mark=ACK_FIELD if expect_ack else NOTICE_FIELD if notice else "",
        )
    )
