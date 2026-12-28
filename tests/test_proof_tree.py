# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the tree that answers many inclusion proofs
"""Every proof of one tree agrees with RFC 6962, and the tree reads its events once."""

from __future__ import annotations

import hashlib
import tracemalloc
from collections.abc import Iterator
from pathlib import Path

import pytest

from synapse_channel.core.journal import EventKind
from synapse_channel.core.merkle import (
    EMPTY_ROOT,
    ProofTree,
    build_proof,
    build_root,
    leaf_hash,
    merkle_tree_hash,
    run_proof,
    run_root,
    verify_inclusion,
)
from synapse_channel.core.persistence import EventStore, StoredEvent


def _stream(count: int, *, step: int = 1, text: str = "") -> Iterator[StoredEvent]:
    """Yield ``count`` events, ``step`` sequences apart; an iterator can be read only once."""
    for place in range(1, count + 1):
        payload = {"task_id": f"T{place}", "text": f"{place}{text}"}
        yield StoredEvent(seq=place * step, ts=float(place), kind=EventKind.CLAIM, payload=payload)


def _node(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


def _split(size: int) -> int:
    """Return the largest power of two below ``size``, as RFC 6962 section 2.1 asks."""
    split = 1
    while split * 2 < size:
        split *= 2
    return split


def _rfc_root(leaves: list[bytes]) -> bytes:
    """Return the Merkle Tree Hash by the recursion of RFC 6962 section 2.1."""
    if len(leaves) == 1:
        return leaves[0]
    split = _split(len(leaves))
    return _node(_rfc_root(leaves[:split]), _rfc_root(leaves[split:]))


def _rfc_path(index: int, leaves: list[bytes]) -> list[bytes]:
    """Return the audit path by the recursion of RFC 6962 section 2.1.1."""
    if len(leaves) == 1:
        return []
    split = _split(len(leaves))
    if index < split:
        return [*_rfc_path(index, leaves[:split]), _rfc_root(leaves[split:])]
    return [*_rfc_path(index - split, leaves[split:]), _rfc_root(leaves[:split])]


@pytest.mark.parametrize("size", [1, 2, 3, 4, 5, 6, 7, 8, 9, 13, 16, 17, 31, 32, 33])
def test_every_proof_of_one_tree_agrees_with_the_recursion_of_the_standard(size: int) -> None:
    """Root and all paths of a tree that read its events once equal the written definition."""
    leaves = [leaf_hash(event) for event in _stream(size, step=3)]
    tree = ProofTree(_stream(size, step=3))

    assert tree.tree_size == size
    assert tree.bounds == (3, size * 3)
    assert tree.root == _rfc_root(leaves).hex() == merkle_tree_hash(leaves).hex()
    for index in range(size):
        proof = tree.proof_at(index)
        assert proof == tree.proof((index + 1) * 3)
        assert (proof.seq, proof.index, proof.tree_size) == ((index + 1) * 3, index, size)
        assert (proof.leaf, proof.root) == (leaves[index].hex(), tree.root)
        assert proof.path == tuple(node.hex() for node in _rfc_path(index, leaves))
        assert verify_inclusion(proof)


def test_a_sequence_outside_the_tree_has_no_proof() -> None:
    """A sequence before, between or behind the committed ones is not proven."""
    tree = ProofTree(_stream(4, step=10))
    assert [seq for seq in range(51) if tree.proof(seq)] == [10, 20, 30, 40]


@pytest.mark.parametrize("index", [-1, 4, 5])
def test_a_place_outside_the_tree_is_refused(index: int) -> None:
    """A negative place never reads from the end, and a place behind the leaves is an error."""
    with pytest.raises(IndexError, match=f"no leaf at index {index} in a tree of 4"):
        ProofTree(_stream(4)).proof_at(index)


def test_a_tree_of_no_events_has_the_empty_root_and_no_proof() -> None:
    """An empty log commits to the hash of nothing."""
    tree = ProofTree(())
    assert (tree.tree_size, tree.bounds, tree.root) == (0, (0, 0), EMPTY_ROOT)
    assert merkle_tree_hash([]).hex() == EMPTY_ROOT
    assert tree.proof(0) is None
    with pytest.raises(IndexError, match="no leaf at index 0 in a tree of 0"):
        tree.proof_at(0)


@pytest.mark.parametrize("last", [2, 1])
def test_events_out_of_log_order_are_refused(last: int) -> None:
    """A repeated or an earlier sequence would commit to another tree."""
    first, second = _stream(2)
    late = StoredEvent(seq=last, ts=3.0, kind=EventKind.CLAIM, payload={"task_id": "T3"})
    with pytest.raises(ValueError, match=f"ascending sequence order: got seq {last} after 2"):
        ProofTree((first, second, late))


def test_the_memory_of_a_tree_does_not_hold_the_payloads() -> None:
    """A tree over 8 MB of payload needs a small part of that while it reads."""
    text = "x" * 20_000
    tracemalloc.start()
    try:
        tree = ProofTree(_stream(400, text=text))
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert tree.tree_size == 400
    assert peak < 400 * len(text) / 8


def test_a_proof_from_a_store_equals_the_one_over_loaded_events(tmp_path: Path) -> None:
    """The proof that streams from the database names the root of the same ceiling."""
    database = tmp_path / "hub.db"
    with EventStore(database) as store:
        for event in _stream(11):
            store.append(event.kind, event.payload, ts=event.ts)
        events = tuple(store.iter_events())

    for ceiling in (None, 7):
        proof = run_proof(database, 5, through_seq=ceiling)
        assert proof is not None
        assert proof == build_proof(events, 5, through_seq=ceiling)
        assert proof.root == run_root(database, through_seq=ceiling).root
        assert proof.root == build_root(events, through_seq=ceiling).root
    assert run_proof(database, 8, through_seq=7) is None
