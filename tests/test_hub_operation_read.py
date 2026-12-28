# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — what a reader of an operation is given, and what the grant does not allow
"""``operation-read``, the intent of an operation and its approvals, on a real hub.

The seat :data:`READER` holds ``operation-read`` and nothing else. It has to read all
that an approver or a judge needs, and to change nothing.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

import operation_attempt_scenario as scene
import settlement_scenario as settle
from hub_e2e_helpers import AgentHandle, close_agents, connect_agent
from synapse_channel.core.acl import OPERATION_READ, PERMISSIONS, AclRule, may_read_operations
from synapse_channel.core.aef_canonical import canonical_json
from synapse_channel.core.approvals import APPROVAL_NOTE_KIND, format_approval_note
from synapse_channel.core.journal import EventKind
from synapse_channel.core.operation_intent_text import (
    INTENT_ABSENT,
    INTENT_CHANGED,
    INTENT_UNREADABLE,
    DeclaredIntent,
    read_declared_intent,
)
from synapse_channel.core.operation_records import OperationLedger
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType

DECISION = "class-decision sha256:" + "d" * 64
READER = "READ/approver"
READS = settle.policy(AclRule(OPERATION_READ, "claim", "T*", "READ", "the approver reads"))


@pytest.fixture
def store(tmp_path: Path) -> Iterator[EventStore]:
    """Yield the journal of the hub and close it afterwards."""
    journal = EventStore(tmp_path / "hub.db")
    yield journal
    journal.close()


async def state(handle: AgentHandle, **fields: Any) -> dict[str, Any]:
    """Ask for the operation as ``handle`` and return the hub's answer."""
    request_id = uuid.uuid4().hex
    named = {"task_id": scene.TASK, "operation_id": scene.OPERATION, "request_id": request_id}
    return await scene.answer(
        handle,
        lambda: handle.agent.send_message(MessageType.OPERATION_STATE, **{**named, **fields}),
        lambda frame: (
            frame.get("type") == MessageType.OPERATION_STATE_RESULT
            and frame.get("request_id") == request_id
        ),
    )


async def decided(run: settle.Bench, decision: str, reason: str = "") -> None:
    """Post one approval note about the intent as the approver."""
    text = format_approval_note(subject=f"sha256:{run.digest}", state=decision, reason=reason)
    await scene.note(run.seats[scene.APPROVER], APPROVAL_NOTE_KIND, text)


async def test_the_reading_grant_reads_everything_and_writes_nothing(store: EventStore) -> None:
    """State, intent and settlement are answered; evidence, a seal and a verdict are refused."""
    async with settle.bench(store, grants=READS) as run:
        reader = await connect_agent(READER, run.uri, token=settle.credential(READER))
        try:
            await run.open()
            await run.end()
            seen = await run.observe()
            written = store.max_seq()
            read = await state(reader, with_intent=True)
            stranger = await state(run.seats[settle.ADMITTER], with_intent=True)
            status = await scene.answer(
                reader,
                lambda: reader.agent.send_message(
                    MessageType.OPERATION_SETTLEMENT,
                    operation_id=scene.OPERATION,
                    attempt_id=run.attempt,
                ),
                lambda frame: frame.get("type") == MessageType.OPERATION_SETTLEMENT_RESULT,
            )
            evidence = await scene.record(reader, **scene.verification("observed", "verified"))
            admission = await scene.answer(
                reader,
                lambda: reader.agent.send_message(
                    MessageType.OPERATION_ADMISSION, idem_key="r", **run.admission(seen)
                ),
                lambda frame: frame.get("request_key") == "r",
            )
            unchanged = store.max_seq()
        finally:
            await close_agents(reader)
    assert (read["status"], len(read["attempts"]), read["intent_refusal"]) == ("accepted", 1, "")
    assert (status["answer"], status["attempt_state"]) == ("status", "closed")
    assert evidence["reason"] == "not_authorised"
    assert admission["answer"] == "not_authorised"
    assert stranger["reason"] == "not_authorised"
    assert {"attempts", "intent_json", "approval"}.isdisjoint(stranger)
    assert unchanged == written


def test_the_grant_belongs_to_the_vocabulary_and_a_hub_without_a_policy_gives_it_nobody() -> None:
    """One task's grant does not open another task."""
    assert OPERATION_READ in PERMISSIONS
    assert may_read_operations(READS, READER, "T1")
    assert not may_read_operations(READS, READER, "OTHER-1")
    assert not may_read_operations(None, READER, "T1")


