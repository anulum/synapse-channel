# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — serve operation records requested over the wire
"""Serve ``operation_record``: journal a declaration, an outcome, a verification or a seal.

The hub:

1. refuses a malformed request and a hub without a journal;
2. for ``declare``, refuses an authorisation intent that is malformed
   (``intent_invalid``) or whose deadline is not ahead of the hub's clock
   (``intent_expired``), requires the sender to own the live claim at the
   stated epoch (or its ownership epoch) and refuses an operation id already
   declared; an accepted intent is composed with the sender as its actor;
3. for ``outcome`` and ``verification``, requires the ``operation-evidence``
   permission for the task (enforced here even when ``--require-acl`` is off,
   so an open hub never accepts third-party evidence), a declared operation on
   the same task, a body naming the same operation, the verifier matching the
   declared effect, and capacity in its bucket: fewer than 32 general rows for
   outcomes and self- or non-reconciling verifications, or capacity in the
   per-operation reconciliation reserve for independent reconciling, closing or
   post-close contradicting verifications;
4. for ``seal`` and ``stop_readback``, requires the ``operation-seal``
   permission for the task (also enforced here on an open hub; no identity
   holds it by default) and capacity in its bucket: the per-attempt seal
   reserve for ``seal``, the per-listed-pair closing read-back reserve for
   newly journalled ``sealed``, ``applied`` and ``unsealable`` read-backs, and
   the 32-row general cap for ``unread`` read-backs; a kept seal ends an attempt
   without reconciling it, and so does an ``applied`` read-back that names no stop,
   which draws from the seal reserve;
5. journals one event and answers the sender privately with an
   ``operation_record_result`` naming the status, the reason, the sequence and,
   for a declaration that kept an intent, its ``intent_sha256``.

The check and the journal row run under the hub's mutation actor, the lock that
also orders claims, progress notes and requests to open an attempt, so a record
can never be journalled between an attempt's reading of its inputs and its
answer. Each accepted record is also given to the ledger of attempts: a
declaration names the declarer, an outcome may end its executor's attempt, and a
verification may reconcile an ended attempt or close the operation
(:mod:`synapse_channel.core.operation_attempt_ledger`).

Records never grant authority. They are observations a reader can weigh. An
intent grants nothing either: an approval may name its digest, and what that
approval admits is decided elsewhere.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from synapse_channel.core.acl import (
    CLAIM,
    OPERATION_EVIDENCE,
    OPERATION_SEAL,
    Target,
    task_grant,
)
from synapse_channel.core.authorisation_intent import (
    REFUSED_INTENT_EXPIRED,
    REFUSED_INTENT_INVALID,
    AuthorisationIntent,
    AuthorisationIntentError,
    compose_intent,
    intent_time_refusal,
)
from synapse_channel.core.coordination_settlement import (
    DISPOSITION_CONTRADICTION,
    classify_observation,
)
from synapse_channel.core.handlers.operation_attempts import VERB_SPECS as ATTEMPT_VERB_SPECS
from synapse_channel.core.handlers.operation_level_lower import VERB_SPECS as LOWER_VERB_SPECS
from synapse_channel.core.handlers.operation_level_raise import VERB_SPECS as RAISE_VERB_SPECS
from synapse_channel.core.handlers.operation_levels import VERB_SPECS as LEVEL_VERB_SPECS
from synapse_channel.core.handlers.operation_settlement import (
    VERB_SPECS as SETTLEMENT_VERB_SPECS,
)
from synapse_channel.core.handlers.operation_state import VERB_SPECS as STATE_VERB_SPECS
from synapse_channel.core.handlers.operation_stops import VERB_SPECS as STOP_VERB_SPECS
from synapse_channel.core.handlers.operation_triggers import record_trigger
from synapse_channel.core.journal import EventKind
from synapse_channel.core.operation_attempts import OperationFact
from synapse_channel.core.operation_records import (
    BUCKET_RECONCILIATION,
    BUCKET_SEAL,
    MARKED_EFFECTS,
    RECORD_DECLARE,
    RECORD_SEAL,
    RECORD_STOP_READBACK,
    REFUSED_DUPLICATE,
    REFUSED_INVALID,
    REFUSED_NO_JOURNAL,
    REFUSED_NOT_AUTHORISED,
    REFUSED_NOT_HOLDER,
    REFUSED_RECORD_LIMIT,
    RESERVED_READBACK_RESULTS,
    STATUS_ACCEPTED,
    STATUS_REFUSED,
    OperationRecordError,
    OperationRecordRequest,
    declaration_refusal,
    declared_target,
    decode_operation_record,
    evidence_bucket,
    evidence_refusal,
    kept_stop_readback,
    readback_bucket,
    record_operation,
    seal_refusal,
    stop_readback_refusal,
    verification_digests,
)
from synapse_channel.core.operation_stop_readbacks import recompute_readback_result
from synapse_channel.core.operation_triggers import CAUSE_INCORRECT_ACCEPTANCE
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.verb_registry import VerbSpec

if TYPE_CHECKING:
    from synapse_channel.core.acl import Target as AclTarget
    from synapse_channel.core.handlers.operation_contexts import (
        OperationRecordContext as OperationRecordContext,
    )
    from synapse_channel.core.operation_records import OperationLedger
    from synapse_channel.core.persistence import EventStore
    from synapse_channel.core.state_models import TaskClaim


@dataclass(frozen=True)
class _Verdict:
    status: str
    detail: str
    reason: str = ""
    seq: int | None = None
    intent_sha256: str = ""


def _refused(reason: str, detail: str) -> _Verdict:
    return _Verdict(STATUS_REFUSED, detail, reason=reason)


_DEADLINE_REFUSALS = {
    REFUSED_INTENT_EXPIRED: "the intent's deadline is not after the hub's clock",
    REFUSED_INTENT_INVALID: "the intent's deadline lies more than 366 days after the hub's clock",
}
"""The detail of each refusal of an intent's deadline, by its reason."""


