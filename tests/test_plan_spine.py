# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — plan item and registration digest on a ledger task
"""A ledger task keeps an opaque plan item and refuses to rebind it."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from synapse_channel.core.handlers.planning import _declare_task, _update_task
from synapse_channel.core.handlers.planning_events import TaskEventRecorder
from synapse_channel.core.journal import EventKind, record_ledger_task
from synapse_channel.core.journal_replay import _ledger_task_from_payload, replay
from synapse_channel.core.ledger import Blackboard, LedgerTask
from synapse_channel.core.multihub_public_view import public_event_view
from synapse_channel.core.persistence import EventStore, StoredEvent
from synapse_channel.core.plan_spine import bind_plan_spine, registration_digest

ITEM = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
OTHER = "01ARZ3NDEKTSV4RRFFQ69G5FAW"
DOC = {"intake": "plan", "n": 1}
OTHER_DOC = {"intake": "other"}


def _digest(document: Mapping[str, Any] | None = None) -> str:
    return registration_digest(DOC if document is None else document)


def _declare(
    board: Blackboard, data: dict[str, Any], task_id: str = "T1"
) -> tuple[bool, str, LedgerTask | None]:
    events = TaskEventRecorder("H/operator", None)
    return _declare_task(board, events, "H/operator", data, task_id, [], None)


def _update(
    board: Blackboard, data: dict[str, Any], task_id: str = "T1"
) -> tuple[bool, str, LedgerTask | None]:
    events = TaskEventRecorder("H/operator", None)
    return _update_task(board, events, "H/operator", task_id, data, None)


def _bound_frame() -> dict[str, Any]:
    return {
        "title": "Write the spine",
        "plan_item": ITEM,
        "registration_sha256": _digest(),
        "intake_doc": DOC,
    }


def test_matching_intake_binds_and_replays(tmp_path: Path) -> None:
    board = Blackboard()
    ok, message, task = _declare(board, _bound_frame())
    assert ok
    assert task is not None
    assert "declared" in message
    assert task.plan_item == ITEM
    assert task.registration_sha256 == _digest()
    assert task.as_dict()["plan_item"] == ITEM
    assert task.as_dict()["registration_sha256"] == _digest()

    store = EventStore(tmp_path / "journal.db")
    record_ledger_task(store, task)
    restored = replay(store).blackboard.tasks["T1"]
    assert restored.plan_item == ITEM
    assert restored.registration_sha256 == _digest()

    viewed = public_event_view(
        StoredEvent(seq=1, ts=1.0, kind=EventKind.LEDGER_TASK, payload=task.as_dict())
    )
    assert viewed.payload["plan_item"] == ITEM
    assert viewed.payload["registration_sha256"] == _digest()


def test_digest_can_be_derived_from_the_intake_document() -> None:
    board = Blackboard()
    ok, _message, task = _declare(board, {"title": "Derived", "plan_item": ITEM, "intake_doc": DOC})
    assert ok
    assert task is not None
    assert task.registration_sha256 == _digest()


def test_mismatched_digest_is_refused_and_creates_nothing() -> None:
    board = Blackboard()
    ok, message, task = _declare(
        board,
        {
            "title": "Mismatch",
            "plan_item": ITEM,
            "registration_sha256": _digest(OTHER_DOC),
            "intake_doc": DOC,
        },
    )
    assert not ok
    assert task is None
    assert message == "Task 'T1' registration digest does not match the intake document."
    assert "T1" not in board.tasks


def test_task_without_a_plan_item_keeps_the_historical_view() -> None:
    board = Blackboard()
    ok, _message, task = _declare(board, {"title": "Plain"})
    assert ok
    assert task is not None
    assert task.plan_item == ""
    assert "plan_item" not in task.as_dict()
    assert "registration_sha256" not in task.as_dict()
    again, _again_message, repeated = _declare(board, {"title": "Plain renamed"})
    assert again
    assert repeated is not None
    assert repeated.plan_item == ""
    assert repeated.version == 2


def test_rebind_and_contradicting_document_are_refused() -> None:
    board = Blackboard()
    assert _declare(board, _bound_frame())[0]
    ok, message, task = _declare(
        board,
        {
            "title": "Rebound",
            "plan_item": OTHER,
            "registration_sha256": _digest(),
        },
    )
    assert not ok
    assert task is None
    assert message == "Task 'T1' plan item is immutable."
    assert board.tasks["T1"].plan_item == ITEM
    assert board.tasks["T1"].version == 1

    confirmed, _confirmed_message, same = _declare(board, _bound_frame())
    assert confirmed
    assert same is not None
    assert same.plan_item == ITEM
    assert same.version == 2

    contradicted, contradicted_message, _lost = _update(
        board, {"status": "done", "intake_doc": OTHER_DOC}
    )
    assert not contradicted
    assert "does not match" in contradicted_message
    assert board.tasks["T1"].status == "open"
    assert board.tasks["T1"].plan_item == ITEM


def test_update_keeps_the_spine_and_can_bind_once() -> None:
    board = Blackboard()
    assert _declare(board, _bound_frame())[0]
    ok, _message, task = _update(board, {"status": "in_progress"})
    assert ok
    assert task is not None
    assert task.status == "in_progress"
    assert task.plan_item == ITEM
    assert task.registration_sha256 == _digest()

    plain = Blackboard()
    assert _declare(plain, {"title": "Later"}, task_id="T2")[0]
    bound, _bound_message, later = _update(
        plain,
        {"status": "blocked", "plan_item": OTHER, "registration_sha256": _digest(OTHER_DOC)},
        task_id="T2",
    )
    assert bound
    assert later is not None
    assert later.plan_item == OTHER
    refused, refused_message, _untouched = _update(
        plain, {"plan_item": ITEM, "registration_sha256": _digest()}, task_id="T2"
    )
    assert not refused
    assert refused_message == "Task 'T2' plan item is immutable."
    assert plain.tasks["T2"].plan_item == OTHER
    assert plain.tasks["T2"].status == "blocked"


def test_a_failed_write_does_not_store_a_prepared_spine() -> None:
    board = Blackboard()
    ok, message, task = _declare(
        board, {"title": " ", "plan_item": ITEM, "registration_sha256": _digest()}
    )
    assert not ok
    assert task is None
    assert message == "Task title is required."
    assert "T1" not in board.tasks

    assert _declare(board, {"title": "Held"})[0]
    failed, failed_message, _lost = _update(
        board,
        {"status": "nope", "plan_item": ITEM, "registration_sha256": _digest()},
    )
    assert not failed
    assert "Unknown ledger status" in failed_message
    assert board.tasks["T1"].plan_item == ""
    assert "plan_item" not in board.tasks["T1"].as_dict()


def test_malformed_spine_fields_are_refused() -> None:
    digest = _digest()
    cases = (
        ({"plan_item": ITEM}, "needs both"),
        ({"registration_sha256": digest}, "needs both"),
        ({"plan_item": "", "registration_sha256": digest}, "needs both"),
        ({"plan_item": 1, "registration_sha256": digest}, "must be text"),
        ({"plan_item": "x" * 257, "registration_sha256": digest}, "too long"),
        ({"plan_item": ITEM, "registration_sha256": "ABCD"}, "64 hexadecimal"),
        ({"plan_item": ITEM, "registration_sha256": digest.upper()}, "64 hexadecimal"),
        ({"plan_item": ITEM, "registration_sha256": True}, "64 hexadecimal"),
        ({"plan_item": ITEM, "intake_doc": ["nope"]}, "must be an object"),
        ({"plan_item": ITEM, "intake_doc": {"n": 1.5}}, "cannot be canonicalised"),
        ({"plan_item": ITEM, "intake_doc": None, "registration_sha256": digest}, ""),
    )
    for frame, snippet in cases:
        board = Blackboard()
        payload = {"title": "Case", **frame}
        ok, message, _task = _declare(board, payload)
        if snippet:
            assert not ok
            assert snippet in message
            assert "T1" not in board.tasks
        else:
            assert ok
            assert board.tasks["T1"].plan_item == ITEM


def test_clearing_or_replacing_a_digest_is_immutable() -> None:
    board = Blackboard()
    assert _declare(board, _bound_frame())[0]
    cleared, cleared_message, _task = _update(board, {"plan_item": "  "})
    assert not cleared
    assert cleared_message == "Task 'T1' plan item is immutable."
    replaced, replaced_message, _lost = _update(board, {"registration_sha256": _digest(OTHER_DOC)})
    assert not replaced
    assert replaced_message == "Task 'T1' plan item is immutable."
    assert board.tasks["T1"].registration_sha256 == _digest()


def test_historical_payload_without_a_spine_restores_empty() -> None:
    restored = _ledger_task_from_payload(
        {"task_id": "T", "title": "t", "created_at": 1.0, "updated_at": 1.0}
    )
    assert restored.plan_item == ""
    assert restored.registration_sha256 == ""
    assert "plan_item" not in restored.as_dict()
    present = _ledger_task_from_payload(
        {
            "task_id": "T",
            "title": "t",
            "created_at": 1.0,
            "updated_at": 1.0,
            "plan_item": ITEM,
            "registration_sha256": _digest(),
        }
    )
    assert present.plan_item == ITEM
    assert present.as_dict()["registration_sha256"] == _digest()


def test_each_spine_field_is_listed_on_its_own() -> None:
    item_only = LedgerTask(task_id="T", title="t", created_at=1.0, updated_at=1.0, plan_item=ITEM)
    digest_only = LedgerTask(
        task_id="T",
        title="t",
        created_at=1.0,
        updated_at=1.0,
        registration_sha256=_digest(),
    )
    assert item_only.as_dict()["plan_item"] == ITEM
    assert "registration_sha256" not in item_only.as_dict()
    assert digest_only.as_dict()["registration_sha256"] == _digest()
    assert "plan_item" not in digest_only.as_dict()


def test_a_digest_without_an_item_still_refuses_a_later_digest() -> None:
    held, reason = bind_plan_spine(task_id="T", current_digest=_digest())
    assert held is None
    assert reason is None
    _spine, replaced = bind_plan_spine(
        task_id="T",
        current_digest=_digest(),
        registration_sha256=_digest(OTHER_DOC),
    )
    assert replaced == "Task 'T' plan item is immutable."


def test_transaction_schema_names_the_intake_fields() -> None:
    root = Path(__file__).resolve().parents[1]
    schema = json.loads(
        (root / "docs/contracts/waist/synapse.transaction.v1.schema.json").read_text()
    )
    properties = schema["properties"]
    assert properties["registration_sha256"]["pattern"] == "^[0-9a-f]{64}$"
    assert properties["intake_principal"]["type"] == "string"
    assert properties["intake_at_ms"]["type"] == "integer"
    assert "registration_sha256" not in schema["required"]
