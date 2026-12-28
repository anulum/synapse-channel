# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — one live holder per seat, held for the agent's whole lifetime
"""Hold a seat's name for its agent's lifetime, and start the agent only once it is held.

A seat must never run twice: two copies of one identity split its messages
and duplicate its claims. The hub already keeps one live connection per name,
so a seat is fenced by holding a dedicated name, ``<identity>-seat``, for as
long as its agent runs:

* **One connection, never a takeover.** The holder registers ``<identity>-seat``
  without asking the hub to evict anyone. When a live connection holds the name,
  the hub refuses it, and the seat does not start: exit
  :data:`SEAT_LIVE_EXIT_CODE`. No ownership-lease token is used, because a token
  file on the same host would let a second copy present it and be admitted.
* **The agent starts after the name is held.** The holder writes a private
  marker naming the fresh nonce it was given (``held``), then starts the agent
  as its own child, and writes the final ``ready`` once the agent has started
  (or ``failed`` when it could not). A caller that waits for a final word learns
  the outcome without guessing.
* **The holder's death ends the agent.** On Linux the agent is started through
  a short fence process (:mod:`synapse_channel.seat_fence`) that sets a
  parent-death signal, checks right after setting it that the holder is still
  its parent, and then becomes the agent by ``exec``. The holder starts it
  without ``preexec_fn``, so no fork handler of a library loaded in the holder
  runs in the child. A holder killed outright therefore never leaves an agent
  running without its fence. The agent runs in its own process group, which the
  holder signals when it ends; the agent's own children are covered on a normal
  exit, but may outlive a holder that was killed outright. They hold no seat
  identity. On other platforms the holder refuses by name, because it cannot
  give this guarantee there.
* **A hub restart does not end the seat.** When the connection drops, the
  holder registers again, still without a takeover, backing off up to
  :data:`RECONNECT_MAX_SECONDS`. A refusal right after the drop is usually this
  holder's own old socket, which the hub reaps within :data:`GHOST_WINDOW_SECONDS`.
  A hub on a slow disk can need far longer. Only refusals that go on for
  :data:`REFUSAL_WINDOW_SECONDS`, at least :data:`REFUSALS_TO_END` of them and with
  no failed attempt in between, mean another live holder: the seat ends,
  fail-closed. The time in which the hub gave no answer says nothing about the name
  and is never counted. Until then, and while a hub keeps failing, a second holder
  is not recognised and both agents run; that is chosen over ending a healthy agent
  because of its own old connection. A second holder that starts while the first one is
  connected is refused at once.

A restore that waits :data:`RESTORE_GRACE_SECONDS` after a hub start gives every
live holder the time to register again before it tries a name.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import secrets
import signal
import stat
import sys
import time
from abc import abstractmethod
from collections.abc import Awaitable, Callable, Mapping, Sequence, Set
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from synapse_channel import seat_fence
from synapse_channel.client.agent_dispatch import MessageCallback
from synapse_channel.client.connection_protocols import ObservableConnection
from synapse_channel.connect_failures import closed_after_ready, is_name_conflict_close
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.private_dir import ensure_private_dir
from synapse_channel.core.process_launch import INHERIT, Process, SubprocessError, spawn_async
from synapse_channel.core.wake_capability import WAKE_PASSIVE
from synapse_channel.reap import private_runtime_parent, safe_key
from synapse_channel.session_ledger import LauncherRecord, pid_starttime

if TYPE_CHECKING:
    from synapse_channel.seat_waiter import OutputRouter, SeatWaiter, WakeTarget

SEAT_NAME_SUFFIX = "-seat"
"""Suffix of the dedicated name a seat holder registers."""

SEAT_LIVE_EXIT_CODE = 75
"""Exit code when a live connection holds the seat (``EX_TEMPFAIL``): nothing started."""

HUB_UNAVAILABLE_EXIT_CODE = 69
"""Exit code when the hub could not be reached or refused the holder (``EX_UNAVAILABLE``)."""

UNSUPPORTED_PLATFORM_EXIT_CODE = 78
"""Exit code on a platform without a parent-death signal (``EX_CONFIG``): nothing started."""

AGENT_START_FAILED_EXIT_CODE = 70
"""Exit code when the agent could not be started with its fence (``EX_SOFTWARE``)."""

READY_TIMEOUT_SECONDS = 10.0
"""How long one registration waits for the hub's welcome and verdict."""

