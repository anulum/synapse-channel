# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for applying the label and status lines to a tmux session
"""Label and status lines on a real tmux server the test owns.

``tmux_bin`` is a wrapper that runs ``tmux -L synapse-test-<id> -f /dev/null``:
a private socket and no user configuration. The user's tmux server is never
asked or changed. Where a client is needed, tmux is attached to a
pseudo-terminal the test opens.
"""

from __future__ import annotations

import fcntl
import json
import os
import pty
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from cli_e2e_helpers import run_cli
from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.cli import main as cli_main
from synapse_channel.core.protocol import MAX_DOCUMENT_DEPTH
from synapse_channel.terminal_label import NOT_DECLARED, TerminalDetails
from synapse_channel.terminal_label_tmux import (
    DETAILS_OPTION,
    SAVED_OPTION,
    TITLE_OWNER_OPTION,
    TITLE_WRITTEN_OPTION,
    LabelResult,
    OwnSessionError,
    apply,
    enabled,
    hand_owns_title,
    label_hook_log,
    own_session,
    refresh_hook,
    refresh_script,
    restore,
    stored_details,
    title_writes,
)

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("tmux") is None,
    reason="needs tmux and a pseudo-terminal on Linux",
)

_GROUP = "AGENTIC-COORDINATION-ASSURANCE-AND-CONTINUITY-SYSTEMS"
_DETAILS = TerminalDetails(
    group=_GROUP,
    abbreviation="ACAACS",
    project="SYNAPSE-CHANNEL",
    focus="terminal labels",
    vendor="claude",
    model="claude-opus-5-5",
    seat="SYNAPSE-CHANNEL/claude-7f3a",
    session_name="anulum-ff",
    native_session="d2b65cca-a4a8-481d-b1bb-9e1348d67e0e",
    terminal_identity="user/terminal-1485372",
)
_NO_REFRESH = ["true"]
_NESTED_NOTE = "[" * (MAX_DOCUMENT_DEPTH - 1) + '"note"' + "]" * (MAX_DOCUMENT_DEPTH - 1)


def test_the_refresh_hook_prints_nothing_and_keeps_errors(tmp_path: Path) -> None:
    """The hook text discards success output and appends errors to the log."""
    log = tmp_path / "synapse" / "label-hook.log"
    body = refresh_script(["synapse", "label", "--refresh"], log)
    hook = refresh_hook(["true"], log)

    assert body.startswith("{") and body.endswith(">/dev/null 2>&1 || true")
    assert ">/dev/null 2>>" in body
    assert hook.startswith("run-shell -b ") and "sh -c " in hook
    assert not (log.parent / "label-refresh.sh").exists()
    assert label_hook_log({"XDG_STATE_HOME": str(tmp_path)}) == log
    assert label_hook_log({"HOME": str(tmp_path)}) == (
        tmp_path / ".local" / "state" / "synapse" / "label-hook.log"
    )


class Server:
    """A private tmux server and the clients one test attaches to it."""

    def __init__(self, workdir: Path) -> None:
        self.socket = f"synapse-test-{uuid.uuid4().hex[:10]}"
        self.workdir = workdir
        wrapper = workdir / "tmux-private"
        wrapper.write_text(
            f'#!/bin/sh\nexec env -u TMUX tmux -L {self.socket} -f /dev/null "$@"\n',
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
        self.tmux_bin = str(wrapper)
        self.clients: list[tuple[subprocess.Popen[bytes], int]] = []

    def tmux(self, *args: str) -> str:
        done = subprocess.run(
            [self.tmux_bin, *args], cwd=self.workdir, capture_output=True, text=True, check=False
        )
        assert done.returncode == 0, (args, done.stderr)
        return done.stdout

    def session(self, name: str, width: int = 125) -> str:
        self.tmux("new-session", "-d", "-s", name, "-x", str(width), "-y", "40", "sleep", "600")
        return name

    def options(self, name: str) -> str:
        return self.tmux("show-options", "-t", f"={name}:")

    def option(self, name: str, option: str) -> str:
        return self.tmux("show-options", "-v", "-t", f"={name}:", option).rstrip("\n")

    def attach(self, name: str, width: int) -> int:
        """Attach a real client on a pseudo-terminal of ``width`` columns."""
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, width, 0, 0))
        environment = {k: v for k, v in os.environ.items() if k != "TMUX"}
        environment["TERM"] = "xterm-256color"
        client = subprocess.Popen(
            [self.tmux_bin, "attach-session", "-t", f"={name}:"],
            stdin=slave,
            stdout=slave,
            stderr=slave,
            env=environment,
            start_new_session=True,
        )
        os.close(slave)
        threading.Thread(target=self._drain, args=(master,), daemon=True).start()
        self.clients.append((client, master))
        deadline = time.monotonic() + HANG_GUARD_SECONDS
        while time.monotonic() < deadline:
            if self.tmux("list-clients", "-t", f"={name}:", "-F", "#{client_width}").strip():
                return master
            time.sleep(0.1)
        raise AssertionError("the client did not attach")

    @staticmethod
    def _drain(master: int) -> None:
        try:
            while os.read(master, 65536):
                pass
        except OSError:
            return

    def resize(self, master: int, width: int) -> None:
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 40, width, 0, 0))
        for client, descriptor in self.clients:
            if descriptor == master:
                os.kill(client.pid, signal.SIGWINCH)

    def close(self) -> None:
        subprocess.run([self.tmux_bin, "kill-server"], capture_output=True, check=False)
        for client, master in self.clients:
            client.wait(timeout=HANG_GUARD_SECONDS)
            os.close(master)
        socket_dir = Path(os.environ.get("TMUX_TMPDIR", "/tmp")) / f"tmux-{os.getuid()}"
        (socket_dir / self.socket).unlink(missing_ok=True)


