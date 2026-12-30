# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — real lock and Git hook lifecycle journeys
"""Exercise generated Git hooks inside the public lock command against a real hub."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import os
import secrets
import shlex
import signal
import socket
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from _platform_caps import requires_child_subreaper, requires_posix_process_group
from cli_e2e_helpers import _CLI, git_repo, git_run, run_cli
from hang_guard import HANG_GUARD_SECONDS, HUB_ANSWER_SECONDS
from hub_e2e_helpers import running_hub
from synapse_channel.cli_locking import _lock, _run_subprocess
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from test_cli_lock_process import _assert_absent

_PUBLISH_PID = (
    "pid_file = sys.argv[1]; "
    "Path(pid_file + '.part').write_text(str(os.getpid())); "
    "os.replace(pid_file + '.part', pid_file)"
)
"""Child code that publishes its PID file whole: a reader never sees it empty."""

_OUTLIVE_THE_GUARD = f"; time.sleep({2 * HANG_GUARD_SECONDS})"
"""Child code that ends only when it is killed: a wait for its own end fails at the guard."""


def _take_over_silently(uri: str) -> socket.socket:
    """Listen where the hub listened and answer nobody, so that a release has to wait."""
    return socket.create_server(("127.0.0.1", int(uri.rpartition(":")[2])))


class _Owned:
    """Resources one test started, stopped again when the test ends."""

    def __init__(self) -> None:
        """Start with nothing to kill, cancel or close."""
        self.processes: list[asyncio.subprocess.Process] = []
        self.tasks: list[asyncio.Task[Any]] = []
        self.journals: list[EventStore] = []
        self.contexts: list[tuple[Any, Callable[[], bool]]] = []
        self.actions: list[Callable[[], None]] = []

    def process(self, process: asyncio.subprocess.Process) -> asyncio.subprocess.Process:
        """Remember a subprocess and return it."""
        self.processes.append(process)
        return process

    def task(self, task: asyncio.Task[Any]) -> asyncio.Task[Any]:
        """Remember a task and return it."""
        self.tasks.append(task)
        return task

    def journal(self, journal: EventStore) -> EventStore:
        """Remember a journal and return it."""
        self.journals.append(journal)
        return journal

    def context(self, context: Any, closed: Callable[[], bool]) -> None:
        """Remember a hub context that is closed unless ``closed`` is already true."""
        self.contexts.append((context, closed))

    def action(self, action: Callable[[], None]) -> None:
        """Remember a synchronous cleanup step."""
        self.actions.append(action)

    async def aclose(self) -> None:
        """Cancel tasks, kill processes, and close hubs and journals."""
        for task in self.tasks:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        for process in self.processes:
            with contextlib.suppress(OSError):
                process.kill()
            await process.wait()
        for context, closed in self.contexts:
            if not closed():
                await context.__aexit__(None, None, None)
        for journal in self.journals:
            journal.close()
        for action in self.actions:
            action()


@contextlib.asynccontextmanager
async def owned() -> AsyncIterator[_Owned]:
    """Stop everything the test registered, on the success path and on failure."""
    resources = _Owned()
    try:
        yield resources
    finally:
        await resources.aclose()


async def wait_until(ready: Callable[[], Awaitable[bool]], timeout: float) -> None:
    """Wait until ``ready`` reports the real condition, within ``timeout`` seconds."""

    async def _poll() -> None:
        while not await ready():
            await asyncio.sleep(0.01)

    await asyncio.wait_for(_poll(), timeout)


async def wait_for_file(path: Path, timeout: float) -> None:
    """Wait until ``path`` exists."""

    async def ready() -> bool:
        return path.is_file()

    await wait_until(ready, timeout)


def _hook_launcher(directory: Path) -> str:
    """Write a shell launcher a git hook can execute and return its POSIX path."""
    launcher = directory / "synapse-hook"
    command = " ".join(shlex.quote(Path(part).as_posix()) for part in _CLI)
    launcher.write_text(
        f'#!/bin/sh\nexec {command} "$@"\n',
        encoding="utf-8",
        newline="\n",
    )
    launcher.chmod(0o755)
    return launcher.as_posix()


def _release_member(pid: int) -> None:
    """Stop one POSIX descendant this test adopted and do not leave it unreaped."""
    with contextlib.suppress(OSError):
        os.kill(pid, signal.SIGKILL)
    with contextlib.suppress(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)


@pytest.mark.asyncio
async def test_bounded_wait_follows_the_real_condition() -> None:
    """The wait returns once the condition becomes true, after seeing it false."""
    state = {"ready": False}

    async def ready() -> bool:
        if not state["ready"]:
            state["ready"] = True
            return False
        return True

    await wait_until(ready, HANG_GUARD_SECONDS)


@pytest.mark.asyncio
async def test_owned_cleanup_stops_a_live_command_and_closes_its_hub(tmp_path: Path) -> None:
    """Success still kills a live command, cancels a live task, and closes the hub."""
    process: asyncio.subprocess.Process | None = None
    task: asyncio.Task[Any] | None = None
    async with owned() as resources:
        context = running_hub()
        await context.__aenter__()
        resources.context(context, lambda: False)
        process = resources.process(
            await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                "import time; time.sleep(30)",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
        )
        task = resources.task(asyncio.create_task(asyncio.sleep(30)))
        resources.journal(EventStore(tmp_path / "cleanup.db"))
        assert process.returncode is None
        assert not task.done()
    assert process is not None and process.returncode is not None
    assert task is not None and task.done()


@pytest.mark.asyncio
async def test_refused_scope_extension_preserves_preexisting_owned_claim(tmp_path: Path) -> None:
    """A refused lock renewal cannot release the caller's earlier valid file claim."""
    repo = git_repo(tmp_path / "repository")
    (repo / "other.md").write_text("other owner\n", encoding="utf-8")
    git_run(repo, "add", "other.md")
    git_run(repo, "commit", "-q", "-m", "other scope")
    async with owned() as resources:
        journal = resources.journal(EventStore(tmp_path / "hub.db"))
        async with running_hub(SynapseHub(journal=journal)) as (hub, uri):
            for task_id, owner, path in (
                ("existing-lock", "existing-owner", "README.md"),
                ("other-lock", "other-owner", "other.md"),
            ):
                claim = await asyncio.to_thread(
                    run_cli,
                    "git-claim",
                    task_id,
                    "--name",
                    owner,
                    "--paths",
                    path,
                    "--base",
                    "HEAD",
                    "--auto-release-on",
                    "manual",
                    uri=uri,
                    cwd=repo,
                )
                assert claim.ok(), claim.output
            original_epoch = hub.state.claims["existing-lock"].epoch
            result = await asyncio.to_thread(
                run_cli,
                "lock",
                "existing-lock",
                "--name",
                "existing-owner",
                "--paths",
                "other.md",
                "--wait-timeout",
                "0",
                "--",
                sys.executable,
                "-c",
                "print('refused-command-ran')",
                uri=uri,
                cwd=repo,
            )
            assert result.returncode == 1, result.output
            assert "Could not acquire lock 'existing-lock'" in result.stdout
            assert "refused-command-ran" not in result.stdout
            retained = hub.state.claims["existing-lock"]
            assert retained.owner == "existing-owner"
            assert retained.paths == ("README.md",)
            assert retained.epoch == original_epoch
            assert hub.state.claims["other-lock"].owner == "other-owner"
            assert not any(row.kind == "release" for row in journal.iter_events())


