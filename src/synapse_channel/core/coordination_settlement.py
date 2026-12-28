# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — durable coordination settlement ledger
"""Admission, custody and eligibility of one attempt, read from the hub's journal.

One process writes the journal: the hub. This module reads the rows, says what
they mean and decides whether a request may add one. It writes nothing itself.
A decision returns the row that the hub then commits, and the ledger counts that
row only when it reads it back from the journal.

* **Observation disposition** (:func:`classify_observation`): effect decides
  first, then result, splitting the seven valid ``(effect, result)`` pairs into
  one positive (``observed``/``verified``), three contradictions
  (``observed``/``not_verified``, ``absent``/``not_verified``,
  ``absent``/``not_checked``), and three suspensions
  (``observed``/``not_checked``, ``unknown``/``not_verified``,
  ``unknown``/``not_checked``).
* **Bounded rows**: an attempt has at most two admissions, one custody with one
  withdrawal, and one fail-closed row
  (:data:`MAX_SETTLEMENT_ROWS_PER_ATTEMPT`). Everything else about an operation
  is counted where the hub admits it
  (:class:`~synapse_channel.core.operation_records.OperationLedger`).
* **Admission**: an authenticated holder of ``operation-admit`` who is no actor
  of the operation names the latest observation, the generation of the rules and
  the number of admissions it has read. Any difference is refused. One
  correction is possible, and it has to change the verdict.
* **Custody**: an authenticated holder of ``operation-custody`` who is no actor
  binds custody to the digest of the current ``admitted`` row. The same values
  again return the kept row. One withdrawal can follow.
* **Fail-closed slot**: one row for each attempt, either ``capacity_refusal`` of
  the hub or ``policy_invalidated`` under a strictly later generation of the
  rules. The first one stays.
* **One account of the attempts**: which operations and attempts exist, who their
  actors are and whether an attempt has ended is read by the hub's own
  :class:`~synapse_channel.core.operation_attempt_ledger.AttemptLedger`, fed with
  the same rows. An attempt can be admitted only when the row that ended it names
  it; the end that a row of an earlier release left unnamed admits nothing. A
  contradiction that it records, also from a marker or from an observation that names
  no attempt, ends the eligibility.
* **One set of rules**: a settlement row counts only when the hub would write exactly
  this row from the state before it. The reading therefore asks the functions that
  decide a request, and compares their row with the one in the journal.
"""

from __future__ import annotations

import hashlib
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from synapse_channel.core.acl import (
    OPERATION_ADMIT,
    OPERATION_CUSTODY,
    AclPolicy,
    task_grant,
)
from synapse_channel.core.aef_canonical import canonical_json
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.journal import EventKind
from synapse_channel.core.operation_attempt_ledger import RESTORED_KINDS, AttemptLedger
from synapse_channel.core.persistence import EventStore, StoredEvent
from synapse_channel.core.result_verification_record import (
    EFFECTS,
    RESULTS,
    parse_journal_verification_scope,
)
from synapse_channel.core.settlement_requests import (
    VERDICT_ADMITTED,
    AdmissionRequest,
    CustodyRequest,
    SettlementRequestError,
    WithdrawalRequest,
    decode_admission_request,
    decode_custody_request,
    decode_withdrawal_request,
)

MAX_ADMISSIONS_PER_ATTEMPT = 2
"""Initial admission verdict plus at most one correction per attempt."""

MAX_SETTLEMENT_ROWS_PER_ATTEMPT = MAX_ADMISSIONS_PER_ATTEMPT + 3
"""Two admissions, one custody, its withdrawal and one fail-closed row."""

HUB_RULE_GENERATION = 0
"""The generation of compiled rules this hub reads: none, so prose rules govern it.

A hub that reads generations has to keep counting the admissions of earlier ones: it
decides a request by its own generation and reads a row by the one the row names.
"""

DISPOSITION_POSITIVE = "positive"
DISPOSITION_CONTRADICTION = "contradiction"
DISPOSITION_SUSPENSION = "suspension"

CUSTODY_RETAINED = "retained"
CUSTODY_WITHDRAWN = "withdrawn"
CUSTODY_DISPOSITIONS = frozenset({CUSTODY_RETAINED, CUSTODY_WITHDRAWN})

REASON_POLICY_INVALIDATED = "policy_invalidated"
REASON_CAPACITY_REFUSAL = "capacity_refusal"
FAIL_CLOSED_REASONS = frozenset({REASON_POLICY_INVALIDATED, REASON_CAPACITY_REFUSAL})

ADMISSION_SCHEMA = "synapse.operation-admission.v2"
"""The schema of an admission row and the domain of its digest."""

_PROSE_RULES = "prose-rules:"
_HEX32 = re.compile(r"[0-9a-f]{32}")
_HEX64 = re.compile(r"[0-9a-f]{64}")