async def handle_operation_record(
    hub: OperationRecordContext, sender: str, data: dict[str, Any], websocket: Any
) -> None:
    """Journal one accepted operation record and answer the sender privately."""
    try:
        request = decode_operation_record(data)
    except AuthorisationIntentError as exc:
        verdict = _refused(REFUSED_INTENT_INVALID, str(exc))
    except OperationRecordError as exc:
        verdict = _refused(REFUSED_INVALID, str(exc))
    else:
        attempts = hub.operation_records.attempts
        verdict = await hub.state_mutations.run_subject(
            attempts,
            lambda _attempts: _apply(hub, sender, request),
            publish_candidate=attempts.publish_from,
        )
    await hub.send_json(
        websocket,
        hub.system(
            verdict.detail,
            msg_type=MessageType.OPERATION_RECORD_RESULT,
            target=sender,
            status=verdict.status,
            reason=verdict.reason,
            seq=verdict.seq,
            intent_sha256=verdict.intent_sha256,
            record=str(data.get("record") or ""),
            task_id=str(data.get("task_id") or ""),
            operation_id=str(data.get("operation_id") or ""),
            request_id=str(data.get("request_id") or ""),
        ),
    )


def _apply(hub: OperationRecordContext, sender: str, request: OperationRecordRequest) -> _Verdict:
    """Check one request against the claim, the ledger and the policy; journal it."""
    store = hub.journal
    if store is None:
        return _refused(REFUSED_NO_JOURNAL, "this hub keeps no journal")
    ledger = hub.operation_records
    if request.record == RECORD_DECLARE:
        return _declare(store, ledger, hub.state.claims.get(request.task_id), sender, request)
    if request.record == RECORD_SEAL:
        return _seal(hub, store, ledger, sender, request)
    if request.record == RECORD_STOP_READBACK:
        return _reporting_stops(
            store, ledger, request, lambda: _stop_readback(hub, store, ledger, sender, request)
        )
    return _reporting_stops(
        store, ledger, request, lambda: _evidence(hub, store, ledger, sender, request)
    )


