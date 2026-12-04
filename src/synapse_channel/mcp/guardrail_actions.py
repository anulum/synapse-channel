# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — MCP guardrail verdict recording
"""Record a local verdict on the MCP bridge's existing hub connection."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import uuid4

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.protocol import MessageType
from synapse_channel.guardrail_record_client import send_guardrail_record
from synapse_channel.mcp.reply_exchange import Matcher, Sender


async def record_guardrail(
    agent: SynapseAgent,
    await_reply: Callable[[Matcher, Sender], Awaitable[dict[str, Any] | None]],
    record: dict[str, Any],
    task_id: str | None,
) -> bool:
    """Confirm that a correlated hub receipt acknowledges a recorded verdict."""
    request_id = uuid4().hex

    async def send() -> None:
        await send_guardrail_record(agent, request_id, task_id, record)

    reply = await await_reply(
        lambda frame: (
            frame.get("request_id") == request_id
            and frame.get("type") == MessageType.GUARDRAIL_RECEIPT
        ),
        send,
    )
    result = reply.get("guardrail") if reply is not None else None
    return isinstance(result, dict) and result.get("recorded") is True
