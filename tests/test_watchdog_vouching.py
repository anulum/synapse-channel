# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — health-gated watchdog vouching and restart reason tests
"""Tests for loop-lag and off-thread journal watchdog gating, metrics, and restart records."""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core.event_description import EventWords, describe_event
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.metrics import collect_hub_metrics, render_prometheus
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.systemd_notify import (
    WatchdogTelemetry,
    make_journal_head_probe,
    read_and_consume_exit_record,
    read_journal_head_readonly,
    record_hub_restart,
    systemd_notify,
    wait_as_notify_service,
)
from synapse_channel.service_templates import render_hub_unit


async def test_watchdog_runs_journal_probe_off_loop_thread_and_vouches_when_healthy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NOTIFY_SOCKET", "dummy.sock")
    monkeypatch.setenv("WATCHDOG_USEC", "60000")
    monkeypatch.delenv("WATCHDOG_PID", raising=False)

    db_path = tmp_path / "hub.db"
    store = EventStore(db_path)
    store.append(EventKind.CHAT, {"sender": "P/a", "target": "all", "payload": "ok"}, durable=True)
    raw_probe = make_journal_head_probe(store)
    assert raw_probe is not None

    loop_thread = threading.get_ident()
    probe_threads: list[int] = []
    sent: list[str] = []
    telemetry = WatchdogTelemetry()

    def tracked_probe() -> int:
        probe_threads.append(threading.get_ident())
        return raw_probe()

    stop = asyncio.Event()

    def notifier(msg: str) -> bool:
        sent.append(msg)
        if msg == "WATCHDOG=1":
            stop.set()
        return True

    await asyncio.wait_for(
        wait_as_notify_service(
            stop,
            journal_head_probe=tracked_probe,
            telemetry=telemetry,
            notifier=notifier,
        ),
        timeout=HANG_GUARD_SECONDS,
    )
    store.close()
    assert sent == ["READY=1", "WATCHDOG=1"]
    assert probe_threads and all(tid != loop_thread for tid in probe_threads)
    assert telemetry.withheld_total == 0


def _record_notifier(bucket: list[str]) -> Callable[[str], bool]:
    def _send(msg: str) -> bool:
        bucket.append(msg)
        return True

    return _send


async def test_watchdog_withholds_when_loop_lags_past_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NOTIFY_SOCKET", "dummy.sock")
    monkeypatch.setenv("WATCHDOG_USEC", "40000")
    monkeypatch.delenv("WATCHDOG_PID", raising=False)

    sent: list[str] = []
    telemetry = WatchdogTelemetry()
    stop = asyncio.Event()
    calls = 0

    def fake_monotonic() -> float:
        nonlocal calls
        calls += 1
        # Call 1 sets scheduled = 10.02; call 2 returns 10.80 (lag = 0.78s > 0.5s).
        if calls == 1:
            return 10.0
        stop.set()
        return 10.8

    await asyncio.wait_for(
        wait_as_notify_service(
            stop,
            telemetry=telemetry,
            max_loop_lag=0.5,
            notifier=_record_notifier(sent),
            monotonic=fake_monotonic,
        ),
        timeout=2.0,
    )
    assert sent == ["READY=1"]
    assert telemetry.withheld_total == 1
    assert telemetry.last_withheld_reason == "loop_lag"
    assert telemetry.last_loop_lag_seconds == pytest.approx(0.78, abs=0.01)


