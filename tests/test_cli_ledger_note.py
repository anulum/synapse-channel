# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — what a command says about the note it posted
"""A command that posts a note reports the hub's answer, or that none came."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from slow_link_helpers import slow_link
from synapse_channel.cli import main
from synapse_channel.cli_ledger_note import SentNote, post_ledger_note
from synapse_channel.core.approvals import (
    APPROVAL_NOTE_KIND,
    format_approval_note,
    run_approval_report,
)
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.verdict_records import (
    VERDICT_NOTE_KIND,
    VerdictRecord,
    format_verdict,
)

SUBJECT = "3" * 64
APPROVED = format_approval_note(subject=SUBJECT, state="approved", reason="")
REVIEWED = VerdictRecord("OTHER", SUBJECT, "accepted", ("1" * 64,), (), "OTHER/author", 1)
PLAIN = format_approval_note(subject="T1", state="approved", reason="")
COMMANDS = {
    "approval": ["approval", "request", "--subject", "T1"],
    "accounting": ["accounting", "record", "--task", "T1", "--model", "m-1"],
    "verdict": ["verdict", "evidence", "--sha256", "1" * 64, "--namespace", "LAB", "--task", "T1"],
}


async def _cli(*argv: str) -> int:
    return await asyncio.to_thread(main, list(argv))


async def _post(uri: str, text: str, *, answer_timeout: float = HANG_GUARD_SECONDS) -> int:
    return await post_ledger_note(
        uri=uri,
        name="LAB/approver",
        task_id="T1",
        kind=APPROVAL_NOTE_KIND,
        text=text,
        token=None,
        ready_timeout=HANG_GUARD_SECONDS,
        answer_timeout=answer_timeout,
        look_up="synapse approval status",
    )


async def test_a_refused_approval_ends_with_the_reason_of_the_hub(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nobody reviewed the subject: approving it fails aloud, and rejecting it works."""
    db = tmp_path / "hub.db"
    store = EventStore(db)
    async with running_hub(SynapseHub(journal=store)) as (_hub, uri):
        decide = ["approval", "decide", "--name", "LAB/a", "--subject", SUBJECT, "--uri", uri]
        assert await _cli(*decide, "--approve") == 1
        refused = capsys.readouterr()
        assert (refused.out, refused.err) == ("", "approval gate: no verdict recorded\n")
        assert await _cli(*decide, "--reject") == 0
        assert capsys.readouterr().out == "recorded\n"
        assert run_approval_report(db).by_subject[SUBJECT].current_state == "rejected"
    store.close()


@pytest.mark.parametrize("command", sorted(COMMANDS))
async def test_every_command_says_that_its_note_was_recorded(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    """One recorded note per command, posted under the seat and not under its waiter."""
    store = EventStore(tmp_path / "hub.db")
    async with running_hub(SynapseHub(journal=store)) as (_hub, uri):
        assert await _cli(*COMMANDS[command], "--name", "LAB/seat-rx", "--uri", uri) == 0
    assert capsys.readouterr().out == "recorded\n"
    authors = [row.payload["author"] for row in store.iter_events(kinds=("ledger_progress",))]
    assert authors == ["LAB/seat"]
    store.close()


async def test_the_same_words_of_another_seat_are_no_answer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Another project may approve the hash; this project's gate refuses it all the same.

    The command has sent its note, and before the hub reads it the other seat's note is
    recorded. Its broadcast therefore reaches the command before the command's own answer.
    """
    store = EventStore(tmp_path / "hub.db")
    async with (
        running_hub(SynapseHub(journal=store)) as (_hub, uri),
        slow_link(int(uri.rpartition(":")[2]), b"who_snapshot") as (link, port),
    ):
        other = await connect_agent("OTHER/seat", uri)
        try:
            await other.agent.post_progress("T1", format_verdict(REVIEWED), kind=VERDICT_NOTE_KIND)
            link.open.clear()
            command = asyncio.create_task(_post(f"ws://127.0.0.1:{port}", APPROVED))
            await asyncio.wait_for(link.reached.wait(), HANG_GUARD_SECONDS)
            link.sending.clear()
            link.open.set()
            await asyncio.wait_for(link.asked.wait(), HANG_GUARD_SECONDS)
            await other.agent.post_progress("T1", APPROVED, kind=APPROVAL_NOTE_KIND)
            await other.recorder.wait_for(lambda m: m.get("note", {}).get("text") == APPROVED)
            link.sending.set()
            assert await asyncio.wait_for(command, HANG_GUARD_SECONDS) == 1
        finally:
            await close_agents(other)
    assert "no verdict recorded" in capsys.readouterr().err
    store.close()


async def test_a_broadcast_confirms_its_own_note_alone(tmp_path: Path) -> None:
    """The hub's frame for one note is no answer for another task, seat, kind or body."""
    store = EventStore(tmp_path / "hub.db")
    async with running_hub(SynapseHub(journal=store)) as (_hub, uri):
        seat = await connect_agent("LAB/approver", uri)
        try:
            await seat.agent.post_progress(" T1 ", PLAIN, kind=APPROVAL_NOTE_KIND)
            frame = await seat.recorder.wait_for(
                lambda m: m.get("type") == MessageType.LEDGER_PROGRESS_POSTED
            )
        finally:
            await close_agents(seat)
    note = SentNote("T1", "LAB/approver", APPROVAL_NOTE_KIND, PLAIN)
    assert note.confirmed_by(frame)
    for other in (
        {"task_id": "T2"},
        {"author": "OTHER/approver"},
        {"kind": "note"},
        {"text": APPROVED},
    ):
        assert not replace(note, **other).confirmed_by(frame)
    assert not note.confirmed_by({**frame, "type": MessageType.CHAT})
    store.close()


async def test_a_subject_with_outer_spaces_gets_its_answer(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The hub records a task without outer spaces, and the command knows that."""
    store = EventStore(tmp_path / "hub.db")
    async with running_hub(SynapseHub(journal=store)) as (_hub, uri):
        request = ["approval", "request", "--subject", " T1 ", "--name", "LAB/a", "--uri", uri]
        assert await _cli(*request) == 0
    assert capsys.readouterr().out == "recorded\n"
    store.close()


async def test_a_missing_answer_is_not_called_a_refusal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The answer is on its way when the time ends or the connection does."""
    db = tmp_path / "hub.db"
    store = EventStore(db)
    async with (
        running_hub(SynapseHub(journal=store)) as (_hub, uri),
        slow_link(int(uri.rpartition(":")[2]), b"ledger_progress_posted") as (link, port),
    ):
        link.open.clear()
        assert await _post(f"ws://127.0.0.1:{port}", PLAIN, answer_timeout=0.5) == 1
        late = capsys.readouterr().err
        assert late == (
            "no answer from the hub within 0.5 s; it may have recorded the note, "
            "so read 'synapse approval status' before you repeat\n"
        )
        assert run_approval_report(db).by_subject["T1"].current_state == "approved"

        link.reached.clear()
        command = asyncio.create_task(_post(f"ws://127.0.0.1:{port}", PLAIN))
        await asyncio.wait_for(link.reached.wait(), HANG_GUARD_SECONDS)
        link.cut()
        assert await asyncio.wait_for(command, HANG_GUARD_SECONDS) == 1
        assert "the connection ended without an answer" in capsys.readouterr().err
    store.close()