RECONNECT_BASE_SECONDS = 1.0
"""First wait before registering again after the connection dropped."""

RECONNECT_MAX_SECONDS = 15.0
"""Longest wait between two registrations of a holder whose connection dropped."""

GHOST_WINDOW_SECONDS = 30.0
"""How long a dropped socket may still hold its name: the hub's ping interval plus pong timeout."""

REFUSAL_WINDOW_SECONDS = 600.0
"""How long the hub must refuse the name, without a break, before the holder ends its agent.

Far longer than a hub or its disk stands still. A pause of 38 seconds and the minute after
it once made a hub refuse running holders four times each, because of their own connections.
"""

REFUSALS_TO_END = 10
"""How many refusals in a row, beside the window, it takes to believe in another live holder."""

RESTORE_GRACE_SECONDS = RECONNECT_MAX_SECONDS + GHOST_WINDOW_SECONDS
"""How long a restore waits after a hub start, so every live holder registers again first."""

STOP_GRACE_SECONDS = 10.0
"""How long the agent's process group gets after ``SIGTERM`` before ``SIGKILL``."""

FENCE_REPORT_SECONDS = 10.0
"""How long the holder waits for the agent's fence to report that the agent started."""

FENCE_EXIT_SECONDS = 2.0
"""How long a fence that did not start the agent may take to exit before its group is killed."""

_REPORT_LIMIT = 4096
"""The most bytes read from the fence's report; a reason is one short line."""

NONCE_PATTERN = re.compile(r"[A-Za-z0-9_-]{8,64}\Z")
"""A nonce names the marker file, so it is a short, filename-safe token."""


def seat_name(identity: str) -> str:
    """Return the dedicated name the holder of ``identity`` registers."""
    return f"{identity}{SEAT_NAME_SUFFIX}"


def default_marker_dir(environ: Mapping[str, str] | None = None) -> Path:
    """Return the private directory for readiness markers.

    Parameters
    ----------
    environ : Mapping[str, str] | None, default=None
        The environment; defaults to :data:`os.environ`.

    Returns
    -------
    Path
        ``$XDG_RUNTIME_DIR/synapse-seat-hold``, or the same leaf under the
        private fallback the shell hooks use.
    """
    env = os.environ if environ is None else environ
    root = env.get("XDG_RUNTIME_DIR", "").strip()
    parent = Path(root) if root else private_runtime_parent(env)
    return parent / "synapse-seat-hold"


def marker_path(directory: Path, identity: str, nonce: str) -> Path:
    """Return the marker file of one start: named by the identity and that start's nonce."""
    return directory / f"{safe_key(identity)}.{nonce}"


def own_token_path(directory: Path, identity: str, nonce: str) -> Path:
    """Return this start's private hub-token file, beside its marker."""
    return directory / f"{safe_key(identity)}.{nonce}.token"


def discard_own_token_file(
    directory: Path, identity: str, nonce: str, token_file: Path | None
) -> None:
    """Remove this holder's token file when the seat ends, and no other file.

    ``--token-file`` is removed only when it is this start's
    ``<marker dir>/<identity key>.<nonce>.token``. A caller's own file is left
    in place. A hub reconnect does not call this: the same holder is still
    running, and a later start of the recorded pane command still needs the file.
    """
    if token_file is None:
        return
    own = own_token_path(directory, identity, nonce)
    try:
        same = token_file.resolve() == own.resolve()
    except OSError:
        return
    if not same:
        return
    own.unlink(missing_ok=True)


def token_file_nonce(name: str) -> str | None:
    """Return the nonce of ``<safe key>.<nonce>.token``, or ``None`` when it is not one."""
    if not name.endswith(".token"):
        return None
    key, dot, nonce = name[: -len(".token")].rpartition(".")
    if not dot or not key or NONCE_PATTERN.fullmatch(nonce) is None:
        return None
    if re.fullmatch(r"[A-Za-z0-9_.-]+", key) is None:
        return None
    return nonce


