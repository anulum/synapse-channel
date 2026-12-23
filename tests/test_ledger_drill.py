# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the restore drill
"""The restore drill: each step must hold, the first that does not is named, nothing is left.

A fake host stands in for tmux, the seat holder and the ledger commands, so
every step can be made to fail. The real drill, with real processes, runs on
a host with ``synapse ledger drill``; it takes about a minute, because the
restore waits for the hub's grace like any restore.
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel import cli_ledger, ledger_drill
from synapse_channel.core import process_launch
from synapse_channel.ledger_drill import (
    IDENTITY,
    Drill,
    Result,
    free_port,
    port_open,
    run_drill,
    run_text,
    spawn_hub,
)
from synapse_channel.session_ledger import LedgerError, append_event

BOOT = "boot-drill"


@dataclass
class Hub:
    """The private hub's process: it ends when asked, or only when killed."""

    stubborn: bool = False
    calls: list[str] = field(default_factory=list)

    def terminate(self) -> None:
        self.calls.append("terminate")

    def kill(self) -> None:
        self.calls.append("kill")

    def wait(self, timeout: float | None = None) -> int:
        self.calls.append("wait")
        if self.stubborn and "kill" not in self.calls:
            raise process_launch.TimeoutExpired(["synapse"], timeout or 0)
        return 0


@dataclass
class Host:
    """Answers the drill's commands as a working host would, unless told to break a step."""

    tmp: Path
    breaks: set[str] = field(default_factory=set)
    alive: bool = False
    restored: bool = False
    snapshots: int = 0
    session_id: str = ""
    killed: list[tuple[int, int]] = field(default_factory=list)
    hub: Hub = field(default_factory=Hub)
    commands: list[list[str]] = field(default_factory=list)
    started: dict[str, Any] = field(default_factory=dict)
    now: float = 0.0

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def kill(self, pid: int, sig: int) -> None:
        if "kill" in self.breaks:
            raise OSError("no such process")
        self.killed.append((pid, sig))
        if "outlive" not in self.breaks:
            self.alive = False

    def spawn(self, args: list[str], *, env: Mapping[str, str], log: Path) -> Hub:
        assert args[1:4] == ["hub", "--host", "127.0.0.1"] and env["HOME"].endswith("/home")
        if "spawn" in self.breaks:
            raise FileNotFoundError(2, "No such file or directory", args[0])
        return self.hub

    def drill(self) -> Drill:
        return Drill(
            "/opt/bin/synapse",
            tmux_bin="/usr/bin/tmux",
            python="/usr/bin/python3",
            run=self.run,
            spawn=self.spawn,
            connect=lambda port: "hub" not in self.breaks and port == 4242,
            port=lambda: 4242,
            kill=self.kill,
            sleep=self.sleep,
            clock=self.clock,
        )

    def _done(self, args: list[str], code: int = 0, out: str = "") -> Any:
        return process_launch.CompletedProcess(args, code, out, "")

    def _ledger(self, env: Mapping[str, str]) -> Path:
        return Path(env["XDG_STATE_HOME"]) / "synapse" / "ledger"

    def _snapshot(self, args: list[str], env: Mapping[str, str]) -> Any:
        self.snapshots += 1
        ledger, row = self._ledger(env), f"{BOOT}:4243:7"
        if "empty" in self.breaks:  # a snapshot that wrote no ledger at all
            return self._done(args)
        if self.snapshots == 1:  # the host's own agents are in a snapshot too
            other = {"event": "start", "row_id": f"{BOOT}:99:9", "identity": "user/terminal-1"}
            append_event(other, directory=ledger, boot=BOOT)
        if self.snapshots == 1 and "record" not in self.breaks:
            start = {"event": "start", "row_id": row, "identity": IDENTITY, "launcher": "seat-hold"}
            observe = {"event": "observe", "row_id": row, "native_session_id": self.session_id}
            append_event(start, directory=ledger, boot=BOOT)
            append_event(observe, directory=ledger, boot=BOOT)
        if self.snapshots == 2 and "gone" not in self.breaks:
            end = {"event": "ended_unobserved", "row_id": row, "end_kind": "observed_gone"}
            append_event(end, directory=ledger, boot=BOOT)
        return self._done(args)

    def run(self, args: list[str], *, env: Mapping[str, str], timeout: float) -> Any:
        self.commands.append(args)
        word = args[1] if Path(args[0]).name == "tmux-drill" else " ".join(args[1:3])
        if word in self.breaks or f"raise {word}" in self.breaks:
            if f"raise {word}" in self.breaks:
                raise OSError(f"{word} is broken")
            return self._done(args, 1, "it went wrong\nthe last line says why\n")
        if word == "new-session":
            root = Path(env["HOME"]).parent
            self.started.update(
                env=dict(env),
                root=root,
                stub=(root / "bin" / "claude").read_text(encoding="utf-8"),
                wrapper=(root / "bin" / "tmux-drill").read_text(encoding="utf-8"),
                mode=root.stat().st_mode & 0o777,
            )
            self.session_id = args[args.index("--session-id") + 1]
            markers = Path(env["XDG_RUNTIME_DIR"]) / "synapse-seat-hold"
            markers.mkdir(exist_ok=True)
            (markers / "unreadable").mkdir()
            if "ready" not in self.breaks:
                (markers / "drill_seat.n1").write_text("ready drill/seat-seat n1\n")
            self.alive = True
            return self._done(args)
        if word == "ledger snapshot":
            return self._snapshot(args, env)
        if word == "list-panes":
            return self._done(args, 0, "" if "no-pane" in self.breaks else "4243\n")
        if word == "has-session":
            return self._done(args, 0 if self.alive else 1)
        if word == "ledger restore":
            self.restored = "not-started" not in self.breaks
            said = f"{IDENTITY}  started (0) new row x\n" if self.restored else "0 to start\n"
            return self._done(args, 0, said)
        if word == "capture-pane":
            shown = self.restored and "not-resumed" not in self.breaks
            return self._done(args, 0, f"RESUMED --resume {self.session_id}\n" if shown else "")
        if word == "display-message":  # only a running server can say its socket
            if not (self.alive or self.restored):
                return self._done(args, 1, "no server running\n")
            socket_file = self.tmp / ("synapse-drill-x" if "foreign" not in self.breaks else "x")
            socket_file.write_text("")
            return self._done(args, 0, f"{socket_file}\n")
        return self._done(args)  # kill-server


