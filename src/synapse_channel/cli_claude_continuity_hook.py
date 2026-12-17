# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the adapters claude-continuity-hook command
"""Register and run the Claude Code continuity hook.

The runtime reads one lifecycle event's JSON from stdin and prints the reply of
:mod:`synapse_channel.continuity_hook`. It exits 0 on every path, including bad
options and internal errors, because Claude Code reads a command hook's exit 2 as
"block". No option is required by the parser for the same reason; the command
checks them itself and reports a problem as a visible warning. ``--print-config``
instead prints a mergeable settings fragment for all four events and never
writes a Claude configuration file.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TextIO

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.continuity_hook import (
    DEFAULT_CHECKER_TIMEOUT,
    EVENTS,
    HOST_TIMEOUT,
    ContinuityTarget,
    Launcher,
    hook_settings,
    read_event,
    reply,
)
from synapse_channel.core import process_launch

Which = Callable[[str], str | None]
_REQUIRED = ("checker", "seat", "ledger", "session_log_dir", "coordination_root")


def _timeout(value: str) -> float:
    """Return the checker timeout: finite and below the host's hook timeout."""
    seconds = float(value)
    if not math.isfinite(seconds) or not 0 < seconds < HOST_TIMEOUT:
        raise ValueError(
            f"--checker-timeout must be finite, above 0 and below {HOST_TIMEOUT} seconds"
        )
    return seconds


def _path(value: str) -> Path:
    return Path(value).expanduser().resolve()


def build_target(args: argparse.Namespace) -> ContinuityTarget:
    """Validate the options and return the configured target.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed options of ``adapters claude-continuity-hook``.

    Returns
    -------
    ContinuityTarget
        Absolute paths, the seat and the checker timeout.

    Raises
    ------
    ValueError
        If an option is missing or invalid.
    """
    missing = [f"--{name.replace('_', '-')}" for name in _REQUIRED if not getattr(args, name)]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")
    if "/" not in args.seat:
        raise ValueError(f"--seat {args.seat!r} is not GROUP/vendor-id")
    return ContinuityTarget(
        checker=_path(args.checker),
        seat=args.seat,
        ledger=_path(args.ledger),
        log_dir=_path(args.session_log_dir),
        coordination_root=_path(args.coordination_root),
        hub_db=_path(args.hub_db) if args.hub_db else None,
        timeout=_timeout(args.checker_timeout),
    )


def render_config(args: argparse.Namespace, *, which: Which = shutil.which) -> str:
    """Return the settings fragment as JSON, with every path absolute.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed options; ``--synapse-bin`` names the executable to resolve.
    which : Which, default=shutil.which
        Executable lookup; tests replace it.

    Returns
    -------
    str
        Indented JSON for SessionStart, Stop, PreCompact and PostCompact.

    Raises
    ------
    ValueError
        If an option is invalid, the checker is not a file or Synapse cannot be found.
    """
    target = build_target(args)
    if not target.checker.is_file():
        raise ValueError(f"the checker {str(target.checker)!r} is not a file")
    candidate = args.synapse_bin or "synapse"
    found = which(candidate)
    if found is None:
        raise ValueError(f"cannot resolve Synapse executable {candidate!r}")
    base = [
        "adapters",
        "claude-continuity-hook",
        "--checker",
        str(target.checker),
        "--seat",
        target.seat,
        "--ledger",
        str(target.ledger),
        "--session-log-dir",
        str(target.log_dir),
        "--coordination-root",
        str(target.coordination_root),
        "--checker-timeout",
        f"{target.timeout:g}",
    ]
    if target.hub_db is not None:
        base += ["--hub-db", str(target.hub_db)]
    binary = str(Path(found).expanduser().resolve())
    return json.dumps(hook_settings(binary, base), indent=2)


def run_hook(
    args: argparse.Namespace,
    *,
    stdin: TextIO,
    stdout: TextIO,
    launcher: Launcher = process_launch.run,
) -> int:
    """Answer one lifecycle event; every outcome exits 0.

    Parameters
    ----------
    args : argparse.Namespace
        Parsed options, including ``--event``.
    stdin : TextIO
        Stream the lifecycle event is read from.
    stdout : TextIO
        Stream the hook's reply is written to.
    launcher : Launcher, default=process_launch.run
        The process runner; tests replace it.

    Returns
    -------
    int
        Always 0: Claude Code would read 2 as "block".
    """
    try:
        if args.event not in EVENTS:
            raise ValueError(f"--event must be one of {', '.join(EVENTS)}, not {args.event!r}")
        text = reply(build_target(args), args.event, read_event(stdin.read()), launcher=launcher)
    except Exception as exc:  # a broken hook must warn, never block, so every error lands here
        text = json.dumps(
            {"systemMessage": f"Synapse continuity hook failed (never blocks): {exc}"}
        )
    if text:
        print(text, file=stdout)
    return 0


def _cmd_claude_continuity_hook(args: argparse.Namespace) -> int:
    """Print the settings fragment, or answer the event on stdin."""
    if args.print_config:
        try:
            print(render_config(args))
        except ValueError as exc:
            print(f"synapse adapters claude-continuity-hook: {exc}", file=sys.stderr)
            return 2
        return 0
    return run_hook(args, stdin=sys.stdin, stdout=sys.stdout)


def add_parser(subparsers: _SubParsers) -> None:
    """Register the nested ``adapters claude-continuity-hook`` command."""
    parser = subparsers.add_parser(
        "claude-continuity-hook",
        help="Run a continuity checker from Claude Code lifecycle hooks; never blocks on failure.",
    )
    parser.add_argument("--event", default=None, help=f"One of: {', '.join(EVENTS)}.")
    parser.add_argument("--checker", default=None, help="The continuity checker program.")
    parser.add_argument("--seat", default=None, help="The seat name GROUP/vendor-id.")
    parser.add_argument("--ledger", default=None, help="The seat's task ledger.")
    parser.add_argument(
        "--session-log-dir", default=None, help="Folder of the seat's session logs."
    )
    parser.add_argument(
        "--coordination-root", default=None, help="The coordination records the checker reads."
    )
    parser.add_argument("--hub-db", default=None, help="The hub event store, read only.")
    parser.add_argument(
        "--checker-timeout",
        default=str(DEFAULT_CHECKER_TIMEOUT),
        help=f"Seconds the checker may run (0 < value < {HOST_TIMEOUT}; default: 12).",
    )
    parser.add_argument(
        "--print-config",
        action="store_true",
        help="Print a mergeable Claude settings fragment instead of reading stdin.",
    )
    parser.add_argument(
        "--synapse-bin",
        default=None,
        help="Executable to resolve into the printed exec-form recipe.",
    )
    parser.set_defaults(func=_cmd_claude_continuity_hook)