def nonces_of_live_holders(
    commands: Mapping[int, Sequence[str]],
    *,
    uid: int,
    owner_of: Callable[[int], int | None],
) -> frozenset[str]:
    """Return nonces of this user's live ``seat-hold --nonce`` processes.

    Each argument vector is read only to find ``--nonce``. The vector itself
    is not returned or stored.
    """
    found: set[str] = set()
    for pid, argv in commands.items():
        if owner_of(pid) != uid or "seat-hold" not in argv:
            continue
        for index, arg in enumerate(argv):
            nonce = ""
            if arg == "--nonce" and index + 1 < len(argv):
                nonce = argv[index + 1]
            elif arg.startswith("--nonce="):
                nonce = arg.removeprefix("--nonce=")
            if NONCE_PATTERN.fullmatch(nonce):
                found.add(nonce)
    return frozenset(found)


def _own_regular(mode: int, file_uid: int, uid: int) -> bool:
    """Return whether ``mode`` and ``file_uid`` are this user's regular file."""
    return stat.S_ISREG(mode) and file_uid == uid


def _unlink_own_regular(path: Path, uid: int) -> None:
    """Remove ``path`` only when it is still this user's regular file."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
    finally:
        os.close(descriptor)
    if not _own_regular(info.st_mode, info.st_uid, uid):
        raise OSError(0, "not this user's regular token file")
    path.unlink()


def sweep_stale_token_files(
    directory: Path,
    live_nonces: Set[str],
    *,
    execute: bool,
    minimum_age: float,
    uid: int | None = None,
) -> int:
    """Count stale token files, and remove them only when ``execute`` is true.

    A file counts when its name is ``<safe key>.<nonce>.token``, ``lstat``
    shows a regular file owned by this user, that nonce has no live holder,
    and the file's mtime is at least ``minimum_age`` seconds ago. A younger
    file is left: a restore writes it before the holder process exists.
    The count is the only result: names and contents are not returned.
    A dry run (``execute`` false) does not remove anything.
    """
    owner = os.geteuid() if uid is None else uid
    clock = time.time()
    try:
        directory_info = directory.lstat()
    except OSError:
        return 0
    if not stat.S_ISDIR(directory_info.st_mode):
        return 0
    stale = 0
    for path in directory.iterdir():
        nonce = token_file_nonce(path.name)
        if nonce is None or nonce in live_nonces:
            continue
        try:
            info = path.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(info.st_mode) or info.st_uid != owner:
            continue
        if clock - info.st_mtime < minimum_age:
            continue
        if not execute:
            stale += 1
            continue
        try:
            _unlink_own_regular(path, owner)
        except OSError:
            continue
        stale += 1
    return stale


def write_marker(path: Path, line: str) -> None:
    """Write ``line`` to ``path`` atomically, readable by its owner only.

    The directory is owner-only (``0700``); an existing looser directory is
    tightened. The line is written to a new ``0600``
    file beside the target and moved into place, so a reader sees either no
    marker or the whole line.
    """
    ensure_private_dir(path.parent, parents=True, purpose="seat holder marker directory")
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def unsupported_platform(platform: str = sys.platform) -> str | None:
    """Return the refusal for a platform without a parent-death signal, else ``None``."""
    if platform.startswith("linux"):
        return None
    return (
        f"synapse seat-hold: refused on {platform}: the agent could outlive its holder "
        "here, because this platform has no parent-death signal for a child process"
    )


class ChildSetupError(SynapseError, RuntimeError):
    """The agent's child could not set up its fence; the agent is never executed."""

    code = "seat_child_setup"


class _Agent(ObservableConnection, Protocol):
    """The client surface a holder uses, including what the acceptance check reads."""

    callback: MessageCallback | None

    async def connect(self) -> None:
        """Run one connection until it closes."""

    @abstractmethod
    async def wait_until_ready(self, timeout: float = 5.0) -> bool:
        """Wait for the hub's welcome."""

    async def request_who(self, hub: str | None = None) -> None:
        """Ask the hub for its roster."""


AgentFactory = Callable[..., _Agent]
"""Builds the holder's client; injectable for tests."""


