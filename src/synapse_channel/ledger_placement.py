# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — placement adapters: where a seat's window was, and opening one again
"""Placement adapters: where a seat's terminal window was, and opening one for it again.

The session ledger works without any window: a seat runs in its tmux session,
and ``tmux attach-session -t =<session>`` shows it. A placement adapter is an
optional extra, chosen per host:

* ``none``, the default, records and opens nothing.
* ``kitty`` reads, at each snapshot, which kitty OS window and tab show each
  seat's tmux session, and records that as the seat's placement. A placement
  is only ever recorded, never cleared, so a kitty that ends before tmux does
  at shutdown leaves the last one. After a restore has started a seat that
  nobody is attached to, it opens a tab showing the seat in the live OS
  window of the recorded name, or a new OS window of that name in a running
  kitty when there is none. Tabs open in their recorded order. It never moves
  or arranges windows, and it starts no kitty: with none running, it names
  the attach command instead.

The adapter is set in ``$XDG_CONFIG_HOME/synapse/placement.json``
(``~/.config/synapse/placement.json``), under ``hosts`` and the host name::

    {"hosts": {"ws": {"adapter": "kitty", "socket": "unix:@kitty-{kitty_pid}"}}}

``socket`` is kitty's remote-control address (its ``listen_on``), where
``{kitty_pid}`` stands for each kitty process; kitty must allow remote control
on it. Names and titles are the user's own, read from kitty: nothing here
knows a window by name.
"""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from synapse_channel.core import process_launch
from synapse_channel.core.protocol import loads_document

ADAPTERS = frozenset({"none", "kitty"})
"""The placement adapters a host may choose."""

DEFAULT_SOCKET = "unix:@kitty-{kitty_pid}"
"""kitty's remote-control address when a host names none."""

KITTY_TIMEOUT_SECONDS = 5.0
"""How long one kitty remote-control command may take."""

HOST_KEYS = frozenset({"adapter", "socket"})
"""The only keys a host's entry may hold."""


class Runner(Protocol):
    """Runs one fixed argument vector within a timeout; :func:`run_kitty` in production."""

    @abstractmethod
    def __call__(self, args: list[str], *, timeout: float) -> process_launch.CompletedProcess[str]:
        """Run ``args`` and return the completed process, its output as text."""


def run_kitty(args: list[str], *, timeout: float) -> process_launch.CompletedProcess[str]:
    """Run one kitty remote-control command and keep its output as text."""
    return process_launch.run(
        args,
        timeout=timeout,
        text=True,
        stdout=process_launch.PIPE,
        stderr=process_launch.PIPE,
    )


@dataclass(frozen=True)
class Placement:
    """A host's placement adapter and, for kitty, its remote-control address."""

    adapter: str = "none"
    socket: str = DEFAULT_SOCKET


NO_PLACEMENT = Placement()
"""The placement of a host that chose none."""


def placement_path(environ: Mapping[str, str]) -> Path | None:
    """Return the placement file the environment names, if any."""
    base = environ.get("XDG_CONFIG_HOME", "").strip()
    home = environ.get("HOME", "").strip()
    if base and Path(base).is_absolute():
        return Path(base) / "synapse" / "placement.json"
    return Path(home) / ".config" / "synapse" / "placement.json" if home else None


