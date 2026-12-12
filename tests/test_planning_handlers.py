# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — dedicated tests for the shared-plan (ledger) handlers

from __future__ import annotations

import copy
import sqlite3
from typing import TYPE_CHECKING, Any, cast

import pytest

from synapse_channel.core.atomic_operations import AtomicExecution
from synapse_channel.core.handlers import planning, planning_events
from synapse_channel.core.ledger import Blackboard, LedgerTask, ProgressNote
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.task_causality import TaskCausalParent

if TYPE_CHECKING:
    from synapse_channel.core.hub import SynapseHub


def _task_record(task_id: str) -> LedgerTask:
    """Create a stable record with the complete wire representation."""
    return LedgerTask(task_id=task_id, title="Do", created_at=1.0, updated_at=1.0)


class _RecordingBoard(Blackboard):
    """Keep the board indexes and capture the handler's write arguments."""

    def __init__(
        self,
        *,
        post_task_result: tuple[bool, str] = (True, "posted"),
        update_result: tuple[bool, str] = (True, "updated"),
        progress_result: tuple[bool, Any] = (True, None),
    ) -> None:
        super().__init__()
        self._post_task_result = post_task_result
        self._update_result = update_result
        self._progress_result = progress_result
        self.calls: dict[str, dict[str, Any]] = {}

    def post_task(self, **kwargs: Any) -> tuple[bool, str]:
        """Record a declaration and publish a real task on acceptance."""
        self.calls["post_task"] = kwargs
        ok, message = self._post_task_result
        if ok:
            self.tasks[kwargs["task_id"]] = _task_record(kwargs["task_id"])
        return ok, message

    def update_task(self, task_id: str, **kwargs: Any) -> tuple[bool, str]:
        """Record the proposed update alongside the target identifier."""
        self.calls["update_task"] = {"task_id": task_id, **kwargs}
        ok, message = self._update_result
        if ok:
            self.tasks[task_id] = _task_record(task_id)
        return ok, message

    def post_progress(self, **kwargs: Any) -> tuple[bool, Any]:
        """Capture the progress arguments and return the configured outcome."""
        self.calls["post_progress"] = kwargs
        return self._progress_result

    def prepare_plan_spine(self, task_id: str, frame: Any) -> tuple[None, None]:
        """Leave the plan pair untouched, as a frame without spine keys does."""
        self.calls["prepare_plan_spine"] = {"task_id": task_id, "frame": frame}
        return None, None

    def publish_from(self, candidate: Blackboard) -> None:
        """Keep recorded calls together with the committed candidate."""
        super().publish_from(candidate)
        assert isinstance(candidate, _RecordingBoard)
        self.calls = candidate.calls


class _FakeMutationActor:
    async def run_subject(
        self,
        subject: Any,
        mutate: Any,
        *,
        persist: Any = None,
        publish_candidate: Any,
    ) -> Any:
        if persist is None:
            return mutate(subject)
        candidate = copy.deepcopy(subject)
        result = mutate(candidate)
        persist(result)
        publish_candidate(candidate)
        return result


class _FakeHub:
    def __init__(self, blackboard: _RecordingBoard, *, journal: EventStore | None = None) -> None:
        self.blackboard = blackboard
        self.journal = journal
        self.state_mutations = _FakeMutationActor()
        self.broadcasts: list[dict[str, Any]] = []
        self.sent: list[dict[str, Any]] = []
        self.remembered: list[tuple[dict[str, Any], dict[str, Any]]] = []

    def system(self, text: str, **fields: Any) -> dict[str, Any]:
        return {"text": text, **fields}

    async def broadcast(self, payload: dict[str, Any]) -> None:
        self.broadcasts.append(payload)

    async def send_json(self, websocket: Any, payload: dict[str, Any]) -> None:
        self.sent.append(payload)

    def remember(self, data: dict[str, Any], response: dict[str, Any]) -> None:
        self.remembered.append((data, response))


def _as_hub(hub: _FakeHub) -> SynapseHub:
    """Present the structural fake as the hub the handler expects."""
    return cast("SynapseHub", hub)


def _capture(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[Any]]:
    log: dict[str, list[Any]] = {"task": [], "progress": []}

    def _task(journal: Any, payload: Any) -> None:
        log["task"].append(payload)

    def _progress(journal: Any, payload: Any) -> None:
        log["progress"].append(payload)

    monkeypatch.setattr(planning_events, "record_ledger_task", _task)
    monkeypatch.setattr(planning, "record_ledger_progress", _progress)
    return log