class SeatHolder:
    """One continuous registration of ``<identity>-seat``, never with a takeover."""

    def __init__(
        self, identity: str, *, uri: str, token: str | None, factory: AgentFactory
    ) -> None:
        self.name = seat_name(identity)
        self._uri = uri
        self._token = token
        self._factory = factory
        self._agent: _Agent | None = None
        self.task: asyncio.Task[None] | None = None

    async def acquire(self, timeout: float = READY_TIMEOUT_SECONDS) -> str:
        """Register the name once; return ``"held"``, ``"live"`` or ``"unavailable"``.

        ``"live"`` means a live connection holds the name; ``"unavailable"``
        means the hub could not be reached or refused the holder for another
        reason. Only ``"held"`` leaves a connection open.
        """
        agent = self._factory(
            self.name,
            None,
            uri=self._uri,
            verbose=False,
            token=self._token,
            takeover=False,
            wake_capability=WAKE_PASSIVE,
        )
        task = asyncio.create_task(agent.connect())
        try:
            refused = not await agent.wait_until_ready(timeout=timeout)
            if not refused:
                refused = await closed_after_ready(agent, timeout=timeout)
        except asyncio.CancelledError:
            await _close(agent, task)
            raise
        if refused:
            await _close(agent, task)
            live = is_name_conflict_close(agent.last_close_code, agent.last_close_reason)
            return "live" if live else "unavailable"
        self._agent, self.task = agent, task
        return "held"

    @property
    def lost(self) -> bool:
        """Return whether the held connection has ended."""
        return self.task is None or self.task.done()

    async def release(self) -> None:
        """Close the held connection, if any."""
        if self._agent is not None and self.task is not None:
            await _close(self._agent, self.task)
        self._agent, self.task = None, None


async def _close(agent: _Agent, task: asyncio.Task[None]) -> None:
    """End one connection attempt and wait for it."""
    agent.running = False
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


class _Child(Protocol):
    """The agent process the holder supervises."""

    @property
    @abstractmethod
    def pid(self) -> int:
        """The agent's process id, which also leads its process group."""

    @property
    def returncode(self) -> int | None:
        """The agent's return code once it has ended."""

    @abstractmethod
    async def wait(self) -> int:
        """Wait for the process to end and return its exit status."""


Spawner = Callable[[Sequence[str], int], Awaitable[_Child]]
"""Starts the agent as the holder's child; injectable for tests."""


@dataclass(frozen=True)
class _FencedChild:
    """The agent with the start ticks read while its fence was still running.

    The fence becomes the agent by ``exec``, which keeps the process id and its
    start time. Reading them before the agent can end keeps the ledger row of an
    agent that exits at once: on Python 3.11 the child watcher reaps a child as
    soon as it ends, after which its start can no longer be read.
    """

    process: Process
    starttime: int | None

    @property
    def pid(self) -> int:
        """The agent's process id."""
        return self.process.pid

    @property
    def returncode(self) -> int | None:
        """The agent's return code once it has ended."""
        return self.process.returncode

    async def wait(self) -> int:
        """Wait for the agent to end and return its exit status."""
        return await self.process.wait()


async def _read_report(descriptor: int, timeout: float) -> bytes:
    """Read the fence's report until the pipe closes, at most a few kilobytes.

    The descriptor is handed to the event loop's pipe transport, which owns and
    closes it, so no worker thread can still be reading it when it closes.

    Parameters
    ----------
    descriptor : int
        Read end of the fence's report pipe; it is closed when done.
    timeout : float
        Seconds to wait for the pipe to close.

    Returns
    -------
    bytes
        The report's bytes.

    Raises
    ------
    TimeoutError
        The pipe did not close within ``timeout``.
    """
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=_REPORT_LIMIT)
    pipe = os.fdopen(descriptor, "rb", buffering=0)
    try:
        transport, _ = await loop.connect_read_pipe(
            lambda: asyncio.StreamReaderProtocol(reader), pipe
        )
    except BaseException:
        pipe.close()
        raise
    try:
        async with asyncio.timeout(timeout):
            chunks: list[bytes] = []
            size = 0
            while size < _REPORT_LIMIT:
                chunk = await reader.read(_REPORT_LIMIT - size)
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            return b"".join(chunks)
    finally:
        transport.close()


async def _end_fence(child: _Child, grace: float) -> int:
    """Wait up to ``grace`` for a fence that did not start the agent; then kill its group.

    A holder cancelled during the grace kills and reaps the group before the
    cancellation propagates, as it does while waiting for the report.
    """
    try:
        return await asyncio.wait_for(child.wait(), timeout=grace)
    except TimeoutError:
        _signal_group(child.pid, signal.SIGKILL)
        return await child.wait()
    except BaseException:
        await _kill_and_reap(child)
        raise


