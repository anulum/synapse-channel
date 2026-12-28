# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the hub's verbs that settle an attempt
"""Admit an attempt, retain or withdraw its custody, and read its settlement.

Three requests may each add one row to the journal, and the fourth one reads.
The hub decides from the journal alone, under the lock that orders every durable
change. A row is committed together with the answer that reports it.

**What is stored.** An answer that added a row is stored under the ``idem_key``
of its request: the same request again receives the same answer. A refusal adds
no row and is not stored. The same request is decided afresh when it comes again,
because the reason for the refusal can have gone.

**Who may ask.** A credential of the caller has to prove its name: a token that
names the seat, or a registration signed by an enrolled key. Under a token that
admits any name an executor could settle its own attempt as somebody else, so the
hub refuses all three to its holder. The caller must be no actor of the operation
and must hold ``operation-admit`` or ``operation-custody`` on the task. This handler checks the
grant itself, also on a hub that does not enforce its access file. A hub that
does (``--require-acl``) refuses a request without the grant before it comes here.

**What the hub does not do.** An admission names an evidence bundle and a
statement by their digests. The hub opens neither. It keeps the digests under the
name of the caller, and whoever relies on the admission checks both documents.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from synapse_channel.core.acl import (
    OPERATION_ADMIT,
    OPERATION_CUSTODY,
    OPERATION_EVIDENCE,
    OPERATION_SEAL,
    Target,
    task_grant,
)
from synapse_channel.core.atomic_operations import OperationDraft
from synapse_channel.core.coordination_settlement import (
    HUB_RULE_GENERATION,
    CoordinationSettlementLedger,
    CustodyRecord,
    SettlementError,
    SettlementRow,
    SettlementStatus,
)
from synapse_channel.core.journal import EventKind
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.settlement_requests import (
    AdmissionRequest,
    CustodyRequest,
    SettlementQuery,
    SettlementRequestError,
    WithdrawalRequest,
    decode_admission_request,
    decode_custody_request,
    decode_settlement_query,
    decode_withdrawal_request,
)
from synapse_channel.core.verb_registry import Handler, VerbSpec

if TYPE_CHECKING:
    from synapse_channel.core.acl import AclPolicy
    from synapse_channel.core.acl import Target as AclTarget
    from synapse_channel.core.handlers.operation_contexts import (
        OperationSettlementContext as OperationSettlementContext,
    )


ANSWER_RECORDED = "recorded"
ANSWER_ALREADY_RECORDED = "already_recorded"
ANSWER_STATUS = "status"
"""The three answers that refuse nothing; every other answer names its reason."""

REFUSED_INVALID = "invalid_request"
REFUSED_NO_JOURNAL = "no_journal"
REFUSED_UNAUTHENTICATED = "unauthenticated"

_WritingRequest = AdmissionRequest | CustodyRequest | WithdrawalRequest


@dataclass(frozen=True)
class _Answer:
    """One decided answer, with the row it adds when it adds one."""

    answer: str
    detail: str
    seq: int = 0
    row: SettlementRow | None = None
    fields: Mapping[str, object] = field(default_factory=dict)


def _decide(
    ledger: CoordinationSettlementLedger,
    request: _WritingRequest,
    sender: str,
    acl_policy: AclPolicy | None,
) -> SettlementRow | CustodyRecord:
    if isinstance(request, AdmissionRequest):
        return ledger.admission_row(request, sender=sender, acl_policy=acl_policy)
    if isinstance(request, CustodyRequest):
        return ledger.custody_row(request, sender=sender, acl_policy=acl_policy)
    return ledger.withdrawal_row(request, sender=sender, acl_policy=acl_policy)


def _decided(
    ledger: CoordinationSettlementLedger,
    request: _WritingRequest,
    sender: str,
    acl_policy: AclPolicy | None,
) -> _Answer:
    """Read what was committed since the last decision, then decide one request."""
    ledger.catch_up()
    try:
        decided = _decide(ledger, request, sender, acl_policy)
    except SettlementError as refused:
        return _Answer(refused.reason, str(refused))
    if isinstance(decided, CustodyRecord):
        detail = f"custody of the attempt is {decided.disposition} already"
        return _Answer(
            ANSWER_ALREADY_RECORDED,
            detail,
            seq=decided.seq,
            fields={"admission_sha256": decided.admission_sha256},
        )
    named = str(decided.payload["verdict" if "verdict" in decided.payload else "disposition"])
    return _Answer(
        ANSWER_RECORDED,
        f"the attempt is {named}",
        row=decided,
        fields={"admission_sha256": decided.payload["admission_sha256"]},
    )


def _frame(
    hub: OperationSettlementContext, kind: str, sender: str, data: Mapping[str, Any], reply: _Answer
) -> dict[str, Any]:
    """Return the answer as the hub sends it; malformed identifiers are not echoed."""
    known = reply.answer != REFUSED_INVALID
    return hub.system(
        reply.detail,
        msg_type=MessageType.OPERATION_SETTLEMENT_RESULT,
        target=sender,
        request=kind,
        answer=reply.answer,
        operation_id=str(data.get("operation_id") or "") if known else "",
        attempt_id=str(data.get("attempt_id") or "") if known else "",
        seq=reply.seq,
        request_key=str(data.get("idem_key") or ""),
        **reply.fields,
    )


def _readied(
    hub: OperationSettlementContext,
    decode: Callable[[Mapping[str, Any]], _WritingRequest],
    data: Mapping[str, Any],
    websocket: Any,
) -> tuple[CoordinationSettlementLedger, _WritingRequest] | _Answer:
    """Return what a writing request is decided from, or why it is not decided at all."""
    try:
        request = decode(data)
    except SettlementRequestError as malformed:
        return _Answer(REFUSED_INVALID, str(malformed))
    ledger = hub.operation_records.settlement
    if ledger is None:
        return _Answer(REFUSED_NO_JOURNAL, "this hub keeps no journal")
    if not hub.name_is_proven(websocket):
        return _Answer(REFUSED_UNAUTHENTICATED, "no credential of the caller proves its name")
    return ledger, request


async def _write(
    hub: OperationSettlementContext,
    kind: str,
    decode: Callable[[Mapping[str, Any]], _WritingRequest],
    sender: str,
    data: dict[str, Any],
    websocket: Any,
) -> None:
    """Answer one request that may add a row, and add it."""
    readied = _readied(hub, decode, data, websocket)
    if isinstance(readied, _Answer):
        refusal = _frame(hub, kind, sender, data, readied)
        await hub.send_json(websocket, {**refusal, "live": {"replayed": False}})
        return
    ledger, request = readied

    def mutate(_subject: tuple[()]) -> _Answer:
        return _decided(ledger, request, sender, hub.acl_policy)

    def finalize(response: dict[str, Any], sequences: tuple[int, ...]) -> Mapping[str, Any]:
        return {**response, "seq": sequences[0]}

    def prepare(reply: _Answer) -> OperationDraft | None:
        if reply.row is None:
            return None
        return OperationDraft(
            response=_frame(hub, kind, sender, data, reply),
            events=((reply.row.kind, reply.row.payload),),
            intent={"family": "operation_settlement"},
            finalize_response=finalize,
        )

    def publish(_subject: tuple[()]) -> None:
        """Publish nothing: the ledger reads the committed row from the journal."""

    execution = await hub.run_atomic_operation(
        data, mutate, prepare, subject=_NOTHING, publish_candidate=publish
    )
    assert execution is not None, "the request has a key and the hub a journal"
    if execution.outcome == "conflict":
        await hub.send_json(websocket, execution.response or {})
        return
    response = execution.response or _frame(hub, kind, sender, data, execution.mutation)
    live = {"replayed": execution.outcome == "replayed"}
    await hub.send_json(websocket, {**response, "live": live})
    if execution.outcome != "uncommitted":
        await hub.settle_atomic_operation(data)


_NOTHING: tuple[()] = ()
"""The subject of a decision that changes no state in memory."""


async def handle_operation_admission(
    hub: OperationSettlementContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Answer one request to admit an attempt or to correct its admission."""
    await _write(hub, "operation_admission", decode_admission_request, sender, data, websocket)