async def test_watchdog_withholds_when_journal_probe_raises_or_times_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("NOTIFY_SOCKET", "dummy.sock")
    monkeypatch.setenv("WATCHDOG_USEC", "40000")
    monkeypatch.delenv("WATCHDOG_PID", raising=False)

    # Probe raises -> withheld.
    sent_err: list[str] = []
    tel_err = WatchdogTelemetry()
    stop_err = asyncio.Event()

    def raising_probe() -> int:
        stop_err.set()
        raise RuntimeError("sqlite I/O error")

    await asyncio.wait_for(
        wait_as_notify_service(
            stop_err,
            journal_head_probe=raising_probe,
            telemetry=tel_err,
            notifier=_record_notifier(sent_err),
        ),
        timeout=2.0,
    )
    assert sent_err == ["READY=1"]
    assert tel_err.withheld_total == 1
    assert tel_err.last_withheld_reason == "journal_probe"

    # Probe exceeds timeout -> withheld.
    sent_to: list[str] = []
    tel_to = WatchdogTelemetry()
    stop_to = asyncio.Event()

    def slow_probe() -> int:
        time.sleep(0.25)
        return 1

    task = asyncio.create_task(
        wait_as_notify_service(
            stop_to,
            journal_head_probe=slow_probe,
            telemetry=tel_to,
            probe_timeout=0.03,
            notifier=_record_notifier(sent_to),
        )
    )
    await asyncio.sleep(0.15)
    stop_to.set()
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(task, timeout=2.0)
    assert sent_to == ["READY=1"]
    assert tel_to.withheld_total >= 1
    assert tel_to.last_withheld_reason == "journal_probe"


def test_journal_head_probes_exit_record_and_hub_restarted_journal(tmp_path: Path) -> None:
    assert make_journal_head_probe(None) is None
    mem = EventStore(":memory:")
    mem_probe = make_journal_head_probe(mem)
    assert mem_probe is not None and mem_probe() == 0
    mem.close()

    db = tmp_path / "restart.db"
    store = EventStore(db)
    assert read_journal_head_readonly(db) == 0

    # Absent file -> unknown.
    seq1, prev1, exit1 = record_hub_restart(store, exit_record_path=tmp_path / "missing.exit")
    assert seq1 == 1 and (prev1, exit1) == ("unknown", "unknown")
    _, prev_none, exit_none = record_hub_restart(store)
    assert (prev_none, exit_none) == ("unknown", "unknown")

    # Symlink refused -> unknown and target untouched.
    real_target = tmp_path / "target.txt"
    real_target.write_text("SERVICE_RESULT=watchdog\n", encoding="utf-8")
    link = tmp_path / "link.exit"
    link.symlink_to(real_target)
    assert read_and_consume_exit_record(link) == ("unknown", "unknown")
    assert real_target.exists()

    # Real exit record read, journalled, and consumed so a later start reads unknown.
    rec = tmp_path / "hub.last-exit"
    rec.write_text(
        "junkline\nSERVICE_RESULT=bad value!\nEXIT_STATUS=0\n",
        encoding="utf-8",
    )
    assert read_and_consume_exit_record(rec) == ("unknown", "0")
    assert not rec.exists()

    rec.write_text("junkline\nSERVICE_RESULT=watchdog\nEXIT_STATUS=signal\n", encoding="utf-8")
    _, prev2, exit2 = record_hub_restart(store, exit_record_path=rec)
    assert (prev2, exit2) == ("watchdog", "signal")
    assert not rec.exists()
    assert read_and_consume_exit_record(rec) == ("unknown", "unknown")
    assert describe_event(EventKind.HUB_RESTARTED, {"previous_result": "watchdog"}) == EventWords(
        "", "hub restarted (previous result: watchdog)"
    )
    store.close()


class _FailingSendSocket:
    def __init__(self) -> None:
        self.closed = False

    def setblocking(self, flag: bool) -> None:
        return None

    def connect(self, address: str) -> None:
        return None

    def sendall(self, data: bytes) -> None:
        raise OSError("send failed")

    def close(self) -> None:
        self.closed = True