def _reporting_stops(
    store: EventStore,
    ledger: OperationLedger,
    request: OperationRecordRequest,
    keep: Callable[[], _Verdict],
) -> _Verdict:
    """Keep one record, then journal the state of each stop it advanced, once per advance."""
    attempts = ledger.attempts
    before = {seq: attempts.stop_state(seq) for seq in attempts.stops_listing(request.operation_id)}
    verdict = keep()
    if verdict.status != STATUS_ACCEPTED:
        return verdict
    for seq, earlier in before.items():
        now, identity = attempts.stop_state(seq), attempts.stop_identity(seq)
        if earlier is None or now is None or identity is None or now.rank() <= earlier.rank():
            continue
        scope, epoch = identity
        report = {"stop_seq": seq, "scope": scope, "epoch": epoch, **now.to_payload()}
        store.append(EventKind.OPERATION_STOP_STATE, report, durable=True)
    return verdict


def _record_contradiction_trigger(
    hub: OperationRecordContext,
    store: EventStore,
    ledger: OperationLedger,
    operation_id: str,
    seq: int,
) -> None:
    """Record an ``incorrect_acceptance`` trigger when ``seq`` contradicted ``operation_id``."""
    if hub.ladder_enabled and ledger.attempts.contradicted_at(operation_id) == seq:
        trigger = ledger.attempts.operation_trigger(
            operation_id, CAUSE_INCORRECT_ACCEPTANCE, shown_by=seq
        )
        record_trigger(store, ledger.attempts, trigger, time.time())


def _close_unheard_attempt(
    store: EventStore, ledger: OperationLedger, request: OperationRecordRequest
) -> None:
    """Close the settlement of an attempt whose contradiction finds no place any more.

    The refused row would have disqualified the attempt. Without it the journal would
    go on calling the attempt eligible, so one row says that a contradiction was lost.
    ``evidence_refusal`` names the limit only for a record without another fault, so the
    observer is no actor and the attempt is known.
    """
    verification, settlement = request.verification, ledger.settlement
    if verification is None or verification.attempt_id is None or settlement is None:
        return
    disposition = classify_observation(verification.effect, verification.result)
    if disposition != DISPOSITION_CONTRADICTION:
        return
    settlement.catch_up()
    row = settlement.capacity_refusal_row(
        operation_id=request.operation_id,
        attempt_id=verification.attempt_id,
        refused_update_kind=DISPOSITION_CONTRADICTION,
        detail="the records of the operation are full",
    )
    if row is not None:
        store.append(row.kind, row.payload, durable=True)


def _limit_detail(prefix: str, refusal: str, bucket: str) -> str:
    """Format a refusal detail, naming the exhausted bucket on ``record_limit``."""
    if refusal == REFUSED_RECORD_LIMIT:
        return f"{prefix}: {refusal} ({bucket})"
    return f"{prefix}: {refusal}"


def _evidence(
    hub: OperationRecordContext,
    store: EventStore,
    ledger: OperationLedger,
    sender: str,
    request: OperationRecordRequest,
) -> _Verdict:
    """Journal an outcome or a verification from a holder of ``operation-evidence``."""
    if not task_grant(hub.acl_policy, sender, request.task_id, OPERATION_EVIDENCE):
        return _refused(
            REFUSED_NOT_AUTHORISED, f"{sender} lacks operation-evidence for {request.task_id}"
        )
    bucket = evidence_bucket(ledger, request, sender=sender)
    refusal = evidence_refusal(ledger, request, sender=sender)
    if refusal == REFUSED_RECORD_LIMIT:
        _close_unheard_attempt(store, ledger, request)
    if refusal is not None:
        return _refused(
            refusal, _limit_detail(f"the {request.record} record cannot be kept", refusal, bucket)
        )
    seq = record_operation(store, request, sender=sender, attempts=ledger.attempts)
    if bucket == BUCKET_RECONCILIATION:
        ledger.add_reconciliation_record(request.operation_id)
    else:
        ledger.add_record(request.operation_id)
    if request.outcome is not None:
        ledger.attempts.note_outcome(
            request.operation_id,
            sender,
            request.outcome.state.value,
            external_effect=request.outcome.external_effect.value,
            seq=seq,
            attempt_id=ledger.attempts.outcome_scope(request.operation_id, sender).get(
                "attempt_id"
            ),
        )
    else:
        verification = request.verification
        assert verification is not None, "record_operation keeps only outcomes and verifications"
        ledger.attempts.note_verification(
            request.operation_id,
            sender,
            effect=verification.effect,
            result=verification.result,
            seq=seq,
            evidence=verification_digests(verification.evidence),
            attempt_id=verification.attempt_id,
        )
    _record_contradiction_trigger(hub, store, ledger, request.operation_id, seq)
    return _Verdict(STATUS_ACCEPTED, f"{request.record} recorded", seq=seq)