def _drill(tmp_path: Path, *breaks: str) -> tuple[Result, Host, list[str]]:
    host, lines = Host(tmp_path, set(breaks)), list[str]()
    base = tmp_path / "base"
    base.mkdir(exist_ok=True)
    result = run_drill(
        host.drill(), base=base, environ={"PATH": "/bin", "SYN_HOME": "/x"}, report=lines.append
    )
    assert list(base.iterdir()) == []  # its private directory is gone, pass or fail
    return result, host, lines


def test_a_drill_starts_cuts_and_restores_a_throwaway_seat(tmp_path: Path) -> None:
    result, host, lines = _drill(tmp_path)
    assert result.ok and result.step is None and result.reason == ""
    assert lines == [
        "drill: a private hub listens on ws://127.0.0.1:4242",
        "drill: the throwaway seat runs behind its holder",
        "drill: the snapshot recorded it with its session id",
        "drill: the seat was killed and recorded as gone",
        "drill: the restore started it again, resumed with its session id",
    ]
    assert host.killed == [(4243, 9)]
    start = host.commands[0]
    assert start[1:5] == ["new-session", "-d", "-s", "synapse-drill_seat"]
    assert start[-4:] == ["--", "claude", "--session-id", host.session_id]
    restore = [c for c in host.commands if c[1:3] == ["ledger", "restore"]][0]
    assert restore[3:6] == ["--execute", "--only", IDENTITY]
    assert host.commands[-1][1] == "kill-server"
    assert host.hub.calls == ["terminate", "wait"]
    assert not (tmp_path / "synapse-drill-x").exists()  # its tmux socket is removed
    assert result.as_dict() == {"ok": True, "seconds": result.seconds, "step": None, "reason": ""}


