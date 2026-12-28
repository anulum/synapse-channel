# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL - end-to-end hub test helpers

from __future__ import annotations

import asyncio
import contextlib
import errno
import io
import json
import socket
import sqlite3
import ssl
import sys
import threading
import traceback
from collections.abc import AsyncIterator, Callable, Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.x509.oid import NameOID
from websockets.asyncio.connection import Connection

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.federation import FederationBundle, FederationPeer, ScopeGrant
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.multihub_serving import MultiHubServingGrant, MultiHubServingPolicy
from synapse_channel.core.tls import (
    MTLSPeerTrustBundle,
    MTLSTrustedPeer,
    certificate_sha256_pin_from_der,
)
from synapse_channel.core.token_set import TokenSetAuthenticator, status_digest

_MULTIHUB_DOMAIN = "test-follower-domain"
_MULTIHUB_NAMESPACE = "SYNAPSE-CHANNEL"
_MULTIHUB_KEY_ID = "test-follower-key"


def free_port() -> int:
    """Return a loopback port free on IPv4 and, where IPv6 exists, on ``::1`` too.

    A hub bound to ``localhost`` listens on both families. A port that is free on
    127.0.0.1 can still be taken on ::1 by another process, which then fails the
    hub's bind with "address already in use", so both are checked.
    """
    for _ in range(64):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as ipv4:
            ipv4.bind(("127.0.0.1", 0))
            port = int(ipv4.getsockname()[1])
            try:
                with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as ipv6:
                    ipv6.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                    ipv6.bind(("::1", port))
            except OSError as exc:
                if exc.errno == errno.EADDRINUSE:
                    continue
            return port
    raise RuntimeError("no loopback port is free on both IPv4 and IPv6")


async def _await_listening(port: int, timeout: float = HANG_GUARD_SECONDS) -> None:
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        try:
            reader, writer = await asyncio.open_connection("localhost", port)
        except OSError:
            await asyncio.sleep(0.02)
            continue
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
        return
    raise TimeoutError(f"hub did not start listening on {port}")


async def http_get(
    uri: str,
    path: str,
    *,
    authorization: str | None = None,
    timeout: float = HANG_GUARD_SECONDS,
    host: str = "localhost",
) -> tuple[int, dict[str, str], str]:
    port = int(uri.rsplit(":", 1)[1])
    reader, writer = await asyncio.open_connection("localhost", port)
    headers = [f"GET {path} HTTP/1.1", f"Host: {host}", "Connection: close"]
    if authorization is not None:
        headers.append(f"Authorization: {authorization}")
    writer.write(("\r\n".join(headers) + "\r\n\r\n").encode("utf-8"))
    await writer.drain()
    raw = await asyncio.wait_for(reader.read(), timeout=timeout)
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()
    head, _, body = raw.partition(b"\r\n\r\n")
    status = int(head.split(b"\r\n", 1)[0].split()[1])
    parsed_headers: dict[str, str] = {}
    for line in head.split(b"\r\n")[1:]:
        key, _, value = line.partition(b":")
        parsed_headers[key.decode("ascii")] = value.strip().decode("ascii")
    return status, parsed_headers, body.decode("utf-8")


@contextlib.asynccontextmanager
async def running_hub(
    hub: SynapseHub | None = None, *, ssl_context: ssl.SSLContext | None = None
) -> AsyncIterator[tuple[SynapseHub, str]]:
    """Start a real hub on its kernel-assigned socket and join it on exit.

    Parameters
    ----------
    hub : SynapseHub or None, optional
        Concrete hub to serve; otherwise construct an isolated test hub.
    ssl_context : ssl.SSLContext or None, optional
        Start a TLS listener when a server context is supplied.

    Yields
    ------
    tuple[SynapseHub, str]
        The serving hub and its actual loopback WebSocket address.

    Raises
    ------
    TimeoutError
        If the hub neither listens nor ends within the hang guard.
    """
    actual = hub if hub is not None else SynapseHub(hub_id="syn-test")
    task = asyncio.create_task(actual.serve("127.0.0.1", 0, ssl_context=ssl_context))
    scheme = "wss" if ssl_context is not None else "ws"
    try:
        serving = asyncio.create_task(actual.wait_until_serving(HANG_GUARD_SECONDS))
        await asyncio.wait({task, serving}, return_when=asyncio.FIRST_COMPLETED)
        if not serving.done():
            serving.cancel()
            await task  # a hub that ended before it listened says why
        host, port = await serving
        yield actual, f"{scheme}://{host}:{port}"
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


