# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — operation record requests, the ledger and the journal rows
"""Decode operation records exactly, bind them to one task, and journal only what was checked."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from synapse_channel.core.acl import CLAIM, OPERATION_EVIDENCE, Target
from synapse_channel.core.authorisation_intent import (
    INTENT_SCHEMA,
    AuthorisationIntentError,
    IntentStatement,
    compose_intent,
)
from synapse_channel.core.execution_outcome import ExecutionOutcome, OutcomeState
from synapse_channel.core.handlers import operation_records as handler
from synapse_channel.core.journal import EventKind
from synapse_channel.core.operation_records import (
    BUCKET_CLOSING_READBACK,
    BUCKET_GENERAL,
    BUCKET_RECONCILIATION,
    MAX_RECONCILIATION_BASE,
    MAX_RECONCILIATION_PER_ATTEMPT,
    MAX_RECORDS_PER_OPERATION,
    RECORD_DECLARE,
    REFUSED_INVALID,
    REFUSED_NOT_HOLDER,
    REFUSED_OPERATION_MISMATCH,
    REFUSED_RECORD_LIMIT,
    REFUSED_STALE_EPOCH,
    REFUSED_TASK_MISMATCH,
    REFUSED_UNKNOWN,
    REFUSED_VERIFIER_MISMATCH,
    OperationLedger,
    OperationRecordError,
    OperationRecordRequest,
    declaration_refusal,
    decode_operation_record,
    evidence_bucket,
    evidence_refusal,
    is_reconciliation_verification,
    readback_bucket,
    record_operation,
)
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.result_verification_record import ResultVerification
from synapse_channel.core.state_models import TaskClaim

SHA = "a" * 64
COMPONENT = {
    "host": "ws",
    "vendor": "acme",
    "component": "editor",
    "component_version": "1.2.3",
    "os": "linux",
    "transport": "cli",
    "observed_by": "setting.read",
    "expected_sha256": SHA,
}
REV = "b" * 40


def _declare(**changes: Any) -> dict[str, Any]:
    frame: dict[str, Any] = {
        "record": "declare",
        "task_id": "T",
        "operation_id": "op-1",
        "epoch": 3,
        "effect": "file",
        "effect_target": {"path": "out/result.txt", "sha256": SHA},
    }
    frame.update(changes)
    return frame


def _outcome_report(operation_id: str = "op-1") -> dict[str, object]:
    return ExecutionOutcome(
        operation_id, "worker_process", OutcomeState.CONFIRMED_DONE, "provider_process_exited"
    ).to_json()


def _verification(
    operation_id: str = "op-1",
    verifier: str = "file_change",
    evidence: dict[str, str] | None = None,
) -> dict[str, object]:
    return ResultVerification(
        operation_id,
        verifier,
        "confirmed_done",
        "observed",
        "verified",
        "content_matches",
        {"sha256": SHA, "path": "out/result.txt"} if evidence is None else evidence,
    ).to_json()


def _claim(**changes: Any) -> TaskClaim:
    fields: dict[str, Any] = {
        "task_id": "T",
        "owner": "P/worker",
        "note": "",
        "claimed_at": 100.0,
        "lease_expires_at": 200.0,
        "epoch": 3,
        "ownership_epoch": 2,
    }
    fields.update(changes)
    return TaskClaim(**fields)


@pytest.mark.parametrize(
    ("effect", "target"),
    [
        ("file", {"path": "a.txt", "sha256": SHA}),
        (
            "git_publication",
            {"repository": "git@github.com:org/repo.git", "branch": "main", "revision": REV},
        ),
        (
            "git_publication",
            {"repository": "ssh://git@host/repo", "branch": "a/b", "revision": REV},
        ),
        (
            "git_publication",
            {"repository": "https://github.com/org/repo", "branch": "main", "revision": REV},
        ),
        ("deployment", {"report": "/srv/app/health.json", "revision": "v1.2.3"}),
        ("migration", {"database": "/srv/app.db", "migration": "0042", "schema_sha256": SHA}),
        ("component_state", COMPONENT),
    ],
)
def test_each_effect_decodes_its_exact_target(effect: str, target: dict[str, str]) -> None:
    """Every supported effect keeps exactly its own identifiers."""
    request = decode_operation_record(
        _declare(effect=effect, effect_target=target, budget_remaining=0)
    )
    assert (request.record, request.effect, dict(request.target)) == (
        RECORD_DECLARE,
        effect,
        target,
    )
    assert (request.epoch, request.budget_remaining) == (3, 0)


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"record": "correction"}, "record must be one of"),
        ({"task_id": ""}, "task_id must be text"),
        ({"task_id": "T\n"}, "control characters"),
        ({"operation_id": "op 1"}, "operation_id has the wrong form"),
        ({"operation_id": "x" * 129}, "operation_id has the wrong form"),
        ({"effect": "email"}, "effect must be one of"),
        ({"epoch": 0}, "epoch must be an integer"),
        ({"epoch": True}, "epoch must be an integer"),
        ({"budget_remaining": -1}, "budget_remaining must be an integer"),
        ({"effect_target": ["a.txt"]}, "effect_target must be an object"),
        ({"effect_target": {"path": "a.txt", "sha256": "A" * 64}}, "sha256 has the wrong form"),
        ({"effect_target": {"path": "a.txt", "sha256": SHA, "extra": "x"}}, "names exactly"),
        (
            {
                "effect": "git_publication",
                "effect_target": {
                    "repository": "https://token@github.com/org/repo",
                    "branch": "main",
                    "revision": REV,
                },
            },
            "cannot carry a credential",
        ),
        (
            {
                "effect": "git_publication",
                "effect_target": {
                    "repository": "ssh://user:secret@host/repo",
                    "branch": "main",
                    "revision": REV,
                },
            },
            "cannot carry a credential",
        ),
        (
            {
                "effect": "git_publication",
                "effect_target": {
                    "repository": "https://github.com/org/repo?access_token=x",
                    "branch": "main",
                    "revision": REV,
                },
            },
            "query or fragment",
        ),
        (
            {
                "effect": "git_publication",
                "effect_target": {"repository": "repo", "branch": "-bad", "revision": REV},
            },
            "branch has the wrong form",
        ),
        (
            {
                "effect": "git_publication",
                "effect_target": {"repository": "repo", "branch": "main", "revision": 7},
            },
            "revision has the wrong form",
        ),
        (
            {
                "effect": "git_publication",
                "effect_target": {"repository": "repo", "branch": "main", "revision": "abc"},
            },
            "revision has the wrong form",
        ),
        (
            {"effect": "component_state", "effect_target": {**COMPONENT, "path": "x"}},
            "a component_state effect_target names exactly",
        ),
        (
            {"effect": "component_state", "effect_target": {**COMPONENT, "observed_by": "read"}},
            "observed_by has the wrong form",
        ),
        (
            {"effect": "component_state", "effect_target": {**COMPONENT, "observed_by": "A.b"}},
            "observed_by has the wrong form",
        ),
        (
            {"effect": "component_state", "effect_target": {**COMPONENT, "expected_sha256": "x"}},
            "expected_sha256 has the wrong form",
        ),
        (
            {"effect": "component_state", "effect_target": {**COMPONENT, "vendor": ""}},
            "vendor must be",
        ),
    ],
)
def test_a_malformed_declaration_is_refused(changes: dict[str, Any], message: str) -> None:
    """Each malformed field is refused without echoing the value."""
    with pytest.raises(OperationRecordError, match=message):
        decode_operation_record(_declare(**changes))


def test_outcome_and_verification_bodies_are_decoded_by_the_core_parsers() -> None:
    """A malformed body is refused as an operation record error."""
    outcome = decode_operation_record(
        {"record": "outcome", "task_id": "T", "operation_id": "op-1", "report": _outcome_report()}
    )
    assert outcome.outcome is not None and outcome.outcome.state is OutcomeState.CONFIRMED_DONE
    verified = decode_operation_record(
        {
            "record": "verification",
            "task_id": "T",
            "operation_id": "op-1",
            "verification": _verification(),
        }
    )
    assert verified.verification is not None and verified.verification.verified
    with pytest.raises(OperationRecordError, match="must be a JSON object"):
        decode_operation_record({"record": "outcome", "task_id": "T", "operation_id": "op-1"})
    with pytest.raises(OperationRecordError, match="not a synapse.result-verification.v1"):
        decode_operation_record(
            {
                "record": "verification",
                "task_id": "T",
                "operation_id": "op-1",
                "verification": {"schema": "x"},
            }
        )


def test_only_the_live_owner_at_its_epoch_or_anchor_may_declare() -> None:
    """The current epoch and the ownership anchor both qualify; nothing else does."""
    claim = _claim()
    assert declaration_refusal(claim, "P/worker", 3, 150.0) is None
    assert declaration_refusal(claim, "P/worker", 2, 150.0) is None
    assert declaration_refusal(claim, "P/worker", 1, 150.0) == REFUSED_STALE_EPOCH
    assert declaration_refusal(claim, "P/other", 3, 150.0) == REFUSED_NOT_HOLDER
    assert declaration_refusal(claim, "P/worker", 3, 200.0) == REFUSED_NOT_HOLDER
    assert declaration_refusal(None, "P/worker", 3, 150.0) == REFUSED_NOT_HOLDER


def _journal_declaration(store: EventStore, ledger: OperationLedger, **changes: Any) -> None:
    request = decode_operation_record(_declare(**changes))
    record_operation(store, request, sender="P/worker", snapshot_epoch=3, now=150.0)
    assert request.effect is not None
    ledger.declare(request.operation_id, request.task_id, request.effect)


def test_evidence_binds_to_its_declared_operation_task_and_verifier(tmp_path: Path) -> None:
    """Unknown, other-task, mismatched and over-limit evidence is refused."""
    store = EventStore(tmp_path / "hub.db")
    try:
        ledger = OperationLedger(store)
        _journal_declaration(store, ledger)

        def check(**frame: Any) -> str | None:
            return evidence_refusal(ledger, decode_operation_record(frame))

        good = {"record": "verification", "task_id": "T", "operation_id": "op-1"}
        assert check(**good, verification=_verification()) is None
        assert check(**{**good, "operation_id": "op-9"}, verification=_verification("op-9")) == (
            REFUSED_UNKNOWN
        )
        assert check(**{**good, "task_id": "U"}, verification=_verification()) == (
            REFUSED_TASK_MISMATCH
        )
        assert check(**good, verification=_verification("op-2")) == REFUSED_OPERATION_MISMATCH
        assert check(**good, verification=_verification(verifier="git_publication")) == (
            REFUSED_VERIFIER_MISMATCH
        )
        assert (
            check(record="outcome", task_id="T", operation_id="op-1", report=_outcome_report())
            is None
        )
        for _ in range(MAX_RECORDS_PER_OPERATION):
            ledger.add_record("op-1")
        assert check(**good, verification=_verification()) == REFUSED_RECORD_LIMIT
    finally:
        store.close()


def test_rows_carry_only_checked_fields_and_the_ledger_restores(tmp_path: Path) -> None:
    """Free-text evidence is dropped; a restarted hub knows the operation and its count."""
    path = tmp_path / "hub.db"
    store = EventStore(path)
    try:
        ledger = OperationLedger(store)
        _journal_declaration(store, ledger, budget_remaining=4)
        outcome = decode_operation_record(
            {
                "record": "outcome",
                "task_id": "T",
                "operation_id": "op-1",
                "report": _outcome_report(),
            }
        )
        record_operation(store, outcome, sender="P/worker", now=151.0)
        verified = decode_operation_record(
            {
                "record": "verification",
                "task_id": "T",
                "operation_id": "op-1",
                "verification": _verification(),
            }
        )
        record_operation(store, verified, sender="P/checker")
        declared, done, checked = store.read_since(
            0,
            kinds=(
                EventKind.OPERATION_DECLARED,
                EventKind.OPERATION_OUTCOME,
                EventKind.OPERATION_VERIFIED,
            ),
        )
        assert declared.payload == {
            "task_id": "T",
            "operation_id": "op-1",
            "sender": "P/worker",
            "recorded_at": 150.0,
            "effect": "file",
            "path": "out/result.txt",
            "sha256": SHA,
            "snapshot_epoch": 3,
            "budget_remaining": 4,
        }
        assert (done.payload["state"], done.payload["boundary"]) == (
            "confirmed_done",
            "worker_process",
        )
        assert checked.payload["evidence"] == {"sha256": SHA}
        assert (checked.payload["sender"], checked.payload["result"]) == ("P/checker", "verified")
    finally:
        store.close()
    reopened = EventStore(path)
    try:
        restored = OperationLedger(reopened)
        assert (restored.task_of("op-1"), restored.effect_of("op-1")) == ("T", "file")
        assert (restored.records_of("op-1"), restored.reconciliation_records_of("op-1")) == (1, 1)
        assert (
            restored.task_of("op-x"),
            restored.effect_of("op-x"),
            restored.records_of("op-x"),
        ) == (
            None,
            None,
            0,
        )
    finally:
        reopened.close()


def test_a_verification_keeps_a_32_hex_attempt_id(tmp_path: Path) -> None:
    """A Git attempt id is journalled; the same length under another key is not."""
    attempt = "b" * 32
    store = EventStore(tmp_path / "hub.db")
    try:
        ledger = OperationLedger(store)
        _journal_declaration(store, ledger)
        verified = decode_operation_record(
            {
                "record": "verification",
                "task_id": "T",
                "operation_id": "op-1",
                "verification": _verification(
                    evidence={
                        "sha256": SHA,
                        "commit": "a" * 40,
                        "attempt_id": attempt,
                        "note": "c" * 32,
                        "short": "d" * 31,
                        "upper": "e" * 31 + "F",
                        "path": "out/result.txt",
                    }
                ),
            }
        )
        record_operation(store, verified, sender="P/checker")
        (checked,) = store.read_since(0, kinds=(EventKind.OPERATION_VERIFIED,))
        assert checked.payload["evidence"] == {
            "sha256": SHA,
            "commit": "a" * 40,
            "attempt_id": attempt,
        }
    finally:
        store.close()


def test_a_restored_component_state_declaration_keeps_its_whole_target(tmp_path: Path) -> None:
    """After a restart the ledger names the component, its observing read and the digest."""
    store = EventStore(tmp_path / "hub.db")
    try:
        row = {"task_id": "T", "operation_id": "op-c", "sender": "P/worker"}
        store.append(
            EventKind.OPERATION_DECLARED, {**row, "effect": "component_state", **COMPONENT}
        )
        restored = OperationLedger(store)
        assert restored.effect_of("op-c") == "component_state"
        assert restored.target_of("op-c") == COMPONENT
    finally:
        store.close()


def test_the_ledger_skips_malformed_rows_and_starts_empty_without_a_journal(tmp_path: Path) -> None:
    """Rows without an id, task or effect do not create operations."""
    assert OperationLedger(None).task_of("op-1") is None
    store = EventStore(tmp_path / "hub.db")
    try:
        store.append(EventKind.OPERATION_DECLARED, {"task_id": "T", "effect": "file"})
        store.append(EventKind.OPERATION_DECLARED, {"operation_id": "op-2", "task_id": 5})
        store.append(EventKind.OPERATION_VERIFIED, {"operation_id": "op-3"})
        ledger = OperationLedger(store)
        assert (ledger.task_of("op-2"), ledger.records_of("op-3")) == (None, 0)
    finally:
        store.close()


def test_requests_built_without_their_fields_are_refused_not_journalled(tmp_path: Path) -> None:
    """A request object missing its body or epoch is never written."""
    store = EventStore(tmp_path / "hub.db")
    try:
        ledger = OperationLedger(store)
        bare = OperationRecordRequest("declare", "T", "op-1")
        verdict = handler._declare(store, ledger, _claim(), "P/worker", bare)
        assert (verdict.status, verdict.reason) == ("refused", REFUSED_INVALID)
        with pytest.raises(OperationRecordError, match="carries an outcome or a verification"):
            record_operation(store, OperationRecordRequest("verification", "T", "op-1"), sender="x")
        assert store.max_seq() == 0
    finally:
        store.close()


def test_the_acl_mapping_names_claim_for_a_declaration_and_evidence_otherwise() -> None:
    """A loaded policy's claim rule governs declarations; evidence uses its own verb."""
    assert handler.operation_record_access({"record": "declare", "task_id": "T"}) == [
        (CLAIM, Target("claim", "T"))
    ]
    assert handler.operation_record_access({"record": "outcome", "task_id": "T"}) == [
        (OPERATION_EVIDENCE, Target("claim", "T"))
    ]