@pytest.fixture
def server(tmp_path: Path) -> Iterator[Server]:
    owned = Server(tmp_path)
    try:
        yield owned
    finally:
        owned.close()


def _apply(
    server: Server,
    name: str,
    details: TerminalDetails = _DETAILS,
    *,
    keep_hand_title: bool = False,
) -> LabelResult:
    return apply(
        server.tmux_bin,
        name,
        details,
        runner=subprocess.run,
        refresh_command=_NO_REFRESH,
        keep_hand_title=keep_hand_title,
    )


def test_a_refresh_keeps_a_title_the_operator_set(server: Server) -> None:
    """A later refresh records the operator and does not write over that title."""
    name = server.session("work")
    assert _apply(server, name).applied
    assert server.option(name, TITLE_OWNER_OPTION) == _DETAILS.seat
    server.tmux("set-option", "-t", f"={name}:", "set-titles-string", "mine")

    kept = _apply(server, name, keep_hand_title=True)

    assert kept.applied and kept.label == "mine"
    assert server.option(name, "set-titles-string") == "mine"
    assert server.option(name, TITLE_OWNER_OPTION) == "operator"
    again = _apply(server, name, replace(_DETAILS, focus="other work"), keep_hand_title=True)
    assert again.label == "mine"
    assert server.option(name, "set-titles-string") == "mine"


def test_an_explicit_label_replaces_a_hand_set_title(server: Server) -> None:
    name = server.session("work")
    _apply(server, name)
    server.tmux("set-option", "-t", f"={name}:", "set-titles-string", "mine")
    _apply(server, name, keep_hand_title=True)

    replaced = _apply(server, name)

    assert replaced.label == "ACAACS · SYNAPSE-CHANNEL · claude"
    assert server.option(name, "set-titles-string") == replaced.label
    assert server.option(name, TITLE_OWNER_OPTION) == _DETAILS.seat
    assert server.option(name, TITLE_WRITTEN_OPTION) == replaced.label


def test_a_refresh_rewrites_a_title_this_command_wrote(server: Server) -> None:
    """A new label is written when the current title is the one synapse recorded."""
    name = server.session("work")
    _apply(server, name)
    changed = replace(_DETAILS, project=_GROUP)
    refreshed = _apply(server, name, changed, keep_hand_title=True)

    assert refreshed.label == "ACAACS · claude"
    assert server.option(name, "set-titles-string") == "ACAACS · claude"
    assert server.option(name, TITLE_OWNER_OPTION) == _DETAILS.seat
    assert server.option(name, TITLE_WRITTEN_OPTION) == "ACAACS · claude"


def test_restore_clears_both_title_markers(server: Server) -> None:
    name = server.session("work")
    _apply(server, name)
    assert restore(server.tmux_bin, name, runner=subprocess.run).applied
    listed = server.options(name)
    assert TITLE_OWNER_OPTION not in listed
    assert TITLE_WRITTEN_OPTION not in listed


def test_a_changed_label_is_not_treated_as_hand_set() -> None:
    """The recorded title, not the newly computed one, decides ownership."""
    old = "ACAACS · AGENTIC-COORDINATION-ASSURANCE-AND-CONTINUITY-SYSTEMS · claude"
    shown, options = title_writes(
        keep=True,
        owner="PROJECT/worker-a",
        current=old,
        written=old,
        label="ACAACS · claude",
        seat="PROJECT/worker-a",
    )
    assert shown == "ACAACS · claude"
    assert (TITLE_OWNER_OPTION, "operator") not in options
    assert (TITLE_WRITTEN_OPTION, "ACAACS · claude") in options
    assert hand_owns_title(keep=True, owner="PROJECT/worker-a", current=old, written=None) is False


@pytest.mark.parametrize(
    ("keep", "owner", "current", "written", "expected"),
    [
        (False, "operator", "mine", "old", False),
        (True, "operator", "mine", "old", True),
        (True, None, "tmux", None, False),
        (
            True,
            "SYNAPSE-CHANNEL/claude-7f3a",
            "ACAACS · SYNAPSE-CHANNEL · claude",
            "ACAACS · SYNAPSE-CHANNEL · claude",
            False,
        ),
        (
            True,
            "SYNAPSE-CHANNEL/claude-7f3a",
            "mine",
            "ACAACS · SYNAPSE-CHANNEL · claude",
            True,
        ),
    ],
)
def test_hand_owns_title(
    keep: bool, owner: str | None, current: str, written: str | None, expected: bool
) -> None:
    assert hand_owns_title(keep=keep, owner=owner, current=current, written=written) is expected


