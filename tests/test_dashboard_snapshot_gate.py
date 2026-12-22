# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — dashboard snapshot identity serialization tests
"""Pin cross-thread exclusion and exception-safe release for snapshot fetches."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.dashboard_snapshot_gate import DashboardSnapshotGate


def test_snapshot_gate_serializes_overlapping_callers() -> None:
    """A second HTTP thread cannot enter while the shared identity is live."""
    first_entered = threading.Event()
    second_attempted = threading.Event()
    release_first = threading.Event()
    state_lock = threading.Lock()
    calls = 0
    active = 0
    peak_active = 0

    def fetcher() -> int:
        nonlocal active, calls, peak_active
        with state_lock:
            calls += 1
            call = calls
            active += 1
            peak_active = max(peak_active, active)
        if call == 1:
            first_entered.set()
            assert release_first.wait(timeout=HANG_GUARD_SECONDS)
        with state_lock:
            active -= 1
        return call

    gate = DashboardSnapshotGate(fetcher)

    def second_fetch() -> int:
        second_attempted.set()
        return gate.fetch()

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(gate.fetch)
        assert first_entered.wait(timeout=HANG_GUARD_SECONDS)
        second = pool.submit(second_fetch)
        assert second_attempted.wait(timeout=HANG_GUARD_SECONDS)
        with state_lock:
            assert calls == 1
        release_first.set()
        assert first.result(timeout=HANG_GUARD_SECONDS) == 1
        assert second.result(timeout=HANG_GUARD_SECONDS) == 2

    assert peak_active == 1


def test_snapshot_gate_releases_identity_after_fetch_failure() -> None:
    """An exception cannot strand the gate or suppress the next caller."""
    calls = 0

    def fetcher() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("snapshot failed")
        return "recovered"

    gate = DashboardSnapshotGate(fetcher)

    with pytest.raises(RuntimeError, match="snapshot failed"):
        gate.fetch()
    assert gate.fetch() == "recovered"


def test_bounded_observer_refuses_busy_identity_and_recovers() -> None:
    """The host reader shares the live identity without queuing unbounded work."""
    entered = threading.Event()
    release = threading.Event()

    def read() -> str:
        entered.set()
        assert release.wait(timeout=HANG_GUARD_SECONDS)
        return "normal"

    gate = DashboardSnapshotGate(read)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(gate.fetch)
        assert entered.wait(timeout=HANG_GUARD_SECONDS)
        try:
            with pytest.raises(TimeoutError):
                gate.fetch(wait_timeout=0.01, fetcher=lambda: "bounded")
        finally:
            release.set()
        assert pending.result(timeout=HANG_GUARD_SECONDS) == "normal"
    assert gate.fetch(wait_timeout=0.01, fetcher=lambda: "bounded") == "bounded"
