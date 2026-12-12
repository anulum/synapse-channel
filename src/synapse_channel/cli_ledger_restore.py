# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — `synapse ledger restore`: plan the cut seats, and start them on request
"""``synapse ledger restore``: which seats a crash or reboot cut, and their start.

Without ``--execute`` the command is a dry run. It reads the host in memory and
writes nothing at all: no ledger line, no ``seq``, no ``current.json``, no
``boots/`` file and no lock. It prints each identity's last row with what a run
would do with it, the headroom limits it would wait for, and the names of the
environment variables a seat's child would get and would not, never their
values. It also counts stale token files a cut holder left, and prints only
that count. A file younger than the marker wait plus 120 seconds is not counted.

With ``--execute`` it holds ``restore.lock`` and, while holding it, removes
those stale token files, then takes a real snapshot and starts the planned
seats one at a time (see :mod:`synapse_channel.restore_run`). It restores agent
sessions only; it never arranges windows.
"""

from __future__ import annotations

import argparse
import asyncio
import functools
import json
import os
import shutil
import socket
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from itertools import chain
from pathlib import Path
from typing import Any

from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.client.agent import default_hub_uri
from synapse_channel.core import process_launch
from synapse_channel.core.private_dir import ensure_private_dir
from synapse_channel.ledger_placement import Placement, load_placement, open_seats, placement_path
from synapse_channel.restore_grace import HubGrace
from synapse_channel.restore_pacing import Limits, config_path, describe, load_limits, read_host
from synapse_channel.restore_plan import START, Entry, Scope, plan, previous_boot
from synapse_channel.restore_profiles import NO_PROFILES, Profiles, load_profiles, profiles_path
from synapse_channel.restore_run import (
    Outcome,
    RestoreBusyError,
    Run,
    child_environ,
    execute,
    recheck,
    restore_lock,
)
from synapse_channel.seat_hold import (
    SEAT_LIVE_EXIT_CODE,
    default_marker_dir,
    nonces_of_live_holders,
    sweep_stale_token_files,
)
from synapse_channel.seat_restore import MARKER_WAIT_SECONDS
from synapse_channel.session_ledger import (
    LedgerError,
    Row,
    fold,
    ledger_dir,
    pid_starttime,
    read_events,
)
from synapse_channel.session_ledger_collect import (
    CollectError,
    Host,
    collect,
    read_procs,
    running_identities,
    survey,
)

USAGE_EXIT_CODE = 2
HOST_UNREADABLE_EXIT_CODE = 3
TOKEN_SWEEP_MARGIN_SECONDS = 120.0
"""How long after the marker wait a token file is still too young to sweep."""
TMUX_PROBE_TIMEOUT_SECONDS = 10.0
"""How long ``tmux has-session`` may take before the name counts as taken."""


def add_restore_parser(nested: _SubParsers) -> None:
    """Register ``ledger restore``."""
    restore = nested.add_parser(
        "restore",
        help="Show the seats a crash or reboot cut (a dry run); start them with --execute.",
    )
    restore.add_argument(
        "--boot", default=None, help="Read the cut rows of this boot id, not the previous boot's."
    )
    restore.add_argument(
        "--only",
        action="append",
        default=[],
        metavar="IDENTITY",
        help="Only this identity (repeatable); it may then start a row that needs its name.",
    )
    restore.add_argument("--json", action="store_true", help="Print the plan as JSON.")
    restore.add_argument(
        "--execute", action="store_true", help="Start the planned seats; otherwise write nothing."
    )
    restore.add_argument("--uri", default=default_hub_uri(), help="The hub the seats hold.")
    restore.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    restore.add_argument("--token-file", default=None, help="Read the token from this file.")
    restore.add_argument("--tmux-bin", default="tmux", help="The tmux executable.")
    restore.add_argument(
        "--synapse-bin", default="synapse", help="The synapse executable seats are started with."
    )
    restore.set_defaults(func=_cmd_restore)