def test_apply_sets_only_the_named_session_and_no_global_option(server: Server) -> None:
    mine = server.session("work")
    other = server.session("work-two")
    before_other = server.options(other)
    before_global = server.tmux("show-options", "-g")

    result = _apply(server, mine)

    assert result.applied and result.label == "ACAACS · SYNAPSE-CHANNEL · claude"
    assert result.detail == "label and 3 status line(s) set"
    assert server.option(mine, "set-titles") == "on"
    assert server.option(mine, "set-titles-string") == "ACAACS · SYNAPSE-CHANNEL · claude"
    assert server.option(mine, "status") == "3"
    assert [server.option(mine, f"status-format[{i}]") for i in range(3)] == [
        "#[align=left]" + line for line in result.lines
    ]
    assert stored_details(server.tmux_bin, mine, runner=subprocess.run) == _DETAILS
    assert server.options(other) == before_other
    assert server.tmux("show-options", "-g") == before_global
    assert stored_details(server.tmux_bin, other, runner=subprocess.run) == TerminalDetails()


@pytest.mark.parametrize(("width", "lines"), [(60, 5), (125, 3), (240, 2)])
def test_the_window_width_decides_the_number_of_status_lines(
    server: Server, width: int, lines: int
) -> None:
    name = server.session("work", width)

    result = _apply(server, name)

    assert len(result.lines) == lines
    assert server.option(name, "status") == str(lines)
    assert all(len(line) <= width - 2 for line in result.lines)
    assert server.option(name, f"status-format[{lines - 1}]") != ""
    assert f"\nstatus-format[{lines}] " not in server.options(name)


def test_one_line_turns_the_status_on_and_clears_lines_left_from_before(server: Server) -> None:
    name = server.session("work", 240)
    _apply(server, name)
    assert server.option(name, "status") == "2"

    result = _apply(server, name, TerminalDetails(seat="s"))

    assert len(result.lines) == 1 and server.option(name, "status") == "on"
    assert "\nstatus-format[1] " not in server.options(name)


def test_a_name_that_is_only_a_prefix_of_a_session_reaches_no_session(server: Server) -> None:
    longer = server.session("work-two")
    before = server.options(longer)

    result = _apply(server, "work")

    assert not result.applied and result.detail == "no tmux session named 'work'"
    assert server.options(longer) == before
    assert not restore(server.tmux_bin, "work", runner=subprocess.run).applied


def test_hostile_text_is_displayed_and_never_run(server: Server) -> None:
    marker = server.workdir / "ran"
    hostile = "#(touch ran) #[fg=red]red \x1b]0;evil\x07 #{session_name}"
    name = server.session("work", 200)
    details = replace(_DETAILS, focus=hostile, seat=hostile, vendor=hostile)

    result = _apply(server, name, details)
    server.attach(name, 200)
    time.sleep(1.5)

    assert result.applied and not marker.exists()
    stored = server.option(name, "status-format[0]") + server.option(name, "status-format[1]")
    assert "##(touch ran)" in stored and "##[fg=red]red" in stored
    assert "\x1b" not in stored and "\x07" not in stored
    assert "##{session_name}" in stored
    assert server.option(name, "set-titles-string").startswith(
        "ACAACS · SYNAPSE-CHANNEL · ##(touch "
    )
    # What tmux draws: the text itself, with nothing expanded.
    drawn = "".join(
        server.tmux("display-message", "-p", "-t", f"={name}:", f"#{{E:status-format[{index}]}}")
        for index in range(len(result.lines))
    )
    assert "#(touch ran)" in drawn and "#{session_name}" in drawn
    assert not marker.exists()


def test_restore_puts_back_exactly_what_the_session_had(server: Server) -> None:
    name = server.session("work")
    server.tmux("set-option", "-t", f"={name}:", "status-format[0]", "my own line")
    server.tmux("set-option", "-t", f"={name}:", "set-titles-string", "mine")
    before = server.options(name)

    _apply(server, name)
    saved = json.loads(server.option(name, SAVED_OPTION))
    _apply(server, name, replace(_DETAILS, focus="second"))

    # A second apply keeps the first snapshot; it does not save the labelled state.
    assert json.loads(server.option(name, SAVED_OPTION)) == saved
    assert saved["status-format[0]"] == "my own line" and saved["status"] is None
    assert server.tmux("show-hooks", "-t", f"={name}:").count("run-shell") == 2

    result = restore(server.tmux_bin, name, runner=subprocess.run)

    assert result.applied
    assert server.options(name) == before
    assert server.tmux("show-hooks", "-t", f"={name}:").strip() == ""
    again = restore(server.tmux_bin, name, runner=subprocess.run)
    assert not again.applied and again.detail == "nothing was saved for this session"


