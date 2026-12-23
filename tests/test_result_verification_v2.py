# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — attempt-scoped result verification (v2) and non-actor verifier rules
"""Contract tests for ``synapse.result-verification.v2``, non-actor verification and reporting."""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest

import operation_attempt_scenario as scene
from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel import cli_operation
from synapse_channel.cli import build_parser
from synapse_channel.core.acl import (
    CLAIM,
    MESSAGE,
    OPERATION_EVIDENCE,
    OPERATION_SEAL,
    AclPolicy,
    AclRule,
)
from synapse_channel.core.attempt_markers import AttemptMarker
from synapse_channel.core.execution_outcome import OutcomeState
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.operation_attempt_ledger import STATE_RECONCILED, AttemptLedger
from synapse_channel.core.operation_attempts import APPROVED_FRESH, OperationFact
from synapse_channel.core.operation_records import (
    REFUSED_VERIFIER_IS_ACTOR,
    OperationLedger,
)
from synapse_channel.core.operation_report import run_operation_report
from synapse_channel.core.operation_seals import REFUSED_ATTEMPT_UNKNOWN, SealRecord
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.result_verification_record import (
    SCHEMA,
    SCHEMA_V2,
    ResultVerification,
    is_valid_verification_attempt_id,
    parse_journal_verification_scope,
    verification_from_json,
)
from synapse_channel.effect_suite.observer import Observer
from synapse_channel.effect_suite.session import HubSession
from synapse_channel.effect_suite.workspace import prepare_repository
from synapse_channel.git.git_runtime import git_executable
from synapse_channel.operations.component_state import (
    COMPONENT_VERIFIER,
    plan_read,
    verify_component,
)
from synapse_channel.operations.projection import projection_digest
from synapse_channel.result_verification import verify_file_change, verify_git_publication
from synapse_channel.result_verification_effects import (
    ServiceStartRecord,
    schema_digest,
    verify_deployment,
    verify_migration,
)

ATTEMPT_1 = "1" * 32
ATTEMPT_2 = "2" * 32
ATTEMPT_UNKNOWN = "f" * 32
INTENT_SHA = "a" * 64
BASE_SHA = "b" * 40


