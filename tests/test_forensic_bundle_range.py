# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the range and the cost of a forensic export
"""A forensic export commits the log once and carries exactly the range that was asked for."""

from __future__ import annotations

import hashlib
import sys
import tracemalloc
from collections.abc import Iterator
from pathlib import Path
from types import FrameType
from typing import Any, cast

import pytest

from invalid_arguments import invalid_arguments
from synapse_channel.core.forensic_bundle import (
    LEVEL_AUTHORITATIVE,
    ForensicBundleError,
    export_forensic_bundle,
    verify_forensic_bundle,
)
from synapse_channel.core.journal import EventKind
from synapse_channel.core.merkle import run_root
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.signature_suite import SUITE_ED25519, SuiteKey, TrustedKey

_KEY = SuiteKey(SUITE_ED25519, bytes(range(32)))
_TRUST = {_KEY.key_id(): TrustedKey(_KEY.suite, _KEY.public_bytes())}


@pytest.fixture
def store(tmp_path: Path) -> Iterator[EventStore]:
    """Give an empty event store and close it afterwards."""
    with EventStore(tmp_path / "hub.db") as opened:
        yield opened


def _fill(store: EventStore, count: int, *, text: str = "hello") -> None:
    """Append ``count`` events, of which every third is a claim and the rest are chats."""
    for place in range(1, count + 1):
        if place % 3 == 0:
            store.append(EventKind.CLAIM, {"task_id": f"T-{place}", "owner": "P/a"}, ts=place)
        else:
            chat = {"sender": "P/a", "target": "all", "payload": f"{place} {text}"}
            store.append(EventKind.CHAT, chat, ts=place)


def _export(store: EventStore, *, first: Any = None, last: Any = None) -> dict[str, object]:
    return export_forensic_bundle(
        store,
        scope="project:P",
        level=LEVEL_AUTHORITATIVE,
        signing_key=_KEY,
        from_seq=first,
        to_seq=last,
    )


@pytest.mark.parametrize(
    ("first", "last", "carried"),
    [
        (None, None, range(1, 12)),
        (4, None, range(4, 12)),
        (None, 7, range(1, 8)),
        (4, 7, range(4, 8)),
        (6, 6, range(6, 7)),
        (11, 11, range(11, 12)),
    ],
)
def test_a_range_is_carried_whole_and_proven_against_the_log_up_to_its_end(
    store: EventStore, tmp_path: Path, first: int | None, last: int | None, carried: range
) -> None:
    """Entries, bounds and root belong to the range that was asked for."""
    _fill(store, 11)
    bundle = _export(store, first=first, last=last)

    entries = cast("list[dict[str, Any]]", bundle["entries"])
    assert [entry["seq"] for entry in entries] == list(carried)
    assert [entry["proof"]["index"] for entry in entries] == [seq - 1 for seq in carried]
    assert [entry["stub"] for entry in entries] == [seq % 3 != 0 for seq in carried]
    assert (bundle["from_seq"], bundle["to_seq"]) == (carried[0], carried[-1])
    assert bundle["merkle_root"] == run_root(tmp_path / "hub.db", through_seq=carried[-1]).root
    assert verify_forensic_bundle(bundle, _TRUST).entry_count == len(carried)


@pytest.mark.parametrize(
    ("first", "last", "reason"),
    [
        (0, None, "invalid_range"),
        (None, -1, "invalid_range"),
        (3, 2, "invalid_range"),
        (None, True, "invalid_range"),
        (12, None, "invalid_range"),
        (12, 14, "range_gap"),
        (4, 12, "range_gap"),
    ],
)
def test_a_range_that_the_log_does_not_hold_is_refused(
    store: EventStore, first: object, last: object, reason: str
) -> None:
    """A wrong bound is told apart from a range that the log holds only in part."""
    _fill(store, 11)
    with pytest.raises(ForensicBundleError) as refused:
        _export(store, first=first, last=last)
    assert refused.value.reason == reason


@pytest.mark.parametrize(("first", "last"), [("1", None), (2.0, 3)])
def test_a_bound_that_is_no_whole_number_is_refused(
    pytestconfig: pytest.Config, store: EventStore, first: object, last: object
) -> None:
    """A text or a fraction from a caller without type checks gets the authored refusal."""
    _fill(store, 11)
    with (
        pytest.raises(ForensicBundleError) as refused,
        # The export hands the bound to its reader, and the reader to the check of the range.
        invalid_arguments(pytestconfig, "core.forensic_bundle", *["from_seq"] * 3),
    ):
        _export(store, first=first, last=last)
    assert refused.value.reason == "invalid_range"


def _hashes_of_an_export(store: EventStore) -> int:
    """Return how many SHA-256 values one export of the whole log starts."""
    started = 0

    def count(_frame: FrameType, event: str, called: object) -> None:
        nonlocal started
        started += event == "c_call" and called is hashlib.sha256

    sys.setprofile(count)
    try:
        _export(store)
    finally:
        sys.setprofile(None)
    return started


def test_the_tree_is_hashed_once_for_all_proofs(store: EventStore) -> None:
    """An export hashes every leaf and every node one time, however many proofs it carries."""
    _fill(store, 40)
    small = _hashes_of_an_export(store)
    _fill(store, 40)
    large = _hashes_of_an_export(store)
    # A tree of n leaves has 2n - 1 nodes, so 40 more events add 80 hashes.
    assert large - small == 80


def test_withheld_texts_stay_out_of_the_memory_of_an_export(store: EventStore) -> None:
    """The text of a withheld event is hashed and dropped, not kept until the end."""
    text = "x" * 50_000
    _fill(store, 120, text=text)
    tracemalloc.start()
    try:
        bundle = _export(store)
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert len(cast("list[object]", bundle["entries"])) == 120
    assert peak < 80 * len(text) / 4