def test_unreadable_saved_options_change_nothing(server: Server) -> None:
    name = server.session("work")
    for text in ("{", "[]"):
        server.tmux("set-option", "-t", f"={name}:", SAVED_OPTION, text)
        before = server.options(name)

        result = restore(server.tmux_bin, name, runner=subprocess.run)

        assert not result.applied and "unreadable" in result.detail
        assert server.options(name) == before


def test_a_resize_of_the_client_lays_the_lines_out_again(server: Server) -> None:
    name = server.session("work it's", 125)
    master = server.attach(name, 125)
    refresh = [
        sys.executable,
        "-m",
        "synapse_channel.cli",
        "label",
        "--refresh",
        f"--session={name}",
        f"--tmux-bin={server.tmux_bin}",
    ]
    result = apply(server.tmux_bin, name, _DETAILS, runner=subprocess.run, refresh_command=refresh)
    assert result.applied and server.option(name, "status") == "3"

    server.resize(master, 60)

    deadline = time.monotonic() + HANG_GUARD_SECONDS
    while time.monotonic() < deadline and server.option(name, "status") != "5":
        time.sleep(0.2)
    assert server.option(name, "status") == "5"
    assert stored_details(server.tmux_bin, name, runner=subprocess.run) == _DETAILS


def test_a_refresh_that_prints_leaves_the_active_pane_out_of_view_mode(
    server: Server, tmp_path: Path
) -> None:
    # tmux shows what a run-shell -b command prints in view mode over the
    # active pane. The refresh prints on success, so the hook must discard it.
    name = server.session("quiet", 125)
    master = server.attach(name, 125)
    marker = tmp_path / "refreshed"
    script = (
        "import pathlib, sys; print('label and 3 status line(s) set');"
        " print('a warning', file=sys.stderr); pathlib.Path(sys.argv[1]).touch()"
    )
    refresh = [sys.executable, "-c", script, str(marker)]
    log = tmp_path / "hook.log"
    assert apply(
        server.tmux_bin,
        name,
        _DETAILS,
        runner=subprocess.run,
        refresh_command=refresh,
        hook_log=log,
    ).applied
    hook_text = server.tmux("show-hooks", "-t", f"={name}:")
    assert "sh -c " in hook_text
    assert "label-refresh.sh" not in hook_text
    assert not (log.parent / "label-refresh.sh").exists()

    server.resize(master, 90)

    deadline = time.monotonic() + HANG_GUARD_SECONDS
    while time.monotonic() < deadline and not marker.exists():
        time.sleep(0.2)
    assert marker.exists()
    time.sleep(1.0)
    in_mode = server.tmux("display-message", "-p", "-t", f"={name}:", "#{pane_in_mode}")
    assert in_mode.strip() == "0"
    recorded = log.read_text(encoding="utf-8")
    assert "a warning" in recorded
    assert "label and 3 status line(s) set" not in recorded


def test_each_session_keeps_its_own_refresh_and_writes_no_script(
    server: Server, tmp_path: Path
) -> None:
    """A resize of the first session runs only the command stored on that session."""
    first = server.session("one", 125)
    second = server.session("two", 125)
    master = server.attach(first, 125)
    own = tmp_path / "own"
    other = tmp_path / "other"
    log = tmp_path / "hook.log"
    code = "import pathlib, sys; pathlib.Path(sys.argv[1]).touch()"

    def command(path: Path) -> list[str]:
        return [sys.executable, "-c", code, str(path)]

    assert apply(
        server.tmux_bin,
        first,
        _DETAILS,
        runner=subprocess.run,
        refresh_command=command(own),
        hook_log=log,
    ).applied
    assert apply(
        server.tmux_bin,
        second,
        _DETAILS,
        runner=subprocess.run,
        refresh_command=command(other),
        hook_log=log,
    ).applied
    assert not list(tmp_path.rglob("*.sh"))
    first_hook = server.tmux("show-hooks", "-t", f"={first}:")
    second_hook = server.tmux("show-hooks", "-t", f"={second}:")
    assert str(own) in first_hook and str(other) not in first_hook
    assert str(other) in second_hook

    server.resize(master, 90)
    deadline = time.monotonic() + HANG_GUARD_SECONDS
    while time.monotonic() < deadline and not own.exists():
        time.sleep(0.2)
    assert own.exists()
    time.sleep(0.5)
    assert not other.exists()


def test_an_uncreatable_log_does_not_cover_the_pane(server: Server, tmp_path: Path) -> None:
    """A redirect the shell cannot open stays off the pane."""
    name = server.session("blocked", 125)
    master = server.attach(name, 125)
    blocker = tmp_path / "blocker"
    blocker.write_text("not a directory", encoding="utf-8")
    log = blocker / "synapse" / "label-hook.log"
    script = "import sys; print('label and 3 status line(s) set'); print('boom', file=sys.stderr)"
    before = set(Path(tempfile.gettempdir()).glob("synapse-label-*.sh"))
    assert apply(
        server.tmux_bin,
        name,
        _DETAILS,
        runner=subprocess.run,
        refresh_command=[sys.executable, "-c", script],
        hook_log=log,
    ).applied
    assert set(Path(tempfile.gettempdir()).glob("synapse-label-*.sh")) == before

    server.resize(master, 90)
    time.sleep(1.0)
    in_mode = server.tmux("display-message", "-p", "-t", f"={name}:", "#{pane_in_mode}")
    assert in_mode.strip() == "0"


