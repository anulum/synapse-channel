# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — an effect that landed with its marker ends the attempt of a lost worker
"""The worker sets the branch with its marker and is gone before it reports.

Every test runs the real commands against a listening hub and a real repository. The
marker says ``applied``, so the attempt must end as applied: its marker stays until a
row of the journal says so, and no ``sealed`` marker ever takes its place.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

import operation_attempt_scenario as scene
import settlement_scenario as settle
from hang_guard import HANG_GUARD_SECONDS, HUB_ANSWER_SECONDS
from slow_link_helpers import slow_link
from synapse_channel.cli import build_parser
from synapse_channel.core.acl import OPERATION_READ, OPERATION_SEAL, OPERATION_STOP, AclRule
from synapse_channel.core.attempt_markers import LANDED, AttemptMarker
from synapse_channel.core.event_description import describe_event
from synapse_channel.core.execution_outcome import OutcomeState
from synapse_channel.core.journal import EventKind
from synapse_channel.core.operation_record_reader import OperationRecordReader
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.git.attempt_marker_changes import Target, apply_effect
from synapse_channel.git.git_runtime import git_executable, run_git
from synapse_channel.result_verification import verify_git_publication
from synapse_channel.result_verification_attempt import AttemptCheck

CUSTODIAN = "CUST/desk"
BYSTANDER = "X/desk"
_RECOVERY = AclRule(OPERATION_SEAL, "claim", "T*", "CUST", "the keeper ends lost attempts")
_STOPPING = AclRule(OPERATION_STOP, "project", "P", "CUST", "the keeper stops the project")
_READING = AclRule(OPERATION_READ, "claim", "T*", "X", "a bystander reads and ends nothing")


@pytest.fixture
def store(tmp_path: Path) -> Iterator[EventStore]:
    """Yield the journal of the hub and close it afterwards."""
    journal = EventStore(tmp_path / "hub.db")
    yield journal
    journal.close()


def _git(work: Path, *words: str) -> str:
    """Run one Git command that must succeed and return what it printed."""
    done = run_git(git_executable(), work, list(words))
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


@dataclass
class _Lost:
    """An attempt of a publication whose worker is gone, and the repository it changed."""

    run: settle.Bench
    work: Path
    base: str
    candidate: str

    @property
    def marker(self) -> AttemptMarker:
        """Return the marker of the attempt."""
        return AttemptMarker(scene.OPERATION, self.run.attempt, self.run.digest)

    def held(self) -> str:
        """Return the object that the marker's ref holds, or nothing."""
        return _git(self.work, "for-each-ref", "--format=%(objectname)", self.marker.ref)

    def land(self) -> None:
        """Set the branch and the marker in one change, as the worker does."""
        target = Target(self.work, "main", self.base)
        landed = apply_effect(target, self.marker, candidate=self.candidate, git=git_executable())
        assert landed.answer == LANDED

    async def observe(self) -> int:
        """Let the checker read the branch and the marker; return the place of its row."""
        seen = verify_git_publication(
            self.work,
            str(self.work),
            "main",
            self.candidate,
            operation_id=scene.OPERATION,
            attempt=AttemptCheck(self.run.attempt, self.run.digest, self.base),
        )
        assert (seen.effect, seen.result) == ("observed", "verified"), seen
        fields = {"record": "verification", "verification": seen.to_json()}
        named = {"task_id": scene.TASK, "operation_id": scene.OPERATION}
        kept = await scene.record(self.run.seats[scene.CHECKER], **fields, **named)
        assert kept["status"] == "accepted", kept
        return int(kept["seq"])

    async def command(self, action: str, *more: str, name: str = CUSTODIAN, uri: str = "") -> int:
        """Run ``synapse operation seal`` or ``unmark`` as ``name``; return its exit code."""
        words = ["--task", scene.TASK, "--name", name, "--uri", uri or self.run.uri]
        words += ["--token", settle.credential(name), "--operation-id", scene.OPERATION]
        words += ["--attempt-id", self.run.attempt, "--intent-sha256", self.run.digest]
        words += ["--repository", str(self.work), "--timeout", str(HANG_GUARD_SECONDS)]
        words += ["--ready-timeout", str(HANG_GUARD_SECONDS)]
        if action == "seal":
            words += ["--branch", "main", "--base", self.base]
        args = build_parser().parse_args(["operation", action, *words, *more])
        code = await asyncio.to_thread(args.func, args)
        assert isinstance(code, int)
        return code

    async def judge(self, verdict: str, seen: int, reason: str = "") -> str:
        """Let the admitter give ``verdict`` on the row at ``seen``; return the hub's answer."""
        fields = self.run.admission(seen, verdict=verdict, reason=reason)
        request = MessageType.OPERATION_ADMISSION
        answer = await self.run.ask(settle.ADMITTER, request, f"{verdict}-{seen}", **fields)
        return str(answer["answer"])


