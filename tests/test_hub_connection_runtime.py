# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — shared ephemeral port lifecycle
"""Exercise loopback listeners and real kernel errors without replacing socket APIs."""

from __future__ import annotations

import asyncio
import errno
import socket
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.core import hub_connection


async def test_one_port_serves_distinct_resolved_addresses() -> None:
    """Aliases share one port and each nonblocking listener accepts when ready."""
    loop = asyncio.get_running_loop()
    addresses = [
        (int(family), address)
        for host in ("127.0.0.1", "::1", "127.0.0.1")
        for family, _, _, _, address in socket.getaddrinfo(
            host, 0, type=socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST
        )
    ]
    addresses.append((socket.AF_INET6, ("0:0:0:0:0:0:0:1", 0)))
    assert hub_connection.shared_port_sockets("127.0.0.1", 0) is None
    assert hub_connection.shared_port_sockets("localhost", 8765) is None
    assert hub_connection.bind_resolved_sockets(addresses[:1] * 2) is None
    opened = hub_connection.bind_resolved_sockets(addresses)
    assert opened is not None
    with ExitStack() as stack:
        for listener in opened:
            stack.enter_context(listener)
        assert len(opened) == 2
        ports = {listener.getsockname()[1] for listener in opened}
        assert len(ports) == 1 and 0 not in ports
        for listener in opened:
            assert not listener.getblocking()
            with socket.socket(listener.family, socket.SOCK_STREAM) as client:
                client.setblocking(False)
                # A completed connect does not guarantee an immediate accept on macOS.
                async with asyncio.timeout(HANG_GUARD_SECONDS), asyncio.TaskGroup() as tasks:
                    connected = tasks.create_task(loop.sock_connect(client, listener.getsockname()))
                    peer, _ = await loop.sock_accept(listener)
                    with peer:
                        await connected
                        await loop.sock_sendall(client, b"x")
                        assert await loop.sock_recv(peer, 1) == b"x"
                assert not listener.getblocking()


@pytest.mark.parametrize(
    "endpoint", [(0, ("127.0.0.1", 0)), (socket.AF_INET, ()), (socket.AF_INET, ("not-numeric", 0))]
)
def test_invalid_endpoints_never_resolve_another_name(
    endpoint: tuple[int, tuple[object, ...]],
) -> None:
    """Only numeric Internet addresses can reach the listener."""
    with pytest.raises(OSError):
        hub_connection.bind_resolved_sockets([endpoint])


@pytest.mark.parametrize("flow,scope", [(-1, 0), (1 << 20, 0), (0, -1), (0, 1 << 32)])
def test_overflow_is_rejected_before_any_bind(flow: int, scope: int) -> None:
    """IPv6 fields must fit their native representation without truncation."""
    with pytest.raises(OSError, match="out of range"):
        hub_connection.bind_resolved_sockets([(socket.AF_INET6, ("::1", 0, flow, scope))])


@pytest.mark.parametrize("field", [2, 3])
def test_invalid_ipv6_fields_are_rejected_before_binding(field: int) -> None:
    """A noninteger scope or flow field is a bad address, not a port collision."""
    address: list[object] = ["::1", 0, 0, 0]
    address[field] = "wrong"
    with pytest.raises(OSError, match="integer field"):
        hub_connection.bind_resolved_sockets(
            [(socket.AF_INET, ("127.0.0.1", 0)), (socket.AF_INET6, tuple(address))]
        )


def _descriptor_limits() -> tuple[int, int] | None:
    """Return this process's descriptor limits, or None where the system has none to lower."""
    if sys.platform == "win32":
        return None
    import resource

    return resource.getrlimit(resource.RLIMIT_NOFILE)


def _set_descriptor_limits(soft: int, hard: int) -> None:
    """Set the descriptor limits of a POSIX process."""
    if sys.platform != "win32":
        import resource

        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))