def test_the_hook_log_rotates_past_256_kib(tmp_path: Path) -> None:
    """One generation is kept, and the new log holds only the new error."""
    log = tmp_path / "label-hook.log"
    log.write_bytes(b"old\n" + b"x" * (256 * 1024))
    body = refresh_script(
        [sys.executable, "-c", "import sys; print('new-error', file=sys.stderr)"],
        log,
    )
    completed = subprocess.run(["sh", "-c", body], capture_output=True, text=True, check=False)

    assert completed.returncode == 0
    assert completed.stdout == "" and completed.stderr == ""
    assert (tmp_path / "label-hook.log.1").read_bytes().startswith(b"old\n")
    assert log.read_text(encoding="utf-8") == "new-error\n"


def test_the_hook_passes_format_characters_on_without_expanding_them(
    server: Server, tmp_path: Path
) -> None:
    # tmux expands formats in the argument of run-shell. A session name or a
    # path with a format in it must reach the refresh command as it is.
    name = server.session("lab", 125)
    master = server.attach(name, 125)
    record = tmp_path / "argv.json"
    hostile = "#{session_name} #(touch %s)" % (tmp_path / "ran")
    script = (
        "import json, pathlib, sys; part = pathlib.Path(sys.argv[1] + '.part'); "
        "part.write_text(json.dumps(sys.argv[1:])); part.replace(sys.argv[1])"
    )
    refresh = [sys.executable, "-c", script, str(record), hostile, "it's"]
    assert apply(
        server.tmux_bin, name, _DETAILS, runner=subprocess.run, refresh_command=refresh
    ).applied

    server.resize(master, 90)

    deadline = time.monotonic() + HANG_GUARD_SECONDS
    while time.monotonic() < deadline and not record.exists():
        time.sleep(0.2)
    time.sleep(0.5)
    assert json.loads(record.read_text(encoding="utf-8")) == [str(record), hostile, "it's"]
    assert not (tmp_path / "ran").exists()


def test_the_smallest_attached_client_decides_the_width(server: Server) -> None:
    name = server.session("work", 240)
    server.attach(name, 240)
    server.attach(name, 70)

    result = _apply(server, name)

    assert all(len(line) <= 68 for line in result.lines) and len(result.lines) == 5


def test_the_opt_out_leaves_the_session_alone(server: Server) -> None:
    name = server.session("work")
    before = server.options(name)

    result = apply(
        server.tmux_bin,
        name,
        _DETAILS,
        runner=subprocess.run,
        refresh_command=_NO_REFRESH,
        environ={"SYNAPSE_TERMINAL_LABEL": " OFF "},
    )

    assert not result.applied and result.detail == "disabled by SYNAPSE_TERMINAL_LABEL=off"
    assert server.options(name) == before
    assert enabled({}) and enabled({"SYNAPSE_TERMINAL_LABEL": "on"})


def test_the_own_session_is_read_through_the_callers_own_pane(server: Server) -> None:
    """The session comes from the caller's own pane, never from tmux's most recent one."""
    mine = server.session("mine")
    server.session("newer")
    pane = server.tmux("display-message", "-p", "-t", f"={mine}:", "#{pane_id}").strip()

    assert own_session(server.tmux_bin, runner=subprocess.run, environ={}) is None
    assert (
        own_session(
            server.tmux_bin, runner=subprocess.run, environ={"TMUX": "x", "TMUX_PANE": pane}
        )
        == mine
    )


@pytest.mark.parametrize(
    "environ",
    [
        {"TMUX": "x"},
        {"TMUX": "x", "TMUX_PANE": "not-a-pane"},
        {"TMUX": "x", "TMUX_PANE": "%999999"},
    ],
)
def test_an_own_pane_that_cannot_be_resolved_is_refused(
    server: Server, environ: dict[str, str]
) -> None:
    """Inside tmux, a missing, malformed or unknown own pane is refused, not guessed."""
    server.session("newer")
    with pytest.raises(OwnSessionError, match="pass --session"):
        own_session(server.tmux_bin, runner=subprocess.run, environ=environ)


def test_a_tmux_that_cannot_run_cannot_resolve_the_own_session() -> None:
    """A tmux executable that cannot run is refused rather than read as 'outside tmux'."""
    with pytest.raises(OwnSessionError, match="could not resolve"):
        own_session(
            "/nonexistent/tmux", runner=subprocess.run, environ={"TMUX": "x", "TMUX_PANE": "%1"}
        )