@dataclass(frozen=True)
class View:
    """The ledger's rows with this snapshot folded in, and who runs now."""

    rows: dict[str, Row]
    live: frozenset[str]
    boot: str


def dry_view(directory: Path, host: Host, host_name: str) -> View:
    """Return the view a snapshot would give, holding its events in memory only."""
    events, snapshot = survey(directory, host)
    written = [{"host": host_name, "boot_id": host.boot, **event} for event in events]
    stored = read_events(directory) if directory.is_dir() else iter(())
    return View(fold(chain(stored, written)), running_identities(snapshot), host.boot)


def written_view(directory: Path, host: Host) -> View:
    """Take a real snapshot and return the view from the ledger."""
    found = collect(directory, host)
    return View(fold(read_events(directory)), found.identities, host.boot)


def process_alive(row: Row) -> bool:
    """Return whether the row's process runs, by its PID and start ticks."""
    pid, ticks = row.start.get("pid"), row.start.get("pid_starttime")
    return isinstance(pid, int) and ticks is not None and pid_starttime(pid) == ticks


def tmux_attached(tmux_bin: str, name: str) -> bool:
    """Return whether a tmux client shows session ``name``.

    A tmux server that does not answer in time may have a client on it, so
    the session counts as shown and no window is opened for it.
    """
    try:
        done = process_launch.run(
            [tmux_bin, "list-clients", "-t", f"={name}", "-F", "#{client_pid}"],
            stdout=process_launch.PIPE,
            stderr=process_launch.PIPE,
            timeout=TMUX_PROBE_TIMEOUT_SECONDS,
        )
    except OSError:
        return False
    except process_launch.TimeoutExpired:
        return True
    return done.returncode == 0 and bool(done.stdout.strip())


def tmux_taken(tmux_bin: str, name: str) -> bool:
    """Return whether a tmux session of exactly this name exists.

    A tmux server that does not answer within ``TMUX_PROBE_TIMEOUT_SECONDS``
    may still hold the name, so the name counts as taken and nothing starts
    into it.
    """
    try:
        done = process_launch.run(
            [tmux_bin, "has-session", "-t", f"={name}"],
            stdout=process_launch.PIPE,
            stderr=process_launch.PIPE,
            timeout=TMUX_PROBE_TIMEOUT_SECONDS,
        )
    except OSError:
        return False
    except process_launch.TimeoutExpired:
        return True
    return done.returncode == 0


def build_plan(
    view: View,
    *,
    host_name: str,
    boot: str | None,
    only: list[str],
    taken: Callable[[str], bool],
    profiles: Profiles = NO_PROFILES,
) -> tuple[list[Entry], Scope]:
    """Return the plan for this view and the scope it was made for, with this host's profiles."""
    chosen = boot or previous_boot(view.rows.values(), view.boot)
    scope = Scope(host_name, view.boot, chosen, by_default=boot is None, only=frozenset(only))
    entries = plan(
        view.rows,
        scope,
        live=view.live,
        alive=process_alive,
        cwd_exists=os.path.isdir,
        tmux_taken=taken,
        profiles=profiles,
    )
    return entries, scope


def environment_summary(environ: Mapping[str, str], token: str | None) -> dict[str, list[str]]:
    """Return the names a seat's child gets and the names it does not, never a value."""
    env, dropped = child_environ(environ, Entry("P/seat", "", START), token)
    return {"passes": sorted(env), "drops": dropped}


def _process_uid(pid: int) -> int | None:
    """Return the user id of process ``pid``, or ``None`` when it cannot be stated."""
    try:
        return (Path("/proc") / str(pid)).stat().st_uid
    except OSError:
        return None


def _live_holder_nonces() -> frozenset[str] | None:
    """Return nonces of this user's live seat holders, read in memory only.

    ``None`` means this host's process table cannot be read: it is missing (no
    ``/proc``), or it does not show this very process with its owner. Then no
    holder can be ruled out.
    """
    try:
        procs = read_procs()
    except OSError:
        return None
    if os.getpid() not in procs or _process_uid(os.getpid()) is None:
        return None
    commands = {pid: proc.argv for pid, proc in procs.items()}
    return nonces_of_live_holders(commands, uid=os.geteuid(), owner_of=_process_uid)