@pytest.mark.parametrize(
    ("breaks", "step", "reason"),
    [
        (("hub",), "hub", "did not start listening"),
        (("spawn",), "hub", "the hub could not start: [Errno 2]"),
        (("new-session",), "start", "new-session -d exited 1: the last line says why"),
        (("raise new-session",), "start", "tmux-drill could not run: new-session is broken"),
        (("ready",), "start", "did not report its agent started"),
        (("record",), "snapshot", "did not record the seat open"),
        (("empty",), "snapshot", "did not record the seat open"),
        (("ledger snapshot",), "snapshot", "ledger snapshot exited 1"),
        (("no-pane",), "cut", "could not be killed"),
        (("kill",), "cut", "could not be killed: no such process"),
        (("outlive",), "cut", "outlived its holder"),
        (("raise has-session",), "cut", "outlived its holder"),
        (("gone",), "cut", "did not record the killed seat as gone"),
        (("ledger restore",), "restore", "ledger restore exited 1"),
        (("not-started",), "restore", "did not start the seat"),
        (("not-resumed",), "restore", "was not resumed"),
        (("raise capture-pane",), "restore", "was not resumed"),
    ],
)
def test_the_first_step_that_fails_is_named_and_everything_is_ended(
    tmp_path: Path, breaks: tuple[str, ...], step: str, reason: str
) -> None:
    result, host, lines = _drill(tmp_path, *breaks)
    assert (result.ok, result.step) == (False, step)
    assert reason in result.reason
    assert lines[-1] == f"drill: failed at {step}: {result.reason}"
    # A hub that was started is stopped; the drill's tmux server is always ended.
    assert host.hub.calls[:2] == ([] if "spawn" in breaks else ["terminate", "wait"])
    assert host.commands[-1][1] == "kill-server"


def test_a_hub_that_will_not_stop_is_killed_and_a_foreign_socket_is_left(tmp_path: Path) -> None:
    host = Host(tmp_path, {"foreign"}, hub=Hub(stubborn=True))
    base = tmp_path / "base"
    base.mkdir()
    assert run_drill(host.drill(), base=base, environ={}, report=lambda _: None).ok
    assert host.hub.calls == ["terminate", "wait", "kill", "wait"]
    assert (tmp_path / "x").exists()  # not the drill's: never removed


@pytest.mark.parametrize("breaks", [("display-message",), ("raise display-message",)])
def test_a_tmux_that_cannot_say_its_socket_still_ends(
    tmp_path: Path, breaks: tuple[str, ...]
) -> None:
    result, host, _lines = _drill(tmp_path, *breaks)
    assert result.ok
    assert host.commands[-1][1] == "kill-server"


def test_the_socket_learnt_at_the_start_is_removed_when_the_server_is_gone(
    tmp_path: Path,
) -> None:
    result, host, _lines = _drill(tmp_path, "ledger restore")  # nothing runs after the cut
    assert result.step == "restore"
    asked = [c for c in host.commands if c[1] == "display-message"]
    assert len(asked) == 2  # at the start, and in vain at the end
    assert not (tmp_path / "synapse-drill-x").exists()


def test_a_drill_that_cannot_even_prepare_leaves_nothing(tmp_path: Path) -> None:
    host = Host(tmp_path)
    drill = host.drill()

    def no_port() -> int:
        raise OSError("no loopback")

    drill.port = no_port
    base = tmp_path / "base"
    base.mkdir()
    with pytest.raises(OSError, match="no loopback"):
        run_drill(drill, base=base, environ={}, report=lambda _: None)
    assert list(base.iterdir()) == [] and host.commands == []


def test_the_drill_runs_in_a_private_place_with_its_own_paths(tmp_path: Path) -> None:
    host = Host(tmp_path)
    environ = {"PATH": "/bin", "SYN_HOME": "/x", "TMUX": "/tmp/t,1,0", "LANG": "C.UTF-8"}
    base = tmp_path / "base"
    base.mkdir()
    run_drill(host.drill(), base=base, environ=environ, report=lambda _: None)
    seen = host.started
    env, root = seen["env"], seen["root"]
    assert "SYN_HOME" not in env and "TMUX" not in env and env["LANG"] == "C.UTF-8"
    assert env["XDG_STATE_HOME"] == str(root / "state")
    assert env["PATH"].split(":")[:3] == [str(root / "bin"), "/opt/bin", "/bin"]
    assert seen["stub"].startswith("#!/usr/bin/python3\n")
    assert "exec /usr/bin/tmux -L synapse-drill-" in seen["wrapper"]
    assert seen["mode"] == 0o700


