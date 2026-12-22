# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the restore drill: a throwaway seat started, cut and restored
"""The restore drill: a throwaway seat is started, cut and restored, so the path is known to work.

A restore runs when a host has just lost its seats, which is the worst
moment to find it broken. ``synapse ledger drill`` runs it on purpose, with
every real part and nothing of the host's own:

1. A private directory is made (0700) for the drill's home, state, runtime,
   configuration and data, so its ledger, markers and machine key are its
   own. A private hub listens on a free loopback port, and a tmux wrapper
   uses a private socket with no user configuration.
2. A throwaway seat, ``drill/seat``, is started behind ``synapse seat-hold``
   in that tmux. Its agent is a stub named ``claude`` that prints its
   arguments and waits; it is given a fresh session id.
3. ``synapse ledger snapshot`` must record the seat with that id.
4. The seat holder is killed outright (``SIGKILL``), as a crash would; its
   agent ends with it. A second snapshot must record the row as gone.
5. ``synapse ledger restore --execute --only drill/seat`` must start it
   again, and the restored pane must show the stub resumed with that id.

Everything the drill started is ended and its directory removed, pass or
fail. A snapshot reads the whole host, so the drill's own ledger also lists
the host's other agents; it lies in the drill's private directory and is
removed with it. The restore waits for the hub's grace (45 s) and the host's
headroom as any restore does, so a drill takes about a minute.
"""

from __future__ import annotations

import contextlib
import os
import shlex
import shutil
import signal
import socket
import sys
import tempfile
import time
import uuid
from abc import abstractmethod
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from synapse_channel.core import process_launch
from synapse_channel.restore_plan import latest
from synapse_channel.session_ledger import Row, fold, read_events

IDENTITY = "drill/seat"
"""The throwaway seat's identity."""

SESSION = "synapse-drill_seat"
"""Its tmux session, the name a restore gives the identity."""

DROPPED = frozenset(
    {"SYN_HOME", "SYNAPSE_TOKEN", "TMUX", "TMUX_PANE", "SYN_IDENTITY", "SYN_PROJECT"}
)
"""Names the drill never passes on: they would tie it to the host's own seats."""

STUB = """#!{python}
import os
import sys
args = sys.argv[1:]
for flag in ("--session-id", "--resume"):
    if flag in args[:-1]:
        folder = os.path.join(os.environ["HOME"], ".claude", "projects", "drill")
        os.makedirs(folder, exist_ok=True)
        open(os.path.join(folder, args[args.index(flag) + 1] + ".jsonl"), "a").close()
print("RESUMED " + " ".join(args), flush=True)
for _line in sys.stdin:
    pass
"""
"""The throwaway agent: it keeps a transcript as Claude does, prints its arguments and waits."""

HUB_SECONDS = 20.0
SEAT_SECONDS = 60.0
CUT_SECONDS = 15.0
COMMAND_SECONDS = 60.0
RESTORE_SECONDS = 600.0
RESUMED_SECONDS = 30.0


class Runner(Protocol):
    """Runs one fixed argument vector with a timeout; its output kept as text."""

    @abstractmethod
    def __call__(
        self, args: list[str], *, env: Mapping[str, str], timeout: float
    ) -> process_launch.CompletedProcess[str]:
        """Run ``args`` and return the completed process."""


class Hub(Protocol):
    """The private hub's process."""

    def terminate(self) -> None:
        """Ask it to stop."""

    def kill(self) -> None:
        """Stop it outright."""

    def wait(self, timeout: float | None = None) -> Any:
        """Wait for it to end."""


def run_text(
    args: list[str], *, env: Mapping[str, str], timeout: float
) -> process_launch.CompletedProcess[str]:
    """Run one command of the drill and keep its output as text."""
    return process_launch.run(
        args,
        env=env,
        timeout=timeout,
        text=True,
        stdout=process_launch.PIPE,
        stderr=process_launch.STDOUT,
    )