def load_placement(path: Path | None, host: str) -> Placement:
    """Return this host's placement adapter.

    Parameters
    ----------
    path : Path | None
        Placement file; ``None`` or a missing file uses the defaults.
    host : str
        Host whose entry is read.

    Returns
    -------
    Placement
        The host's placement adapter, or no placement when none is configured.

    Raises
    ------
    ValueError
        When the file cannot be read or is not as the module describes.
    """
    if path is None or not path.exists():
        return NO_PLACEMENT
    try:
        document = loads_document(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path} cannot be read: {exc}") from exc
    hosts = document.get("hosts") if isinstance(document, dict) else None
    if not isinstance(hosts, dict):
        raise ValueError(f"{path} must hold an object with a 'hosts' object")
    given = hosts.get(host, {})
    if not isinstance(given, dict):
        raise ValueError(f"{path}: hosts.{host} must be an object")
    unknown = sorted(set(given) - HOST_KEYS)
    if unknown:
        raise ValueError(f"{path}: hosts.{host} holds an unknown key: {unknown[0]}")
    adapter = given.get("adapter", "none")
    if adapter not in ADAPTERS:
        raise ValueError(f"{path}: the adapter must be one of {', '.join(sorted(ADAPTERS))}")
    socket = given.get("socket", DEFAULT_SOCKET)
    if (
        not isinstance(socket, str)
        or not socket.startswith(("unix:", "tcp:"))
        or not socket.isprintable()
        or len(socket) > 256
    ):
        raise ValueError(f"{path}: the socket must be a kitty address (unix:… or tcp:…)")
    return Placement(adapter, socket)


def kitty_pids(argvs: Mapping[int, Sequence[str]]) -> list[int]:
    """Return the kitty processes among ``argvs``, never a kitten (``kitty +…``)."""
    return sorted(
        pid
        for pid, argv in argvs.items()
        if argv and Path(argv[0]).name == "kitty" and not (len(argv) > 1 and argv[1][:1] == "+")
    )


def _remote(placement: Placement, pid: int, *args: str) -> list[str]:
    """Return a kitty remote-control command for the kitty process ``pid``."""
    return ["kitty", "@", "--to", placement.socket.replace("{kitty_pid}", str(pid)), *args]


def kitty_layout(pid: int, placement: Placement, runner: Runner) -> list[Mapping[str, Any]]:
    """Return one kitty process's OS windows as ``kitty @ ls`` gives them, or ``[]``."""
    try:
        done = runner(_remote(placement, pid, "ls"), timeout=KITTY_TIMEOUT_SECONDS)
        layout = loads_document(done.stdout) if done.returncode == 0 else []
    except (OSError, process_launch.SubprocessError, ValueError):
        return []
    return [item for item in layout if isinstance(item, dict)] if isinstance(layout, list) else []


def window_name(os_window: Mapping[str, Any], pid: int) -> str:
    """Return the name a kitty OS window was given, or its kitty's when it has none."""
    for key in ("wm_name", "wm_class"):
        value = os_window.get(key)
        if isinstance(value, str) and value:
            return value
    return f"kitty-{pid}"


def _window_pids(window: Mapping[str, Any]) -> list[int]:
    """Return a kitty window's own process and its foreground processes."""
    found = [window.get("pid")]
    for process in window.get("foreground_processes") or []:
        if isinstance(process, dict):
            found.append(process.get("pid"))
    return [pid for pid in found if isinstance(pid, int)]


def seat_placements(
    argvs: Mapping[int, Sequence[str]],
    clients: Mapping[int, str],
    placement: Placement,
    runner: Runner,
) -> dict[str, dict[str, Any]]:
    """Return where kitty shows each tmux session that a kitty window is attached to.

    Parameters
    ----------
    argvs : Mapping[int, Sequence[str]]
        Every process's argument vector, to find the kitty processes.
    clients : Mapping[int, str]
        Each tmux client's process id and the session it shows.
    placement : Placement
        The host's adapter; only ``kitty`` reads anything.
    runner : Runner
        Runs ``kitty @ ls``.

    Returns
    -------
    dict[str, dict[str, Any]]
        Per tmux session: ``adapter``, ``os_window`` (its name), ``tab`` (its
        index in that OS window) and ``tab_title``. A session shown twice keeps
        the first place found.
    """
    if placement.adapter != "kitty" or not clients:
        return {}
    found: dict[str, dict[str, Any]] = {}
    for pid in kitty_pids(argvs):
        for os_window in kitty_layout(pid, placement, runner):
            for index, tab in enumerate(os_window.get("tabs") or []):
                if not isinstance(tab, dict):
                    continue
                for window in tab.get("windows") or []:
                    if not isinstance(window, dict):
                        continue
                    for session in (clients[p] for p in _window_pids(window) if p in clients):
                        found.setdefault(
                            session,
                            {
                                "adapter": "kitty",
                                "os_window": window_name(os_window, pid),
                                "tab": index,
                                "tab_title": str(tab.get("title") or ""),
                            },
                        )
    return found


