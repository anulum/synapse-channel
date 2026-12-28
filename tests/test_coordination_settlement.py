# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the settlement ledger against journals with right and wrong rows
"""The settlement ledger counts the rows that a hub can have written, and no others.

The journal here is a real store. The rows of the attempt have the form that the hub
writes; ``test_hub_operation_settlement`` holds the settlement rows against a running
hub. A row that the ledger decides is appended as the hub appends it. A wrong row is
a right one with one thing changed.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest

from synapse_channel.core.acl import (
    OPERATION_ADMIT,
    OPERATION_CUSTODY,
    PERMISSIONS,
    AclPolicy,
    AclRule,
)
from synapse_channel.core.attempt_markers import AttemptMarker
from synapse_channel.core.coordination_settlement import (
    CUSTODY_RETAINED,
    DISPOSITION_CONTRADICTION,
    DISPOSITION_POSITIVE,
    DISPOSITION_SUSPENSION,
    MAX_SETTLEMENT_ROWS_PER_ATTEMPT,
    REASON_CAPACITY_REFUSAL,
    REASON_POLICY_INVALIDATED,
    CoordinationSettlementLedger,
    CustodyRecord,
    FailClosedRecord,
    SettlementError,
    SettlementRow,
    SettlementStatus,
    classify_observation,
    compute_admission_digest,
)
from synapse_channel.core.event_description import EventWords, describe_event
from synapse_channel.core.journal import EventKind
from synapse_channel.core.operation_attempt_ledger import STATE_CLOSED, STATE_NONE
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.result_verification_record import SCHEMA_V2
from synapse_channel.core.settlement_requests import (
    VERDICT_ADMITTED,
    VERDICT_REFUSED,
    AdmissionRequest,
    CustodyRequest,
    WithdrawalRequest,
)
from synapse_channel.dashboard_store_feeds import build_receipts_feed

ATTEMPT = "a" * 32
OTHER_ATTEMPT = "b" * 32
TASK = "TASK-1"
OPERATION = "op-settle-1"
DECLARER = "PROJ/worker"
EXECUTOR = "PROJ/executor"
OBSERVER = "OBS/verifier"
ADMITTER = "ADM/reviewer"
CUSTODIAN = "CUST/keeper"
RECOVERY = "PROJ/recovery"
INTENT = "e" * 64
GRANTS = AclPolicy(
    [
        AclRule(OPERATION_ADMIT, "claim", "TASK-*", "ADM", "the reviewer admits"),
        AclRule(OPERATION_ADMIT, "claim", "TASK-*", "PROJ", "the project of the actors too"),
        AclRule(OPERATION_CUSTODY, "claim", "TASK-*", "CUST", "the keeper retains"),
    ]
)


@dataclass
class Journal:
    """A journal with one ended attempt, and the ledger that reads it."""

    store: EventStore
    ledger: CoordinationSettlementLedger

    def append(self, kind: str, payload: Mapping[str, Any]) -> int:
        """Append one row about the operation and return its place."""
        return self.store.append(kind, {"operation_id": OPERATION, **payload}, durable=True)

    def begin(self, *, rules: str = "prose-rules:2026-11-12T06:16:35Z", ended: bool = True) -> None:
        """Declare the operation, open the attempt and let its executor end it."""
        self.append(
            EventKind.OPERATION_DECLARED,
            {
                "task_id": TASK,
                "sender": DECLARER,
                "recorded_at": time.time(),
                "effect": "file",
                "intent": {"rule_generation": rules, "deadline": int(time.time()) + 600},
                "intent_sha256": INTENT,
            },
        )
        self.open(ATTEMPT)
        if ended:
            self.end(ATTEMPT)

    def open(self, attempt: str) -> None:
        """Append the answer that opened ``attempt``."""
        fields = {"attempt_id": attempt, "answer": "approved_fresh", "approval_seq": 1}
        self.append(EventKind.OPERATION_ATTEMPT_ANSWERED, {**fields, "sender": EXECUTOR})

    def end(self, attempt: str) -> None:
        """Append the outcome with which the executor ended ``attempt``."""
        fields = {"attempt_id": attempt, "state": "confirmed_done", "external_effect": "observed"}
        self.append(EventKind.OPERATION_OUTCOME, {**fields, "sender": EXECUTOR})

    def observe(self, effect: str, result: str, **changes: Any) -> int:
        """Append one verification that names the attempt."""
        fields = {"schema": SCHEMA_V2, "attempt_id": ATTEMPT, "sender": OBSERVER}
        return self.append(
            EventKind.OPERATION_VERIFIED,
            {**fields, "effect": effect, "result": result, **changes},
        )

    def disagree(self, effect: str = "observed", result: str = "not_verified") -> int:
        """Append the verification of an older checker, which names no attempt."""
        fields = {"sender": OBSERVER, "effect": effect, "result": result}
        return self.append(EventKind.OPERATION_VERIFIED, fields)

    def stop(self) -> int:
        """Append the stop that lists the attempt, and return its place."""
        listed = [{"operation_id": OPERATION, "attempt_id": ATTEMPT}]
        return self.append(EventKind.OPERATION_STOPPED, {"scope": "project:PROJ", "listed": listed})

    def read_seal(self, stop: int) -> int:
        """Append the kept read-back that found the marker of a sealed attempt."""
        marker = AttemptMarker(OPERATION, ATTEMPT, INTENT)
        return self.append(
            EventKind.OPERATION_STOP_READBACK,
            {
                "sender": RECOVERY,
                "stop_seq": stop,
                "attempt_id": ATTEMPT,
                "result": "sealed",
                "marker_ref": marker.ref,
                "object_format": "sha1",
                "marker_object": marker.objects("sha1").sealed,
            },
        )

    def keep(self, row: object) -> int:
        """Commit a decided row, as the hub does, and read it back."""
        assert isinstance(row, SettlementRow), row
        seq = self.store.append(row.kind, row.payload, durable=True)
        self.ledger.catch_up()
        return seq

    def admission(self, **changes: Any) -> AdmissionRequest:
        """Return the request that admits the attempt as the journal stands now."""
        self.ledger.catch_up()
        status = self.ledger.settlement_status(OPERATION, ATTEMPT)
        request = AdmissionRequest(
            task_id=TASK,
            operation_id=OPERATION,
            attempt_id=ATTEMPT,
            observation_seq=status.latest_observation_seq or 1,
            admission_index=status.admission_count,
            parent_generation=0,
            verdict=VERDICT_ADMITTED,
            reason="",
            evidence_bundle_sha256="5" * 64,
            statement_sha256="6" * 64,
            idem_key="k",
        )
        return replace(request, **changes)

    def admit(self, **changes: Any) -> str:
        """Commit an admission and return its digest."""
        request = self.admission(**changes)
        row = self.ledger.admission_row(request, sender=ADMITTER, acl_policy=GRANTS)
        self.keep(row)
        return str(row.payload["admission_sha256"])

    def retain(self, digest: str) -> None:
        """Commit the custody of the result that ``digest`` admitted."""
        self.keep(self.ledger.custody_row(custody(digest), sender=CUSTODIAN, acl_policy=GRANTS))

    def status(self) -> SettlementStatus:
        """Return the status, after proving that a fresh reading gives the same one."""
        self.ledger.catch_up()
        now = self.ledger.settlement_status(OPERATION, ATTEMPT)
        fresh = CoordinationSettlementLedger(self.store)
        assert fresh.settlement_status(OPERATION, ATTEMPT) == now
        return now

    def withdraw(self, digest: str, reason: str) -> SettlementRow | CustodyRecord:
        """Decide the withdrawal of the custody that names ``digest``."""
        request = WithdrawalRequest(TASK, OPERATION, ATTEMPT, digest, reason, "k")
        return self.ledger.withdrawal_row(request, sender=CUSTODIAN, acl_policy=GRANTS)

    def invalidate(
        self, digest: str, *, generation: int = 1, sender: str = ADMITTER
    ) -> SettlementRow | FailClosedRecord:
        """Decide that later rules no longer admit the attempt."""
        return self.ledger.invalidation_row(
            operation_id=OPERATION,
            attempt_id=ATTEMPT,
            sender=sender,
            admission_sha256=digest,
            governing_generation=generation,
            acl_policy=GRANTS,
        )

    def lose(self) -> SettlementRow | None:
        """Decide that the hub had to refuse a contradiction."""
        return self.ledger.capacity_refusal_row(
            operation_id=OPERATION,
            attempt_id=ATTEMPT,
            refused_update_kind=DISPOSITION_CONTRADICTION,
            detail="private diagnostic",
        )


def refusal(decide: Callable[..., object], *given: Any, **named: Any) -> str:
    """Return the reason with which a decision is refused."""
    with pytest.raises(SettlementError) as refused:
        decide(*given, **named)
    return refused.value.reason


def custody(digest: str) -> CustodyRequest:
    """Return the request that retains the result admitted by ``digest``."""
    return CustodyRequest(
        task_id=TASK,
        operation_id=OPERATION,
        attempt_id=ATTEMPT,
        admission_sha256=digest,
        candidate_id="commit:" + "1" * 40,
        custody_id="result-" + "2" * 32,
        manifest_sha256="3" * 64,
        request_sha256="4" * 64,
        idem_key="k",
    )


@pytest.fixture
def journal(tmp_path: Path) -> Iterator[Journal]:
    """Yield a journal whose attempt has ended and was verified by nobody yet."""
    store = EventStore(tmp_path / "journal.db")
    made = Journal(store, CoordinationSettlementLedger(store))
    made.begin()
    yield made
    store.close()


@pytest.fixture
def settled(journal: Journal) -> Journal:
    """Return the journal with the attempt observed, admitted and retained."""
    journal.observe("observed", "verified")
    journal.retain(journal.admit())
    assert journal.status().reason == "eligible"
    return journal


def test_acl_permissions_and_event_descriptions() -> None:
    assert OPERATION_ADMIT in PERMISSIONS
    assert OPERATION_CUSTODY in PERMISSIONS
    assert describe_event(
        EventKind.OPERATION_ADMISSION,
        {"sender": "ADM/r", "operation_id": OPERATION, "verdict": VERDICT_ADMITTED},
    ) == EventWords("ADM/r", f"operation {OPERATION} admission: admitted")
    assert describe_event(
        EventKind.OPERATION_CUSTODY,
        {"sender": "CUST/b", "operation_id": OPERATION, "disposition": CUSTODY_RETAINED},
    ) == EventWords("CUST/b", f"operation {OPERATION} custody: retained")
    assert describe_event(
        EventKind.OPERATION_FAIL_CLOSED,
        {"sender": "ADM/r", "operation_id": OPERATION, "reason": REASON_POLICY_INVALIDATED},
    ) == EventWords("ADM/r", f"operation {OPERATION} fail-closed: policy_invalidated")


def test_classify_observation_all_nine_pairs_and_invalid_tokens() -> None:
    expected = {
        ("observed", "verified"): DISPOSITION_POSITIVE,
        ("observed", "not_verified"): DISPOSITION_CONTRADICTION,
        ("observed", "not_checked"): DISPOSITION_SUSPENSION,
        ("absent", "not_verified"): DISPOSITION_CONTRADICTION,
        ("absent", "not_checked"): DISPOSITION_CONTRADICTION,
        ("unknown", "not_verified"): DISPOSITION_SUSPENSION,
        ("unknown", "not_checked"): DISPOSITION_SUSPENSION,
    }
    for (effect, result), disposition in expected.items():
        assert classify_observation(effect, result) == disposition

    for bad_effect, bad_result in (
        ("absent", "verified"),
        ("unknown", "verified"),
        ("bogus", "not_checked"),
        ("observed", "bogus"),
    ):
        with pytest.raises(SettlementError) as exc:
            classify_observation(bad_effect, bad_result)
        assert exc.value.reason == "invalid_observation"


def test_a_suspension_lifts_and_a_contradiction_never_does(settled: Journal) -> None:
    """An unclear observation can be cleared; a contradiction stays against the attempt."""
    settled.observe("unknown", "not_verified")
    assert settled.status().reason == "observation_suspended"
    settled.observe("observed", "verified")
    assert settled.status().reason == "eligible"
    assert refusal(settled.admit) == "redundant_verdict"
    settled.observe("observed", "not_verified")
    assert settled.status().reason == "contradiction_disqualified"
    settled.observe("observed", "verified")
    assert settled.status().reason == "contradiction_disqualified"
    assert settled.ledger.operation_eligible(OPERATION) is False


@pytest.mark.parametrize("source", ["the marker of a seal", "an observation without a name"])
def test_a_contradiction_that_the_hub_keeps_elsewhere_ends_the_eligibility(
    journal: Journal, source: str
) -> None:
    """The settlement asks the attempt ledger, which also hears markers and older checkers."""
    stop = journal.stop()
    journal.observe("observed", "verified")
    journal.retain(journal.admit())
    assert journal.status().reason == "eligible"
    if source == "the marker of a seal":
        journal.read_seal(stop)
    else:
        journal.disagree()
    assert journal.status().reason == "contradiction_disqualified"
    journal.observe("observed", "verified")
    assert journal.status().reason == "contradiction_disqualified"
    assert journal.ledger.operation_eligible(OPERATION) is False


@pytest.mark.parametrize("result", ["not_verified", "not_checked"])
def test_an_absent_effect_without_a_name_ends_the_eligibility(
    settled: Journal, result: str
) -> None:
    """Both pairs are a contradiction, with the name of an attempt and without one."""
    assert settled.status().reason == "eligible"
    settled.disagree("absent", result)
    assert settled.status().reason == "contradiction_disqualified"
    settled.ledger.reload()
    assert settled.status().reason == "contradiction_disqualified"


def test_an_unclear_effect_without_a_name_and_a_verdict_changes_nothing(settled: Journal) -> None:
    """An older checker that saw nothing and checked nothing says nothing."""
    settled.disagree("unknown", "not_checked")
    assert settled.status().reason == "eligible"


def test_only_the_latest_contradiction_decides(journal: Journal) -> None:
    """One before the admitted observation is judged with it; one after it is not."""
    journal.observe("observed", "verified")
    journal.disagree()
    journal.observe("observed", "verified")
    journal.retain(journal.admit())
    assert journal.status().reason == "eligible"
    journal.disagree()
    assert journal.status().reason == "contradiction_disqualified"


def test_a_contradiction_of_another_attempt_changes_nothing(settled: Journal) -> None:
    """The executor of a second attempt first says that it did nothing, then that it did."""
    before = settled.status()
    settled.open(OTHER_ATTEMPT)
    marker = AttemptMarker(OPERATION, OTHER_ATTEMPT, INTENT).objects("sha1")
    for effect in (marker.sealed, marker.applied):
        settled.observe(
            "observed",
            "not_checked",
            attempt_id=OTHER_ATTEMPT,
            evidence={"attempt_id": OTHER_ATTEMPT, "marker_object": effect},
        )
    settled.append(EventKind.OPERATION_SEALED, {"sender": RECOVERY, "attempt_id": OTHER_ATTEMPT})
    assert settled.status() == before


def test_a_contradiction_counts_when_another_attempt_closed_the_operation(
    journal: Journal,
) -> None:
    """The attempt ledger keeps none here, so the settlement reads the observation itself."""
    journal.open(OTHER_ATTEMPT)
    journal.end(OTHER_ATTEMPT)
    journal.observe("observed", "verified", attempt_id=OTHER_ATTEMPT)
    journal.observe("observed", "verified")
    journal.retain(journal.admit())
    assert journal.status().reason == "eligible"
    journal.observe("observed", "not_verified")
    journal.observe("observed", "verified")
    assert journal.status().reason == "contradiction_disqualified"
    assert journal.ledger.operation_eligible(OPERATION) is False


def test_an_observation_against_the_marker_of_the_hub_makes_nothing_eligible(
    tmp_path: Path,
) -> None:
    """The attempt was sealed before its effect, and a checker says that the effect is there."""
    store = EventStore(tmp_path / "sealed.db")
    try:
        made = Journal(store, CoordinationSettlementLedger(store))
        made.begin(ended=False)
        made.read_seal(made.stop())
        made.observe("observed", "verified")
        made.retain(made.admit())
        assert made.status().reason == "contradiction_disqualified"
    finally:
        store.close()


def test_the_status_names_what_is_missing_at_every_step(journal: Journal) -> None:
    """Follow the reasons from an ended attempt to a withdrawn custody."""
    assert journal.status().reason == "not_admitted"
    assert refusal(journal.admit) == "stale_state"
    journal.observe("observed", "verified")
    digest = journal.admit()
    assert journal.status().reason == "no_matching_custody"
    journal.retain(digest)
    assert journal.ledger.operation_eligible(OPERATION) is True
    journal.keep(journal.withdraw(digest, "moved"))
    assert journal.status().reason == "custody_withdrawn"
    kept = journal.withdraw(digest, "asked again")
    assert isinstance(kept, CustodyRecord) and kept.reason == "moved"
    assert journal.ledger.attempt_state(OPERATION, ATTEMPT) == STATE_CLOSED


def test_an_intent_under_compiled_rules_is_not_admitted(tmp_path: Path) -> None:
    """The hub reads no compiled generation, so it cannot say that such rules hold."""
    store = EventStore(tmp_path / "compiled.db")
    try:
        made = Journal(store, CoordinationSettlementLedger(store))
        made.begin(rules="sha256:" + "d" * 64)
        made.observe("observed", "verified")
        for generation in (0, 1):
            assert refusal(made.admit, parent_generation=generation) == "stale_state"
    finally:
        store.close()


def test_later_rules_invalidate_an_admission_once(settled: Journal) -> None:
    """Only a later generation, the right digest and a granted caller close the attempt."""
    digest = settled.status().admission_sha256
    assert refusal(settled.invalidate, digest, generation=0) == "generation_not_later"
    assert refusal(settled.invalidate, "f" * 64) == "admission_digest_mismatch"
    assert refusal(settled.invalidate, digest, sender=CUSTODIAN) == "not_authorised"
    assert refusal(settled.invalidate, digest, sender=EXECUTOR) == "actor_forbidden"
    assert settled.status().reason == "eligible"
    settled.keep(settled.invalidate(digest))
    assert settled.status().reason == REASON_POLICY_INVALIDATED
    kept = settled.invalidate(digest, generation=2)
    assert isinstance(kept, FailClosedRecord) and kept.governing_generation == 1
    assert settled.lose() is None


def test_a_lost_contradiction_closes_the_attempt_once(settled: Journal) -> None:
    """The first fail-closed row stands, also against a later invalidation."""
    digest = settled.status().admission_sha256
    settled.keep(settled.lose())
    assert settled.status().reason == REASON_CAPACITY_REFUSAL
    assert settled.lose() is None
    assert refusal(settled.invalidate, digest, generation=0) == "generation_not_later"
    kept = settled.invalidate(digest)
    assert isinstance(kept, FailClosedRecord) and kept.reason == REASON_CAPACITY_REFUSAL


def test_an_attempt_that_was_never_admitted_cannot_be_invalidated(journal: Journal) -> None:
    """A refused attempt has no admission that later rules could end."""
    journal.observe("absent", "not_checked")
    digest = journal.admit(verdict=VERDICT_REFUSED, reason="effect_absent")
    assert refusal(journal.invalidate, digest) == "no_admitted_row"


def test_names_that_the_journal_does_not_know_are_refused(journal: Journal) -> None:
    """Every question about an unknown operation or attempt says which one is unknown."""
    ledger = journal.ledger
    ledger.catch_up()
    assert ledger.attempt_state("op-other", ATTEMPT) == STATE_NONE
    assert refusal(ledger.settlement_status, "op-other", ATTEMPT) == "unknown_operation"
    assert refusal(ledger.settlement_status, OPERATION, OTHER_ATTEMPT) == "unknown_attempt"
    assert refusal(ledger.operation_eligible, "op-other") == "unknown_operation"


def test_an_identifier_that_ends_with_a_line_break_is_never_replayed(settled: Journal) -> None:
    """A row that names an attempt or an admission with one more character counts for nothing."""
    before = settled.status()
    settled.open(f"{OTHER_ATTEMPT}\n")
    settled.append(
        EventKind.OPERATION_CUSTODY,
        {
            "attempt_id": ATTEMPT,
            "disposition": "withdrawn",
            "admission_sha256": f"{before.admission_sha256}\n",
            "candidate_id": "commit:" + "1" * 40,
            "sender": CUSTODIAN,
            "submission_id": f"{OPERATION}:{ATTEMPT}",
        },
    )
    assert settled.status() == before
    unknown = f"{OTHER_ATTEMPT}\n"
    assert refusal(settled.ledger.settlement_status, OPERATION, unknown) == "unknown_attempt"


def test_an_observation_of_another_form_or_by_an_actor_counts_for_nothing(
    settled: Journal,
) -> None:
    """Only a verification of the second form by an independent seat changes a settlement."""
    before = settled.status()
    settled.observe("absent", "not_checked", sender=EXECUTOR)
    settled.observe("absent", "not_checked", sender="")
    settled.observe("absent", "not_checked", schema="synapse.result-verification.v1")
    settled.observe("absent", "verified")
    settled.observe("absent", "not_checked", attempt_id=OTHER_ATTEMPT)
    assert settled.status() == before


ADMISSION_CHANGES: dict[str, dict[str, Any]] = {
    "first-form": {"schema": "synapse.operation-admission.v1"},
    "no-schema": {"schema": None},
    "other-verdict": {"verdict": "accepted"},
    "no-observation": {"observation_seq": None},
    "true-is-no-number": {"parent_generation": True},
    "next-index": {"admission_index": 1},
    "other-intent": {"intent_sha256": "d" * 64},
    "reason-is-no-text": {"reason": 7},
    "other-digest": {"admission_sha256": "0" * 64},
    "by-the-executor": {"sender": EXECUTOR},
    "by-the-declarer": {"sender": DECLARER},
    "by-nobody": {"sender": ""},
    "on-another-task": {"task_id": "TASK-2"},
    "an-older-row": {"observation_seq": 1},
    "rules-that-no-hub-reads": {"parent_generation": 1},
    "admitted-with-a-reason": {"reason": "evidence_incomplete"},
    "no-digest-of-the-bundle": {"evidence_bundle_sha256": "5" * 63},
    "one-member-more": {"note": "checked by hand"},
}
"""One change each to a row that would admit the attempt."""


@pytest.mark.parametrize("change", ADMISSION_CHANGES)
def test_an_admission_row_that_no_hub_wrote_counts_for_nothing(
    journal: Journal, change: str
) -> None:
    """Change one member and make the digest right again, so that only the member is wrong."""
    journal.observe("observed", "verified")
    right = journal.ledger.admission_row(journal.admission(), sender=ADMITTER, acl_policy=GRANTS)
    wrong = {**right.payload, **ADMISSION_CHANGES[change]}
    if change != "other-digest":
        wrong["admission_sha256"] = compute_admission_digest(wrong)
    journal.append(right.kind, wrong)
    assert journal.status().reason == "not_admitted"
    journal.keep(right)
    assert journal.status().reason == "no_matching_custody"


CUSTODY_CHANGES: dict[str, dict[str, Any]] = {
    "other-disposition": {"disposition": "kept"},
    "withdrawn-first": {"disposition": "withdrawn"},
    "other-admission": {"admission_sha256": "f" * 64},
    "other-submission": {"submission_id": "op-other:1"},
    "no-sender": {"sender": ""},
    "by-the-executor": {"sender": EXECUTOR},
    "on-another-task": {"task_id": "TASK-2"},
    "a-branch-is-no-candidate": {"candidate_id": "main"},
    "one-member-more": {"note": "kept twice"},
}
"""One change each to a row that would retain the result."""


@pytest.mark.parametrize("change", CUSTODY_CHANGES)
def test_a_custody_row_that_no_hub_wrote_counts_for_nothing(journal: Journal, change: str) -> None:
    """A custody row must follow the rows before it as the hub lets it follow."""
    journal.observe("observed", "verified")
    right = journal.ledger.custody_row(
        custody(journal.admit()), sender=CUSTODIAN, acl_policy=GRANTS
    )
    assert isinstance(right, SettlementRow)
    journal.append(right.kind, {**right.payload, **CUSTODY_CHANGES[change]})
    assert journal.status().reason == "no_matching_custody"
    journal.keep(right)
    assert journal.status().reason == "eligible"
    journal.append(right.kind, right.payload)
    assert journal.status().reason == "eligible"


WITHDRAWAL_CHANGES: dict[str, dict[str, Any]] = {
    "by-the-executor": {"sender": EXECUTOR},
    "no-reason": {"reason": ""},
    "other-admission": {"admission_sha256": "f" * 64},
    "other-result": {"custody_id": "result-" + "9" * 32},
}
"""One change each to a row that would take the custody back."""


@pytest.mark.parametrize("change", WITHDRAWAL_CHANGES)
def test_a_withdrawal_row_that_no_hub_wrote_takes_nothing_back(
    settled: Journal, change: str
) -> None:
    """The result stays retained until a row follows that the hub can have written."""
    right = settled.withdraw(settled.status().admission_sha256, "moved")
    assert isinstance(right, SettlementRow)
    settled.append(right.kind, {**right.payload, **WITHDRAWAL_CHANGES[change]})
    assert settled.status().reason == "eligible"
    settled.keep(right)
    assert settled.status().reason == "custody_withdrawn"


INVALIDATION_CHANGES: dict[str, dict[str, Any]] = {
    "by-the-executor": {"sender": EXECUTOR},
    "by-nobody": {"sender": ""},
    "other-admission": {"admission_sha256": "f" * 64},
    "no-later-rules": {"governing_generation": 0},
    "true-is-no-number": {"governing_generation": True},
    "no-rules": {"governing_generation": None},
    "other-reason": {"reason": REASON_CAPACITY_REFUSAL},
}
"""One change each to a row that would end the admission under later rules."""

CAPACITY_CHANGES: dict[str, dict[str, Any]] = {
    "by-a-seat": {"sender": ADMITTER},
    "a-lost-suspension": {"refused_update_kind": DISPOSITION_SUSPENSION},
    "under-later-rules": {"governing_generation": 1},
    "other-reason": {"reason": REASON_POLICY_INVALIDATED},
}
"""One change each to a row that would close the attempt after a lost contradiction."""


def closed_by(journal: Journal, reason: str) -> SettlementRow:
    """Return the row that closes the attempt for ``reason``."""
    if reason == REASON_CAPACITY_REFUSAL:
        row: object = journal.lose()
    else:
        row = journal.invalidate(journal.status().admission_sha256)
    assert isinstance(row, SettlementRow)
    return row


@pytest.mark.parametrize(
    ("reason", "change"),
    [
        *((REASON_POLICY_INVALIDATED, name) for name in INVALIDATION_CHANGES),
        *((REASON_CAPACITY_REFUSAL, name) for name in CAPACITY_CHANGES),
    ],
)
def test_a_closing_row_that_no_hub_wrote_closes_nothing(
    settled: Journal, reason: str, change: str
) -> None:
    """The only place for such a row stays free for the one that the hub writes."""
    changes = INVALIDATION_CHANGES if reason == REASON_POLICY_INVALIDATED else CAPACITY_CHANGES
    right = closed_by(settled, reason)
    settled.append(right.kind, {**right.payload, **changes[change]})
    assert settled.status().reason == "eligible"
    settled.keep(right)
    assert settled.status().reason == reason


def test_a_lost_suspension_closes_no_attempt(settled: Journal) -> None:
    """The hub closes an attempt for a contradiction alone; it says so when asked otherwise."""
    lost = settled.ledger.capacity_refusal_row
    named = {"operation_id": OPERATION, "attempt_id": ATTEMPT, "detail": "full"}
    refused = refusal(lost, refused_update_kind=DISPOSITION_SUSPENSION, **named)
    assert refused == "invalid_request"


def test_what_was_seen_before_the_end_is_refused_and_never_admitted(tmp_path: Path) -> None:
    """The same observation carries a refusal, and one after the end carries the admission."""
    store = EventStore(tmp_path / "early.db")
    try:
        made = Journal(store, CoordinationSettlementLedger(store))
        made.begin(ended=False)
        made.observe("observed", "verified")
        assert refusal(made.admit) == "attempt_not_ended"
        made.end(ATTEMPT)
        assert refusal(made.admit) == "observation_not_decisive"
        made.admit(verdict=VERDICT_REFUSED, reason="rows_out_of_order")
        assert made.status().reason == "not_admitted"
        assert refusal(made.admit) == "observation_not_decisive"
        made.observe("observed", "verified")
        made.admit()
        assert made.status().reason == "no_matching_custody"
    finally:
        store.close()


def test_an_attempt_never_counts_more_rows_than_its_settlement_has(journal: Journal) -> None:
    """Fill every place an attempt has, then append more of each kind."""
    journal.observe("absent", "not_checked")
    journal.admit(verdict=VERDICT_REFUSED, reason="effect_absent")
    journal.observe("observed", "verified")
    digest = journal.admit()
    journal.retain(digest)
    journal.keep(journal.withdraw(digest, "moved"))
    journal.keep(journal.lose())
    kinds = (
        EventKind.OPERATION_ADMISSION,
        EventKind.OPERATION_CUSTODY,
        EventKind.OPERATION_FAIL_CLOSED,
    )
    kept = journal.store.read_since(0, kinds=kinds)
    assert len(kept) == MAX_SETTLEMENT_ROWS_PER_ATTEMPT
    full = journal.status()
    assert full.admission_count == 2
    third = {**kept[0].payload, "admission_index": 2}
    journal.append(kept[0].kind, {**third, "admission_sha256": compute_admission_digest(third)})
    for row in kept:
        journal.append(row.kind, row.payload)
    assert journal.status() == full
    assert refusal(journal.admit) == "correction_limit_reached"


def test_rows_about_nothing_known_leave_every_settlement_alone(settled: Journal) -> None:
    """Damaged and foreign rows are passed over; the reading goes on behind them."""
    before = settled.status()
    settled.store.append(EventKind.OPERATION_DECLARED, {}, durable=True)
    settled.store.append(
        EventKind.OPERATION_DECLARED, {"operation_id": "op-bad", "task_id": ""}, durable=True
    )
    second = {"task_id": "TASK-2", "sender": "X/other", "recorded_at": time.time()}
    settled.append(EventKind.OPERATION_DECLARED, second)
    settled.append(EventKind.OPERATION_OUTCOME, {"attempt_id": OTHER_ATTEMPT, "sender": EXECUTOR})
    settled.append(EventKind.OPERATION_FAIL_CLOSED, {"attempt_id": ATTEMPT, "reason": "bogus"})
    assert settled.status() == before
    settled.ledger.reload()
    assert settled.status() == before


@pytest.mark.parametrize("reason", [REASON_CAPACITY_REFUSAL, REASON_POLICY_INVALIDATED])
def test_fail_closed_receipt_exposes_only_operation_digest(settled: Journal, reason: str) -> None:
    """Both fail-closed rows give a bounded receipt of the same shape."""
    if reason == REASON_CAPACITY_REFUSAL:
        seq = settled.keep(settled.lose())
    else:
        seq = settled.keep(settled.invalidate(settled.status().admission_sha256))
    raw = build_receipts_feed(Path(settled.store.path), since=seq - 1)["receipts"]
    assert isinstance(raw, list) and len(raw) == 1
    (receipt,) = raw
    assert receipt["seq"] == seq
    assert receipt["kind"] == "operation-fail-closed"
    assert receipt["subject"] == hashlib.sha256(OPERATION.encode()).hexdigest()
    assert receipt["actor"] == ""
    assert receipt["payload"] == {"reason_code": reason}
    assert "private diagnostic" not in str(receipt) and OPERATION not in str(receipt)
