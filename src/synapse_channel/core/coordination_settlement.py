# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — durable coordination settlement ledger
"""Durable attempt-scoped admission, custody, fail-closed, and capacity settlement.

This module implements the append-only coordination settlement contract over
:class:`~synapse_channel.core.persistence.EventStore`:

* **Observation disposition** (:func:`classify_observation`): effect decides
  first, then result, splitting the seven valid ``(effect, result)`` pairs into
  one positive (``observed``/``verified``), three contradictions
  (``observed``/``not_verified``, ``absent``/``not_verified``,
  ``absent``/``not_checked``), and three suspensions
  (``observed``/``not_checked``, ``unknown``/``not_verified``,
  ``unknown``/``not_checked``).
* **Bounded per-operation capacity**: a shared pool of 32 general rows plus
  ten writer-bound reserved rows for each opened attempt up to ``max_attempts``
  (default 4, total bound ``32 + 10 * 4 = 72``). Opening past ``max_attempts``
  is refused with ``capacity_exhausted`` before journalling.
* **Compare-and-append admission**: an authenticated, non-actor holder of
  ``operation-admit`` names the latest observation sequence, governing parent
  generation, and admission head it read; any mismatch is refused without
  appending. At most one correction row per attempt is permitted.
* **Exact-digest custody**: an authenticated, non-actor holder of
  ``operation-custody`` binds custody to the exact digest of the current
  ``admitted`` row under unique scope ``<operation_id>:<attempt_id>``, with
  idempotent exact retries and one reserved withdrawal row.
* **Shared fail-closed slot**: one reserved row per attempt shared between hub
  ``capacity_refusal`` and authenticated non-actor ``policy_invalidated``
  (requiring exact admitted digest and a governing generation strictly later
  than the admission's parent generation). The first writer wins; subsequent
  valid callers receive the kept record without appending a second row.
* **Replay-derived eligibility**: settlement eligibility is derived purely from
  durable journal order so live state and cold replay after restart agree.
* **One account of the attempts**: which operations and attempts exist, who their
  actors are and whether an attempt has ended is read from the hub's own
  :class:`~synapse_channel.core.operation_attempt_ledger.AttemptLedger`, fed with
  the same rows. An attempt can be admitted only when the row that ended it names
  it; the end that a row of an earlier release left unnamed admits nothing.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from synapse_channel.core.acl import (
    OPERATION_ADMIT,
    OPERATION_CUSTODY,
    OPERATION_EVIDENCE,
    OPERATION_SEAL,
    AclPolicy,
    task_grant,
)
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.journal import EventKind
from synapse_channel.core.operation_attempt_ledger import RESTORED_KINDS, AttemptLedger
from synapse_channel.core.operation_attempts import APPROVED_FRESH
from synapse_channel.core.persistence import EventStore, StoredEvent
from synapse_channel.core.result_verification_record import (
    EFFECTS,
    RESULTS,
    SCHEMA_V2,
    parse_journal_verification_scope,
)

SHARED_POOL_LIMIT = 32
"""Default per-operation shared pool for non-reserved rows."""

RESERVED_ROWS_PER_ATTEMPT = 10
"""Reserved writer-bound rows charged when an attempt opens."""

MAX_RESERVED_ATTEMPTS = 4
"""Default maximum number of opened attempts per operation."""

TOTAL_OPERATION_ROW_BOUND = SHARED_POOL_LIMIT + RESERVED_ROWS_PER_ATTEMPT * MAX_RESERVED_ATTEMPTS
"""Default maximum durable non-declaration rows per operation (72)."""

MAX_ADMISSIONS_PER_ATTEMPT = 2
"""Initial admission verdict plus at most one correction per attempt."""

DISPOSITION_POSITIVE = "positive"
DISPOSITION_CONTRADICTION = "contradiction"
DISPOSITION_SUSPENSION = "suspension"

VERDICT_ADMITTED = "admitted"
VERDICT_REFUSED = "refused"
ADMISSION_VERDICTS = frozenset({VERDICT_ADMITTED, VERDICT_REFUSED})

CUSTODY_RETAINED = "retained"
CUSTODY_WITHDRAWN = "withdrawn"
CUSTODY_DISPOSITIONS = frozenset({CUSTODY_RETAINED, CUSTODY_WITHDRAWN})

REASON_POLICY_INVALIDATED = "policy_invalidated"
REASON_CAPACITY_REFUSAL = "capacity_refusal"
FAIL_CLOSED_REASONS = frozenset({REASON_POLICY_INVALIDATED, REASON_CAPACITY_REFUSAL})

TERMINAL_OUTCOME_STATES = frozenset({"not_started", "confirmed_done", "confirmed_failed"})
CLOSING_READBACK_RESULTS = frozenset({"sealed", "applied", "unsealable"})

_ADMISSION_DIGEST_DOMAIN = "synapse.operation-admission.v1"
_HEX32 = re.compile(r"[0-9a-f]{32}")
_HEX64 = re.compile(r"[0-9a-f]{64}")

_REPLAY_KINDS = (
    *RESTORED_KINDS,
    EventKind.OPERATION_ADMISSION,
    EventKind.OPERATION_CUSTODY,
    EventKind.OPERATION_FAIL_CLOSED,
)


class SettlementError(SynapseError, ValueError):
    """Raised when a coordination settlement operation is refused."""

    code = "coordination_settlement"

    def __init__(self, message: str, *, reason: str = "invalid_request") -> None:
        super().__init__(message)
        self.reason = reason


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
    bucket: str


@dataclass(frozen=True)
class AdmissionRecord:
    """One durable compare-and-append admission row for an attempt."""

    seq: int
    operation_id: str
    attempt_id: str
    admission_index: int
    verdict: str
    observation_seq: int
    parent_generation: int
    sender: str
    admission_sha256: str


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
    reason: str = ""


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
    """Current replay-derived settlement eligibility for one attempt."""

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


@dataclass(frozen=True)
class CapacitySnapshot:
    """Row accounting snapshot for one declared operation."""

    operation_id: str
    shared_used: int
    shared_limit: int
    attempts_opened: int
    max_attempts: int
    reserved_used: int
    total_rows: int
    total_bound: int


@dataclass
class _AttemptState:
    """What settlement keeps about one attempt; its state stays in the attempt ledger."""

    attempt_id: str
    executor: str
    end_named: bool = False
    """The row that ended the attempt names it."""
    used_seal: bool = False
    used_closing_readback: bool = False
    used_terminal_outcome: bool = False
    used_closing_observation: bool = False
    used_first_contradiction: bool = False
    observations: list[ObservationRecord] = field(default_factory=list)
    admissions: list[AdmissionRecord] = field(default_factory=list)
    custody_rows: list[CustodyRecord] = field(default_factory=list)
    fail_closed: FailClosedRecord | None = None

    def reserved_count(self) -> int:
        """Count reserved slots spent on this attempt (0 to 10)."""
        flags = (
            self.used_seal,
            self.used_closing_readback,
            self.used_terminal_outcome,
            self.used_closing_observation,
            self.used_first_contradiction,
            self.fail_closed is not None,
        )
        return sum(flags) + len(self.admissions) + len(self.custody_rows)


@dataclass
class _OperationState:
    operation_id: str
    task_id: str
    shared_used: int = 0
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


def compute_admission_digest(
    *,
    operation_id: str,
    attempt_id: str,
    admission_index: int,
    verdict: str,
    observation_seq: int,
    parent_generation: int,
    sender: str,
) -> str:
    """Return the canonical SHA-256 hex digest identifying one admission row."""
    body = {
        "domain": _ADMISSION_DIGEST_DOMAIN,
        "operation_id": operation_id,
        "attempt_id": attempt_id,
        "admission_index": admission_index,
        "verdict": verdict,
        "observation_seq": observation_seq,
        "parent_generation": parent_generation,
        "sender": sender,
    }
    encoded = json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _require_non_empty(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SettlementError(f"{label} must be non-empty text", reason="invalid_request")
    return value


def _require_positive_int(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise SettlementError(f"{label} must be a positive integer", reason="invalid_request")
    return value


def _require_attempt_id(value: str) -> str:
    if not isinstance(value, str) or not _HEX32.fullmatch(value):
        raise SettlementError("attempt_id must be 32 lowercase hex chars", reason="invalid_request")
    return value


def _require_hex64(value: str, label: str) -> str:
    if not isinstance(value, str) or not _HEX64.fullmatch(value):
        raise SettlementError(f"{label} must be 64 lowercase hex chars", reason="invalid_request")
    return value


def _require_writer(
    *,
    op: _OperationState,
    sender: str,
    permission: str,
    acl_policy: AclPolicy | None,
    authenticated: bool,
    actors: frozenset[str] = frozenset(),
) -> None:
    """Enforce authentication, deny-by-default ACL grant, and non-actor separation."""
    _require_non_empty(sender, "sender")
    if not authenticated:
        raise SettlementError("writer must be authenticated", reason="unauthenticated")
    if not task_grant(acl_policy, sender, op.task_id, permission):
        raise SettlementError(f"sender lacks {permission} grant", reason="not_authorised")
    if sender in actors:
        raise SettlementError(
            "operation actors cannot write settlement rows", reason="actor_forbidden"
        )


def _find_admitted_row(attempt: _AttemptState) -> AdmissionRecord | None:
    """Return the attempt's admitted row, if any."""
    for row in reversed(attempt.admissions):
        if row.verdict == VERDICT_ADMITTED:
            return row
    return None


