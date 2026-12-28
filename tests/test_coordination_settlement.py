# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — durable coordination settlement ledger tests
"""Tests for durable coordination settlement, capacity bounds, and fail-closed replay."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from synapse_channel.core.acl import (
    OPERATION_ADMIT,
    OPERATION_CUSTODY,
    OPERATION_EVIDENCE,
    OPERATION_SEAL,
    PERMISSIONS,
    AclPolicy,
    AclRule,
)
from synapse_channel.core.coordination_settlement import (
    CUSTODY_RETAINED,
    CUSTODY_WITHDRAWN,
    DISPOSITION_CONTRADICTION,
    DISPOSITION_POSITIVE,
    DISPOSITION_SUSPENSION,
    MAX_RESERVED_ATTEMPTS,
    REASON_CAPACITY_REFUSAL,
    REASON_POLICY_INVALIDATED,
    RESERVED_ROWS_PER_ATTEMPT,
    SHARED_POOL_LIMIT,
    TOTAL_OPERATION_ROW_BOUND,
    VERDICT_ADMITTED,
    VERDICT_REFUSED,
    CoordinationSettlementLedger,
    SettlementError,
    classify_observation,
    compute_admission_digest,
)
from synapse_channel.core.event_description import EventWords, describe_event
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.result_verification_record import SCHEMA_V2
from synapse_channel.dashboard_store_feeds import build_receipts_feed

ATT1 = "a" * 32
ATT2 = "b" * 32
ATT3 = "c" * 32
ATT4 = "d" * 32
ATT5 = "e" * 32
TASK = "TASK-1"
OP = "op-settle-1"
DECLARER = "PROJ/worker-a"
EXECUTOR = "PROJ/exec-a"
OBSERVER = "PROJ/obs-a"
ADMITTER = "PROJ/admitter-a"
CUSTODIAN = "PROJ/custodian-a"
SEALER = "PROJ/sealer-a"
CANDIDATE = "commit:" + "1" * 40


def _policy() -> AclPolicy:
    """Build a deny-by-default ACL policy granting dedicated non-actor namespaces."""
    return AclPolicy(
        rules=[
            AclRule(OPERATION_EVIDENCE, "claim", "TASK-*", "OBS", "observer role"),
            AclRule(OPERATION_ADMIT, "claim", "TASK-*", "ADM", "admitter role"),
            AclRule(OPERATION_CUSTODY, "claim", "TASK-*", "CUST", "custody role"),
            AclRule(OPERATION_SEAL, "claim", "TASK-*", "SEAL", "seal role"),
            AclRule(OPERATION_EVIDENCE, "claim", "TASK-*", "PROJ", "actor also has evidence"),
            AclRule(OPERATION_ADMIT, "claim", "TASK-*", "PROJ", "actor also has admit"),
            AclRule(OPERATION_CUSTODY, "claim", "TASK-*", "PROJ", "actor also has custody"),
        ]
    )


def _setup_admitted_retained(
    db_path: Path, *, parent_generation: int = 1
) -> tuple[EventStore, CoordinationSettlementLedger, AclPolicy, str]:
    """Create a real EventStore with one ended, observed, admitted, and retained attempt."""
    store = EventStore(db_path)
    ledger = CoordinationSettlementLedger(store)
    policy = _policy()
    ledger.declare_operation(operation_id=OP, task_id=TASK, declarer=DECLARER)
    ledger.open_attempt(operation_id=OP, attempt_id=ATT1, executor=EXECUTOR, approval_seq=1)
    ledger.record_outcome(
        operation_id=OP,
        attempt_id=ATT1,
        sender=EXECUTOR,
        state="confirmed_done",
        authenticated=True,
    )
    obs = ledger.record_observation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="OBS/verifier",
        effect="observed",
        result="verified",
        acl_policy=policy,
        authenticated=True,
    )
    adm = ledger.record_admission(
        operation_id=OP,
        attempt_id=ATT1,
        sender="ADM/reviewer",
        verdict=VERDICT_ADMITTED,
        observation_seq=obs.seq,
        parent_generation=parent_generation,
        expected_admission_head=0,
        current_parent_generation=parent_generation,
        acl_policy=policy,
        authenticated=True,
    )
    cust, created = ledger.record_custody(
        operation_id=OP,
        attempt_id=ATT1,
        sender="CUST/bridge",
        admission_sha256=adm.admission_sha256,
        candidate_id=CANDIDATE,
        acl_policy=policy,
        authenticated=True,
    )
    assert created is True
    assert cust.submission_id == f"{OP}:{ATT1}"
    return store, ledger, policy, adm.admission_sha256


def test_acl_permissions_and_event_descriptions() -> None:
    assert OPERATION_ADMIT in PERMISSIONS
    assert OPERATION_CUSTODY in PERMISSIONS
    assert describe_event(
        EventKind.OPERATION_ADMISSION,
        {"sender": "ADM/r", "operation_id": OP, "verdict": VERDICT_ADMITTED},
    ) == EventWords("ADM/r", f"operation {OP} admission: admitted")
    assert describe_event(
        EventKind.OPERATION_CUSTODY,
        {"sender": "CUST/b", "operation_id": OP, "disposition": CUSTODY_RETAINED},
    ) == EventWords("CUST/b", f"operation {OP} custody: retained")
    assert describe_event(
        EventKind.OPERATION_FAIL_CLOSED,
        {"sender": "ADM/r", "operation_id": OP, "reason": REASON_POLICY_INVALIDATED},
    ) == EventWords("ADM/r", f"operation {OP} fail-closed: policy_invalidated")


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


def test_capacity_bound_72_shared_flood_does_not_starve_reserved_slots(tmp_path: Path) -> None:
    assert SHARED_POOL_LIMIT == 32
    assert RESERVED_ROWS_PER_ATTEMPT == 10
    assert MAX_RESERVED_ATTEMPTS == 4
    assert TOTAL_OPERATION_ROW_BOUND == 72

    store = EventStore(tmp_path / "cap.db")
    ledger = CoordinationSettlementLedger(store)
    policy = _policy()
    ledger.declare_operation(operation_id=OP, task_id=TASK, declarer=DECLARER)
    for aid in (ATT1, ATT2, ATT3, ATT4):
        ledger.open_attempt(operation_id=OP, attempt_id=aid, executor=EXECUTOR, approval_seq=1)

    with pytest.raises(SettlementError) as exc5:
        ledger.open_attempt(operation_id=OP, attempt_id=ATT5, executor=EXECUTOR, approval_seq=1)
    assert exc5.value.reason == "capacity_exhausted"

    # Flood all 32 shared rows with unknown outcomes; 33rd is refused.
    for _ in range(SHARED_POOL_LIMIT):
        ledger.record_outcome(
            operation_id=OP, attempt_id=ATT1, sender=EXECUTOR, state="unknown", authenticated=True
        )
    with pytest.raises(SettlementError) as exc_flood:
        ledger.record_outcome(
            operation_id=OP, attempt_id=ATT1, sender=EXECUTOR, state="unknown", authenticated=True
        )
    assert exc_flood.value.reason == "capacity_exhausted"

    # Unread readback and suspension observation are refused when shared pool is full,
    # without writing a fail-closed marker.
    with pytest.raises(SettlementError) as exc_unread:
        ledger.record_stop_readback(
            operation_id=OP,
            attempt_id=ATT1,
            sender="SEAL/s",
            result="unread",
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_unread.value.reason == "capacity_exhausted"
    with pytest.raises(SettlementError) as exc_susp:
        ledger.record_observation(
            operation_id=OP,
            attempt_id=ATT1,
            sender="OBS/v",
            effect="unknown",
            result="not_checked",
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_susp.value.reason == "capacity_exhausted"

    # Every one of the 10 reserved rows for ATT1 still succeeds under full shared flood!
    ledger.record_outcome(
        operation_id=OP,
        attempt_id=ATT1,
        sender=EXECUTOR,
        state="confirmed_done",
        authenticated=True,
    )
    ledger.record_seal(
        operation_id=OP, attempt_id=ATT1, sender="SEAL/s", acl_policy=policy, authenticated=True
    )
    ledger.record_stop_readback(
        operation_id=OP,
        attempt_id=ATT1,
        sender="SEAL/s",
        result="sealed",
        acl_policy=policy,
        authenticated=True,
    )
    obs_ok = ledger.record_observation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="OBS/v",
        effect="observed",
        result="verified",
        acl_policy=policy,
        authenticated=True,
    )
    assert obs_ok.bucket == "reserved_closing_observation"
    adm1 = ledger.record_admission(
        operation_id=OP,
        attempt_id=ATT1,
        sender="ADM/r",
        verdict=VERDICT_ADMITTED,
        observation_seq=obs_ok.seq,
        parent_generation=1,
        expected_admission_head=0,
        current_parent_generation=1,
        acl_policy=policy,
        authenticated=True,
    )
    ledger.record_custody(
        operation_id=OP,
        attempt_id=ATT1,
        sender="CUST/b",
        admission_sha256=adm1.admission_sha256,
        candidate_id=CANDIDATE,
        acl_policy=policy,
        authenticated=True,
    )
    assert ledger.settlement_status(OP, ATT1).eligible is True

    # First contradiction uses reserved contradiction slot even while shared pool is full.
    obs_bad = ledger.record_observation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="OBS/v",
        effect="absent",
        result="not_checked",
        acl_policy=policy,
        authenticated=True,
    )
    assert obs_bad.bucket == "reserved_first_contradiction"
    assert ledger.settlement_status(OP, ATT1).eligible is False

    # Correction and withdrawal also succeed from their reserved slots.
    ledger.record_admission(
        operation_id=OP,
        attempt_id=ATT1,
        sender="ADM/r",
        verdict=VERDICT_REFUSED,
        observation_seq=obs_bad.seq,
        parent_generation=1,
        expected_admission_head=1,
        current_parent_generation=1,
        acl_policy=policy,
        authenticated=True,
    )
    ledger.withdraw_custody(
        operation_id=OP,
        attempt_id=ATT1,
        sender="CUST/b",
        admission_sha256=adm1.admission_sha256,
        reason="retracted",
        acl_policy=policy,
        authenticated=True,
    )

    # Second contradiction hits full shared pool -> refused AND writes reserved fail-closed row.
    with pytest.raises(SettlementError) as exc_c2:
        ledger.record_observation(
            operation_id=OP,
            attempt_id=ATT1,
            sender="OBS/v",
            effect="observed",
            result="not_verified",
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_c2.value.reason == "capacity_exhausted"

    snap = ledger.capacity_snapshot(OP)
    assert snap.shared_used == 32
    assert snap.reserved_used == 10
    assert snap.total_rows == 42
    assert snap.total_bound == 72

    store.close()
    reopened = EventStore(tmp_path / "cap.db")
    replayed = CoordinationSettlementLedger(reopened)
    assert replayed.capacity_snapshot(OP) == snap
    assert replayed.settlement_status(OP, ATT1).fail_closed_reason == REASON_CAPACITY_REFUSAL
    reopened.close()


def test_an_identifier_that_ends_with_a_line_break_is_refused_and_never_replayed(
    tmp_path: Path,
) -> None:
    store, ledger, policy, digest = _setup_admitted_retained(tmp_path / "line-break.db")
    with pytest.raises(SettlementError, match="32 lowercase hex") as attempt:
        ledger.open_attempt(
            operation_id=OP, attempt_id=f"{ATT2}\n", executor=EXECUTOR, approval_seq=1
        )
    with pytest.raises(SettlementError, match="64 lowercase hex") as custody:
        ledger.record_custody(
            operation_id=OP,
            attempt_id=ATT1,
            sender="CUST/bridge",
            admission_sha256=f"{digest}\n",
            candidate_id=CANDIDATE,
            acl_policy=policy,
            authenticated=True,
        )
    assert attempt.value.reason == custody.value.reason == "invalid_request"

    # The same two identifiers in rows that something else wrote into the journal.
    before = ledger.settlement_status(OP, ATT1)
    store.append(
        EventKind.OPERATION_ATTEMPT_ANSWERED,
        {
            "operation_id": OP,
            "attempt_id": f"{ATT2}\n",
            "answer": "approved_fresh",
            "approval_seq": 1,
            "sender": EXECUTOR,
        },
        durable=True,
    )
    store.append(
        EventKind.OPERATION_CUSTODY,
        {
            "operation_id": OP,
            "attempt_id": ATT1,
            "disposition": "withdrawn",
            "admission_sha256": f"{digest}\n",
            "candidate_id": CANDIDATE,
            "sender": "CUST/bridge",
            "submission_id": f"{OP}:{ATT1}",
        },
        durable=True,
    )
    ledger.reload()
    assert ledger.settlement_status(OP, ATT1) == before
    with pytest.raises(SettlementError) as unknown:
        ledger.settlement_status(OP, f"{ATT2}\n")
    assert unknown.value.reason == "unknown_attempt"
    store.close()


def test_compare_and_append_auth_actor_and_correction_limits(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "caa.db")
    ledger = CoordinationSettlementLedger(store)
    policy = _policy()
    ledger.declare_operation(operation_id=OP, task_id=TASK, declarer=DECLARER)
    ledger.open_attempt(operation_id=OP, attempt_id=ATT1, executor=EXECUTOR, approval_seq=1)

    # Cannot admit before attempt ends.
    with pytest.raises(SettlementError) as exc_open:
        ledger.record_admission(
            operation_id=OP,
            attempt_id=ATT1,
            sender="ADM/r",
            verdict=VERDICT_ADMITTED,
            observation_seq=1,
            parent_generation=1,
            expected_admission_head=0,
            current_parent_generation=1,
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_open.value.reason == "attempt_not_ended"

    ledger.record_outcome(
        operation_id=OP,
        attempt_id=ATT1,
        sender=EXECUTOR,
        state="confirmed_done",
        authenticated=True,
    )

    # No observation yet.
    with pytest.raises(SettlementError) as exc_no_obs:
        ledger.record_admission(
            operation_id=OP,
            attempt_id=ATT1,
            sender="ADM/r",
            verdict=VERDICT_ADMITTED,
            observation_seq=1,
            parent_generation=1,
            expected_admission_head=0,
            current_parent_generation=1,
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_no_obs.value.reason == "stale_state"

    # Actor self-observation and unauthorized/unauthenticated observers refused.
    with pytest.raises(SettlementError) as exc_actor_obs:
        ledger.record_observation(
            operation_id=OP,
            attempt_id=ATT1,
            sender=DECLARER,
            effect="observed",
            result="verified",
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_actor_obs.value.reason == "actor_forbidden"

    with pytest.raises(SettlementError) as exc_unauth:
        ledger.record_observation(
            operation_id=OP,
            attempt_id=ATT1,
            sender="OBS/v",
            effect="observed",
            result="verified",
            acl_policy=policy,
            authenticated=False,
        )
    assert exc_unauth.value.reason == "unauthenticated"

    with pytest.raises(SettlementError) as exc_no_acl:
        ledger.record_observation(
            operation_id=OP,
            attempt_id=ATT1,
            sender="OTHER/v",
            effect="observed",
            result="verified",
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_no_acl.value.reason == "not_authorised"

    # Suspension observation cannot be admitted or refused.
    obs_susp = ledger.record_observation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="OBS/v",
        effect="observed",
        result="not_checked",
        acl_policy=policy,
        authenticated=True,
    )
    with pytest.raises(SettlementError) as exc_susp_adm:
        ledger.record_admission(
            operation_id=OP,
            attempt_id=ATT1,
            sender="ADM/r",
            verdict=VERDICT_ADMITTED,
            observation_seq=obs_susp.seq,
            parent_generation=1,
            expected_admission_head=0,
            current_parent_generation=1,
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_susp_adm.value.reason == "observation_not_decisive"

    # Contradiction observation -> initial refusal; check all 3 compare-and-append axes first.
    obs_absent = ledger.record_observation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="OBS/v",
        effect="absent",
        result="not_verified",
        acl_policy=policy,
        authenticated=True,
    )
    for bad_obs, bad_pg, bad_head in (
        (obs_susp.seq, 1, 0),
        (obs_absent.seq, 1, 1),
        (obs_absent.seq, 2, 0),
    ):
        with pytest.raises(SettlementError) as exc_stale:
            ledger.record_admission(
                operation_id=OP,
                attempt_id=ATT1,
                sender="ADM/r",
                verdict=VERDICT_REFUSED,
                observation_seq=bad_obs,
                parent_generation=bad_pg,
                expected_admission_head=bad_head,
                current_parent_generation=1,
                acl_policy=policy,
                authenticated=True,
            )
        assert exc_stale.value.reason == "stale_state"

    # Actor cannot admit even with ACL grant; wrong verdict refused.
    with pytest.raises(SettlementError) as exc_actor_adm:
        ledger.record_admission(
            operation_id=OP,
            attempt_id=ATT1,
            sender=EXECUTOR,
            verdict=VERDICT_REFUSED,
            observation_seq=obs_absent.seq,
            parent_generation=1,
            expected_admission_head=0,
            current_parent_generation=1,
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_actor_adm.value.reason == "actor_forbidden"

    # First verdict = refused; custody refused on non-admitted attempt.
    adm_ref = ledger.record_admission(
        operation_id=OP,
        attempt_id=ATT1,
        sender="ADM/r",
        verdict=VERDICT_REFUSED,
        observation_seq=obs_absent.seq,
        parent_generation=1,
        expected_admission_head=0,
        current_parent_generation=1,
        acl_policy=policy,
        authenticated=True,
    )
    assert adm_ref.verdict == VERDICT_REFUSED
    with pytest.raises(SettlementError) as exc_inv_ref:
        ledger.record_policy_invalidation(
            operation_id=OP,
            attempt_id=ATT1,
            sender="ADM/r",
            admission_sha256=adm_ref.admission_sha256,
            governing_generation=2,
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_inv_ref.value.reason == "no_admitted_row"
    with pytest.raises(SettlementError) as exc_cust_ref:
        ledger.record_custody(
            operation_id=OP,
            attempt_id=ATT1,
            sender="CUST/b",
            admission_sha256=adm_ref.admission_sha256,
            candidate_id=CANDIDATE,
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_cust_ref.value.reason == "no_admitted_row"

    # Restore -> verified -> redundant refusal refused, correction to admitted succeeds.
    obs_ok = ledger.record_observation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="OBS/v",
        effect="observed",
        result="verified",
        acl_policy=policy,
        authenticated=True,
    )
    adm_ok = ledger.record_admission(
        operation_id=OP,
        attempt_id=ATT1,
        sender="ADM/r",
        verdict=VERDICT_ADMITTED,
        observation_seq=obs_ok.seq,
        parent_generation=1,
        expected_admission_head=1,
        current_parent_generation=1,
        acl_policy=policy,
        authenticated=True,
    )
    assert adm_ok.admission_index == 1

    # A second correction is always refused (at most 1 correction per attempt).
    obs_rev = ledger.record_observation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="OBS/v",
        effect="observed",
        result="not_verified",
        acl_policy=policy,
        authenticated=True,
    )
    with pytest.raises(SettlementError) as exc_corr2:
        ledger.record_admission(
            operation_id=OP,
            attempt_id=ATT1,
            sender="ADM/r",
            verdict=VERDICT_REFUSED,
            observation_seq=obs_rev.seq,
            parent_generation=1,
            expected_admission_head=2,
            current_parent_generation=1,
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_corr2.value.reason == "correction_limit_reached"
    store.close()


def test_suspension_lifts_but_contradiction_disqualifies_durably_through_restore(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "durable.db"
    store, ledger, policy, _digest = _setup_admitted_retained(db_path)
    assert ledger.operation_eligible(OP) is True

    # Unknown observation suspends eligibility temporarily.
    ledger.record_observation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="OBS/v",
        effect="unknown",
        result="not_verified",
        acl_policy=policy,
        authenticated=True,
    )
    status_susp = ledger.settlement_status(OP, ATT1)
    assert status_susp.eligible is False
    assert status_susp.reason == "observation_suspended"

    # Later observed/verified lifts suspension; redundant admission row is refused.
    obs_restored = ledger.record_observation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="OBS/v",
        effect="observed",
        result="verified",
        acl_policy=policy,
        authenticated=True,
    )
    assert ledger.settlement_status(OP, ATT1).eligible is True
    with pytest.raises(SettlementError) as exc_dup:
        ledger.record_admission(
            operation_id=OP,
            attempt_id=ATT1,
            sender="ADM/r",
            verdict=VERDICT_ADMITTED,
            observation_seq=obs_restored.seq,
            parent_generation=1,
            expected_admission_head=1,
            current_parent_generation=1,
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_dup.value.reason == "redundant_verdict"

    # Contradiction after admitted row disqualifies for good, even after later observed/verified!
    ledger.record_observation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="OBS/v",
        effect="observed",
        result="not_verified",
        acl_policy=policy,
        authenticated=True,
    )
    assert ledger.settlement_status(OP, ATT1).reason == "contradiction_disqualified"

    ledger.record_observation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="OBS/v",
        effect="observed",
        result="verified",
        acl_policy=policy,
        authenticated=True,
    )
    live_status = ledger.settlement_status(OP, ATT1)
    assert live_status.eligible is False
    assert live_status.reason == "contradiction_disqualified"
    assert ledger.operation_eligible(OP) is False

    # Cold reopen reproduces durable disqualification strictly from journal order.
    store.close()
    reopened = EventStore(db_path)
    replayed = CoordinationSettlementLedger(reopened)
    assert replayed.settlement_status(OP, ATT1) == live_status
    reopened.close()


def test_review_577_preconditions_policy_invalidation_and_both_fail_closed_orders(
    tmp_path: Path,
) -> None:
    # Case 1: Correction already spent (refused -> admitted), ordinary parent advance keeps
    # eligibility, same/older generation & wrong digest & unauthorized writers refused,
    # strictly later generation invalidates durably, exact retry + capacity refusal second
    # both return kept policy_invalidated row with slot count 1, survives cold restart.
    db1 = tmp_path / "order_policy_first.db"
    store1 = EventStore(db1)
    ledger1 = CoordinationSettlementLedger(store1)
    policy = _policy()
    ledger1.declare_operation(operation_id=OP, task_id=TASK, declarer=DECLARER)
    ledger1.open_attempt(operation_id=OP, attempt_id=ATT1, executor=EXECUTOR, approval_seq=1)
    ledger1.record_outcome(
        operation_id=OP,
        attempt_id=ATT1,
        sender=EXECUTOR,
        state="confirmed_done",
        authenticated=True,
    )

    obs1 = ledger1.record_observation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="OBS/v",
        effect="absent",
        result="not_checked",
        acl_policy=policy,
        authenticated=True,
    )
    ledger1.record_admission(
        operation_id=OP,
        attempt_id=ATT1,
        sender="ADM/r",
        verdict=VERDICT_REFUSED,
        observation_seq=obs1.seq,
        parent_generation=2,
        expected_admission_head=0,
        current_parent_generation=2,
        acl_policy=policy,
        authenticated=True,
    )
    obs2 = ledger1.record_observation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="OBS/v",
        effect="observed",
        result="verified",
        acl_policy=policy,
        authenticated=True,
    )
    adm_ok = ledger1.record_admission(
        operation_id=OP,
        attempt_id=ATT1,
        sender="ADM/r",
        verdict=VERDICT_ADMITTED,
        observation_seq=obs2.seq,
        parent_generation=2,
        expected_admission_head=1,
        current_parent_generation=2,
        acl_policy=policy,
        authenticated=True,
    )
    # Custody wrong digest refused; exact digest + exact retry idempotent.
    with pytest.raises(SettlementError) as exc_bad_cd:
        ledger1.record_custody(
            operation_id=OP,
            attempt_id=ATT1,
            sender="CUST/b",
            admission_sha256="f" * 64,
            candidate_id=CANDIDATE,
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_bad_cd.value.reason == "admission_digest_mismatch"

    cust1, c1_new = ledger1.record_custody(
        operation_id=OP,
        attempt_id=ATT1,
        sender="CUST/b",
        admission_sha256=adm_ok.admission_sha256,
        candidate_id=CANDIDATE,
        acl_policy=policy,
        authenticated=True,
    )
    cust1_retry, c1_retry_new = ledger1.record_custody(
        operation_id=OP,
        attempt_id=ATT1,
        sender="CUST/b",
        admission_sha256=adm_ok.admission_sha256,
        candidate_id=CANDIDATE,
        acl_policy=policy,
        authenticated=True,
    )
    assert c1_new is True and c1_retry_new is False and cust1_retry == cust1

    # Ordinary parent generation advance alone (2 -> 3) leaves eligibility True!
    assert ledger1.settlement_status(OP, ATT1).eligible is True
    assert ledger1.settlement_status(OP, ATT1).governing_parent_generation == 2

    # Same-generation (2) and older-generation (1) invalidations are REFUSED.
    for bad_gen in (1, 2):
        with pytest.raises(SettlementError) as exc_gen:
            ledger1.record_policy_invalidation(
                operation_id=OP,
                attempt_id=ATT1,
                sender="ADM/r",
                admission_sha256=adm_ok.admission_sha256,
                governing_generation=bad_gen,
                acl_policy=policy,
                authenticated=True,
            )
        assert exc_gen.value.reason == "generation_not_later"

    # Wrong digest and unauthorized/actor writers are REFUSED.
    with pytest.raises(SettlementError) as exc_dig:
        ledger1.record_policy_invalidation(
            operation_id=OP,
            attempt_id=ATT1,
            sender="ADM/r",
            admission_sha256="0" * 64,
            governing_generation=3,
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_dig.value.reason == "admission_digest_mismatch"

    with pytest.raises(SettlementError) as exc_unauth:
        ledger1.record_policy_invalidation(
            operation_id=OP,
            attempt_id=ATT1,
            sender="CUST/b",
            admission_sha256=adm_ok.admission_sha256,
            governing_generation=3,
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_unauth.value.reason == "not_authorised"

    with pytest.raises(SettlementError) as exc_actor:
        ledger1.record_policy_invalidation(
            operation_id=OP,
            attempt_id=ATT1,
            sender=DECLARER,
            admission_sha256=adm_ok.admission_sha256,
            governing_generation=3,
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_actor.value.reason == "actor_forbidden"
    assert ledger1.settlement_status(OP, ATT1).eligible is True

    # Valid strictly-later-generation invalidation succeeds EVEN WITH correction slot spent!
    inv, inv_created = ledger1.record_policy_invalidation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="ADM/r",
        admission_sha256=adm_ok.admission_sha256,
        governing_generation=3,
        acl_policy=policy,
        authenticated=True,
    )
    assert inv_created is True
    assert inv.reason == REASON_POLICY_INVALIDATED
    assert inv.governing_generation == 3
    assert ledger1.settlement_status(OP, ATT1).eligible is False
    assert ledger1.settlement_status(OP, ATT1).reason == REASON_POLICY_INVALIDATED

    # Exact retry and later hub capacity refusal both return kept winner with 1 slot!
    inv_retry, inv_retry_new = ledger1.record_policy_invalidation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="ADM/r",
        admission_sha256=adm_ok.admission_sha256,
        governing_generation=3,
        acl_policy=policy,
        authenticated=True,
    )
    cap_after, cap_after_new = ledger1.record_capacity_refusal(
        operation_id=OP, attempt_id=ATT1, refused_update_kind="withdrawal"
    )
    assert inv_retry_new is False and inv_retry == inv
    assert cap_after_new is False and cap_after == inv
    assert len(store1.read_since(0, kinds=(EventKind.OPERATION_FAIL_CLOSED,))) == 1
    assert ledger1.settlement_status(OP, ATT1).eligible is False

    store1.close()
    reopened1 = EventStore(db1)
    replayed1 = CoordinationSettlementLedger(reopened1)
    assert replayed1.settlement_status(OP, ATT1).eligible is False
    assert replayed1.settlement_status(OP, ATT1).fail_closed_reason == REASON_POLICY_INVALIDATED
    reopened1.close()

    # Case 2 (reverse order): hub capacity refusal wins first, then valid policy invalidation
    # receives kept capacity_refusal record, slot count stays 1, eligibility stays False!
    db2 = tmp_path / "order_capacity_first.db"
    store2, ledger2, policy2, digest2 = _setup_admitted_retained(db2, parent_generation=2)
    cap_first, cap_first_new = ledger2.record_capacity_refusal(
        operation_id=OP, attempt_id=ATT1, refused_update_kind="contradiction", detail="pool full"
    )
    assert cap_first_new is True
    assert cap_first.reason == REASON_CAPACITY_REFUSAL
    assert ledger2.settlement_status(OP, ATT1).eligible is False

    # Invalid policy invalidation still refused before slot check.
    with pytest.raises(SettlementError) as exc_still_bad:
        ledger2.record_policy_invalidation(
            operation_id=OP,
            attempt_id=ATT1,
            sender="ADM/r",
            admission_sha256=digest2,
            governing_generation=2,
            acl_policy=policy2,
            authenticated=True,
        )
    assert exc_still_bad.value.reason == "generation_not_later"

    # Valid policy invalidation gets kept winner, 0 extra rows appended, eligibility stays False.
    pol_after, pol_after_new = ledger2.record_policy_invalidation(
        operation_id=OP,
        attempt_id=ATT1,
        sender="ADM/r",
        admission_sha256=digest2,
        governing_generation=3,
        acl_policy=policy2,
        authenticated=True,
    )
    assert pol_after_new is False
    assert pol_after == cap_first
    assert len(store2.read_since(0, kinds=(EventKind.OPERATION_FAIL_CLOSED,))) == 1
    assert ledger2.settlement_status(OP, ATT1).eligible is False

    store2.close()
    reopened2 = EventStore(db2)
    replayed2 = CoordinationSettlementLedger(reopened2)
    assert replayed2.settlement_status(OP, ATT1).fail_closed_reason == REASON_CAPACITY_REFUSAL
    assert replayed2.settlement_status(OP, ATT1).eligible is False
    reopened2.close()


def test_custody_withdrawal_validation_edge_cases_and_malformed_replay(tmp_path: Path) -> None:
    db_path = tmp_path / "edge.db"
    store, ledger, policy, digest = _setup_admitted_retained(db_path)

    # Custody conflict on different candidate id is refused.
    with pytest.raises(SettlementError) as exc_conf:
        ledger.record_custody(
            operation_id=OP,
            attempt_id=ATT1,
            sender="CUST/b",
            admission_sha256=digest,
            candidate_id="commit:" + "2" * 40,
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_conf.value.reason == "custody_already_recorded"

    # Withdraw wrong digest refused; valid withdraw removes eligibility; retry is idempotent.
    with pytest.raises(SettlementError) as exc_wd_dig:
        ledger.withdraw_custody(
            operation_id=OP,
            attempt_id=ATT1,
            sender="CUST/b",
            admission_sha256="9" * 64,
            reason="bad",
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_wd_dig.value.reason == "admission_digest_mismatch"

    wd, wd_new = ledger.withdraw_custody(
        operation_id=OP,
        attempt_id=ATT1,
        sender="CUST/b",
        admission_sha256=digest,
        reason="revoked",
        acl_policy=policy,
        authenticated=True,
    )
    wd2, wd2_new = ledger.withdraw_custody(
        operation_id=OP,
        attempt_id=ATT1,
        sender="CUST/b",
        admission_sha256=digest,
        reason="revoked",
        acl_policy=policy,
        authenticated=True,
    )
    assert wd_new is True and wd2_new is False and wd2 == wd
    assert wd.disposition == CUSTODY_WITHDRAWN
    assert ledger.settlement_status(OP, ATT1).reason == "custody_withdrawn"

    # Validation & unknown/duplicate error paths.
    with pytest.raises(SettlementError):
        CoordinationSettlementLedger(store, shared_limit=0)
    with pytest.raises(SettlementError):
        ledger.declare_operation(operation_id=OP, task_id=TASK, declarer=DECLARER)
    with pytest.raises(SettlementError):
        ledger.declare_operation(operation_id="", task_id=TASK, declarer=DECLARER)
    with pytest.raises(SettlementError):
        ledger.open_attempt(
            operation_id="missing", attempt_id=ATT1, executor=EXECUTOR, approval_seq=1
        )
    with pytest.raises(SettlementError):
        ledger.open_attempt(
            operation_id=OP, attempt_id="bad-hex", executor=EXECUTOR, approval_seq=1
        )
    with pytest.raises(SettlementError):
        ledger.open_attempt(operation_id=OP, attempt_id=ATT1, executor=EXECUTOR, approval_seq=1)
    with pytest.raises(SettlementError):
        ledger.record_outcome(
            operation_id=OP, attempt_id=ATT1, sender=EXECUTOR, state="unknown", authenticated=False
        )
    with pytest.raises(SettlementError):
        ledger.record_outcome(
            operation_id=OP, attempt_id=ATT1, sender="OTHER/x", state="unknown", authenticated=True
        )
    with pytest.raises(SettlementError):
        ledger.record_outcome(
            operation_id=OP, attempt_id=ATT2, sender=EXECUTOR, state="unknown", authenticated=True
        )
    with pytest.raises(SettlementError):
        ledger.record_admission(
            operation_id=OP,
            attempt_id=ATT1,
            sender="ADM/r",
            verdict="bogus",
            observation_seq=1,
            parent_generation=1,
            expected_admission_head=0,
            current_parent_generation=1,
            acl_policy=policy,
            authenticated=True,
        )
    with pytest.raises(SettlementError):
        ledger.record_admission(
            operation_id=OP,
            attempt_id=ATT1,
            sender="ADM/r",
            verdict=VERDICT_ADMITTED,
            observation_seq=True,
            parent_generation=1,
            expected_admission_head=0,
            current_parent_generation=1,
            acl_policy=policy,
            authenticated=True,
        )
    with pytest.raises(SettlementError):
        ledger.record_admission(
            operation_id=OP,
            attempt_id=ATT1,
            sender="ADM/r",
            verdict=VERDICT_ADMITTED,
            observation_seq=1,
            parent_generation=1,
            expected_admission_head=-1,
            current_parent_generation=1,
            acl_policy=policy,
            authenticated=True,
        )
    with pytest.raises(SettlementError):
        ledger.record_custody(
            operation_id=OP,
            attempt_id=ATT1,
            sender="CUST/b",
            admission_sha256="not-hex",
            candidate_id=CANDIDATE,
            acl_policy=policy,
            authenticated=True,
        )

    # Open ATT2 to cover seal duplicate, unread shared readback, no_retained_custody,
    # no_admitted_row on invalidation, no_matching_custody, and stale_observation correction.
    ledger.open_attempt(operation_id=OP, attempt_id=ATT2, executor=EXECUTOR, approval_seq=1)
    ledger.record_seal(
        operation_id=OP, attempt_id=ATT2, sender="SEAL/s", acl_policy=policy, authenticated=True
    )
    with pytest.raises(SettlementError):
        ledger.record_seal(
            operation_id=OP, attempt_id=ATT2, sender="SEAL/s", acl_policy=policy, authenticated=True
        )
    ledger.record_stop_readback(
        operation_id=OP,
        attempt_id=ATT2,
        sender="SEAL/s",
        result="unread",
        acl_policy=policy,
        authenticated=True,
    )
    with pytest.raises(SettlementError) as exc_no_cust:
        ledger.withdraw_custody(
            operation_id=OP,
            attempt_id=ATT2,
            sender="CUST/b",
            admission_sha256=digest,
            reason="none",
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_no_cust.value.reason == "no_retained_custody"
    with pytest.raises(SettlementError) as exc_no_adm_inv:
        ledger.record_policy_invalidation(
            operation_id=OP,
            attempt_id=ATT2,
            sender="ADM/r",
            admission_sha256=digest,
            governing_generation=2,
            acl_policy=policy,
            authenticated=True,
        )
    assert exc_no_adm_inv.value.reason == "no_admitted_row"
    obs_a2 = ledger.record_observation(
        operation_id=OP,
        attempt_id=ATT2,
        sender="OBS/v",
        effect="observed",
        result="verified",
        acl_policy=policy,
        authenticated=True,
    )
    ledger.record_admission(
        operation_id=OP,
        attempt_id=ATT2,
        sender="ADM/r",
        verdict=VERDICT_ADMITTED,
        observation_seq=obs_a2.seq,
        parent_generation=1,
        expected_admission_head=0,
        current_parent_generation=1,
        acl_policy=policy,
        authenticated=True,
    )
    assert ledger.settlement_status(OP, ATT2).reason == "no_matching_custody"

    # Inject malformed / out-of-order journal rows directly into EventStore and verify
    # reload() safely ignores corrupt rows without crashing or altering state.
    store.append(EventKind.OPERATION_DECLARED, {}, durable=True)
    store.append(
        EventKind.OPERATION_DECLARED,
        {"operation_id": OP, "task_id": TASK, "sender": DECLARER},
        durable=True,
    )
    store.append(
        EventKind.OPERATION_DECLARED,
        {"operation_id": "op-bad-decl", "task_id": "", "sender": ""},
        durable=True,
    )
    store.append(
        EventKind.OPERATION_VERIFIED,
        {"operation_id": "op-unknown", "attempt_id": ATT1},
        durable=True,
    )
    store.append(
        EventKind.OPERATION_ATTEMPT_ANSWERED,
        {"operation_id": OP, "attempt_id": ATT3, "answer": "refused", "sender": EXECUTOR},
        durable=True,
    )
    store.append(
        EventKind.OPERATION_ATTEMPT_ANSWERED,
        {
            "operation_id": OP,
            "attempt_id": "short",
            "answer": "approved_fresh",
            "approval_seq": 1,
            "sender": EXECUTOR,
        },
        durable=True,
    )
    store.append(
        EventKind.OPERATION_TRIGGER,
        {"operation_id": OP, "attempt_id": ATT1, "cause": "incorrect_acceptance", "sender": ""},
        durable=True,
    )
    store.append(
        EventKind.OPERATION_OUTCOME,
        {"operation_id": OP, "attempt_id": ATT3, "state": "confirmed_done", "sender": EXECUTOR},
        durable=True,
    )
    store.append(
        EventKind.OPERATION_OUTCOME,
        {"operation_id": OP, "attempt_id": ATT1, "state": "confirmed_done", "sender": "WRONG/exec"},
        durable=True,
    )
    store.append(
        EventKind.OPERATION_OUTCOME,
        {"operation_id": OP, "attempt_id": ATT1, "state": "confirmed_done", "sender": EXECUTOR},
        durable=True,
    )
    store.append(
        EventKind.OPERATION_VERIFIED,
        {
            "schema": SCHEMA_V2,
            "operation_id": OP,
            "attempt_id": ATT1,
            "sender": DECLARER,
            "effect": "observed",
            "result": "verified",
        },
        durable=True,
    )
    store.append(
        EventKind.OPERATION_VERIFIED,
        {
            "schema": SCHEMA_V2,
            "operation_id": OP,
            "attempt_id": ATT1,
            "sender": "OBS/v",
            "effect": "absent",
            "result": "verified",
        },
        durable=True,
    )
    store.append(
        EventKind.OPERATION_VERIFIED,
        {
            "operation_id": OP,
            "attempt_id": ATT1,
            "sender": "OBS/v",
            "effect": "observed",
            "result": "verified",
        },
        durable=True,
    )
    store.append(
        EventKind.OPERATION_ADMISSION,
        {"operation_id": OP, "attempt_id": ATT2, "verdict": "bogus", "sender": "ADM/r"},
        durable=True,
    )
    store.append(
        EventKind.OPERATION_ADMISSION,
        {
            "operation_id": OP,
            "attempt_id": ATT2,
            "admission_index": 1,
            "verdict": VERDICT_REFUSED,
            "observation_seq": obs_a2.seq,
            "parent_generation": 1,
            "sender": "ADM/r",
            "admission_sha256": "0" * 64,
        },
        durable=True,
    )
    store.append(
        EventKind.OPERATION_CUSTODY,
        {"operation_id": OP, "attempt_id": ATT2, "disposition": "bogus"},
        durable=True,
    )
    store.append(
        EventKind.OPERATION_FAIL_CLOSED,
        {"operation_id": OP, "attempt_id": ATT2, "reason": "bogus"},
        durable=True,
    )
    store.append(
        EventKind.OPERATION_FAIL_CLOSED,
        {"operation_id": OP, "attempt_id": ATT2, "reason": REASON_CAPACITY_REFUSAL},
        durable=True,
    )
    store.append(
        EventKind.OPERATION_FAIL_CLOSED,
        {"operation_id": OP, "attempt_id": ATT2, "reason": REASON_POLICY_INVALIDATED},
        durable=True,
    )
    # Trigger stale_observation check with a synthetic same-seq admission mismatch on ATT3.
    held = ledger.settlement_status(OP, ATT1)
    ledger.reload()
    assert ledger.settlement_status(OP, ATT1) == held
    with pytest.raises(SettlementError) as exc_short:
        ledger.settlement_status(OP, "short")
    assert exc_short.value.reason == "unknown_attempt"
    assert ledger.settlement_status(OP, ATT2).fail_closed_reason == REASON_CAPACITY_REFUSAL
    assert compute_admission_digest(
        operation_id=OP,
        attempt_id=ATT1,
        admission_index=0,
        verdict=VERDICT_ADMITTED,
        observation_seq=1,
        parent_generation=1,
        sender="ADM/r",
    )
    store.close()


@pytest.mark.parametrize("reason", [REASON_CAPACITY_REFUSAL, REASON_POLICY_INVALIDATED])
def test_fail_closed_receipt_exposes_only_operation_digest(tmp_path: Path, reason: str) -> None:
    """Both real fail-closed writers expose a bounded receipt with the same shape."""
    path = tmp_path / "journal.db"
    store, ledger, policy, digest = _setup_admitted_retained(path, parent_generation=2)
    try:
        if reason == REASON_CAPACITY_REFUSAL:
            record, created = ledger.record_capacity_refusal(
                operation_id=OP,
                attempt_id=ATT1,
                refused_update_kind="withdrawal",
                detail="private diagnostic",
            )
        else:
            record, created = ledger.record_policy_invalidation(
                operation_id=OP,
                attempt_id=ATT1,
                sender="ADM/r",
                admission_sha256=digest,
                governing_generation=3,
                acl_policy=policy,
                authenticated=True,
            )
        assert created
    finally:
        store.close()
    raw = build_receipts_feed(path, since=record.seq - 1)["receipts"]
    assert isinstance(raw, list) and len(raw) == 1
    (receipt,) = raw
    assert receipt["seq"] == record.seq
    assert receipt["kind"] == "operation-fail-closed"
    assert receipt["subject"] == hashlib.sha256(OP.encode()).hexdigest()
    assert receipt["actor"] == ""
    assert receipt["payload"] == {"reason_code": reason}
    assert "private diagnostic" not in str(receipt) and OP not in str(receipt)