def _seal(
    hub: OperationRecordContext,
    store: EventStore,
    ledger: OperationLedger,
    sender: str,
    request: OperationRecordRequest,
) -> _Verdict:
    """Journal a seal of an open attempt from a holder of ``operation-seal``; end the attempt."""
    if not task_grant(hub.acl_policy, sender, request.task_id, OPERATION_SEAL):
        return _refused(
            REFUSED_NOT_AUTHORISED, f"{sender} lacks operation-seal for {request.task_id}"
        )
    refusal = seal_refusal(ledger, request)
    if refusal is not None:
        return _refused(
            refusal, _limit_detail("the seal record cannot be kept", refusal, BUCKET_SEAL)
        )
    seq = record_operation(store, request, sender=sender)
    ledger.add_seal_record(request.operation_id)
    seal = request.seal
    assert seal is not None, "seal_refusal kept a seal record with its body"
    ledger.attempts.note_seal(request.operation_id, seal.attempt_id, seq=seq)
    _record_contradiction_trigger(hub, store, ledger, request.operation_id, seq)
    return _Verdict(STATUS_ACCEPTED, "seal recorded", seq=seq)


def _stop_readback(
    hub: OperationRecordContext,
    store: EventStore,
    ledger: OperationLedger,
    sender: str,
    request: OperationRecordRequest,
) -> _Verdict:
    """Journal what was read back for one attempt, or return the kept row of its stop."""
    if not task_grant(hub.acl_policy, sender, request.task_id, OPERATION_SEAL):
        return _refused(
            REFUSED_NOT_AUTHORISED, f"{sender} lacks operation-seal for {request.task_id}"
        )
    readback = request.readback
    assert readback is not None, "decode_operation_record gives every read-back record its body"
    refusal = stop_readback_refusal(ledger, request)
    bucket = readback_bucket(readback.result, for_a_stop=readback.stop_seq is not None)
    if refusal is not None:
        return _refused(
            refusal, _limit_detail("the stop read-back cannot be kept", refusal, bucket)
        )
    kept = kept_stop_readback(ledger, request)
    if kept is not None:
        kept_result, kept_seq = kept
        return _Verdict(STATUS_ACCEPTED, f"stop read-back {kept_result} recorded", seq=kept_seq)
    fact = ledger.attempts.operation(request.operation_id)
    recomputed = recompute_readback_result(
        readback,
        operation_id=request.operation_id,
        intent_sha256=None if fact is None else fact.intent_sha256,
        marked=ledger.effect_of(request.operation_id) in MARKED_EFFECTS,
    )
    assert recomputed is not None, "stop_readback_refusal recomputed the read-back"
    seq = record_operation(store, request, sender=sender)
    if bucket == BUCKET_SEAL:
        ledger.add_seal_record(request.operation_id)
    elif recomputed in RESERVED_READBACK_RESULTS:
        ledger.add_closing_readback_record(request.operation_id)
    else:
        ledger.add_record(request.operation_id)
    ledger.attempts.note_readback(
        readback.stop_seq,
        readback.attempt_id,
        recomputed,
        seq=seq,
        operation_id=request.operation_id,
        marker_ref=readback.marker_ref,
        object_format=readback.object_format,
        marker_object=readback.marker_object,
    )
    _record_contradiction_trigger(hub, store, ledger, request.operation_id, seq)
    return _Verdict(STATUS_ACCEPTED, f"stop read-back {recomputed} recorded", seq=seq)