async def _kill_and_reap(child: _Child) -> None:
    """Kill the fence's process group and reap the fence, even while being cancelled."""
    _signal_group(child.pid, signal.SIGKILL)
    with contextlib.suppress(asyncio.CancelledError):
        await child.wait()


async def spawn_agent(
    argv: Sequence[str],
    holder_pid: int,
    *,
    interpreter: str | None = None,
    fence_path: str | None = None,
    report_timeout: float = FENCE_REPORT_SECONDS,
    exit_grace: float = FENCE_EXIT_SECONDS,
) -> _Child:
    """Start ``argv`` as the holder's child, fenced by :mod:`synapse_channel.seat_fence`.

    The child runs the fence file in an isolated interpreter and becomes the
    agent by ``exec``. The child inherits the holder's terminal streams and
    starts a distinct process group. No ``preexec_fn`` is passed, so the
    holder's fork handlers do not run in the child.

    Parameters
    ----------
    argv : Sequence[str]
        The agent's executable and arguments.
    holder_pid : int
        Process id of the holder the child is fenced to.
    interpreter : str | None, default=None
        Python interpreter that runs the fence; ``None`` uses this one.
    fence_path : str | None, default=None
        Fence script; ``None`` uses :mod:`synapse_channel.seat_fence`.
    report_timeout : float, default=FENCE_REPORT_SECONDS
        Seconds to wait for the fence's report.
    exit_grace : float, default=FENCE_EXIT_SECONDS
        Seconds the fence may take to exit after a failed start.

    Returns
    -------
    _Child
        The fenced child.

    Raises
    ------
    ChildSetupError
        The fence refused, could not execute the agent, ended without a report,
        or did not report within ``report_timeout``. The agent is not running:
        a fence that does not exit within ``exit_grace`` after a failed report,
        or whose holder is cancelled while waiting, has its process group killed.
    """
    python = interpreter if interpreter is not None else sys.executable
    if not python:
        raise ChildSetupError("no interpreter path is known to run the agent's fence")
    read_end, write_end = os.pipe()
    try:
        child = await spawn_async(
            (
                python,
                "-I",
                "-S",
                fence_path or seat_fence.__file__,
                str(holder_pid),
                str(write_end),
                "--",
                *argv,
            ),
            stdin=INHERIT,
            stdout=INHERIT,
            stderr=INHERIT,
            pass_fds=(write_end,),
            process_group=0,
            native_executable_search=True,
        )
    except BaseException:
        os.close(read_end)
        raise
    finally:
        os.close(write_end)
    starttime = pid_starttime(child.pid)  # the fence is running and keeps this across exec
    try:
        report = await _read_report(read_end, report_timeout)
    except TimeoutError:
        _signal_group(child.pid, signal.SIGKILL)
        await child.wait()
        raise ChildSetupError("the agent's fence did not report in time") from None
    except BaseException:
        # A cancelled holder must not leave the fence, or the agent it may become, behind.
        await _kill_and_reap(child)
        raise
    if report == seat_fence.STARTED:
        return _FencedChild(child, starttime)
    status = await _end_fence(child, exit_grace)
    head, _, reason = report.partition(seat_fence.REFUSED)
    if reason and head in (b"", seat_fence.STARTED):
        raise ChildSetupError(reason.decode("utf-8", "replace"))
    raise ChildSetupError(f"the agent's fence ended without a report (status {status})")


def _signal_group(pid: int, signum: int) -> None:
    """Send ``signum`` to the process group led by ``pid``, if it still exists."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pid, signum)


async def stop_agent(child: _Child, *, grace: float = STOP_GRACE_SECONDS) -> None:
    """End the agent's process group: ``SIGTERM``, then ``SIGKILL`` after ``grace``."""
    _signal_group(child.pid, signal.SIGTERM)
    try:
        await asyncio.wait_for(child.wait(), timeout=grace)
    except TimeoutError:
        _signal_group(child.pid, signal.SIGKILL)
        await child.wait()


def _status(returncode: int) -> int:
    """Map a child's return code to a shell exit status (``128 + signal`` for a signal)."""
    return 128 - returncode if returncode < 0 else returncode