@pytest.mark.asyncio
async def test_cancellation_after_real_grant_releases_before_command_start(tmp_path: Path) -> None:
    """Cancellation upon an actual grant cleans up the still-connected owner."""
    marker = tmp_path / "command.started"
    operation: asyncio.Task[int] | None = None

    def observing_agent(
        name: str,
        on_message: Callable[[dict[str, Any]], Awaitable[None]],
        **options: Any,
    ) -> SynapseAgent:
        """Observe the real client's grant callback and cancel its owning operation."""

        async def receive(message: dict[str, Any]) -> None:
            """Deliver every actual hub message before interrupting a confirmed grant."""
            await on_message(message)
            if (
                message.get("type") == MessageType.CLAIM_GRANTED
                and message.get("task_id") == "early-cancel"
                and message.get("owner") == name
            ):
                assert operation is not None
                operation.cancel()

        return SynapseAgent(name, receive, **options)

    async with owned() as resources:
        journal = resources.journal(EventStore(tmp_path / "hub.db"))
        async with running_hub(SynapseHub(journal=journal)) as (hub, uri):
            operation = resources.task(
                asyncio.create_task(
                    _lock(
                        uri=uri,
                        name="early-owner",
                        task_id="early-cancel",
                        command=[
                            sys.executable,
                            "-c",
                            "import sys; from pathlib import Path; Path(sys.argv[1]).touch()",
                            str(marker),
                        ],
                        paths=[],
                        wait_timeout=0,
                        agent_factory=observing_agent,
                    )
                )
            )
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(operation, timeout=HANG_GUARD_SECONDS)
            assert not marker.exists()
            assert "early-cancel" not in hub.state.claims
            assert any(
                row.kind == "release" and row.payload.get("task_id") == "early-cancel"
                for row in journal.iter_events()
            )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "stop_loop,repeat_shutdown", [(False, False), (True, False), (False, True)]
)
@requires_posix_process_group
async def test_runner_shutdown_during_process_cleanup_does_not_hang(
    tmp_path: Path,
    stop_loop: bool,
    repeat_shutdown: bool,
) -> None:
    """Actual asyncio.run shutdown must finish when it cancels cleanup tasks too."""
    pid_path = tmp_path / "shutdown-child.pid"
    child = (
        "import os,signal,sys,time; from pathlib import Path; "
        "signal.signal(signal.SIGTERM,signal.SIG_IGN); " + _PUBLISH_PID + _OUTLIVE_THE_GUARD
    )
    script = (
        "import asyncio,sys\nfrom pathlib import Path\n"
        "from synapse_channel.cli_locking import _lock\n"
        "def interrupt_shutdown(remaining: int) -> None:\n"
        "    for pending in asyncio.all_tasks():\n        pending.cancel()\n"
        "    if remaining:\n"
        "        asyncio.get_running_loop().call_soon(interrupt_shutdown,remaining-1)\n"
        "async def main() -> None:\n"
        "    task=asyncio.create_task(_lock(uri=sys.argv[1],name='shutdown-owner',"
        "task_id='shutdown-mutex',command=[sys.executable,'-c',sys.argv[3],sys.argv[2]],"
        "paths=[],wait_timeout=0))\n"
        "    while not Path(sys.argv[2]).exists():\n"
        "        assert not task.done()\n        await asyncio.sleep(0.02)\n"
        "    task.cancel()\n"
        + (
            "    loop=asyncio.get_running_loop()\n    loop.call_soon(loop.stop)\n"
            if stop_loop
            else "    await asyncio.sleep(0.1)\n"
        )
        + (
            "    asyncio.get_running_loop().call_soon(interrupt_shutdown,32)\n"
            if repeat_shutdown
            else ""
        )
        + "asyncio.run(main())\n"
    )
    async with owned() as resources:
        async with running_hub() as (hub, uri):
            process = resources.process(
                await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-c",
                    script,
                    uri,
                    str(pid_path),
                    child,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
            )
            assert await asyncio.wait_for(process.wait(), timeout=HANG_GUARD_SECONDS) == 0
            assert "shutdown-mutex" not in hub.state.claims
            _assert_absent(int(pid_path.read_text()))