_REPLAY_KINDS = (
    *RESTORED_KINDS,
    EventKind.OPERATION_ADMISSION,
    EventKind.OPERATION_CUSTODY,
    EventKind.OPERATION_FAIL_CLOSED,
)
_READ_BATCH = 1000


class SettlementError(SynapseError, ValueError):
    """Raised when a coordination settlement operation is refused."""

    code = "coordination_settlement"

    def __init__(self, message: str, *, reason: str = "invalid_request") -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class SettlementRow:
    """One row that a decision allows; it counts once the hub has committed it."""

    kind: str
    payload: dict[str, object]


@dataclass(frozen=True)
class ObservationRecord:
    """One durable attempt-scoped verification observation."""

    seq: int
    operation_id: str
    attempt_id: str
    sender: str
    effect: str
    result: str
    disposition: str


@dataclass(frozen=True)
class AdmissionRecord:
    """One durable admission row of an attempt."""

    seq: int
    operation_id: str
    attempt_id: str
    admission_index: int
    verdict: str
    observation_seq: int
    parent_generation: int
    sender: str
    admission_sha256: str
    intent_sha256: str
    reason: str
    evidence_bundle_sha256: str
    statement_sha256: str


@dataclass(frozen=True)
class CustodyRecord:
    """One durable custody retention or withdrawal row for an attempt."""

    seq: int
    operation_id: str
    attempt_id: str
    submission_id: str
    disposition: str
    admission_sha256: str
    candidate_id: str
    sender: str
    reason: str
    custody_id: str
    manifest_sha256: str
    request_sha256: str


@dataclass(frozen=True)
class FailClosedRecord:
    """One durable attempt fail-closed record occupying the shared slot."""

    seq: int
    operation_id: str
    attempt_id: str
    reason: str
    sender: str
    admission_sha256: str = ""
    governing_generation: int | None = None
    refused_update_kind: str = ""
    detail: str = ""


@dataclass(frozen=True)
class SettlementStatus:
    """Current replay-derived settlement eligibility for one attempt.

    ``admission_count`` and ``latest_observation_seq`` are what the next admission
    has to name; ``intent_sha256`` is the intent the attempt was opened for.
    """

    operation_id: str
    attempt_id: str
    eligible: bool
    reason: str
    admission_sha256: str = ""
    governing_parent_generation: int | None = None
    latest_observation_seq: int | None = None
    latest_disposition: str = ""
    custody_disposition: str = ""
    fail_closed_reason: str = ""
    admission_count: int = 0
    intent_sha256: str = ""


@dataclass
class _AttemptState:
    """What settlement keeps about one attempt; its state stays in the attempt ledger."""

    attempt_id: str
    executor: str
    ended_seq: int = 0
    """Place of the row that ended the attempt and names it; 0 without such a row."""
    observations: list[ObservationRecord] = field(default_factory=list)
    admissions: list[AdmissionRecord] = field(default_factory=list)
    custody_rows: list[CustodyRecord] = field(default_factory=list)
    fail_closed: FailClosedRecord | None = None


@dataclass
class _OperationState:
    operation_id: str
    task_id: str
    intent_sha256: str
    rule_generation: str
    attempts: dict[str, _AttemptState] = field(default_factory=dict)


def classify_observation(effect: str, result: str) -> str:
    """Classify one ``(effect, result)`` pair: effect decides first, then result.

    Parameters
    ----------
    effect : str
        ``observed``, ``absent``, or ``unknown``.
    result : str
        ``verified``, ``not_verified``, or ``not_checked``.

    Returns
    -------
    str
        ``positive``, ``contradiction``, or ``suspension``.

    Raises
    ------
    SettlementError
        If the effect or the result is unknown, or a verified result has no
        observed effect.
    """
    if effect not in EFFECTS or result not in RESULTS:
        raise SettlementError("unknown effect or result state", reason="invalid_observation")
    if result == "verified" and effect != "observed":
        raise SettlementError(
            "verified result requires an observed effect", reason="invalid_observation"
        )
    if effect == "absent":
        return DISPOSITION_CONTRADICTION
    if effect == "unknown":
        return DISPOSITION_SUSPENSION
    if result == "verified":
        return DISPOSITION_POSITIVE
    if result == "not_verified":
        return DISPOSITION_CONTRADICTION
    return DISPOSITION_SUSPENSION


def compute_admission_digest(row: Mapping[str, object]) -> str:
    """Return the SHA-256 that names one admission row.

    Parameters
    ----------
    row : Mapping[str, object]
        The row, or the values it will have. Only the members that the digest
        covers are read.

    Returns
    -------
    str
        SHA-256 of the RFC 8785 bytes of the eleven covered values and the
        domain, as 64 lower-case hexadecimal digits.
    """
    body = {"domain": ADMISSION_SCHEMA, **{name: row[name] for name in _ADMISSION_MEMBERS}}
    return hashlib.sha256(canonical_json(body)).hexdigest()


