# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the A2A HTTP+JSON bridge

from __future__ import annotations

from pathlib import Path

import pytest

from synapse_channel.a2a_errors import A2AStoreError
from synapse_channel.a2a_store import A2ATaskStore


def test_task_store_persists_tasks_and_push_configs(tmp_path: Path) -> None:
    state_file = tmp_path / "a2a-state.json"
    first_store = A2ATaskStore(storage_path=state_file)
    first_store.put(
        {
            "id": "task-a",
            "contextId": "ctx",
            "status": {"state": "TASK_STATE_COMPLETED"},
            "history": [],
        }
    )
    first_store.put_push_config(
        "task-a",
        {"id": "cfg-a", "webhookUrl": "https://example.test/hook"},
    )

    second_store = A2ATaskStore(storage_path=state_file)

    assert second_store.get("task-a") is not None
    assert second_store.get_push_config("task-a", "cfg-a") is not None


def test_task_store_reports_corrupt_state_file(tmp_path: Path) -> None:
    state_file = tmp_path / "a2a-state.json"
    state_file.write_text("{not valid json", encoding="utf-8")

    try:
        A2ATaskStore(storage_path=state_file)
    except ValueError as exc:
        assert "Invalid A2A state file" in str(exc)
        assert str(state_file) in str(exc)
    else:
        raise AssertionError("corrupt A2A state file was accepted")


def test_task_store_refuses_excessive_depth_before_recovery(tmp_path: Path) -> None:
    """Reject an unreadable checkpoint without overwriting it during startup."""
    path = tmp_path / "tasks.json"
    note = "[" * 511 + "0" + "]" * 511
    path.write_text('{"tasks":{},"note":' + note + "}", encoding="utf-8")
    assert A2ATaskStore(storage_path=path).get("absent") is None
    raw = '{"tasks":{},"note":[' + note + "]}"
    path.write_text(raw, encoding="utf-8")
    with pytest.raises(A2AStoreError, match="Invalid A2A state file"):
        A2ATaskStore(storage_path=path)
    assert path.read_text(encoding="utf-8") == raw


@pytest.mark.parametrize("raw", [b"[]", b"null", b"\xff"])
def test_task_store_rejects_unusable_state(tmp_path: Path, raw: bytes) -> None:
    """Report a non-object or invalid UTF-8 through the same store error as bad syntax."""
    path = tmp_path / "tasks.json"
    path.write_bytes(raw)
    with pytest.raises(A2AStoreError, match="Invalid A2A state file"):
        A2ATaskStore(storage_path=path)
    assert path.read_bytes() == raw


@pytest.mark.parametrize("depth", [510, 200_000])
def test_task_store_cannot_replace_a_readable_checkpoint_with_a_deeper_one(
    tmp_path: Path, depth: int
) -> None:
    """Keep the previous task through eviction, a refused write and a restart."""
    path = tmp_path / "tasks.json"
    store = A2ATaskStore(storage_path=path, max_tasks=1)
    # The document, its tasks table and the task itself contribute three levels.
    note: object = None
    for _ in range(509):
        note = [note]
    store.put({"id": "kept", "status": {"state": "TASK_STATE_COMPLETED"}, "note": note})
    before = path.read_bytes()
    for _ in range(509, depth):
        note = [note]
    with pytest.raises(A2AStoreError, match="nesting"):
        store.put({"id": "refused", "note": note})
    assert store.get("refused") is None
    assert store.get("kept") is not None
    assert path.read_bytes() == before
    assert not path.with_suffix(".json.tmp").exists()
    recovered = A2ATaskStore(storage_path=path)
    assert recovered.get("kept") is not None
    assert recovered.get("refused") is None
