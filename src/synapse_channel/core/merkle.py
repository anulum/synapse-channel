# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — Merkle-tree commitment over the durable event log
"""Commit the durable event log to a Merkle root and prove event inclusion.

The hub's state is a pure fold of an append-only log, so the log itself is the
authoritative record. This module commits that record to a single Merkle root: a
32-byte fingerprint of every event up to a sequence point. Two operators — or two
federated hubs — holding the same log derive the same root, so a mismatch proves
the logs differ, and an **inclusion proof** lets anyone confirm a single event is
in the committed log with ``O(log n)`` sibling hashes, without shipping the whole
log.

The tree follows :rfc:`6962` (Certificate Transparency): leaves are hashed with a
``0x00`` domain-separation prefix and interior nodes with ``0x01``, and an
odd-sized level splits at the largest power of two below its size. That domain
separation is what makes a leaf hash unforgeable as an interior node and closes
the duplicate-leaf ambiguity a naive "duplicate the last node" tree would open.

It complements :mod:`synapse_channel.core.reproduce` (a per-task full-slice
digest) with a log-wide, incrementally provable commitment, and it is read-only
and contacts no live hub. The commitment proves *what the log contains* — integrity
and inclusion — not the semantic correctness of the coordination it records.

Committing a root is bounded-memory: :func:`run_root` streams events off the
store cursor into a :class:`RunningRoot`, which holds only the ``O(log n)``
subtree peaks, so a multi-year log commits without loading into RAM. Building an
*inclusion proof* (:func:`run_proof`) still materialises the committed leaves —
an audit path needs subtree hashes across the whole tree.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from synapse_channel.core.persistence import StoredEvent
from synapse_channel.core.persistence_reader import EventLogReader

LEAF_PREFIX = b"\x00"
"""RFC 6962 domain-separation prefix for a leaf hash."""

NODE_PREFIX = b"\x01"
"""RFC 6962 domain-separation prefix for an interior-node hash."""

EMPTY_ROOT = hashlib.sha256(b"").hexdigest()
"""Root of an empty log: the SHA-256 of the empty string, per RFC 6962."""


@dataclass(frozen=True)
class MerkleRoot:
    """A Merkle commitment over the event log up to a sequence point.

    Attributes
    ----------
    root : str
        SHA-256 hex Merkle Tree Hash of the committed events.
    tree_size : int
        Number of events committed.
    first_seq : int
        Sequence of the first committed event, or ``0`` when empty.
    last_seq : int
        Sequence of the last committed event, or ``0`` when empty.
    through_seq : int
        Inclusive sequence ceiling the commitment was built through; ``0`` means
        the whole log was committed.
    """

    root: str
    tree_size: int
    first_seq: int
    last_seq: int
    through_seq: int


@dataclass(frozen=True)
class InclusionProof:
    """An RFC 6962 audit path proving one event is in the committed log.

    Attributes
    ----------
    seq : int
        Sequence of the proven event.
    index : int
        Zero-based leaf index of the event within the committed order.
    tree_size : int
        Size of the tree the proof is against.
    leaf : str
        SHA-256 hex leaf hash of the event.
    path : tuple[str, ...]
        Sibling hashes (hex) from the leaf up to the root.
    root : str
        SHA-256 hex Merkle root the path reconstructs to.
    """

    seq: int
    index: int
    tree_size: int
    leaf: str
    path: tuple[str, ...]
    root: str


class RunningRoot:
    """An incremental RFC 6962 Merkle root over an ascending event stream.

    Events are folded in one at a time in sequence order, and the state held is
    only the *peaks* — one perfect subtree hash per set bit of the current tree
    size, exactly as an incrementing binary counter — so committing a log of any
    length takes ``O(log n)`` memory instead of materialising every leaf. When two
    peaks reach the same size they merge into their RFC 6962 interior node; the
    final root folds the remaining peaks right to left, which reproduces the
    recursive Merkle Tree Hash split at the largest power of two below the size.

    The stream must be strictly ascending by sequence: the commitment is over the
    log *in log order*, so an out-of-order event would silently commit to a
    different tree and is rejected instead.
    """

    __slots__ = ("_first_seq", "_last_seq", "_peaks", "_size")

    def __init__(self) -> None:
        self._peaks: list[tuple[int, bytes]] = []
        self._size = 0
        self._first_seq = 0
        self._last_seq = 0

    @property
    def tree_size(self) -> int:
        """Number of events folded in so far."""
        return self._size

    def add(self, event: StoredEvent) -> None:
        """Fold one event into the running commitment.

        Parameters
        ----------
        event : StoredEvent
            The next event in ascending sequence order.

        Raises
        ------
        ValueError
            If ``event.seq`` is not strictly greater than the last folded
            sequence — the commitment is defined over the log in log order.
        """
        if self._size and event.seq <= self._last_seq:
            msg = (
                f"events must stream in ascending sequence order: "
                f"got seq {event.seq} after {self._last_seq}"
            )
            raise ValueError(msg)
        if not self._size:
            self._first_seq = event.seq
        self._last_seq = event.seq
        self._size += 1
        self._peaks.append((1, leaf_hash(event)))
        while len(self._peaks) >= 2 and self._peaks[-1][0] == self._peaks[-2][0]:
            size, right = self._peaks.pop()
            _, left = self._peaks.pop()
            self._peaks.append((size * 2, _node_hash(left, right)))

    def root_hex(self) -> str:
        """Return the current RFC 6962 root as hex, without disturbing the state."""
        if not self._peaks:
            return EMPTY_ROOT
        acc = self._peaks[-1][1]
        for _, peak in reversed(self._peaks[:-1]):
            acc = _node_hash(peak, acc)
        return acc.hex()

    def commit(self, *, through_seq: int | None = None) -> MerkleRoot:
        """Return the commitment over everything folded in so far.

        Parameters
        ----------
        through_seq : int | None, default=None
            The inclusive sequence ceiling the *caller* filtered the stream by,
            recorded on the commitment; ``None`` records a whole-log commit.

        Returns
        -------
        MerkleRoot
            The snapshot commitment; the accumulator itself keeps streaming.
        """
        return MerkleRoot(
            root=self.root_hex(),
            tree_size=self._size,
            first_seq=self._first_seq,
            last_seq=self._last_seq,
            through_seq=through_seq or 0,
        )


def build_root(events: Sequence[StoredEvent], *, through_seq: int | None = None) -> MerkleRoot:
    """Commit the event log to a Merkle root.

    Parameters
    ----------
    events : Sequence[StoredEvent]
        Loaded events, in any order.
    through_seq : int | None, default=None
        Inclusive sequence ceiling; events after it are excluded. ``None`` commits
        the whole log.

    Returns
    -------
    MerkleRoot
        The commitment over the selected events.
    """
    running = RunningRoot()
    for event in _selected_events(events, through_seq):
        running.add(event)
    return running.commit(through_seq=through_seq)


def build_proof(
    events: Sequence[StoredEvent],
    seq: int,
    *,
    through_seq: int | None = None,
) -> InclusionProof | None:
    """Build an inclusion proof for the event at ``seq``.

    Parameters
    ----------
    events : Sequence[StoredEvent]
        Loaded events, in any order.
    seq : int
        Sequence of the event to prove.
    through_seq : int | None, default=None
        Inclusive sequence ceiling for the tree the proof is against.

    Returns
    -------
    InclusionProof | None
        The audit path, or ``None`` when no committed event has that sequence.
    """
    selected = _selected_events(events, through_seq)
    index = next((i for i, event in enumerate(selected) if event.seq == seq), None)
    if index is None:
        return None
    leaves = [leaf_hash(event) for event in selected]
    path = _audit_path(index, leaves)
    return InclusionProof(
        seq=seq,
        index=index,
        tree_size=len(leaves),
        leaf=leaves[index].hex(),
        path=tuple(node.hex() for node in path),
        root=_merkle_tree_hash(leaves).hex(),
    )


def _decode_proof_hash(value: object) -> bytes | None:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        return None
    return bytes.fromhex(value)


def verify_inclusion(proof: InclusionProof) -> bool:
    """Return whether an inclusion proof reconstructs its own root.

    Require integer proof positions and canonical SHA-256 hashes before
    recomputing the root. Compare the reconstructed root in constant time.
    """
    if (
        type(proof.seq) is not int
        or type(proof.index) is not int
        or type(proof.tree_size) is not int
    ):
        return False
    if proof.index < 0 or proof.index >= proof.tree_size:
        return False
    if len(proof.path) != _audit_path_length(proof.index, proof.tree_size):
        return False
    leaf = _decode_proof_hash(proof.leaf)
    root = _decode_proof_hash(proof.root)
    if leaf is None or root is None:
        return False
    path: list[bytes] = []
    for node in proof.path:
        decoded = _decode_proof_hash(node)
        if decoded is None:
            return False
        path.append(decoded)
    computed = _root_from_path(proof.index, proof.tree_size, leaf, path)
    return hmac.compare_digest(computed, root)


def verify_root(root: str, expected: str) -> bool:
    """Return whether a computed root matches an expected root (constant-time)."""
    return hmac.compare_digest(root.strip().lower(), expected.strip().lower())


def leaf_hash(event: StoredEvent) -> bytes:
    """Return the RFC 6962 leaf hash of an event."""
    return hashlib.sha256(LEAF_PREFIX + _canonical_event_bytes(event)).digest()


def run_root(
    db_path: str | Path,
    *,
    through_seq: int | None = None,
    key_file: str | Path | None = None,
    view: Callable[[StoredEvent], StoredEvent] | None = None,
) -> MerkleRoot:
    """Build a Merkle root from an existing SQLite event store.

    Events stream off the store cursor into a :class:`RunningRoot`, so committing
    a multi-year log holds ``O(log n)`` state — one event and the peak hashes —
    never the materialised log. With ``view`` each event is projected before it is
    hashed, so a projected log, such as the public multi-hub view, is committed
    in the same bounded state.

    Parameters
    ----------
    db_path : str | Path
        Path to a hub event-store database.
    through_seq : int | None, default=None
        Inclusive sequence ceiling.
    key_file : str | Path | None, default=None
        Key of an encrypted store.
    view : Callable[[StoredEvent], StoredEvent] | None, default=None
        Projection applied to each event before it is hashed, for example
        ``synapse_channel.core.multihub_public_view.public_event_view``. The
        root then equals :func:`build_root` over the projected events. The view
        must return each event with its own ``seq``: the commitment and its
        ``through_seq`` are defined over the log's sequence numbers.

    Returns
    -------
    MerkleRoot
        The commitment built from persisted, optionally projected, events.

    Raises
    ------
    ValueError
        If the event store does not exist, or if ``view`` returns an event
        with a different ``seq`` from the one it was given.
    """
    path = Path(db_path)
    if not path.exists():
        msg = f"missing event store: {path}"
        raise ValueError(msg)
    store = EventLogReader(path, key_file=key_file)
    try:
        running = RunningRoot()
        for event in store.iter_events(through_seq=through_seq):
            projected = event if view is None else view(event)
            if projected.seq != event.seq:
                msg = f"a view must keep each event's seq: got {projected.seq} for {event.seq}"
                raise ValueError(msg)
            running.add(projected)
        return running.commit(through_seq=through_seq)
    finally:
        store.close()


def run_proof(
    db_path: str | Path,
    seq: int,
    *,
    through_seq: int | None = None,
    key_file: str | Path | None = None,
) -> InclusionProof | None:
    """Build an inclusion proof from an existing SQLite event store.

    Parameters
    ----------
    db_path : str | Path
        Event store the proof is built from.
    seq : int
        Sequence of the event to prove.
    through_seq : int | None, default=None
        Last sequence of the tree; ``None`` covers the whole log.
    key_file : str | Path | None, default=None
        Owner-only SQLCipher key for an encrypted event store.

    Returns
    -------
    InclusionProof | None
        The inclusion proof, or ``None`` when the log holds no such event.

    Raises
    ------
    ValueError
        If the event store does not exist.
    """
    return build_proof(_load_events(db_path, key_file=key_file), seq, through_seq=through_seq)


def root_to_json(root: MerkleRoot) -> dict[str, object]:
    """Return a stable JSON-compatible representation of a Merkle root."""
    return {
        "root": root.root,
        "tree_size": root.tree_size,
        "first_seq": root.first_seq,
        "last_seq": root.last_seq,
        "through_seq": root.through_seq,
    }


def proof_to_json(proof: InclusionProof) -> dict[str, object]:
    """Return a stable JSON-compatible representation of an inclusion proof."""
    return {
        "seq": proof.seq,
        "index": proof.index,
        "tree_size": proof.tree_size,
        "leaf": proof.leaf,
        "path": list(proof.path),
        "root": proof.root,
    }


def proof_from_json(data: dict[str, object]) -> InclusionProof:
    """Rebuild an inclusion proof from its JSON representation.

    Parameters
    ----------
    data : dict[str, object]
        Decoded proof document.

    Returns
    -------
    InclusionProof
        The rebuilt proof.

    Raises
    ------
    ValueError
        If a required field is missing or has the wrong type.
    """
    try:
        raw_path = data["path"]
        if not isinstance(raw_path, list):
            msg = "proof 'path' must be a list"
            raise TypeError(msg)
        seq = data["seq"]
        index = data["index"]
        tree_size = data["tree_size"]
        if type(seq) is not int or type(index) is not int or type(tree_size) is not int:
            msg = "proof 'seq', 'index', and 'tree_size' must be integers"
            raise TypeError(msg)
        leaf = data["leaf"]
        root = data["root"]
        if not isinstance(leaf, str) or not isinstance(root, str):
            msg = "proof 'leaf' and 'root' must be strings"
            raise TypeError(msg)
        path: list[str] = []
        for node in raw_path:
            if not isinstance(node, str):
                msg = "proof 'path' entries must be strings"
                raise TypeError(msg)
            path.append(node)
        return InclusionProof(
            seq=seq,
            index=index,
            tree_size=tree_size,
            leaf=leaf,
            path=tuple(path),
            root=root,
        )
    except (KeyError, TypeError) as exc:
        msg = f"malformed inclusion proof: {exc}"
        raise ValueError(msg) from exc


def render_root_markdown(root: MerkleRoot) -> str:
    """Render a Merkle root as compact Markdown."""
    if root.tree_size == 0:
        return f"# Merkle root\n\n- Root (sha256): {root.root}\n- Events: 0 (empty log)"
    through = "whole log" if root.through_seq == 0 else f"through seq {root.through_seq}"
    return "\n".join(
        [
            "# Merkle root",
            "",
            f"- Root (sha256): {root.root}",
            f"- Events: {root.tree_size} ({through})",
            f"- Sequence range: {root.first_seq}..{root.last_seq}",
        ]
    )


def render_proof_markdown(proof: InclusionProof) -> str:
    """Render an inclusion proof as compact Markdown."""
    lines = [
        f"# Inclusion proof: seq {proof.seq}",
        "",
        f"- Root (sha256): {proof.root}",
        f"- Leaf (sha256): {proof.leaf}",
        f"- Position: index {proof.index} of tree size {proof.tree_size}",
        f"- Audit path ({len(proof.path)} hashes):",
    ]
    if proof.path:
        lines.extend(f"  - {node}" for node in proof.path)
    else:
        lines.append("  - (none — single-event log)")
    return "\n".join(lines)


def _selected_events(
    events: Sequence[StoredEvent],
    through_seq: int | None,
) -> list[StoredEvent]:
    """Return events at or before ``through_seq``, ordered by sequence."""
    ordered = sorted(events, key=lambda event: event.seq)
    if through_seq is None:
        return ordered
    return [event for event in ordered if event.seq <= through_seq]


def _canonical_event_bytes(event: StoredEvent) -> bytes:
    """Return the stable canonical encoding of one event.

    Sequence, timestamp, kind, and payload are encoded as key-sorted, separator-
    tight JSON so the same event serialises to the same bytes on every machine.
    """
    canonical = {"seq": event.seq, "ts": event.ts, "kind": event.kind, "payload": event.payload}
    return json.dumps(canonical, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode(
        "utf-8"
    )


def _node_hash(left: bytes, right: bytes) -> bytes:
    """Return the RFC 6962 interior-node hash of two child hashes."""
    return hashlib.sha256(NODE_PREFIX + left + right).digest()


def _largest_power_of_two_below(size: int) -> int:
    """Return the largest power of two strictly less than ``size`` (``size >= 2``)."""
    return 1 << ((size - 1).bit_length() - 1)


def _merkle_tree_hash(leaves: Sequence[bytes]) -> bytes:
    """Return the RFC 6962 Merkle Tree Hash of a list of leaf hashes."""
    size = len(leaves)
    if size == 0:
        return hashlib.sha256(b"").digest()
    if size == 1:
        return leaves[0]
    split = _largest_power_of_two_below(size)
    return _node_hash(_merkle_tree_hash(leaves[:split]), _merkle_tree_hash(leaves[split:]))


merkle_tree_hash = _merkle_tree_hash
"""Public name of the RFC 6962 Merkle Tree Hash, shared with AEF tree heads."""


def _audit_path(index: int, leaves: Sequence[bytes]) -> list[bytes]:
    """Return the RFC 6962 audit path for ``index`` within ``leaves``."""
    size = len(leaves)
    if size <= 1:
        return []
    split = _largest_power_of_two_below(size)
    if index < split:
        return [*_audit_path(index, leaves[:split]), _merkle_tree_hash(leaves[split:])]
    return [*_audit_path(index - split, leaves[split:]), _merkle_tree_hash(leaves[:split])]


def _audit_path_length(index: int, size: int) -> int:
    """Return the expected audit-path length for ``index`` in a tree of ``size``."""
    if size <= 1:
        return 0
    split = _largest_power_of_two_below(size)
    if index < split:
        return _audit_path_length(index, split) + 1
    return _audit_path_length(index - split, size - split) + 1


def _root_from_path(index: int, size: int, leaf: bytes, path: Sequence[bytes]) -> bytes:
    """Reconstruct a Merkle root from a leaf and its audit path."""
    if size == 1:
        return leaf
    split = _largest_power_of_two_below(size)
    if index < split:
        return _node_hash(_root_from_path(index, split, leaf, path[:-1]), path[-1])
    return _node_hash(path[-1], _root_from_path(index - split, size - split, leaf, path[:-1]))


def _load_events(
    db_path: str | Path, *, key_file: str | Path | None = None
) -> tuple[StoredEvent, ...]:
    """Load all events from an event store, raising if it is missing."""
    path = Path(db_path)
    if not path.exists():
        msg = f"missing event store: {path}"
        raise ValueError(msg)
    store = EventLogReader(path, key_file=key_file)
    try:
        return tuple(store.read_all())
    finally:
        store.close()
