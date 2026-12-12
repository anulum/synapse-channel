# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — `synapse ledger`: show the session ledger, snapshot the host, restore seats
"""``synapse ledger``: show, snapshot and restore this host's sessions; install its timer.

The v0 files of the interim tool can be read as v1 events.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
from pathlib import Path

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.session_ledger import (
    LedgerError,
    Row,
    fold,
    ledger_dir,
    read_events,
    read_v0,
)

USAGE_EXIT_CODE = 2
"""Exit code for a ledger that cannot be read here."""

HOST_UNREADABLE_EXIT_CODE = 3
"""Exit code for a snapshot that could not read the host; nothing was written."""


def add_parsers(subparsers: _SubParsers) -> None:
    """Register ``ledger``: show, snapshot, screen, restore, install-timer, drill, read-v0."""
    from synapse_channel.cli_ledger_restore import add_restore_parser

    parser = subparsers.add_parser("ledger", help="Show this host's session ledger.")
    nested = parser.add_subparsers(dest="ledger_command", required=True)
    show = nested.add_parser("show", help="One line per row: open rows, or every row with --all.")
    show.add_argument("--all", action="store_true", help="Show ended rows too.")
    show.add_argument("--boot", default=None, help="Only rows of this boot id.")
    show.add_argument("--json", action="store_true", help="Print the rows as JSON.")
    show.set_defaults(func=_cmd_show)
    snapshot = nested.add_parser(
        "snapshot", help="Record the agent sessions that run on this host now (one pass)."
    )
    snapshot.add_argument("--tmux-bin", default="tmux", help="The tmux executable to read.")
    snapshot.set_defaults(func=_cmd_snapshot)
    screen = nested.add_parser(
        "screen", help="Print the last lines a seat's pane showed, where this host keeps them."
    )
    screen.add_argument("row_id", help="The ledger row (BOOT:PID:TICKS), as `ledger show` lists.")
    screen.set_defaults(func=_cmd_screen)
    add_restore_parser(nested)
    timer = nested.add_parser(
        "install-timer",
        help="Write the user units that take a snapshot on a timer (Linux, systemd).",
    )
    timer.add_argument(
        "--synapse-bin", default=None, help="The synapse executable the units run; PATH lookup."
    )
    timer.add_argument("--tmux-bin", default="tmux", help="The tmux executable the snapshot reads.")
    timer.add_argument(
        "--interval", type=int, default=60, help="Seconds between snapshots, 60 to 3600."
    )
    timer.add_argument(
        "--start", action="store_true", help="Then daemon-reload and enable the timer now."
    )
    timer.add_argument(
        "--drill", action="store_true", help="Also install the daily restore drill and its timer."
    )
    timer.set_defaults(func=_cmd_install_timer)
    drill = nested.add_parser(
        "drill",
        help="Start, cut and restore a throwaway seat in isolation (Linux, tmux), about a minute.",
    )
    drill.add_argument("--synapse-bin", default="synapse", help="The synapse executable to drill.")
    drill.add_argument("--tmux-bin", default="tmux", help="The tmux executable to drill with.")
    drill.set_defaults(func=_cmd_drill)
    v0 = nested.add_parser(
        "read-v0", help="Read an interim v0 event file as v1 events; writes nothing."
    )
    v0.add_argument("path", type=Path, help="The v0 events file (events-YYYY-MM.jsonl).")
    v0.set_defaults(func=_cmd_read_v0)


def _selected(args: argparse.Namespace, directory: Path) -> list[Row]:
    """Return the rows ``show`` prints: open ones, or all, of one boot if asked."""
    events = read_events(directory) if directory.is_dir() else iter(())
    boot = f"{args.boot}:" if args.boot else ""
    return [
        row
        for row in fold(events).values()
        if (args.all or row.open) and row.row_id.startswith(boot)
    ]


def _line(row: Row) -> str:
    """Return one row as a line: identity, vendor, launcher, state, native id, row id."""
    start, end = row.start, row.end or {}
    state = "open" if row.open else str(end.get("end_kind") or end.get("event"))
    native = row.observed.get("native_session_id") or start.get("native_session_id") or "-"
    return (
        f"{start.get('identity') or '-'}  {start.get('vendor') or '-'}  "
        f"{start.get('launcher') or '-'}  {state}  {native}  {row.row_id}"
    )


def _cmd_show(args: argparse.Namespace) -> int:
    """Print the ledger's rows."""
    try:
        directory = ledger_dir()
    except LedgerError as exc:
        print(f"synapse ledger: {exc}")
        return USAGE_EXIT_CODE
    rows = _selected(args, directory)
    if args.json:
        print(json.dumps([row.__dict__ for row in rows], indent=1, sort_keys=True))
    else:
        for row in rows:
            print(_line(row))
    return 0


