# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — screens: the last lines a seat's pane showed, only where a host opts in
"""Screens: the last lines each seat's pane showed, kept only where a host's owner asks.

Screens are off by default. A host opts in, in
``$XDG_CONFIG_HOME/synapse/screens.json`` (``~/.config/synapse/screens.json``),
under ``hosts`` and its name::

    {"hosts": {"ws": {"lines": 100, "keep_hours": 24}}}

An empty entry takes the defaults (100 lines, 24 hours). Each snapshot that
writes then captures the last ``lines`` lines of every tmux seat's pane with
``tmux capture-pane`` and keeps one file per ledger row, replaced whole, under
``screens/`` in the ledger's own directory (mode 0700, each file 0600). A dry
run captures nothing.

Pane text holds whatever a seat printed: paths, private data, a token in an
error message. It is therefore kept only in the user's private ledger
directory, which is never inside a git or coordination tree, and never sent to
the hub. A row's screen is removed once the row has not been seen running for
``keep_hours``. ``synapse ledger screen ROW_ID`` prints one.
"""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from synapse_channel.core import process_launch
from synapse_channel.core.private_dir import ensure_private_dir
from synapse_channel.core.protocol import loads_document
from synapse_channel.reap import safe_key

LINES_RANGE = (1, 2000)
"""How many of a pane's last lines a host may keep."""

KEEP_HOURS_RANGE = (1, 168)
"""How many hours a host may keep the screen of a row no longer seen running."""

HOST_KEYS = frozenset({"lines", "keep_hours"})
"""The only keys a host's entry may hold."""

SUFFIX = ".screen"
"""The suffix of a kept screen."""


class Runner(Protocol):
    """Runs one fixed tmux argument vector; the collector's runner."""

    def __call__(self, args: list[str], *, capture_output: bool, text: bool, check: bool) -> Any:
        """Run ``args`` and return the completed process."""


@dataclass(frozen=True)
class Screens:
    """A host's choice to keep screens: how many lines, and for how long."""

    lines: int = 100
    keep_hours: int = 24


def screens_path(environ: Mapping[str, str]) -> Path | None:
    """Return the screens file the environment names, if any."""
    base = environ.get("XDG_CONFIG_HOME", "").strip()
    home = environ.get("HOME", "").strip()
    if base and Path(base).is_absolute():
        return Path(base) / "synapse" / "screens.json"
    return Path(home) / ".config" / "synapse" / "screens.json" if home else None


def _bounded(path: Path, name: str, value: object, bounds: tuple[int, int]) -> int:
    low, high = bounds
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{path}: {name} must be a whole number from {low} to {high}")
    return value


def load_screens(path: Path | None, host: str) -> Screens | None:
    """Return this host's screen settings, or ``None`` when it keeps no screens.

    Parameters
    ----------
    path : Path | None
        Screens file; ``None`` or a missing file keeps no screens.
    host : str
        Host whose entry is read.

    Returns
    -------
    Screens | None
        The host's screen settings, or ``None`` when it keeps no screens.

    Raises
    ------
    ValueError
        When the file cannot be read or is not as the module describes.
    """
    if path is None or not path.exists():
        return None
    try:
        document = loads_document(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"{path} cannot be read: {exc}") from exc
    hosts = document.get("hosts") if isinstance(document, dict) else None
    if not isinstance(hosts, dict):
        raise ValueError(f"{path} must hold an object with a 'hosts' object")
    if host not in hosts:
        return None
    given = hosts[host]
    if not isinstance(given, dict):
        raise ValueError(f"{path}: hosts.{host} must be an object")
    unknown = sorted(set(given) - HOST_KEYS)
    if unknown:
        raise ValueError(f"{path}: hosts.{host} holds an unknown key: {unknown[0]}")
    return Screens(
        _bounded(path, "lines", given.get("lines", Screens.lines), LINES_RANGE),
        _bounded(path, "keep_hours", given.get("keep_hours", Screens.keep_hours), KEEP_HOURS_RANGE),
    )


def screen_path(directory: Path, row_id: str) -> Path:
    """Return where the ledger in ``directory`` keeps the screen of row ``row_id``."""
    return directory / "screens" / f"{safe_key(row_id)}{SUFFIX}"


def capture(
    rows: Mapping[str, Mapping[str, Any]], screens: Screens, tmux_bin: str, runner: Runner
) -> dict[str, str]:
    """Return the last lines of each tmux row's pane; a pane that cannot be read is left out."""
    found: dict[str, str] = {}
    for row_id, row in rows.items():
        tmux = row.get("tmux")
        session = tmux.get("session") if isinstance(tmux, Mapping) else None
        pane = tmux.get("pane") if isinstance(tmux, Mapping) else None
        if not isinstance(session, str) or not isinstance(pane, str):
            continue
        command = [tmux_bin, "capture-pane", "-p", "-J", "-t", f"={session}:{pane}"]
        try:
            done = runner(
                [*command, "-S", f"-{screens.lines}"], capture_output=True, text=True, check=False
            )
        except (OSError, process_launch.TimeoutExpired):
            continue
        if done.returncode == 0 and isinstance(done.stdout, str):
            found[row_id] = done.stdout
    return found


def _write_private(path: Path, text: str) -> None:
    """Replace ``path`` whole with ``text``, readable by this user only."""
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode("utf-8", errors="replace"))
    finally:
        os.close(fd)
    os.replace(temp, path)


def keep(
    directory: Path,
    captured: Mapping[str, str],
    running: Collection[str],
    screens: Screens,
    *,
    now: float | None = None,
) -> tuple[int, int]:
    """Write each captured screen and remove those of rows unseen for ``keep_hours``.

    Parameters
    ----------
    directory : Path
        Ledger directory; screens are kept in its ``screens`` folder.
    captured : Mapping[str, str]
        Captured screen text by row id.
    running : Collection[str]
        Row ids still running; their screens are kept.
    screens : Screens
        Screen settings, including how long unseen rows are kept.
    now : float | None, default=None
        Current time, in UNIX seconds; ``None`` reads the clock.

    Returns
    -------
    tuple[int, int]
        How many screens were written and how many were removed.
    """
    folder = directory / "screens"
    ensure_private_dir(folder, parents=True, purpose="session ledger screens")
    for row_id, text in captured.items():
        _write_private(screen_path(directory, row_id), text)
    live = {screen_path(directory, row_id).name for row_id in running}
    limit = (time.time() if now is None else now) - screens.keep_hours * 3600
    removed = 0
    for path in folder.glob(f"*{SUFFIX}"):
        with contextlib.suppress(OSError):  # removed meanwhile, or not ours to remove
            if path.name not in live and path.stat().st_mtime < limit:
                path.unlink()
                removed += 1
    return len(captured), removed


def read_screen(directory: Path, row_id: str) -> str | None:
    """Return the kept screen of row ``row_id``, or ``None`` when there is none."""
    try:
        return screen_path(directory, row_id).read_text(encoding="utf-8")
    except OSError:
        return None
