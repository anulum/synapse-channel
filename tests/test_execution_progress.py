# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — execution progress
"""The progress command rejects a step that does not increase and journals stalls."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from synapse_channel.cli import main
from synapse_channel.core.attention_store import default_attention_store
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.secure_path import assert_owner_only_file_path


def _private_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep attention rows in an owner-only directory for this test."""
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_STATE_HOME", str(state))


def _run(capsys: pytest.CaptureFixture[str], database: Path, *args: str) -> tuple[int, str]:
    """Run one shipped progress command and return its exit code and stdout."""
    code = main(["progress", *args, "--db", str(database)])
    return code, capsys.readouterr().out.strip()


def _rows(database: Path, kind: str) -> list[dict[str, object]]:
    """Return the payloads of one journaled transition kind."""
    store = EventStore(database)
    try:
        return [dict(event.payload) for event in store.iter_events(kinds=(kind,))]
    finally:
        store.close()


def _alert(key: str) -> tuple[str, str, str, str] | None:
    """Return the stored attention row for one key."""
    with closing(sqlite3.connect(default_attention_store())) as connection:
        found = connection.execute(
            "SELECT kind, state, subject, action FROM alerts WHERE key = ?",
            (key,),
        ).fetchone()
    if found is None:
        return None
    kind, state, subject, action = found
    return (str(kind), str(state), str(subject), str(action))


def _sidecar(database: Path) -> Path:
    """Return the volatile progress book beside one journal."""
    return Path(f"{database}.execution-progress.json")


def test_two_beats_then_a_lower_step_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A second higher step is accepted, and a step that does not increase is refused."""
    database = tmp_path / "hub.db"
    first, first_out = _run(
        capsys, database, "beat", "--task", "task-a", "--step", "1", "--now", "10"
    )
    second, second_out = _run(
        capsys, database, "beat", "--task", "task-a", "--step", "2", "--now", "11"
    )
    refused, refused_out = _run(
        capsys, database, "beat", "--task", "task-a", "--step", "2", "--now", "12"
    )

    assert (first, first_out) == (0, "accepted")
    assert (second, second_out) == (0, "accepted")
    assert refused == 1
    assert refused_out == "synapse progress: step 2 does not increase"
    assert _rows(database, "claim_stalled") == []
    assert _rows(database, "claim_progress_resumed") == []
    book = json.loads(_sidecar(database).read_text(encoding="utf-8"))
    assert book["started_at"] == 10
    assert book["steps"] == {"task-a": 2}
    assert_owner_only_file_path(_sidecar(database), purpose="progress sidecar")


def test_default_stall_notifies_and_a_second_sweep_stays_still(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An omitted stall action notifies once, leaves the claim held, and does not repeat."""
    _private_state(tmp_path, monkeypatch)
    database = tmp_path / "hub.db"
    assert _run(
        capsys,
        database,
        "beat",
        "--task",
        "task-a",
        "--step",
        "1",
        "--now",
        "1",
        "--started-at",
        "0",
    ) == (0, "accepted")
    first, first_out = _run(
        capsys,
        database,
        "sweep",
        "--task",
        "task-a",
        "--now",
        "40",
        "--ttl",
        "5",
        "--owner",
        "agent-a",
    )
    second, second_out = _run(
        capsys,
        database,
        "sweep",
        "--task",
        "task-a",
        "--now",
        "41",
        "--ttl",
        "5",
        "--owner",
        "agent-a",
    )

    assert (first, first_out) == (0, "notify")
    assert (second, second_out) == (0, "still")
    assert _rows(database, "claim_stalled") == [
        {"task_id": "task-a", "action": "notify", "owner": "agent-a", "held": True}
    ]
    assert _alert("claim_stalled:task-a") == (
        "stale_data",
        "open",
        "task-a",
        "The claim stopped making progress",
    )


def test_release_after_grace_drops_the_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """release is accepted once the startup grace has elapsed in this lifetime."""
    _private_state(tmp_path, monkeypatch)
    database = tmp_path / "hub.db"
    assert _run(
        capsys,
        database,
        "beat",
        "--task",
        "task-a",
        "--step",
        "1",
        "--now",
        "1",
        "--started-at",
        "0",
    ) == (0, "accepted")
    code, out = _run(
        capsys,
        database,
        "sweep",
        "--task",
        "task-a",
        "--now",
        "30",
        "--ttl",
        "5",
        "--owner",
        "agent-a",
        "--on-stall",
        "release",
    )

    assert (code, out) == (0, "release")
    assert _rows(database, "claim_stalled") == [
        {"task_id": "task-a", "action": "release", "owner": "agent-a", "held": False}
    ]


def test_release_during_startup_grace_notifies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stall inside the startup grace notifies even when the claim asked to release."""
    _private_state(tmp_path, monkeypatch)
    database = tmp_path / "hub.db"
    assert _run(
        capsys,
        database,
        "beat",
        "--task",
        "task-a",
        "--step",
        "1",
        "--now",
        "1",
        "--started-at",
        "0",
    ) == (0, "accepted")
    code, out = _run(
        capsys,
        database,
        "sweep",
        "--task",
        "task-a",
        "--now",
        "20",
        "--ttl",
        "5",
        "--owner",
        "agent-a",
        "--on-stall",
        "release",
    )

    assert (code, out) == (0, "notify")
    assert _rows(database, "claim_stalled")[0]["held"] is True


def test_release_is_suppressed_when_the_stall_began_before_this_lifetime(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A beat from before the lifetime started does not release the claim."""
    _private_state(tmp_path, monkeypatch)
    database = tmp_path / "hub.db"
    assert _run(
        capsys,
        database,
        "beat",
        "--task",
        "task-a",
        "--step",
        "4",
        "--now",
        "10",
        "--started-at",
        "100",
    ) == (0, "accepted")
    code, out = _run(
        capsys,
        database,
        "sweep",
        "--task",
        "task-a",
        "--now",
        "200",
        "--ttl",
        "5",
        "--owner",
        "agent-a",
        "--on-stall",
        "release",
    )

    assert (code, out) == (0, "notify")
    assert _rows(database, "claim_stalled")[0]["held"] is True