def spawn_hub(args: list[str], *, env: Mapping[str, str], log: Path) -> Hub:
    """Start the private hub in its own session, its output to ``log``."""
    with log.open("ab") as output:
        return process_launch.spawn(
            args,
            env=env,
            stdout=output,
            stderr=process_launch.STDOUT,
            start_new_session=True,
        )


def port_open(port: int) -> bool:
    """Return whether something accepts connections on loopback ``port``."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def free_port() -> int:
    """Return a loopback port that was free a moment ago."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port: int = probe.getsockname()[1]
        return port


@dataclass
class Drill:
    """What a drill runs, and how; every part is replaceable in a test."""

    synapse_bin: str
    tmux_bin: str = "tmux"
    python: str = sys.executable
    run: Runner = run_text
    spawn: Callable[..., Hub] = spawn_hub
    connect: Callable[[int], bool] = port_open
    port: Callable[[], int] = free_port
    kill: Callable[[int, int], None] = os.kill
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic


@dataclass(frozen=True)
class Result:
    """How a drill ended: passed, or the step it failed at and why."""

    ok: bool
    seconds: float
    step: str | None = None
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        """Return the result as plain data."""
        return {
            "ok": self.ok,
            "seconds": round(self.seconds, 1),
            "step": self.step,
            "reason": self.reason,
        }


class Failed(Exception):
    """A step of the drill did not do what it must."""

    def __init__(self, step: str, reason: str) -> None:
        super().__init__(reason)
        self.step = step
        self.reason = reason


@dataclass(frozen=True)
class Layout:
    """The drill's private directory and what it put there."""

    root: Path
    env: Mapping[str, str]
    tmux: str
    uri: str
    session_id: str

    @property
    def ledger(self) -> Path:
        """The drill's own ledger."""
        return self.root / "state" / "synapse" / "ledger"

    @property
    def markers(self) -> Path:
        """Where its seat holder writes its markers."""
        return self.root / "runtime" / "synapse-seat-hold"


def prepare(root: Path, drill: Drill, environ: Mapping[str, str], port: int) -> Layout:
    """Make the drill's directories, its stub agent and its tmux wrapper; return its layout."""
    for name in ("home", "bin", "state", "config", "data", "runtime", "work"):
        (root / name).mkdir(mode=0o700)
    stub = root / "bin" / "claude"
    stub.write_text(STUB.format(python=drill.python), encoding="utf-8")
    stub.chmod(0o700)
    wrapper = root / "bin" / "tmux-drill"
    socket_name = f"synapse-drill-{root.name.rsplit('-', 1)[-1]}"
    wrapper.write_text(
        f'#!/bin/sh\nexec {shlex.quote(drill.tmux_bin)} -L {socket_name} -f /dev/null "$@"\n',
        encoding="utf-8",
    )
    wrapper.chmod(0o700)
    env = {name: value for name, value in environ.items() if name not in DROPPED}
    env.update(
        {
            "HOME": str(root / "home"),
            "XDG_STATE_HOME": str(root / "state"),
            "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_DATA_HOME": str(root / "data"),
            "XDG_RUNTIME_DIR": str(root / "runtime"),
            "PATH": os.pathsep.join(
                [str(root / "bin"), str(Path(drill.synapse_bin).parent), environ.get("PATH", "")]
            ),
        }
    )
    return Layout(root, env, str(wrapper), f"ws://127.0.0.1:{port}", str(uuid.uuid4()))


def _call(
    drill: Drill, layout: Layout, step: str, args: list[str], timeout: float = COMMAND_SECONDS
) -> str:
    """Run one command; its output, or a failure of ``step`` when it fails."""
    try:
        done = drill.run(args, env=layout.env, timeout=timeout)
    except (OSError, process_launch.SubprocessError) as exc:
        raise Failed(step, f"{Path(args[0]).name} could not run: {exc}") from exc
    if done.returncode != 0:
        tail = (done.stdout or "").strip().splitlines()[-1:] or [""]
        raise Failed(step, f"{' '.join(args[1:3])} exited {done.returncode}: {tail[0][:200]}")
    return done.stdout or ""