def _statement() -> dict[str, Any]:
    return {
        "schema": INTENT_SCHEMA,
        "pre_state": SHA,
        "recovery_class": "restorable",
        "deadline": 2_000_000_000,
        "budget": "reservation:pool-1",
        "egress": ["https://api.example.com:443"],
        "tool": {"name": "writer", "version": "2"},
        "arguments_sha256": SHA,
        "rule_generation": "sha256:" + SHA,
        "required_assurance": "isolated",
    }


def test_a_declaration_row_keeps_the_composed_intent_beside_the_checked_fields(
    tmp_path: Path,
) -> None:
    """The statement decodes with the declaration; the row adds the intent and its digest."""
    request = decode_operation_record(_declare(intent=_statement()))
    assert isinstance(request.intent, IntentStatement)
    assert request.intent.document["budget"] == "reservation:pool-1"
    intent = compose_intent(
        request.intent,
        task_id="T",
        operation_id="op-1",
        effect="file",
        target=request.target,
        actor="P/worker",
    )
    store = EventStore(tmp_path / "hub.db")
    try:
        record_operation(
            store, request, sender="P/worker", snapshot_epoch=3, now=150.0, intent=intent
        )
        (row,) = store.read_since(0, kinds=(EventKind.OPERATION_DECLARED,))
        assert row.payload["intent"] == intent.document
        assert row.payload["intent_sha256"] == intent.sha256
        assert (row.payload["path"], row.payload["snapshot_epoch"]) == ("out/result.txt", 3)
    finally:
        store.close()


