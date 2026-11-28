# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — authenticated hub journaling for release-receipt digests
"""Admit and commit digest-only release-receipt bindings into the hub journal."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from synapse_channel.core.acl import EVIDENCE
from synapse_channel.core.atomic_operations import OperationDraft
from synapse_channel.core.durable_ingress import chat_frame_bytes
from synapse_channel.core.journal import EventKind
from synapse_channel.core.merkle import proof_to_json, root_to_json
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.receipt_log_binding import (
    ReceiptLogBindingError,
    build_log_binding_envelope,
    build_proof_from_log,
    build_root_from_log,
    parse_release_receipt_record_request,
)
from synapse_channel.core.verb_access import fixed_access
from synapse_channel.core.verb_registry import VerbSpec

if TYPE_CHECKING:
    from typing import Protocol

    from synapse_channel.core.auth import TokenAuthenticator
    from synapse_channel.core.durable_ingress import DurableIngressQuota
    from synapse_channel.core.handler_context import HandlerContext
    from synapse_channel.core.persistence import EventStore

    class ReleaseReceiptBindingContext(HandlerContext, Protocol):
        """Capabilities consumed by release-receipt binding handlers."""

        @property
        def authenticator(self) -> TokenAuthenticator | None:
            """Return the hub authenticator, if configured."""
            ...

        @property
        def guard_evidence_quota(self) -> DurableIngressQuota:
            """Return the bounded evidence ingress quota shared by evidence verbs."""
            ...


async def _send_error(
    hub: ReleaseReceiptBindingContext,
    websocket: Any,
    sender: str,
    message: str,
    *,
    error_code: str,
    extra: Mapping[str, Any] | None = None,
) -> None:
    fields: dict[str, Any] = {"error_code": error_code}
    if extra:
        fields.update(extra)
    await hub.send_json(
        websocket,
        hub.system(message, msg_type=MessageType.ERROR, target=sender, **fields),
    )


def _commitment_fields(
    journal: EventStore,
    *,
    seq: int,
    receipt_digest: str,
) -> dict[str, Any]:
    merkle = build_root_from_log(journal, through_seq=seq)
    proof = build_proof_from_log(journal, seq, through_seq=seq)
    if proof is None:
        raise ReceiptLogBindingError(f"could not build inclusion proof for seq {seq}")
    return {
        "binding_seq": seq,
        "receipt_digest": receipt_digest,
        "merkle": root_to_json(merkle),
        "inclusion_proof": proof_to_json(proof),
        "log_binding": build_log_binding_envelope(
            seq=seq, receipt_digest=receipt_digest, inclusion_proof=proof
        ),
    }


def _check_admission_gates(
    hub: ReleaseReceiptBindingContext,
    sender: str,
    data: dict[str, Any],
    websocket: Any,
) -> tuple[EventStore, dict[str, object]] | tuple[str, str, dict[str, Any] | None]:
    journal = hub.journal
    if journal is None:
        return (
            "release receipt binding requires a durable hub journal",
            "release_receipt_unavailable",
            None,
        )
    principal = hub.clients.quota_principal(websocket, fallback_agent=sender)
    if hub.authenticator is not None and not principal.startswith("auth-token:"):
        return (
            "release receipt binding requires authenticated credential provenance",
            "release_receipt_unauthenticated",
            None,
        )
    try:
        payload = parse_release_receipt_record_request(data, sender=sender)
    except ReceiptLogBindingError as exc:
        return (str(exc), exc.code, None)
    quota_reason = hub.guard_evidence_quota.allow(
        f"release-receipt:{principal}", nbytes=chat_frame_bytes(data)
    )
    if quota_reason:
        return (
            "release receipt binding ingress limit exceeded",
            "release_receipt_rate_limited",
            {"limit_reason": quota_reason},
        )
    payload["recorder"] = sender
    payload["recorder_sha256"] = hashlib.sha256(sender.encode("utf-8")).hexdigest()
    payload["credential_principal_sha256"] = hashlib.sha256(principal.encode("utf-8")).hexdigest()
    return journal, payload


async def handle_release_receipt_record(
    hub: ReleaseReceiptBindingContext,
    sender: str,
    data: dict[str, Any],
    websocket: Any,
) -> None:
    """Journal a validated release-receipt digest and return its Merkle inclusion proof."""
    admitted = _check_admission_gates(hub, sender, data, websocket)
    if len(admitted) == 3:
        message, code, extra = admitted
        await _send_error(hub, websocket, sender, message, error_code=code, extra=extra)
        return
    journal, payload = admitted
    receipt_digest = str(payload["receipt_digest"])

    def mutate(_state: Any) -> dict[str, object]:
        return payload

    def finalize(response: dict[str, Any], sequences: tuple[int, ...]) -> Mapping[str, Any]:
        fields = _commitment_fields(journal, seq=sequences[0], receipt_digest=receipt_digest)
        return {**response, **fields}

    def prepare(result: dict[str, object]) -> OperationDraft:
        recorded = hub.system(
            "Release receipt digest bound into coordination log.",
            msg_type=MessageType.RELEASE_RECEIPT_RECORDED,
            target=sender,
            binding_seq=0,
            receipt_digest=receipt_digest,
        )
        return OperationDraft(
            response=recorded,
            events=((EventKind.RELEASE_RECEIPT_BINDING, result),),
            intent={
                "family": "release_receipt_binding",
                "response_type": MessageType.RELEASE_RECEIPT_RECORDED,
            },
            finalize_response=finalize,
        )

    execution = await hub.run_atomic_operation(data, mutate, prepare)
    if execution is not None and execution.response is not None:
        await hub.send_json(websocket, execution.response)
        if execution.outcome == "inserted":
            await hub.settle_atomic_operation(data)


VERB_SPECS = (
    VerbSpec(
        request_types=(MessageType.RELEASE_RECEIPT_RECORD,),
        handler=handle_release_receipt_record,
        reply_types=(MessageType.RELEASE_RECEIPT_RECORDED,),
        mutates=True,
        replay_protected=True,
        mutation_guarded=True,
        accesses=fixed_access(EVIDENCE, "evidence", "release-receipt"),
        event_kinds=(EventKind.RELEASE_RECEIPT_BINDING,),
        minimum_wire_version=1,
        commands=(),
    ),
)
