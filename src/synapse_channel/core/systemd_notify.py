# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — service-manager notifications for the hub and waker
"""Send systemd notification datagrams without delaying the serving loop."""

from __future__ import annotations

import asyncio
import os
import socket
from collections.abc import Callable, Mapping
from typing import Protocol


class _NotifySocket(Protocol):
    """Socket methods required by the systemd notification path."""

    def setblocking(self, flag: bool) -> None:
        """Select nonblocking datagram delivery."""

    def connect(self, address: str) -> None:
        """Connect to the systemd notification endpoint."""

    def sendall(self, data: bytes) -> None:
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


async def wait_as_notify_service(stop: asyncio.Event) -> None:
    """Announce readiness and feed the watchdog on this loop until stop."""
    systemd_notify("READY=1")
    interval = _watchdog_interval()
    if interval is None:
        await stop.wait()
        return
    while True:
        try:
            await asyncio.wait_for(stop.wait(), timeout=interval)
        except TimeoutError:
            systemd_notify("WATCHDOG=1")
        else:
            return