def test_an_intent_is_checked_on_a_declaration_and_belongs_to_no_other_record(
    tmp_path: Path,
) -> None:
    """A malformed statement is refused; evidence records neither read nor journal one."""
    with pytest.raises(AuthorisationIntentError, match="schema"):
        decode_operation_record(_declare(intent={**_statement(), "schema": "other"}))
    outcome = decode_operation_record(
        {
            "record": "outcome",
            "task_id": "T",
            "operation_id": "op-1",
            "report": _outcome_report(),
            "intent": _statement(),
        }
    )
    assert outcome.intent is None
    declared = decode_operation_record(_declare(intent=_statement()))
    assert declared.intent is not None
    intent = compose_intent(
        declared.intent,
        task_id="T",
        operation_id="op-1",
        effect="file",
        target=declared.target,
        actor="P/worker",
    )
    store = EventStore(tmp_path / "hub.db")
    try:
        with pytest.raises(OperationRecordError, match="only a declaration"):
            record_operation(store, outcome, sender="P/checker", intent=intent)
        assert not store.read_since(0)
    finally:
        store.close()


def test_chained_deployment_and_prestate_migration_targets_round_trip_and_legacy_rows_replay(
    tmp_path: Path,
) -> None:
    """Both new shapes journal and replay every field, while legacy rows replay unchanged."""
    zeros = "0" * 64
    other_sha = "c" * 64
    chained_zero = {
        "chain": "/srv/app/generations",
        "start_record": "/srv/app/started.json",
        "base_generation": "0",
        "base_artefact_sha256": zeros,
        "artefact_sha256": SHA,
        "revision": "v2.0.0",
    }
    chained_next = {
        "chain": "/srv/app/generations",
        "start_record": "/srv/app/started.json",
        "base_generation": "9" * 18,
        "base_artefact_sha256": SHA,
        "artefact_sha256": other_sha,
        "revision": "v2.0.1",
    }
    migration_pre = {
        "database": "/srv/app.db",
        "migration": "0043",
        "base_schema_sha256": SHA,
        "schema_sha256": other_sha,
    }
    legacy_deploy = {"report": "/srv/app/health.json", "revision": "v1.0.0"}
    legacy_migration = {"database": "/srv/app.db", "migration": "0042", "schema_sha256": SHA}

    store = EventStore(tmp_path / "hub.db")
    try:
        store.append(
            EventKind.OPERATION_DECLARED,
            {
                "task_id": "T",
                "operation_id": "op-leg-dep",
                "sender": "P/worker",
                "recorded_at": 1.0,
                "effect": "deployment",
                "snapshot_epoch": 1,
                **legacy_deploy,
            },
        )
        store.append(
            EventKind.OPERATION_DECLARED,
            {
                "task_id": "T",
                "operation_id": "op-leg-mig",
                "sender": "P/worker",
                "recorded_at": 2.0,
                "effect": "migration",
                "snapshot_epoch": 1,
                **legacy_migration,
            },
        )
        for op_id, effect, target in (
            ("op-ch-0", "deployment", chained_zero),
            ("op-ch-1", "deployment", chained_next),
            ("op-mig-pre", "migration", migration_pre),
        ):
            req = decode_operation_record(
                _declare(operation_id=op_id, effect=effect, effect_target=target)
            )
            assert dict(req.target) == target
            record_operation(store, req, sender="P/worker", snapshot_epoch=3, now=10.0)
        restored = OperationLedger(store)
    finally:
        store.close()

    assert restored.target_of("op-leg-dep") == legacy_deploy
    assert restored.target_of("op-leg-mig") == legacy_migration
    assert restored.target_of("op-ch-0") == chained_zero
    assert restored.target_of("op-ch-1") == chained_next
    assert restored.target_of("op-mig-pre") == migration_pre