def _is_contradicted_after(attempt: _AttemptState, admission: AdmissionRecord) -> bool:
    """Return whether any contradiction occurred after ``admission.observation_seq``."""
    return any(
        obs.seq > admission.observation_seq and obs.disposition == DISPOSITION_CONTRADICTION
        for obs in attempt.observations
    )


def _eligibility_verdict(
    attempt: _AttemptState,
    latest_obs: ObservationRecord | None,
    latest_adm: AdmissionRecord | None,
    latest_cust: CustodyRecord | None,
) -> tuple[bool, str]:
    """Return ``(eligible, reason)`` strictly from replayed durable rows."""
    if latest_adm is None or latest_adm.verdict != VERDICT_ADMITTED:
        return False, "not_admitted"
    if attempt.fail_closed is not None:
        return False, attempt.fail_closed.reason
    if _is_contradicted_after(attempt, latest_adm):
        return False, "contradiction_disqualified"
    if latest_obs is None or latest_obs.disposition != DISPOSITION_POSITIVE:
        return False, "observation_suspended"
    if latest_cust is None or latest_cust.admission_sha256 != latest_adm.admission_sha256:
        return False, "no_matching_custody"
    if latest_cust.disposition != CUSTODY_RETAINED:
        return False, "custody_withdrawn"
    return True, "eligible"