def _cmd_snapshot(args: argparse.Namespace) -> int:
    """Record what runs on this host now; on a failed read, write nothing."""
    from synapse_channel.ledger_placement import NO_PLACEMENT, load_placement, placement_path
    from synapse_channel.ledger_screens import load_screens, screens_path
    from synapse_channel.session_ledger_collect import CollectError, Host, collect, read_procs

    try:
        placement = load_placement(placement_path(os.environ), socket.gethostname())
    except ValueError as exc:
        # A placement file in error never stops the ledger: no placement is recorded.
        print(f"synapse ledger: no placement recorded: {exc}")
        placement = NO_PLACEMENT
    try:
        screens = load_screens(screens_path(os.environ), socket.gethostname())
    except ValueError as exc:
        # Neither does a screens file in error: no screen is kept.
        print(f"synapse ledger: no screens kept: {exc}")
        screens = None
    try:
        directory = ledger_dir()
        home = os.environ.get("HOME")
        found = collect(
            directory,
            Host(
                read_procs(),
                tmux_bin=args.tmux_bin,
                home=Path(home) if home else None,
                placement=placement,
                screens=screens,
            ),
        )
    except CollectError as exc:
        print(f"synapse ledger: the host could not be read, nothing was written: {exc}")
        return HOST_UNREADABLE_EXIT_CODE
    except LedgerError as exc:
        print(f"synapse ledger: {exc}")
        return USAGE_EXIT_CODE
    print(
        f"synapse ledger: {found.rows} session(s); {found.started} started, "
        f"{found.observed} observed, {found.ended} ended"
    )
    return 0


def _cmd_screen(args: argparse.Namespace) -> int:
    """Print one row's kept screen; exit 1 when this host keeps none for it."""
    from synapse_channel.ledger_screens import read_screen

    try:
        directory = ledger_dir()
    except LedgerError as exc:
        print(f"synapse ledger: {exc}")
        return USAGE_EXIT_CODE
    text = read_screen(directory, args.row_id)
    if text is None:
        print(f"synapse ledger: no screen is kept for {args.row_id}")
        return 1
    sys.stdout.write(text)
    return 0


def _cmd_install_timer(args: argparse.Namespace) -> int:
    """Write the snapshot service and timer; enable the timer with ``--start``."""
    from synapse_channel.service_setup import install_ledger_timer

    if not sys.platform.startswith("linux"):
        print("synapse ledger: the timer is a systemd user unit; this host is not Linux")
        return USAGE_EXIT_CODE
    result = install_ledger_timer(
        synapse_bin=args.synapse_bin,
        tmux_bin=args.tmux_bin,
        interval=args.interval,
        start=args.start,
        drill=args.drill,
    )
    for line in result.lines:
        print(line)
    return 0 if result.ok else 1


def _record_drill(result: dict[str, object]) -> str | None:
    """Append the drill's result to ``drills.jsonl`` in the ledger; return why not, if not."""
    from synapse_channel.core.private_dir import ensure_private_dir

    try:
        directory = ledger_dir()
        ensure_private_dir(directory, parents=True, purpose="session ledger")
        fd = os.open(directory / "drills.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    except (LedgerError, OSError) as exc:
        return str(exc)
    try:
        os.write(fd, (json.dumps(result, sort_keys=True) + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    return None


def _cmd_drill(args: argparse.Namespace) -> int:
    """Run one restore drill; exit 0 when it passed, 1 when it failed, 2 when it cannot run."""
    import shutil
    import tempfile
    import time

    from synapse_channel.ledger_drill import Drill, run_drill
    from synapse_channel.session_ledger import shared_tree

    if not sys.platform.startswith("linux"):
        print("synapse ledger drill: the seat holder needs Linux; this host is not Linux")
        return USAGE_EXIT_CODE
    synapse, tmux = shutil.which(args.synapse_bin), shutil.which(args.tmux_bin)
    if synapse is None or tmux is None:
        missing = args.synapse_bin if synapse is None else args.tmux_bin
        print(f"synapse ledger drill: {missing} is not an executable on PATH")
        return USAGE_EXIT_CODE
    base = Path(tempfile.gettempdir())
    if shared_tree(base.resolve()) is not None:
        print(f"synapse ledger drill: {base} lies in a git or coordination tree; set TMPDIR")
        return USAGE_EXIT_CODE
    result = run_drill(
        Drill(synapse, tmux),
        base=base,
        environ=os.environ,
        report=lambda line: print(line, flush=True),
    )
    record = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": socket.gethostname(),
        **result.as_dict(),
    }
    why = _record_drill(record)
    if why:
        print(f"synapse ledger drill: the result was not recorded: {why}")
    verdict = "passed" if result.ok else f"FAILED at {result.step}"
    print(f"synapse ledger drill: {verdict} in {result.seconds:.0f} s")
    return 0 if result.ok else 1


def _cmd_read_v0(args: argparse.Namespace) -> int:
    """Print a v0 file's events as v1 events, one JSON object per line."""
    try:
        events = list(read_v0(args.path))
    except OSError as exc:
        print(f"synapse ledger: cannot read {args.path}: {exc.strerror or exc}")
        return USAGE_EXIT_CODE
    for event in events:
        print(json.dumps(event, sort_keys=True, ensure_ascii=False))
    return 0