def test_a_claim_without_a_ttl_is_unjudged(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Omitting the progress TTL leaves the claim unjudged and writes no stall."""
    database = tmp_path / "hub.db"
    code, out = _run(
        capsys,
        database,
        "sweep",
        "--task",
        "task-a",
        "--now",
        "40",
        "--owner",
        "agent-a",
    )

    assert (code, out) == (0, "unjudged")
    assert _rows(database, "claim_stalled") == []


def test_an_unknown_stall_action_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A stall action other than notify or release is refused by name."""
    database = tmp_path / "hub.db"
    code, out = _run(
        capsys,
        database,
        "sweep",
        "--task",
        "task-a",
        "--now",
        "40",
        "--ttl",
        "5",
        "--owner",
        "agent-a",
        "--on-stall",
        "explode",
    )

    assert code == 1
    assert out == "synapse progress: on_stall explode is refused"
    assert _rows(database, "claim_stalled") == []
    assert not _sidecar(database).exists()


def test_a_new_lifetime_reseeds_a_lower_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Deleting the sidecar starts a lifetime that accepts an older step."""
    database = tmp_path / "hub.db"
    assert _run(
        capsys,
        database,
        "beat",
        "--task",
        "task-a",
        "--step",
        "5",
        "--now",
        "1",
        "--started-at",
        "0",
    ) == (0, "accepted")
    _sidecar(database).unlink()
    code, out = _run(
        capsys,
        database,
        "beat",
        "--task",
        "task-a",
        "--step",
        "1",
        "--now",
        "50",
        "--started-at",
        "50",
    )

    assert (code, out) == (0, "accepted")
    assert json.loads(_sidecar(database).read_text(encoding="utf-8"))["steps"] == {"task-a": 1}


def test_a_stall_before_any_beat_resumes_on_the_first_beat(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A claim that stalls before its first beat resumes when that beat arrives."""
    _private_state(tmp_path, monkeypatch)
    database = tmp_path / "hub.db"
    stalled, stalled_out = _run(
        capsys,
        database,
        "sweep",
        "--task",
        "task-a",
        "--now",
        "40",
        "--ttl",
        "5",
        "--owner",
        "agent-a",
        "--started-at",
        "0",
        "--on-stall",
        "notify",
    )
    resumed, resumed_out = _run(
        capsys,
        database,
        "beat",
        "--task",
        "task-a",
        "--step",
        "1",
        "--now",
        "41",
    )

    assert (stalled, stalled_out) == (0, "notify")
    assert (resumed, resumed_out) == (0, "resumed")
    assert _rows(database, "claim_progress_resumed") == [{"task_id": "task-a", "step": 1}]
    assert "task-a" not in json.loads(_sidecar(database).read_text(encoding="utf-8"))["stalled"]


def test_a_later_beat_after_a_stall_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A higher step after a stall journals the resume transition."""
    _private_state(tmp_path, monkeypatch)
    database = tmp_path / "hub.db"
    assert _run(
        capsys,
        database,
        "beat",
        "--task",
        "task-a",
        "--step",
        "1",
        "--now",
        "1",
        "--started-at",
        "0",
    ) == (0, "accepted")
    assert _run(
        capsys,
        database,
        "sweep",
        "--task",
        "task-a",
        "--now",
        "40",
        "--ttl",
        "5",
        "--owner",
        "agent-a",
        "--on-stall",
        "notify",
    ) == (0, "notify")
    code, out = _run(capsys, database, "beat", "--task", "task-a", "--step", "2", "--now", "41")

    assert (code, out) == (0, "resumed")
    assert _rows(database, "claim_progress_resumed") == [{"task_id": "task-a", "step": 2}]


def test_a_live_claim_is_not_stalled(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """A beat inside the progress TTL leaves the claim live and writes no stall."""
    database = tmp_path / "hub.db"
    assert _run(
        capsys,
        database,
        "beat",
        "--task",
        "task-a",
        "--step",
        "1",
        "--now",
        "10",
        "--started-at",
        "0",
    ) == (0, "accepted")
    code, out = _run(
        capsys,
        database,
        "sweep",
        "--task",
        "task-a",
        "--now",
        "12",
        "--ttl",
        "5",
        "--owner",
        "agent-a",
    )

    assert (code, out) == (0, "live")
    assert _rows(database, "claim_stalled") == []


def test_deep_sidecar_refuses_a_beat_before_opening_the_journal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unreadable lifetime cannot reset progress or create a replacement journal."""
    database = tmp_path / "hub.db"
    sidecar = _sidecar(database)
    raw = (
        '{"started_at":1,"steps":{},"last_at":{},"seeded":[],"stalled":[],"note":'
        + "[" * 512
        + "0"
        + "]" * 512
        + "}"
    )
    sidecar.write_text(raw, encoding="utf-8")
    code, output = _run(capsys, database, "beat", "--task", "task", "--step", "1", "--now", "2")
    assert (code, output) == (1, "synapse progress: invalid progress sidecar")
    assert sidecar.read_text(encoding="utf-8") == raw
    assert not database.exists()
