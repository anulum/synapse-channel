# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — find an agent that runs below the shell of its pane
"""Find an agent that runs below the shell of its pane.

tmux names the program that leads the foreground of a pane. A shell that starts the
agent and waits for it stays that leader: fish always does, and so does every script that
does not hand over with ``exec``. tmux then shows the shell, and the start command of the
pane may name only the script. The process table shows the rest.

The agent counts only when the program itself is there: a process with the name of the
configured agent, in the foreground of the pane's own terminal, started by the pane. An
agent in the background, another program below the shell and a process table that does
not answer leave the agent unconfirmed.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath

from synapse_channel.agent_tmux_provider import agent_binary
from synapse_channel.agent_tmux_types import AgentTmuxConfig, CommandRunner
from synapse_channel.core import process_launch
from synapse_channel.waker_commands import run_waker_command

TABLE_SECONDS = 30.0
"""How long the process table may take to answer for one terminal; it only ends a hang."""


@dataclass(frozen=True)
class _Row:
    """One process of the terminal: who started it, its group, the group in front, its name."""

    parent: int
    group: int
    foreground: int
    name: str


def _pane_place(config: AgentTmuxConfig, runner: CommandRunner) -> tuple[int, str] | None:
    """Return the first process of the pane and its terminal."""
    shown = runner(
        [
            config.tmux_bin,
            "display-message",
            "-p",
            "-t",
            config.session,
            "#{pane_pid}\t#{pane_tty}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    pid, _, terminal = shown.stdout.strip().partition("\t")
    if shown.returncode or not pid.isdecimal() or not terminal.startswith("/dev/"):
        return None
    return int(pid), terminal


def _rows(terminal: str, timeout: float) -> dict[int, _Row]:
    """Return the processes of one terminal, none when the table does not answer."""
    columns = "pid=,ppid=,pgid=,tpgid=,comm="
    try:
        table = run_waker_command(
            ["/usr/bin/env", "LC_ALL=C", "/bin/ps", "-t", terminal, "-o", columns],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except process_launch.TimeoutExpired:
        return {}
    rows = {}
    for line in table.stdout.splitlines() if table.returncode == 0 else ():
        pid, parent, group, foreground, *name = line.split(maxsplit=4)
        # A process may give itself an empty name; it is still a parent of others.
        rows[int(pid)] = _Row(
            int(parent), int(group), int(foreground), PurePosixPath("".join(name).strip()).name
        )
    return rows


def _started_by(pid: int, ancestor: int, rows: Mapping[int, _Row]) -> bool:
    """Return whether the parents of ``pid`` on this terminal lead to ``ancestor``."""
    seen: set[int] = set()
    while pid != ancestor and pid in rows and pid not in seen:
        seen.add(pid)
        pid = rows[pid].parent
    return pid == ancestor


def agent_in_foreground(
    config: AgentTmuxConfig, *, runner: CommandRunner, timeout: float = TABLE_SECONDS
) -> bool:
    """Return whether the agent of ``config`` runs in front, below the program of its pane.

    Parameters
    ----------
    config : AgentTmuxConfig
        Wake target whose pane and agent program are looked up. The caller has checked
        that the session belongs to the target.
    runner : CommandRunner
        Tmux command runner; it bounds its own commands.
    timeout : float, default=TABLE_SECONDS
        Seconds that the process table may take.

    Returns
    -------
    bool
        True only for a process that has the name of the agent, belongs to the group in the
        foreground of the pane's terminal and descends from the first process of the pane.
        Linux keeps fifteen bytes of a name, so an agent with a longer one is not found.
    """
    binary = agent_binary(config)
    place = _pane_place(config, runner) if binary else None
    if place is None:
        return False
    pane, terminal = place
    rows = _rows(terminal, timeout)
    return any(
        row.name == binary and row.group == row.foreground and _started_by(pid, pane, rows)
        for pid, row in rows.items()
    )