# --- the real helpers ----------------------------------------------------------------------


def test_a_port_is_open_only_while_something_listens() -> None:
    port = free_port()
    assert not port_open(port)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        assert port_open(listener.getsockname()[1])


def test_the_real_runner_and_spawner_keep_output(tmp_path: Path) -> None:
    done = run_text(
        [sys.executable, "-c", "print('ok')"], env={"PATH": "/bin"}, timeout=HANG_GUARD_SECONDS
    )
    assert (done.returncode, done.stdout) == (0, "ok\n")
    log = tmp_path / "hub.log"
    process = spawn_hub([sys.executable, "-c", "print('listening')"], env={}, log=log)
    assert process.wait(timeout=HANG_GUARD_SECONDS) == 0
    assert log.read_text(encoding="utf-8") == "listening\n"


# --- the command ---------------------------------------------------------------------------


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    cli_ledger.add_parsers(parser.add_subparsers())
    return parser.parse_args(argv)


def test_the_command_needs_linux_and_both_executables(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.platform", "darwin")
    args = _parse(["ledger", "drill"])
    assert args.func(args) == cli_ledger.USAGE_EXIT_CODE
    assert "needs Linux" in capsys.readouterr().out
    monkeypatch.setattr("sys.platform", "linux")
    args = _parse(["ledger", "drill", "--tmux-bin", "no-such-tmux-anywhere"])
    assert args.func(args) == cli_ledger.USAGE_EXIT_CODE
    assert "no-such-tmux-anywhere is not an executable on PATH" in capsys.readouterr().out
    args = _parse(["ledger", "drill", "--synapse-bin", "no-such-synapse-anywhere"])
    assert args.func(args) == cli_ledger.USAGE_EXIT_CODE
    assert "no-such-synapse-anywhere is not" in capsys.readouterr().out


def _executables(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setattr("shutil.which", lambda name: f"/opt/bin/{name}")
    base = tmp_path / "tmp"
    base.mkdir()
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(base))


def test_a_temporary_directory_in_a_shared_tree_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _executables(tmp_path, monkeypatch)
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    args = _parse(["ledger", "drill"])
    assert args.func(args) == cli_ledger.USAGE_EXIT_CODE
    assert "lies in a git or coordination tree" in capsys.readouterr().out


@pytest.mark.parametrize("ok", [True, False])
def test_the_command_reports_and_records_each_drill(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    ok: bool,
) -> None:
    work = tmp_path / "w"
    work.mkdir()
    _executables(work, monkeypatch)
    ledger = tmp_path / "ledger"
    monkeypatch.setattr(cli_ledger, "ledger_dir", lambda: ledger)
    seen: dict[str, Any] = {}

    def fake(drill: Drill, **options: Any) -> Result:
        seen["drill"], seen["options"] = drill, options
        options["report"]("drill: a step")
        return Result(ok, 49.4, None if ok else "restore", "" if ok else "why")

    monkeypatch.setattr(ledger_drill, "run_drill", fake)
    args = _parse(["ledger", "drill"])
    assert args.func(args) == (0 if ok else 1)
    out = capsys.readouterr().out.splitlines()
    assert out == [
        "drill: a step",
        f"synapse ledger drill: {'passed' if ok else 'FAILED at restore'} in 49 s",
    ]
    assert (seen["drill"].synapse_bin, seen["drill"].tmux_bin) == (
        "/opt/bin/synapse",
        "/opt/bin/tmux",
    )
    (line,) = (ledger / "drills.jsonl").read_text(encoding="utf-8").splitlines()
    record = json.loads(line)
    assert (record["ok"], record["seconds"], record["host"]) == (ok, 49.4, socket.gethostname())


def test_a_result_that_cannot_be_recorded_is_said(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _executables(tmp_path, monkeypatch)

    def refused() -> Path:
        raise LedgerError("the session ledger would lie in a shared or versioned tree (/x)")

    monkeypatch.setattr(cli_ledger, "ledger_dir", refused)
    monkeypatch.setattr(ledger_drill, "run_drill", lambda drill, **_: Result(True, 1.0))
    args = _parse(["ledger", "drill"])
    assert args.func(args) == 0
    assert "the result was not recorded: the session ledger would lie" in capsys.readouterr().out
