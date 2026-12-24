# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — persisted anti-rollback checkpoint for the durable log
"""Anti-rollback checkpoint for the durable log's Merkle root.

A hash-chained, durable record of the log's Merkle root at a sequence, kept
OUTSIDE the log it attests.

Without a persisted root the "tamper-evident" log attested nothing: truncate
the event store's tail, restart, and the recomputed root simply differs —
silently. The checkpoint chain closes that gap at the local layer:

* on hub startup the log is verified against the latest checkpoint BEFORE
  the hub serves — a log shorter than the checkpoint (tail truncation) or a
  recomputed prefix root that differs from the checkpoint (rewrite) is a
  hard :class:`AntiRollbackError`, not a quiet restart; and
* once verified, the hub appends a fresh checkpoint when the log advanced,
  each one hash-linked to its predecessor, so the checkpoint history is
  itself tamper-evident.

This is the LOCAL anti-rollback layer only. External witnessing (a witness
cosigning checkpoints after verifying consistency) is a separate,
owner-gated design and deliberately out of scope here.

An INTENTIONAL log rewrite — `synapse compact` dropping settled rows, or the
quarantined-row recovery — also trips the detector on the next startup: the
log provably changed, so the hub says so. The operator remedy for a known,
deliberate rewrite is to remove the checkpoint store (owner-only, beside the
log) and let the hub anchor a fresh chain over the re-baselined log. Only
someone with owner access to the host can do that, which is exactly the gap
keeping the store outside the log is meant to close.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from synapse_channel.core.errors import SynapseError
from synapse_channel.core.merkle import RunningRoot
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.persistence_reader import ReadableEventLog
from synapse_channel.core.private_database import private_database_uri
from synapse_channel.core.private_file import close_private_file

__all__ = [
    "DEFAULT_CHECKPOINT_INTERVAL",
    "AntiRollbackError",
    "CheckpointAnchorBlockedError",
    "LiveCheckpoint",
    "MerkleCheckpoint",
    "MerkleCheckpointStore",
    "checkpoint_path_for",
]

_LOGGER = logging.getLogger(__name__)

DEFAULT_CHECKPOINT_INTERVAL = 60.0
"""Seconds between live anchors of a serving hub: the declared unanchored window.

Writes newer than the latest anchor can be cut from the log without detection;
older ones cannot. A clean shutdown anchors immediately, so the window applies to
a crash or a kill. Measured 2026-09-29 on a copy of the project's own 102,291-event
production log: a full recompute takes 1.73 s (17 microseconds per event), which is
why a live anchor folds only the events written since the previous one.
"""


class AntiRollbackError(SynapseError):
    """The durable log failed verification against its persisted checkpoint."""

    code = "anti_rollback"


class CheckpointAnchorBlockedError(SynapseError, RuntimeError):
    """Offline checkpoint anchoring could not flush the event-store WAL."""

    code = "checkpoint_anchor_blocked"


@dataclass(frozen=True)
class MerkleCheckpoint:
    """One durable attestation of the log's state.

    Attributes
    ----------
    seq : int
        The log sequence this checkpoint attests through (inclusive).
    root : str
        Hex Merkle root over events ``0..seq``.
    created_at : float
        Wall-clock seconds when the checkpoint was written.
    prev_hash : str
        The previous checkpoint's ``checkpoint_hash`` (``""`` for genesis).
    checkpoint_hash : str
        Hex SHA-256 binding ``seq``, ``root``, ``created_at``, and
        ``prev_hash`` together — the chain link.
    """

    seq: int
    root: str
    created_at: float
    prev_hash: str
    checkpoint_hash: str


def checkpoint_path_for(store_path: str | Path) -> Path:
    """Return the default checkpoint database path beside the event store."""
    return Path(f"{store_path}.checkpoint.db")


def _checkpoint_hash(seq: int, root: str, created_at: float, prev_hash: str) -> str:
    """Bind one checkpoint's fields into its chain-link hash."""
    payload = f"{seq}:{root}:{created_at!r}:{prev_hash}".encode()
    return hashlib.sha256(payload).hexdigest()