_ADMISSION_MEMBERS = (
    "operation_id",
    "attempt_id",
    "intent_sha256",
    "admission_index",
    "verdict",
    "reason",
    "observation_seq",
    "parent_generation",
    "evidence_bundle_sha256",
    "statement_sha256",
    "sender",
)


def _find_admitted_row(attempt: _AttemptState) -> AdmissionRecord | None:
    """Return the attempt's admitted row, if any."""
    for row in reversed(attempt.admissions):
        if row.verdict == VERDICT_ADMITTED:
            return row
    return None


def _is_contradicted(attempt: _AttemptState, admission: AdmissionRecord, latest: int) -> bool:
    """Return whether the admitted observation is contradicted.

    ``latest`` is the attempt ledger's latest contradiction of the attempt. It can be the
    admitted observation itself, when that one disagrees with what the hub knows already.
    """
    return latest >= admission.observation_seq or any(
        obs.seq > admission.observation_seq and obs.disposition == DISPOSITION_CONTRADICTION
        for obs in attempt.observations
    )


def _eligibility_verdict(
    attempt: _AttemptState,
    latest_obs: ObservationRecord | None,
    latest_adm: AdmissionRecord | None,
    latest_cust: CustodyRecord | None,
    contradicted_seq: int,
) -> tuple[bool, str]:
    """Return ``(eligible, reason)`` strictly from replayed durable rows."""
    if latest_adm is None or latest_adm.verdict != VERDICT_ADMITTED:
        return False, "not_admitted"
    if attempt.fail_closed is not None:
        return False, attempt.fail_closed.reason
    if _is_contradicted(attempt, latest_adm, contradicted_seq):
        return False, "contradiction_disqualified"
    if latest_obs is None or latest_obs.disposition != DISPOSITION_POSITIVE:
        return False, "observation_suspended"
    if latest_cust is None or latest_cust.admission_sha256 != latest_adm.admission_sha256:
        return False, "no_matching_custody"
    if latest_cust.disposition != CUSTODY_RETAINED:
        return False, "custody_withdrawn"
    return True, "eligible"


def _evaluate_attempt_status(
    op: _OperationState, attempt: _AttemptState, contradicted_seq: int
) -> SettlementStatus:
    """Derive exact settlement eligibility strictly from replayed durable rows."""
    latest_obs = attempt.observations[-1] if attempt.observations else None
    latest_adm = attempt.admissions[-1] if attempt.admissions else None
    latest_cust = attempt.custody_rows[-1] if attempt.custody_rows else None
    eligible, reason = _eligibility_verdict(
        attempt, latest_obs, latest_adm, latest_cust, contradicted_seq
    )
    return SettlementStatus(
        operation_id=op.operation_id,
        attempt_id=attempt.attempt_id,
        eligible=eligible,
        reason=reason,
        admission_sha256=latest_adm.admission_sha256 if latest_adm else "",
        governing_parent_generation=latest_adm.parent_generation if latest_adm else None,
        latest_observation_seq=latest_obs.seq if latest_obs else None,
        latest_disposition=latest_obs.disposition if latest_obs else "",
        custody_disposition=latest_cust.disposition if latest_cust else "",
        fail_closed_reason=attempt.fail_closed.reason if attempt.fail_closed else "",
        admission_count=len(attempt.admissions),
        intent_sha256=op.intent_sha256,
    )


