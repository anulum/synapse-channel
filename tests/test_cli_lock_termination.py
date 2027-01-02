# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — POSIX termination of the lock CLI
"""Interrupt the actual CLI during acquisition, process launch and supervision."""

from __future__ import annotations

import asyncio
import os
import signal
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

import synapse_channel
from _platform_caps import requires_posix_process_group
from cli_lock_release_helpers import release_reply_proxy, without_renewals
from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, running_hub, until
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from test_cli_lock_supervision import renewal_proxy

pytestmark = [pytest.mark.real_hub, requires_posix_process_group]

_COMMAND = """
import os, signal, subprocess, sys, time
from pathlib import Path

root = Path(sys.argv[1])
guard = float(os.environ["STOP_GUARD"])
deadline = time.monotonic() + guard
prefix = "member-" if len(sys.argv) > 2 else ""

def stopping(signum, frame):
    (root / (prefix + "stopping")).touch()

signal.signal(signal.SIGTERM, signal.SIG_IGN if (root / "resist").exists() else stopping)
member = None
if not prefix and (root / "tree").exists():
    member = subprocess.Popen([sys.executable, __file__, str(root), "member"])
    while not (root / "member-ready").exists():
        if member.poll() is not None or time.monotonic() >= deadline:
            raise SystemExit(12)
        time.sleep(0.01)
pending = root / (prefix + "pending")
pending.write_text(str(os.getpid()), encoding="ascii")
pending.replace(root / (prefix + "ready"))
while not (root / "finish").exists():
    if time.monotonic() >= deadline:
        raise SystemExit(11)
    time.sleep(0.01)
if member is not None and member.wait(timeout=guard) != 7:
    raise SystemExit(13)
(root / (prefix + "finished")).touch()
raise SystemExit(7)
"""

# Observe the real launch at the interpreter's audit boundary. The synchronous
# signal arrives while Popen is running and before asyncio returns a handle.
_OBSERVE = """
import os, signal, sys
from pathlib import Path
from synapse_channel.cli import main

root = Path(sys.argv[-1])
dispatch = os.environ["LOCK_CONTEXT"] == "launch"
def observe(event, args):
    if dispatch and event == "subprocess.Popen" and args[1][-1] == str(root):
        (root / "starting").touch()
        os.kill(os.getpid(), signal.SIGTERM)
    if dispatch and event == "os.killpg" and args[1] == signal.SIGTERM:
        (root / "group").write_text(str(args[0]), encoding="ascii")
        os.kill(os.getpid(), signal.SIGTERM)
    if event == "os.kill" and args == (os.getpid(), signal.SIGTERM):
        if signal.getsignal(signal.SIGTERM) == signal.SIG_DFL and "coverage" in sys.modules:
            # The default signal exits without running the collector's atexit hook.
            import coverage
            active = coverage.Coverage.current()
            if active is not None:
                active.save()

sys.addaudithook(observe)
raise SystemExit(main())
"""

_EMBEDDED = """
import asyncio, os, signal, sys
from pathlib import Path
from synapse_channel.cli import main

mode = os.environ["LOCK_CONTEXT"]
def record(signum, frame):
    (Path(sys.argv[-1]) / "handled").touch()

if mode in {"custom", "ignore"}:
    signal.signal(signal.SIGTERM, record if mode == "custom" else signal.SIG_IGN)
original = signal.getsignal(signal.SIGTERM)
status = asyncio.run(asyncio.to_thread(main)) if mode == "thread" else main()
assert signal.getsignal(signal.SIGTERM) == original
raise SystemExit(status)
"""


@asynccontextmanager
async def _locked(
    root: Path, uri: str, mode: str = "plain"
) -> AsyncIterator[asyncio.subprocess.Process]:
    """Run the checkout's CLI with an independently stoppable command."""
    source = str(Path(synapse_channel.__file__).resolve().parents[1])
    env = dict(os.environ, LOCK_CONTEXT=mode, STOP_GUARD=str(HANG_GUARD_SECONDS))
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (source, env.get("PYTHONPATH"))))
    entry = ["-m", "synapse_channel.cli"]
    if mode != "plain":
        entry = ["-c", _OBSERVE if mode in {"launch", "external"} else _EMBEDDED]
    command = root / "held.py"
    command.write_text(_COMMAND, encoding="utf-8")
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        *entry,
        "lock",
        "held",
        "--name",
        "test/holder",
        "--uri",
        uri,
        "--wait-timeout",
        str(HANG_GUARD_SECONDS),
        "--",
        sys.executable,
        str(command),
        str(root),
        env=env,
        cwd=root,
    )
    try:
        yield process
    finally:
        (root / "finish").touch()
        if process.returncode is None:
            process.kill()
            await asyncio.wait_for(process.wait(), HANG_GUARD_SECONDS)


def _absent(pid: int) -> None:
    """A reaped child and its process group can no longer receive a signal."""
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    with pytest.raises(ProcessLookupError):
        os.killpg(pid, 0)


