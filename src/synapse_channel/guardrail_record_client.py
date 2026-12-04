# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — client guardrail record submission
"""Send only the content-free projection of a local verdict to the hub."""

from __future__ import annotations

from typing import Any

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.guardrail_record import parse_guardrail_verdict
from synapse_channel.core.protocol import MessageType
from synapse_channel.guardrails import Verdict
from synapse_channel.hub_feed import _exchange


def verdict_record(verdict: Verdict) -> dict[str, Any]:
    """Exclude operator-controlled check labels and free-form diagnostics."""
    payload = verdict.to_payload()
    payload["checks"] = [
        {key: value for key, value in check.to_payload().items() if key not in {"id", "error"}}
        for check in verdict.checks
    ]
    return parse_guardrail_verdict(payload)


async def send_guardrail_record(
    agent: SynapseAgent, request_id: str, task_id: str | None, record: dict[str, Any]
) -> None:
    """Send one keyed request on an authorised client connection."""
    await agent.send_message(
        MessageType.GUARDRAIL_RECORD,
        target="System",
        payload="guardrail check",
        request_id=request_id,
        idem_key=request_id,
        task_id=task_id,
        verdict=record,
    )


async def record_guardrail(
    verdict: Verdict,
    *,
    uri: str,
    identity: str,
    token: str | None,
    task_id: str | None,
) -> bool:
    """Require the hub's correlated durable recording acknowledgement."""
    record = verdict_record(verdict)

    async def send(agent: SynapseAgent, request_id: str) -> None:
        await send_guardrail_record(agent, request_id, task_id, record)

    reply = await _exchange(
        uri=uri,
        identity=identity,
        token=token,
        timeout=5.0,
        reply_type=MessageType.GUARDRAIL_RECEIPT,
        reply_key="guardrail",
        send=send,
    )
    return reply.get("recorded") is True