def _v2_body(
    operation_id: str,
    attempt_id: str,
    effect: str,
    result: str,
    *,
    verifier: str = "file_change",
    evidence: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build one ``synapse.result-verification.v2`` verification payload."""
    body = ResultVerification(
        operation_id,
        verifier,
        "confirmed_done",
        effect,
        result,
        "attempt-scoped verification test",
        evidence or {},
        attempt_id=attempt_id,
    ).to_json()
    return {
        "record": "verification",
        "task_id": scene.TASK,
        "operation_id": operation_id,
        "verification": body,
    }


def _policy_with_executors_and_seal() -> AclPolicy:
    """Allow claims, messages, evidence for P/Q/R, and seals for S."""
    return AclPolicy(
        [
            AclRule(CLAIM, "claim", "*", "", "anyone may claim"),
            AclRule(MESSAGE, "agent", "*", "", "anyone may message"),
            AclRule(OPERATION_EVIDENCE, "claim", "T*", "P", "P holds operation evidence"),
            AclRule(OPERATION_EVIDENCE, "claim", "T*", "Q", "Q holds operation evidence"),
            AclRule(OPERATION_EVIDENCE, "claim", "T*", "R", "R holds operation evidence"),
            AclRule(OPERATION_SEAL, "claim", "T*", "S", "S holds operation seal"),
        ]
    )


def _seed_declaration(store: EventStore, operation_id: str, declarer: str = "P/declarer") -> None:
    """Append one minimal file operation declaration to ``store``."""
    store.append(
        EventKind.OPERATION_DECLARED,
        {
            "task_id": scene.TASK,
            "operation_id": operation_id,
            "sender": declarer,
            "effect": "file",
            "path": "out/result.txt",
            "sha256": scene.TARGET_SHA,
            "intent_sha256": INTENT_SHA,
            "recorded_at": 1.0,
        },
        durable=True,
    )


def _seed_attempt(
    store: EventStore, operation_id: str, attempt_id: str, executor: str, approval_seq: int
) -> None:
    """Append one opened attempt answer row to ``store``."""
    store.append(
        EventKind.OPERATION_ATTEMPT_ANSWERED,
        {
            "task_id": scene.TASK,
            "operation_id": operation_id,
            "sender": executor,
            "answer": APPROVED_FRESH,
            "attempt_id": attempt_id,
            "approval_seq": approval_seq,
            "request_key": f"k-{attempt_id[:8]}",
        },
        durable=True,
    )


def _args(*argv: str) -> argparse.Namespace:
    return build_parser().parse_args(list(argv))


def test_v1_byte_identical_and_v2_round_trip_and_refusals() -> None:
    """v1 JSON is byte-identical, v2 round-trips, and every invalid shape is refused."""
    v1 = ResultVerification(
        "op-1",
        "file_change",
        "confirmed_done",
        "observed",
        "verified",
        "content matches",
        {"sha256": "c" * 64},
    )
    expected_v1 = {
        "communication": "confirmed_done",
        "effect": "observed",
        "evidence": {"sha256": "c" * 64},
        "observation": "content matches",
        "operation_id": "op-1",
        "result": "verified",
        "schema": SCHEMA,
        "verifier": "file_change",
    }
    assert v1.attempt_id is None
    assert json.dumps(v1.to_json(), sort_keys=True) == json.dumps(expected_v1, sort_keys=True)
    assert verification_from_json(v1.to_json()) == v1

    v2 = ResultVerification(
        "op-1",
        "file_change",
        "confirmed_done",
        "observed",
        "verified",
        "content matches",
        {"sha256": "c" * 64},
        ATTEMPT_1,
    )
    v2_json = v2.to_json()
    assert v2_json["schema"] == SCHEMA_V2
    assert v2_json["attempt_id"] == ATTEMPT_1
    assert verification_from_json(v2_json) == v2

    assert is_valid_verification_attempt_id(ATTEMPT_1)
    assert not is_valid_verification_attempt_id("A" * 32)
    assert not is_valid_verification_attempt_id("a" * 31)
    assert not is_valid_verification_attempt_id(123)

    with pytest.raises(ValueError, match="attempt_id"):
        ResultVerification(
            "op-1",
            "file_change",
            "confirmed_done",
            "observed",
            "verified",
            "bad id",
            attempt_id="A" * 32,
        )

    bad_documents: list[dict[str, object]] = [
        {**expected_v1, "attempt_id": ATTEMPT_1},
        {**expected_v1, "attempt_id": None},
        {**expected_v1, "schema": SCHEMA_V2},
        {**v2_json, "attempt_id": "A" * 32},
        {**v2_json, "attempt_id": "a" * 31},
        {**v2_json, "attempt_id": "a" * 33},
        {**v2_json, "attempt_id": "g" * 32},
        {**v2_json, "attempt_id": 42},
        {**v2_json, "schema": "synapse.result-verification.v3"},
        {**v2_json, "effect": "absent", "result": "verified"},
    ]
    for bad in bad_documents:
        with pytest.raises(ValueError):
            verification_from_json(bad)

    assert parse_journal_verification_scope({"effect": "observed"}) == (True, None)
    assert parse_journal_verification_scope({"schema": SCHEMA_V2, "attempt_id": ATTEMPT_1}) == (
        True,
        ATTEMPT_1,
    )
    assert parse_journal_verification_scope({"schema": SCHEMA_V2}) == (False, None)
    assert parse_journal_verification_scope({"attempt_id": ATTEMPT_1}) == (False, None)
    assert parse_journal_verification_scope({"schema": SCHEMA_V2, "attempt_id": "A" * 32}) == (
        False,
        None,
    )
    assert parse_journal_verification_scope(
        {"schema": "synapse.result-verification.v3", "attempt_id": ATTEMPT_1}
    ) == (False, None)


def _fact(
    declarer: str = "P/declarer",
    effect: str = "file",
    intent_sha256: str = INTENT_SHA,
) -> OperationFact:
    """Build one declared operation fact for direct ledger tests."""
    return OperationFact(
        task_id=scene.TASK,
        declarer=declarer,
        intent_sha256=intent_sha256,
        deadline=None,
        declared_at=0.0,
        effect=effect,
    )


def test_executor_self_verification_v1_counts_for_nothing() -> None:
    """An executor other than the declarer cannot close or reconcile with a v1 verified row."""
    ledger = AttemptLedger(None)
    assert ledger.operation_actors("op-missing") == frozenset()
    assert not ledger.is_actor("op-missing", "P/exec1")
    assert not ledger.has_attempt("op-missing", ATTEMPT_1)

    ledger.note_declaration("op-1", _fact())
    ledger.open_attempt("op-1", ATTEMPT_1, executor="P/exec1", approval_seq=1)
    ledger.note_outcome("op-1", "P/exec1", "confirmed_done", seq=2)

    assert ledger.has_attempt("op-1", ATTEMPT_1)
    assert not ledger.has_attempt("op-1", ATTEMPT_2)
    assert ledger.operation_actors("op-1") == frozenset({"P/declarer", "P/exec1"})

    ledger.note_verification("op-1", "P/exec1", effect="observed", result="verified", seq=3)
    view = ledger.view("op-1", None)
    assert not view.closed
    assert ledger.operations["op-1"].closed_seq == 0
    assert view.unreconciled
    assert (
        ledger.level_counts("operation:op-1", 0, time.time()).get("verified_effects:file", 0) == 0
    )


async def test_cross_attempt_executor_v1_noop_and_v2_refused_verifier_is_actor(
    tmp_path: Path,
) -> None:
    """Executor of A1 verifying A2: v1 counts for nothing; v2 is refused verifier_is_actor."""
    store = EventStore(tmp_path / "hub.db")
    _seed_declaration(store, scene.OPERATION, declarer="P/declarer")
    _seed_attempt(store, scene.OPERATION, ATTEMPT_1, "P/exec1", approval_seq=1)
    store.append(
        EventKind.OPERATION_OUTCOME,
        {
            "task_id": scene.TASK,
            "operation_id": scene.OPERATION,
            "sender": "P/exec1",
            "state": "confirmed_done",
            "boundary": "worker_process",
            "external_effect": "unknown",
        },
        durable=True,
    )
    store.append(
        EventKind.OPERATION_VERIFIED,
        {
            "task_id": scene.TASK,
            "operation_id": scene.OPERATION,
            "sender": scene.CHECKER,
            "verifier": "file_change",
            "communication": "confirmed_done",
            "effect": "absent",
            "result": "not_verified",
            "observation": "reconciled A1",
            "evidence": {},
            "schema": SCHEMA_V2,
            "attempt_id": ATTEMPT_1,
        },
        durable=True,
    )
    _seed_attempt(store, scene.OPERATION, ATTEMPT_2, "P/exec2", approval_seq=2)
    store.append(
        EventKind.OPERATION_OUTCOME,
        {
            "task_id": scene.TASK,
            "operation_id": scene.OPERATION,
            "sender": "P/exec2",
            "state": "confirmed_done",
            "boundary": "worker_process",
            "external_effect": "unknown",
        },
        durable=True,
    )

    hub = SynapseHub(journal=store, acl_policy=_policy_with_executors_and_seal())
    async with running_hub(hub) as (_live, uri):
        declarer = await connect_agent("P/declarer", uri)
        exec1 = await connect_agent("P/exec1", uri)
        checker = await connect_agent(scene.CHECKER, uri)
        try:
            # Executor of A1 sends v1 verified: hub keeps v1, ledger ignores it.
            v1_res = await scene.record(exec1, **scene.verification("observed", "verified"))
            assert v1_res["status"] == "accepted"
            assert not hub.operation_records.attempts.view(scene.OPERATION, None).closed
            assert hub.operation_records.attempts.view(scene.OPERATION, None).unreconciled
            assert (
                hub.operation_records.attempts.level_counts(
                    f"operation:{scene.OPERATION}", 0, time.time()
                ).get("verified_effects:file", 0)
                == 0
            )

            before_events = len(list(store.iter_events()))
            before_general = hub.operation_records.records_of(scene.OPERATION)
            before_recon = hub.operation_records.reconciliation_records_of(scene.OPERATION)

            # Executor of A1 naming A2 (executed by P/exec2) -> refused verifier_is_actor.
            v2_exec1 = await scene.record(
                exec1, **_v2_body(scene.OPERATION, ATTEMPT_2, "observed", "verified")
            )
            assert v2_exec1["status"] == "refused"
            assert v2_exec1["reason"] == REFUSED_VERIFIER_IS_ACTOR

            # Declarer sending v2 naming A2 -> refused verifier_is_actor.
            v2_declarer = await scene.record(
                declarer, **_v2_body(scene.OPERATION, ATTEMPT_2, "observed", "verified")
            )
            assert v2_declarer["status"] == "refused"
            assert v2_declarer["reason"] == REFUSED_VERIFIER_IS_ACTOR

            # Independent checker sending v2 with unknown attempt -> refused attempt_unknown.
            v2_unknown = await scene.record(
                checker, **_v2_body(scene.OPERATION, ATTEMPT_UNKNOWN, "observed", "verified")
            )
            assert v2_unknown["status"] == "refused"
            assert v2_unknown["reason"] == REFUSED_ATTEMPT_UNKNOWN

            # None of the v2 refusals journalled a row or raised either record count.
            assert len(list(store.iter_events())) == before_events
            assert hub.operation_records.records_of(scene.OPERATION) == before_general
            assert hub.operation_records.reconciliation_records_of(scene.OPERATION) == before_recon
        finally:
            await close_agents(declarer, exec1, checker)
    store.close()


async def test_verifier_reconciling_a1_then_opening_a2_keeps_a1_reconciled_live_and_restart(
    tmp_path: Path,
) -> None:
    """Row-order independence: V reconciling A1 then opening A2 keeps A1 reconciled."""
    db_path = tmp_path / "temporal.db"
    store = EventStore(db_path)
    _seed_declaration(store, scene.OPERATION, declarer="P/declarer")
    _seed_attempt(store, scene.OPERATION, ATTEMPT_1, "P/exec1", approval_seq=1)
    store.append(
        EventKind.OPERATION_OUTCOME,
        {
            "task_id": scene.TASK,
            "operation_id": scene.OPERATION,
            "sender": "P/exec1",
            "state": "confirmed_done",
            "boundary": "worker_process",
            "external_effect": "unknown",
        },
        durable=True,
    )

    hub = SynapseHub(journal=store, acl_policy=_policy_with_executors_and_seal())
    async with running_hub(hub) as (_live, uri):
        verifier_then_exec2 = await connect_agent("Q/verifier", uri)
        try:
            # At this row Q/verifier is not an actor, so v2 absent reconciles A1.
            reconcile = await scene.record(
                verifier_then_exec2,
                **_v2_body(scene.OPERATION, ATTEMPT_1, "absent", "not_verified"),
            )
            assert reconcile["status"] == "accepted"
            assert not hub.operation_records.attempts.view(scene.OPERATION, None).unreconciled

            # Q/verifier later executes A2 (live + journalled): A1 MUST stay reconciled.
            _seed_attempt(store, scene.OPERATION, ATTEMPT_2, "Q/verifier", approval_seq=2)
            hub.operation_records.attempts.open_attempt(
                scene.OPERATION, ATTEMPT_2, executor="Q/verifier", approval_seq=2
            )

            live_summary = hub.operation_records.attempts.summary(scene.OPERATION)
            assert live_summary is not None
            assert (
                live_summary[1][0].attempt_id == ATTEMPT_1
                and live_summary[1][0].state == STATE_RECONCILED
            )
            assert (
                live_summary[1][1].attempt_id == ATTEMPT_2
                and live_summary[1][1].state != STATE_RECONCILED
            )

            # Now that Q/verifier is an actor, its v2 verification of A2 is refused.
            self_v2 = await scene.record(
                verifier_then_exec2, **_v2_body(scene.OPERATION, ATTEMPT_2, "observed", "verified")
            )
            assert self_v2["status"] == "refused"
            assert self_v2["reason"] == REFUSED_VERIFIER_IS_ACTOR

            live_view = hub.operation_records.attempts.view(scene.OPERATION, None)
            live_recon = hub.operation_records.reconciliation_records_of(scene.OPERATION)
            live_gen = hub.operation_records.records_of(scene.OPERATION)
        finally:
            await close_agents(verifier_then_exec2)
    store.close()

    reopened = EventStore(db_path)
    try:
        replayed = OperationLedger(reopened)
        assert replayed.attempts.summary(scene.OPERATION) == live_summary
        assert replayed.attempts.view(scene.OPERATION, None) == live_view
        assert replayed.reconciliation_records_of(scene.OPERATION) == live_recon
        assert replayed.records_of(scene.OPERATION) == live_gen
    finally:
        reopened.close()


def test_v2_reconciles_only_named_attempt_and_respects_markers() -> None:
    """v2 absent on A1 reconciles only A1, leaving ended A2 unreconciled."""
    ledger = AttemptLedger(None)
    ledger.note_declaration("op-git", _fact(effect="git_publication"))
    ledger.open_attempt("op-git", ATTEMPT_1, executor="P/exec1", approval_seq=1)
    ledger.note_seal("op-git", ATTEMPT_1, seq=2)
    ledger.open_attempt("op-git", ATTEMPT_2, executor="P/exec2", approval_seq=3)
    ledger.note_outcome("op-git", "P/exec2", "confirmed_done", seq=4)

    # Unknown attempt id or unknown effect are safe no-ops on the ledger.
    ledger.note_verification(
        "op-git",
        "Q/checker",
        effect="absent",
        result="not_verified",
        seq=5,
        attempt_id=ATTEMPT_UNKNOWN,
    )
    ledger.note_verification(
        "op-git", "Q/checker", effect="unknown", result="not_checked", seq=6, attempt_id=ATTEMPT_1
    )
    assert ledger.attempt_state("op-git", ATTEMPT_1) != STATE_RECONCILED
    assert ledger.attempt_state("op-git", ATTEMPT_2) != STATE_RECONCILED

    # Unscoped v2 absent on A1 reconciles ONLY A1; A2 stays unreconciled.
    ledger.note_verification(
        "op-git", "Q/checker", effect="absent", result="not_verified", seq=7, attempt_id=ATTEMPT_1
    )
    assert ledger.attempt_state("op-git", ATTEMPT_1) == STATE_RECONCILED
    assert ledger.attempt_state("op-git", ATTEMPT_2) != STATE_RECONCILED
    assert ledger.view("op-git", None).unreconciled

    # Matched marker on A2 reconciles A2; mismatched marker for A1 on A2 does not reconcile.
    marker2 = AttemptMarker("op-git", ATTEMPT_2, INTENT_SHA)
    applied2 = marker2.objects("sha1").applied
    ledger.note_verification(
        "op-git",
        "Q/checker",
        effect="observed",
        result="not_checked",
        seq=8,
        evidence={"attempt_id": ATTEMPT_1, "marker_object": applied2},
        attempt_id=ATTEMPT_2,
    )
    assert ledger.attempt_state("op-git", ATTEMPT_2) != STATE_RECONCILED

    ledger.note_verification(
        "op-git",
        "Q/checker",
        effect="observed",
        result="not_checked",
        seq=9,
        evidence={"attempt_id": ATTEMPT_2, "marker_object": applied2},
        attempt_id=ATTEMPT_2,
    )
    assert ledger.attempt_state("op-git", ATTEMPT_2) == STATE_RECONCILED
    assert not ledger.view("op-git", None).unreconciled


def test_v2_closure_scoped_contradictions_suspensions_and_v1_close_fallback() -> None:
    """Verify v2 closure, sealed non-close, attempt-scoped contradictions and v1 fallback."""
    # 1. Closed by v2 on A2: absent on sealed A1 is no contradiction; suspensions do not contradict;
    #    observed/not_verified on A2 contradicts.
    ledger = AttemptLedger(None)
    ledger.note_declaration("op-a", _fact())
    ledger.open_attempt("op-a", ATTEMPT_1, executor="P/exec1", approval_seq=1)
    ledger.note_seal("op-a", ATTEMPT_1, seq=2)
    ledger.open_attempt("op-a", ATTEMPT_2, executor="P/exec2", approval_seq=3)
    ledger.note_outcome("op-a", "P/exec2", "confirmed_done", seq=4)

    ledger.note_verification(
        "op-a", "Q/checker", effect="observed", result="verified", seq=5, attempt_id=ATTEMPT_2
    )
    assert ledger.view("op-a", None).closed
    assert ledger.operations["op-a"].closed_seq == 5
    # Duplicate v2 verified on an already-closed unsealed attempt preserves original closed_seq.
    ledger.note_verification(
        "op-a", "Q/checker", effect="observed", result="verified", seq=6, attempt_id=ATTEMPT_2
    )
    assert ledger.operations["op-a"].closed_seq == 5

    # Expected absent on sealed A1 is NOT a contradiction.
    ledger.note_verification(
        "op-a", "Q/checker", effect="absent", result="not_verified", seq=7, attempt_id=ATTEMPT_1
    )
    ledger.note_verification(
        "op-a", "Q/checker", effect="absent", result="not_checked", seq=8, attempt_id=ATTEMPT_1
    )
    # Suspensions on A2 (unknown/any, observed/not_checked) are NOT contradictions.
    ledger.note_verification(
        "op-a", "Q/checker", effect="unknown", result="not_checked", seq=9, attempt_id=ATTEMPT_2
    )
    ledger.note_verification(
        "op-a", "Q/checker", effect="unknown", result="not_verified", seq=10, attempt_id=ATTEMPT_2
    )
    ledger.note_verification(
        "op-a", "Q/checker", effect="observed", result="not_checked", seq=11, attempt_id=ATTEMPT_2
    )
    assert ledger.operations["op-a"].contradicted_seq == 0

    # observed/not_verified on A2 IS a contradiction.
    ledger.note_verification(
        "op-a", "Q/checker", effect="observed", result="not_verified", seq=12, attempt_id=ATTEMPT_2
    )
    assert ledger.operations["op-a"].contradicted_seq == 12

    # 2. Closed by v2 on A2, then absent/not_checked on A2 IS a contradiction.
    ledger.note_declaration("op-b", _fact())
    ledger.open_attempt("op-b", ATTEMPT_2, executor="P/exec2", approval_seq=13)
    ledger.note_verification(
        "op-b", "Q/checker", effect="observed", result="verified", seq=14, attempt_id=ATTEMPT_2
    )
    ledger.note_verification(
        "op-b", "Q/checker", effect="absent", result="not_checked", seq=15, attempt_id=ATTEMPT_2
    )
    assert ledger.operations["op-b"].contradicted_seq == 15

    # 3. Closed by v1 (closed_attempt is None), then v2 contradiction on any attempt counts.
    ledger.note_declaration("op-c", _fact())
    ledger.open_attempt("op-c", ATTEMPT_1, executor="P/exec1", approval_seq=16)
    ledger.open_attempt("op-c", ATTEMPT_2, executor="P/exec2", approval_seq=17)
    ledger.note_verification("op-c", "Q/checker", effect="observed", result="verified", seq=18)
    ledger.note_verification(
        "op-c", "Q/checker", effect="absent", result="not_checked", seq=19, attempt_id=ATTEMPT_1
    )
    assert ledger.operations["op-c"].contradicted_seq == 19

    # 4. v2 observed/verified on a sealed attempt does NOT close and records a contradiction.
    ledger.note_declaration("op-d", _fact())
    ledger.open_attempt("op-d", ATTEMPT_1, executor="P/exec1", approval_seq=20)
    ledger.note_seal("op-d", ATTEMPT_1, seq=21)
    ledger.note_verification(
        "op-d", "Q/checker", effect="observed", result="verified", seq=22, attempt_id=ATTEMPT_1
    )
    view_d = ledger.view("op-d", None)
    assert not view_d.closed
    assert ledger.operations["op-d"].closed_seq == 0
    assert ledger.operations["op-d"].contradicted_seq == 22


def test_replay_skips_malformed_v2_rows_in_ledger_and_report(tmp_path: Path) -> None:
    """Malformed v2 verification rows are skipped by replay and by operation_report."""
    db_path = tmp_path / "malformed.db"
    store = EventStore(db_path)
    try:
        store.append(
            EventKind.OPERATION_DECLARED,
            {
                "task_id": scene.TASK,
                "operation_id": "op-m",
                "sender": "P/declarer",
                "effect": "file",
                "path": "out.txt",
                "sha256": "c" * 64,
                "intent_sha256": INTENT_SHA,
                "recorded_at": 1.0,
            },
            durable=True,
        )
        store.append(
            EventKind.OPERATION_ATTEMPT_ANSWERED,
            {
                "task_id": scene.TASK,
                "operation_id": "op-m",
                "sender": "P/exec1",
                "answer": APPROVED_FRESH,
                "attempt_id": ATTEMPT_1,
                "approval_seq": 1,
                "request_key": "k-m1",
            },
            durable=True,
        )
        store.append(
            EventKind.OPERATION_OUTCOME,
            {
                "task_id": scene.TASK,
                "operation_id": "op-m",
                "sender": "P/exec1",
                "state": "confirmed_done",
                "boundary": "worker_process",
                "external_effect": "unknown",
            },
            durable=True,
        )
        malformed_rows: list[dict[str, object]] = [
            {"schema": SCHEMA_V2},
            {"attempt_id": ATTEMPT_1},
            {"schema": "synapse.result-verification.v99", "attempt_id": ATTEMPT_1},
            {"schema": SCHEMA_V2, "attempt_id": "A" * 32},
        ]
        for extra in malformed_rows:
            store.append(
                EventKind.OPERATION_VERIFIED,
                {
                    "task_id": scene.TASK,
                    "operation_id": "op-m",
                    "sender": "Q/checker",
                    "verifier": "file_change",
                    "communication": "confirmed_done",
                    "effect": "observed",
                    "result": "verified",
                    "observation": "malformed",
                    "evidence": {},
                    **extra,
                },
                durable=True,
            )

        replayed = OperationLedger(store)
        view = replayed.attempts.view("op-m", None)
        assert not view.closed
        assert replayed.attempts.operations["op-m"].contradicted_seq == 0
        assert view.unreconciled
        assert replayed.reconciliation_records_of("op-m") == 0
        assert replayed.records_of("op-m") == 1 + len(malformed_rows)

        report = run_operation_report(db_path, "op-m")
        assert [link for link in report.chain if link.kind == "verification"] == []

        # Append one valid v2 row and verify it appears with schema + attempt_id.
        store.append(
            EventKind.OPERATION_VERIFIED,
            {
                "task_id": scene.TASK,
                "operation_id": "op-m",
                "sender": "Q/checker",
                "verifier": "file_change",
                "communication": "confirmed_done",
                "effect": "observed",
                "result": "verified",
                "observation": "valid v2",
                "evidence": {},
                "schema": SCHEMA_V2,
                "attempt_id": ATTEMPT_1,
            },
            durable=True,
        )
        report_after = run_operation_report(db_path, "op-m")
        verifications = [link for link in report_after.chain if link.kind == "verification"]
        assert len(verifications) == 1
        assert verifications[0].detail == {
            "effect": "observed",
            "result": "verified",
            "attempt_id": ATTEMPT_1,
            "schema": SCHEMA_V2,
        }
    finally:
        store.close()


async def test_live_hub_mixed_v1_v2_restart_parity_and_operation_report(tmp_path: Path) -> None:
    """Mixed v1/v2 hub sequences match restart across summary, view, counts and report."""
    db_path = tmp_path / "parity.db"
    store = EventStore(db_path)
    hub = SynapseHub(journal=store, acl_policy=_policy_with_executors_and_seal())
    async with running_hub(hub) as (_live, uri):
        worker = await connect_agent(scene.WORKER, uri)
        reviewer = await connect_agent(scene.REVIEWER, uri)
        approver = await connect_agent(scene.APPROVER, uri)
        checker = await connect_agent(scene.CHECKER, uri)
        sealer = await connect_agent("S/sealer", uri)
        try:
            epoch = await scene.claim(worker)

            # Operation 1: git publication where A1 is sealed, A2 closes with v2, A1 gets v2 absent.
            git_decl = await scene.record(
                worker,
                record="declare",
                task_id=scene.TASK,
                operation_id="op-git-mix",
                epoch=epoch,
                effect="git_publication",
                effect_target={"repository": "origin", "branch": "main", "revision": "1" * 40},
                intent=scene.statement(
                    pre_state=BASE_SHA,
                    changed_files=[{"path": "README.md", "mode": "100644"}],
                ),
            )
            assert git_decl["status"] == "accepted"
            git_digest = str(git_decl["intent_sha256"])
            await scene.review(reviewer, git_digest)
            await scene.approve(approver, git_digest, reason="git-1")
            ans_g1 = await scene.attempt(
                worker, epoch, git_digest, "k-g1", operation_id="op-git-mix"
            )
            assert ans_g1["answer"] == APPROVED_FRESH
            g1 = str(ans_g1["attempt_id"])
            marker_g1 = AttemptMarker("op-git-mix", g1, git_digest)
            seal_g1 = SealRecord(
                g1,
                marker_g1.ref,
                "sha1",
                marker_g1.objects("sha1").sealed,
                "landed",
            ).to_payload()
            assert (
                await scene.record(
                    sealer,
                    record="seal",
                    task_id=scene.TASK,
                    operation_id="op-git-mix",
                    seal=seal_g1,
                )
            )["status"] == "accepted"
            assert (
                await scene.record(
                    checker,
                    **_v2_body(
                        "op-git-mix",
                        g1,
                        "absent",
                        "not_verified",
                        verifier="git_publication",
                    ),
                )
            )["status"] == "accepted"
            await scene.approve(approver, git_digest, reason="git-2")
            ans_g2 = await scene.attempt(
                worker, epoch, git_digest, "k-g2", operation_id="op-git-mix"
            )
            assert ans_g2["answer"] == APPROVED_FRESH
            g2 = str(ans_g2["attempt_id"])
            assert (
                await scene.record(
                    worker, **scene.outcome(OutcomeState.CONFIRMED_DONE, operation_id="op-git-mix")
                )
            )["status"] == "accepted"
            assert (
                await scene.record(
                    checker,
                    **_v2_body(
                        "op-git-mix",
                        g2,
                        "observed",
                        "verified",
                        verifier="git_publication",
                    ),
                )
            )["status"] == "accepted"
            assert (
                await scene.record(
                    checker,
                    **_v2_body(
                        "op-git-mix",
                        g1,
                        "absent",
                        "not_checked",
                        verifier="git_publication",
                    ),
                )
            )["status"] == "accepted"

            # Operation 2: sealed A1 receives v2 verified -> contradicts without closing;
            # then unknown/not_verified stays in general bucket (live == replay).
            git_decl2 = await scene.record(
                worker,
                record="declare",
                task_id=scene.TASK,
                operation_id="op-sealed-contra",
                epoch=epoch,
                effect="git_publication",
                effect_target={"repository": "origin", "branch": "main", "revision": "2" * 40},
                intent=scene.statement(
                    pre_state=BASE_SHA,
                    changed_files=[{"path": "NEWS.md", "mode": "100644"}],
                ),
            )
            git_digest2 = str(git_decl2["intent_sha256"])
            await scene.review(reviewer, git_digest2)
            await scene.approve(approver, git_digest2, reason="sealed-1")
            ans_s1 = await scene.attempt(
                worker, epoch, git_digest2, "k-s1", operation_id="op-sealed-contra"
            )
            assert ans_s1["answer"] == APPROVED_FRESH
            s1 = str(ans_s1["attempt_id"])
            marker_s1 = AttemptMarker("op-sealed-contra", s1, git_digest2)
            seal_s1 = SealRecord(
                s1,
                marker_s1.ref,
                "sha1",
                marker_s1.objects("sha1").sealed,
                "landed",
            ).to_payload()
            assert (
                await scene.record(
                    sealer,
                    record="seal",
                    task_id=scene.TASK,
                    operation_id="op-sealed-contra",
                    seal=seal_s1,
                )
            )["status"] == "accepted"
            assert (
                await scene.record(
                    checker,
                    **_v2_body(
                        "op-sealed-contra",
                        s1,
                        "observed",
                        "verified",
                        verifier="git_publication",
                    ),
                )
            )["status"] == "accepted"
            assert (
                await scene.record(
                    checker,
                    **_v2_body(
                        "op-sealed-contra",
                        s1,
                        "unknown",
                        "not_verified",
                        verifier="git_publication",
                    ),
                )
            )["status"] == "accepted"

            # Operation 3: v1 close followed by v2 absent contradiction.
            d3 = await scene.declare(
                worker, epoch, operation_id="op-v1-v2", intent=scene.statement()
            )
            await scene.review(reviewer, d3)
            await scene.approve(approver, d3, reason="v1-v2")
            ans_3 = await scene.attempt(worker, epoch, d3, "k-3", operation_id="op-v1-v2")
            assert ans_3["answer"] == APPROVED_FRESH
            a3 = str(ans_3["attempt_id"])
            assert (
                await scene.record(
                    worker, **scene.outcome(OutcomeState.CONFIRMED_DONE, operation_id="op-v1-v2")
                )
            )["status"] == "accepted"
            assert (
                await scene.record(
                    checker, **scene.verification("observed", "verified", operation_id="op-v1-v2")
                )
            )["status"] == "accepted"
            assert (
                await scene.record(checker, **_v2_body("op-v1-v2", a3, "absent", "not_checked"))
            )["status"] == "accepted"

            now_ts = time.time()
            ops = ("op-git-mix", "op-sealed-contra", "op-v1-v2")
            scopes = ("installation", "project:P", *(f"operation:{op}" for op in ops))
            live_summaries = {op: hub.operation_records.attempts.summary(op) for op in ops}
            live_views = {op: hub.operation_records.attempts.view(op, None) for op in ops}
            live_counts = {
                sc: hub.operation_records.attempts.level_counts(sc, 0, now_ts) for sc in scopes
            }
            live_gen = {op: hub.operation_records.records_of(op) for op in ops}
            live_rec = {op: hub.operation_records.reconciliation_records_of(op) for op in ops}

            assert (
                live_views["op-git-mix"].closed
                and hub.operation_records.attempts.operations["op-git-mix"].contradicted_seq == 0
            )
            assert (
                not live_views["op-sealed-contra"].closed
                and hub.operation_records.attempts.operations["op-sealed-contra"].contradicted_seq
                > 0
            )
            assert (
                live_views["op-v1-v2"].closed
                and hub.operation_records.attempts.operations["op-v1-v2"].contradicted_seq > 0
            )
        finally:
            await close_agents(worker, reviewer, approver, checker, sealer)
    store.close()

    reopened = EventStore(db_path)
    try:
        replayed = OperationLedger(reopened)
        for op in ops:
            assert replayed.attempts.summary(op) == live_summaries[op]
            assert replayed.attempts.view(op, None) == live_views[op]
            assert replayed.records_of(op) == live_gen[op]
            assert replayed.reconciliation_records_of(op) == live_rec[op]
        for sc in scopes:
            assert replayed.attempts.level_counts(sc, 0, now_ts) == live_counts[sc]
    finally:
        reopened.close()

    rep1 = run_operation_report(db_path, "op-git-mix")
    assert rep1.state == "verified"
    v_links = [link for link in rep1.chain if link.kind == "verification"]
    assert len(v_links) == 3
    assert all(link.detail.get("schema") == SCHEMA_V2 for link in v_links)
    assert [link.detail.get("attempt_id") for link in v_links] == [g1, g2, g1]

    rep2 = run_operation_report(db_path, "op-sealed-contra")
    assert rep2.state == "reconciled"
    v_links2 = [link for link in rep2.chain if link.kind == "verification"]
    assert len(v_links2) == 2
    assert v_links2[0].detail["attempt_id"] == s1
    assert v_links2[0].detail["schema"] == SCHEMA_V2

    rep3 = run_operation_report(db_path, "op-v1-v2")
    assert rep3.state == "verified"
    v_links3 = [link for link in rep3.chain if link.kind == "verification"]
    assert len(v_links3) == 2
    assert "attempt_id" not in v_links3[0].detail
    assert v_links3[1].detail["attempt_id"] == a3
    assert v_links3[1].detail["schema"] == SCHEMA_V2


def test_cli_operation_verification_v1_v2_and_refusal_reasons(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """operation verification sends v1 without --attempt-id, v2 with it, and prints refusals."""
    v1_file = tmp_path / "v1.json"
    v1_doc = ResultVerification(
        "op-cli", "file_change", "confirmed_done", "observed", "verified", "ok"
    ).to_json()
    v1_file.write_text(json.dumps(v1_doc), encoding="utf-8")

    v2_file = tmp_path / "v2.json"
    v2_doc = ResultVerification(
        "op-cli",
        "file_change",
        "confirmed_done",
        "observed",
        "verified",
        "ok",
        attempt_id=ATTEMPT_1,
    ).to_json()
    v2_file.write_text(json.dumps(v2_doc), encoding="utf-8")

    other_schema_file = tmp_path / "other.json"
    other_schema_file.write_text(
        json.dumps({**v1_doc, "schema": "synapse.result-verification.v9"}), encoding="utf-8"
    )

    seen: list[dict[str, Any]] = []

    async def fake_publish(*, fields: dict[str, Any], **_kwargs: Any) -> int:
        seen.append(fields)
        return 0

    monkeypatch.setattr(cli_operation, "publish_operation_record", fake_publish)

    assert (
        cli_operation._cmd_verification(
            _args("operation", "verification", "--task", "T1", "--name", "Q/checker", str(v1_file))
        )
        == 0
    )
    assert seen[-1]["verification"]["schema"] == SCHEMA
    assert "attempt_id" not in seen[-1]["verification"]

    assert (
        cli_operation._cmd_verification(
            _args(
                "operation",
                "verification",
                "--task",
                "T1",
                "--name",
                "Q/checker",
                "--attempt-id",
                ATTEMPT_1,
                str(v1_file),
            )
        )
        == 0
    )
    assert seen[-1]["verification"]["schema"] == SCHEMA_V2
    assert seen[-1]["verification"]["attempt_id"] == ATTEMPT_1

    assert (
        cli_operation._cmd_verification(
            _args(
                "operation",
                "verification",
                "--task",
                "T1",
                "--name",
                "Q/checker",
                "--attempt-id",
                ATTEMPT_1,
                str(v2_file),
            )
        )
        == 0
    )
    assert seen[-1]["verification"]["attempt_id"] == ATTEMPT_1

    # Non-v1/v2 schema passes through untouched to let the hub refuse it.
    assert (
        cli_operation._cmd_verification(
            _args(
                "operation",
                "verification",
                "--task",
                "T1",
                "--name",
                "Q/checker",
                "--attempt-id",
                ATTEMPT_1,
                str(other_schema_file),
            )
        )
        == 0
    )
    assert seen[-1]["verification"]["schema"] == "synapse.result-verification.v9"

    # Invalid --attempt-id and conflicting --attempt-id fail locally with EXIT_UNREADABLE.
    assert (
        cli_operation._cmd_verification(
            _args(
                "operation",
                "verification",
                "--task",
                "T1",
                "--name",
                "Q/checker",
                "--attempt-id",
                "BAD",
                str(v1_file),
            )
        )
        == cli_operation.EXIT_UNREADABLE
    )
    assert "32 lower-case hex" in capsys.readouterr().out

    assert (
        cli_operation._cmd_verification(
            _args(
                "operation",
                "verification",
                "--task",
                "T1",
                "--name",
                "Q/checker",
                "--attempt-id",
                ATTEMPT_2,
                str(v2_file),
            )
        )
        == cli_operation.EXIT_UNREADABLE
    )
    assert "differs from the record" in capsys.readouterr().out

    # Hub refusal reasons (attempt_unknown, verifier_is_actor) are printed verbatim.
    for reason in (REFUSED_ATTEMPT_UNKNOWN, REFUSED_VERIFIER_IS_ACTOR):
        rc = cli_operation._report(
            {
                "status": "refused",
                "reason": reason,
                "payload": f"verification cannot be kept: {reason}",
            },
            {"record": "verification", "task_id": "T1", "operation_id": "op-cli"},
            json_output=False,
        )
        assert rc == cli_operation.EXIT_REFUSED
        assert reason in capsys.readouterr().out


async def test_all_verifier_surfaces_emit_v2_when_attempt_is_known(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Every verifier surface emits v2 when attempt_id is known and v1 when omitted."""
    # 1. File verifier + CLI verify-result file --attempt-id
    target = tmp_path / "artifact.txt"
    target.write_bytes(b"hello")
    digest = hashlib.sha256(b"hello").hexdigest()
    f_v1 = verify_file_change(target, digest, operation_id="op-f")
    f_v2 = verify_file_change(target, digest, operation_id="op-f", attempt_id=ATTEMPT_1)
    assert f_v1.to_json()["schema"] == SCHEMA
    assert f_v2.to_json()["schema"] == SCHEMA_V2 and f_v2.attempt_id == ATTEMPT_1

    parser = build_parser()
    args_f = parser.parse_args(
        [
            "verify-result",
            "file",
            "--operation-id",
            "op-f",
            "--path",
            str(target),
            "--sha256",
            digest,
            "--attempt-id",
            ATTEMPT_1,
        ]
    )
    assert args_f.func(args_f) == 0
    out_f = json.loads(capsys.readouterr().out)
    assert out_f["schema"] == SCHEMA_V2 and out_f["attempt_id"] == ATTEMPT_1

    # 2. Git publication verifier with explicit attempt_id (unreachably missing repo -> still v2)
    g_v2 = verify_git_publication(
        tmp_path / "missing-repo",
        "origin",
        "main",
        BASE_SHA,
        operation_id="op-g",
        attempt_id=ATTEMPT_1,
    )
    assert g_v2.to_json()["schema"] == SCHEMA_V2 and g_v2.attempt_id == ATTEMPT_1

    # 3. Chained deployment verifier: 32-hex attempt emits v2; legacy non-32-hex stays v1.
    chain_dir = tmp_path / "chain"
    chain_dir.mkdir(mode=0o700)
    base_art = "0" * 64
    new_art = "d" * 64
    start = tmp_path / "start.json"
    start.write_bytes(ServiceStartRecord(1, new_art, 100, "2026-11-28T00:00:00Z").canonical_bytes())
    d_v2 = verify_deployment(
        None,
        "rev-1",
        operation_id="op-d",
        chain=chain_dir,
        start_record=start,
        base_generation=0,
        base_artefact_sha256=base_art,
        artefact_sha256=new_art,
        attempt_id=ATTEMPT_1,
    )
    assert d_v2.to_json()["schema"] == SCHEMA_V2 and d_v2.attempt_id == ATTEMPT_1
    d_v1 = verify_deployment(
        None,
        "rev-1",
        operation_id="op-d",
        chain=chain_dir,
        start_record=start,
        base_generation=0,
        base_artefact_sha256=base_art,
        artefact_sha256=new_art,
        attempt_id="att-legacy-1",
    )
    assert d_v1.to_json()["schema"] == SCHEMA and d_v1.attempt_id is None

    # 4. Migration verifier + CLI verify-result migration --attempt-id
    db = tmp_path / "app.db"
    conn = sqlite3.connect(db)
    try:
        conn.execute("CREATE TABLE schema_migrations (version TEXT)")
        conn.execute("INSERT INTO schema_migrations VALUES ('0001_init')")
        conn.commit()
    finally:
        conn.close()
    s_sha = schema_digest(db)
    m_v2 = verify_migration(db, "0001_init", s_sha, operation_id="op-m", attempt_id=ATTEMPT_1)
    assert m_v2.to_json()["schema"] == SCHEMA_V2 and m_v2.attempt_id == ATTEMPT_1

    args_m = parser.parse_args(
        [
            "verify-result",
            "migration",
            "--operation-id",
            "op-m",
            "--database",
            str(db),
            "--migration",
            "0001_init",
            "--schema-sha256",
            s_sha,
            "--attempt-id",
            ATTEMPT_1,
        ]
    )
    assert args_m.func(args_m) == 0
    out_m = json.loads(capsys.readouterr().out)
    assert out_m["schema"] == SCHEMA_V2 and out_m["attempt_id"] == ATTEMPT_1

    # 5. Run the component's real observing read and verify its projected state.
    from test_operations_component_state import PERSONAL, SUBJECT, ObservedWorld

    world = ObservedWorld(tmp_path, monkeypatch)
    read = plan_read(world.catalogue, world.target("setting.read"), PERSONAL)
    c_v2 = verify_component(
        read,
        projection_digest({"mode": "lax"}),
        operation_id="op-c",
        communication="confirmed_done",
        read_id="r1",
        subject=SUBJECT,
        grants_path=world.grants,
        journal=world.journal,
        timeout=HANG_GUARD_SECONDS,
        attempt_id=ATTEMPT_1,
    )
    assert c_v2.verifier == COMPONENT_VERIFIER
    assert c_v2.result == "verified"
    assert c_v2.to_json()["schema"] == SCHEMA_V2 and c_v2.attempt_id == ATTEMPT_1

    # 6. Validate the observer's v2 record after a real hub has accepted it.
    await _verify_observer_attempt(tmp_path)


async def _verify_observer_attempt(tmp_path: Path) -> None:
    repository = prepare_repository(tmp_path, git=git_executable())
    store = EventStore(tmp_path / "observer.db")
    store.append(
        EventKind.OPERATION_DECLARED,
        {
            "task_id": scene.TASK,
            "operation_id": "op-obs",
            "sender": scene.WORKER,
            "effect": "git_publication",
            "repository": "origin",
            "branch": "main",
            "revision": repository.commits.x,
            "intent_sha256": INTENT_SHA,
            "recorded_at": 1.0,
        },
        durable=True,
    )
    _seed_attempt(store, "op-obs", ATTEMPT_1, scene.WORKER, approval_seq=1)
    hub = SynapseHub(journal=store, acl_policy=_policy_with_executors_and_seal())
    async with running_hub(hub) as (_live, uri):
        async with HubSession(scene.CHECKER, uri) as session:
            observer = Observer(repository, session, scene.TASK)
            status = await observer.observe("op-obs", repository.commits.x, attempt_id=ATTEMPT_1)
            assert status == "accepted"
        records = [
            entry.payload
            for entry in store.read_all()
            if entry.kind == EventKind.OPERATION_VERIFIED
        ]
        assert len(records) == 1
        assert records[0]["operation_id"] == "op-obs"
        assert records[0]["schema"] == SCHEMA_V2
        assert records[0]["attempt_id"] == ATTEMPT_1
        assert records[0]["effect"] == "absent"