def attach_argv(tmux_bin: str, session: str) -> list[str]:
    """Return the command that shows tmux session ``session``."""
    return [tmux_bin, "attach-session", "-t", f"={session}"]


def _order(seat: tuple[str, Mapping[str, Any] | None]) -> tuple[str, int]:
    recorded = seat[1] or {}
    tab = recorded.get("tab")
    return (str(recorded.get("os_window") or ""), tab if isinstance(tab, int) else 1 << 30)


def _live_windows(
    pids: Sequence[int], placement: Placement, runner: Runner
) -> dict[str, tuple[int, int]]:
    """Return each live OS window's name and a kitty process and tab id to open a tab by."""
    live: dict[str, tuple[int, int]] = {}
    for pid in pids:
        for os_window in kitty_layout(pid, placement, runner):
            tabs = [tab for tab in os_window.get("tabs") or [] if isinstance(tab, dict)]
            ids = [tab["id"] for tab in tabs if isinstance(tab.get("id"), int)]
            if ids:
                live.setdefault(window_name(os_window, pid), (pid, ids[-1]))
    return live


def open_seats(
    seats: Sequence[tuple[str, Mapping[str, Any] | None]],
    *,
    placement: Placement,
    argvs: Mapping[int, Sequence[str]],
    attached: Callable[[str], bool],
    tmux_bin: str,
    runner: Runner = run_kitty,
) -> list[str]:
    """Open a kitty tab for each restored seat nobody is attached to; return what was done.

    Parameters
    ----------
    seats : Sequence[tuple[str, Mapping[str, Any] | None]]
        Each restored seat's tmux session and its recorded placement.
    placement : Placement
        The host's adapter; ``none`` opens nothing and says nothing.
    argvs : Mapping[int, Sequence[str]]
        Every process's argument vector, to find the running kitty processes.
    attached : Callable[[str], bool]
        Whether a tmux client shows a session already.
    tmux_bin : str
        The tmux executable the opened tab runs.
    runner : Runner, default=run_kitty
        Runs the kitty remote-control commands.

    Returns
    -------
    list[str]
        One line per seat: where it was opened, why not, or its attach command.
    """
    if placement.adapter != "kitty":
        return []
    pids = kitty_pids(argvs)
    lines: list[str] = []
    for session, recorded in sorted(seats, key=_order):
        attach = attach_argv(tmux_bin, session)
        if attached(session):
            lines.append(f"placement: {session} is shown already")
            continue
        if not pids:
            lines.append(f"placement: no kitty runs; attach with: {' '.join(attach)}")
            continue
        name = str((recorded or {}).get("os_window") or "")
        title = str((recorded or {}).get("tab_title") or "")
        titled = [f"--tab-title={title}"] if title else []
        live = _live_windows(pids, placement, runner)
        if name in live:
            pid, tab_id = live[name]
            command = _remote(
                placement, pid, "launch", "--type=tab", f"--match=id:{tab_id}", *titled, *attach
            )
            where = f"a tab in {name}"
        else:
            named = (
                [
                    f"--os-window-name={name}",
                    f"--os-window-class={name}",
                    f"--os-window-title={name}",
                ]
                if name
                else []
            )
            pid = pids[0]
            command = _remote(
                placement, pid, "launch", "--type=os-window", *named, *titled, *attach
            )
            where = f"a new OS window {name or '(unnamed)'}"
        try:
            failed = runner(command, timeout=KITTY_TIMEOUT_SECONDS).returncode != 0
        except (OSError, process_launch.SubprocessError):
            failed = True
        lines.append(
            f"placement: {session} could not be opened; attach with: {' '.join(attach)}"
            if failed
            else f"placement: {session} opened in {where}"
        )
    return lines
