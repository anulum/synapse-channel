# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a pending pane wake keeps one long, parent-bound wait
"""A bridge whose wake cannot be injected yet holds one wait and retries every interval.

Real hub, real tmux pane, real bridge. The pane shows an approval chooser until
the test creates a ready file; then it renders an idle composer that records
every submitted line.

The same bridge and the one-shot commands also run while the operating system takes no
byte for the registry. There the wake is held in memory, and the process says so.
"""

from __future__ import annotations

import json
import os
import select
import shutil
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from _platform_caps import requires_linux, requires_proc
from cli_e2e_helpers import (
    WAIT_FOR_THE_HUB,
    _candidate_environment,
    _release,
    _stop,
    isolated_hub,
    run_cli,
)
from full_disk import no_room_for_files
from hang_guard import HANG_GUARD_SECONDS, read_until
from synapse_channel import agent_tmux_registry
from synapse_channel.agent_tmux import build_wake_prompt, inject_wake, start_session, status
from synapse_channel.agent_tmux_types import AgentTmuxConfig, AgentTmuxWakeResult
from synapse_channel.agent_tmux_wait import wait_and_wake

_TMUX = shutil.which("tmux")
pytestmark = [pytest.mark.skipif(_TMUX is None, reason="tmux is not installed"), requires_proc]

_IDENTITY = "E2EPENDING"
_INTERVAL = 0.3


def _gated_provider(tmp_path: Path) -> tuple[Path, Path, Path]:
    """A pane that shows a chooser until ``ready`` exists, then an idle composer."""
    provider = tmp_path / "codex-fixture-gated"
    ready = tmp_path / "codex-fixture-gated.ready"
    submissions = tmp_path / "codex-fixture-gated.submissions"
    provider.write_text(
        "#!/bin/sh\n"
        "printf '\\n\\n\\n\\nAllow Codex to run this command?\\n› 1. Yes\\n  2. No\\n'\n"
        f"while [ ! -e '{ready}' ]; do sleep 0.05; done\n"
        "printf '\\033[2J\\033[H\\033[999B› \\n'\n"
        "while IFS= read -r line; do\n"
        f"  printf '%s\\n' \"$line\" >> '{submissions}'\n"
        "  printf '%s\\n› \\n' \"$line\"\n"
        "done\n",
        encoding="utf-8",
    )
    provider.chmod(0o700)
    return provider, ready, submissions


def _refusing_tmux(tmp_path: Path) -> Path:
    """A tmux that refuses ``set-buffer`` with status 7 and runs every other command."""
    assert _TMUX is not None
    wrapper = tmp_path / "tmux-refusing-set-buffer"
    wrapper.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "set-buffer" ]; then echo "set-buffer refused" >&2; exit 7; fi\n'
        f'exec {_TMUX} "$@"\n',
        encoding="utf-8",
    )
    wrapper.chmod(0o700)
    return wrapper


@contextmanager
def _session() -> Iterator[str]:
    """Yield a unique tmux session name and remove the session afterwards."""
    assert _TMUX is not None
    name = f"synapse-e2e-pending-{uuid.uuid4().hex[:12]}"
    try:
        yield name
    finally:
        subprocess.run([_TMUX, "kill-session", "-t", name], capture_output=True, check=False)