def _evaluate_attempt_status(op_id: str, attempt: _AttemptState) -> SettlementStatus:
    """Derive exact settlement eligibility strictly from replayed durable rows."""
    latest_obs = attempt.observations[-1] if attempt.observations else None
    latest_adm = attempt.admissions[-1] if attempt.admissions else None
    latest_cust = attempt.custody_rows[-1] if attempt.custody_rows else None
    eligible, reason = _eligibility_verdict(attempt, latest_obs, latest_adm, latest_cust)
    return SettlementStatus(
        operation_id=op_id,
        attempt_id=attempt.attempt_id,
        eligible=eligible,
        reason=reason,
        admission_sha256=latest_adm.admission_sha256 if latest_adm else "",
        governing_parent_generation=latest_adm.parent_generation if latest_adm else None,
        latest_observation_seq=latest_obs.seq if latest_obs else None,
        latest_disposition=latest_obs.disposition if latest_obs else "",
        custody_disposition=latest_cust.disposition if latest_cust else "",
        fail_closed_reason=attempt.fail_closed.reason if attempt.fail_closed else "",
    )


def _str_field(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    return value if isinstance(value, str) else ""


def _int_field(payload: Mapping[str, object], key: str) -> int | None:
    value = payload.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


class CoordinationSettlementLedger:
    """Durable coordination settlement engine backed by :class:`EventStore`.

    The constructor creates and replays a settlement ledger over ``store``.
    """

    def __init__(
        self,
        store: EventStore,
        *,
        shared_limit: int = SHARED_POOL_LIMIT,
        max_attempts: int = MAX_RESERVED_ATTEMPTS,
    ) -> None:
        if shared_limit < 1 or max_attempts < 1:
            raise SettlementError("capacity limits must be positive", reason="invalid_request")
        self._store = store
        self._shared_limit = shared_limit
        self._max_attempts = max_attempts
        self._lock = threading.RLock()
        self._attempts = AttemptLedger(None)
        self._operations: dict[str, _OperationState] = {}
        self._folds: dict[str, Callable[[_OperationState, _AttemptState, StoredEvent], None]] = {
            EventKind.OPERATION_OUTCOME: self._apply_outcome,
            EventKind.OPERATION_SEALED: self._apply_seal,
            EventKind.OPERATION_STOP_READBACK: self._apply_readback,
            EventKind.OPERATION_VERIFIED: self._apply_observation,
            EventKind.OPERATION_ADMISSION: self._apply_admission,
            EventKind.OPERATION_CUSTODY: self._apply_custody,
            EventKind.OPERATION_FAIL_CLOSED: self._apply_fail_closed,
        }
        self.reload()

    def reload(self) -> None:
        """Rebuild all settlement state strictly from durable journal rows."""
        with self._lock:
            self._attempts = AttemptLedger(None)
            self._operations = {}
            after = 0
            while True:
                batch = self._store.read_since(after, limit=1000, kinds=_REPLAY_KINDS)
                if not batch:
                    break
                for event in batch:
                    self._apply_event(event)
                after = batch[-1].seq

    def _get_operation(self, operation_id: str) -> _OperationState:
        op = self._operations.get(operation_id)
        if op is None:
            raise SettlementError("unknown operation", reason="unknown_operation")
        return op

    def _get_attempt(
        self, operation_id: str, attempt_id: str
    ) -> tuple[_OperationState, _AttemptState]:
        op = self._get_operation(operation_id)
        attempt = op.attempts.get(attempt_id)
        if attempt is None:
            raise SettlementError("unknown attempt", reason="unknown_attempt")
        return op, attempt

    def _append_and_apply(self, kind: str, payload: dict[str, object]) -> StoredEvent:
        seq = self._store.append(kind, payload, durable=True)
        event = StoredEvent(seq=seq, ts=0.0, kind=kind, payload=payload)
        self._apply_event(event)
        return event

    def declare_operation(self, *, operation_id: str, task_id: str, declarer: str) -> int:
        """Journal a declared operation for settlement tracking."""
        _require_non_empty(operation_id, "operation_id")
        _require_non_empty(task_id, "task_id")
        _require_non_empty(declarer, "declarer")
        with self._lock:
            if operation_id in self._operations:
                raise SettlementError("operation already declared", reason="invalid_request")
            event = self._append_and_apply(
                EventKind.OPERATION_DECLARED,
                {
                    "operation_id": operation_id,
                    "task_id": task_id,
                    "sender": declarer,
                    "recorded_at": time.time(),
                },
            )
            return event.seq

    def open_attempt(
        self, *, operation_id: str, attempt_id: str, executor: str, approval_seq: int
    ) -> int:
        """Open one attempt that consumes ``approval_seq``; it charges ten reserved rows."""
        _require_attempt_id(attempt_id)
        _require_non_empty(executor, "executor")
        _require_positive_int(approval_seq, "approval_seq")
        with self._lock:
            op = self._get_operation(operation_id)
            if attempt_id in op.attempts:
                raise SettlementError("attempt already opened", reason="invalid_request")
            if self._attempts.attempt_count(operation_id) >= self._max_attempts:
                raise SettlementError(
                    "operation attempt capacity exhausted", reason="capacity_exhausted"
                )
            event = self._append_and_apply(
                EventKind.OPERATION_ATTEMPT_ANSWERED,
                {
                    "operation_id": operation_id,
                    "task_id": op.task_id,
                    "attempt_id": attempt_id,
                    "sender": executor,
                    "answer": APPROVED_FRESH,
                    "approval_seq": approval_seq,
                },
            )
            return event.seq

    def record_outcome(
        self,
        *,
        operation_id: str,
        attempt_id: str,
        sender: str,
        state: str,
        authenticated: bool,
    ) -> int:
        """Record an executor outcome; terminal outcomes use the reserved slot."""
        _require_non_empty(sender, "sender")
        _require_non_empty(state, "state")
        if not authenticated:
            raise SettlementError("writer must be authenticated", reason="unauthenticated")
        with self._lock:
            op, attempt = self._get_attempt(operation_id, attempt_id)
            if sender != attempt.executor:
                raise SettlementError(
                    "only the attempt executor may record outcome", reason="not_authorised"
                )
            is_terminal = state in TERMINAL_OUTCOME_STATES
            if is_terminal and not attempt.used_terminal_outcome:
                bucket = "reserved_terminal"
            elif op.shared_used < self._shared_limit:
                bucket = "shared"
            else:
                raise SettlementError(
                    "shared operation pool exhausted", reason="capacity_exhausted"
                )
            event = self._append_and_apply(
                EventKind.OPERATION_OUTCOME,
                {
                    "operation_id": operation_id,
                    "task_id": op.task_id,
                    "attempt_id": attempt_id,
                    "sender": sender,
                    "state": state,
                    "bucket": bucket,
                },
            )
            return event.seq

    def record_seal(
        self,
        *,
        operation_id: str,
        attempt_id: str,
        sender: str,
        acl_policy: AclPolicy | None,
        authenticated: bool,
    ) -> int:
        """Record a stop seal using the attempt's reserved seal slot."""
        with self._lock:
            op, attempt = self._get_attempt(operation_id, attempt_id)
            _require_writer(
                op=op,
                sender=sender,
                permission=OPERATION_SEAL,
                acl_policy=acl_policy,
                authenticated=authenticated,
            )
            if attempt.used_seal:
                raise SettlementError("attempt already sealed", reason="invalid_request")
            event = self._append_and_apply(
                EventKind.OPERATION_SEALED,
                {
                    "operation_id": operation_id,
                    "task_id": op.task_id,
                    "attempt_id": attempt_id,
                    "sender": sender,
                },
            )
            return event.seq

    def record_stop_readback(
        self,
        *,
        operation_id: str,
        attempt_id: str,
        sender: str,
        result: str,
        acl_policy: AclPolicy | None,
        authenticated: bool,
    ) -> int:
        """Record a stop read-back: closing results use the reserved slot, unread uses shared."""
        _require_non_empty(result, "result")
        with self._lock:
            op, attempt = self._get_attempt(operation_id, attempt_id)
            _require_writer(
                op=op,
                sender=sender,
                permission=OPERATION_SEAL,
                acl_policy=acl_policy,
                authenticated=authenticated,
            )
            if result in CLOSING_READBACK_RESULTS and not attempt.used_closing_readback:
                bucket = "reserved_closing_readback"
            elif result == "unread" and op.shared_used < self._shared_limit:
                bucket = "shared"
            else:
                raise SettlementError("readback capacity exhausted", reason="capacity_exhausted")
            event = self._append_and_apply(
                EventKind.OPERATION_STOP_READBACK,
                {
                    "operation_id": operation_id,
                    "task_id": op.task_id,
                    "attempt_id": attempt_id,
                    "sender": sender,
                    "result": result,
                    "bucket": bucket,
                },
            )
            return event.seq

    def record_observation(
        self,
        *,
        operation_id: str,
        attempt_id: str,
        sender: str,
        effect: str,
        result: str,
        acl_policy: AclPolicy | None,
        authenticated: bool,
    ) -> ObservationRecord:
        """Record an independent non-actor observation using the 7-pair disposition rule."""
        disposition = classify_observation(effect, result)
        with self._lock:
            op, attempt = self._get_attempt(operation_id, attempt_id)
            _require_writer(
                op=op,
                sender=sender,
                permission=OPERATION_EVIDENCE,
                acl_policy=acl_policy,
                authenticated=authenticated,
                actors=self._attempts.operation_actors(operation_id),
            )
            bucket = self._select_observation_bucket(op, attempt, disposition)
            self._append_and_apply(
                EventKind.OPERATION_VERIFIED,
                {
                    "schema": SCHEMA_V2,
                    "operation_id": operation_id,
                    "task_id": op.task_id,
                    "attempt_id": attempt_id,
                    "sender": sender,
                    "effect": effect,
                    "result": result,
                    "disposition": disposition,
                    "bucket": bucket,
                },
            )
            return attempt.observations[-1]

    def _select_observation_bucket(
        self, op: _OperationState, attempt: _AttemptState, disposition: str
    ) -> str:
        """Choose reserved or shared capacity bucket, failing closed on refused contradiction."""
        if disposition == DISPOSITION_POSITIVE and not attempt.used_closing_observation:
            return "reserved_closing_observation"
        if disposition == DISPOSITION_CONTRADICTION and not attempt.used_first_contradiction:
            return "reserved_first_contradiction"
        if op.shared_used < self._shared_limit:
            return "shared"
        if disposition == DISPOSITION_CONTRADICTION:
            self._record_capacity_refusal_locked(
                op, attempt, refused_update_kind="contradiction", detail="shared pool exhausted"
            )
        raise SettlementError("observation capacity exhausted", reason="capacity_exhausted")

    def record_admission(
        self,
        *,
        operation_id: str,
        attempt_id: str,
        sender: str,
        verdict: str,
        observation_seq: int,
        parent_generation: int,
        expected_admission_head: int,
        current_parent_generation: int,
        acl_policy: AclPolicy | None,
        authenticated: bool,
    ) -> AdmissionRecord:
        """Atomically compare-and-append an admission verdict or single correction."""
        if verdict not in ADMISSION_VERDICTS:
            raise SettlementError("unknown admission verdict", reason="invalid_request")
        _require_positive_int(observation_seq, "observation_seq")
        _require_positive_int(parent_generation, "parent_generation")
        _require_positive_int(current_parent_generation, "current_parent_generation")
        if isinstance(expected_admission_head, bool) or expected_admission_head < 0:
            raise SettlementError(
                "expected_admission_head must be non-negative", reason="invalid_request"
            )
        with self._lock:
            op, attempt = self._get_attempt(operation_id, attempt_id)
            _require_writer(
                op=op,
                sender=sender,
                permission=OPERATION_ADMIT,
                acl_policy=acl_policy,
                authenticated=authenticated,
                actors=self._attempts.operation_actors(operation_id),
            )
            self._validate_admission_preconditions(
                attempt=attempt,
                ended=self._attempts.attempt_ended(operation_id, attempt_id),
                verdict=verdict,
                observation_seq=observation_seq,
                parent_generation=parent_generation,
                expected_admission_head=expected_admission_head,
                current_parent_generation=current_parent_generation,
            )
            index = len(attempt.admissions)
            digest = compute_admission_digest(
                operation_id=operation_id,
                attempt_id=attempt_id,
                admission_index=index,
                verdict=verdict,
                observation_seq=observation_seq,
                parent_generation=parent_generation,
                sender=sender,
            )
            self._append_and_apply(
                EventKind.OPERATION_ADMISSION,
                {
                    "operation_id": operation_id,
                    "task_id": op.task_id,
                    "attempt_id": attempt_id,
                    "admission_index": index,
                    "verdict": verdict,
                    "observation_seq": observation_seq,
                    "parent_generation": parent_generation,
                    "sender": sender,
                    "admission_sha256": digest,
                },
            )
            return attempt.admissions[-1]

    def _validate_admission_preconditions(
        self,
        *,
        attempt: _AttemptState,
        ended: bool,
        verdict: str,
        observation_seq: int,
        parent_generation: int,
        expected_admission_head: int,
        current_parent_generation: int,
    ) -> None:
        """Enforce a named end, compare-and-append, verdict alignment, and 1-correction cap."""
        if not ended:
            raise SettlementError("attempt must end before admission", reason="attempt_not_ended")
        if not attempt.end_named:
            raise SettlementError(
                "the row that ended the attempt does not name it", reason="attempt_end_unnamed"
            )
        if not attempt.observations:
            raise SettlementError("no observation recorded for attempt", reason="stale_state")
        latest_obs = attempt.observations[-1]
        if (
            observation_seq != latest_obs.seq
            or parent_generation != current_parent_generation
            or expected_admission_head != len(attempt.admissions)
        ):
            raise SettlementError("compare-and-append state mismatch", reason="stale_state")
        expected_verdict = {
            DISPOSITION_POSITIVE: VERDICT_ADMITTED,
            DISPOSITION_CONTRADICTION: VERDICT_REFUSED,
        }.get(latest_obs.disposition)
        if expected_verdict != verdict:
            raise SettlementError(
                "verdict does not match decisive observation disposition",
                reason="observation_not_decisive",
            )
        if attempt.admissions:
            if len(attempt.admissions) >= MAX_ADMISSIONS_PER_ATTEMPT:
                raise SettlementError(
                    "attempt correction limit reached", reason="correction_limit_reached"
                )
            previous = attempt.admissions[-1]
            if previous.verdict == verdict:
                raise SettlementError(
                    "verdict duplicates current admission", reason="redundant_verdict"
                )

    def record_custody(
        self,
        *,
        operation_id: str,
        attempt_id: str,
        sender: str,
        admission_sha256: str,
        candidate_id: str,
        acl_policy: AclPolicy | None,
        authenticated: bool,
    ) -> tuple[CustodyRecord, bool]:
        """Record retained custody bound to the exact current admitted row digest."""
        _require_hex64(admission_sha256, "admission_sha256")
        _require_non_empty(candidate_id, "candidate_id")
        submission_id = f"{operation_id}:{attempt_id}"
        with self._lock:
            op, attempt = self._get_attempt(operation_id, attempt_id)
            _require_writer(
                op=op,
                sender=sender,
                permission=OPERATION_CUSTODY,
                acl_policy=acl_policy,
                authenticated=authenticated,
                actors=self._attempts.operation_actors(operation_id),
            )
            if attempt.custody_rows:
                first = attempt.custody_rows[0]
                if (
                    len(attempt.custody_rows) == 1
                    and first.admission_sha256 == admission_sha256
                    and first.candidate_id == candidate_id
                ):
                    return first, False
                raise SettlementError(
                    "custody already recorded for attempt", reason="custody_already_recorded"
                )
            if not attempt.admissions or attempt.admissions[-1].verdict != VERDICT_ADMITTED:
                raise SettlementError(
                    "attempt has no current admitted row", reason="no_admitted_row"
                )
            if attempt.admissions[-1].admission_sha256 != admission_sha256:
                raise SettlementError(
                    "admission digest mismatch", reason="admission_digest_mismatch"
                )
            self._append_and_apply(
                EventKind.OPERATION_CUSTODY,
                {
                    "operation_id": operation_id,
                    "task_id": op.task_id,
                    "attempt_id": attempt_id,
                    "submission_id": submission_id,
                    "disposition": CUSTODY_RETAINED,
                    "admission_sha256": admission_sha256,
                    "candidate_id": candidate_id,
                    "sender": sender,
                    "reason": "",
                },
            )
            return attempt.custody_rows[-1], True

    def withdraw_custody(
        self,
        *,
        operation_id: str,
        attempt_id: str,
        sender: str,
        admission_sha256: str,
        reason: str,
        acl_policy: AclPolicy | None,
        authenticated: bool,
    ) -> tuple[CustodyRecord, bool]:
        """Withdraw retained custody for an attempt using its reserved withdrawal slot."""
        _require_hex64(admission_sha256, "admission_sha256")
        _require_non_empty(reason, "reason")
        with self._lock:
            op, attempt = self._get_attempt(operation_id, attempt_id)
            _require_writer(
                op=op,
                sender=sender,
                permission=OPERATION_CUSTODY,
                acl_policy=acl_policy,
                authenticated=authenticated,
                actors=self._attempts.operation_actors(operation_id),
            )
            if not attempt.custody_rows:
                raise SettlementError(
                    "no retained custody to withdraw", reason="no_retained_custody"
                )
            retained = attempt.custody_rows[0]
            if retained.admission_sha256 != admission_sha256:
                raise SettlementError(
                    "admission digest mismatch", reason="admission_digest_mismatch"
                )
            if attempt.custody_rows[-1].disposition == CUSTODY_WITHDRAWN:
                return attempt.custody_rows[-1], False
            self._append_and_apply(
                EventKind.OPERATION_CUSTODY,
                {
                    "operation_id": operation_id,
                    "task_id": op.task_id,
                    "attempt_id": attempt_id,
                    "submission_id": retained.submission_id,
                    "disposition": CUSTODY_WITHDRAWN,
                    "admission_sha256": admission_sha256,
                    "candidate_id": retained.candidate_id,
                    "sender": sender,
                    "reason": reason,
                },
            )
            return attempt.custody_rows[-1], True

    def record_policy_invalidation(
        self,
        *,
        operation_id: str,
        attempt_id: str,
        sender: str,
        admission_sha256: str,
        governing_generation: int,
        acl_policy: AclPolicy | None,
        authenticated: bool,
    ) -> tuple[FailClosedRecord, bool]:
        """Retroactively invalidate an admitted row under a strictly later generation."""
        _require_hex64(admission_sha256, "admission_sha256")
        _require_positive_int(governing_generation, "governing_generation")
        with self._lock:
            op, attempt = self._get_attempt(operation_id, attempt_id)
            _require_writer(
                op=op,
                sender=sender,
                permission=OPERATION_ADMIT,
                acl_policy=acl_policy,
                authenticated=authenticated,
                actors=self._attempts.operation_actors(operation_id),
            )
            admitted = _find_admitted_row(attempt)
            if admitted is None:
                raise SettlementError("attempt has no admitted row", reason="no_admitted_row")
            if admitted.admission_sha256 != admission_sha256:
                raise SettlementError(
                    "admission digest mismatch", reason="admission_digest_mismatch"
                )
            if governing_generation <= admitted.parent_generation:
                raise SettlementError(
                    "governing generation must be strictly later than admission parent",
                    reason="generation_not_later",
                )
            if attempt.fail_closed is not None:
                return attempt.fail_closed, False
            event = self._append_and_apply(
                EventKind.OPERATION_FAIL_CLOSED,
                {
                    "operation_id": operation_id,
                    "task_id": op.task_id,
                    "attempt_id": attempt_id,
                    "reason": REASON_POLICY_INVALIDATED,
                    "sender": sender,
                    "admission_sha256": admission_sha256,
                    "governing_generation": governing_generation,
                    "refused_update_kind": "",
                    "detail": "",
                },
            )
            record = FailClosedRecord(
                seq=event.seq,
                operation_id=operation_id,
                attempt_id=attempt_id,
                reason=REASON_POLICY_INVALIDATED,
                sender=sender,
                admission_sha256=admission_sha256,
                governing_generation=governing_generation,
            )
            return record, True

    def record_capacity_refusal(
        self,
        *,
        operation_id: str,
        attempt_id: str,
        refused_update_kind: str,
        detail: str = "",
    ) -> tuple[FailClosedRecord, bool]:
        """Record a hub-authored fail-closed marker in the attempt's shared slot."""
        _require_non_empty(refused_update_kind, "refused_update_kind")
        with self._lock:
            op, attempt = self._get_attempt(operation_id, attempt_id)
            return self._record_capacity_refusal_locked(
                op, attempt, refused_update_kind=refused_update_kind, detail=detail
            )

    def _record_capacity_refusal_locked(
        self,
        op: _OperationState,
        attempt: _AttemptState,
        *,
        refused_update_kind: str,
        detail: str,
    ) -> tuple[FailClosedRecord, bool]:
        if attempt.fail_closed is not None:
            return attempt.fail_closed, False
        event = self._append_and_apply(
            EventKind.OPERATION_FAIL_CLOSED,
            {
                "operation_id": op.operation_id,
                "task_id": op.task_id,
                "attempt_id": attempt.attempt_id,
                "reason": REASON_CAPACITY_REFUSAL,
                "sender": "",
                "admission_sha256": "",
                "governing_generation": None,
                "refused_update_kind": refused_update_kind,
                "detail": detail,
            },
        )
        record = FailClosedRecord(
            seq=event.seq,
            operation_id=op.operation_id,
            attempt_id=attempt.attempt_id,
            reason=REASON_CAPACITY_REFUSAL,
            sender="",
            refused_update_kind=refused_update_kind,
            detail=detail,
        )
        return record, True

    def settlement_status(self, operation_id: str, attempt_id: str) -> SettlementStatus:
        """Return replay-derived settlement eligibility for one attempt."""
        with self._lock:
            _, attempt = self._get_attempt(operation_id, attempt_id)
            return _evaluate_attempt_status(operation_id, attempt)

    def operation_eligible(self, operation_id: str) -> bool:
        """Return whether any attempt of ``operation_id`` currently satisfies settlement."""
        with self._lock:
            op = self._get_operation(operation_id)
            return any(
                _evaluate_attempt_status(operation_id, attempt).eligible
                for attempt in op.attempts.values()
            )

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

    def capacity_snapshot(self, operation_id: str) -> CapacitySnapshot:
        """Return exact shared, reserved, and total durable row counts for ``operation_id``."""
        with self._lock:
            op = self._get_operation(operation_id)
            reserved = sum(a.reserved_count() for a in op.attempts.values())
            bound = self._shared_limit + RESERVED_ROWS_PER_ATTEMPT * self._max_attempts
            return CapacitySnapshot(
                operation_id=operation_id,
                shared_used=op.shared_used,
                shared_limit=self._shared_limit,
                attempts_opened=self._attempts.attempt_count(operation_id),
                max_attempts=self._max_attempts,
                reserved_used=reserved,
                total_rows=op.shared_used + reserved,
                total_bound=bound,
            )

    def _apply_event(self, event: StoredEvent) -> None:
        """Fold one durable event, first into the attempt ledger, then into settlement state."""
        op_id = _str_field(event.payload, "operation_id")
        attempt_id = _str_field(event.payload, "attempt_id")
        was_ended = self._attempts.attempt_ended(op_id, attempt_id)
        self._attempts.apply_event(event)
        op, attempt = self._tracked(op_id, attempt_id)
        if op is None or attempt is None:
            return
        if not was_ended and self._attempts.attempt_ended(op_id, attempt_id):
            attempt.end_named = True
        fold = self._folds.get(event.kind)
        if fold is not None:
            fold(op, attempt, event)

    def _tracked(
        self, op_id: str, attempt_id: str
    ) -> tuple[_OperationState | None, _AttemptState | None]:
        """Return what settlement keeps about an operation and an attempt the hub has."""
        fact = self._attempts.operation(op_id)
        if fact is None:
            return None, None
        op = self._operations.setdefault(op_id, _OperationState(op_id, fact.task_id))
        executor = self._attempts.executor_of(op_id, attempt_id)
        if executor is None or _HEX32.fullmatch(attempt_id) is None:
            return op, None
        return op, op.attempts.setdefault(attempt_id, _AttemptState(attempt_id, executor))

    def _apply_outcome(
        self, op: _OperationState, attempt: _AttemptState, event: StoredEvent
    ) -> None:
        if _str_field(event.payload, "sender") != attempt.executor:
            return
        terminal = _str_field(event.payload, "state") in TERMINAL_OUTCOME_STATES
        if terminal and not attempt.used_terminal_outcome:
            attempt.used_terminal_outcome = True
            return
        op.shared_used += 1

    def _apply_seal(
        self, _op: _OperationState, attempt: _AttemptState, _event: StoredEvent
    ) -> None:
        attempt.used_seal = True

    def _apply_readback(
        self, op: _OperationState, attempt: _AttemptState, event: StoredEvent
    ) -> None:
        result = _str_field(event.payload, "result")
        if result in CLOSING_READBACK_RESULTS and not attempt.used_closing_readback:
            attempt.used_closing_readback = True
            return
        op.shared_used += 1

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
        if disposition == DISPOSITION_POSITIVE and not attempt.used_closing_observation:
            attempt.used_closing_observation = True
            bucket = "reserved_closing_observation"
        elif disposition == DISPOSITION_CONTRADICTION and not attempt.used_first_contradiction:
            attempt.used_first_contradiction = True
            bucket = "reserved_first_contradiction"
        else:
            op.shared_used += 1
            bucket = "shared"
        attempt.observations.append(
            ObservationRecord(
                seq=event.seq,
                operation_id=op.operation_id,
                attempt_id=attempt.attempt_id,
                sender=sender,
                effect=effect,
                result=result,
                disposition=disposition,
                bucket=bucket,
            )
        )

    def _apply_admission(
        self, op: _OperationState, attempt: _AttemptState, event: StoredEvent
    ) -> None:
        verdict = _str_field(event.payload, "verdict")
        sender = _str_field(event.payload, "sender")
        obs_seq = _int_field(event.payload, "observation_seq")
        parent_gen = _int_field(event.payload, "parent_generation")
        adm_idx = _int_field(event.payload, "admission_index")
        stored_digest = _str_field(event.payload, "admission_sha256")
        if (
            not attempt.end_named
            or verdict not in ADMISSION_VERDICTS
            or not sender
            or obs_seq is None
            or parent_gen is None
            or adm_idx is None
            or adm_idx != len(attempt.admissions)
            or len(attempt.admissions) >= MAX_ADMISSIONS_PER_ATTEMPT
        ):
            return
        expected_digest = compute_admission_digest(
            operation_id=op.operation_id,
            attempt_id=attempt.attempt_id,
            admission_index=adm_idx,
            verdict=verdict,
            observation_seq=obs_seq,
            parent_generation=parent_gen,
            sender=sender,
        )
        if stored_digest != expected_digest:
            return
        attempt.admissions.append(
            AdmissionRecord(
                seq=event.seq,
                operation_id=op.operation_id,
                attempt_id=attempt.attempt_id,
                admission_index=adm_idx,
                verdict=verdict,
                observation_seq=obs_seq,
                parent_generation=parent_gen,
                sender=sender,
                admission_sha256=expected_digest,
            )
        )

    def _apply_custody(
        self, op: _OperationState, attempt: _AttemptState, event: StoredEvent
    ) -> None:
        disposition = _str_field(event.payload, "disposition")
        digest = _str_field(event.payload, "admission_sha256")
        candidate_id = _str_field(event.payload, "candidate_id")
        sender = _str_field(event.payload, "sender")
        submission_id = _str_field(event.payload, "submission_id")
        if (
            disposition not in CUSTODY_DISPOSITIONS
            or not _HEX64.fullmatch(digest)
            or not candidate_id
            or not sender
            or submission_id != f"{op.operation_id}:{attempt.attempt_id}"
        ):
            return
        attempt.custody_rows.append(
            CustodyRecord(
                seq=event.seq,
                operation_id=op.operation_id,
                attempt_id=attempt.attempt_id,
                submission_id=submission_id,
                disposition=disposition,
                admission_sha256=digest,
                candidate_id=candidate_id,
                sender=sender,
                reason=_str_field(event.payload, "reason"),
            )
        )

    def _apply_fail_closed(
        self, op: _OperationState, attempt: _AttemptState, event: StoredEvent
    ) -> None:
        if attempt.fail_closed is not None:
            return
        reason = _str_field(event.payload, "reason")
        if reason not in FAIL_CLOSED_REASONS:
            return
        attempt.fail_closed = FailClosedRecord(
            seq=event.seq,
            operation_id=op.operation_id,
            attempt_id=attempt.attempt_id,
            reason=reason,
            sender=_str_field(event.payload, "sender"),
            admission_sha256=_str_field(event.payload, "admission_sha256"),
            governing_generation=_int_field(event.payload, "governing_generation"),
            refused_update_kind=_str_field(event.payload, "refused_update_kind"),
            detail=_str_field(event.payload, "detail"),
        )