def _sweep_token_files(*, execute: bool) -> int | None:
    """Count token files old enough to sweep; remove them only when executing.

    ``None`` means the sweep did not run, because no live holder could be ruled
    out, so no file was counted or removed.
    """
    live = _live_holder_nonces()
    if live is None:
        return None
    return sweep_stale_token_files(
        default_marker_dir(),
        live,
        execute=execute,
        minimum_age=MARKER_WAIT_SECONDS + TOKEN_SWEEP_MARGIN_SECONDS,
    )


def _host(args: argparse.Namespace) -> Host:
    home = os.environ.get("HOME")
    return Host(read_procs(), tmux_bin=args.tmux_bin, home=Path(home) if home else None)


def _entry_line(entry: Entry) -> str:
    start = (
        f"  {' '.join(entry.command)}  in {entry.cwd}  tmux {entry.session}"
        if entry.state == START
        else ""
    )
    profile = f"  profile {entry.profile}" if entry.profile else ""
    return f"{entry.identity}  {entry.state}  {entry.vendor or '-'}  {entry.row_id}{start}{profile}"


def _print_plan(
    args: argparse.Namespace,
    scope: Scope,
    entries: list[Entry],
    head: Mapping[str, Any],
) -> None:
    if args.json:
        return
    which = "the previous boot" if scope.by_default else "the boot named"
    mode = "executing" if args.execute else "dry run, nothing is written"
    print(f"synapse ledger restore ({mode}) on {scope.host}: boot {scope.boot or '-'} ({which})")
    print(f"headroom: {head['headroom']}")
    for note in head["notes"]:
        print(f"note: {note}")
    env = head["environment"]
    print(f"environment: passes {', '.join(env['passes'])}; drops {', '.join(env['drops']) or '-'}")
    for entry in entries:
        print(_entry_line(entry))
    stale = head["stale_token_files"]
    print(
        "stale token files: not checked (this host's process table cannot be read)"
        if stale is None
        else f"stale token files: {stale}"
    )
    print(f"placement: {head['placement']}")
    print(f"{sum(entry.state == START for entry in entries)} to start")


def _document(
    args: argparse.Namespace, scope: Scope, entries: list[Entry], head: Mapping[str, Any]
) -> dict[str, Any]:
    return {
        "mode": "execute" if args.execute else "dry run",
        "host": scope.host,
        "boot": scope.boot,
        "boot_by_default": scope.by_default,
        "current_boot": scope.current_boot,
        **head,
        "entries": [entry.as_dict() for entry in entries],
    }


def _cmd_restore(args: argparse.Namespace) -> int:
    """Plan the restore; start the planned seats with ``--execute``."""
    host_name = socket.gethostname()
    synapse_bin = shutil.which(args.synapse_bin)
    try:
        directory = ledger_dir()
        limits, notes = load_limits(config_path(os.environ), host_name)
        profiles = load_profiles(profiles_path(os.environ), host_name)
        placement = load_placement(placement_path(os.environ), host_name)
    except (LedgerError, ValueError) as exc:
        print(f"synapse ledger restore: {exc}")
        return USAGE_EXIT_CODE
    if synapse_bin is None:
        print(f"synapse ledger restore: {args.synapse_bin} is not an executable on PATH")
        return USAGE_EXIT_CODE
    head: dict[str, Any] = {
        "headroom": describe(limits),
        "limits": asdict(limits),
        "notes": notes,
        "environment": environment_summary(os.environ, args.token),
        "placement": placement.adapter,
    }
    if not args.execute:
        head["stale_token_files"] = _sweep_token_files(execute=False)
        return _dry_run(args, directory, host_name, head, profiles)
    try:
        ensure_private_dir(directory, parents=True, purpose="session ledger")
        with restore_lock(directory):
            head["stale_token_files"] = _sweep_token_files(execute=True)
            return _execute(
                args, directory, host_name, head, limits, synapse_bin, profiles, placement
            )
    except RestoreBusyError as exc:
        print(f"synapse ledger restore: {exc}; this run stops")
        return SEAT_LIVE_EXIT_CODE


