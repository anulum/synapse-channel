# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — an agent that runs below the shell of its pane
"""Show an agent below a shell as active, and nothing else that runs there."""

from __future__ import annotations

import shlex
import shutil
import subprocess
import sys
import uuid
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from _platform_caps import requires_linux_tmux
from _portable_exec import install_posix_script
from fixtures.tmux_reap import stop_private_tmux_server
from hang_guard import HANG_GUARD_SECONDS, read_until
from synapse_channel.agent_tmux import status
from synapse_channel.agent_tmux_foreground import agent_in_foreground
from synapse_channel.agent_tmux_types import AgentTmuxConfig, run_tmux_command

pytestmark = requires_linux_tmux

_IDENTITY = "E2E/below-a-shell"
_WAITS = ': > "$0.ready"\nwhile read -r line; do printf "%s\\n" "$line"; done\n'
"""A program that stays in front of its terminal under its own name."""
_PR_SET_NAME = 15
"""``prctl`` operation of ``linux/prctl.h`` that sets the name of the calling thread."""


class Terminal:
    """A private tmux server with programs whose names the test chooses."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.base = (
            str(shutil.which("tmux")),
            "-L",
            "synapse-below-" + uuid.uuid4().hex,
            "-f",
            "/dev/null",
        )
        self.bound = ("-e", "SYN_PROJECT=E2E", "-e", f"SYN_IDENTITY={_IDENTITY}")
        self.agent = install_posix_script(root / "sample-agent", _WAITS)[0]
        self.other = install_posix_script(root / "other-job", _WAITS)[0]
        client = install_posix_script(root / "tmux", f'exec {shlex.join(self.base)} "$@"\n')[0]
        self.config = AgentTmuxConfig(
            _IDENTITY, "pane", root, agent_command=(str(self.agent),), tmux_bin=str(client)
        )

    def run(self, *arguments: str) -> str:
        """Run one command of the private server and return its answer."""
        return subprocess.run(
            [*self.base, *arguments],
            capture_output=True,
            text=True,
            check=True,
            timeout=HANG_GUARD_SECONDS,
        ).stdout

    def pane(self, script: str, *, ready: Path, session: str = "pane") -> None:
        """Start a session whose shell runs ``script`` and wait until ``ready`` has started."""
        launcher = install_posix_script(self.root / f"launch-{session}", script)[0]
        self.run("new-session", "-d", "-s", session, *self.bound, str(launcher))
        read_until(ready.with_name(ready.name + ".ready").exists, bool)

    def confirmed(self, **limits: float) -> bool:
        """Return whether the agent of the first session is found in front."""
        return agent_in_foreground(self.config, runner=run_tmux_command, **limits)


@pytest.fixture
def terminal(tmp_path: Path) -> Iterator[Terminal]:
    """Own one private server for the test."""
    owned = Terminal(tmp_path)
    try:
        yield owned
    finally:
        stop_private_tmux_server(owned.base)


def test_an_agent_that_a_shell_waits_for_is_active(terminal: Terminal) -> None:
    """tmux names the shell and its script; the process below them is the agent."""
    terminal.pane(f"{shlex.quote(str(terminal.agent))}\nexit 0\n", ready=terminal.agent)
    snapshot = status(terminal.config)
    assert snapshot.binding_valid
    assert snapshot.agent_active
    assert snapshot.pane_command != "sample-agent"
    assert "sample-agent" not in str(snapshot.pane_start_command)
    assert terminal.confirmed()


def test_a_pane_started_from_several_words_shows_all_of_them(terminal: Terminal) -> None:
    """tmux quotes each word it was given; an option among them decides about the launch."""
    program = install_posix_script(terminal.root / "codex", _WAITS)[0]
    words = (str(program), "--config", "check_for_update_on_startup=false")
    terminal.run("new-session", "-d", "-s", "pane", *terminal.bound, *words)
    read_until(program.with_name("codex.ready").exists, bool)
    snapshot = status(replace(terminal.config, agent_command=words))
    assert snapshot.agent_active
    assert snapshot.compatibility_detail == "provider pane readiness is unknown"


def test_a_program_without_a_name_hides_no_agent_below_it(terminal: Terminal) -> None:
    """A process may clear its own name; the table then shows an empty last column."""
    unnamed = (
        "import ctypes, subprocess, sys\n"
        f"assert ctypes.CDLL(None).prctl({_PR_SET_NAME}, b'') == 0\n"
        "subprocess.run(sys.argv[1:], check=False)\n"
    )
    starter = shlex.join([sys.executable, "-c", unnamed, str(terminal.agent)])
    terminal.pane(f"{starter}\nexit 0\n", ready=terminal.agent)
    assert status(terminal.config).agent_active


def test_another_program_below_the_shell_is_not_the_agent(terminal: Terminal) -> None:
    terminal.pane(f"{shlex.quote(str(terminal.other))}\nexit 0\n", ready=terminal.other)
    snapshot = status(terminal.config)
    assert snapshot.binding_valid and not snapshot.agent_active


def test_an_agent_in_the_background_of_the_terminal_is_not_active(terminal: Terminal) -> None:
    """With job control the shell keeps the terminal for the program in front."""
    agent, other = shlex.quote(str(terminal.agent)), shlex.quote(str(terminal.other))
    terminal.pane(f"set -m\n{agent} &\n{other}\nexit 0\n", ready=terminal.other)
    assert not terminal.confirmed()
    foreground = replace(terminal.config, agent_command=(str(terminal.other),))
    assert agent_in_foreground(foreground, runner=run_tmux_command)


def test_an_agent_that_its_starter_left_behind_is_not_confirmed(terminal: Terminal) -> None:
    """Its parents no longer lead to the pane, so nothing shows who started it."""
    agent, other = shlex.quote(str(terminal.agent)), shlex.quote(str(terminal.other))
    terminal.pane(f"( {agent} < /dev/tty & )\n{other}\nexit 0\n", ready=terminal.agent)
    assert not terminal.confirmed()


def test_the_agent_of_another_pane_does_not_count(terminal: Terminal) -> None:
    terminal.pane(f"{shlex.quote(str(terminal.other))}\nexit 0\n", ready=terminal.other)
    terminal.pane(
        f"{shlex.quote(str(terminal.agent))}\nexit 0\n", ready=terminal.agent, session="second"
    )
    assert not terminal.confirmed()
    second = replace(terminal.config, session="second")
    assert agent_in_foreground(second, runner=run_tmux_command)


def test_a_process_table_that_does_not_answer_confirms_nothing(terminal: Terminal) -> None:
    terminal.pane(f"{shlex.quote(str(terminal.agent))}\nexit 0\n", ready=terminal.agent)
    assert terminal.confirmed()
    assert not terminal.confirmed(timeout=1e-6)


def test_a_pane_without_a_process_confirms_nothing(terminal: Terminal) -> None:
    """The pane stays on the screen after its program, and its terminal has no process."""
    terminal.pane(f"{shlex.quote(str(terminal.agent))}\nexit 0\n", ready=terminal.agent)
    terminal.run("set-option", "-g", "remain-on-exit", "on")
    terminal.run("send-keys", "-t", "pane", "C-d")
    read_until(
        lambda: terminal.run("display-message", "-p", "-t", "pane", "#{pane_dead}").strip(),
        lambda dead: dead == "1",
    )
    assert not terminal.confirmed()


def test_a_missing_session_and_an_unnamed_agent_confirm_nothing(terminal: Terminal) -> None:
    terminal.pane(f"{shlex.quote(str(terminal.agent))}\nexit 0\n", ready=terminal.agent)
    missing = replace(terminal.config, session="absent")
    assert not agent_in_foreground(missing, runner=run_tmux_command)
    unnamed = replace(terminal.config, agent_command=())
    assert not agent_in_foreground(unnamed, runner=run_tmux_command)
