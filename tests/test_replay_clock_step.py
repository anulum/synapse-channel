# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — a wall-clock step never makes an evicted nonce admissible again
"""Replay floors under wall-clock steps, in memory, durably and for payloads.

Each scenario keeps monotonic time nearly still while the wall clock jumps, as a
clock step does, unless it says that real time passes.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

import pytest

from replay_time import SimulatedTime
from synapse_channel.core.message_auth import MessageReplayCache, VerificationResult
from synapse_channel.core.message_auth_durable import (
    DurableAdmitResult,
    DurableMessageAuthReplayStore,
)
from synapse_channel.core.payload_replay import PayloadReplayError, PayloadReplayGuard
from synapse_channel.core.replay_clock import ReplayClock, replay_clock_hold_down

_WINDOW = 10.0


def _memory() -> MessageReplayCache:
    return MessageReplayCache(window_seconds=_WINDOW, max_entries=64)


def _admit(cache: MessageReplayCache, nonce: str, at: float) -> VerificationResult | None:
    return cache.admit("k", "P/a", nonce, 1, timestamp=at, now=at)


def _store(path: Path) -> DurableMessageAuthReplayStore:
    return DurableMessageAuthReplayStore(path, max_entries=64, window_seconds=_WINDOW)


def _durable_admit(
    store: DurableMessageAuthReplayStore, nonce: str, at: float
) -> DurableAdmitResult:
    return store.admit(key_id="k", sender="P/a", nonce=nonce, sequence=1, timestamp=at, now=at)


def test_a_forward_step_does_not_free_a_nonce_in_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    """The probe: N at 1000, a frame at 1600, the step back to 1002; N stays refused."""
    clock = SimulatedTime(monkeypatch, 0.0)
    cache = _memory()
    assert _admit(cache, "N", 1000.0) is None
    clock.at(1.0)
    assert _admit(cache, "N", 1001.0) is VerificationResult.REPLAYED
    clock.at(1.5)
    assert _admit(cache, "glitch", 1600.0) is None
    clock.at(2.0)
    assert cache.admit("k", "P/a", "N", 1, timestamp=1000.0, now=1002.0) is not None


def test_a_forward_step_does_not_free_a_nonce_durably(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same probe against the durable ledger."""
    clock = SimulatedTime(monkeypatch, 0.0)
    with _store(tmp_path / "replay.db") as store:
        assert _durable_admit(store, "N", 1000.0) is DurableAdmitResult.ACCEPTED
        clock.at(1.5)
        assert _durable_admit(store, "glitch", 1600.0) is DurableAdmitResult.ACCEPTED
        clock.at(2.0)
        refused = store.admit(
            key_id="k", sender="P/a", nonce="N", sequence=1, timestamp=1000.0, now=1002.0
        )
        assert refused in (DurableAdmitResult.REPLAYED, DurableAdmitResult.EXPIRED)


def test_honest_frames_pass_after_a_reverted_glitch(monkeypatch: pytest.MonkeyPatch) -> None:
    """A forward glitch reverted within the hold-down leaves no refusal window behind."""
    clock = SimulatedTime(monkeypatch, 0.0)
    cache = _memory()
    assert _admit(cache, "a", 1000.0) is None
    clock.at(1.0)
    assert _admit(cache, "glitch", 1600.0) is None
    clock.at(3.0)
    assert _admit(cache, "honest", 1003.0) is None


def test_a_reopened_ledger_keeps_refusing_the_nonce(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closed after the glitch and reopened after the step back, N is still refused."""
    clock = SimulatedTime(monkeypatch, 0.0)
    path = tmp_path / "replay.db"
    with _store(path) as store:
        assert _durable_admit(store, "N", 1000.0) is DurableAdmitResult.ACCEPTED
        clock.at(1.0)
        assert _durable_admit(store, "glitch", 1600.0) is DurableAdmitResult.ACCEPTED
    clock.at(2.0)
    with _store(path) as store:
        refused = store.admit(
            key_id="k", sender="P/a", nonce="N", sequence=1, timestamp=1000.0, now=1002.0
        )
        assert refused in (DurableAdmitResult.REPLAYED, DurableAdmitResult.EXPIRED)


def test_a_reopened_ledger_keeps_its_persisted_floor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The persisted mark, not the newest row, decides the floor after a restart.

    X at 1000 is evicted by an admission at 1015 whose own frame dates from 1005.5.
    The newest row alone would give a floor of 995.5 and let X in again after a step
    back to 1005; the persisted mark keeps the floor at 1005.
    """
    clock = SimulatedTime(monkeypatch, 0.0)
    path = tmp_path / "replay.db"
    with _store(path) as store:
        assert _durable_admit(store, "X", 1000.0) is DurableAdmitResult.ACCEPTED
        clock.at(15.0)
        late = store.admit(
            key_id="k", sender="P/a", nonce="Y", sequence=1, timestamp=1005.5, now=1015.0
        )
        assert late is DurableAdmitResult.ACCEPTED
    clock.at(16.0)
    with _store(path) as store:
        replayed = store.admit(
            key_id="k", sender="P/a", nonce="X", sequence=1, timestamp=1000.0, now=1005.0
        )
        assert replayed is DurableAdmitResult.EXPIRED


def test_a_restart_during_a_glitch_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reopened while the wall clock is ahead, the floor rises; after the step back N is expired."""
    clock = SimulatedTime(monkeypatch, 0.0)
    path = tmp_path / "replay.db"
    with _store(path) as store:
        assert _durable_admit(store, "N", 1000.0) is DurableAdmitResult.ACCEPTED
    clock.at(1.0)
    with _store(path) as store:
        assert _durable_admit(store, "glitch", 1600.0) is DurableAdmitResult.ACCEPTED
        clock.at(2.0)
        refused = store.admit(
            key_id="k", sender="P/a", nonce="N", sequence=1, timestamp=1000.0, now=1002.0
        )
        assert refused is DurableAdmitResult.EXPIRED
        assert store.replay_floor == pytest.approx(1590.0)


def test_a_step_back_past_the_window_refuses_and_warns_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Frames stamped below the floor are expired, with one warning per episode."""
    clock = SimulatedTime(monkeypatch, 0.0)
    cache = _memory()
    assert _admit(cache, "a", 2000.0) is None
    clock.at(1.0)
    with caplog.at_level(logging.WARNING, logger="synapse_channel.core.message_auth"):
        assert _admit(cache, "b", 1000.0) is VerificationResult.EXPIRED
        assert _admit(cache, "c", 1001.0) is VerificationResult.EXPIRED
    warnings = [record for record in caplog.records if "replay floor" in record.getMessage()]
    assert len(warnings) == 1
    assert "hub clock stepped back" in warnings[0].getMessage()
    clock.at(1000.0)
    assert _admit(cache, "d", 2000.0) is None
    clock.at(1001.0)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="synapse_channel.core.message_auth"):
        assert _admit(cache, "e", 1000.0) is VerificationResult.EXPIRED
    assert len([r for r in caplog.records if "replay floor" in r.getMessage()]) == 1