def _capture(session: str) -> str:
    assert _TMUX is not None
    return subprocess.run(
        [_TMUX, "capture-pane", "-t", session, "-p", "-J"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout


def _wait_children(pid: int) -> set[int]:
    """Return the live children of ``pid`` that run ``synapse wait``, bound or not.

    A thread or child can exit between listing and reading. Its ``/proc`` entry
    then raises ``FileNotFoundError`` or, for a process that is exiting,
    ``ProcessLookupError``. Either way it is no longer a live child, so it is
    skipped.
    """
    children: set[int] = set()
    for task in Path(f"/proc/{pid}/task").iterdir():
        try:
            listed = (task / "children").read_text().split()
        except (FileNotFoundError, ProcessLookupError):
            continue
        for child in listed:
            try:
                argv = Path(f"/proc/{child}/cmdline").read_bytes().split(b"\0")
            except (FileNotFoundError, ProcessLookupError):
                continue
            if b"wait" in argv and b"--name" in argv:
                children.add(int(child))
    return children


def _bound_to(child: int, parent: int) -> bool:
    argv = Path(f"/proc/{child}/cmdline").read_bytes().split(b"\0")
    return (
        b"--exit-with-parent" in argv
        and argv[argv.index(b"--exit-with-parent") + 1] == str(parent).encode()
    )


def _entry(registry: Path) -> dict[str, Any]:
    """Return the registry entry on disk."""
    return cast(dict[str, Any], json.loads(registry.read_text(encoding="utf-8")))


def _pending_bridge(
    tmp_path: Path, session: str, uri: str, provider: Path, *, tmux: str, queued: bool = True
) -> tuple[subprocess.Popen[str], Path]:
    """Start the pane, queue a wake unless told not to, and wait until its bridge is registered."""
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700, exist_ok=True)
    # The waits keep the lease of their name below the home folder.
    env = {"XDG_RUNTIME_DIR": str(runtime), "HOME": str(tmp_path)}
    common = [
        "--identity",
        _IDENTITY,
        "--session",
        session,
        "--cwd",
        str(tmp_path),
        "--agent-command",
        str(provider),
        "--submit-delay",
        "0",
        "--tmux-bin",
        tmux,
    ]
    started = run_cli("agent-tmux", "start", *common, env=env)
    assert started.ok(), started.output
    deadline = time.monotonic() + HANG_GUARD_SECONDS
    while "Allow Codex" not in _capture(session):
        assert time.monotonic() < deadline, "the chooser did not render"
        time.sleep(0.05)
    registry = runtime / "synapse-agent-tmux" / f"{_IDENTITY}.json"
    if queued:
        payload = _entry(registry)
        payload["pending_wake"] = True
        registry.write_text(json.dumps(payload), encoding="utf-8")
    bridge = subprocess.Popen(  # candidate CLI, test-only
        [
            sys.executable,
            "-u",
            "-m",
            "synapse_channel.cli",
            "agent-tmux",
            "wait",
            *common,
            "--uri",
            uri,
            "--pane-probe-interval",
            str(_INTERVAL),
            "--synapse-bin",
            str(Path(sys.executable).parent / "synapse"),
            "--max-wakes",
            "1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env=_candidate_environment(env),
    )
    deadline = time.monotonic() + HANG_GUARD_SECONDS
    while f"{_IDENTITY}-pane-rx" not in run_cli("who", uri=uri).stdout:
        if time.monotonic() > deadline or bridge.poll() is not None:
            _stop(bridge)
            raise AssertionError(f"pane bridge did not register: {bridge.communicate()[0]}")
        time.sleep(0.05)
    return bridge, registry


def _children_over(bridge: subprocess.Popen[str], seconds: float) -> set[int]:
    seen: set[int] = set()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        seen |= _wait_children(bridge.pid)
        time.sleep(0.02)
    return seen


def test_a_pending_wake_holds_one_wait_and_is_delivered_once_the_pane_is_safe(
    tmp_path: Path,
) -> None:
    """Many probe intervals, one bound wait; the wake lands once the pane is safe."""
    provider, ready, submissions = _gated_provider(tmp_path)
    assert _TMUX is not None
    with _session() as session, isolated_hub(tmp_path) as hub:
        bridge, registry = _pending_bridge(tmp_path, session, hub.uri, provider, tmux=_TMUX)
        try:
            seen = _children_over(bridge, 10 * _INTERVAL)
            assert len(seen) == 1, seen
            assert _bound_to(next(iter(seen)), bridge.pid)
            assert not submissions.exists()
            assert json.loads(registry.read_text(encoding="utf-8"))["pending_wake"] is True

            ready.touch()
            output, _ = bridge.communicate(timeout=HANG_GUARD_SECONDS)
            assert bridge.returncode == 0, output
            assert submissions.read_text(encoding="utf-8").splitlines() == [
                build_wake_prompt(_IDENTITY)
            ]
            assert json.loads(registry.read_text(encoding="utf-8"))["pending_wake"] is False
        finally:
            _release(bridge)


def test_a_new_wake_while_pending_restarts_the_wait_without_input(tmp_path: Path) -> None:
    """A message ends the pending wait; the bridge retries, stays queued, and waits again."""
    provider, _ready, submissions = _gated_provider(tmp_path)
    assert _TMUX is not None
    with _session() as session, isolated_hub(tmp_path) as hub:
        bridge, registry = _pending_bridge(tmp_path, session, hub.uri, provider, tmux=_TMUX)
        try:
            (first,) = _children_over(bridge, 3 * _INTERVAL)
            sent = run_cli(
                "send",
                *WAIT_FOR_THE_HUB,
                "another wake",
                "--name",
                "A",
                "--target",
                _IDENTITY,
                uri=hub.uri,
            )
            assert sent.ok(), sent.output
            deadline = time.monotonic() + HANG_GUARD_SECONDS
            while True:
                current = _wait_children(bridge.pid) - {first}
                if current:
                    break
                assert bridge.poll() is None, bridge.communicate()[0]
                assert time.monotonic() < deadline, "no new wait after the wake"
                time.sleep(0.02)
            (second,) = current
            assert _bound_to(second, bridge.pid)
            assert not submissions.exists()
            assert json.loads(registry.read_text(encoding="utf-8"))["pending_wake"] is True
        finally:
            _release(bridge)


def test_an_injection_failure_while_pending_stops_the_wait_and_ends_the_bridge(
    tmp_path: Path,
) -> None:
    """A refused tmux send during the long wait reaps the wait and becomes the exit code."""
    provider, ready, submissions = _gated_provider(tmp_path)
    tmux = _refusing_tmux(tmp_path)
    with _session() as session, isolated_hub(tmp_path) as hub:
        bridge, registry = _pending_bridge(tmp_path, session, hub.uri, provider, tmux=str(tmux))
        try:
            (child,) = _children_over(bridge, 3 * _INTERVAL)
            ready.touch()
            output, _ = bridge.communicate(timeout=HANG_GUARD_SECONDS)
            assert bridge.returncode == 7, output
            assert not Path(f"/proc/{child}").exists() or b"Z" in _state(child)
            assert not submissions.exists()
            assert json.loads(registry.read_text(encoding="utf-8"))["pending_wake"] is True
            deadline = time.monotonic() + 5
            while f"{_IDENTITY}-pane-rx" in run_cli("who", uri=hub.uri).stdout:
                assert time.monotonic() < deadline, "the pane receiver outlived the bridge"
                time.sleep(0.05)
        finally:
            _release(bridge)


def _state(pid: int) -> bytes:
    """Return the scheduler state letter of ``pid``, or ``Z`` once it is gone."""
    try:
        return Path(f"/proc/{pid}/stat").read_bytes().rsplit(b")", 1)[1].split()[0]
    except (FileNotFoundError, IndexError):
        return b"Z"


def _open_composer(config: AgentTmuxConfig, ready: Path) -> None:
    """Wait until the provider has actually drawn the idle composer."""
    snapshot = status(config)
    ready.touch()
    deadline = time.monotonic() + HANG_GUARD_SECONDS
    while snapshot.pane_state != "idle":
        assert time.monotonic() < deadline, snapshot.pane_state
        time.sleep(0.02)
        snapshot = status(config)


def test_pending_delivery_restarts_the_consecutive_failure_budget(tmp_path: Path) -> None:
    """A delivery between two refused connections must give the next wait a fresh retry."""
    provider, ready, submissions = _gated_provider(tmp_path)
    with _session() as session, socket.socket() as offline:
        offline.bind(("127.0.0.1", 0))
        config = AgentTmuxConfig(
            identity=_IDENTITY,
            session=session,
            cwd=tmp_path,
            agent_command=(str(provider),),
            synapse_bin=str(Path(sys.executable).parent / "synapse"),
            uri=f"ws://127.0.0.1:{offline.getsockname()[1]}",
            registry_dir=tmp_path / "registry",
            submit_delay=0.05,
        )
        assert start_session(config).started
        assert not inject_wake(config).injected
        assert status(config).pending_wake
        retries: list[tuple[bool, float]] = []

        def observe_delay(seconds: float) -> None:
            """Open the fixture after the first refusal and observe the next retry."""
            if seconds != config.submit_delay:
                retries.append((status(config).pending_wake, seconds))
                _open_composer(config, ready)
            time.sleep(seconds)

        code = wait_and_wake(
            config,
            max_wait_failures=2,
            sleeper=observe_delay,
            retry_base=0.125,
            retry_jitter=0,
        )
        assert code == 1
        assert submissions.read_text(encoding="utf-8").splitlines() == [
            build_wake_prompt(_IDENTITY)
        ]
        assert not status(config).pending_wake
        assert retries == [(True, 0.125), (False, 0.125)]


@pytest.mark.parametrize("pending", [True, False], ids=["pending-paste", "idle-probe"])
def test_silent_tmux_consumes_one_failure_without_submitting(tmp_path: Path, pending: bool) -> None:
    """Bound a real tmux command during pending delivery or after an idle wait timeout."""
    provider, ready, submissions = _gated_provider(tmp_path)
    blocked = "set-buffer" if pending else "has-session"
    attempted: list[str] = []

    def run(args: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        """Hold the targeted tmux command at a private barrier until its deadline."""
        if args[1] == blocked:
            attempted.append(blocked)
            barrier = [args[0], "wait-for", session, ";", *args[1:]]
            return subprocess.run(barrier, timeout=0.2, **kwargs)
        return subprocess.run(args, timeout=HANG_GUARD_SECONDS, **kwargs)

    with _session() as session, isolated_hub(tmp_path) as hub:
        config = AgentTmuxConfig(
            identity=_IDENTITY,
            session=session,
            cwd=tmp_path,
            agent_command=(str(provider),),
            synapse_bin=str(Path(sys.executable).parent / "synapse"),
            uri=hub.uri,
            registry_dir=tmp_path / "registry",
            pane_probe_interval=0.2,
        )
        assert start_session(config).started
        if pending:
            assert not inject_wake(config).injected
            assert status(config).pending_wake
        _open_composer(config, ready)
        assert wait_and_wake(config, runner=run, max_wait_failures=1, max_wakes=1) == 2
        assert attempted == [blocked]
        assert status(config).pending_wake is pending
        assert not submissions.exists()


# --- storage that takes no bytes ----------------------------------------------------

_BEGINS = (
    f"agent-tmux {_IDENTITY}: the registry entry cannot be written for now "
    "and is kept in memory: [Errno 27] File too large"
)
_OVER = f"agent-tmux {_IDENTITY}: the registry entry is written again"
_ENDS_UNWRITTEN = (
    f"agent-tmux {_IDENTITY}: this command ends before its registry entry could be written; "
    "no wake is lost"
)
_ENDS_WITH_THE_WAKE = (
    f"agent-tmux {_IDENTITY}: the queued wake ends with this command, because it could not be "
    "recorded; wake the pane again once the registry can be written"
)


def _send_a_message(uri: str) -> None:
    """Send the bridge's identity one message."""
    sent = run_cli(
        "send", *WAIT_FOR_THE_HUB, "wake up", "--name", "A", "--target", _IDENTITY, uri=uri
    )
    assert sent.ok(), sent.output


def _send_a_wake(bridge: subprocess.Popen[str], uri: str) -> None:
    """Send one message, and return once the bridge took it and holds a new wait."""
    former = _wait_children(bridge.pid)
    _send_a_message(uri)

    def later_waits() -> set[int]:
        assert bridge.poll() is None, bridge.communicate()[0]
        return _wait_children(bridge.pid) - former

    read_until(later_waits, bool)


def _stopped_after(bridge: subprocess.Popen[str], line: str) -> list[str]:
    """Stop the bridge as a service manager does, once it printed ``line``; return all its lines.

    The entry is on the disk a moment before the bridge says so.
    """
    assert bridge.stdout is not None
    pipe = bridge.stdout.fileno()
    printed = bytearray()

    def so_far() -> str:
        if select.select([pipe], [], [], 0)[0]:
            printed.extend(os.read(pipe, 65536))
        return printed.decode()

    read_until(so_far, lambda text: f"{line}\n" in text)
    bridge.terminate()
    rest = bridge.communicate(timeout=HANG_GUARD_SECONDS)[0]
    return (printed.decode() + rest).splitlines()


@requires_linux
def test_a_wake_taken_while_the_disk_is_full_reaches_the_registry_and_the_next_bridge(
    tmp_path: Path,
) -> None:
    """The bridge stays, writes the wake when there is room, and says each change once."""
    provider, ready, submissions = _gated_provider(tmp_path)
    assert _TMUX is not None
    with _session() as session, isolated_hub(tmp_path) as hub:
        bridge, registry = _pending_bridge(
            tmp_path, session, hub.uri, provider, tmux=_TMUX, queued=False
        )
        try:
            with no_room_for_files(bridge.pid):
                _send_a_wake(bridge, hub.uri)
                assert len(_children_over(bridge, 5 * _INTERVAL)) == 1  # several failed writes
                assert _entry(registry)["pending_wake"] is False
                # An attempt in progress has a file of its own; a failed one leaves none.
                read_until(
                    lambda: list(registry.parent.iterdir()), lambda found: found == [registry]
                )
            entry = read_until(lambda: _entry(registry), lambda found: found["pending_wake"])
            assert isinstance(entry["pending_since"], float)
            assert registry.stat().st_mode & 0o777 == 0o600
            lines = _stopped_after(bridge, _OVER)
            assert [line for line in lines if "registry" in line] == [_BEGINS, _OVER], lines
        finally:
            _release(bridge)
        after, _ = _pending_bridge(tmp_path, session, hub.uri, provider, tmux=_TMUX, queued=False)
        try:
            ready.touch()
            output, _ = after.communicate(timeout=HANG_GUARD_SECONDS)
            assert after.returncode == 0, output
        finally:
            _release(after)
    assert submissions.read_text(encoding="utf-8").splitlines() == [build_wake_prompt(_IDENTITY)]
    assert _entry(registry)["pending_wake"] is False


@requires_linux
def test_a_wake_is_typed_once_while_the_disk_stays_full(tmp_path: Path) -> None:
    """The paste that could not be recorded on disk is remembered and never repeated."""
    provider, ready, submissions = _gated_provider(tmp_path)
    assert _TMUX is not None
    with _session() as session, isolated_hub(tmp_path) as hub:
        bridge, registry = _pending_bridge(
            tmp_path, session, hub.uri, provider, tmux=_TMUX, queued=False
        )
        former = registry.read_bytes()
        try:
            with no_room_for_files(bridge.pid):
                _send_a_wake(bridge, hub.uri)
                ready.touch()
                output, _ = bridge.communicate(timeout=HANG_GUARD_SECONDS)
        finally:
            _release(bridge)
    assert bridge.returncode == 0, output
    assert submissions.read_text(encoding="utf-8").splitlines() == [build_wake_prompt(_IDENTITY)]
    told = [line for line in output.splitlines() if "registry" in line]
    assert told == [_BEGINS, _ENDS_UNWRITTEN], output
    assert registry.read_bytes() == former


@requires_linux
def test_a_bridge_ends_when_its_registry_is_refused_for_good(tmp_path: Path) -> None:
    """A folder in the place of the entry is no passing fault: one line names it, exit 2."""
    provider, _ready, submissions = _gated_provider(tmp_path)
    assert _TMUX is not None
    with _session() as session, isolated_hub(tmp_path) as hub:
        bridge, registry = _pending_bridge(
            tmp_path, session, hub.uri, provider, tmux=_TMUX, queued=False
        )
        try:
            registry.unlink()  # an idle bridge writes nothing
            registry.mkdir()
            _send_a_message(hub.uri)
            output, _ = bridge.communicate(timeout=HANG_GUARD_SECONDS)
        finally:
            _release(bridge)
    assert bridge.returncode == 2, output
    (line,) = output.splitlines()
    assert line.startswith("agent-tmux: [Errno 21] Is a directory: ") and str(registry) in line
    assert [file.name for file in registry.parent.iterdir()] == [registry.name]
    assert not submissions.exists()


_COMMAND_ON_A_FULL_DISK = """
import sys
from full_disk import no_room_for_files
from synapse_channel.cli import main
with no_room_for_files():
    code = main(sys.argv[1:])
raise SystemExit(code)
"""


def _on_a_full_disk(
    tmp_path: Path, verb: str, session: str, provider: Path
) -> subprocess.CompletedProcess[str]:
    """Run one ``agent-tmux`` command in a process of its own that can write no file."""
    target = ["--identity", _IDENTITY, "--session", session, "--cwd", str(tmp_path)]
    return subprocess.run(
        [sys.executable, "-c", _COMMAND_ON_A_FULL_DISK, "agent-tmux", verb, *target]
        + ["--agent-command", str(provider), "--submit-delay", "0.05"],
        capture_output=True,
        text=True,
        check=False,
        timeout=HANG_GUARD_SECONDS,
        env=_candidate_environment({"XDG_RUNTIME_DIR": str(tmp_path)}),
    )


@requires_linux
def test_the_one_shot_commands_say_what_a_full_disk_costs(tmp_path: Path) -> None:
    """A started session and a typed wake are successes; a wake that only ends is none."""
    provider, ready, submissions = _gated_provider(tmp_path)
    registry = tmp_path / "synapse-agent-tmux" / f"{_IDENTITY}.json"
    with _session() as first, _session() as session:
        # The first session's server must not inherit the limit of the command under test.
        other = AgentTmuxConfig("OTHER/seat", first, tmp_path, agent_command=(str(provider),))
        assert start_session(replace(other, registry_dir=tmp_path / "other")).started

        started = _on_a_full_disk(tmp_path, "start", session, provider)
        assert (started.returncode, started.stdout) == (0, "started\n"), started.stderr
        assert started.stderr.splitlines() == [_BEGINS, _ENDS_UNWRITTEN]
        assert list(registry.parent.iterdir()) == []

        read_until(lambda: _capture(session), lambda screen: "to run this command" in screen)
        queued = _on_a_full_disk(tmp_path, "wake", session, provider)
        assert queued.returncode == 1 and queued.stdout.startswith("wake queued: ")
        assert queued.stderr.splitlines() == [_BEGINS, _ENDS_WITH_THE_WAKE]

        config = replace(other, identity=_IDENTITY, session=session, registry_dir=registry.parent)
        assert not inject_wake(config).injected and _entry(registry)["pending_wake"] is True
        recorded = _on_a_full_disk(tmp_path, "wake", session, provider)
        assert recorded.returncode == 0, recorded.stderr  # the disk already has this wake
        assert recorded.stderr.splitlines() == [_BEGINS, _ENDS_UNWRITTEN]

        _open_composer(config, ready)
        typed = _on_a_full_disk(tmp_path, "wake", session, provider)
        assert typed.returncode == 0 and "consumption observed" in typed.stdout, typed.stderr
        assert typed.stderr.splitlines() == [_BEGINS, _ENDS_UNWRITTEN]
    assert submissions.read_text(encoding="utf-8").splitlines() == [build_wake_prompt(_IDENTITY)]


@requires_linux
@pytest.mark.parametrize(
    ("here", "elsewhere"),
    [(start_session, "wake"), (inject_wake, "start")],
    ids=["queued-elsewhere", "queued-here"],
)
def test_a_wake_queued_by_either_of_two_processes_outlives_the_full_disk(
    here: Callable[[AgentTmuxConfig], AgentTmuxWakeResult], elsewhere: str, tmp_path: Path
) -> None:
    """The entry one process still has to write never replaces a wake that another queued."""
    provider, _ready, submissions = _gated_provider(tmp_path)
    with _session() as session:
        config = AgentTmuxConfig(
            _IDENTITY,
            session,
            tmp_path,
            agent_command=(str(provider),),
            registry_dir=tmp_path / "synapse-agent-tmux",
        )
        registry = tmp_path / "synapse-agent-tmux" / f"{_IDENTITY}.json"
        assert start_session(config).started
        read_until(lambda: _capture(session), lambda screen: "to run this command" in screen)
        with no_room_for_files():
            assert here(config).returncode == 0
        assert _entry(registry)["pending_wake"] is False
        other = run_cli(
            *("agent-tmux", elsewhere, "--identity", _IDENTITY, "--session", session),
            *("--cwd", str(tmp_path), "--agent-command", str(provider)),
            env={"XDG_RUNTIME_DIR": str(tmp_path)},
        )
        assert other.ok(), other.output

        assert agent_tmux_registry.write_kept_entry(config)
        assert _entry(registry)["pending_wake"] is True
        assert status(config).pending_wake is True
    assert not submissions.exists()


def test_a_registry_in_the_wrong_place_is_refused_in_one_line(tmp_path: Path) -> None:
    """A file where the registry folder belongs names itself and ends the command."""
    provider, _ready, _submissions = _gated_provider(tmp_path)
    (tmp_path / "synapse-agent-tmux").write_text("no folder", encoding="utf-8")
    with _session() as session:
        refused = run_cli(
            *("agent-tmux", "start", "--identity", _IDENTITY, "--session", session),
            *("--cwd", str(tmp_path), "--agent-command", str(provider)),
            env={"XDG_RUNTIME_DIR": str(tmp_path)},
        )
    assert (refused.returncode, refused.stdout) == (2, ""), refused.output
    (line,) = refused.stderr.splitlines()
    assert line.startswith("agent-tmux: agent-tmux registry directory: cannot securely open ")
    assert "Not a directory" in line
