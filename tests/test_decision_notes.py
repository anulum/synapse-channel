# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a decision reads what the journal gained, not what it holds
"""The deciding notes follow the journal, and an old journal makes no decision dearer."""

from __future__ import annotations

import secrets
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import NoReturn

import pytest

import operation_attempt_scenario as scene
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel.core.approvals import APPROVAL_NOTE_KIND, format_approval_note
from synapse_channel.core.decision_notes import DecisionNotes, SubjectRow, SubjectRows
from synapse_channel.core.event_row_mac import RowMacKey
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.verdict_records import (
    EVIDENCE_NOTE_KIND,
    EvidenceRecord,
    format_evidence,
)

DIGEST = "a" * 64
SEAT = "LAB/seat"
Answers = tuple[list[int], list[str]]
"""Sequences of the recorded notes, and the states of the approvals."""
OLD_NOTES = 20_000
"""Notes of an earlier life of the hub; one reading of them all takes far more steps than this."""


def _note(store: EventStore, kind: str, text: str) -> int:
    row = {"task_id": "T", "author": SEAT, "kind": kind, "text": text, "posted_at": 1.0}
    return store.append(EventKind.LEDGER_PROGRESS, row)


def _decision(state: str, subject: str = f"sha256:{DIGEST}") -> str:
    return format_approval_note(subject=subject, state=state, reason="")


def test_the_notes_follow_the_journal(tmp_path: Path) -> None:
    """A row that lands after the first reading is there at the next one, once and in order."""
    texts = [format_evidence(EvidenceRecord(digit * 64, "LAB")) for digit in "12"]
    gate = {"author": SEAT, "subject": DIGEST}
    with EventStore(tmp_path / "hub.db") as store:
        first = _note(store, EVIDENCE_NOTE_KIND, texts[0])
        notes = DecisionNotes(store)
        before, nothing = notes.recorded(), notes.about(DIGEST)
        _note(store, "status", texts[1])
        _note(store, APPROVAL_NOTE_KIND, "no approval note")
        _note(store, APPROVAL_NOTE_KIND, _decision("approved", "a-task"))
        store.append(EventKind.VERDICT_GATE_BYPASS, {"author": SEAT, "subject": "a-task"})
        second = _note(store, EVIDENCE_NOTE_KIND, texts[1])
        bypass = store.append(EventKind.VERDICT_GATE_BYPASS, gate)
        kind = store.append(EventKind.APPROVAL_KIND, {**gate, "kind": "person"})
        yes = _note(store, APPROVAL_NOTE_KIND, _decision("approved"))
        no = _note(store, APPROVAL_NOTE_KIND, _decision("rejected"))
        for reader in (notes, notes, DecisionNotes(store)):
            assert [(one.seq, one.text) for one in reader.recorded()] == [
                (first, texts[0]),
                (second, texts[1]),
            ]
            assert reader.about(DIGEST) == SubjectRows(
                decisions=[SubjectRow(yes, SEAT, "approved"), SubjectRow(no, SEAT, "rejected")],
                bypasses=[SubjectRow(bypass, SEAT)],
                approver_kinds=[SubjectRow(kind, SEAT, "person")],
            )
        assert [one.seq for one in before] == [first]
        assert nothing == notes.about("b" * 64) == SubjectRows()


def test_what_a_caller_got_stays_as_it_was(tmp_path: Path) -> None:
    """A later note, or a change by one caller, reaches no list that another one holds."""
    with EventStore(tmp_path / "hub.db") as store:
        _note(store, APPROVAL_NOTE_KIND, _decision("requested"))
        notes = DecisionNotes(store)
        held = notes.about(DIGEST)
        _note(store, APPROVAL_NOTE_KIND, _decision("approved"))
        assert [row.value for row in notes.about(DIGEST).decisions] == ["requested", "approved"]
        assert [row.value for row in held.decisions] == ["requested"]
        held.decisions.clear()
        assert len(notes.about(DIGEST).decisions) == 2


def _answers(notes: DecisionNotes) -> Answers:
    """Return the sequences of the recorded notes and the states of the approvals."""
    seqs = [one.seq for one in notes.recorded()]
    return seqs, [row.value for row in notes.about(DIGEST).decisions]


