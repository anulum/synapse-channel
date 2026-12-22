# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — reads of chosen event kinds go through an index, in log order
"""Reads filtered by event kind: the same rows as a scan, without reading the rest of the log."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.persistence import EventStore, StoredEvent
from synapse_channel.core.persistence_reader import EventLogReader

INDEX = "events_kind_seq_ts_idx"
KINDS = ("chat", "chat", "claim", "chat", "release", "chat", "ledger_progress", "chat")
"""One turn of the seeded log: mostly chat, as in a hub that has run for a while."""


def _seed(path: Path, turns: int = 12) -> None:
    with EventStore(path) as store:
        for number in range(turns * len(KINDS)):
            store.append(KINDS[number % len(KINDS)], {"n": number})


def _drop_index(path: Path) -> None:
    with closing(sqlite3.connect(path)) as connection:
        connection.execute(f"DROP INDEX {INDEX}")
        connection.commit()


def _index_names(path: Path) -> set[str]:
    with closing(sqlite3.connect(path)) as connection:
        rows = connection.execute("SELECT name FROM sqlite_master WHERE type = 'index'")
        return {str(row[0]) for row in rows}


@contextmanager
def _plans(log: EventStore) -> Iterator[Callable[[], list[list[str]]]]:
    """Record the statements a log runs on its events; the call returns SQLite's plan for each."""
    connection = log.storage.connection
    statements: list[str] = []
    connection.set_trace_callback(statements.append)

    def plans() -> list[list[str]]:
        connection.set_trace_callback(None)
        return [
            [str(row[3]) for row in connection.execute(f"EXPLAIN QUERY PLAN {statement}")]
            for statement in statements
            if statement.startswith("SELECT") and " FROM events" in statement
        ]

    try:
        yield plans
    finally:
        connection.set_trace_callback(None)


Read = Callable[[EventStore | EventLogReader], list[StoredEvent]]
Expected = Callable[[StoredEvent], bool]

READS: dict[str, tuple[Read, Expected, slice]] = {
    "one kind": (
        lambda log: list(log.iter_events(kinds=("claim",))),
        lambda event: event.kind == "claim",
        slice(None),
    ),
    "several kinds": (
        lambda log: list(log.iter_events(kinds=("release", "chat", "claim"))),
        lambda event: event.kind in {"release", "chat", "claim"},
        slice(None),
    ),
    "a kind named twice": (
        lambda log: list(log.iter_events(kinds=("claim", "release", "claim"))),
        lambda event: event.kind in {"claim", "release"},
        slice(None),
    ),
    "between two sequences": (
        lambda log: list(log.iter_events(kinds=("chat", "claim"), after_seq=9, through_seq=60)),
        lambda event: event.kind in {"chat", "claim"} and 9 < event.seq <= 60,
        slice(None),
    ),
    "a page after a cursor": (
        lambda log: log.read_since(17, kinds=("chat", "release"), limit=7),
        lambda event: event.kind in {"chat", "release"} and event.seq > 17,
        slice(7),
    ),
    "the newest": (
        lambda log: log.read_latest(kinds=("claim", "release"), limit=5),
        lambda event: event.kind in {"claim", "release"},
        slice(-5, None),
    ),
    "a window": (
        lambda log: log.read_window(
            min_seq=5, max_seq=70, since_ts=0.0, until_ts=4e9, kinds=("chat", "claim"), limit=11
        ),
        lambda event: event.kind in {"chat", "claim"} and 5 <= event.seq <= 70,
        slice(11),
    ),
    "a kind the log does not hold": (
        lambda log: list(log.iter_events(kinds=("handoff", "claim"))),
        lambda event: event.kind == "claim",
        slice(None),
    ),
}


@pytest.mark.parametrize("name", READS)
def test_the_index_changes_no_answer(name: str, tmp_path: Path) -> None:
    """A read returns the rows a filter over the whole log gives, with and without the index."""
    read, expected, part = READS[name]
    path = tmp_path / "hub.db"
    _seed(path)
    with EventStore(path) as store:
        wanted = [event for event in store.read_all() if expected(event)][part]
        assert wanted, "the seeded log must hold matching rows"
        assert read(store) == wanted
    _drop_index(path)
    with EventLogReader(path) as reader:
        assert read(reader) == wanted