async def handle_operation_custody(
    hub: OperationSettlementContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Answer one request to record that the result of an attempt is retained."""
    await _write(hub, "operation_custody", decode_custody_request, sender, data, websocket)


async def handle_operation_custody_withdrawal(
    hub: OperationSettlementContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Answer one request to withdraw the custody of an attempt."""
    await _write(
        hub, "operation_custody_withdrawal", decode_withdrawal_request, sender, data, websocket
    )


_READERS = (OPERATION_EVIDENCE, OPERATION_SEAL)
"""The grants that let a caller read: the same ones as for ``operation_state``."""


def _status_fields(status: SettlementStatus, state: str) -> dict[str, object]:
    return {
        "attempt_state": state,
        "eligible": status.eligible,
        "reason": status.reason,
        "intent_sha256": status.intent_sha256,
        "observation_seq": status.latest_observation_seq,
        "observation_disposition": status.latest_disposition,
        "admission_index": status.admission_count,
        "admission_sha256": status.admission_sha256,
        "custody_disposition": status.custody_disposition,
        "parent_generation": HUB_RULE_GENERATION,
    }


def _status(hub: OperationSettlementContext, sender: str, query: SettlementQuery) -> _Answer:
    """Return the settlement of an attempt to a caller who may read it."""
    ledger = hub.operation_records.settlement
    if ledger is None:
        return _Answer(REFUSED_NO_JOURNAL, "this hub keeps no journal")
    task = hub.operation_records.task_of(query.operation_id) or ""
    if not any(task_grant(hub.acl_policy, sender, task, permission) for permission in _READERS):
        return _Answer("not_authorised", f"{sender} may not read the settlement of this operation")
    ledger.catch_up()
    try:
        status = ledger.settlement_status(query.operation_id, query.attempt_id)
    except SettlementError as unknown:
        return _Answer(unknown.reason, str(unknown))
    state = ledger.attempt_state(query.operation_id, query.attempt_id)
    word = "is" if status.eligible else "is not"
    detail = f"the attempt {word} eligible for settlement: {status.reason}"
    return _Answer(ANSWER_STATUS, detail, fields=_status_fields(status, state))


async def handle_operation_settlement(
    hub: OperationSettlementContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Answer one request to read the settlement of an attempt; journal nothing."""
    try:
        reply = _status(hub, sender, decode_settlement_query(data))
    except SettlementRequestError as malformed:
        reply = _Answer(REFUSED_INVALID, str(malformed))
    answer = _frame(hub, "operation_settlement", sender, data, reply)
    await hub.send_json(websocket, {**answer, "live": {"replayed": False}})


def _task_access(permission: str) -> Callable[[dict[str, Any]], list[tuple[str, AclTarget]]]:
    """Name ``permission`` on the task, which an enforcing hub's access gate checks."""
    return lambda data: [(permission, Target("claim", str(data.get("task_id") or "")))]


def _writing_verb(
    request: str,
    handler: Handler,
    permission: str,
    kind: str,
) -> VerbSpec:
    return VerbSpec(
        request_types=(request,),
        handler=handler,
        reply_types=(MessageType.OPERATION_SETTLEMENT_RESULT,),
        mutates=True,
        replay_protected=False,
        mutation_guarded=True,
        accesses=_task_access(permission),
        event_kinds=(kind,),
        minimum_wire_version=7,
        commands=("operation",),
    )


VERB_SPECS = (
    _writing_verb(
        MessageType.OPERATION_ADMISSION,
        handle_operation_admission,
        OPERATION_ADMIT,
        EventKind.OPERATION_ADMISSION,
    ),
    _writing_verb(
        MessageType.OPERATION_CUSTODY,
        handle_operation_custody,
        OPERATION_CUSTODY,
        EventKind.OPERATION_CUSTODY,
    ),
    _writing_verb(
        MessageType.OPERATION_CUSTODY_WITHDRAWAL,
        handle_operation_custody_withdrawal,
        OPERATION_CUSTODY,
        EventKind.OPERATION_CUSTODY,
    ),
    VerbSpec(
        request_types=(MessageType.OPERATION_SETTLEMENT,),
        handler=handle_operation_settlement,
        reply_types=(MessageType.OPERATION_SETTLEMENT_RESULT,),
        mutates=False,
        replay_protected=False,
        mutation_guarded=False,
        accesses=None,
        event_kinds=(),
        minimum_wire_version=7,
        commands=("operation",),
    ),
)
"""The admission, the custody, its withdrawal and the read of one settlement."""