def _dry_run(
    args: argparse.Namespace,
    directory: Path,
    host_name: str,
    head: Mapping[str, Any],
    profiles: Profiles,
) -> int:
    taken = functools.partial(tmux_taken, args.tmux_bin)
    try:
        view = dry_view(directory, _host(args), host_name)
    except CollectError as exc:
        print(f"synapse ledger restore: the host could not be read: {exc}")
        return HOST_UNREADABLE_EXIT_CODE
    entries, scope = build_plan(
        view, host_name=host_name, boot=args.boot, only=args.only, taken=taken, profiles=profiles
    )
    _print_plan(args, scope, entries, head)
    if args.json:
        print(json.dumps(_document(args, scope, entries, head), indent=1, sort_keys=True))
    return 0


async def _with_signals(entries: Sequence[Entry], run: Run) -> tuple[int, list[Outcome]]:
    """Run :func:`execute` with ``SIGINT`` and ``SIGTERM`` noted by the run's interrupt.

    The first signal starts no further seat and lets the one in flight finish;
    a second ends that seat's process group. The run then exits 130.
    """
    with run.interrupt.installed(asyncio.get_running_loop()):
        return await execute(entries, run)


def _execute(
    args: argparse.Namespace,
    directory: Path,
    host_name: str,
    head: Mapping[str, Any],
    limits: Limits,
    synapse_bin: str,
    profiles: Profiles,
    placement: Placement,
) -> int:
    taken = functools.partial(tmux_taken, args.tmux_bin)

    def fresh() -> tuple[dict[str, Row], frozenset[str]]:
        view = written_view(directory, _host(args))
        return view.rows, view.live

    try:
        view = written_view(directory, _host(args))
    except (CollectError, LedgerError) as exc:
        print(f"synapse ledger restore: the host could not be read or recorded: {exc}")
        return HOST_UNREADABLE_EXIT_CODE
    entries, scope = build_plan(
        view, host_name=host_name, boot=args.boot, only=args.only, taken=taken, profiles=profiles
    )
    _print_plan(args, scope, entries, head)
    from synapse_channel.client.agent import SynapseAgent

    report: Callable[[str], None] = functools.partial(
        print, file=sys.stderr if args.json else sys.stdout, flush=True
    )
    run = Run(
        directory=directory,
        environ=os.environ,
        uri=args.uri,
        synapse_bin=synapse_bin,
        tmux_bin=args.tmux_bin,
        limits=limits,
        grace=HubGrace(
            f"{host_name}-restore-planner", uri=args.uri, token=args.token, factory=SynapseAgent
        ),
        token=args.token,
        read=read_host,
        recheck=functools.partial(recheck, snapshot=fresh, tmux_taken=taken),
        report=report,
    )
    code, outcomes = (
        asyncio.run(_with_signals(entries, run))
        if any(e.state == START for e in entries)
        else (0, [])
    )
    started = {outcome.identity for outcome in outcomes if outcome.state == "started"}
    for line in open_seats(
        [(entry.session, entry.placement) for entry in entries if entry.identity in started],
        placement=placement,
        argvs={pid: proc.argv for pid, proc in read_procs().items()} if started else {},
        attached=functools.partial(tmux_attached, args.tmux_bin),
        tmux_bin=args.tmux_bin,
    ):
        report(line)
    if args.json:
        document = _document(args, scope, entries, head)
        document.update({"outcomes": [asdict(item) for item in outcomes], "exit_code": code})
        print(json.dumps(document, indent=1, sort_keys=True))
    return code