async def test_watchdog_no_telemetry_and_no_interval_paths(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # No WATCHDOG_USEC -> emits READY=1 and exits immediately once stop is set.
    monkeypatch.setenv("NOTIFY_SOCKET", "dummy.sock")
    monkeypatch.delenv("WATCHDOG_USEC", raising=False)
    monkeypatch.delenv("WATCHDOG_PID", raising=False)
    sent: list[str] = []
    stop_now = asyncio.Event()
    stop_now.set()
    await wait_as_notify_service(stop_now, notifier=_record_notifier(sent))
    assert sent == ["READY=1"]

    # Lag & probe failure with telemetry=None both withhold cleanly.
    monkeypatch.setenv("WATCHDOG_USEC", "40000")
    stop_lag = asyncio.Event()
    calls = 0

    def lag_clock() -> float:
        nonlocal calls
        calls += 1
        if calls == 1:
            return 1.0
        stop_lag.set()
        return 2.0

    sent_lag: list[str] = []
    await wait_as_notify_service(
        stop_lag,
        telemetry=None,
        max_loop_lag=0.5,
        notifier=_record_notifier(sent_lag),
        monotonic=lag_clock,
    )
    assert sent_lag == ["READY=1"]

    stop_probe = asyncio.Event()

    def bad_probe() -> int:
        stop_probe.set()
        raise RuntimeError("boom")

    sent_probe: list[str] = []
    await wait_as_notify_service(
        stop_probe,
        telemetry=None,
        journal_head_probe=bad_probe,
        notifier=_record_notifier(sent_probe),
    )
    assert sent_probe == ["READY=1"]

    # SynapseHub.serve consumes sibling hub.last-exit on startup.
    db_path = tmp_path / "hub.db"
    store = EventStore(db_path)
    (tmp_path / "hub.last-exit").write_text(
        "SERVICE_RESULT=watchdog\nEXIT_STATUS=signal\n", encoding="utf-8"
    )
    hub = SynapseHub(journal=store)
    serve_task = asyncio.create_task(hub.serve(host="127.0.0.1", port=0))
    while hub.bound_address is None:
        await asyncio.sleep(0.01)
    serve_task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await asyncio.wait_for(serve_task, timeout=3.0)
    hub.close()
    events = list(store.iter_events())
    store.close()
    assert not (tmp_path / "hub.last-exit").exists()
    assert any(
        e.kind == EventKind.HUB_RESTARTED and e.payload["previous_result"] == "watchdog"
        for e in events
    )


def test_metrics_unit_execstoppost_and_deadman_alert_rule(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = SynapseHub()
    hub.watchdog_telemetry.last_loop_lag_seconds = 0.012
    hub.watchdog_telemetry.withheld_total = 3
    by_name = {m.name: m.value for m in collect_hub_metrics(hub)}
    assert by_name["synapse_event_loop_lag_seconds"] == pytest.approx(0.012)
    assert by_name["synapse_watchdog_withheld_total"] == 3
    rendered = render_prometheus(collect_hub_metrics(hub))
    assert "synapse_event_loop_lag_seconds 0.012" in rendered
    assert "synapse_watchdog_withheld_total 3" in rendered

    root = Path(__file__).resolve().parents[1]
    deploy_unit = (root / "deploy/synapse-hub.service").read_text(encoding="utf-8")
    rendered_unit = render_hub_unit(synapse_bin="/usr/local/bin/synapse")
    for unit_text in (deploy_unit, rendered_unit):
        assert "ExecStopPost=" in unit_text
        assert "umask 077" in unit_text
        assert "SERVICE_RESULT" in unit_text
        assert "EXIT_STATUS" in unit_text
        assert "hub.last-exit" in unit_text

    alert_text = (root / "deploy/alerts/synapse-watchdog-deadman.yml").read_text(encoding="utf-8")
    assert "SynapseAlertPipelineWatchdog" in alert_text
    assert "vector(1)" in alert_text

    # Unreadable exit-record directory & systemd_notify error paths for 100% branch cov.
    bad_dir = tmp_path / "dir.exit"
    bad_dir.mkdir()
    assert read_and_consume_exit_record(bad_dir) == ("unknown", "unknown")
    assert systemd_notify("READY=1", environ={}) is False

    def _boom(*_a: object, **_k: object) -> NoReturn:
        raise OSError("no socket")

    assert (
        systemd_notify("READY=1", environ={"NOTIFY_SOCKET": "@abstract"}, socket_factory=_boom)
        is False
    )
    failing_sock = _FailingSendSocket()
    assert (
        systemd_notify(
            "READY=1",
            environ={"NOTIFY_SOCKET": "@abstract"},
            socket_factory=lambda *_a, **_k: failing_sock,
        )
        is False
    )
    assert failing_sock.closed is True