@dataclass(frozen=True, slots=True)
class HoldTiming:
    """The waits a holder uses; shortened in tests."""

    ready_timeout: float = READY_TIMEOUT_SECONDS
    reconnect_base: float = RECONNECT_BASE_SECONDS
    reconnect_max: float = RECONNECT_MAX_SECONDS
    ghost_window: float = REFUSAL_WINDOW_SECONDS
    stop_grace: float = STOP_GRACE_SECONDS
    ghost_refusals: int = REFUSALS_TO_END


DEFAULT_TIMING = HoldTiming()
"""The documented waits, used unless a caller passes its own."""


async def _first_of(*awaitables: Awaitable[object], timeout: float | None = None) -> None:
    """Return when the first of ``awaitables`` finishes, or after ``timeout``.

    Only the waits made here from plain coroutines are cancelled afterwards. A
    task or future passed in belongs to the caller (the agent's exit, the held
    connection) and keeps running.
    """
    owned = [item for item in awaitables if not isinstance(item, asyncio.Future)]
    waits = [asyncio.ensure_future(item) for item in awaitables]
    try:
        await asyncio.wait(waits, timeout=timeout, return_when=asyncio.FIRST_COMPLETED)
    finally:
        mine = [wait for item, wait in zip(awaitables, waits, strict=True) if item in owned]
        for wait in mine:
            if not wait.done():
                wait.cancel()
        await asyncio.gather(*mine, return_exceptions=True)


@dataclass
class _Refusals:
    """The unbroken series of refusals since the holder lost its connection."""

    timing: HoldTiming
    count: int = 0
    since: float = 0.0

    def prove_another_holder(self, verdict: str, now: float) -> bool:
        """Count one attempt; return whether the series can only mean another live holder.

        An attempt without an answer starts the series again: such a hub may have
        registered the attempt after all, and refuses the next one because of it. The
        number of refusals counts besides the time, because a host that stood still
        lets time pass between two of them.
        """
        if verdict != "live":
            self.count = 0
            return False
        self.count += 1
        if self.count == 1:
            self.since = now
        return (
            self.count >= self.timing.ghost_refusals
            and now - self.since >= self.timing.ghost_window
        )