_BOTH_DEPLOYMENT_SHAPES = (
    "['report', 'revision'] or "
    "['artefact_sha256', 'base_artefact_sha256', 'base_generation', "
    "'chain', 'revision', 'start_record']"
)
_BOTH_MIGRATION_SHAPES = (
    "['database', 'migration', 'schema_sha256'] or "
    "['base_schema_sha256', 'database', 'migration', 'schema_sha256']"
)


@pytest.mark.parametrize(
    ("effect", "target", "expected"),
    [
        (
            "deployment",
            {
                "report": "/srv/app/health.json",
                "chain": "/srv/app/generations",
                "start_record": "/srv/app/started.json",
                "base_generation": "0",
                "base_artefact_sha256": "0" * 64,
                "artefact_sha256": SHA,
                "revision": "v1",
            },
            _BOTH_DEPLOYMENT_SHAPES,
        ),
        (
            "deployment",
            {
                "chain": "/srv/app/generations",
                "base_generation": "0",
                "base_artefact_sha256": "0" * 64,
                "artefact_sha256": SHA,
                "revision": "v1",
            },
            _BOTH_DEPLOYMENT_SHAPES,
        ),
        (
            "deployment",
            {"report": "/srv/app/health.json", "chain": "/srv/app/generations", "revision": "v1"},
            _BOTH_DEPLOYMENT_SHAPES,
        ),
        (
            "deployment",
            {"chain": "/srv/app/generations", "revision": "v1"},
            _BOTH_DEPLOYMENT_SHAPES,
        ),
        (
            "migration",
            {"database": "/srv/app.db", "migration": "0042", "base_schema_sha256": SHA},
            _BOTH_MIGRATION_SHAPES,
        ),
        (
            "migration",
            {
                "database": "/srv/app.db",
                "migration": "0042",
                "base_schema_sha256": SHA,
                "schema_sha256": SHA,
                "extra": "x",
            },
            _BOTH_MIGRATION_SHAPES,
        ),
        (
            "deployment",
            {
                "chain": "/srv/app/generations",
                "start_record": "/srv/app/started.json",
                "base_generation": "0",
                "base_artefact_sha256": SHA,
                "artefact_sha256": SHA,
                "revision": "v1",
            },
            "64 zeros",
        ),
    ],
)
def test_mixed_target_shapes_and_non_zero_empty_chain_digest_are_refused(
    effect: str, target: dict[str, Any], expected: str
) -> None:
    """Mixed key sets name both valid shapes; generation 0 requires 64 zeros."""
    with pytest.raises(OperationRecordError, match=re.escape(expected)):
        decode_operation_record(_declare(effect=effect, effect_target=target))