class TestHandleLedgerTask:
    async def test_causal_parent_is_validated_and_persisted(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        parent = TaskCausalParent("hub-a", 9, "a" * 64)
        captured: list[TaskCausalParent | None] = []

        def record(_journal: Any, _task: Any, *, causal_parent: TaskCausalParent) -> None:
            captured.append(causal_parent)

        monkeypatch.setattr(planning_events, "record_ledger_task", record)
        board = _RecordingBoard()
        hub = _FakeHub(board, journal=EventStore(":memory:"))

        await planning.handle_ledger_task(
            _as_hub(hub),
            "alice",
            {"task_id": "t1", "title": "Do", "causal_parent": parent.to_dict()},
            object(),
        )

        assert captured == [parent]
        assert hub.broadcasts[0]["task"] == _task_record("t1").as_dict()

    async def test_malformed_causal_parent_is_private_and_inert(self) -> None:
        board = _RecordingBoard()
        hub = _FakeHub(board, journal=EventStore(":memory:"))

        await planning.handle_ledger_task(
            _as_hub(hub),
            "alice",
            {"task_id": "t1", "title": "Do", "causal_parent": {"hub_id": "bad"}},
            object(),
        )

        assert board.calls == {}
        assert hub.broadcasts == []
        assert hub.sent[0]["msg_type"] == MessageType.ERROR
        assert hub.sent[0]["target"] == "alice"
        assert "causal_parent" in hub.sent[0]["text"]

    async def test_accepted_task_is_journalled_and_broadcast(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = _capture(monkeypatch)
        board = _RecordingBoard()
        hub = _FakeHub(board, journal=EventStore(":memory:"))
        await planning.handle_ledger_task(
            _as_hub(hub),
            "alice",
            {"task_id": " t1 ", "title": "Do", "depends_on": ["a", "b"]},
            object(),
        )
        assert board.calls["post_task"]["task_id"] == "t1"
        assert board.calls["post_task"]["depends_on"] == ["a", "b"]
        assert board.calls["post_task"]["author"] == "alice"
        assert hub.broadcasts[0]["msg_type"] == MessageType.LEDGER_TASK_POSTED
        assert hub.broadcasts[0]["task"] == _task_record("t1").as_dict()
        assert len(log["task"]) == 1

    async def test_non_list_depends_on_becomes_empty_and_skips_journal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = _capture(monkeypatch)
        board = _RecordingBoard()
        hub = _FakeHub(board, journal=None)
        await planning.handle_ledger_task(
            _as_hub(hub), "alice", {"task_id": "t1", "depends_on": "nope"}, object()
        )
        assert board.calls["post_task"]["depends_on"] == []
        assert hub.broadcasts
        assert log["task"] == []

    async def test_rejected_task_is_reported_privately(self) -> None:
        board = _RecordingBoard(post_task_result=(False, "duplicate id"))
        hub = _FakeHub(board)
        await planning.handle_ledger_task(_as_hub(hub), "alice", {"task_id": "t1"}, object())
        assert hub.broadcasts == []
        assert hub.sent[0]["msg_type"] == MessageType.ERROR
        assert hub.sent[0]["target"] == "alice"
        assert hub.sent[0]["text"] == "duplicate id"


class TestHandleLedgerTaskUpdate:
    async def test_accepted_update_is_journalled_and_broadcast(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = _capture(monkeypatch)
        board = _RecordingBoard()
        hub = _FakeHub(board, journal=EventStore(":memory:"))
        await planning.handle_ledger_task_update(
            _as_hub(hub),
            "alice",
            {"task_id": "t1", "status": "done", "suggested_owner": "bob"},
            object(),
        )
        assert board.calls["update_task"] == {
            "task_id": "t1",
            "status": "done",
            "suggested_owner": "bob",
            "project": None,
            "author": "alice",
            "expected_version": None,
        }
        assert hub.broadcasts[0]["msg_type"] == MessageType.LEDGER_TASK_UPDATED
        assert len(log["task"]) == 1

    async def test_absent_status_and_owner_pass_none(self, monkeypatch: pytest.MonkeyPatch) -> None:
        log = _capture(monkeypatch)
        board = _RecordingBoard()
        hub = _FakeHub(board, journal=None)
        await planning.handle_ledger_task_update(_as_hub(hub), "alice", {"task_id": "t1"}, object())
        assert board.calls["update_task"] == {
            "task_id": "t1",
            "status": None,
            "suggested_owner": None,
            "project": None,
            "author": "alice",
            "expected_version": None,
        }
        assert hub.broadcasts
        assert log["task"] == []

    async def test_rejected_update_is_reported_privately(self) -> None:
        board = _RecordingBoard(update_result=(False, "unknown task"))
        hub = _FakeHub(board)
        await planning.handle_ledger_task_update(_as_hub(hub), "alice", {"task_id": "t1"}, object())
        assert hub.broadcasts == []
        assert hub.sent[0]["msg_type"] == MessageType.ERROR
        assert hub.sent[0]["text"] == "unknown task"


class TestHandleLedgerProgress:
    def _note(self) -> ProgressNote:
        return ProgressNote(
            task_id="t1", author="alice", kind="note", text="progress", posted_at=1.0
        )

    async def test_accepted_progress_is_journalled_and_broadcast(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = _capture(monkeypatch)
        note = self._note()
        board = _RecordingBoard(progress_result=(True, note))
        hub = _FakeHub(board, journal=EventStore(":memory:"))
        await planning.handle_ledger_progress(
            _as_hub(hub),
            "alice",
            {"task_id": "t1", "payload": "progress", "kind": "note"},
            object(),
        )
        # ``text`` falls back to ``payload`` when ``text`` is absent.
        assert board.calls["post_progress"]["text"] == "progress"
        assert hub.broadcasts[0]["msg_type"] == MessageType.LEDGER_PROGRESS_POSTED
        assert hub.broadcasts[0]["text"] == "Progress from alice"
        assert hub.broadcasts[0]["note"] == note.as_dict()
        assert len(log["progress"]) == 1

    async def test_accepted_progress_without_journal_skips_record(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        log = _capture(monkeypatch)
        board = _RecordingBoard(progress_result=(True, self._note()))
        hub = _FakeHub(board, journal=None)
        await planning.handle_ledger_progress(
            _as_hub(hub), "alice", {"task_id": "t1", "text": "hi"}, object()
        )
        assert board.calls["post_progress"]["text"] == "hi"
        assert hub.broadcasts
        assert log["progress"] == []

    async def test_rejected_kind_is_reported_privately(self) -> None:
        board = _RecordingBoard(progress_result=(False, "unknown kind"))
        hub = _FakeHub(board)
        await planning.handle_ledger_progress(_as_hub(hub), "alice", {"task_id": "t1"}, object())
        assert hub.broadcasts == []
        assert hub.sent[0]["msg_type"] == MessageType.ERROR
        assert hub.sent[0]["text"] == "unknown kind"

    async def test_non_progress_note_result_is_rejected(self) -> None:
        # ok is True but the result is not a ProgressNote -> still a private error.
        board = _RecordingBoard(progress_result=(True, "not-a-note"))
        hub = _FakeHub(board)
        await planning.handle_ledger_progress(_as_hub(hub), "alice", {"task_id": "t1"}, object())
        assert hub.broadcasts == []
        assert hub.sent[0]["msg_type"] == MessageType.ERROR
        assert hub.sent[0]["text"] == "not-a-note"
        with pytest.raises(RuntimeError, match="missing its response"):
            planning._required_atomic_response(AtomicExecution("replayed", None, None))


class TestJournalFailureRollback:
    """A journal append failure must roll the mutation back completely."""

    async def test_declare_new_task_is_popped_on_journal_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _raise(_journal: Any, _payload: Any) -> None:
            raise sqlite3.OperationalError("disk full")

        monkeypatch.setattr(planning_events, "record_ledger_task", _raise)
        board = _RecordingBoard()
        hub = _FakeHub(board, journal=EventStore(":memory:"))
        await planning.handle_ledger_task(
            _as_hub(hub), "alice", {"task_id": "t1", "title": "Do"}, object()
        )
        assert "t1" not in board.tasks
        assert hub.broadcasts == []
        assert "rolled back" in hub.sent[-1]["text"]

    async def test_declare_existing_task_is_restored_on_journal_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _raise(_journal: Any, _payload: Any) -> None:
            raise sqlite3.OperationalError("disk full")

        monkeypatch.setattr(planning_events, "record_ledger_task", _raise)
        board = _RecordingBoard()
        prior = _task_record("t1")
        prior.description = "pre-mutation"
        board.tasks["t1"] = prior
        hub = _FakeHub(board, journal=EventStore(":memory:"))
        await planning.handle_ledger_task(
            _as_hub(hub), "alice", {"task_id": "t1", "title": "Do"}, object()
        )
        restored = board.tasks["t1"]
        assert restored.description == "pre-mutation"
        assert hub.broadcasts == []
        assert "rolled back" in hub.sent[-1]["text"]

    async def test_update_is_restored_on_journal_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _raise(_journal: Any, _payload: Any) -> None:
            raise sqlite3.OperationalError("disk full")

        monkeypatch.setattr(planning_events, "record_ledger_task", _raise)
        board = _RecordingBoard()
        prior = _task_record("t1")
        prior.description = "pre-mutation"
        board.tasks["t1"] = prior
        hub = _FakeHub(board, journal=EventStore(":memory:"))
        await planning.handle_ledger_task_update(
            _as_hub(hub), "alice", {"task_id": "t1", "status": "done"}, object()
        )
        restored = board.tasks["t1"]
        assert restored.description == "pre-mutation"
        assert hub.broadcasts == []
        assert "rolled back" in hub.sent[-1]["text"]

    async def test_progress_is_not_published_on_journal_failure(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def _raise(_journal: Any, _payload: Any) -> None:
            raise sqlite3.OperationalError("disk full")

        monkeypatch.setattr(planning, "record_ledger_progress", _raise)
        note = ProgressNote(
            task_id="t1", author="alice", kind="note", text="progress", posted_at=1.0
        )
        board = _RecordingBoard(progress_result=(True, note))
        hub = _FakeHub(board, journal=EventStore(":memory:"))
        await planning.handle_ledger_progress(
            _as_hub(hub), "alice", {"task_id": "t1", "text": "progress"}, object()
        )
        assert hub.broadcasts == []
        assert "rolled back" in hub.sent[-1]["text"]
