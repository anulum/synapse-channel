# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — event-log Merkle commitment regressions

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from typing import cast

import pytest

from synapse_channel.core.journal import EventKind
from synapse_channel.core.merkle import (
    EMPTY_ROOT,
    InclusionProof,
    RunningRoot,
    build_proof,
    build_root,
    leaf_hash,
    proof_from_json,
    proof_to_json,
    render_proof_markdown,
    render_root_markdown,
    root_to_json,
    run_proof,
    run_root,
    verify_inclusion,
    verify_root,
)
from synapse_channel.core.persistence import EventStore, StoredEvent


def _event(seq: int, kind: str = EventKind.CLAIM, **payload: object) -> StoredEvent:
    payload.setdefault("task_id", f"T{seq}")
    return StoredEvent(seq=seq, ts=float(seq), kind=kind, payload=payload)


def _events(count: int) -> tuple[StoredEvent, ...]:
    return tuple(_event(i) for i in range(1, count + 1))


def _seed(path: Path, events: tuple[StoredEvent, ...]) -> None:
    store = EventStore(path)
    for event in events:
        store.append(event.kind, event.payload, ts=event.ts)
    store.close()


def _node(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


# --- RFC 6962 known-answer construction -------------------------------------


def test_empty_log_root_is_sha256_of_empty_string() -> None:
    root = build_root(())
    assert root.tree_size == 0
    assert root.root == hashlib.sha256(b"").hexdigest()
    assert root.root == EMPTY_ROOT


def test_single_leaf_root_matches_rfc6962_leaf_hash() -> None:
    events = _events(1)
    root = build_root(events)
    assert root.root == leaf_hash(events[0]).hex()
    assert root.tree_size == 1


def test_two_leaf_root_matches_hand_computed_node() -> None:
    events = _events(2)
    expected = _node(leaf_hash(events[0]), leaf_hash(events[1])).hex()
    assert build_root(events).root == expected


def test_three_leaf_root_splits_at_largest_power_of_two() -> None:
    # RFC 6962: MTH(3) = node( node(l0,l1), l2 ).
    events = _events(3)
    left = _node(leaf_hash(events[0]), leaf_hash(events[1]))
    expected = _node(left, leaf_hash(events[2])).hex()
    assert build_root(events).root == expected


def test_root_is_order_independent_on_input() -> None:
    events = _events(9)
    assert build_root(tuple(reversed(events))).root == build_root(events).root


# --- inclusion proofs --------------------------------------------------------


@pytest.mark.parametrize("count", [1, 2, 3, 4, 7, 8, 16, 31])
def test_every_leaf_proof_verifies_against_the_root(count: int) -> None:
    events = _events(count)
    root = build_root(events)
    for event in events:
        proof = build_proof(events, event.seq)
        assert proof is not None
        assert proof.root == root.root
        assert verify_inclusion(proof) is True


def test_proof_records_position_and_leaf() -> None:
    events = _events(5)
    proof = build_proof(events, 3)
    assert proof is not None
    assert proof.seq == 3
    assert proof.index == 2
    assert proof.tree_size == 5
    assert proof.leaf == leaf_hash(events[2]).hex()


def test_single_event_proof_has_empty_path() -> None:
    proof = build_proof(_events(1), 1)
    assert proof is not None
    assert proof.path == ()
    assert verify_inclusion(proof) is True


def test_proof_for_absent_sequence_is_none() -> None:
    assert build_proof(_events(4), 99) is None


def test_through_seq_limits_the_committed_tree() -> None:
    events = _events(10)
    root = build_root(events, through_seq=5)
    assert root.tree_size == 5
    assert root.last_seq == 5
    assert root.through_seq == 5
    # An event past the ceiling cannot be proven against the truncated tree.
    assert build_proof(events, 8, through_seq=5) is None
    proof = build_proof(events, 4, through_seq=5)
    assert proof is not None
    assert verify_inclusion(proof) is True


# --- verification rejections -------------------------------------------------


def test_a_proof_that_moves_a_node_boundary_is_refused() -> None:
    """A two-leaf root is not reached by splitting the joined leaves at another boundary.

    ``SHA-256(0x01 || L0 || L1)`` is the root of the two leaves ``L0`` and ``L1``. Split anywhere
    else, as an empty leaf with both joined as the path entry or one byte with the other 63, the
    same bytes reach the same root for a leaf that is not in the log. Each hash must be 32 bytes.
    """
    events = _events(2)
    left, right = leaf_hash(events[0]), leaf_hash(events[1])
    root = build_root(events).root
    joined = left + right
    for leaf, entry in ((b"", joined), (joined[:1], joined[1:])):
        assert _node(leaf, entry).hex() == root
        moved = InclusionProof(
            seq=1, index=0, tree_size=2, leaf=leaf.hex(), path=(entry.hex(),), root=root
        )
        assert verify_inclusion(moved) is False
        assert verify_inclusion(proof_from_json(proof_to_json(moved))) is False


def test_verify_rejects_tampered_leaf() -> None:
    proof = build_proof(_events(6), 4)
    assert proof is not None
    assert verify_inclusion(replace(proof, leaf="00" * 32)) is False


def test_verify_rejects_tampered_path() -> None:
    proof = build_proof(_events(6), 4)
    assert proof is not None
    tampered = (*proof.path[:-1], "11" * 32)
    assert verify_inclusion(replace(proof, path=tampered)) is False


def test_verify_rejects_out_of_range_index() -> None:
    proof = build_proof(_events(6), 4)
    assert proof is not None
    assert verify_inclusion(replace(proof, index=-1)) is False
    assert verify_inclusion(replace(proof, index=6)) is False


@pytest.mark.parametrize("index", [-1, 1])
def test_a_position_outside_a_log_of_one_event_is_refused(index: int) -> None:
    """The path of such a log is empty, so its length cannot give the position away."""
    proof = build_proof(_events(1), 1)
    assert proof is not None
    assert verify_inclusion(replace(proof, index=index)) is False


def test_an_event_is_hashed_as_sorted_ascii_json() -> None:
    """Every machine must hash the same bytes, whatever the order of the fields."""
    event = StoredEvent(seq=7, ts=1.5, kind="claim", payload={"task_id": "T", "note": "é"})
    encoded = b'{"kind":"claim","payload":{"note":"\\u00e9","task_id":"T"},"seq":7,"ts":1.5}'
    assert leaf_hash(event) == hashlib.sha256(b"\x00" + encoded).digest()


@pytest.mark.parametrize("field", ["root", "tree_size"])
def test_a_root_and_a_proof_cannot_be_changed(field: str) -> None:
    """A holder can pass them on without a copy."""
    for record in (build_root(_events(2)), build_proof(_events(2), 1)):
        with pytest.raises(FrozenInstanceError):
            setattr(record, field, "changed")


def test_verify_rejects_wrong_length_path() -> None:
    proof = build_proof(_events(6), 4)
    assert proof is not None
    assert verify_inclusion(replace(proof, path=proof.path[:-1])) is False


def test_verify_rejects_non_hex_leaf() -> None:
    proof = build_proof(_events(6), 4)
    assert proof is not None
    assert verify_inclusion(replace(proof, leaf="not-hex")) is False


def test_verify_rejects_mismatched_root() -> None:
    proof = build_proof(_events(6), 4)
    assert proof is not None
    assert verify_inclusion(replace(proof, root="ab" * 32)) is False


def test_verify_root_is_case_and_whitespace_insensitive() -> None:
    root = build_root(_events(3)).root
    assert verify_root(root, f"  {root.upper()}  ") is True
    assert verify_root(root, "deadbeef") is False


# --- store-backed runners ----------------------------------------------------


def test_run_root_loads_store(tmp_path: Path) -> None:
    db = tmp_path / "hub.db"
    events = _events(7)
    _seed(db, events)
    assert run_root(db).root == build_root(events).root


def test_run_proof_loads_store(tmp_path: Path) -> None:
    db = tmp_path / "hub.db"
    events = _events(7)
    _seed(db, events)
    proof = run_proof(db, 3)
    assert proof is not None
    assert verify_inclusion(proof) is True


def test_run_root_missing_store_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="missing event store"):
        run_root(tmp_path / "absent.db")