def _declare(
    store: EventStore,
    ledger: OperationLedger,
    claim: TaskClaim | None,
    sender: str,
    request: OperationRecordRequest,
) -> _Verdict:
    """Journal a declaration from the live claim holder at its epoch, once per id."""
    epoch, effect = request.epoch, request.effect
    if epoch is None or effect is None:
        return _refused(REFUSED_INVALID, "a declaration names an epoch and an effect")
    now = time.time()
    intent: AuthorisationIntent | None = None
    if request.intent is not None:
        timing = intent_time_refusal(request.intent, now)
        if timing is not None:
            return _refused(timing, _DEADLINE_REFUSALS[timing])
        try:
            intent = compose_intent(
                request.intent,
                task_id=request.task_id,
                operation_id=request.operation_id,
                effect=effect,
                target=request.target,
                actor=sender,
            )
        except AuthorisationIntentError as exc:
            return _refused(REFUSED_INTENT_INVALID, str(exc))
    refusal = declaration_refusal(claim, sender, epoch, now)
    if refusal is not None or claim is None:
        reason = refusal or REFUSED_NOT_HOLDER
        return _refused(reason, f"{sender} does not hold {request.task_id} at that epoch")
    if ledger.task_of(request.operation_id) is not None:
        return _refused(REFUSED_DUPLICATE, "this operation id is already declared")
    seq = record_operation(
        store, request, sender=sender, snapshot_epoch=claim.epoch, now=now, intent=intent
    )
    ledger.declare(
        request.operation_id,
        request.task_id,
        effect,
        declared_target(request),
        declarer=sender,
        declared_seq=seq,
    )
    ledger.attempts.note_declaration(
        request.operation_id,
        OperationFact(
            task_id=request.task_id,
            declarer=sender,
            intent_sha256=None if intent is None else intent.sha256,
            deadline=None if request.intent is None else request.intent.deadline,
            declared_at=now,
            effect=effect,
            assurance=None if intent is None else intent.document.get("required_assurance"),
        ),
    )
    digest = "" if intent is None else intent.sha256
    return _Verdict(STATUS_ACCEPTED, "operation declared", seq=seq, intent_sha256=digest)


def operation_record_access(data: dict[str, Any]) -> list[tuple[str, AclTarget]]:
    """Keep a loaded policy's claim rule in force for declarations.

    Evidence records are checked by the handler itself against
    ``operation-evidence``, and seal and stop read-back records against
    ``operation-seal``; no open-hub posture can waive either.
    """
    task_id = str(data.get("task_id") or "")
    if data.get("record") == RECORD_DECLARE:
        return [(CLAIM, Target("claim", task_id))]
    if data.get("record") in (RECORD_SEAL, RECORD_STOP_READBACK):
        return [(OPERATION_SEAL, Target("claim", task_id))]
    return [(OPERATION_EVIDENCE, Target("claim", task_id))]


VERB_SPECS = (
    VerbSpec(
        request_types=(MessageType.OPERATION_RECORD,),
        handler=handle_operation_record,
        reply_types=(MessageType.OPERATION_RECORD_RESULT,),
        mutates=True,
        replay_protected=False,
        mutation_guarded=True,
        accesses=operation_record_access,
        event_kinds=(
            EventKind.OPERATION_DECLARED,
            EventKind.OPERATION_OUTCOME,
            EventKind.OPERATION_VERIFIED,
            EventKind.OPERATION_SEALED,
            EventKind.OPERATION_STOP_READBACK,
            EventKind.OPERATION_TRIGGER,
            EventKind.OPERATION_LEVEL,
            EventKind.OPERATION_FAIL_CLOSED,
        ),
        minimum_wire_version=7,
        commands=("operation",),
    ),
    *ATTEMPT_VERB_SPECS,
    *STATE_VERB_SPECS,
    *STOP_VERB_SPECS,
    *LEVEL_VERB_SPECS,
    *RAISE_VERB_SPECS,
    *LOWER_VERB_SPECS,
    *SETTLEMENT_VERB_SPECS,
)
"""The operation family: records, attempts, reads, stops, levels and the settlement."""