@pytest.mark.parametrize("name", READS)
def test_a_filtered_read_neither_scans_nor_sorts(name: str, tmp_path: Path) -> None:
    """With the index SQLite touches the wanted kinds only and streams them in log order."""
    path = tmp_path / "hub.db"
    _seed(path)
    with EventStore(path) as store, _plans(store) as plans:
        READS[name][0](store)
        steps = [step for plan in plans() for step in plan]
    assert any(INDEX in step for step in steps), steps
    assert not [step for step in steps if step.startswith("SCAN") or "TEMP B-TREE" in step]


def test_a_log_without_the_index_is_read_in_one_pass(tmp_path: Path) -> None:
    """An older log opened by an owner that lost the index costs one scan, not one per kind."""
    path = tmp_path / "hub.db"
    _seed(path)
    with EventStore(path) as store:
        _drop_index(path)
        with _plans(store) as plans:
            events = list(store.iter_events(kinds=("claim", "release", "chat")))
            assert plans() == [["SCAN events"]]
    assert len(events) == 84


def test_no_kind_means_no_event(tmp_path: Path) -> None:
    """An empty choice of kinds is answered without reading the log, on every read."""
    path = tmp_path / "hub.db"
    _seed(path)
    with EventStore(path) as store, _plans(store) as plans:
        assert list(store.iter_events(kinds=())) == []
        assert store.read_since(0, kinds=()) == store.read_latest(kinds=()) == []
        assert store.read_window(kinds=(), limit=3) == []
        assert not [step for plan in plans() for step in plan if "INDEX" in step]


def test_very_many_kinds_are_read_in_one_pass(tmp_path: Path) -> None:
    """More kinds than one compound statement should hold fall back to a scan, unsorted."""
    path = tmp_path / "hub.db"
    _seed(path)
    kinds = ["claim", *(f"unknown_{number}" for number in range(600))]
    with EventStore(path) as store, _plans(store) as plans:
        events = list(store.iter_events(kinds=kinds))
        assert plans() == [["SCAN events"]]
    assert [event.kind for event in events] == ["claim"] * 12


def test_the_next_writable_open_adds_the_index(tmp_path: Path) -> None:
    """A log of an older release gets the index once; a read-only reader never adds it."""
    path = tmp_path / "hub.db"
    _seed(path)
    _drop_index(path)
    with EventLogReader(path) as reader:
        assert len(list(reader.iter_events(kinds=("claim", "release")))) == 24
    assert INDEX not in _index_names(path)
    EventStore(path).close()
    assert INDEX in _index_names(path)


def test_the_metrics_of_a_log_come_from_the_index(tmp_path: Path) -> None:
    """Counts and time bounds need no payload, so SQLite answers them from the index alone."""
    path = tmp_path / "hub.db"
    _seed(path)
    with EventStore(path) as store, _plans(store) as plans:
        metrics = store.event_metrics({"hour": 3600.0})
        steps = [step for plan in plans() for step in plan]
    assert metrics["events_by_kind"] == {
        "chat": 60,
        "claim": 12,
        "ledger_progress": 12,
        "release": 12,
    }
    assert steps and all(f"COVERING INDEX {INDEX}" in step for step in steps), steps


def test_building_a_hub_reads_its_whole_log_once(tmp_path: Path) -> None:
    """Only the state replay needs every event; the other folds of a start read their own kinds."""
    path = tmp_path / "hub.db"
    with EventStore(path) as store:
        for number in range(40):
            store.append("chat", {"sender": "A/one", "target": "all", "payload": f"m{number}"})
        SynapseHub(journal=store)
    with EventStore(path) as store, _plans(store) as plans:
        SynapseHub(journal=store)
        whole = [plan for plan in plans() if "SCAN events" in plan]
    assert whole == [["SCAN events"]]
