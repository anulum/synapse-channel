# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — exact directed allowance alert delivery
"""Route private advisory notices using the existing directed receipt protocol."""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from websockets.exceptions import ConnectionClosed
from websockets.protocol import State

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.connect_failures import closed_after_ready, welcomed
from synapse_channel.core.allowance_alert_receipts import (
    AlertReceipt,
    begin_alert_attempt,
    finish_alert_attempt,
    previous_alert_receipt,
)
from synapse_channel.core.allowance_alerts import (
    AllowanceAlertConfig,
    AllowanceAlertError,
    AllowanceNotice,
)
from synapse_channel.core.outbound_send import DEFAULT_RECEIPT_TIMEOUT
from synapse_channel.core.protocol import SENDER_HUB, MessageType

_RECEIPT_TIMEOUT = DEFAULT_RECEIPT_TIMEOUT


@dataclass(frozen=True)
class DirectedAllowanceAlert:
    """An exact recipient and the stable identity of its notice."""

    recipient: str
    notice: AllowanceNotice

    @property
    def message_id(self) -> str:
        """Return the identifier used to match and store delivery receipts."""
        return self.notice.message_id(self.recipient)

    def document(self, receipt: AlertReceipt | None = None) -> dict[str, object]:
        """Render the notice and its transport state for the operator."""
        return {
            "recipient": self.recipient,
            "client_msg_id": self.message_id,
            "status": receipt.status if receipt else "planned",
            "message_seq": receipt.message_seq if receipt else None,
            "notice": self.notice.document(),
        }


def _receipt(frame: dict[str, Any]) -> AlertReceipt:
    """Report positive delivery or distinguish a durable backlog from uncertainty."""
    raw = frame.get("message_seq")
    sequence = raw if type(raw) is int and raw > 0 else None
    if frame["delivered"]:
        return AlertReceipt("delivered", sequence)
    if sequence is not None and frame.get("dead_lettered") is True:
        return AlertReceipt("queued", sequence)
    return AlertReceipt("unconfirmed", sequence)


async def _send(
    agent: SynapseAgent,
    alert: DirectedAllowanceAlert,
    response: asyncio.Future[AlertReceipt],
) -> AlertReceipt:
    """Bound both the write and the receipt wait for one exact target."""
    try:
        async with asyncio.timeout(_RECEIPT_TIMEOUT):
            await agent.send_message(
                MessageType.CHAT,
                target=alert.recipient,
                payload=json.dumps(alert.notice.document(), sort_keys=True),
                priority=True,
                receipt_requested=True,
                client_msg_id=alert.message_id,
            )
            return await response
    except (TimeoutError, ConnectionClosed, OSError):
        return AlertReceipt("unconfirmed")


def _pending_alerts(
    connection: sqlite3.Connection,
    alerts: Sequence[DirectedAllowanceAlert],
) -> tuple[list[DirectedAllowanceAlert], dict[str, AlertReceipt]]:
    """Separate previous delivery outcomes from alerts still eligible to send."""
    outcomes: dict[str, AlertReceipt] = {}
    pending = []
    for alert in alerts:
        prior = previous_alert_receipt(connection, alert.message_id)
        if prior is None:
            pending.append(alert)
        else:
            outcomes[alert.message_id] = prior
    return pending, outcomes


async def deliver_allowance_alerts(
    connection: sqlite3.Connection,
    alerts: Sequence[DirectedAllowanceAlert],
    config: AllowanceAlertConfig,
    *,
    uri: str,
    token: str | None = None,
) -> dict[str, AlertReceipt]:
    """Dispatch each alert at most once locally, without retrying an uncertain write."""
    pending, outcomes = _pending_alerts(connection, alerts)
    if not pending:
        return outcomes

    awaiting: dict[str, tuple[str, asyncio.Future[AlertReceipt]]] = {}
    private_directed = False

    async def collect(frame: dict[str, Any]) -> None:
        nonlocal private_directed
        if frame.get("type") == MessageType.WELCOME and frame.get("sender") == SENDER_HUB:
            private_directed = frame.get("private_directed_messages") is True
        ident = frame.get("client_msg_id")
        if not isinstance(ident, str) or ident not in awaiting:
            return
        recipient, future = awaiting[ident]
        if (
            frame.get("type") == MessageType.DELIVERY_RECEIPT
            and frame.get("sender") == SENDER_HUB
            and frame.get("target") == config.sender
            and frame.get("message_target") == recipient
            and isinstance(frame.get("delivered"), bool)
            and not future.done()
        ):
            future.set_result(_receipt(frame))

    agent = SynapseAgent(config.sender, collect, uri=uri, token=token, verbose=False)
    connection_task = asyncio.create_task(agent.connect())
    try:
        if not await welcomed(agent, connection_task, timeout=5) or await closed_after_ready(
            agent, timeout=5
        ):
            raise AllowanceAlertError("allowance alert sender could not register with the hub")
        if not private_directed:
            raise AllowanceAlertError("hub has not advertised private directed chat")
        return await _dispatch_pending(agent, connection, pending, awaiting, outcomes)
    finally:
        agent.running = False
        connection_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await connection_task


async def _dispatch_pending(
    agent: SynapseAgent,
    connection: sqlite3.Connection,
    pending: Sequence[DirectedAllowanceAlert],
    awaiting: dict[str, tuple[str, asyncio.Future[AlertReceipt]]],
    outcomes: dict[str, AlertReceipt],
) -> dict[str, AlertReceipt]:
    for alert in pending:
        socket = agent.connection
        if socket is None or socket.state is not State.OPEN:
            break
        ident = alert.message_id
        if not begin_alert_attempt(connection, ident):
            prior = previous_alert_receipt(connection, ident)
            if prior is None:
                raise AllowanceAlertError("conflicting allowance alert attempt")
            outcomes[ident] = prior
            continue
        future: asyncio.Future[AlertReceipt] = asyncio.get_running_loop().create_future()
        awaiting[ident] = (alert.recipient, future)
        result = await _send(agent, alert, future)
        awaiting.pop(ident)
        finish_alert_attempt(connection, ident, result)
        outcomes[ident] = result
        if result.status == "unconfirmed":
            break
    return outcomes