@pytest.mark.parametrize(
    ("kind", "during", "after"),
    [
        (EVIDENCE_NOTE_KIND, ([1], []), ([1], [])),
        (APPROVAL_NOTE_KIND, ([], ["approved"]), ([], ["rejected"])),
    ],
)
def test_a_note_that_is_rolled_back_never_counts(
    tmp_path: Path, kind: str, during: Answers, after: Answers
) -> None:
    """A reading inside a write that fails keeps nothing of it and misses no later note.

    The store gives the sequence of the lost row to the next one.
    """

    def row(state: str) -> dict[str, object]:
        evidence = format_evidence(EvidenceRecord(DIGEST, "LAB"))
        text = evidence if kind == EVIDENCE_NOTE_KIND else _decision(state)
        return {"task_id": "T", "author": SEAT, "kind": kind, "text": text, "posted_at": 1.0}

    with EventStore(tmp_path / "hub.db") as store:
        notes = DecisionNotes(store)
        seen: list[Answers] = []

        def read_and_fail(_seq: int) -> NoReturn:
            seen.append(_answers(notes))
            raise OSError("the second row cannot be written")

        with pytest.raises(OSError, match="second row"):
            store.append_linked((EventKind.LEDGER_PROGRESS, row("approved")), read_and_fail)
        assert seen == [during]
        assert _answers(notes) == ([], [])
        assert store.append(EventKind.LEDGER_PROGRESS, row("rejected")) == 1
        assert _answers(notes) == _answers(DecisionNotes(store)) == after


def test_a_note_that_the_store_hides_counts_no_longer(tmp_path: Path) -> None:
    """Rows whose authentication fails leave the decisions while the hub runs."""
    evidence = format_evidence(EvidenceRecord(DIGEST, "LAB"))
    with EventStore(tmp_path / "hub.db") as store:
        kept = _note(store, EVIDENCE_NOTE_KIND, evidence)
        hidden = _note(store, EVIDENCE_NOTE_KIND, evidence)
        _note(store, APPROVAL_NOTE_KIND, _decision("approved"))
        notes = DecisionNotes(store)
        assert _answers(notes) == ([kept, hidden], ["approved"])
        store.enable_row_mac(RowMacKey(secrets.token_bytes(32), kept))
        signed = _note(store, EVIDENCE_NOTE_KIND, evidence)
        assert _answers(notes) == ([kept, signed], [])


def test_without_a_journal_there_are_no_notes() -> None:
    """A hub that keeps nothing has nothing to decide on."""
    notes = DecisionNotes(None)
    assert (notes.recorded(), notes.about(DIGEST)) == ([], SubjectRows())


def _age(path: Path, count: int) -> None:
    """Give a new journal the plain progress notes of a long life."""
    EventStore(path).close()
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < ?) "
            "INSERT INTO events (ts, kind, payload) SELECT i, 'ledger_progress', "
            """'{"task_id":"T","author":"LAB/old","kind":"note","text":"x","posted_at":1.0}' """
            "FROM n",
            (count,),
        )
        connection.commit()


def _steps(store: EventStore) -> Callable[[], int]:
    """Count the instructions that SQLite runs for a journal from now on."""
    steps = 0

    def count() -> None:
        nonlocal steps
        steps += 1

    store.storage.connection.set_progress_handler(count, 1)
    return lambda: steps


async def _work_of_decisions(path: Path) -> int:
    """Review, approve and open one operation on a real hub; return SQLite's instructions."""
    store = EventStore(path)
    try:
        async with running_hub(SynapseHub(journal=store, acl_policy=scene.policy())) as (_h, uri):
            names = (scene.WORKER, scene.REVIEWER, scene.APPROVER)
            worker, reviewer, approver = [await connect_agent(name, uri) for name in names]
            try:
                epoch = await scene.claim(worker)
                digest = await scene.declare(worker, epoch, intent=scene.statement())
                work = _steps(store)
                await scene.review(reviewer, digest)
                await scene.approve(approver, digest)
                answer = await scene.attempt(worker, epoch, digest, "k1")
                done = work()
            finally:
                await close_agents(worker, reviewer, approver)
    finally:
        store.close()
    assert answer["answer"] == "approved_fresh"
    return done


async def test_a_long_journal_makes_no_decision_dearer(tmp_path: Path) -> None:
    """A verdict once held a hub with 800,000 events for 42 seconds.

    The test counts the work of the database, which the load of the host cannot change.
    """
    old, new = tmp_path / "old.db", tmp_path / "new.db"
    _age(old, OLD_NOTES)
    spent = await _work_of_decisions(new)
    assert await _work_of_decisions(old) - spent < OLD_NOTES / 10
