# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — hub service-manager readiness and watchdog tests
"""Observe the service-manager datagrams emitted by a real hub listener."""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
from websockets.asyncio.client import connect

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import running_hub
from synapse_channel.service_templates import render_hub_unit


@pytest.fixture
def notify_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[socket.socket]:
    """Bind an independent datagram receiver on a short Unix socket address."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NOTIFY_SOCKET", "notify.sock")
    monkeypatch.delenv("WATCHDOG_PID", raising=False)
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as receiver:
        receiver.bind("notify.sock")
        receiver.setblocking(False)
        yield receiver


async def _receive(receiver: socket.socket) -> bytes:
    return await asyncio.wait_for(
        asyncio.get_running_loop().sock_recv(receiver, 128), timeout=HANG_GUARD_SECONDS
    )


async def test_hub_notifies_only_while_its_serving_loop_runs(
    notify_endpoint: socket.socket, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WATCHDOG_USEC", "120000")
    monkeypatch.setenv("WATCHDOG_PID", str(os.getpid()))
    async with running_hub() as (_, uri):
        assert await _receive(notify_endpoint) == b"READY=1"
        async with connect(uri):
            assert await _receive(notify_endpoint) == b"WATCHDOG=1"
            assert await _receive(notify_endpoint) == b"WATCHDOG=1"
            # Hold the serving loop for several watchdog periods. Read the
            # kernel queue before yielding to any coroutine on that loop again.
            time.sleep(0.36)
            with pytest.raises(BlockingIOError):
                notify_endpoint.recv(128)
            assert await _receive(notify_endpoint) == b"WATCHDOG=1"
    with contextlib.suppress(BlockingIOError):
        while True:
            notify_endpoint.recv(128)
    await asyncio.sleep(0.18)
    with pytest.raises(BlockingIOError):
        notify_endpoint.recv(128)


async def test_hub_sends_nothing_without_notify_socket(
    notify_endpoint: socket.socket, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NOTIFY_SOCKET")
    monkeypatch.setenv("WATCHDOG_USEC", "20000")
    async with running_hub():
        await asyncio.sleep(0.1)
        with pytest.raises(BlockingIOError):
            notify_endpoint.recv(128)


@pytest.mark.parametrize(
    ("interval", "pid"),
    [
        (None, None),
        ("invalid", None),
        ("0", None),
        ("-1", None),
        ("18446744073709551616", None),
        ("20000", "0"),
    ],
)
async def test_hub_notifies_readiness_without_an_armed_watchdog(
    notify_endpoint: socket.socket,
    monkeypatch: pytest.MonkeyPatch,
    interval: str | None,
    pid: str | None,
) -> None:
    if interval is None:
        monkeypatch.delenv("WATCHDOG_USEC", raising=False)
    else:
        monkeypatch.setenv("WATCHDOG_USEC", interval)
    if pid is not None:
        monkeypatch.setenv("WATCHDOG_PID", pid)
    async with running_hub():
        assert await _receive(notify_endpoint) == b"READY=1"
        await asyncio.sleep(0.1)
        with pytest.raises(BlockingIOError):
            notify_endpoint.recv(128)


async def test_watchdog_returns_when_service_stop_is_set(
    notify_endpoint: socket.socket, monkeypatch: pytest.MonkeyPatch
) -> None:
    from synapse_channel.core.systemd_notify import wait_as_notify_service

    monkeypatch.setenv("WATCHDOG_USEC", "120000")
    stop = asyncio.Event()
    task = asyncio.create_task(wait_as_notify_service(stop))
    try:
        assert await _receive(notify_endpoint) == b"READY=1"
        stop.set()
        await asyncio.wait_for(task, timeout=HANG_GUARD_SECONDS)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def test_deploy_and_generated_units_enable_the_same_watchdog_and_limits() -> None:
    deploy = Path(__file__).resolve().parents[1] / "deploy/synapse-hub.service"
    required = {
        "Type=notify",
        "NotifyAccess=main",
        "WatchdogSec=30s",
        "StartLimitBurst=10",
        "StartLimitIntervalSec=600",
    }
    for unit in (deploy.read_text(encoding="utf-8"), render_hub_unit(synapse_bin="/bin/true")):
        lines = unit.splitlines()
        assert required <= set(lines)
        # A repeated directive could otherwise hide a lower effective cap. The cap is a
        # share of the host's memory: a size fits one host and kills a sound hub on another.
        assert [line for line in lines if line.startswith("Memory")] == ["MemoryMax=50%"]
        assert not [line for line in lines if line.startswith(("CPUQuota=", "AllowedCPUs="))]