class BindCompetition:
    """Retain socket objects through failure so garbage collection cannot hide leaks."""

    # CPython only traces audit hooks that opt in explicitly.
    __cantrace__ = True

    def __init__(self, mode: str) -> None:
        """Keep this child process's initial descriptor limit for restoration."""
        self.mode = mode
        self.limits = _descriptor_limits()
        self.attempts: list[socket.socket] = []
        self.competitors: list[socket.socket] = []
        self.created: list[socket.socket] = []

    def __call__(self, event: str, args: tuple[Any, ...]) -> None:
        """Occupy the later address at bind time without replacing socket calls."""
        if event == "socket.__new__" and self.mode == "descriptor-limit":
            self.created.append(args[0])
        if event != "socket.bind":
            return
        sock, address = args
        if sock in self.competitors:
            return
        self.attempts.append(sock)
        if address[1] == 0:
            if self.competitors:
                self.competitors[-1].close()
            if self.mode == "descriptor-limit" and self.limits is not None:
                _set_descriptor_limits(0, self.limits[1])
            return
        if self.mode == "once" and self.competitors:
            return
        blocker = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
        self.competitors.append(blocker)
        blocker.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
        blocker.bind(address)
        blocker.listen()


def exercise_failure(mode: str) -> None:
    """Check descriptor ownership around a kernel refusal in this child only."""
    addresses = [(socket.AF_INET, ("127.0.0.1", 0)), (socket.AF_INET6, ("::1", 0, 0, 0))]
    contest = BindCompetition(mode)
    attempts = contest.attempts
    sys.addaudithook(contest)
    opened = None
    try:
        try:
            opened = hub_connection.bind_resolved_sockets(addresses)
        except hub_connection.SharedPortError as exc:
            assert mode == "persistent", repr(exc)
            assert len(attempts) == 2 * hub_connection.SHARED_PORT_ATTEMPTS
            assert "127.0.0.1" in str(exc) and "::1" in str(exc)
            assert str(contest.competitors[-1].getsockname()[1]) in str(exc)
        except OSError as exc:
            assert mode == "descriptor-limit" and exc.errno == errno.EMFILE, repr(exc)
            assert len(attempts) == 1
            assert len(contest.created) == 2
        else:
            assert mode == "once" and len(attempts) == 4
            assert opened == attempts[2:]
            assert len({sock.getsockname()[1] for sock in opened}) == 1
            assert all(sock.fileno() >= 0 for sock in opened)
        assert all(sock.fileno() == -1 for sock in attempts if not opened or sock not in opened)
    finally:
        if contest.limits is not None:
            _set_descriptor_limits(*contest.limits)
        for listener in contest.competitors + (opened or []):
            listener.close()


async def test_no_other_socket_can_listen_on_a_shared_endpoint() -> None:
    """A stranger asking to reuse the address still cannot take either endpoint."""
    opened = hub_connection.bind_resolved_sockets(
        [(socket.AF_INET, ("127.0.0.1", 0)), (socket.AF_INET6, ("::1", 0, 0, 0))]
    )
    assert opened is not None
    with ExitStack() as stack:
        for listener in opened:
            stack.callback(listener.close)
        for listener in opened:
            stranger = stack.enter_context(socket.socket(listener.family, socket.SOCK_STREAM))
            stranger.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with pytest.raises(OSError):
                stranger.bind(listener.getsockname())
                stranger.listen()


@pytest.mark.parametrize(
    "failure",
    [
        "once",
        "persistent",
        pytest.param(
            "descriptor-limit",
            marks=pytest.mark.skipif(
                sys.platform == "win32",
                reason="Windows has no per-process descriptor limit to lower",
            ),
        ),
    ],
)
def test_failed_attempt_closes_all_listeners(failure: str) -> None:
    """Isolate the audit hook and the file descriptor budget from the test runner."""
    program = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from test_hub_connection_runtime import exercise_failure; exercise_failure(sys.argv[2])"
    )
    result = subprocess.run(
        [sys.executable, "-c", program, str(Path(__file__).resolve().parent), failure],
        capture_output=True,
        text=True,
        check=False,
        timeout=HANG_GUARD_SECONDS,
    )
    assert result.returncode == 0, result.stderr
