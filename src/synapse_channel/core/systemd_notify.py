# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — service-manager notifications for the hub and waker
"""Send systemd notification datagrams gated on event-loop and journal health."""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import socket
import sqlite3
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from synapse_channel.core.journal import EventKind

if TYPE_CHECKING:
    from synapse_channel.core.persistence import EventStore

DEFAULT_MAX_LOOP_LAG_SECONDS = 0.5
"""Maximum event-loop tick lag (500 ms) allowed before withholding WATCHDOG=1."""

DEFAULT_JOURNAL_PROBE_TIMEOUT_SECONDS = 1.0
"""Maximum time (1 s) allowed for the off-thread read-only journal head probe."""

JOURNAL_PROBE_BUSY_TIMEOUT_MS = 500
"""SQLite busy_timeout used by the read-only journal head probe handle."""

_SAFE_RESULT_TOKEN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


@dataclass
class WatchdogTelemetry:
    """Live watchdog liveness telemetry exported to Prometheus metrics."""

    last_loop_lag_seconds: float = 0.0
    withheld_total: int = 0
    last_withheld_reason: str = ""


class _NotifySocket(Protocol):
    """Socket methods required by the systemd notification path."""

    def setblocking(self, flag: bool, /) -> None:
        """Select nonblocking datagram delivery."""

    def connect(self, address: str, /) -> None:
        """Connect to the systemd notification endpoint."""

    def sendall(self, data: bytes, /) -> None:
        """Send one complete notification datagram."""

    def close(self) -> None:
        """Close the notification socket."""


def systemd_notify(
    message: str,
    *,
    environ: Mapping[str, str] | None = None,
    socket_factory: Callable[..., _NotifySocket] = socket.socket,
) -> bool:
    """Send one readiness/watchdog datagram to the current systemd manager.

    Returns ``False`` outside a notify service or when its socket is gone.
    Abstract-namespace addresses use systemd's leading ``@`` notation and are
    translated to the kernel's leading NUL form.
    """
    env = os.environ if environ is None else environ
    address = env.get("NOTIFY_SOCKET", "")
    if not address:
        return False
    target = f"\0{address[1:]}" if address.startswith("@") else address
    try:
        client = socket_factory(socket.AF_UNIX, socket.SOCK_DGRAM)
    except OSError:
        return False
    try:
        client.setblocking(False)
        client.connect(target)
        client.sendall(message.encode("utf-8"))
    except OSError:
        return False
    finally:
        client.close()
    return True


def read_journal_head_readonly(
    db_path: str | Path,
    *,
    busy_timeout_ms: int = JOURNAL_PROBE_BUSY_TIMEOUT_MS,
) -> int:
    """Read the durable journal head sequence over a separate read-only handle."""
    target = Path(db_path)
    conn = sqlite3.connect(
        f"file:{target}?mode=ro",
        uri=True,
        timeout=max(busy_timeout_ms / 1000.0, 0.05),
    )
    try:
        conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        row = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM events").fetchone()
        return int(row[0]) if row is not None else 0
    finally:
        conn.close()


def make_journal_head_probe(store: EventStore | None) -> Callable[[], int] | None:
    """Build a bounded read-only head probe callable for ``store`` when present."""
    if store is None:
        return None
    if store.path == ":memory:" or store.encrypted:
        return store.max_seq
    path = Path(store.path)
    return lambda: read_journal_head_readonly(path)


def read_and_consume_exit_record(path: str | Path) -> tuple[str, str]:
    """Read and remove a systemd ``ExecStopPost`` exit-status record safely.

    Refuses symlinks and malformed values, returning ``("unknown", "unknown")``
    whenever the file is missing, unsafe, or unreadable.
    """
    target = Path(path)
    if target.is_symlink() or not target.exists():
        return "unknown", "unknown"
    try:
        raw = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "unknown", "unknown"
    with contextlib.suppress(OSError):
        target.unlink()
    fields: dict[str, str] = {}
    for line in raw.splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        cleaned = value.strip()
        if _SAFE_RESULT_TOKEN.match(cleaned):
            fields[key.strip()] = cleaned
    return fields.get("SERVICE_RESULT", "unknown"), fields.get("EXIT_STATUS", "unknown")


def record_hub_restart(
    store: EventStore,
    *,
    exit_record_path: str | Path | None = None,
) -> tuple[int, str, str]:
    """Journal ``hub_restarted`` with the previous systemd service result if recorded."""
    if exit_record_path is None:
        previous_result, exit_status = "unknown", "unknown"
    else:
        previous_result, exit_status = read_and_consume_exit_record(exit_record_path)
    seq = store.append(
        EventKind.HUB_RESTARTED,
        {"previous_result": previous_result, "exit_status": exit_status},
        durable=True,
    )
    return seq, previous_result, exit_status


def _watchdog_interval() -> float | None:
    if not os.environ.get("NOTIFY_SOCKET"):
        return None
    watchdog_pid = os.environ.get("WATCHDOG_PID")
    if watchdog_pid is not None and watchdog_pid != str(os.getpid()):
        return None
    try:
        microseconds = int(os.environ.get("WATCHDOG_USEC", ""))
    except ValueError:
        return None
    if not 0 < microseconds < 2**64:
        return None
    return microseconds / 2_000_000


async def _run_watchdog_check(
    *,
    lag: float,
    max_loop_lag: float,
    journal_head_probe: Callable[[], int] | None,
    probe_timeout: float,
    telemetry: WatchdogTelemetry | None,
) -> bool:
    """Evaluate loop lag and off-thread journal head probe before vouching."""
    if telemetry is not None:
        telemetry.last_loop_lag_seconds = lag
    if lag >= max_loop_lag:
        if telemetry is not None:
            telemetry.withheld_total += 1
            telemetry.last_withheld_reason = "loop_lag"
        return False
    if journal_head_probe is not None:
        try:
            await asyncio.wait_for(asyncio.to_thread(journal_head_probe), timeout=probe_timeout)
        except Exception:
            if telemetry is not None:
                telemetry.withheld_total += 1
                telemetry.last_withheld_reason = "journal_probe"
            return False
    return True


async def wait_as_notify_service(
    stop: asyncio.Event,
    *,
    journal_head_probe: Callable[[], int] | None = None,
    telemetry: WatchdogTelemetry | None = None,
    max_loop_lag: float = DEFAULT_MAX_LOOP_LAG_SECONDS,
    probe_timeout: float = DEFAULT_JOURNAL_PROBE_TIMEOUT_SECONDS,
    notifier: Callable[[str], bool] = systemd_notify,
    monotonic: Callable[[], float] = time.monotonic,
) -> None:
    """Announce readiness and feed the watchdog on this loop while healthy."""
    notifier("READY=1")
    interval = _watchdog_interval()
    if interval is None:
        await stop.wait()
        return
    while True:
        scheduled = monotonic() + interval
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            lag = max(0.0, monotonic() - scheduled)
            healthy = await _run_watchdog_check(
                lag=lag,
                max_loop_lag=max_loop_lag,
                journal_head_probe=journal_head_probe,
                probe_timeout=probe_timeout,
                telemetry=telemetry,
            )
            if healthy:
                notifier("WATCHDOG=1")
        else:
            return