def test_run_proof_missing_store_raises(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="missing event store"):
        run_proof(tmp_path / "absent.db", 1)


# --- JSON + rendering --------------------------------------------------------


def test_proof_json_roundtrip() -> None:
    proof = build_proof(_events(9), 6)
    assert proof is not None
    restored = proof_from_json(proof_to_json(proof))
    assert restored == proof
    assert verify_inclusion(restored) is True


def test_proof_from_json_rejects_missing_field() -> None:
    with pytest.raises(ValueError, match="malformed inclusion proof"):
        proof_from_json({"seq": 1, "index": 0, "tree_size": 1, "leaf": "ab", "root": "cd"})


def test_proof_from_json_rejects_non_list_path() -> None:
    proof = build_proof(_events(3), 2)
    assert proof is not None
    payload = proof_to_json(proof)
    payload["path"] = "not-a-list"
    with pytest.raises(ValueError, match="malformed inclusion proof"):
        proof_from_json(payload)


def test_proof_from_json_rejects_non_integer_index() -> None:
    proof = build_proof(_events(3), 2)
    assert proof is not None
    payload = proof_to_json(proof)
    payload["index"] = "middle"
    with pytest.raises(ValueError, match="malformed inclusion proof"):
        proof_from_json(payload)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("seq", True),
        ("index", False),
        ("tree_size", True),
        ("seq", 1.5),
        ("index", 0.5),
        ("tree_size", 2.5),
        ("leaf", 12),
        ("path", [12]),
        ("root", 12),
    ],
)
def test_proof_from_json_requires_exact_field_types(field: str, value: object) -> None:
    proof = build_proof(_events(2), 1)
    assert proof is not None
    payload = proof_to_json(proof)
    payload[field] = value
    with pytest.raises(ValueError, match="malformed inclusion proof"):
        proof_from_json(payload)