def test_the_command_labels_nothing_when_its_own_pane_is_unknown(
    server: Server,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Inside tmux without its own pane, the command refuses and labels no session."""
    other = server.session("other")
    before = server.options(other)
    monkeypatch.setenv("TMUX", "x")
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.setenv("SYN_IDENTITY", "P/seat")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "no-profile"))

    assert cli_main(["label", f"--tmux-bin={server.tmux_bin}", "--focus=f"]) == 1
    assert "own pane is unknown; pass --session" in capsys.readouterr().out
    assert server.options(other) == before


def test_the_command_refuses_a_stopped_tmux_server(server: Server) -> None:
    """A real silent server times out without changing its session's options."""
    name = server.session("work")
    target = f"={name}:"
    socket_path, pid, pane = (
        server.tmux("display-message", "-p", "-t", target, "#{socket_path} #{pid} #{pane_id}")
        .strip()
        .rsplit(" ", 2)
    )
    assert Path(socket_path).name == server.socket
    before = server.options(name)
    server_pid = int(pid)
    os.kill(server_pid, signal.SIGSTOP)
    try:
        result = run_cli(
            "label",
            f"--tmux-bin={server.tmux_bin}",
            env={"TMUX": f"{socket_path},{pid},0", "TMUX_PANE": pane},
        )
    finally:
        os.kill(server_pid, signal.SIGCONT)

    assert result.returncode == 1, result.output
    assert result.stdout == (
        f"synapse label: tmux could not resolve this process's own pane {pane}; pass --session\n"
    )
    assert server.options(name) == before


def test_a_tmux_that_cannot_run_applies_nothing(tmp_path: Path) -> None:
    result = apply(
        str(tmp_path / "no-tmux"),
        "work",
        _DETAILS,
        runner=subprocess.run,
        refresh_command=_NO_REFRESH,
    )

    assert not result.applied and result.detail == "no tmux session named 'work'"
    assert stored_details(str(tmp_path / "no-tmux"), "work", runner=subprocess.run) == (
        TerminalDetails()
    )


def test_the_command_labels_shows_adds_details_and_restores(
    server: Server,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = server.session("work")
    before = server.options(name)
    profile = tmp_path / "profile.json"
    profile.write_text(
        json.dumps(
            {"groups": {_GROUP: {"abbreviation": "ACAACS", "projects": ["SYNAPSE-CHANNEL"]}}}
        ),
        encoding="utf-8",
    )
    base = ["label", f"--session={name}", f"--tmux-bin={server.tmux_bin}", f"--profile={profile}"]

    assert (
        cli_main([*base, "--identity=SYNAPSE-CHANNEL/claude-7f3a-rx", "--focus=terminal labels"])
        == 0
    )
    assert capsys.readouterr().out == "label and 3 status line(s) set\n"
    assert server.option(name, "set-titles-string") == "ACAACS · SYNAPSE-CHANNEL"

    # A later call adds a detail and keeps what was declared before; the
    # ambient identity does not replace the stored seat.
    monkeypatch.setenv("SYN_IDENTITY", "user/terminal-1")
    assert cli_main([*base, "--vendor=claude", "--model= claude-opus-5-5 "]) == 0
    capsys.readouterr()
    kept = stored_details(server.tmux_bin, name, runner=subprocess.run)
    assert (kept.focus, kept.vendor, kept.model) == ("terminal labels", "claude", "claude-opus-5-5")
    assert kept.seat == "SYNAPSE-CHANNEL/claude-7f3a" and kept.session_name == NOT_DECLARED
    assert server.option(name, "set-titles-string") == "ACAACS · SYNAPSE-CHANNEL · claude"

    options = server.options(name)
    assert cli_main([*base, "--show", "--native-session=abc"]) == 0
    shown = capsys.readouterr().out.splitlines()
    assert shown[0] == "tab label: ACAACS · SYNAPSE-CHANNEL · claude"
    assert shown[1] == f"group: {_GROUP} (ACAACS)" and "native session: abc" in shown
    assert server.options(name) == options

    assert cli_main([*base, "--refresh", "--identity=OTHER/seat"]) == 0
    capsys.readouterr()
    assert stored_details(server.tmux_bin, name, runner=subprocess.run) == kept

    assert cli_main([*base, "--restore"]) == 0
    assert "restored" in capsys.readouterr().out
    assert server.options(name) == before


def test_identity_without_profile_keeps_stored_group_and_unlisted_profile_clears_it(
    server: Server, tmp_path: Path
) -> None:
    """Missing profile keeps stored group on same project; existing omitting profile clears it."""
    name = server.session("work")
    listed = tmp_path / "listed.json"
    listed.write_text(
        json.dumps(
            {"groups": {_GROUP: {"abbreviation": "ACAACS", "projects": ["SYNAPSE-CHANNEL"]}}}
        ),
        encoding="utf-8",
    )
    other_only = tmp_path / "other.json"
    other_only.write_text(
        json.dumps({"groups": {"OTHER-GROUP": {"abbreviation": "OTH", "projects": ["OTHER"]}}}),
        encoding="utf-8",
    )
    default_other_xdg = tmp_path / "xdg-other"
    default_other = default_other_xdg / "synapse" / "terminal_label_profile.json"
    default_other.parent.mkdir(parents=True)
    default_other.write_text(other_only.read_text(encoding="utf-8"), encoding="utf-8")

    missing_env = {
        "SYNAPSE_TERMINAL_LABEL": "",
        "XDG_CONFIG_HOME": str(tmp_path / "no-profile"),
    }
    base = ("label", f"--session={name}", f"--tmux-bin={server.tmux_bin}")

    # 1. Seed group from an explicit profile listing SYNAPSE-CHANNEL (without focus yet).
    seeded = run_cli(
        *base, f"--profile={listed}", "--identity=SYNAPSE-CHANNEL/claude-7f3a", env=missing_env
    )
    assert seeded.returncode == 0, seeded.output
    assert server.option(name, "set-titles-string") == "ACAACS"

    # 2. Re-label same project with no profile file -> stored group is kept.
    kept_run = run_cli(
        *base, "--identity=SYNAPSE-CHANNEL/claude-7f3a-rx", "--focus=handoff", env=missing_env
    )
    assert kept_run.returncode == 0, kept_run.output
    kept = stored_details(server.tmux_bin, name, runner=subprocess.run)
    assert (kept.group, kept.abbreviation, kept.project, kept.focus) == (
        _GROUP,
        "ACAACS",
        "SYNAPSE-CHANNEL",
        "handoff",
    )
    assert server.option(name, "set-titles-string") == "ACAACS · SYNAPSE-CHANNEL"

    # 3. Explicit profile file exists and omits SYNAPSE-CHANNEL -> group is cleared.
    cleared_explicit = run_cli(
        *base,
        f"--profile={other_only}",
        "--identity=SYNAPSE-CHANNEL/claude-7f3a",
        env=missing_env,
    )
    assert cleared_explicit.returncode == 0, cleared_explicit.output
    cleared = stored_details(server.tmux_bin, name, runner=subprocess.run)
    assert (cleared.group, cleared.abbreviation, cleared.project) == (
        NOT_DECLARED,
        NOT_DECLARED,
        "SYNAPSE-CHANNEL",
    )
    assert server.option(name, "set-titles-string") == "SYNAPSE-CHANNEL"

    # 4. Re-seed, then omit --profile when default XDG profile omits the project -> cleared.
    assert (
        run_cli(
            *base, f"--profile={listed}", "--identity=SYNAPSE-CHANNEL/claude-7f3a", env=missing_env
        ).returncode
        == 0
    )
    assert server.option(name, "set-titles-string") == "ACAACS · SYNAPSE-CHANNEL"
    cleared_default = run_cli(
        *base,
        "--identity=SYNAPSE-CHANNEL/claude-7f3a",
        env={"SYNAPSE_TERMINAL_LABEL": "", "XDG_CONFIG_HOME": str(default_other_xdg)},
    )
    assert cleared_default.returncode == 0, cleared_default.output
    assert stored_details(server.tmux_bin, name, runner=subprocess.run).group == NOT_DECLARED
    assert server.option(name, "set-titles-string") == "SYNAPSE-CHANNEL"

    # 5. Re-seed, then switch to another unlisted project with no profile -> group is cleared.
    assert (
        run_cli(
            *base, f"--profile={listed}", "--identity=SYNAPSE-CHANNEL/claude-7f3a", env=missing_env
        ).returncode
        == 0
    )
    switched = run_cli(*base, "--identity=OTHER/claude-7f3a", env=missing_env)
    assert switched.returncode == 0, switched.output
    after_switch = stored_details(server.tmux_bin, name, runner=subprocess.run)
    assert (after_switch.group, after_switch.abbreviation, after_switch.project) == (
        NOT_DECLARED,
        NOT_DECLARED,
        "OTHER",
    )
    assert server.option(name, "set-titles-string") == "OTHER"


def test_label_profile_reports_an_overdepth_document(
    server: Server, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A profile at the limit works, while a deeper one leaves the session unchanged."""
    name = server.session("work")
    profile = tmp_path / "profile.json"
    command = [
        "label",
        f"--session={name}",
        f"--tmux-bin={server.tmux_bin}",
        f"--profile={profile}",
        "--identity=APP/seat",
        "--show",
    ]
    profile.write_text(
        '{"groups":{"APP":{"abbreviation":"AP"}},"note":' + _NESTED_NOTE + "}", encoding="utf-8"
    )
    before = server.options(name)
    assert cli_main(command) == 0
    assert "group: APP (AP)" in capsys.readouterr().out
    profile.write_text(
        '{"groups":{"APP":{"abbreviation":"AP"}},"note":[' + _NESTED_NOTE + "]}", encoding="utf-8"
    )

    assert cli_main(command) == 2
    assert "JSON nested deeper than 512 levels" in capsys.readouterr().out
    assert server.options(name) == before


def test_label_show_uses_defaults_for_overdepth_details(
    server: Server, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Showing unreadable session details uses defaults and preserves the option."""
    name = server.session("work")
    monkeypatch.delenv("SYN_IDENTITY", raising=False)
    value = '{"focus":"archived label","note":[' + _NESTED_NOTE + "]}"
    server.tmux("set-option", "-t", f"={name}:", DETAILS_OPTION, value)
    before = server.options(name)

    assert cli_main(["label", f"--session={name}", f"--tmux-bin={server.tmux_bin}", "--show"]) == 0
    assert f"focus: {NOT_DECLARED}" in capsys.readouterr().out
    assert server.options(name) == before


def test_label_restore_leaves_overdepth_settings_in_place(
    server: Server, capsys: pytest.CaptureFixture[str]
) -> None:
    """The command refuses an unreadable snapshot and can restore its valid replacement."""
    name = server.session("work")
    target = f"={name}:"
    server.tmux("set-option", "-t", target, "set-titles-string", "original title")
    original = server.options(name)
    assert _apply(server, name).applied
    saved = server.option(name, SAVED_OPTION)
    value = saved[:-1] + ',"note":[' + _NESTED_NOTE + "]}"
    server.tmux("set-option", "-t", target, SAVED_OPTION, value)
    before = server.options(name)
    command = ["label", f"--session={name}", f"--tmux-bin={server.tmux_bin}", "--restore"]

    assert cli_main(command) == 1
    assert "the saved options are unreadable" in capsys.readouterr().out
    assert server.options(name) == before
    server.tmux("set-option", "-t", target, SAVED_OPTION, saved)
    assert cli_main(command) == 0
    assert "were restored" in capsys.readouterr().out
    assert server.options(name) == original


def test_the_command_is_silent_outside_tmux_and_reports_what_it_cannot_do(
    server: Server,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.setenv("SYN_IDENTITY", "P/seat")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "no-profile"))

    assert cli_main(["label", f"--tmux-bin={server.tmux_bin}", "--focus=f"]) == 0
    assert capsys.readouterr().out == ""
    assert cli_main(["label", f"--tmux-bin={server.tmux_bin}", "--show"]) == 0
    assert capsys.readouterr().out.splitlines()[:2] == ["tab label: P", "group: not declared"]

    # Inside a session with no seat stored, the ambient identity is used.
    ambient = server.session("ambient")
    assert cli_main(["label", f"--session={ambient}", f"--tmux-bin={server.tmux_bin}"]) == 0
    capsys.readouterr()
    assert stored_details(server.tmux_bin, ambient, runner=subprocess.run).seat == "P/seat"

    assert cli_main(["label", "--session=absent", f"--tmux-bin={server.tmux_bin}"]) == 1
    assert capsys.readouterr().out == "no tmux session named 'absent'\n"

    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    assert cli_main(["label", "--show", f"--profile={broken}"]) == 2
    assert capsys.readouterr().out.startswith("synapse label: ")

    name = server.session("work")
    monkeypatch.setenv("SYNAPSE_TERMINAL_LABEL", "off")
    assert cli_main(["label", f"--session={name}", f"--tmux-bin={server.tmux_bin}"]) == 0
    assert capsys.readouterr().out == "disabled by SYNAPSE_TERMINAL_LABEL=off\n"


def _refusing(server: Server, refused: str) -> str:
    """Return a tmux wrapper that fails any command with ``refused`` as an argument."""
    wrapper = server.workdir / "tmux-refusing"
    wrapper.write_text(
        "#!/bin/sh\n"
        f'for argument in "$@"; do [ "$argument" = "{refused}" ] && exit 1; done\n'
        f'exec {server.tmux_bin} "$@"\n',
        encoding="utf-8",
    )
    wrapper.chmod(0o755)
    return str(wrapper)


@pytest.mark.parametrize(
    ("refused", "detail"),
    [
        ("@synapse_label_saved", "could not save the session's earlier options"),
        ("set-titles-string", "tmux refused set-titles-string"),
        ("client-attached", "tmux refused the client-attached hook"),
    ],
)
def test_a_refused_tmux_command_is_reported_and_not_called_success(
    server: Server, refused: str, detail: str
) -> None:
    name = server.session("work")

    result = apply(
        _refusing(server, refused),
        name,
        _DETAILS,
        runner=subprocess.run,
        refresh_command=_NO_REFRESH,
    )

    assert not result.applied and result.detail == detail


def test_a_refused_restore_is_reported(server: Server) -> None:
    name = server.session("work")
    server.tmux("set-option", "-t", f"={name}:", "set-titles-string", "mine")
    _apply(server, name)

    result = restore(_refusing(server, "set-titles-string"), name, runner=subprocess.run)

    assert not result.applied and result.detail == "tmux refused to restore set-titles-string"
    assert restore(_refusing(server, "show-options"), name, runner=subprocess.run).detail == (
        "nothing was saved for this session"
    )
    assert stored_details(_refusing(server, "-v"), name, runner=subprocess.run) == (
        TerminalDetails()
    )
