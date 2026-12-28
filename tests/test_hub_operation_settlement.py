# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the settlement of an attempt through the messages of a real hub
"""A real hub admits an attempt, keeps its custody, and refuses everything else.

Each test speaks to a listening hub over its socket and reads what the hub wrote into
its journal. The digest of an admission is computed here from the published rule, not
with the function of the hub.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import pytest

import operation_attempt_scenario as scene
import settlement_scenario as settle
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel.core.acl import (
    BOARD,
    OPERATION_ADMIT,
    OPERATION_CUSTODY,
    OPERATION_SEAL,
    AclRule,
)
from synapse_channel.core.attempt_markers import LANDED, AttemptMarker
from synapse_channel.core.coordination_settlement import CoordinationSettlementLedger
from synapse_channel.core.execution_outcome import OutcomeState
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType

DIGESTED = (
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


@pytest.fixture
def store(tmp_path: Path) -> Iterator[EventStore]:
    """Yield the journal of the hub and close it afterwards."""
    journal = EventStore(tmp_path / "hub.db")
    yield journal
    journal.close()


def published_digest(row: Mapping[str, Any]) -> str:
    """Return the digest that the protocol page states for an admission row.

    Every member here is an integer or text without a character that JSON escapes, so
    the sorted, compact form of the standard library equals the canonical form.
    """
    named = {name: row[name] for name in DIGESTED}
    document = {"domain": "synapse.operation-admission.v2", **named}
    text = json.dumps(document, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("ascii")).hexdigest()


async def test_a_verified_attempt_is_admitted_retained_and_withdrawn(store: EventStore) -> None:
    """Follow one attempt through every row that its settlement may have."""
    async with settle.ended(store) as (run, seen):
        before = await run.status()
        assert (before["answer"], before["eligible"], before["reason"]) == (
            "status",
            False,
            "not_admitted",
        )
        assert (before["observation_seq"], before["admission_index"]) == (seen, 0)
        assert before["intent_sha256"] == run.digest

        admitted = await run.ask(
            settle.ADMITTER, MessageType.OPERATION_ADMISSION, "admit", **run.admission(seen)
        )
        ((seq, kind, row),) = run.rows()
        assert (admitted["answer"], admitted["seq"]) == ("recorded", seq)
        assert kind == EventKind.OPERATION_ADMISSION
        assert row == {
            "schema": "synapse.operation-admission.v2",
            **run.admission(seen),
            "intent_sha256": run.digest,
            "sender": settle.ADMITTER,
            "admission_sha256": published_digest(row),
        }
        assert admitted["admission_sha256"] == row["admission_sha256"]

        kept_fields = run.custody(row["admission_sha256"])
        kept = await run.ask(
            settle.CUSTODIAN, MessageType.OPERATION_CUSTODY, "retain", **kept_fields
        )
        retained = run.rows()[-1]
        assert (kept["answer"], kept["seq"]) == ("recorded", retained[0])
        assert retained[1:] == (
            EventKind.OPERATION_CUSTODY,
            {
                **kept_fields,
                "submission_id": f"{scene.OPERATION}:{run.attempt}",
                "disposition": "retained",
                "reason": "",
                "sender": settle.CUSTODIAN,
            },
        )
        settled = await run.status()
        assert (settled["eligible"], settled["reason"]) == (True, "eligible")
        assert (settled["admission_index"], settled["custody_disposition"]) == (1, "retained")

        named = run.about(admission_sha256=row["admission_sha256"], reason="the disk is replaced")
        gone = await run.ask(
            settle.CUSTODIAN, MessageType.OPERATION_CUSTODY_WITHDRAWAL, "withdraw", **named
        )
        withdrawn = run.rows()[-1]
        assert (gone["answer"], gone["seq"]) == ("recorded", withdrawn[0])
        assert withdrawn[2] == {
            **retained[2],
            "disposition": "withdrawn",
            "reason": "the disk is replaced",
        }
        assert (await run.status())["eligible"] is False
    assert len(run.rows()) == 3


async def test_the_same_request_gets_the_same_answer_and_adds_no_row(store: EventStore) -> None:
    """Repeat each request with its key, and the custody ones with a new key too."""
    async with settle.ended(store) as (run, seen):
        admit = (settle.ADMITTER, MessageType.OPERATION_ADMISSION)
        first = await run.ask(*admit, "admit", **run.admission(seen))
        again = await run.ask(*admit, "admit", **run.admission(seen))
        assert first.pop("live") == {"replayed": False}
        assert again.pop("live") == {"replayed": True}
        assert {name: again[name] for name in ("answer", "seq", "admission_sha256")} == {
            name: first[name] for name in ("answer", "seq", "admission_sha256")
        }
        digest = first["admission_sha256"]
        keep = (settle.CUSTODIAN, MessageType.OPERATION_CUSTODY)
        kept = await run.ask(*keep, "retain", **run.custody(digest))
        repeated = await run.ask(*keep, "retain-2", **run.custody(digest))
        assert (repeated["answer"], repeated["seq"]) == ("already_recorded", kept["seq"])
        named = run.about(admission_sha256=digest, reason="moved")
        withdraw = (settle.CUSTODIAN, MessageType.OPERATION_CUSTODY_WITHDRAWAL)
        gone = await run.ask(*withdraw, "withdraw", **named)
        repeated = await run.ask(*withdraw, "withdraw-2", **named)
        assert (repeated["answer"], repeated["seq"]) == ("already_recorded", gone["seq"])
    assert len(run.rows()) == 3


async def test_a_refusal_is_not_kept_and_the_request_is_decided_again(store: EventStore) -> None:
    """The reason for a refusal can go away, so the same key is no obstacle later."""
    async with settle.bench(store) as run:
        await run.open()
        admit = (settle.ADMITTER, MessageType.OPERATION_ADMISSION, "admit")
        early = await run.ask(*admit, **run.admission(1))
        assert (early["answer"], early["seq"]) == ("attempt_not_ended", 0)
        await run.end()
        unseen = await run.ask(*admit, **run.admission(1))
        assert unseen["answer"] == "stale_state"
        seen = await run.observe()
        recorded = await run.ask(*admit, **run.admission(seen))
        assert (recorded["answer"], recorded["live"]) == ("recorded", {"replayed": False})
    assert [row[0] for row in run.rows()] == [recorded["seq"]]


async def test_a_correction_after_custody_leaves_only_the_withdrawal(store: EventStore) -> None:
    """A refused correction ends the eligibility; the retained row is withdrawn by its digest."""
    async with settle.ended(store) as (run, seen):
        admit = (settle.ADMITTER, MessageType.OPERATION_ADMISSION)
        first = (await run.ask(*admit, "admit", **run.admission(seen)))["admission_sha256"]
        keep = (settle.CUSTODIAN, MessageType.OPERATION_CUSTODY)
        await run.ask(*keep, "retain", **run.custody(first))
        corrected = await run.ask(
            *admit,
            "correct",
            **run.admission(
                seen, admission_index=1, verdict="refused", reason="evidence_incomplete"
            ),
        )
        assert corrected["answer"] == "recorded"
        second = corrected["admission_sha256"]
        state = await run.status()
        assert (state["eligible"], state["reason"], state["custody_disposition"]) == (
            False,
            "not_admitted",
            "retained",
        )
        third = run.admission(seen, admission_index=2)
        assert (await run.ask(*admit, "third", **third))["answer"] == "correction_limit_reached"
        other = await run.ask(*keep, "again", **run.custody(second))
        assert other["answer"] == "custody_already_recorded"
        withdraw = (settle.CUSTODIAN, MessageType.OPERATION_CUSTODY_WITHDRAWAL)
        wrong = run.about(admission_sha256=second, reason="refused")
        assert (await run.ask(*withdraw, "wrong", **wrong))["answer"] == "admission_digest_mismatch"
        right = run.about(admission_sha256=first, reason="refused")
        assert (await run.ask(*withdraw, "right", **right))["answer"] == "recorded"
    assert [row[2].get("disposition", row[2].get("verdict")) for row in run.rows()] == [
        "admitted",
        "retained",
        "refused",
        "withdrawn",
    ]


async def test_each_refusal_of_an_admission_names_its_reason(store: EventStore) -> None:
    """Change one thing of a right request at a time; the journal stays as it is."""
    also = AclRule(OPERATION_ADMIT, "claim", "T*", "P", "the project of the worker too")
    async with settle.ended(store, grants=settle.policy(also)) as (run, seen):
        right = run.admission(seen)
        no_reason = {"verdict": "refused", "reason": ""}
        cases: tuple[tuple[str, dict[str, Any], str], ...] = (
            (settle.ADMITTER, {"evidence_bundle_sha256": "5" * 63}, "invalid_request"),
            (settle.ADMITTER, {"authenticated": True}, "invalid_request"),
            (settle.ADMITTER, no_reason, "invalid_request"),
            (scene.WORKER, {}, "actor_forbidden"),
            (settle.CUSTODIAN, {}, "not_authorised"),
            (scene.CHECKER, {}, "not_authorised"),
            (settle.ADMITTER, {"operation_id": "op-2"}, "unknown_operation"),
            (settle.ADMITTER, {"task_id": "T2"}, "unknown_operation"),
            (settle.ADMITTER, {"attempt_id": "f" * 32}, "unknown_attempt"),
            (settle.ADMITTER, {"observation_seq": seen - 1}, "stale_state"),
            (settle.ADMITTER, {"admission_index": 1}, "stale_state"),
            (settle.ADMITTER, {"parent_generation": 1}, "stale_state"),
        )
        for number, (seat, changes, expected) in enumerate(cases):
            answer = await run.ask(
                seat, MessageType.OPERATION_ADMISSION, f"case-{number}", **(right | changes)
            )
            assert (answer["answer"], answer["seq"]) == (expected, 0), (changes, answer)
        assert run.rows() == []
        await run.ask(settle.ADMITTER, MessageType.OPERATION_ADMISSION, "right", **right)
        same = await run.ask(
            settle.ADMITTER,
            MessageType.OPERATION_ADMISSION,
            "same",
            **(right | {"admission_index": 1}),
        )
        assert same["answer"] == "redundant_verdict"
        assert len(run.rows()) == 1


async def test_each_refusal_of_a_custody_names_its_reason(store: EventStore) -> None:
    """Refuse a custody without an admission, of another one, and by the wrong caller."""
    also = AclRule(OPERATION_CUSTODY, "claim", "T*", "P", "the project of the worker too")
    async with settle.ended(store, grants=settle.policy(also)) as (run, seen):
        keep, withdraw = MessageType.OPERATION_CUSTODY, MessageType.OPERATION_CUSTODY_WITHDRAWAL
        unknown = "7" * 64
        named = run.about(admission_sha256=unknown, reason="nothing is kept")
        early = await run.ask(settle.CUSTODIAN, keep, "early", **run.custody(unknown))
        assert early["answer"] == "no_admitted_row"
        nothing = await run.ask(settle.CUSTODIAN, withdraw, "nothing", **named)
        assert nothing["answer"] == "no_retained_custody"
        digest = (
            await run.ask(
                settle.ADMITTER, MessageType.OPERATION_ADMISSION, "admit", **run.admission(seen)
            )
        )["admission_sha256"]
        cases = (
            (settle.CUSTODIAN, run.custody(unknown), "admission_digest_mismatch"),
            (settle.CUSTODIAN, run.custody(digest, candidate_id="main"), "invalid_request"),
            (settle.CUSTODIAN, run.custody(digest, submission_id="x"), "invalid_request"),
            (settle.ADMITTER, run.custody(digest), "not_authorised"),
            (scene.WORKER, run.custody(digest), "actor_forbidden"),
        )
        for number, (seat, fields, expected) in enumerate(cases):
            answer = await run.ask(seat, keep, f"case-{number}", **fields)
            assert (answer["answer"], answer["seq"]) == (expected, 0), (fields, answer)
        await run.ask(settle.CUSTODIAN, keep, "right", **run.custody(digest))
        other = run.custody(digest, custody_id="result-" + "8" * 32)
        assert (await run.ask(settle.CUSTODIAN, keep, "other", **other))["answer"] == (
            "custody_already_recorded"
        )
        assert len(run.rows()) == 2


async def test_an_unclear_observation_admits_nothing(store: EventStore) -> None:
    """After an unclear observation only a refusal is possible, and it is a row."""
    async with settle.bench(store) as run:
        await run.open()
        await run.end()
        seen = await run.observe("unknown")
        admit = (settle.ADMITTER, MessageType.OPERATION_ADMISSION)
        answer = await run.ask(*admit, "admit", **run.admission(seen))
        assert answer["answer"] == "observation_not_decisive"
        refused = run.admission(seen, verdict="refused", reason="not_observed")
        assert (await run.ask(*admit, "refuse", **refused))["answer"] == "recorded"
        assert (await run.status())["eligible"] is False
        later = await run.observe()
        corrected = await run.ask(*admit, "correct", **run.admission(later, admission_index=1))
        assert corrected["answer"] == "recorded"
    assert [row[2]["verdict"] for row in run.rows()] == ["refused", "admitted"]


async def test_two_admitters_at_once_leave_one_row(store: EventStore) -> None:
    """The one that comes second is told that the state it read is old."""
    also = AclRule(OPERATION_ADMIT, "claim", "T*", "CUST", "a second admitter")
    async with settle.ended(store, grants=settle.policy(also)) as (run, seen):
        answers = await asyncio.gather(
            *(
                run.ask(seat, MessageType.OPERATION_ADMISSION, "both", **run.admission(seen))
                for seat in (settle.ADMITTER, settle.CUSTODIAN)
            )
        )
        assert sorted(answer["answer"] for answer in answers) == ["recorded", "stale_state"]
    assert len(run.rows()) == 1


async def test_a_key_that_comes_back_with_another_content_is_refused(store: EventStore) -> None:
    """The stored answer belongs to one request; the hub names the conflict instead."""
    async with settle.ended(store) as (run, seen):
        handle = run.seats[settle.ADMITTER]
        await run.ask(
            settle.ADMITTER, MessageType.OPERATION_ADMISSION, "admit", **run.admission(seen)
        )
        changed = run.admission(seen, statement_sha256="9" * 64)
        conflict = await scene.answer(
            handle,
            lambda: handle.agent.send_message(
                MessageType.OPERATION_ADMISSION, idem_key="admit", **changed
            ),
            lambda frame: "conflict" in json.dumps(frame),
        )
        assert conflict["type"] == MessageType.ERROR
    assert len(run.rows()) == 1


async def test_a_hub_without_credentials_settles_for_nobody(store: EventStore) -> None:
    """The name that a caller gives itself is no identity to admit under."""
    async with settle.ended(store, known=False) as (run, seen):
        answer = await run.ask(
            settle.ADMITTER, MessageType.OPERATION_ADMISSION, "admit", **run.admission(seen)
        )
        assert (answer["answer"], answer["seq"]) == ("unauthenticated", 0)
        assert (await run.status())["answer"] == "status"
    assert run.rows() == []


async def test_a_shared_token_proves_no_name(store: EventStore) -> None:
    """An executor that holds the shared token does not become a judge by another name."""
    async with settle.ended(store) as (run, seen):
        digest = "7" * 64
        judge, keeper = "ADM/second", "CUST/second"
        for name in (judge, keeper):
            run.seats[name] = await connect_agent(name, run.uri, token=settle.SHARED)
        try:
            named = run.about(admission_sha256=digest, reason="moved")
            asked = (
                (judge, MessageType.OPERATION_ADMISSION, run.admission(seen)),
                (keeper, MessageType.OPERATION_CUSTODY, run.custody(digest)),
                (keeper, MessageType.OPERATION_CUSTODY_WITHDRAWAL, named),
            )
            for number, (seat, request, fields) in enumerate(asked):
                answer = await run.ask(seat, request, f"shared-{number}", **fields)
                assert (answer["answer"], answer["seq"]) == ("unauthenticated", 0), request
        finally:
            await close_agents(run.seats.pop(judge), run.seats.pop(keeper))
        right = await run.ask(
            settle.ADMITTER, MessageType.OPERATION_ADMISSION, "admit", **run.admission(seen)
        )
        assert right["answer"] == "recorded"
    assert len(run.rows()) == 1


async def test_a_registration_signed_by_an_enrolled_key_proves_the_name(
    tmp_path: Path, store: EventStore
) -> None:
    """A hub without tokens knows its seats by their keys, and settles for them."""
    async with settle.ended(store, keys=tmp_path / "keys") as (run, seen):
        admitted = await run.ask(
            settle.ADMITTER, MessageType.OPERATION_ADMISSION, "admit", **run.admission(seen)
        )
        kept = await run.ask(
            settle.CUSTODIAN,
            MessageType.OPERATION_CUSTODY,
            "retain",
            **run.custody(admitted["admission_sha256"]),
        )
        assert (admitted["answer"], kept["answer"]) == ("recorded", "recorded")
        assert (await run.status())["eligible"] is True
    assert [row[2]["sender"] for row in run.rows()] == [settle.ADMITTER, settle.CUSTODIAN]


async def test_a_hub_without_a_journal_admits_nothing_and_reports_nothing(
    store: EventStore,
) -> None:
    """A hub that keeps no rows says so to the writer and to the reader."""
    async with running_hub(SynapseHub()) as (hub, uri):
        admitter = await connect_agent(settle.ADMITTER, uri)
        try:
            run = settle.Bench(store, {settle.ADMITTER: admitter}, uri, hub, attempt="a" * 32)
            written = await run.ask(
                settle.ADMITTER, MessageType.OPERATION_ADMISSION, "admit", **run.admission(1)
            )
            read = await run.status(settle.ADMITTER)
        finally:
            await close_agents(admitter)
    for answer in (written, read):
        assert (answer["answer"], answer["seq"]) == ("no_journal", 0)
        assert answer["payload"] == "this hub keeps no journal"
    assert run.rows() == []


async def test_a_settlement_is_read_by_the_readers_of_the_operation(store: EventStore) -> None:
    """The two settlers hold no reading grant here, and an unknown name is told as such."""
    async with settle.ended(store) as (run, _seen):
        assert (await run.status(scene.WORKER))["answer"] == "status"
        for seat in (settle.ADMITTER, settle.CUSTODIAN):
            refused = await run.status(seat)
            assert (refused["answer"], refused["seq"]) == ("not_authorised", 0)
            assert "reason" not in refused
        ask = (scene.CHECKER, MessageType.OPERATION_SETTLEMENT)
        unknown = {"operation_id": scene.OPERATION, "attempt_id": "f" * 32}
        assert (await run.ask(*ask, **unknown))["answer"] == "unknown_attempt"
        # Whoever may not read the operation is not told that it does not exist.
        nowhere = {"operation_id": "op-2", "attempt_id": run.attempt}
        assert (await run.ask(*ask, **nowhere))["answer"] == "not_authorised"
        assert (await run.ask(*ask, **unknown, extra=1))["answer"] == "invalid_request"


async def test_the_settlement_stands_after_a_restart(store: EventStore) -> None:
    """A second hub on the same journal gives the same status and goes on from it."""
    async with settle.ended(store) as (run, seen):
        admitted = await run.ask(
            settle.ADMITTER, MessageType.OPERATION_ADMISSION, "admit", **run.admission(seen)
        )
        before = await run.status()
    async with settle.bench(store) as later:
        later.attempt = run.attempt
        after = await later.status()
        same = ("eligible", "reason", "admission_sha256", "observation_seq", "attempt_state")
        assert {name: after[name] for name in same} == {name: before[name] for name in same}
        kept = await later.ask(
            settle.CUSTODIAN,
            MessageType.OPERATION_CUSTODY,
            "retain",
            **later.custody(admitted["admission_sha256"]),
        )
        assert kept["answer"] == "recorded"
        assert (await later.status())["eligible"] is True


async def test_a_contradiction_that_finds_no_place_closes_the_attempt(store: EventStore) -> None:
    """When the records of an operation are full, the lost contradiction is still told.

    Every kept observation is positive, so only the closure ends the eligibility, and the
    judge can still correct the verdict afterwards.
    """
    async with settle.ended(store) as (run, seen):
        digest = (
            await run.ask(
                settle.ADMITTER, MessageType.OPERATION_ADMISSION, "admit", **run.admission(seen)
            )
        )["admission_sha256"]
        await run.ask(
            settle.CUSTODIAN, MessageType.OPERATION_CUSTODY, "retain", **run.custody(digest)
        )
        checker = run.seats[scene.CHECKER]
        again = scene.verification("observed", "verified", attempt_id=run.attempt)
        while (kept := await scene.record(checker, **again))["status"] == "accepted":
            seen = kept["seq"]
        before = await run.status()
        assert (before["eligible"], before["reason"]) == (True, "eligible")
        contradiction = scene.verification("absent", "not_verified", attempt_id=run.attempt)
        for _ in range(2):
            refused = await scene.record(checker, **contradiction)
            assert (refused["status"], refused["reason"]) == ("refused", "record_limit")
        state = await run.status()
        assert (state["eligible"], state["reason"]) == (False, "capacity_refusal")
        refused = {"verdict": "refused", "reason": "closed_by_the_hub"}
        corrected = await run.ask(
            settle.ADMITTER,
            MessageType.OPERATION_ADMISSION,
            "correct",
            **run.admission(seen, admission_index=1, **refused),
        )
        assert corrected["answer"] == "recorded"
        assert (await run.status())["reason"] == "not_admitted"
    closed = [row for row in run.rows() if row[1] == EventKind.OPERATION_FAIL_CLOSED]
    assert len(closed) == 1
    assert closed[0][2]["refused_update_kind"] == "contradiction"
    ledger = CoordinationSettlementLedger(store)
    assert ledger.settlement_status(scene.OPERATION, run.attempt).reason == "not_admitted"


async def test_an_enforcing_hub_refuses_before_the_request_is_read(store: EventStore) -> None:
    """``--require-acl`` answers a missing grant itself, and the row stays unwritten."""
    notes = AclRule(BOARD, "board", "*", "", "anyone may post a note")
    grants = settle.policy(notes)
    async with settle.ended(store, grants=grants, require_acl=True) as (run, seen):
        handle = run.seats[settle.CUSTODIAN]
        denied = await scene.answer(
            handle,
            lambda: handle.agent.send_message(
                MessageType.OPERATION_ADMISSION, idem_key="admit", **run.admission(seen)
            ),
            lambda frame: "operation-admit" in json.dumps(frame),
        )
        assert denied["type"] != MessageType.OPERATION_SETTLEMENT_RESULT
        granted = await run.ask(
            settle.ADMITTER, MessageType.OPERATION_ADMISSION, "admit", **run.admission(seen)
        )
        assert granted["answer"] == "recorded"
    assert len(run.rows()) == 1


async def test_an_attempt_that_no_row_ended_is_not_admitted(store: EventStore) -> None:
    """The executor does not know the result: an observation alone ends no attempt."""
    async with settle.bench(store) as run:
        await run.open()
        unclear = scene.outcome(OutcomeState.UNKNOWN)
        assert (await scene.record(run.seats[scene.WORKER], **unclear))["status"] == "accepted"
        seen = await run.observe()
        answer = await run.ask(
            settle.ADMITTER, MessageType.OPERATION_ADMISSION, "admit", **run.admission(seen)
        )
        assert (answer["answer"], answer["seq"]) == ("attempt_not_ended", 0)
    assert run.rows() == []


async def test_a_seal_ends_an_attempt_whose_worker_is_gone_after_the_effect(
    store: EventStore,
) -> None:
    """The effect was seen and closed the operation, but no row ended the attempt.

    The holder of ``operation-seal`` ends it once. After that a judge can refuse the
    attempt, and a new start of the hub reads the same from the journal.
    """
    grants = settle.policy(AclRule(OPERATION_SEAL, "claim", "T*", "CUST", "recovery"))
    async with settle.bench(store, grants=grants) as run:
        await run.open()
        seen = await run.observe()
        assert (await run.status())["attempt_state"] == "closed"
        marker = AttemptMarker(scene.OPERATION, run.attempt, run.digest)
        seal = {
            "attempt_id": run.attempt,
            "marker_ref": marker.ref,
            "object_format": "sha1",
            "marker_object": marker.objects("sha1").sealed,
            "observation": LANDED,
        }
        named = {"record": "seal", "task_id": scene.TASK, "operation_id": scene.OPERATION}
        recovery = run.seats[settle.CUSTODIAN]
        kept = await scene.record(recovery, **named, seal=seal)
        again = await scene.record(recovery, **named, seal=seal)
        judged = [
            await run.ask(
                settle.ADMITTER,
                MessageType.OPERATION_ADMISSION,
                verdict,
                **run.admission(seen, verdict=verdict, reason=reason),
            )
            for verdict, reason in (("admitted", ""), ("refused", "attempt_without_effect"))
        ]
        status = await run.status()
    assert (kept["status"], kept["reason"]) == ("accepted", "")
    assert (again["status"], again["reason"]) == ("refused", "attempt_ended")
    assert [answer["answer"] for answer in judged] == ["observation_not_decisive", "recorded"]
    assert (status["eligible"], status["reason"]) == (False, "not_admitted")
    async with settle.bench(store, grants=grants) as later:
        later.attempt = run.attempt
        replayed = await later.status()
    read = ("eligible", "reason", "attempt_state", "observation_seq", "admission_sha256")
    assert [replayed[name] for name in read] == [status[name] for name in read]