@asynccontextmanager
async def _lost(store: EventStore, tmp_path: Path) -> AsyncIterator[_Lost]:
    """Open an attempt that publishes X on main, which holds its parent B."""
    work = tmp_path / "system-of-record"
    work.mkdir()
    _git(work, "init", "-q")
    _git(work, "config", "user.name", "marker test")
    _git(work, "config", "user.email", "marker-test@example.invalid")
    tree = _git(work, "write-tree")
    base = _git(work, "commit-tree", tree, "-m", "b")
    candidate = _git(work, "commit-tree", tree, "-p", base, "-m", "x")
    _git(work, "update-ref", "refs/heads/main", base)
    target = {"repository": "origin", "branch": "main", "revision": candidate}
    grants = settle.policy(_RECOVERY, _STOPPING, _READING)
    async with settle.bench(store, grants=grants) as run:
        await run.open(
            {"effect": "git_publication", "effect_target": target},
            pre_state=base,
            changed_files=[{"path": "a.txt", "mode": "100644"}],
        )
        yield _Lost(run, work, base, candidate)


def _ends(store: EventStore) -> list[tuple[str, dict[str, Any]]]:
    """Return the rows that say what a marker was, in their order."""
    kinds = (EventKind.OPERATION_SEALED, EventKind.OPERATION_STOP_READBACK)
    return [(row.kind, dict(row.payload)) for row in store.read_since(0, kinds=kinds)]