@pytest.mark.parametrize(
    "change",
    [
        lambda proof: replace(proof, seq=True),
        lambda proof: replace(proof, index=False),
        lambda proof: replace(proof, tree_size=cast("int", 2.5)),
        lambda proof: replace(proof, leaf="ab"),
        lambda proof: replace(proof, path=("ab",)),
        lambda proof: replace(proof, root="ab"),
        lambda proof: replace(proof, root="é" * 64),
        lambda proof: replace(proof, root=cast("str", 12)),
    ],
)
def test_verify_refuses_invalid_proof_fields(
    change: Callable[[InclusionProof], InclusionProof],
) -> None:
    proof = build_proof(_events(2), 1)
    assert proof is not None
    assert verify_inclusion(change(proof)) is False


def test_verify_requires_lowercase_sha256_text() -> None:
    proof = build_proof(_events(2), 1)
    assert proof is not None
    assert verify_inclusion(replace(proof, root=proof.root.upper())) is False


def test_root_json_shape() -> None:
    payload = root_to_json(build_root(_events(4)))
    assert payload["tree_size"] == 4
    assert payload["through_seq"] == 0


def test_render_root_empty_and_populated() -> None:
    assert "empty log" in render_root_markdown(build_root(()))
    whole = render_root_markdown(build_root(_events(4)))
    assert "whole log" in whole
    assert "Sequence range: 1..4" in whole
    windowed = render_root_markdown(build_root(_events(10), through_seq=6))
    assert "through seq 6" in windowed


def test_render_proof_with_and_without_path() -> None:
    multi_proof = build_proof(_events(5), 3)
    assert multi_proof is not None
    multi = render_proof_markdown(multi_proof)
    assert "Audit path" in multi
    assert multi.count("  - ") >= 1
    single_proof = build_proof(_events(1), 1)
    assert single_proof is not None
    single = render_proof_markdown(single_proof)
    assert "single-event log" in single


# --- RunningRoot streaming commitment ----------------------------------------


@pytest.mark.parametrize("count", list(range(66)))
def test_running_root_matches_the_recursive_tree_hash(count: int) -> None:
    """The peak accumulator commits to the exact recursive RFC 6962 root.

    Every size from the empty log through two levels past a power of two pins
    the binary-counter merge + right-to-left fold to the reference recursion,
    including the odd sizes where the split at the largest power of two below
    the size is what distinguishes RFC 6962 from a padded tree.
    """
    events = _events(count)
    running = RunningRoot()
    for event in events:
        running.add(event)
    assert running.root_hex() == build_root(events).root
    assert running.tree_size == count


def test_running_root_commit_snapshot_keeps_streaming() -> None:
    """``commit`` is a snapshot: the accumulator folds further events after it."""
    events = _events(5)
    running = RunningRoot()
    for event in events[:3]:
        running.add(event)
    mid = running.commit()
    assert mid.tree_size == 3
    assert mid.root == build_root(events[:3]).root
    for event in events[3:]:
        running.add(event)
    assert running.commit().root == build_root(events).root


def test_running_root_commit_records_range_and_ceiling() -> None:
    running = RunningRoot()
    for event in (_event(4), _event(7), _event(9)):
        running.add(event)
    committed = running.commit(through_seq=9)
    assert (committed.first_seq, committed.last_seq) == (4, 9)
    assert committed.through_seq == 9
    assert running.commit().through_seq == 0  # None records a whole-log commit


def test_running_root_rejects_an_out_of_order_event() -> None:
    """The commitment is over the log in log order; a regression is an error."""
    running = RunningRoot()
    running.add(_event(5))
    with pytest.raises(ValueError, match="ascending sequence order"):
        running.add(_event(5))  # equal is as wrong as smaller
    with pytest.raises(ValueError, match="got seq 3 after 5"):
        running.add(_event(3))


def test_empty_running_root_is_the_empty_log_root() -> None:
    running = RunningRoot()
    assert running.root_hex() == EMPTY_ROOT
    committed = running.commit()
    assert (committed.tree_size, committed.first_seq, committed.last_seq) == (0, 0, 0)


def test_run_root_streams_the_store_instead_of_materialising_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``run_root`` must consume the streaming cursor, never a loaded list."""
    db = tmp_path / "hub.db"
    _seed(db, _events(9))

    def refuse_read_all(self: EventStore) -> list[StoredEvent]:
        msg = "run_root materialised the log"
        raise AssertionError(msg)

    monkeypatch.setattr(EventStore, "read_all", refuse_read_all)
    root = run_root(db)
    assert root.tree_size == 9
    assert root.root == build_root(_events(9)).root


def test_run_root_streaming_honours_the_sequence_ceiling(tmp_path: Path) -> None:
    db = tmp_path / "hub.db"
    _seed(db, _events(12))
    limited = run_root(db, through_seq=7)
    assert limited.tree_size == 7
    assert limited.root == build_root(_events(12), through_seq=7).root
    assert limited.through_seq == 7


def test_recursive_tree_hash_of_no_leaves_is_the_empty_root() -> None:
    """The reference recursion agrees with RFC 6962 on the empty tree."""
    from synapse_channel.core.merkle import _merkle_tree_hash

    assert _merkle_tree_hash([]).hex() == EMPTY_ROOT
