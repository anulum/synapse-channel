# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the screens a host may keep of its seats' panes
"""Screens: off unless a host opts in, private, bounded in size and in time."""

from __future__ import annotations

import argparse
import json
import os
import stat
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from _platform_caps import requires_posix_mode_bits
from synapse_channel import cli_ledger
from synapse_channel.ledger_screens import (
    Screens,
    capture,
    keep,
    load_screens,
    read_screen,
    screen_path,
    screens_path,
)
from synapse_channel.session_ledger import LedgerError

HOST = "ws"
ROWS: dict[str, dict[str, Any]] = {
    "boot-a:300:30": {"tmux": {"session": "synapse-P_a", "pane": "0.0"}},
    "boot-a:500:50": {"tmux": None},  # an agent outside tmux
    "boot-a:600:60": {"tmux": {"session": "synapse-P_b"}},  # no pane recorded
    "boot-a:700:70": {"tmux": {"session": "synapse-P_c", "pane": "1.2"}},
}


class Tmux:
    """Answers ``capture-pane`` per target; records every call."""

    def __init__(self, answers: dict[str, tuple[int, object] | Exception]) -> None:
        self.answers = answers
        self.calls: list[list[str]] = []

    def __call__(
        self, args: list[str], *, capture_output: bool, text: bool, check: bool
    ) -> subprocess.CompletedProcess[Any]:
        self.calls.append(args)
        target = args[args.index("-t") + 1]
        answer = self.answers.get(target, (1, ""))
        if isinstance(answer, Exception):
            raise answer
        code, out = answer
        return subprocess.CompletedProcess(args, code, out, "")


# --- the host's choice ---------------------------------------------------------------------


def test_the_file_lies_in_the_users_configuration() -> None:
    assert screens_path({"XDG_CONFIG_HOME": "/cfg"}) == Path("/cfg/synapse/screens.json")
    assert screens_path({"HOME": "/h"}) == Path("/h/.config/synapse/screens.json")
    assert screens_path({}) is None


def _write(tmp_path: Path, document: object) -> Path:
    path = tmp_path / "screens.json"
    path.write_text(json.dumps(document) if not isinstance(document, str) else document)
    return path


def test_screens_are_off_unless_the_host_opts_in(tmp_path: Path) -> None:
    assert load_screens(None, HOST) is None
    assert load_screens(tmp_path / "screens.json", HOST) is None
    assert load_screens(_write(tmp_path, {"hosts": {"other": {}}}), HOST) is None
    assert load_screens(_write(tmp_path, {"hosts": {HOST: {}}}), HOST) == Screens(100, 24)
    chosen = {"hosts": {HOST: {"lines": 2000, "keep_hours": 1}}}
    assert load_screens(_write(tmp_path, chosen), HOST) == Screens(2000, 1)