@pytest.mark.parametrize("resist", [False, True])
async def test_stop_before_release(tmp_path: Path, resist: bool) -> None:
    """Join the real child before the durable release, even when it ignores TERM."""
    (tmp_path / ("resist" if resist else "tree")).touch()
    with EventStore(tmp_path / "journal.db") as journal:
        async with running_hub(SynapseHub(journal=journal)) as (hub, uri):
            async with _locked(tmp_path, uri, "plain" if resist else "external") as cli:
                ready = tmp_path / "ready"
                await until(lambda: ready.exists() or cli.returncode is not None)
                pid = int(ready.read_text(encoding="ascii"))
                assert os.getpgid(pid) == pid
                assert hub.state.claims["held"].owner == "test/holder"
                cli.terminate()
                if not resist:
                    stopped = tmp_path / "stopping"
                    member = tmp_path / "member-stopping"
                    await until(
                        lambda: (stopped.exists() and member.exists()) or cli.returncode is not None
                    )
                    assert stopped.exists() and member.exists()
                    descendant = int((tmp_path / "member-ready").read_text(encoding="ascii"))
                    assert os.getpgid(descendant) == pid
                    cli.terminate()
                    assert hub.state.claims["held"].owner == "test/holder"
                    (tmp_path / "finish").touch()
                assert await asyncio.wait_for(cli.wait(), HANG_GUARD_SECONDS) == -signal.SIGTERM
                _absent(pid)
                assert (tmp_path / "finished").exists() is not resist
                if not resist:
                    assert (tmp_path / "member-finished").exists()
                assert "held" not in hub.state.claims
                events = [
                    row for row in journal.iter_events() if row.payload.get("task_id") == "held"
                ]
                assert [row.kind for row in without_renewals(events)] == ["claim", "release"]


async def test_stop_during_dispatch(tmp_path: Path) -> None:
    """A signal during actual dispatch cannot strand the new process."""
    async with running_hub() as (hub, uri):
        async with _locked(tmp_path, uri, "launch") as cli:
            assert await asyncio.wait_for(cli.wait(), HANG_GUARD_SECONDS) == -signal.SIGTERM
            assert (tmp_path / "starting").exists()
            _absent(int((tmp_path / "group").read_text(encoding="ascii")))
            assert "held" not in hub.state.claims


@pytest.mark.parametrize("lost", [False, True], ids=["delayed", "lost"])
async def test_stop_while_a_real_grant_is_in_flight(
    tmp_path: Path, lost: bool, capfd: pytest.CaptureFixture[str]
) -> None:
    """Settle a delayed grant without starting. Report an unseen epoch without guessing."""
    grant = tmp_path / "granted"
    fault = "admission-loss" if lost else "admission-delay"
    with EventStore(tmp_path / "journal.db") as journal:
        async with running_hub(SynapseHub(journal=journal)) as (hub, uri):
            async with renewal_proxy(uri, fault, gate=grant) as proxy:
                async with _locked(tmp_path, proxy, "external") as cli:
                    await until(lambda: grant.exists() or cli.returncode is not None)
                    assert grant.exists() and hub.state.claims["held"].owner == "test/holder"
                    cli.terminate()
                    assert await asyncio.wait_for(cli.wait(), HANG_GUARD_SECONDS) == -signal.SIGTERM
                    assert not (tmp_path / "ready").exists()
                    events = [
                        row.kind
                        for row in journal.iter_events()
                        if row.payload.get("task_id") == "held"
                    ]
                    if lost:
                        assert events == ["claim"]
                        assert hub.state.claims["held"].owner == "test/holder"
                        errors = capfd.readouterr().err
                        assert "the hub did not answer the claim of 'held'" in errors
                        assert "No command started" in errors
                    else:
                        assert "held" not in hub.state.claims
                        assert events == ["claim", "release"]


async def test_stop_contending_for_another_lease(tmp_path: Path) -> None:
    """An interrupted waiter never runs or releases the other owner's command."""
    async with running_hub() as (hub, uri):
        holder = await connect_agent("test/first", uri)
        try:
            await holder.agent.claim("held", worktree="held")
            await holder.recorder.wait_for(lambda m: m.get("type") == MessageType.CLAIM_GRANTED)
            async with release_reply_proxy(uri, drop_confirmation=False) as (proxy, seen):
                seen["active"] = False
                async with _locked(tmp_path, proxy) as cli:
                    await until(lambda: bool(seen["claim_denied"]) or cli.returncode is not None)
                    assert seen["claim_denied"]
                    cli.terminate()
                    assert await asyncio.wait_for(cli.wait(), HANG_GUARD_SECONDS) == -signal.SIGTERM
                    assert not (tmp_path / "ready").exists()
                    assert hub.state.claims["held"].owner == "test/first"
                    assert seen["release_dispatches"] == 0
        finally:
            await close_agents(holder)


@pytest.mark.parametrize("mode", ["custom", "ignore", "thread", "default"])
async def test_embedded_lock_respects_its_caller(tmp_path: Path, mode: str) -> None:
    """Leave signal policy to an embedding caller and preserve the child's result."""
    async with running_hub() as (hub, uri):
        async with _locked(tmp_path, uri, mode) as cli:
            await until(lambda: (tmp_path / "ready").exists() or cli.returncode is not None)
            assert "held" in hub.state.claims
            if mode in {"custom", "ignore"}:
                cli.terminate()
                if mode == "custom":
                    await until(
                        lambda: (tmp_path / "handled").exists() or cli.returncode is not None
                    )
                    assert (tmp_path / "handled").exists()
            (tmp_path / "finish").touch()
            assert await asyncio.wait_for(cli.wait(), HANG_GUARD_SECONDS) == 7
            assert (tmp_path / "finished").exists()
            assert "held" not in hub.state.claims