def _str_field(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    return value if isinstance(value, str) else ""


def _int_field(payload: Mapping[str, object], key: str) -> int | None:
    value = payload.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _asked(
    row: Mapping[str, object], form: type[AdmissionRequest | CustodyRequest | WithdrawalRequest]
) -> dict[str, object]:
    """Return the request that ``row`` answers; the row does not keep its key."""
    named = {name: row[name] for name in form.__dataclass_fields__ if name in row}
    return {**named, "idem_key": "not kept in the row"}


def _rule_generation_of(declaration: Mapping[str, object]) -> str:
    """Return the rules that the intent of a declaration names, or the empty text."""
    intent = declaration.get("intent")
    return _str_field(intent, "rule_generation") if isinstance(intent, Mapping) else ""


def _generation_fits(rule_generation: str, parent_generation: int) -> bool:
    """Return whether the number and the text of the rules can both be true.

    Prose rules have no compiled generation, which is 0. A digest names a compiled
    rule set, which has a generation of 1 or more.
    """
    return rule_generation.startswith(_PROSE_RULES) == (parent_generation == 0)


_NOT_WRITTEN_HERE = (SettlementError, SettlementRequestError)
"""How a row is refused that the hub would not write from the state before it."""

_CUSTODY_TEXTS = tuple(name for name in CustodyRecord.__dataclass_fields__ if name != "seq")
_FAIL_CLOSED_TEXTS = tuple(
    name
    for name in FailClosedRecord.__dataclass_fields__
    if name not in {"seq", "governing_generation"}
)
"""The members of the two rows that are texts."""


def _check_what_was_read(
    op: _OperationState, attempt: _AttemptState, request: AdmissionRequest
) -> None:
    """Refuse a request that was made from another state than the present one."""
    if not attempt.observations:
        raise SettlementError("no observation recorded for attempt", reason="stale_state")
    if (
        request.observation_seq != attempt.observations[-1].seq
        or request.parent_generation != HUB_RULE_GENERATION
        or request.admission_index != len(attempt.admissions)
    ):
        raise SettlementError("compare-and-append state mismatch", reason="stale_state")
    if not _generation_fits(op.rule_generation, request.parent_generation):
        raise SettlementError(
            "the generation does not fit the rules that the intent names", reason="stale_state"
        )


def _check_verdict(attempt: _AttemptState, verdict: str) -> None:
    """Refuse a verdict that the observation cannot carry or that corrects nothing."""
    latest = attempt.observations[-1]
    if verdict == VERDICT_ADMITTED and latest.disposition != DISPOSITION_POSITIVE:
        raise SettlementError(
            "only a positive latest observation can be admitted", reason="observation_not_decisive"
        )
    if verdict == VERDICT_ADMITTED and latest.seq < attempt.ended_seq:
        raise SettlementError(
            "the latest observation is older than the end of the attempt",
            reason="observation_not_decisive",
        )
    if len(attempt.admissions) >= MAX_ADMISSIONS_PER_ATTEMPT:
        raise SettlementError("attempt correction limit reached", reason="correction_limit_reached")
    if attempt.admissions and attempt.admissions[-1].verdict == verdict:
        raise SettlementError("verdict duplicates current admission", reason="redundant_verdict")


def _repeats(kept: CustodyRecord, request: CustodyRequest) -> bool:
    """Return whether ``request`` states the values of the kept row again."""
    names = ("admission_sha256", "candidate_id", "custody_id", "manifest_sha256", "request_sha256")
    return all(getattr(kept, name) == getattr(request, name) for name in names)


def _admitting_row(
    op: _OperationState, attempt: _AttemptState, request: AdmissionRequest, sender: str
) -> SettlementRow:
    """Return the admission that follows the rows before it, or refuse it."""
    if not attempt.ended_seq:
        raise SettlementError(
            "the row that ended the attempt does not name it", reason="attempt_end_unnamed"
        )
    _check_what_was_read(op, attempt, request)
    _check_verdict(attempt, request.verdict)
    payload: dict[str, object] = {
        "schema": ADMISSION_SCHEMA,
        "operation_id": op.operation_id,
        "task_id": op.task_id,
        "attempt_id": attempt.attempt_id,
        "intent_sha256": op.intent_sha256,
        "admission_index": request.admission_index,
        "verdict": request.verdict,
        "reason": request.reason,
        "observation_seq": request.observation_seq,
        "parent_generation": request.parent_generation,
        "evidence_bundle_sha256": request.evidence_bundle_sha256,
        "statement_sha256": request.statement_sha256,
        "sender": sender,
    }
    payload["admission_sha256"] = compute_admission_digest(payload)
    return SettlementRow(EventKind.OPERATION_ADMISSION, payload)


def _retaining_row(
    op: _OperationState, attempt: _AttemptState, request: CustodyRequest, sender: str
) -> SettlementRow:
    """Return the custody that follows the rows before it, or refuse it."""
    if attempt.custody_rows:
        raise SettlementError(
            "custody already recorded for attempt", reason="custody_already_recorded"
        )
    if not attempt.admissions or attempt.admissions[-1].verdict != VERDICT_ADMITTED:
        raise SettlementError("attempt has no current admitted row", reason="no_admitted_row")
    if attempt.admissions[-1].admission_sha256 != request.admission_sha256:
        raise SettlementError("admission digest mismatch", reason="admission_digest_mismatch")
    return SettlementRow(
        EventKind.OPERATION_CUSTODY,
        {
            "operation_id": op.operation_id,
            "task_id": op.task_id,
            "attempt_id": attempt.attempt_id,
            "submission_id": f"{op.operation_id}:{attempt.attempt_id}",
            "disposition": CUSTODY_RETAINED,
            "admission_sha256": request.admission_sha256,
            "candidate_id": request.candidate_id,
            "custody_id": request.custody_id,
            "manifest_sha256": request.manifest_sha256,
            "request_sha256": request.request_sha256,
            "reason": "",
            "sender": sender,
        },
    )


def _withdrawing_row(
    op: _OperationState, attempt: _AttemptState, request: WithdrawalRequest, sender: str
) -> SettlementRow:
    """Return the withdrawal of the retained row, or refuse it."""
    if not attempt.custody_rows:
        raise SettlementError("no retained custody to withdraw", reason="no_retained_custody")
    latest = attempt.custody_rows[-1]
    if latest.admission_sha256 != request.admission_sha256:
        raise SettlementError("admission digest mismatch", reason="admission_digest_mismatch")
    if latest.disposition == CUSTODY_WITHDRAWN:
        raise SettlementError("the custody was withdrawn", reason="no_retained_custody")
    return SettlementRow(
        EventKind.OPERATION_CUSTODY,
        {
            "operation_id": op.operation_id,
            "task_id": op.task_id,
            "attempt_id": attempt.attempt_id,
            "submission_id": latest.submission_id,
            "disposition": CUSTODY_WITHDRAWN,
            "admission_sha256": latest.admission_sha256,
            "candidate_id": latest.candidate_id,
            "custody_id": latest.custody_id,
            "manifest_sha256": latest.manifest_sha256,
            "request_sha256": latest.request_sha256,
            "reason": request.reason,
            "sender": sender,
        },
    )


def _custody_again(
    op: _OperationState, attempt: _AttemptState, row: Mapping[str, object], sender: str
) -> SettlementRow:
    """Make a custody row or its withdrawal again from the values that it names."""
    if row.get("disposition") == CUSTODY_RETAINED:
        kept = decode_custody_request(_asked(row, CustodyRequest))
        return _retaining_row(op, attempt, kept, sender)
    gone = decode_withdrawal_request(_asked(row, WithdrawalRequest))
    return _withdrawing_row(op, attempt, gone, sender)


def _invalidating_row(
    op: _OperationState,
    attempt: _AttemptState,
    *,
    sender: str,
    admission_sha256: str,
    governing_generation: int,
) -> SettlementRow:
    """Return the row with which later rules end an admission, or refuse it."""
    admitted = _find_admitted_row(attempt)
    if admitted is None:
        raise SettlementError("attempt has no admitted row", reason="no_admitted_row")
    if admitted.admission_sha256 != admission_sha256:
        raise SettlementError("admission digest mismatch", reason="admission_digest_mismatch")
    if governing_generation <= admitted.parent_generation:
        raise SettlementError(
            "governing generation must be strictly later than admission parent",
            reason="generation_not_later",
        )
    return _fail_closed_row(
        op,
        attempt,
        reason=REASON_POLICY_INVALIDATED,
        sender=sender,
        admission_sha256=admission_sha256,
        governing_generation=governing_generation,
    )


def _closing_row(
    op: _OperationState, attempt: _AttemptState, refused_update_kind: str, detail: str
) -> SettlementRow:
    """Return the row with which the hub closes an attempt after a lost contradiction."""
    if refused_update_kind != DISPOSITION_CONTRADICTION:
        raise SettlementError("only a lost contradiction closes an attempt")
    return _fail_closed_row(
        op,
        attempt,
        reason=REASON_CAPACITY_REFUSAL,
        refused_update_kind=refused_update_kind,
        detail=detail,
    )


def _fail_closed_row(
    op: _OperationState,
    attempt: _AttemptState,
    *,
    reason: str,
    sender: str = "",
    admission_sha256: str = "",
    governing_generation: int | None = None,
    refused_update_kind: str = "",
    detail: str = "",
) -> SettlementRow:
    """Return the one fail-closed row of an attempt."""
    return SettlementRow(
        EventKind.OPERATION_FAIL_CLOSED,
        {
            "operation_id": op.operation_id,
            "task_id": op.task_id,
            "attempt_id": attempt.attempt_id,
            "reason": reason,
            "sender": sender,
            "admission_sha256": admission_sha256,
            "governing_generation": governing_generation,
            "refused_update_kind": refused_update_kind,
            "detail": detail,
        },
    )


class CoordinationSettlementLedger:
    """The settlement of every attempt, read from one journal.

    The ledger reads the journal when it is made and again at :meth:`catch_up`. A
    decision (:meth:`admission_row`, :meth:`custody_row`, :meth:`withdrawal_row`,
    :meth:`invalidation_row`) returns the row to write or raises
    :class:`SettlementError` with the reason of the refusal; it changes nothing.
    """

    def __init__(self, store: EventStore) -> None:
        self._store = store
        self._lock = threading.RLock()
        self._read_through = 0
        self._attempts = AttemptLedger(None)
        self._operations: dict[str, _OperationState] = {}
        self._folds: dict[str, Callable[[_OperationState, _AttemptState, StoredEvent], None]] = {
            EventKind.OPERATION_VERIFIED: self._apply_observation,
            EventKind.OPERATION_ADMISSION: self._apply_admission,
            EventKind.OPERATION_CUSTODY: self._apply_custody,
            EventKind.OPERATION_FAIL_CLOSED: self._apply_fail_closed,
        }
        self.catch_up()

    def reload(self) -> None:
        """Forget everything and read the journal again from its first row."""
        with self._lock:
            self._read_through = 0
            self._attempts = AttemptLedger(None)
            self._operations = {}
            self.catch_up()

    def catch_up(self) -> None:
        """Read the rows that were committed since the last reading."""
        with self._lock:
            while True:
                batch = self._store.read_since(
                    self._read_through, limit=_READ_BATCH, kinds=_REPLAY_KINDS
                )
                for event in batch:
                    self._apply_event(event)
                    self._read_through = event.seq
                if len(batch) < _READ_BATCH:
                    return

    def _writer_scope(
        self,
        named: AdmissionRequest | CustodyRequest | WithdrawalRequest,
        sender: str,
        permission: str,
        acl_policy: AclPolicy | None,
    ) -> tuple[_OperationState, _AttemptState]:
        """Return the operation and the attempt that ``sender`` may write about.

        An actor of the operation learns that it is one, whether or not it holds the
        grant. Everybody else learns nothing about an operation without the grant.
        """
        self._check_outsider(named.operation_id, sender)
        if not task_grant(acl_policy, sender, named.task_id, permission):
            raise SettlementError(f"sender lacks {permission} grant", reason="not_authorised")
        op = self._operations.get(named.operation_id)
        if op is None or op.task_id != named.task_id:
            raise SettlementError(
                "no such operation is declared on this task", reason="unknown_operation"
            )
        attempt = op.attempts.get(named.attempt_id)
        if attempt is None:
            raise SettlementError("unknown attempt", reason="unknown_attempt")
        return op, attempt

    def _check_outsider(self, operation_id: str, sender: str) -> None:
        """Refuse an actor of the operation, whatever it holds, and a missing name."""
        if not sender or self._attempts.is_actor(operation_id, sender):
            raise SettlementError(
                "operation actors cannot write settlement rows", reason="actor_forbidden"
            )

    def admission_row(
        self, request: AdmissionRequest, *, sender: str, acl_policy: AclPolicy | None
    ) -> SettlementRow:
        """Return the admission row that ``request`` may add.

        Parameters
        ----------
        request : AdmissionRequest
            The decoded request.
        sender : str
            The authenticated caller.
        acl_policy : AclPolicy | None
            The grants of the hub; without them nobody may admit.

        Returns
        -------
        SettlementRow
            The complete row.

        Raises
        ------
        SettlementError
            If the caller may not write, the attempt has not ended in a row that names
            it, or the verdict does not follow from the state that the hub reads.
        """
        with self._lock:
            op, attempt = self._writer_scope(request, sender, OPERATION_ADMIT, acl_policy)
            if not self._attempts.attempt_ended(op.operation_id, attempt.attempt_id):
                raise SettlementError(
                    "attempt must end before admission", reason="attempt_not_ended"
                )
            return _admitting_row(op, attempt, request, sender)

    def custody_row(
        self, request: CustodyRequest, *, sender: str, acl_policy: AclPolicy | None
    ) -> SettlementRow | CustodyRecord:
        """Return the custody row that ``request`` may add, or the kept row it repeats.

        Parameters
        ----------
        request : CustodyRequest
            The decoded request.
        sender : str
            The authenticated caller.
        acl_policy : AclPolicy | None
            The grants of the hub; without them nobody may retain.

        Returns
        -------
        SettlementRow | CustodyRecord
            The complete row, or the retained row when the same values are kept. A
            caller who may not write, other kept values, an attempt without a current
            admitted row and another admission raise :class:`SettlementError`.
        """
        with self._lock:
            op, attempt = self._writer_scope(request, sender, OPERATION_CUSTODY, acl_policy)
            if attempt.custody_rows:
                kept = attempt.custody_rows[-1]
                if kept.disposition == CUSTODY_RETAINED and _repeats(kept, request):
                    return kept
            return _retaining_row(op, attempt, request, sender)

    def withdrawal_row(
        self, request: WithdrawalRequest, *, sender: str, acl_policy: AclPolicy | None
    ) -> SettlementRow | CustodyRecord:
        """Return the withdrawal that ``request`` may add, or the kept one it repeats.

        Parameters
        ----------
        request : WithdrawalRequest
            The decoded request. It names the admission of the retained row, also
            when a correction has refused the attempt since.
        sender : str
            The authenticated caller.
        acl_policy : AclPolicy | None
            The grants of the hub; without them nobody may withdraw.

        Returns
        -------
        SettlementRow | CustodyRecord
            The complete row, or the withdrawal that is kept already. A caller who may
            not write, nothing retained and another admission than the one of the
            retained row raise :class:`SettlementError`.
        """
        with self._lock:
            op, attempt = self._writer_scope(request, sender, OPERATION_CUSTODY, acl_policy)
            if attempt.custody_rows:
                latest = attempt.custody_rows[-1]
                withdrawn = latest.disposition == CUSTODY_WITHDRAWN
                if withdrawn and latest.admission_sha256 == request.admission_sha256:
                    return latest
            return _withdrawing_row(op, attempt, request, sender)

    def invalidation_row(
        self,
        *,
        operation_id: str,
        attempt_id: str,
        sender: str,
        admission_sha256: str,
        governing_generation: int,
        acl_policy: AclPolicy | None,
    ) -> SettlementRow | FailClosedRecord:
        """Return the row that invalidates an admission under later rules, or the kept one.

        No message of the hub leads here yet, because the hub reads no generation of
        compiled rules (:data:`HUB_RULE_GENERATION`).

        Parameters
        ----------
        operation_id : str
            Declared operation.
        attempt_id : str
            Attempt of it.
        sender : str
            The authenticated caller.
        admission_sha256 : str
            Digest of the admitted row, which may have been corrected since.
        governing_generation : int
            Generation of the rules that no longer admit the attempt.
        acl_policy : AclPolicy | None
            The grants of the hub; without them nobody may invalidate.

        Returns
        -------
        SettlementRow | FailClosedRecord
            The complete row, or the fail-closed row that the attempt has already.

        Raises
        ------
        SettlementError
            If the caller may not write, the attempt was never admitted, the request
            names another admission, or the generation is not a later one.
        """
        with self._lock:
            op, attempt = self._attempt_of(operation_id, attempt_id)
            self._check_outsider(operation_id, sender)
            if not task_grant(acl_policy, sender, op.task_id, OPERATION_ADMIT):
                raise SettlementError(
                    f"sender lacks {OPERATION_ADMIT} grant", reason="not_authorised"
                )
            row = _invalidating_row(
                op,
                attempt,
                sender=sender,
                admission_sha256=admission_sha256,
                governing_generation=governing_generation,
            )
            return row if attempt.fail_closed is None else attempt.fail_closed

    def capacity_refusal_row(
        self, *, operation_id: str, attempt_id: str, refused_update_kind: str, detail: str
    ) -> SettlementRow | None:
        """Return the row that closes an attempt whose contradiction the hub cannot keep.

        Parameters
        ----------
        operation_id : str
            Declared operation.
        attempt_id : str
            Attempt of it.
        refused_update_kind : str
            What the hub had to refuse.
        detail : str
            Why it had to.

        Returns
        -------
        SettlementRow | None
            The complete row, or ``None`` when the attempt is closed already. An
            attempt that the journal does not know raises :class:`SettlementError`.
        """
        with self._lock:
            op, attempt = self._attempt_of(operation_id, attempt_id)
            if attempt.fail_closed is not None:
                return None
            return _closing_row(op, attempt, refused_update_kind, detail)

    def _attempt_of(
        self, operation_id: str, attempt_id: str
    ) -> tuple[_OperationState, _AttemptState]:
        op = self._operations.get(operation_id)
        if op is None:
            raise SettlementError("unknown operation", reason="unknown_operation")
        attempt = op.attempts.get(attempt_id)
        if attempt is None:
            raise SettlementError("unknown attempt", reason="unknown_attempt")
        return op, attempt

    def settlement_status(self, operation_id: str, attempt_id: str) -> SettlementStatus:
        """Return replay-derived settlement eligibility for one attempt."""
        with self._lock:
            return self._status_of(*self._attempt_of(operation_id, attempt_id))

    def operation_eligible(self, operation_id: str) -> bool:
        """Return whether any attempt of ``operation_id`` currently satisfies settlement."""
        with self._lock:
            op = self._operations.get(operation_id)
            if op is None:
                raise SettlementError("unknown operation", reason="unknown_operation")
            return any(self._status_of(op, attempt).eligible for attempt in op.attempts.values())

    def _status_of(self, op: _OperationState, attempt: _AttemptState) -> SettlementStatus:
        """Return the status, with the contradictions that the attempt ledger knows."""
        latest = self._attempts.latest_contradiction(op.operation_id, attempt.attempt_id)
        return _evaluate_attempt_status(op, attempt, latest)

    def attempt_state(self, operation_id: str, attempt_id: str) -> str:
        """Return the attempt's state as the attempt ledger of the hub derives it.

        Parameters
        ----------
        operation_id : str
            Declared operation.
        attempt_id : str
            Attempt of it.

        Returns
        -------
        str
            One of :data:`~synapse_channel.core.operation_attempt_ledger.ATTEMPT_STATES`.
        """
        with self._lock:
            return self._attempts.attempt_state(operation_id, attempt_id)

    def _apply_event(self, event: StoredEvent) -> None:
        """Fold one durable event, first into the attempt ledger, then into settlement state."""
        op_id = _str_field(event.payload, "operation_id")
        attempt_id = _str_field(event.payload, "attempt_id")
        was_ended = self._attempts.attempt_ended(op_id, attempt_id)
        self._attempts.apply_event(event)
        if event.kind == EventKind.OPERATION_DECLARED:
            self._apply_declaration(op_id, event.payload)
            return
        attempt = self._tracked(op_id, attempt_id)
        if attempt is None:
            return
        if not was_ended and self._attempts.attempt_ended(op_id, attempt_id):
            attempt.ended_seq = event.seq
        fold = self._folds.get(event.kind)
        if fold is not None:
            fold(self._operations[op_id], attempt, event)

    def _apply_declaration(self, op_id: str, payload: Mapping[str, object]) -> None:
        """Keep the first declaration of an operation, as the attempt ledger does."""
        fact = self._attempts.operation(op_id)
        if fact is not None:
            state = _OperationState(
                op_id, fact.task_id, fact.intent_sha256 or "", _rule_generation_of(payload)
            )
            self._operations.setdefault(op_id, state)

    def _tracked(self, op_id: str, attempt_id: str) -> _AttemptState | None:
        """Return what settlement keeps about an attempt that the hub has."""
        op = self._operations.get(op_id)
        executor = self._attempts.executor_of(op_id, attempt_id)
        if op is None or executor is None or _HEX32.fullmatch(attempt_id) is None:
            return None
        return op.attempts.setdefault(attempt_id, _AttemptState(attempt_id, executor))

    def _apply_observation(
        self, op: _OperationState, attempt: _AttemptState, event: StoredEvent
    ) -> None:
        effect = _str_field(event.payload, "effect")
        result = _str_field(event.payload, "result")
        sender = _str_field(event.payload, "sender")
        scoped, _named = parse_journal_verification_scope(event.payload)
        if not scoped or not sender or self._attempts.is_actor(op.operation_id, sender):
            return
        try:
            disposition = classify_observation(effect, result)
        except SettlementError:
            return
        attempt.observations.append(
            ObservationRecord(
                seq=event.seq,
                operation_id=op.operation_id,
                attempt_id=attempt.attempt_id,
                sender=sender,
                effect=effect,
                result=result,
                disposition=disposition,
            )
        )

    def _apply_admission(
        self, op: _OperationState, attempt: _AttemptState, event: StoredEvent
    ) -> None:
        """Count an admission row that this hub can have written, and no other."""
        sender = _str_field(event.payload, "sender")
        try:
            self._check_outsider(op.operation_id, sender)
            request = decode_admission_request(_asked(event.payload, AdmissionRequest))
            row = _admitting_row(op, attempt, request, sender).payload
        except _NOT_WRITTEN_HERE:
            return
        if row != event.payload:
            return
        attempt.admissions.append(
            AdmissionRecord(
                seq=event.seq,
                operation_id=op.operation_id,
                attempt_id=attempt.attempt_id,
                admission_index=request.admission_index,
                verdict=request.verdict,
                observation_seq=request.observation_seq,
                parent_generation=request.parent_generation,
                sender=sender,
                admission_sha256=str(row["admission_sha256"]),
                intent_sha256=op.intent_sha256,
                reason=request.reason,
                evidence_bundle_sha256=request.evidence_bundle_sha256,
                statement_sha256=request.statement_sha256,
            )
        )

    def _apply_custody(
        self, op: _OperationState, attempt: _AttemptState, event: StoredEvent
    ) -> None:
        """Count a custody row or its withdrawal that this hub can have written."""
        sender = _str_field(event.payload, "sender")
        try:
            self._check_outsider(op.operation_id, sender)
            row = _custody_again(op, attempt, event.payload, sender).payload
        except _NOT_WRITTEN_HERE:
            return
        if row == event.payload:
            named = {name: str(row[name]) for name in _CUSTODY_TEXTS}
            attempt.custody_rows.append(CustodyRecord(seq=event.seq, **named))

    def _apply_fail_closed(
        self, op: _OperationState, attempt: _AttemptState, event: StoredEvent
    ) -> None:
        """Count the first fail-closed row that this hub can have written."""
        if attempt.fail_closed is not None:
            return
        generation = _int_field(event.payload, "governing_generation")
        try:
            row = self._closed_again(op, attempt, event.payload, generation).payload
        except _NOT_WRITTEN_HERE:
            return
        if row == event.payload:
            named = {name: str(row[name]) for name in _FAIL_CLOSED_TEXTS}
            attempt.fail_closed = FailClosedRecord(
                seq=event.seq, governing_generation=generation, **named
            )

    def _closed_again(
        self,
        op: _OperationState,
        attempt: _AttemptState,
        row: Mapping[str, object],
        generation: int | None,
    ) -> SettlementRow:
        """Make a fail-closed row again from the values that it names."""
        if generation is None:
            lost = _str_field(row, "refused_update_kind")
            return _closing_row(op, attempt, lost, _str_field(row, "detail"))
        sender = _str_field(row, "sender")
        self._check_outsider(op.operation_id, sender)
        return _invalidating_row(
            op,
            attempt,
            sender=sender,
            admission_sha256=_str_field(row, "admission_sha256"),
            governing_generation=generation,
        )
