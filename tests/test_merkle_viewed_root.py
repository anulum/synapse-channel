# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — a streamed Merkle root over a projected view of the log
"""``run_root(view=...)`` commits the projected log without materialising it."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from synapse_channel.core.journal import EventKind
from synapse_channel.core.merkle import build_root, run_root
from synapse_channel.core.multihub_public_view import public_event_view
from synapse_channel.core.persistence import EventStore, StoredEvent
from synapse_channel.core.persistence_reader import EventLogReader


def _seed(path: Path) -> None:
    """Write served, partly served and withheld events."""
    store = EventStore(path)
    try:
        store.append(EventKind.CLAIM, {"task_id": "ALPHA/t1", "owner": "ALPHA/a"}, ts=1.0)
        store.append(
            EventKind.DELIVERY_RECEIPT_IMMEDIATE,
            {"delivered": False, "message_seq": 1, "dead_lettered": True, "target": "ALPHA/b"},
            ts=2.0,
        )
        store.append(EventKind.CLAIM_DENIAL, {"task_id_sha256": "a" * 64}, ts=3.0)
        store.append(EventKind.CLAIM, {"task_id": "ALPHA/t2", "owner": "ALPHA/a"}, ts=4.0)
    finally:
        store.close()


def _events(path: Path) -> list[StoredEvent]:
    """Read every stored event."""
    reader = EventLogReader(path)
    try:
        return list(reader.iter_events())
    finally:
        reader.close()


def test_a_viewed_root_equals_the_root_of_the_viewed_events(tmp_path: Path) -> None:
    """Streaming through the view commits exactly what materialising the view would."""
    database = tmp_path / "hub.db"
    _seed(database)
    viewed = [public_event_view(event) for event in _events(database)]

    assert run_root(database, view=public_event_view) == build_root(viewed)


def test_the_view_changes_the_commitment_and_the_default_is_the_raw_log(tmp_path: Path) -> None:
    """A withheld kind and a dropped field change the root; without a view nothing is projected."""
    database = tmp_path / "hub.db"
    _seed(database)
    raw = _events(database)

    assert run_root(database) == build_root(raw)
    assert run_root(database, view=public_event_view).root != run_root(database).root


def test_a_viewed_root_honours_the_sequence_ceiling(tmp_path: Path) -> None:
    """``through_seq`` bounds the projected commitment as it bounds the raw one."""
    database = tmp_path / "hub.db"
    _seed(database)
    viewed = [public_event_view(event) for event in _events(database)]

    assert run_root(database, through_seq=3, view=public_event_view) == build_root(
        viewed, through_seq=3
    )


@pytest.mark.parametrize(
    "renumber",
    [lambda seq: 1, lambda seq: seq * 2, lambda seq: seq + 100],
    ids=["descending", "ascending-doubled", "ascending-shifted"],
)
def test_a_view_that_changes_the_sequence_is_refused(
    tmp_path: Path, renumber: Callable[[int], int]
) -> None:
    """A view must return each event with its own ``seq``, even when the renumbering ascends.

    A doubled or shifted sequence would still fold in order, but its root and ``through_seq``
    would no longer describe the log.
    """
    database = tmp_path / "hub.db"
    _seed(database)

    with pytest.raises(ValueError, match="a view must keep each event's seq"):
        run_root(database, view=lambda event: event._replace(seq=renumber(event.seq)))
    with pytest.raises(ValueError, match="a view must keep each event's seq"):
        run_root(
            database,
            through_seq=2,
            view=lambda event: event._replace(seq=renumber(event.seq)),
        )
    assert run_root(database, view=public_event_view) == build_root(
        [public_event_view(event) for event in _events(database)]
    )