async def test_the_intent_is_the_text_whose_digest_the_approval_names(store: EventStore) -> None:
    """The same bytes come before and after a restart, and only on request."""
    async with settle.bench(store) as run:
        await run.open()
        checker = run.seats[scene.CHECKER]
        plain = await state(checker)
        given = await state(checker, with_intent=True)
    async with settle.bench(store) as later:
        again = await state(later.seats[scene.CHECKER], with_intent=True)
    text = given["intent_json"]
    assert "intent_json" not in plain and "intent_refusal" not in plain
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == run.digest == given["intent_sha256"]
    document = json.loads(text)
    assert canonical_json(document) == text.encode("utf-8")
    assert (document["actor"], document["effect_target"]["sha256"]) == (
        scene.WORKER,
        scene.TARGET_SHA,
    )
    assert (again["intent_json"], again["intent_refusal"]) == (text, "")


async def test_a_changed_row_gives_no_text(store: EventStore, tmp_path: Path) -> None:
    """Somebody edits the file of the running hub; the approver must not read the new words."""
    async with settle.bench(store) as run:
        await run.open()
        checker = run.seats[scene.CHECKER]
        with closing(sqlite3.connect(tmp_path / "hub.db")) as other, other:
            changed = other.execute(
                "UPDATE events SET payload = replace(payload, 'render-report', 'erase-disk') "
                "WHERE kind = ?",
                (EventKind.OPERATION_DECLARED,),
            )
            assert changed.rowcount == 1
        answer = await state(checker, with_intent=True)
    assert (answer["intent_json"], answer["intent_refusal"]) == ("", INTENT_CHANGED)
    assert answer["intent_sha256"] == run.digest


async def test_an_operation_without_an_intent_says_so(store: EventStore) -> None:
    """There is nothing to approve, and no approval can be about it."""
    async with settle.bench(store) as run:
        worker = run.seats[scene.WORKER]
        assert await scene.declare(worker, await scene.claim(worker)) == ""
        answer = await state(run.seats[scene.CHECKER], with_intent=True)
    assert (answer["intent_json"], answer["intent_refusal"]) == ("", INTENT_ABSENT)
    assert (answer["intent_sha256"], answer["approval"]) == ("", None)


def test_a_row_that_does_not_give_the_intent_back_is_named(store: EventStore) -> None:
    """A missing row, a row without an intent, and one that has no canonical text."""
    other = store.append(EventKind.OPERATION_DECLARED, {"operation_id": "a", "intent": "words"})
    number = store.append(EventKind.OPERATION_DECLARED, {"operation_id": "b", "intent": {"n": 0.5}})
    digest = "0" * 64
    assert read_declared_intent(store, number + 1, digest).refusal == INTENT_UNREADABLE
    assert read_declared_intent(store, other, digest).refusal == INTENT_UNREADABLE
    assert read_declared_intent(store, number, digest).refusal == INTENT_CHANGED
    assert OperationLedger(None).intent_of("a") == DeclaredIntent("", INTENT_UNREADABLE)


async def test_the_answer_names_the_latest_decision_and_the_approval_of_each_attempt(
    store: EventStore, tmp_path: Path
) -> None:
    """A caller whose note was never answered finds it here by its reason."""
    async with settle.bench(store) as run:
        worker, checker = run.seats[scene.WORKER], run.seats[scene.CHECKER]
        epoch = await scene.claim(worker)
        run.digest = await scene.declare(worker, epoch, intent=scene.statement())
        nothing = await state(checker)
        await scene.review(run.seats[scene.REVIEWER], run.digest)
        await scene.approve(run.seats[scene.APPROVER], run.digest)
        approved = await state(checker)
        opened = await scene.attempt(worker, epoch, run.digest, "k1")
        await decided(run, "rejected", DECISION)
        rejected = await state(checker)
        with closing(sqlite3.connect(tmp_path / "hub.db")) as other, other:
            other.execute("DELETE FROM events WHERE seq = ?", (rejected["approval"]["seq"],))
        missing = await state(checker)
    assert nothing["approval"] is None
    assert (approved["approval"]["state"], approved["approval"]["author"]) == (
        "approved",
        scene.APPROVER,
    )
    assert approved["approval"]["reason"] == ""
    assert (rejected["approval"]["state"], rejected["approval"]["reason"]) == ("rejected", DECISION)
    # The row is gone from the file: the hub does not present its memory as the note.
    assert missing["approval"] == {**rejected["approval"], "reason": None}
    assert rejected["approval"]["seq"] > approved["approval"]["seq"]
    # The attempt was opened on the approval, so the rejection came too late for it.
    assert [(item["attempt_id"], item["approval_seq"]) for item in rejected["attempts"]] == [
        (opened["attempt_id"], approved["approval"]["seq"])
    ]