def _fold_through(store: ReadableEventLog, through_seq: int) -> RunningRoot:
    """Stream the log into a running Merkle root without materialising it."""
    running = RunningRoot()
    for event in store.iter_events(through_seq=through_seq, apply_row_quarantine=False):
        running.add(event)
    return running


class MerkleCheckpointStore:
    """A tiny owner-only SQLite store of hash-chained log checkpoints.

    Parameters
    ----------
    path : Path
        Database file. It MUST live outside the event log it attests (a tail
        truncation must not be able to erase the checkpoint with the log).
    clock : Any, default=time.time
        Wall-clock source; injectable for deterministic tests.
    """

    def __init__(self, path: Path, *, clock: Any = time.time) -> None:
        self.path = Path(path)
        self.clock = clock
        self._conn = sqlite3.connect(private_database_uri(self.path), uri=True)
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS checkpoints ("
            "seq INTEGER PRIMARY KEY,"
            "root TEXT NOT NULL,"
            "created_at REAL NOT NULL,"
            "prev_hash TEXT NOT NULL,"
            "checkpoint_hash TEXT NOT NULL)"
        )
        self._conn.commit()
        self.path.chmod(0o600)
        close_private_file(self.path)  # On Windows the mode above protects nothing.

    def close(self) -> None:
        """Close the underlying connection."""
        self._conn.close()

    def latest(self) -> MerkleCheckpoint | None:
        """Return the newest checkpoint, or ``None`` on the first run."""
        row = self._conn.execute(
            "SELECT seq, root, created_at, prev_hash, checkpoint_hash "
            "FROM checkpoints ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        return MerkleCheckpoint(
            seq=int(row[0]),
            root=str(row[1]),
            created_at=float(row[2]),
            prev_hash=str(row[3]),
            checkpoint_hash=str(row[4]),
        )

    def append(self, seq: int, root: str) -> MerkleCheckpoint:
        """Append a checkpoint, refusing a non-advancing sequence.

        Returns the existing checkpoint when the log has not advanced past
        the latest one (idempotent re-verify on restart).
        """
        latest = self.latest()
        if latest is not None and latest.seq >= seq:
            return latest
        prev_hash = latest.checkpoint_hash if latest is not None else ""
        created = float(self.clock())
        digest = _checkpoint_hash(seq, root, created, prev_hash)
        self._conn.execute(
            "INSERT INTO checkpoints (seq, root, created_at, prev_hash, checkpoint_hash)"
            " VALUES (?, ?, ?, ?, ?)",
            (seq, root, created, prev_hash, digest),
        )
        self._conn.commit()
        return MerkleCheckpoint(
            seq=seq, root=root, created_at=created, prev_hash=prev_hash, checkpoint_hash=digest
        )

    def anchor(self, store: EventStore) -> MerkleCheckpoint:
        """Flush ``store`` to durable main-DB storage and append a checkpoint.

        Intended for offline or single-writer callers. Raises
        :class:`CheckpointAnchorBlockedError` (never :class:`AntiRollbackError`)
        if a concurrent reader prevents SQLite from checkpointing all WAL
        frames, and bounds the Merkle fold strictly to the synced tip.

        Idempotent: a restart whose log did not advance returns the existing
        latest checkpoint rather than chaining a duplicate link.
        """
        durable_tip = store.sync_durable_tip(wait=True)
        if durable_tip is None:
            raise CheckpointAnchorBlockedError(
                "cannot anchor checkpoint: event store WAL checkpoint was blocked "
                "by a concurrent reader"
            )
        return self.append(durable_tip, _fold_through(store, durable_tip).root_hex())

    def verify(self, store: ReadableEventLog) -> RunningRoot:
        """Verify the event store against the latest checkpoint, fail-closed.

        Parameters
        ----------
        store : ReadableEventLog
            Event log to check against the latest checkpoint.

        Returns
        -------
        RunningRoot
            The verified events, folded through the latest checkpoint; empty on a
            first run. :class:`LiveCheckpoint` goes on from there.

        Raises
        ------
        AntiRollbackError
            When the log is shorter than the checkpoint (tail truncation) or
            the recomputed prefix root differs (rewrite). A first run with no
            checkpoint is clean by construction.
        """
        latest = self.latest()
        if latest is None:
            return RunningRoot()
        max_seq = store.max_seq()
        if max_seq < latest.seq:
            raise AntiRollbackError(
                f"durable log is SHORTER than its checkpoint: max_seq {max_seq} "
                f"< checkpoint seq {latest.seq} — tail truncation detected"
            )
        verified = _fold_through(store, latest.seq)
        prefix_root = verified.root_hex()
        if prefix_root != latest.root:
            raise AntiRollbackError(
                f"durable log prefix does not match its checkpoint: "
                f"recomputed {prefix_root} != checkpoint {latest.root} "
                f"at seq {latest.seq} — log rewrite detected"
            )
        return verified