def authorised_multihub_serving_policy(*senders: str) -> MultiHubServingPolicy:
    """Build a serving policy that trusts the named test peer identities.

    The socket harness is plaintext, so the policy's certificate source injects
    a valid DER certificate. Production keeps reading the certificate from the
    live mutual-TLS connection.

    Parameters
    ----------
    senders : str
        Peer identities allowed to pull the test hub's event log.

    Returns
    -------
    MultiHubServingPolicy
        A complete federation and mutual-TLS policy for the named peers.
    """
    key = ed25519.Ed25519PrivateKey.generate()
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "synapse-test-peer")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .sign(key, algorithm=None)
    )
    der = certificate.public_bytes(serialization.Encoding.DER)
    pin = certificate_sha256_pin_from_der(der)
    federation = FederationBundle(
        [
            FederationPeer(
                domain_id=_MULTIHUB_DOMAIN,
                namespaces=frozenset({_MULTIHUB_NAMESPACE}),
                certificate_pins=frozenset({pin}),
                signing_key_ids=frozenset({_MULTIHUB_KEY_ID}),
                scope_grants=(ScopeGrant("read", _MULTIHUB_NAMESPACE),),
            )
        ]
    )
    mtls = MTLSPeerTrustBundle(
        peers={
            _MULTIHUB_DOMAIN: MTLSTrustedPeer(
                peer_id=_MULTIHUB_DOMAIN,
                certificate_pins=frozenset({pin}),
                signing_key_ids=frozenset({_MULTIHUB_KEY_ID}),
                projects=frozenset({_MULTIHUB_NAMESPACE}),
            )
        }
    )
    grants = {
        sender: MultiHubServingGrant(
            domain_id=_MULTIHUB_DOMAIN,
            namespace=_MULTIHUB_NAMESPACE,
            signing_key_id=_MULTIHUB_KEY_ID,
        )
        for sender in senders
    }
    return MultiHubServingPolicy(
        federation=federation,
        mtls=mtls,
        grants=grants,
        clock=lambda: 0.0,
        cert_source=lambda _websocket: der,
    )


class Recorder:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def __call__(self, data: dict[str, Any]) -> None:
        self.messages.append(data)

    async def wait_for(
        self, predicate: Callable[[dict[str, Any]], bool], timeout: float = HANG_GUARD_SECONDS
    ) -> dict[str, Any]:
        # A wait returns as soon as the message is there; the bound only decides how
        # long a missing message takes to fail. A test that proves a message stays
        # absent passes its own short timeout.
        loop = asyncio.get_event_loop()
        deadline = loop.time() + timeout
        with watch_stall("Recorder.wait_for"):
            while loop.time() < deadline:
                for message in list(self.messages):
                    if predicate(message):
                        return message
                await asyncio.sleep(0.01)
        raise TimeoutError("expected message did not arrive")


@dataclass
class AgentHandle:
    agent: SynapseAgent
    recorder: Recorder
    task: asyncio.Task[None]

    async def close(self) -> None:
        """Stop the agent and wait for the hub-side disconnect path to run.

        Closing the WebSocket first makes the hub handler leave its receive
        loop and run ``unregister`` on the same event loop before this returns.
        A short yield still follows so deferred hub cleanup is scheduled.
        """
        self.agent.running = False
        connection = self.agent.connection
        if connection is not None:
            with contextlib.suppress(Exception):
                await connection.close()
        self.task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self.task
        # Let the hub connection handler finish unregister/capability drop.
        await asyncio.sleep(0)


async def connect_agent(
    name: str,
    uri: str,
    *,
    wait_presence: bool = True,
    token: str | None = None,
    takeover: bool = False,
    wake_capability: str | None = None,
    identity_key: tuple[Path, str] | None = None,
) -> AgentHandle:
    recorder = Recorder()
    key_path, key_id = (str(identity_key[0]), identity_key[1]) if identity_key else (None, "")
    if wake_capability is None:
        agent = SynapseAgent(
            name,
            recorder,
            uri=uri,
            heartbeat_interval=60.0,
            verbose=False,
            token=token,
            takeover=takeover,
            identity_key_path=key_path,
            identity_key_id=key_id,
        )
    else:
        agent = SynapseAgent(
            name,
            recorder,
            uri=uri,
            heartbeat_interval=60.0,
            verbose=False,
            token=token,
            takeover=takeover,
            wake_capability=wake_capability,
            identity_key_path=key_path,
            identity_key_id=key_id,
        )
    task = asyncio.create_task(agent.connect())
    handle = AgentHandle(agent=agent, recorder=recorder, task=task)
    with watch_stall(f"connect_agent {name} welcome"):
        ready = await agent.wait_until_ready(HANG_GUARD_SECONDS)
    if not ready:
        await handle.close()
        raise TimeoutError(f"agent {name} did not receive hub welcome")
    if wait_presence:
        await recorder.wait_for(
            lambda m: m.get("type") == "presence_update" and m.get("agent") == name
        )
    return handle


WELCOME_STALL_REPORT_SECONDS = 2.0
"""After this long without an awaited hub frame, print where every thread and task is."""