@pytest.mark.asyncio
@pytest.mark.parametrize("secured", [False, True])
@pytest.mark.parametrize("renew_during_hook", [False, True])
async def test_commit_hook_releases_edit_claim_inside_same_owner_lock(
    tmp_path: Path, secured: bool, renew_during_hook: bool
) -> None:
    """A successful wrapped commit must durably release its owner's edited-file claim."""
    from test_cli_lock_supervision import renewal_proxy

    gate = tmp_path / "renewing"
    repo = git_repo(tmp_path / "repository")
    environment = {"SYN_PROJECT": "hook-journey", "SYN_IDENTITY": "hook-journey/owner"}
    token = secrets.token_urlsafe(32) if secured else ""
    environment["SYNAPSE_TOKEN"] = token
    token_path = tmp_path / "hub.token"
    if secured:
        token_path.touch(mode=0o600)
        token_path.write_text(token, encoding="utf-8")
    authenticator = TokenAuthenticator({token: ["hook-journey/owner"]}) if secured else None
    launcher = _hook_launcher(tmp_path)
    async with owned() as resources:
        resources.action(lambda: token_path.unlink(missing_ok=True))
        journal = resources.journal(EventStore(tmp_path / "hub.db"))
        async with running_hub(SynapseHub(journal=journal, authenticator=authenticator)) as (
            hub,
            uri,
        ):
            async with renewal_proxy(uri, "delay", gate=gate) as proxy:
                uri = proxy
                for arguments in (
                    (
                        "git-init",
                        "--name",
                        "hook-journey/owner",
                        "--base",
                        "HEAD",
                        "--synapse-bin",
                        launcher,
                        *(["--token-file", str(token_path)] if secured else []),
                    ),
                    (
                        "git-claim",
                        "edited-file",
                        "--name",
                        "hook-journey/owner",
                        "--base",
                        "HEAD",
                        "--paths",
                        "README.md",
                        "--auto-release-on",
                        "commit",
                    ),
                ):
                    result = await asyncio.to_thread(
                        run_cli,
                        *arguments,
                        uri=uri,
                        cwd=repo,
                        env=environment,
                    )
                    assert result.ok(), result.output
                (repo / "README.md").write_text("committed edit\n", encoding="utf-8")
                git_run(repo, "add", "README.md")
                result = await asyncio.to_thread(
                    run_cli,
                    "lock",
                    "--name",
                    "hook-journey/owner",
                    "hook-journey:git",
                    "--",
                    *(
                        [
                            sys.executable,
                            "-c",
                            "import sys,time,subprocess;from pathlib import Path;"
                            "deadline=time.monotonic()+12\n"
                            "while not Path(sys.argv[1]).exists():\n"
                            " assert time.monotonic()<deadline\n time.sleep(.01)\n"
                            "raise SystemExit(subprocess.call("
                            "['git','commit','-m','edited file']))",
                            str(gate),
                        ]
                        if renew_during_hook
                        else ["git", "commit", "-m", "edited file"]
                    ),
                    uri=uri,
                    cwd=repo,
                    env=environment,
                    timeout=HANG_GUARD_SECONDS,
                )
                assert result.ok(), result.output
                assert "edited-file" not in hub.state.claims, result.output
                assert "hook-journey:git" not in hub.state.claims, result.output
                assert any(
                    row.kind == "release" and row.payload.get("task_id") == "edited-file"
                    for row in journal.iter_events()
                ), "commit hook must persist an edit-claim release"
                assert "release requested on commit: edited-file" in result.output