async def supervise(
    holder: SeatHolder,
    child: _Child,
    *,
    stop: asyncio.Event,
    timing: HoldTiming = DEFAULT_TIMING,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    """Keep the seat held while the agent runs; return the seat's exit status.

    The agent's own exit ends the seat with the agent's status. ``stop`` (a
    signal to the holder) ends the agent's process group first. A dropped
    connection is registered again without a takeover; only refusals that
    go on as long as ``timing`` asks end the agent and return
    :data:`SEAT_LIVE_EXIT_CODE`.
    """
    agent_done = asyncio.ensure_future(child.wait())
    refusals = _Refusals(timing)
    delay = timing.reconnect_base
    try:
        while True:
            if agent_done.done():
                _signal_group(child.pid, signal.SIGTERM)
                return _status(agent_done.result())
            if stop.is_set():
                await stop_agent(child, grace=timing.stop_grace)
                return _status(child.returncode if child.returncode is not None else 0)
            held = holder.task
            if held is not None and not held.done():
                await _first_of(agent_done, stop.wait(), held)
                continue
            # A stop or the agent's exit must not wait for a registration in flight.
            acquiring = asyncio.ensure_future(holder.acquire(timeout=timing.ready_timeout))
            await _first_of(acquiring, agent_done, stop.wait())
            if not acquiring.done():
                acquiring.cancel()
                await asyncio.gather(acquiring, return_exceptions=True)
                continue
            verdict = acquiring.result()
            if verdict == "held":
                refusals, delay = _Refusals(timing), timing.reconnect_base
                continue
            if refusals.prove_another_holder(verdict, clock()):
                print(
                    f"synapse seat-hold: {holder.name} is held by another live connection; "
                    "ending this seat so the identity never runs twice"
                )
                await stop_agent(child, grace=timing.stop_grace)
                return SEAT_LIVE_EXIT_CODE
            await _first_of(agent_done, stop.wait(), timeout=delay)
            delay = min(delay * 2, timing.reconnect_max)
    finally:
        agent_done.cancel()  # a no-op once the agent's exit was collected
        await asyncio.gather(agent_done, return_exceptions=True)


def reclaim_terminal(ops: seat_fence.FenceOps | None = None) -> None:
    """Give the terminal's foreground back to the holder after the agent ended."""
    seat_fence.take_terminal(ops or seat_fence.real_ops())


def _install_router() -> tuple[OutputRouter, OutputRouter]:
    """Install the waiter's output routers once, at the holder's start: stdout and stderr."""
    from synapse_channel.seat_waiter import install_router

    return install_router("stdout"), install_router("stderr")


def _open_waiter(
    wake: WakeTarget,
    router: tuple[OutputRouter, OutputRouter],
    identity: str,
    argv: Sequence[str],
    uri: str,
    token: str | None,
    directory: Path,
    record: LauncherRecord,
) -> SeatWaiter:
    """Silence the holder's output and start the pane waiter, once the agent runs."""
    from synapse_channel.seat_waiter import open_seat_waiter

    return open_seat_waiter(
        wake,
        identity=identity,
        agent_argv=argv,
        uri=uri,
        token=token,
        log_path=directory / f"{safe_key(identity)}-holder.log",
        router=router[0],
        errors=router[1],
        ledger=record,
    )


@dataclass
class _WaiterSlot:
    """The seat's pane waiter, if it has one: prepared at the start, opened once the agent runs."""

    wake: WakeTarget | None
    router: tuple[OutputRouter, OutputRouter] | None = None
    seat: SeatWaiter | None = None

    @classmethod
    def prepare(cls, wake: WakeTarget | None) -> _WaiterSlot:
        """Install the output router at the holder's start when the seat has a waiter."""
        return cls(wake, _install_router() if wake is not None else None)

    def open(
        self,
        identity: str,
        argv: Sequence[str],
        uri: str,
        token: str | None,
        directory: Path,
        record: LauncherRecord,
    ) -> None:
        """Silence the holder and start the waiter; call it once the agent runs."""
        if self.wake is not None and self.router is not None:
            self.seat = _open_waiter(
                self.wake, self.router, identity, argv, uri, token, directory, record
            )

    def tmux(self) -> dict[str, str] | None:
        """Return the tmux place the ledger records for a seat that wakes its pane."""
        if self.wake is None:
            return None
        return {"session": self.wake.session, "pane": os.environ.get("TMUX_PANE", "")}

    async def close(self) -> None:
        """Stop the waiter and give the terminal back, before the seat is released."""
        if self.seat is not None:
            await asyncio.to_thread(self.seat.close)


async def _serve_held_seat(
    holder: SeatHolder,
    identity: str,
    nonce: str,
    argv: Sequence[str],
    uri: str,
    token: str | None,
    directory: Path,
    marker: Path,
    slot: _WaiterSlot,
    spawner: Spawner,
    timing: HoldTiming,
    token_file: Path | None,
) -> int:
    """Run the agent while the seat is held, then remove this holder's token file.

    A hub reconnect stays inside :func:`supervise` and does not remove the file.
    The file is removed when this function returns, which is the seat's final end.
    """
    write_marker(marker, f"held {holder.name} {nonce}")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    handled = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
    for signum in handled:
        loop.add_signal_handler(signum, stop.set)
    try:
        try:
            child = await spawner(argv, os.getpid())
        except (OSError, SubprocessError, ChildSetupError) as exc:
            print(f"synapse seat-hold: the agent could not be started with its fence: {exc}")
            write_marker(marker, f"failed {holder.name} {nonce}")
            return AGENT_START_FAILED_EXIT_CODE
        write_marker(marker, f"ready {holder.name} {nonce}")
        record = LauncherRecord("seat-hold")
        slot.open(identity, argv, uri, token, directory, record)
        record.started(
            child.pid,
            identity=identity,
            argv=argv,
            cwd=Path.cwd(),
            holder=holder.name,
            tmux=slot.tmux(),
            starttime=child.starttime if isinstance(child, _FencedChild) else None,
        )
        try:
            return await supervise(holder, child, stop=stop, timing=timing)
        finally:
            await slot.close()
            record.ended(child.returncode)
    finally:
        for signum in handled:
            loop.remove_signal_handler(signum)
        await holder.release()
        reclaim_terminal()
        discard_own_token_file(directory, identity, nonce, token_file)


async def hold_seat(
    identity: str,
    nonce: str | None,
    argv: Sequence[str],
    *,
    uri: str,
    token: str | None = None,
    token_file: Path | None = None,
    marker_dir: Path | None = None,
    factory: AgentFactory | None = None,
    spawner: Spawner = spawn_agent,
    platform: str = sys.platform,
    timing: HoldTiming = DEFAULT_TIMING,
    wake: WakeTarget | None = None,
) -> int:
    """Hold ``<identity>-seat``, run ``argv`` as the agent while it is held, and return its status.

    Parameters
    ----------
    identity : str
        The seat's Synapse identity.
    nonce : str | None
        This start's fresh token; the marker file is named by it. ``None``
        makes a fresh one, so a start from a recorded command never reuses one.
    argv : Sequence[str]
        The agent's command.
    uri : str
        Hub endpoint.
    token : str | None, default=None
        Shared-secret token of a secured hub; ``None`` for an open hub.
    token_file : Path | None, default=None
        The file ``--token-file`` named. When it is this start's own
        ``<marker-dir>/<identity key>.<nonce>.token``, the holder removes it
        as the seat ends. Any other path is left alone. A reconnect does not
        remove it.
    marker_dir : Path | None, default=None
        Where the marker is written; :func:`default_marker_dir` by default.
    factory : AgentFactory | None, default=None
        Builds the holder's client; :class:`synapse_channel.client.agent.SynapseAgent` by default.
    spawner : Spawner, default=spawn_agent
        Starts the agent; :func:`spawn_agent` by default.
    platform : str, default=sys.platform
        The platform name checked for a parent-death signal.
    timing : HoldTiming, default=DEFAULT_TIMING
        The waits; the defaults are the documented constants.
    wake : WakeTarget | None, default=None
        The tmux session whose pane this holder also wakes on directed
        messages, with the waiter in its own process
        (:mod:`synapse_channel.seat_waiter`). While the agent runs, the
        holder's own output then goes to ``<identity>-holder.log`` beside the
        marker, a name no marker ever has.

    Returns
    -------
    int
        The agent's exit status; :data:`SEAT_LIVE_EXIT_CODE` when the seat is
        live elsewhere; :data:`HUB_UNAVAILABLE_EXIT_CODE` when the hub could not
        be reached; :data:`UNSUPPORTED_PLATFORM_EXIT_CODE` off Linux;
        :data:`AGENT_START_FAILED_EXIT_CODE` when the agent could not be started
        with its fence. The marker says ``held`` while the agent is being
        started, then one final word: ``ready``, ``refused``, ``unavailable``,
        ``unsupported`` or ``failed``.

    Raises
    ------
    ValueError
        If the nonce is not 8 to 64 letters, digits, ``_`` or ``-``.
    """
    nonce = nonce or secrets.token_hex(8)
    if not NONCE_PATTERN.match(nonce):
        raise ValueError("nonce must be 8 to 64 letters, digits, '_' or '-'")
    if factory is None:
        from synapse_channel.client.agent import SynapseAgent

        factory = SynapseAgent
    holder = SeatHolder(identity, uri=uri, token=token, factory=factory)
    directory = marker_dir or default_marker_dir()
    marker = marker_path(directory, identity, nonce)
    slot = _WaiterSlot.prepare(wake)
    refusal = unsupported_platform(platform)
    if refusal is not None:
        print(refusal)
        write_marker(marker, f"unsupported {holder.name} {nonce}")
        discard_own_token_file(directory, identity, nonce, token_file)
        return UNSUPPORTED_PLATFORM_EXIT_CODE
    verdict = await holder.acquire(timeout=timing.ready_timeout)
    if verdict != "held":
        live = verdict == "live"
        print(
            f"synapse seat-hold: {holder.name} "
            + ("is held by a live connection; nothing started" if live else "could not be held")
        )
        write_marker(marker, f"{'refused' if live else 'unavailable'} {holder.name} {nonce}")
        discard_own_token_file(directory, identity, nonce, token_file)
        return SEAT_LIVE_EXIT_CODE if live else HUB_UNAVAILABLE_EXIT_CODE
    return await _serve_held_seat(
        holder,
        identity,
        nonce,
        argv,
        uri,
        token,
        directory,
        marker,
        slot,
        spawner,
        timing,
        token_file,
    )