@pytest.mark.parametrize(
    ("document", "message"),
    [
        ("{", "cannot be read"),
        ([], "a 'hosts' object"),
        ({"hosts": {HOST: []}}, f"hosts.{HOST} must be an object"),
        ({"hosts": {HOST: {"retention": 3}}}, "unknown key: retention"),
        ({"hosts": {HOST: {"lines": 0}}}, "lines must be a whole number from 1 to 2000"),
        ({"hosts": {HOST: {"lines": 2001}}}, "lines must be"),
        ({"hosts": {HOST: {"lines": True}}}, "lines must be"),
        ({"hosts": {HOST: {"lines": "100"}}}, "lines must be"),
        ({"hosts": {HOST: {"keep_hours": 169}}}, "keep_hours must be a whole number from 1"),
        ({"hosts": {HOST: {"keep_hours": 1.5}}}, "keep_hours must be"),
    ],
)
def test_a_file_not_as_described_is_refused(tmp_path: Path, document: object, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        load_screens(_write(tmp_path, document), HOST)


# --- capturing -----------------------------------------------------------------------------


def test_each_tmux_seats_last_lines_are_captured() -> None:
    tmux = Tmux({"=synapse-P_a:0.0": (0, "last\nlines\n"), "=synapse-P_c:1.2": (1, "")})
    assert capture(ROWS, Screens(lines=40), "/usr/bin/tmux", tmux) == {
        "boot-a:300:30": "last\nlines\n"
    }
    assert tmux.calls == [
        ["/usr/bin/tmux", "capture-pane", "-p", "-J", "-t", "=synapse-P_a:0.0", "-S", "-40"],
        ["/usr/bin/tmux", "capture-pane", "-p", "-J", "-t", "=synapse-P_c:1.2", "-S", "-40"],
    ]


@pytest.mark.parametrize(
    "failure", [OSError("tmux is gone"), subprocess.TimeoutExpired(["tmux", "capture-pane"], 10)]
)
def test_a_pane_that_cannot_be_read_is_left_out(failure: Exception) -> None:
    """Optional screen capture leaves out a pane even when its query times out."""
    tmux = Tmux({"=synapse-P_a:0.0": failure, "=synapse-P_c:1.2": (0, b"bytes")})
    assert capture(ROWS, Screens(), "tmux", tmux) == {}


# --- keeping -------------------------------------------------------------------------------


def test_a_screen_is_kept_whole_and_read_back(tmp_path: Path) -> None:
    directory = tmp_path / "ledger"
    assert keep(directory, {"boot-a:300:30": "first\n"}, ["boot-a:300:30"], Screens()) == (1, 0)
    assert keep(directory, {"boot-a:300:30": "second\n"}, ["boot-a:300:30"], Screens()) == (1, 0)
    path = screen_path(directory, "boot-a:300:30")
    assert path.name == "boot-a_300_30.screen"
    assert read_screen(directory, "boot-a:300:30") == "second\n"
    assert read_screen(directory, "boot-a:999:99") is None
    assert sorted(p.name for p in path.parent.iterdir()) == ["boot-a_300_30.screen"]


@requires_posix_mode_bits
def test_screens_are_private_to_this_user(tmp_path: Path) -> None:
    directory = tmp_path / "ledger"
    keep(directory, {"boot-a:300:30": "token=secret\n"}, [], Screens())
    assert stat.S_IMODE((directory / "screens").stat().st_mode) == 0o700
    assert stat.S_IMODE(screen_path(directory, "boot-a:300:30").stat().st_mode) == 0o600


def test_a_screen_goes_once_its_row_is_unseen_for_the_hours_kept(tmp_path: Path) -> None:
    directory = tmp_path / "ledger"
    keep(directory, {"old:1:1": "a", "running:2:2": "b", "young:3:3": "c"}, [], Screens())
    hours_ago = time.time() - 2 * 3600
    for row_id in ("old:1:1", "running:2:2"):
        os.utime(screen_path(directory, row_id), (hours_ago, hours_ago))
    (directory / "screens" / "stray.screen").mkdir()  # not a file: never removed
    os.utime(directory / "screens" / "stray.screen", (hours_ago, hours_ago))
    written, removed = keep(directory, {}, ["running:2:2"], Screens(keep_hours=1))
    assert (written, removed) == (0, 1)
    kept = sorted(p.name for p in (directory / "screens").iterdir())
    assert kept == ["running_2_2.screen", "stray.screen", "young_3_3.screen"]
    assert keep(directory, {}, [], Screens(keep_hours=1), now=time.time() + 7200) == (0, 2)


# --- the command ---------------------------------------------------------------------------


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    cli_ledger.add_parsers(parser.add_subparsers())
    return parser.parse_args(argv)


def test_the_screen_command_prints_a_kept_screen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    directory = tmp_path / "ledger"
    keep(directory, {"boot-a:300:30": "the pane's last lines\n"}, [], Screens())
    monkeypatch.setattr(cli_ledger, "ledger_dir", lambda: directory)
    args = _parse(["ledger", "screen", "boot-a:300:30"])
    assert args.func(args) == 0
    assert capsys.readouterr().out == "the pane's last lines\n"
    args = _parse(["ledger", "screen", "boot-a:999:99"])
    assert args.func(args) == 1
    assert capsys.readouterr().out == "synapse ledger: no screen is kept for boot-a:999:99\n"


def test_the_screen_command_refuses_a_ledger_it_may_not_use(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def refused() -> Path:
        raise LedgerError("the session ledger would lie in a shared or versioned tree (/x)")

    monkeypatch.setattr(cli_ledger, "ledger_dir", refused)
    args = _parse(["ledger", "screen", "boot-a:300:30"])
    assert args.func(args) == cli_ledger.USAGE_EXIT_CODE
    assert "shared or versioned tree" in capsys.readouterr().out