@pytest.mark.asyncio
@pytest.mark.parametrize("repeat_shutdown", [False, True])
async def test_runner_shutdown_retries_cancelled_release_cleanup(
    tmp_path: Path, repeat_shutdown: bool
) -> None:
    """A real server outage and runner shutdown cannot abandon pending socket cleanup."""
    ready = tmp_path / "command.ready"
    stopped = tmp_path / "server.stopped"
    finished = tmp_path / "command.finished"
    child = (
        "import os,sys,time\nfrom pathlib import Path\n" + _PUBLISH_PID + "\n"
        "while not Path(sys.argv[2]).exists():\n    time.sleep(0.01)\n"
        "Path(sys.argv[3]).write_text('finished')\n"
    )
    script = (
        "import asyncio,sys\nfrom pathlib import Path\n"
        "from synapse_channel.cli_locking import _lock\n"
        "def interrupt_shutdown(remaining: int) -> None:\n"
        "    for pending in asyncio.all_tasks():\n        pending.cancel()\n"
        "    if remaining:\n"
        "        asyncio.get_running_loop().call_soon(interrupt_shutdown,remaining-1)\n"
        "async def main() -> None:\n"
        "    task=asyncio.create_task(_lock(uri=sys.argv[1],name='release-shutdown-owner',"
        "task_id='release-shutdown-mutex',command=[sys.executable,'-c',sys.argv[5],"
        "sys.argv[2],sys.argv[3],sys.argv[4]],paths=[],wait_timeout=0,ready_timeout=0.8))\n"
        "    while not Path(sys.argv[4]).exists():\n"
        "        assert not task.done()\n        await asyncio.sleep(0.01)\n"
        "    await asyncio.sleep(0.15)\n    assert not task.done()\n"
        + (
            "    asyncio.get_running_loop().call_soon(interrupt_shutdown,32)\n"
            if repeat_shutdown
            else ""
        )
        + "asyncio.run(main())\n"
    )
    state = {"closed": False}
    async with owned() as resources:
        context = running_hub()
        hub, uri = await context.__aenter__()
        resources.context(context, lambda: state["closed"])
        resources.action(stopped.touch)
        process = resources.process(
            await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                script,
                uri,
                str(ready),
                str(stopped),
                str(finished),
                child,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
        )
        await wait_for_file(ready, HANG_GUARD_SECONDS)
        assert process.returncode is None, "runner ended before launching command"
        assert hub.state.claims["release-shutdown-mutex"].owner == "release-shutdown-owner"
        await context.__aexit__(None, None, None)
        state["closed"] = True
        with _take_over_silently(uri):
            stopped.write_text("stopped", encoding="utf-8")
            assert await asyncio.wait_for(process.wait(), timeout=HANG_GUARD_SECONDS) == 0
        assert finished.read_text(encoding="utf-8") == "finished"
        assert hub.state.claims["release-shutdown-mutex"].owner == "release-shutdown-owner"
        _assert_absent(int(ready.read_text(encoding="utf-8")))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("ignore_termination", "repeat_cancel"),
    [
        (False, False),
        pytest.param(True, False, marks=requires_posix_process_group),
        pytest.param(True, True, marks=requires_posix_process_group),
    ],
)
async def test_cancelled_command_is_reaped_before_mutex_release(
    tmp_path: Path,
    ignore_termination: bool,
    repeat_cancel: bool,
) -> None:
    """Cancellation cannot free the durable claim while its command still runs."""
    pid_path = tmp_path / "child.pid"
    child = (
        "import os,sys,time,signal; from pathlib import Path; "
        + ("signal.signal(signal.SIGTERM,signal.SIG_IGN); " if ignore_termination else "")
        + _PUBLISH_PID
        + _OUTLIVE_THE_GUARD
    )
    async with owned() as resources:
        async with running_hub() as (hub, uri):
            task = resources.task(
                asyncio.create_task(
                    _lock(
                        uri=uri,
                        name="cancel-owner",
                        task_id="cancel-mutex",
                        command=[sys.executable, "-c", child, str(pid_path)],
                        paths=[],
                        wait_timeout=0,
                    )
                )
            )
            await wait_for_file(pid_path, HANG_GUARD_SECONDS)
            assert not task.done(), "lock ended before launching its child"
            pid = int(pid_path.read_text(encoding="utf-8"))
            assert hub.state.claims["cancel-mutex"].owner == "cancel-owner"
            task.cancel()
            if repeat_cancel:
                await asyncio.sleep(0.1)
                task.cancel()
                await asyncio.sleep(0.2)
                assert not task.done(), "second cancellation bypassed termination grace"
                assert "cancel-mutex" in hub.state.claims
                os.kill(pid, 0)
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=HANG_GUARD_SECONDS)
            _assert_absent(pid)
            assert "cancel-mutex" not in hub.state.claims