@pytest.mark.parametrize(
    "bad_generation",
    ["-1", "01", "00", "1e3", "+1", " 1", "1 ", "1" + "0" * 18, 0, 1],
)
def test_base_generation_refuses_non_canonical_or_non_string_forms(bad_generation: object) -> None:
    """Only canonical decimal strings '0' or '[1-9][0-9]{0,17}' pass."""
    target = {
        "chain": "/srv/app/generations",
        "start_record": "/srv/app/started.json",
        "base_generation": bad_generation,
        "base_artefact_sha256": "0" * 64,
        "artefact_sha256": SHA,
        "revision": "v1",
    }
    with pytest.raises(OperationRecordError, match="base_generation has the wrong form"):
        decode_operation_record(_declare(effect="deployment", effect_target=target))


def test_reconciliation_reserve_isolates_declarer_enforces_bound_and_replays_in_order(
    tmp_path: Path,
) -> None:
    """Independent reconciling verifications use a per-attempt reserve restored in order."""
    from synapse_channel.core.operation_attempts import OperationFact

    # Pure classifier covers every guard and pre-/post-close not_verified.
    assert not is_reconciliation_verification(
        sender="", declarer="P/w", effect="observed", result="verified", closed=False
    )
    assert not is_reconciliation_verification(
        sender="Q/c", declarer=None, effect="observed", result="verified", closed=False
    )
    assert not is_reconciliation_verification(
        sender="P/w", declarer="P/w", effect="observed", result="verified", closed=False
    )
    assert not is_reconciliation_verification(
        sender="Q/c", declarer="P/w", effect="unknown", result="not_checked", closed=False
    )
    assert not is_reconciliation_verification(
        sender="Q/c", declarer="P/w", effect="unknown", result="not_verified", closed=False
    )
    assert is_reconciliation_verification(
        sender="Q/c", declarer="P/w", effect="unknown", result="not_verified", closed=True
    )
    assert is_reconciliation_verification(
        sender="Q/c", declarer="P/w", effect="absent", result="not_verified", closed=False
    )
    assert is_reconciliation_verification(
        sender="Q/c", declarer="P/w", effect="observed", result="verified", closed=False
    )
    assert (
        readback_bucket("sealed"),
        readback_bucket("unsealable"),
        readback_bucket("unread"),
    ) == (
        BUCKET_CLOSING_READBACK,
        BUCKET_CLOSING_READBACK,
        BUCKET_GENERAL,
    )

    ledger = OperationLedger(None)
    assert (
        ledger.declarer_of("missing"),
        ledger.records_of("missing"),
        ledger.seal_records_of("missing"),
        ledger.closing_readback_records_of("missing"),
        ledger.reconciliation_records_of("missing"),
        ledger.seal_limit_of("missing"),
        ledger.closing_readback_limit_of("missing"),
        ledger.reconciliation_limit_of("missing"),
    ) == (None, 0, 0, 0, 0, 0, 0, MAX_RECONCILIATION_BASE)

    # declarer_of falls back to AttemptLedger when declare() omitted declarer.
    ledger.declare("op-1", "T1", "file")
    ledger.attempts.note_declaration("op-1", OperationFact("T1", "P/worker", None, None, 1.0))
    assert ledger.declarer_of("op-1") == "P/worker"
    for _ in range(MAX_RECORDS_PER_OPERATION):
        ledger.add_record("op-1")

    def ver_req(effect: str, result: str) -> OperationRecordRequest:
        return decode_operation_record(
            {
                "record": "verification",
                "task_id": "T1",
                "operation_id": "op-1",
                "verification": ResultVerification(
                    "op-1", "file_change", "unknown", effect, result, "check"
                ).to_json(),
            }
        )

    observed = ver_req("observed", "verified")
    not_checked = ver_req("unknown", "not_checked")
    assert evidence_bucket(ledger, observed, sender="P/worker") == BUCKET_GENERAL
    assert evidence_bucket(ledger, not_checked, sender="Q/checker") == BUCKET_GENERAL
    assert evidence_bucket(ledger, observed, sender="Q/checker") == BUCKET_RECONCILIATION
    assert evidence_refusal(ledger, observed, sender="P/worker") == REFUSED_RECORD_LIMIT
    assert evidence_refusal(ledger, not_checked, sender="Q/checker") == REFUSED_RECORD_LIMIT
    assert evidence_refusal(ledger, observed, sender="Q/checker") is None

    # Exact reconciliation bound: 2 at k=0, 4 at k=1; past the bound refuses record_limit.
    for _ in range(MAX_RECONCILIATION_BASE):
        assert evidence_refusal(ledger, observed, sender="Q/checker") is None
        ledger.add_reconciliation_record("op-1")
    assert evidence_refusal(ledger, observed, sender="Q/checker") == REFUSED_RECORD_LIMIT
    ledger.attempts.open_attempt("op-1", "a" * 32, executor="P/worker", approval_seq=1)
    assert ledger.reconciliation_limit_of("op-1") == (
        MAX_RECONCILIATION_BASE + MAX_RECONCILIATION_PER_ATTEMPT
    )
    for _ in range(MAX_RECONCILIATION_PER_ATTEMPT):
        assert evidence_refusal(ledger, observed, sender="Q/checker") is None
        ledger.add_reconciliation_record("op-1")
    assert evidence_refusal(ledger, observed, sender="Q/checker") == REFUSED_RECORD_LIMIT

    # In-order replay restore: unknown/not_verified before close counts in general;
    # the same row after close counts in reconciliation; declarer verified never closes.
    store = EventStore(tmp_path / "restore.db")
    try:
        store.append(
            EventKind.OPERATION_DECLARED,
            {
                "operation_id": "op-1",
                "task_id": "T1",
                "effect": "file",
                "sender": "P/worker",
                "recorded_at": 10.0,
            },
        )
        store.append(
            EventKind.OPERATION_OUTCOME,
            {"operation_id": "op-1", "sender": "P/worker", "state": "unknown"},
        )
        # Before close: unknown + not_verified -> general bucket.
        store.append(
            EventKind.OPERATION_VERIFIED,
            {
                "operation_id": "op-1",
                "sender": "Q/checker",
                "effect": "unknown",
                "result": "not_verified",
            },
        )
        # Declarer self-verification -> general bucket, does not close.
        store.append(
            EventKind.OPERATION_VERIFIED,
            {
                "operation_id": "op-1",
                "sender": "P/worker",
                "effect": "observed",
                "result": "verified",
            },
        )
        # Independent closing verification -> reconciliation bucket and closes op-1 at this seq.
        store.append(
            EventKind.OPERATION_VERIFIED,
            {
                "operation_id": "op-1",
                "sender": "Q/checker",
                "effect": "observed",
                "result": "verified",
            },
        )
        # After close: unknown + not_verified -> reconciliation bucket (post-close contradiction).
        store.append(
            EventKind.OPERATION_VERIFIED,
            {
                "operation_id": "op-1",
                "sender": "Q/checker",
                "effect": "unknown",
                "result": "not_verified",
            },
        )
        store.append(
            EventKind.OPERATION_SEALED,
            {"operation_id": "op-1", "sender": "R/recovery", "attempt_id": "a" * 32},
        )
        store.append(
            EventKind.OPERATION_STOP_READBACK,
            {"operation_id": "op-1", "sender": "R/recovery", "result": "unread"},
        )
        store.append(
            EventKind.OPERATION_STOP_READBACK,
            {"operation_id": "op-1", "sender": "R/recovery", "result": "sealed"},
        )
        store.append(
            EventKind.OPERATION_STOP_READBACK,
            {"operation_id": "op-1", "sender": "R/recovery", "result": "unsealable"},
        )
        # Without a stop, an applied read-back draws from the reserve of the seals.
        for stop_seq in ({}, {"stop_seq": 9}):
            store.append(
                EventKind.OPERATION_STOP_READBACK,
                {"operation_id": "op-1", "sender": "R/recovery", "result": "applied", **stop_seq},
            )
        restored = OperationLedger(store)
    finally:
        store.close()
    assert restored.declarer_of("op-1") == "P/worker"
    assert restored.records_of("op-1") == 4
    assert restored.seal_records_of("op-1") == 2
    assert restored.closing_readback_records_of("op-1") == 3
    assert restored.reconciliation_records_of("op-1") == 2


def test_the_limit_is_named_only_when_nothing_else_is_wrong() -> None:
    """The hub ends an attempt for a lost contradiction, so the limit may hide no other fault."""
    ledger = OperationLedger(None)
    ledger.declare("op-1", "T1", "file")
    for _ in range(MAX_RECORDS_PER_OPERATION):
        ledger.add_record("op-1")

    def refusal(verifier: str = "file_change", about: str = "op-1", task: str = "T1") -> str | None:
        seen = ResultVerification(about, verifier, "unknown", "unknown", "not_checked", "check")
        request = {"record": "verification", "task_id": task, "operation_id": "op-1"}
        decoded = decode_operation_record({**request, "verification": seen.to_json()})
        return evidence_refusal(ledger, decoded, sender="Q/checker")

    assert refusal() == REFUSED_RECORD_LIMIT
    assert refusal(verifier="git_publication") == REFUSED_VERIFIER_MISMATCH
    assert refusal(about="op-2") == REFUSED_OPERATION_MISMATCH
    assert refusal(task="T2") == REFUSED_TASK_MISMATCH