def _until(drill: Drill, seconds: float, check: Callable[[], bool]) -> bool:
    """Return whether ``check`` holds within ``seconds``, asking every half second."""
    deadline = drill.clock() + seconds
    while not check():
        if drill.clock() >= deadline:
            return False
        drill.sleep(0.5)
    return True


def _ready(layout: Layout) -> bool:
    """Return whether the seat holder says its agent has started."""
    for marker in layout.markers.glob("*"):
        with contextlib.suppress(OSError):
            if marker.read_text(encoding="utf-8").startswith("ready"):
                return True
    return False


def _seat_row(layout: Layout) -> Row | None:
    """Return the throwaway seat's last row in the drill's ledger."""
    if not layout.ledger.is_dir():
        return None
    found = None
    for row in fold(read_events(layout.ledger)).values():
        if row.start.get("identity") == IDENTITY:
            found = row
    return found


def _resumed(drill: Drill, layout: Layout) -> bool:
    """Return whether the restored pane shows the stub resumed with the seat's id."""
    try:
        shown = drill.run(
            [layout.tmux, "capture-pane", "-p", "-t", f"={SESSION}:"],
            env=layout.env,
            timeout=COMMAND_SECONDS,
        ).stdout
    except (OSError, process_launch.SubprocessError):
        return False
    return f"RESUMED --resume {layout.session_id}" in (shown or "")


def _gone(drill: Drill, layout: Layout) -> bool:
    """Return whether the seat's tmux session has ended."""
    try:
        return (
            drill.run(
                [layout.tmux, "has-session", "-t", f"={SESSION}"], env=layout.env, timeout=10
            ).returncode
            != 0
        )
    except (OSError, process_launch.SubprocessError):
        return False


def _socket(drill: Drill, layout: Layout) -> Path | None:
    """Return the socket of the drill's tmux server while it runs, or ``None``."""
    try:
        shown = drill.run(
            [layout.tmux, "display-message", "-p", "#{socket_path}"], env=layout.env, timeout=10
        )
    except (OSError, process_launch.SubprocessError):
        return None
    path = Path(shown.stdout.strip()) if shown.returncode == 0 else None
    # Only the drill's own socket is ever named for removal.
    return path if path is not None and path.name.startswith("synapse-drill-") else None


def _steps(
    drill: Drill, layout: Layout, report: Callable[[str], None], sockets: list[Path]
) -> None:
    """Run the drill's steps in order; raise :class:`Failed` at the first that fails."""
    synapse, tmux = drill.synapse_bin, layout.tmux
    seat = ["seat-hold", "--identity", IDENTITY, "--uri", layout.uri]
    agent = ["--", "claude", "--session-id", layout.session_id]
    work = str(layout.root / "work")
    _call(
        drill,
        layout,
        "start",
        [tmux, "new-session", "-d", "-s", SESSION, "-c", work, "--", synapse, *seat, *agent],
    )
    if not _until(drill, SEAT_SECONDS, lambda: _ready(layout)):
        raise Failed("start", "the seat holder did not report its agent started")
    # The server ends with its last session at the cut, and tmux leaves its socket
    # file; the path is asked for now, while the server can still say it.
    sockets.extend(path for path in [_socket(drill, layout)] if path is not None)
    report("drill: the throwaway seat runs behind its holder")
    _call(drill, layout, "snapshot", [synapse, "ledger", "snapshot", "--tmux-bin", tmux])
    row = _seat_row(layout)
    if row is None or not row.open or latest(row, "native_session_id") != layout.session_id:
        raise Failed("snapshot", "the snapshot did not record the seat open with its session id")
    report("drill: the snapshot recorded it with its session id")
    pane = _call(
        drill, layout, "cut", [tmux, "list-panes", "-t", f"={SESSION}:", "-F", "#{pane_pid}"]
    )
    try:
        drill.kill(int(pane.split()[0]), signal.SIGKILL)
    except (ValueError, IndexError, OSError) as exc:
        raise Failed("cut", f"the seat holder could not be killed: {exc}") from exc
    if not _until(drill, CUT_SECONDS, lambda: _gone(drill, layout)):
        raise Failed("cut", "the seat's tmux session outlived its holder")
    _call(drill, layout, "cut", [synapse, "ledger", "snapshot", "--tmux-bin", tmux])
    row = _seat_row(layout)
    if row is None or row.open or (row.end or {}).get("end_kind") != "observed_gone":
        raise Failed("cut", "the snapshot did not record the killed seat as gone")
    report("drill: the seat was killed and recorded as gone")
    restored = _call(
        drill,
        layout,
        "restore",
        [
            synapse,
            "ledger",
            "restore",
            "--execute",
            "--only",
            IDENTITY,
            "--tmux-bin",
            tmux,
            "--uri",
            layout.uri,
            "--synapse-bin",
            synapse,
        ],
        RESTORE_SECONDS,
    )
    if f"{IDENTITY}  started" not in restored:
        raise Failed("restore", "the restore did not start the seat")
    if not _until(drill, RESUMED_SECONDS, lambda: _resumed(drill, layout)):
        raise Failed("restore", "the restored agent was not resumed with the seat's session id")
    report("drill: the restore started it again, resumed with its session id")


