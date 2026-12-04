# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — durable hub guardrail recording
"""Keep validated content-free guardrail verdicts on an authorised hub."""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING, Any
from weakref import WeakKeyDictionary

from synapse_channel.core.acl import EVIDENCE, OPERATION_EVIDENCE, Target, scope_grant
from synapse_channel.core.atomic_operations import OperationDraft
from synapse_channel.core.durable_ingress import DurableIngressQuota, chat_frame_bytes
from synapse_channel.core.guardrail_record import (
    GuardrailRecordError,
    parse_guardrail_task,
    parse_guardrail_verdict,
)
from synapse_channel.core.journal import EventKind
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.verb_registry import VerbSpec

if TYPE_CHECKING:
    from typing import Protocol

    from synapse_channel.core.acl import AclPolicy
    from synapse_channel.core.handler_context import HandlerContext

    class GuardrailContext(HandlerContext, Protocol):
        """Read the hub ACL in addition to the shared journal and transport."""

        @property
        def acl_policy(self) -> AclPolicy | None:
            """Return the policy granting an identity permission to record."""
            ...


_QUOTAS: WeakKeyDictionary[GuardrailContext, DurableIngressQuota] = WeakKeyDictionary()


def _guardrail_access(data: dict[str, Any]) -> list[tuple[str, Target]]:
    task = data.get("task_id")
    if isinstance(task, str):
        return [(OPERATION_EVIDENCE, Target("claim", task))]
    return [(EVIDENCE, Target("evidence", "guardrail"))]


def _rate_limited(hub: GuardrailContext, websocket: Any, sender: str, data: dict[str, Any]) -> bool:
    quota = _QUOTAS.get(hub)
    if quota is None:
        quota = DurableIngressQuota(max_events=120, max_bytes=8_388_608, window_seconds=60)
        _QUOTAS[hub] = quota
    principal = hub.clients.quota_principal(websocket, fallback_agent=sender)
    return bool(quota.allow(principal, nbytes=chat_frame_bytes(data)))


def _receipt(
    hub: GuardrailContext, sender: str, request_id: object, *, reason: str | None = None
) -> dict[str, Any]:
    return hub.system(
        "Guardrail record result",
        msg_type=MessageType.GUARDRAIL_RECEIPT,
        target=sender,
        request_id=request_id,
        guardrail={"recorded": reason is None, "reason": reason},
        audit_seq=0,
    )


def _parse_record(
    hub: GuardrailContext, sender: str, data: dict[str, Any]
) -> tuple[dict[str, Any] | None, str | None]:
    if hub.journal is None:
        return None, "durable_hub_required"
    request_id, key = data.get("request_id"), data.get("idem_key")
    if not isinstance(request_id, str) or not request_id or not isinstance(key, str) or not key:
        return None, "request_identity_required"
    try:
        task = parse_guardrail_task(data.get("task_id"))
        verdict = parse_guardrail_verdict(data.get("verdict"))
    except GuardrailRecordError:
        return None, "invalid_verdict"
    ((permission, target),) = _guardrail_access(data)
    if not scope_grant(hub.acl_policy, sender, target.value, permission, target_kind=target.kind):
        return None, "not_authorised"
    return {"task_id": task, "sender": sender, "verdict": verdict}, None


async def handle_guardrail_record(
    hub: GuardrailContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Journal an authorised guardrail result and privately confirm its sequence."""
    request_id = data.get("request_id")
    record, reason = _parse_record(hub, sender, data)
    if record is None:
        await hub.send_json(websocket, _receipt(hub, sender, request_id, reason=reason))
        return
    if _rate_limited(hub, websocket, sender, data):
        await hub.send_json(websocket, _receipt(hub, sender, request_id, reason="rate_limited"))
        return

    def prepare(payload: dict[str, Any]) -> OperationDraft:
        return OperationDraft(
            response=_receipt(hub, sender, request_id),
            events=((EventKind.GUARDRAIL_VERDICT, payload),),
            intent={"family": "guardrail", "response_type": MessageType.GUARDRAIL_RECEIPT},
            response_event_seq_field="audit_seq",
        )

    try:
        execution = await hub.run_atomic_operation(data, lambda _state: record, prepare)
    except (sqlite3.Error, OSError, TypeError, ValueError):
        execution = None
    if execution is None or execution.response is None:
        await hub.send_json(
            websocket, _receipt(hub, sender, request_id, reason="journal_unavailable")
        )
        return
    await hub.send_json(websocket, execution.response)
    await hub.settle_atomic_operation(data)


VERB_SPECS = (
    VerbSpec(
        request_types=(MessageType.GUARDRAIL_RECORD,),
        handler=handle_guardrail_record,
        reply_types=(MessageType.GUARDRAIL_RECEIPT,),
        mutates=True,
        replay_protected=True,
        mutation_guarded=True,
        accesses=_guardrail_access,
        event_kinds=(EventKind.GUARDRAIL_VERDICT,),
        minimum_wire_version=7,
        commands=("guardrail",),
    ),
)