async def test_the_marker_that_landed_ends_the_attempt_and_stays_until_then(
    store: EventStore, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The whole way: effect, no report, observation, end, settlement, and only then unmark."""
    async with _lost(store, tmp_path) as lost:
        run, marker = lost.run, lost.marker
        applied = marker.objects("sha1").applied
        lost.land()
        seen = await lost.observe()
        assert (await run.status())["attempt_state"] == "closed"
        assert await lost.judge("refused", seen, "no_report") == "attempt_not_ended"

        assert await lost.command("unmark") == 1
        assert capsys.readouterr().out == (
            f"no row ended attempt {run.attempt}; run seal first, the marker stays\n"
        )
        assert lost.held() == applied

        assert await lost.command("seal") == 1
        first, second = capsys.readouterr().out.splitlines()
        assert first == f"the effect of attempt {run.attempt} landed first; nothing sealed"
        assert re.fullmatch(r"its applied marker ends the attempt; recorded at seq \d+", second)
        assert lost.held() == applied
        ((kind, row),) = _ends(store)
        assert (kind, row["sender"]) == (EventKind.OPERATION_STOP_READBACK, CUSTODIAN)
        named = ("attempt_id", "result", "marker_ref", "object_format", "marker_object")
        assert [row[name] for name in named] == [
            run.attempt,
            "applied",
            marker.ref,
            "sha1",
            applied,
        ]
        assert "stop_seq" not in row
        words = describe_event(kind, row)
        assert words is not None
        assert words.summary.startswith("marker read-back of ")

        assert await lost.command("seal") == 1
        assert capsys.readouterr().out == f"attempt {run.attempt} is closed; nothing sealed\n"
        assert len(_ends(store)) == 1

        assert await lost.judge("admitted", seen) == "observation_not_decisive"
        assert await lost.judge("admitted", await lost.observe()) == "recorded"
        status = await run.status()

        assert await lost.command("unmark") == 0
        assert capsys.readouterr().out == f"applied marker {marker.ref} removed\n"
        assert lost.held() == ""
    async with settle.bench(store, grants=settle.policy(_RECOVERY)) as later:
        later.attempt = run.attempt
        replayed = await later.status()
    read = ("eligible", "reason", "attempt_state", "observation_seq", "admission_sha256")
    assert [replayed[name] for name in read] == [status[name] for name in read]


async def test_a_marker_that_the_hub_does_not_record_stays_where_it_is(
    store: EventStore, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A reader may not record it; a hub whose answer is lost may have, and nobody is told so."""
    async with _lost(store, tmp_path) as lost:
        applied = lost.marker.objects("sha1").applied
        landed = f"the effect of attempt {lost.run.attempt} landed first; nothing sealed"
        lost.land()
        assert await lost.command("seal", name=BYSTANDER) == 1
        first, second = capsys.readouterr().out.splitlines()
        assert first == landed
        assert second.startswith("applied marker record refused (not_authorised): ")
        assert (lost.held(), _ends(store)) == (applied, [])

        port = int(lost.run.uri.rsplit(":", 1)[1])
        async with slow_link(port, b"operation_record_result") as (link, relay):
            link.open.clear()
            wait = ["--timeout", str(HUB_ANSWER_SECONDS)]
            silent = await lost.command("seal", *wait, uri=f"ws://127.0.0.1:{relay}")
            assert (silent, link.reached.is_set()) == (2, True)
        assert capsys.readouterr().out.splitlines() == [
            landed,
            "applied marker record unconfirmed: the hub returned no answer",
        ]
        assert (lost.held(), len(_ends(store))) == (applied, 1)


async def test_a_read_back_that_finds_a_seal_ends_the_eligibility(
    store: EventStore, tmp_path: Path
) -> None:
    """A stop listed the attempt; a later read-back reports the marker of a seal for it."""
    async with _lost(store, tmp_path) as lost:
        run, keeper = lost.run, lost.run.seats[settle.CUSTODIAN]
        lost.land()
        stopped = await scene.answer(
            keeper,
            lambda: keeper.agent.send_message(
                MessageType.OPERATION_STOP, scope="project:P", reason="r", idem_key="stop"
            ),
            lambda frame: frame.get("type") == MessageType.OPERATION_STOP_RESULT,
        )
        await run.end()
        assert await lost.judge("admitted", await lost.observe()) == "recorded"
        admitted = str((await run.status())["admission_sha256"])
        request = MessageType.OPERATION_CUSTODY
        kept = await run.ask(settle.CUSTODIAN, request, "retain", **run.custody(admitted))
        assert kept["answer"] == "recorded"
        assert (await run.status())["reason"] == "eligible"
        found = await scene.record(
            keeper,
            record="stop_readback",
            task_id=scene.TASK,
            operation_id=scene.OPERATION,
            readback={
                "stop_seq": int(stopped["seq"]),
                "attempt_id": run.attempt,
                "result": "sealed",
                "marker_ref": lost.marker.ref,
                "object_format": "sha1",
                "marker_object": lost.marker.objects("sha1").sealed,
            },
        )
        assert found["status"] == "accepted", found
        status = await run.status()
        assert (status["eligible"], status["reason"]) == (False, "contradiction_disqualified")


async def test_the_result_of_a_lost_worker_can_be_refused_with_its_marker_in_place(
    store: EventStore, tmp_path: Path
) -> None:
    """A judge may refuse the attempt; the repository still says what happened."""
    async with _lost(store, tmp_path) as lost:
        lost.land()
        seen = await lost.observe()
        assert await lost.command("seal") == 1
        assert await lost.judge("refused", seen, "no_report") == "recorded"
        assert lost.held() == lost.marker.objects("sha1").applied
        assert (await lost.run.status())["reason"] == "not_admitted"


async def test_an_open_operation_waits_for_an_observer_after_the_marker_ended_the_attempt(
    store: EventStore, tmp_path: Path
) -> None:
    """The marker ends the attempt and verifies nothing; a late report changes nothing."""
    async with _lost(store, tmp_path) as lost:
        run = lost.run
        lost.land()
        assert await lost.command("seal") == 1
        assert (await run.status())["attempt_state"] == "applied"
        late = scene.outcome(OutcomeState.CONFIRMED_DONE)
        assert (await scene.record(run.seats[scene.WORKER], **late))["status"] == "accepted"
        assert (await run.status())["attempt_state"] == "applied"
        await scene.approve(run.seats[scene.APPROVER], run.digest)
        second = await scene.attempt(run.seats[scene.WORKER], run.epoch, run.digest, "k2")
        assert second["answer"] == "earlier_attempt_unreconciled"
        seen = await lost.observe()
        assert (await run.status())["attempt_state"] == "closed"
        assert await lost.judge("admitted", seen) == "recorded"
    reader = OperationRecordReader(task_id=scene.TASK)
    for row in store.read_since(0):
        reader.feed_event(row)
    snapshot = reader.snapshot()
    shown = snapshot.operations[scene.OPERATION]
    assert snapshot.malformed == ()
    assert [(item.ended, item.applied, item.sealed) for item in shown.attempts] == [
        (True, True, False)
    ]
    assert len(shown.applied_readback_seqs) == 1


async def test_only_the_marker_of_an_attempt_without_an_end_is_kept(
    store: EventStore, tmp_path: Path
) -> None:
    """The hub recomputes the marker and refuses what the attempt does not need."""
    async with _lost(store, tmp_path) as lost:
        run, marker = lost.run, lost.marker
        objects = marker.objects("sha1")
        body = {
            "attempt_id": run.attempt,
            "result": "applied",
            "marker_ref": marker.ref,
            "object_format": "sha1",
            "marker_object": objects.applied,
        }
        answers = []
        for change in (
            {"attempt_id": "f" * 32},
            {"marker_object": objects.sealed},
            {"result": "sealed", "marker_object": objects.sealed},
            {},
            {},
        ):
            kept = await scene.record(
                run.seats[settle.CUSTODIAN],
                record="stop_readback",
                task_id=scene.TASK,
                operation_id=scene.OPERATION,
                readback=body | change,
            )
            answers.append((kept["status"], kept["reason"]))
        denied = await scene.record(
            run.seats[scene.CHECKER],
            record="stop_readback",
            task_id=scene.TASK,
            operation_id=scene.OPERATION,
            readback=body,
        )
    assert answers == [
        ("refused", "attempt_unknown"),
        ("refused", "readback_mismatch"),
        ("refused", "invalid_request"),
        ("accepted", ""),
        ("refused", "attempt_ended"),
    ]
    assert denied["reason"] == "not_authorised"
    assert len(_ends(store)) == 1