class LiveCheckpoint:
    """Anchor a serving hub's log incrementally, so each anchor costs only new events.

    The Merkle root of the log is kept as a
    :class:`~synapse_channel.core.merkle.RunningRoot`. It goes on from the events that
    :meth:`MerkleCheckpointStore.verify` has just folded, so a start reads them once;
    every later :meth:`anchor` folds only the events written since the previous one and
    appends a checkpoint when the log advanced. The root equals a full recompute over
    the same prefix, so the next start checks it. A prefix that is rewritten after the
    verification is never anchored: the root still attests the verified events, and
    the next start refuses the log.

    Parameters
    ----------
    store : MerkleCheckpointStore
        The checkpoint chain; this object takes ownership and closes it.
    log : EventStore
        The durable log being attested.
    verified : RunningRoot | None, default=None
        What :meth:`MerkleCheckpointStore.verify` returned for this log; this object
        takes ownership. ``None`` folds the log from its first event.
    """

    def __init__(
        self, store: MerkleCheckpointStore, log: EventStore, verified: RunningRoot | None = None
    ) -> None:
        self.store = store
        self._log = log
        self._running = RunningRoot() if verified is None else verified
        self._through = self._running.commit().last_seq
        self.anchor()

    def anchor(self, *, wait: bool = True) -> MerkleCheckpoint | None:
        """Flush committed WAL frames and fold strictly through the durable tip.

        Parameters
        ----------
        wait : bool, default=True
            When ``True`` (default), wait up to ``busy_timeout`` for brief
            readers via ``PRAGMA wal_checkpoint(FULL)``. When ``False``, run a
            non-blocking ``PASSIVE`` checkpoint and defer cleanly if a reader
            pins an older WAL snapshot.

        Returns
        -------
        MerkleCheckpoint | None
            The new checkpoint, or the latest one when nothing new is durable;
            ``None`` when there is none.
        """
        latest = self.store.latest()
        if (
            latest is not None
            and self._log.max_seq() <= self._through
            and latest.seq >= self._through
        ):
            return latest
        durable_tip = self._log.sync_durable_tip(wait=wait)
        if durable_tip is None:
            _LOGGER.warning(
                "checkpoint anchor deferred: event store WAL checkpoint was blocked "
                "by a concurrent reader; keeping durable checkpoint at seq %s",
                None if latest is None else latest.seq,
            )
            return latest
        for event in self._log.iter_events(
            after_seq=self._through,
            through_seq=durable_tip,
            apply_row_quarantine=False,
        ):
            self._running.add(event)
            self._through = event.seq
        return self.store.append(self._through, self._running.root_hex())

    def close(self) -> None:
        """Close the checkpoint store."""
        self.store.close()