@pytest.mark.asyncio
@pytest.mark.parametrize("interrupt_teardown", [False, True])
async def test_hub_shutdown_preserves_command_outcome_and_visible_claim(
    caplog: pytest.LogCaptureFixture,
    interrupt_teardown: bool,
) -> None:
    """A real unavailable hub leaves the claim for TTL without changing child exit."""
    hub = SynapseHub()
    context = running_hub(hub)
    state = {"closed": False}

    async def stop_hub_and_run(command: list[str]) -> int:
        """Stop the actual server before executing the wrapped child process."""
        await context.__aexit__(None, None, None)
        state["closed"] = True
        if interrupt_teardown:
            resources.action(_take_over_silently(uri).close)
        closed.set()
        return await _run_subprocess(command)

    async with owned() as resources:
        _, uri = await context.__aenter__()
        resources.context(context, lambda: state["closed"])
        closed = asyncio.Event()
        with caplog.at_level("DEBUG", logger="synapse.lock"):
            operation = resources.task(
                asyncio.create_task(
                    _lock(
                        uri=uri,
                        name="offline-owner",
                        task_id="offline-mutex",
                        command=[sys.executable, "-c", "raise SystemExit(7)"],
                        paths=[],
                        wait_timeout=0,
                        ready_timeout=HUB_ANSWER_SECONDS,
                        runner=stop_hub_and_run,
                    )
                )
            )
            if interrupt_teardown:
                await asyncio.wait_for(closed.wait(), timeout=HANG_GUARD_SECONDS)
                await asyncio.sleep(0.1)
                operation.cancel()
                await asyncio.sleep(0.1)
                operation.cancel()
                assert not operation.done(), "interrupt bypassed bounded release cleanup"
                with pytest.raises(asyncio.CancelledError):
                    await operation
            else:
                assert await operation == 7
        assert hub.state.claims["offline-mutex"].owner == "offline-owner"
        assert "could not reconnect to release the held claim" in caplog.text


@pytest.fixture
def descendant_reaper() -> Iterator[bool]:
    """Adopt this test's orphan on Linux and restore the caller's kernel setting."""
    native = ctypes.CDLL(None, use_errno=True)
    original = ctypes.c_int()
    assert native.prctl(37, ctypes.byref(original), 0, 0, 0) == 0, ctypes.get_errno()
    assert native.prctl(36, 1, 0, 0, 0) == 0, ctypes.get_errno()
    try:
        yield True
    finally:
        assert native.prctl(36, original.value, 0, 0, 0) == 0, ctypes.get_errno()