def _end(drill: Drill, layout: Layout | None, hub: Hub | None, sockets: list[Path]) -> None:
    """End the drill's tmux server and hub, and remove its socket; nothing of the host's."""
    if layout is not None:
        sockets.extend(path for path in [_socket(drill, layout)] if path is not None)
        with contextlib.suppress(OSError, process_launch.SubprocessError):
            drill.run([layout.tmux, "kill-server"], env=layout.env, timeout=10)
        for path in set(sockets):
            with contextlib.suppress(OSError):
                path.unlink(missing_ok=True)
    if hub is not None:
        hub.terminate()
        try:
            hub.wait(timeout=10)
        except process_launch.TimeoutExpired:
            hub.kill()
            hub.wait(timeout=10)


def run_drill(
    drill: Drill,
    *,
    base: Path,
    environ: Mapping[str, str],
    report: Callable[[str], None],
) -> Result:
    """Run one drill in a private directory under ``base``; it is removed, pass or fail.

    Parameters
    ----------
    drill : Drill
        What runs the drill's commands.
    base : Path
        Where its private directory is made; never inside a git or coordination tree.
    environ : Mapping[str, str]
        The environment the drill starts from; its own paths replace the host's.
    report : Callable[[str], None]
        Receives one line per step passed.

    Returns
    -------
    Result
        Whether it passed, how long it took, and the step it failed at and why.
    """
    started = drill.clock()
    root = Path(tempfile.mkdtemp(prefix="synapse-drill-", dir=base))
    layout: Layout | None = None
    hub: Hub | None = None
    sockets: list[Path] = []
    try:
        port = drill.port()
        layout = prepare(root, drill, environ, port)
        try:
            hub = drill.spawn(
                [drill.synapse_bin, "hub", "--host", "127.0.0.1", "--port", str(port)],
                env=layout.env,
                log=root / "hub.log",
            )
        except OSError as exc:
            raise Failed("hub", f"the hub could not start: {exc}") from exc
        if not _until(drill, HUB_SECONDS, lambda: drill.connect(port)):
            raise Failed("hub", "the drill's private hub did not start listening")
        report(f"drill: a private hub listens on {layout.uri}")
        _steps(drill, layout, report, sockets)
        return Result(True, drill.clock() - started)
    except Failed as exc:
        report(f"drill: failed at {exc.step}: {exc.reason}")
        return Result(False, drill.clock() - started, exc.step, exc.reason)
    finally:
        _end(drill, layout, hub, sockets)
        shutil.rmtree(root, ignore_errors=True)