def test_a_durable_floor_refusal_is_reported_through_the_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The ledger's persisted floor refuses below it even when the cache's own floor would not."""
    clock = SimulatedTime(monkeypatch, 0.0)
    path = tmp_path / "replay.db"
    with _store(path) as store:
        assert _durable_admit(store, "a", 2000.0) is DurableAdmitResult.ACCEPTED
    clock.at(1.0)
    with _store(path) as store:
        cache = MessageReplayCache(window_seconds=_WINDOW, max_entries=64, durable=store)
        with caplog.at_level(logging.WARNING, logger="synapse_channel.core.message_auth"):
            assert _admit(cache, "b", 1000.0) is VerificationResult.EXPIRED
        assert any("replay floor" in record.getMessage() for record in caplog.records)


def test_a_payload_below_the_floor_is_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The payload guard reports a floor refusal as stale, naming the clock step."""
    clock = SimulatedTime(monkeypatch, 0.0)
    with PayloadReplayGuard(
        tmp_path / "payloads.db", window_seconds=_WINDOW, future_skew_seconds=1.0, max_entries=8
    ) as guard:
        guard.admit(
            key_fingerprint="f", sender="P/a", message_id="m1", created_at_ms=2_000_000, now=2000.0
        )
        clock.at(1.0)
        with pytest.raises(PayloadReplayError, match="replay floor") as refused:
            guard.admit(
                key_fingerprint="f",
                sender="P/a",
                message_id="m2",
                created_at_ms=1_000_000,
                now=1000.0,
            )
    assert refused.value.reason == "stale"


def test_a_lasting_forward_difference_is_accepted_after_the_hold_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A wall clock ahead for longer than the hold-down is taken as a real correction."""
    clock = SimulatedTime(monkeypatch, 0.0)
    replay = ReplayClock(window_seconds=_WINDOW)
    assert replay.advance(1000.0) == pytest.approx(990.0)
    clock.at(1.0)
    assert replay.advance(1600.0) == pytest.approx(991.0)
    clock.at(1.0 + replay_clock_hold_down(_WINDOW))
    assert replay.advance(1600.0 + replay_clock_hold_down(_WINDOW)) == pytest.approx(
        1590.0 + replay_clock_hold_down(_WINDOW)
    )


def test_the_hold_down_is_a_minute_or_six_windows() -> None:
    """The hold-down is derived from the window, never shorter than a minute."""
    assert replay_clock_hold_down(10.0) == 60.0
    assert replay_clock_hold_down(30.0) == 180.0


def test_an_older_ledger_derives_and_keeps_its_floor(tmp_path: Path) -> None:
    """A store written before the mark existed takes its newest row and persists it at once."""
    path = tmp_path / "old.db"
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE message_auth_nonces (key_id TEXT NOT NULL, sender TEXT NOT NULL, "
        "nonce TEXT NOT NULL, sequence INTEGER NOT NULL CHECK(sequence >= 1), "
        "auth_timestamp REAL NOT NULL, PRIMARY KEY(key_id, sender, nonce))"
    )
    connection.execute(
        "INSERT INTO message_auth_nonces VALUES ('k', 'P/a', 'glitch-era', 1, 1600.0)"
    )
    connection.commit()
    connection.close()
    with _store(path) as store:
        assert store.replay_floor == pytest.approx(1590.0)
    reread = sqlite3.connect(path)
    try:
        row = reread.execute("SELECT high_water FROM message_auth_high_water").fetchone()
    finally:
        reread.close()
    assert row == (1600.0,)


def test_an_empty_ledger_has_no_floor_yet(tmp_path: Path) -> None:
    """Before any admission a new ledger has no floor to report."""
    with _store(tmp_path / "new.db") as store:
        assert store.replay_floor is None