@pytest.mark.asyncio
@requires_child_subreaper
async def test_cancellation_stops_descendant_after_group_leader_exits(
    tmp_path: Path, descendant_reaper: bool
) -> None:
    """A TERM-ignoring descendant cannot keep running after its mutex is released."""

    async def process_state(pid: int) -> str:
        """Read the actual POSIX process state, including zombie state, through ps."""
        probe = await asyncio.create_subprocess_exec(
            "ps",
            "-p",
            str(pid),
            "-o",
            "state=",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(probe.communicate(), timeout=HANG_GUARD_SECONDS)
        finally:
            with contextlib.suppress(OSError):
                probe.kill()
            await probe.wait()
        assert probe.returncode in (0, 1), stderr.decode()
        assert not stderr, stderr.decode()
        return stdout.decode().strip()[:1]

    leader_path = tmp_path / "leader.pid"
    descendant_path = tmp_path / "descendant.pid"
    descendant = (
        "import os,signal,sys,time; from pathlib import Path; "
        "signal.signal(signal.SIGTERM,signal.SIG_IGN); " + _PUBLISH_PID + _OUTLIVE_THE_GUARD
    )
    leader = (
        "import os,subprocess,sys,time; from pathlib import Path\n"
        f"subprocess.Popen([sys.executable,'-c',{descendant!r},sys.argv[2]])\n"
        "while not Path(sys.argv[2]).exists():\n    time.sleep(0.01)\n"
        + _PUBLISH_PID
        + _OUTLIVE_THE_GUARD
    )
    async with owned() as resources:
        async with running_hub() as (hub, uri):
            task = resources.task(
                asyncio.create_task(
                    _lock(
                        uri=uri,
                        name="tree-owner",
                        task_id="tree-mutex",
                        command=[
                            sys.executable,
                            "-c",
                            leader,
                            str(leader_path),
                            str(descendant_path),
                        ],
                        paths=[],
                        wait_timeout=0,
                    )
                )
            )
            await wait_for_file(leader_path, HANG_GUARD_SECONDS)
            assert not task.done(), "leader exited before its child registered"
            descendant_pid = int(descendant_path.read_text(encoding="utf-8"))
            resources.action(lambda: _release_member(descendant_pid))
            assert await process_state(descendant_pid) not in ("", "Z")
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, timeout=HANG_GUARD_SECONDS)

            async def stopped() -> bool:
                return await process_state(descendant_pid) in ("", "Z")

            await wait_until(stopped, HANG_GUARD_SECONDS)
            assert "tree-mutex" not in hub.state.claims
            waited, status = os.waitpid(descendant_pid, os.WNOHANG)
            assert waited == descendant_pid
            assert os.waitstatus_to_exitcode(status) == -signal.SIGKILL
            assert descendant_reaper


@pytest.mark.asyncio
@pytest.mark.parametrize("exit_code", [0, 7])
async def test_disconnected_lock_still_excludes_contender_and_releases(
    tmp_path: Path,
    exit_code: int,
) -> None:
    """A real competing CLI cannot enter while the wrapped process owns its claim."""
    async with owned() as resources:
        journal = resources.journal(EventStore(tmp_path / "hub.db"))
        async with running_hub(SynapseHub(journal=journal)) as (hub, uri):
            child = (
                "import subprocess,sys; "
                "r=subprocess.run([sys.executable,'-u','-m','synapse_channel.cli','lock','mutex',"
                "'--name','contender','--uri',sys.argv[1],'--wait-timeout','0','--',"
                "sys.executable,'-c','raise SystemExit(99)'],capture_output=True,text=True); "
                "assert r.returncode==1,(r.returncode,r.stdout,r.stderr); "
                "assert 'Could not acquire lock' in r.stdout,r.stdout; "
                "raise SystemExit(int(sys.argv[2]))"
            )
            result = await asyncio.to_thread(
                run_cli,
                "lock",
                "mutex",
                "--name",
                "owner",
                "--",
                sys.executable,
                "-c",
                child,
                uri,
                str(exit_code),
                uri=uri,
            )
            assert result.returncode == exit_code, result.output
            assert "mutex" not in hub.state.claims
            events = [row for row in journal.iter_events() if row.payload.get("task_id") == "mutex"]
            assert any(
                row.kind == "claim" and row.payload.get("owner") == "owner" for row in events
            )
            assert any(row.kind == "release" for row in events)