def _report_stall(label: str, loop_thread: int, loop: asyncio.AbstractEventLoop) -> None:
    """Print every thread's stack now, and every task's stack once the loop runs.

    The hub and the client share the test's event loop. A frame that does not
    arrive in time means either that loop is blocked, which the thread stacks
    printed here show while it is still happening, or that the hub is waiting
    on something, which the task stacks show once the loop gets to them. Tasks
    that wait at the same place are printed once with their number: a hundred
    clients would otherwise hold the loop for seconds just to be printed.
    """
    frames = sys._current_frames()
    lines = [
        f"[{label}] stalled for {WELCOME_STALL_REPORT_SECONDS:g} s; "
        f"python {sys.version.split()[0]}; sqlite {sqlite3.sqlite_version}; "
        "thread stacks follow, the event loop first",
    ]
    for ident in sorted(frames, key=lambda thread: thread != loop_thread):
        role = "event loop" if ident == loop_thread else f"thread {ident}"
        lines.append(f"--- {role}\n" + "".join(traceback.format_stack(frames[ident])))
    print("\n".join(lines), file=sys.stderr, flush=True)

    def tasks() -> None:
        alike: dict[object, list[asyncio.Task[Any]]] = {}
        for task in asyncio.all_tasks(loop):
            place = [(frame.f_code, frame.f_lineno) for frame in task.get_stack(limit=1)]
            alike.setdefault(tuple(place), []).append(task)
        report = [f"[{label}] asyncio tasks when the loop ran again"]
        for same in alike.values():
            stack = io.StringIO()
            same[0].print_stack(file=stack)
            report.append(
                f"--- {len(same)} at this place, {same[0].get_name()}\n{stack.getvalue()}"
            )
        print("\n".join(report), file=sys.stderr, flush=True)

    loop.call_soon_threadsafe(tasks)


_stall_watch: ContextVar[threading.Timer | None] = ContextVar("stall_watch", default=None)


@contextlib.contextmanager
def watch_stall(label: str) -> Iterator[None]:
    """Report stalled threads and tasks once for concurrent waits in this scope.

    A dump already covers the entire event loop. Tasks started inside a watched
    batch inherit its timer, so they do not all dump one another's stacks.
    """
    current = _stall_watch.get()
    if current is not None and current.is_alive():
        yield
        return
    watchdog = threading.Timer(
        WELCOME_STALL_REPORT_SECONDS,
        _report_stall,
        args=(label, threading.get_ident(), asyncio.get_running_loop()),
    )
    watchdog.daemon = True
    watchdog.start()
    token = _stall_watch.set(watchdog)
    try:
        yield
    finally:
        _stall_watch.reset(token)
        watchdog.cancel()


async def close_agents(*handles: AgentHandle) -> None:
    for handle in reversed(handles):
        await handle.close()


async def read_json(websocket: Connection, timeout: float = HANG_GUARD_SECONDS) -> dict[str, Any]:
    raw = await asyncio.wait_for(websocket.recv(), timeout=timeout)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    return cast(dict[str, Any], json.loads(raw))


async def send_json(websocket: Connection, **payload: Any) -> None:
    await websocket.send(json.dumps(payload))


async def read_until_type(
    websocket: Connection,
    message_type: str,
    *,
    limit: int = 20,
    timeout: float = HANG_GUARD_SECONDS,
) -> dict[str, Any]:
    for _ in range(limit):
        message = await read_json(websocket, timeout=timeout)
        if message.get("type") == message_type:
            return message
    raise TimeoutError(f"message type {message_type!r} did not arrive")


async def collect_available(websocket: Connection, duration: float = 0.15) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    loop = asyncio.get_event_loop()
    deadline = loop.time() + duration
    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return messages
        try:
            messages.append(await read_json(websocket, timeout=remaining))
        except TimeoutError:
            return messages


async def until_token_set_checked(
    token_set: TokenSetAuthenticator, *, timeout: float = HANG_GUARD_SECONDS
) -> None:
    """Wait until a serving hub's check has seen the token-set file as it is on disk now.

    A hub applies a changed token set at its next check of the file, about one
    second later, not at the next connection; a test that changed the file waits
    here before it connects. The check has seen the file when the status it
    last recorded equals the file's status now.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while token_set.signature_digest != status_digest(token_set.path):
        if loop.time() >= deadline:
            raise TimeoutError(f"the hub did not check {token_set.path} in time")
        await asyncio.sleep(0.02)


async def until(holds: Callable[[], bool]) -> None:
    """Wait until ``holds`` answers ``True``."""
    async with asyncio.timeout(HANG_GUARD_SECONDS):
        while not holds():
            await asyncio.sleep(0.01)


class SlowWrite:
    """One state change of a hub whose journal write lasts until the test ends it.

    It joins the queue of the state changes at the next turn of the event loop.
    """

    def __init__(self, hub: SynapseHub) -> None:
        self.began = threading.Event()
        self.end = threading.Event()
        self.done = asyncio.create_task(
            hub.state_mutations.run(hub.state, lambda _state: None, persist=self._write)
        )

    def _write(self, _result: None) -> None:
        self.began.set()
        self.end.wait(HANG_GUARD_SECONDS)


@contextlib.asynccontextmanager
async def slow_disk(hub: SynapseHub) -> AsyncIterator[Callable[[], None]]:
    """Hold the hub's state changes in one journal write; yield what lets it end."""
    write = SlowWrite(hub)
    try:
        await until(write.began.is_set)
        yield write.end.set
    finally:
        write.end.set()
        await write.done
