# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — shared durable replay floor

from __future__ import annotations

import multiprocessing
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core.message_auth_durable import (
    DurableAdmitResult,
    DurableMessageAuthReplayStore,
)
from synapse_channel.core.payload_replay import PayloadReplayError, PayloadReplayGuard
from synapse_channel.core.replay_clock import ReplayClock

WINDOW = 30.0
PEER_NOW = 1_000.0


def _commit_peer_mark(path: str, now: float) -> None:
    """Commit one nonce at ``now`` from a fresh connection."""
    store = DurableMessageAuthReplayStore(path, max_entries=8, window_seconds=WINDOW)
    try:
        result = store.admit(
            key_id="peer",
            sender="peer",
            nonce=f"peer-{now}",
            sequence=1,
            timestamp=now,
            now=now,
        )
    finally:
        store.close()
    if result is not DurableAdmitResult.ACCEPTED:
        raise SystemExit(2)


def _peer_commits(path: Path, now: float = PEER_NOW) -> None:
    context = multiprocessing.get_context("spawn")
    process = context.Process(target=_commit_peer_mark, args=(str(path), now))
    process.start()
    process.join(HANG_GUARD_SECONDS)
    assert process.exitcode == 0


def _admit(
    store: DurableMessageAuthReplayStore,
    *,
    nonce: str,
    timestamp: float,
    now: float,
) -> DurableAdmitResult:
    return store.admit(
        key_id="local",
        sender="local",
        nonce=nonce,
        sequence=1,
        timestamp=timestamp,
        now=now,
    )


def test_an_open_store_refuses_below_a_peers_committed_floor(tmp_path: Path) -> None:
    """A process opened on an empty ledger follows a mark committed later."""
    path = tmp_path / "shared.sqlite"
    opened = DurableMessageAuthReplayStore(path, max_entries=8, window_seconds=WINDOW)
    try:
        _peer_commits(path)
        assert (
            _admit(opened, nonce="below", timestamp=969.0, now=990.0) is DurableAdmitResult.EXPIRED
        )
        assert (
            _admit(opened, nonce="above", timestamp=980.0, now=990.0) is DurableAdmitResult.ACCEPTED
        )
        assert opened._persisted_high_water() == PEER_NOW
    finally:
        opened.close()


def test_a_preseeded_store_follows_a_later_peer_mark(tmp_path: Path) -> None:
    """A store that already loaded a mark still rises to a later peer commit."""
    path = tmp_path / "seeded.sqlite"
    seed = DurableMessageAuthReplayStore(path, max_entries=8, window_seconds=WINDOW)
    assert _admit(seed, nonce="seed", timestamp=400.0, now=400.0) is DurableAdmitResult.ACCEPTED
    seed.close()
    opened = DurableMessageAuthReplayStore(path, max_entries=8, window_seconds=WINDOW)
    try:
        _peer_commits(path, 800.0)
        assert (
            _admit(opened, nonce="below", timestamp=769.0, now=790.0) is DurableAdmitResult.EXPIRED
        )
        assert opened._persisted_high_water() == 800.0
    finally:
        opened.close()


def test_a_non_finite_persisted_mark_refuses_the_admission(tmp_path: Path) -> None:
    """A corrupt stored mark fails closed and does not admit the frame."""
    path = tmp_path / "corrupt.sqlite"
    store = DurableMessageAuthReplayStore(path, max_entries=8, window_seconds=WINDOW)
    try:
        assert _admit(store, nonce="first", timestamp=50.0, now=50.0) is DurableAdmitResult.ACCEPTED
        with closing(sqlite3.connect(path)) as connection, connection:
            connection.execute(
                "UPDATE message_auth_high_water SET high_water = ?",
                (float("inf"),),
            )
        with pytest.raises(ValueError, match="finite"):
            _admit(store, nonce="second", timestamp=60.0, now=60.0)
    finally:
        store.close()


def test_a_lower_write_does_not_replace_the_persisted_mark(tmp_path: Path) -> None:
    """The upsert guard keeps a later mark when a lower one is written."""
    path = tmp_path / "guard.sqlite"
    store = DurableMessageAuthReplayStore(path, max_entries=8, window_seconds=WINDOW)
    try:
        assert (
            _admit(store, nonce="high", timestamp=500.0, now=500.0) is DurableAdmitResult.ACCEPTED
        )
        store._write_high_water(None)
        store._write_high_water(10.0)
        assert store._persisted_high_water() == 500.0
    finally:
        store.close()


def test_payload_replay_guard_uses_the_shared_floor(tmp_path: Path) -> None:
    """The envelope guard refuses below a floor committed by another process."""
    path = tmp_path / "payload.sqlite"
    guard = PayloadReplayGuard(path, window_seconds=WINDOW, max_entries=8)
    try:
        _peer_commits(path)
        with pytest.raises(PayloadReplayError, match="replay floor"):
            guard.admit(
                key_fingerprint="receiver",
                sender="sender",
                message_id="below",
                created_at_ms=965_000,
                now=990.0,
            )
    finally:
        guard.close()


def test_raise_high_water_ignores_absence_and_refuses_a_non_finite_mark() -> None:
    """The clock helper is a no-op for absence and fail-closed for a bad mark."""
    clock = ReplayClock(window_seconds=WINDOW, high_water=None)
    clock.raise_high_water(None)
    assert clock.high_water is None
    clock.raise_high_water(4.0)
    clock.raise_high_water(3.0)
    assert clock.high_water == 4.0
    with pytest.raises(ValueError, match="finite"):
        clock.raise_high_water(float("inf"))
