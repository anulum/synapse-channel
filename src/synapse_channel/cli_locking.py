# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — lease-serialising CLI commands (lock, release)
"""The lease-oriented ``synapse`` subcommands.

``lock`` acquires a finite hub lease before running a wrapped command and attempts
a bounded release afterwards. During the child it renews the original ownership
generation and stops the owned process on lease loss or an uncertain renewal.
``release`` manually
drops a claim the caller owns (the escape hatch for an ``--auto-release-on
manual`` claim). Both open their own short-lived client and watch for the hub's
grant/deny verdict rather than sharing the read-side query plumbing, so they live
here apart from the hub-query verbs; :func:`add_parsers` registers their
subparsers on the top-level CLI.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import signal
import sys
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import FrameType

from synapse_channel.cli_lock_acquisition import ClaimPacing, LockAcquisition, LockScope
from synapse_channel.cli_lock_process import run_locked_subprocess
from synapse_channel.cli_lock_release import LockRelease, valid_lock_timeouts
from synapse_channel.cli_lock_supervision import (
    finish_lock,
    supervise_locked_command,
)
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.cli_release import (
    _load_release_receipt as _load_release_receipt,
)
from synapse_channel.cli_release import (
    _receipt_freshness as _receipt_freshness,
)
from synapse_channel.cli_release import (
    _receipt_list as _receipt_list,
)
from synapse_channel.cli_release import (
    _release as _release,
)
from synapse_channel.cli_release import (
    _validate_release_receipt_identity as _validate_release_receipt_identity,
)
from synapse_channel.client.agent import SynapseAgent, default_hub_uri
from synapse_channel.git.ordinary_claim import (
    OrdinaryClaimScopeError,
    resolve_ordinary_claim_scope,
)

logger = logging.getLogger("synapse.lock")

AgentFactory = Callable[..., SynapseAgent]
LockRunner = Callable[[list[str]], Awaitable[int]]
_run_subprocess = run_locked_subprocess


def _lock_scope(
    task_id: str,
    paths: list[str],
) -> tuple[str, list[str], dict[str, object] | None]:
    """Resolve file scope while keeping pathless mutexes in separate namespaces."""
    if not paths:
        return task_id, paths, None
    resolved = resolve_ordinary_claim_scope(paths)
    if resolved is None:
        return "", paths, None
    return resolved.worktree, list(resolved.paths), resolved.path_identity


async def _lock(
    *,
    uri: str,
    name: str,
    task_id: str,
    command: list[str],
    paths: list[str],
    wait_timeout: float,
    agent_factory: AgentFactory = SynapseAgent,
    token: str | None = None,
    runner: LockRunner = _run_subprocess,
    retry_interval: float = 1.0,
    ready_timeout: float = 5.0,
    attempts: int = 40,
    poll_interval: float = 0.05,
    release_timeout: float | None = None,
) -> int:
    """Supervise ``command`` under its original lease, then confirm release.

    The hub grants only one live lease per task id, so wrapping a commit in
    ``synapse lock <project>:git -- git push`` defers participating contenders
    while that lease remains live. The acquisition client disconnects before the
    child starts. Short-lived same-owner connections renew only the original
    live epoch. Loss or unknown renewal stops the owned command before bounded
    cleanup. External effects still require resource-side fencing.
    A lock with no explicit ``paths`` is a
    pure named mutex: its claim is namespaced to its own task id, so two different
    locks never contend (one repo's ``:git`` push-lock cannot block another repo's
    lock). Passing ``paths`` opts into shared file-scope overlap instead.

    Parameters
    ----------
    uri : str
        Hub endpoint to connect to.
    name : str
        Identity that acquires and releases the lock.
    task_id : str
        The lease key, e.g. ``"quantum:git"``.
    command : list[str]
        The command to supervise after confirmed acquisition.
    paths : list[str]
        Optional file-scope paths to lock alongside the id.
    wait_timeout : float
        Seconds to keep retrying while another agent holds the lease; ``0`` fails fast.
    agent_factory : AgentFactory, default=SynapseAgent
        Factory for the client agent; injectable for testing.
    token : str | None, default=None
        Shared-secret token for a secured hub.
    runner : LockRunner, default=_run_subprocess
        Coroutine that runs the command; injectable for testing.
    retry_interval : float, default=1.0
        Seconds to wait between denied claim attempts.
    ready_timeout : float, default=5.0
        Seconds to wait for the hub connection readiness event.
    attempts : int, default=40
        Claim verdict polling attempts per claim request.
    poll_interval : float, default=0.05
        Seconds to wait between verdict polls.
    release_timeout : float | None, default=None
        Seconds per renewal or release confirmation exchange; ``None`` keeps
        the default bound (``attempts`` polls). Renewal is additionally capped
        by the remaining confirmed lifetime and termination allowance.

    Returns
    -------
    int
        Preserve a nonzero command exit. A successful command returns ``0`` only
        after confirmed cleanup, ``1`` after an explicit release refusal, or
        ``3`` when cleanup is uncertain. Invalid timeouts return ``2`` before
        acquisition; unreachable or refused acquisition returns ``1``. A claim
        that was sent and never answered returns ``3``, because the hub may
        have granted it.
    """
    reply_timeout = release_timeout if release_timeout is not None else attempts * poll_interval
    if not valid_lock_timeouts(wait_timeout, ready_timeout, reply_timeout):
        print(
            "lock: timeouts must be finite; readiness and release must be within (0, 300]",
            file=sys.stderr,
        )
        return 2
    try:
        scope = LockScope(*_lock_scope(task_id, paths))
    except OrdinaryClaimScopeError as exc:
        print(f"Could not acquire lock '{task_id}': {exc}")
        return 1

    release = LockRelease(
        uri=uri,
        name=name,
        task_id=task_id,
        initial_epoch=None,
        token=token,
        agent_factory=agent_factory,
        ready_timeout=ready_timeout,
        reply_timeout=reply_timeout,
        pinned_epoch=True,
    )
    release.renewal_paths = tuple(scope.paths)
    pacing = ClaimPacing(wait_timeout, retry_interval, attempts, poll_interval)
    acquisition = LockAcquisition(release, scope, pacing)
    child_code: int | None = None
    try:
        lease = await acquisition.acquire()
        if isinstance(lease, int):
            return lease
        child_code = await supervise_locked_command(
            command,
            runner,
            release,
            hub_id=acquisition.agent.hub_id,
            session=lease.session,
            duration=lease.duration,
            acquired_at=lease.acquired_at,
        )
    finally:
        cleanup_code = await finish_lock(
            acquisition.agent,
            acquisition.listener,
            release if release.initial_epoch is not None else None,
            child_code,
        )
    return child_code or cleanup_code


def _cmd_lock(args: argparse.Namespace) -> int:
    """Dispatch the ``lock`` subcommand."""
    for path in args.paths or []:
        if "," in path and not Path(path).exists():
            print(
                f"lock: --paths takes one path per flag; {path!r} contains a comma "
                "and names no existing path. Repeat --paths for each path.",
                file=sys.stderr,
            )
            return 2
    return asyncio.run(_run_lock_cli(args))


async def _run_lock_cli(args: argparse.Namespace) -> int:
    """Defer ordinary POSIX termination until the command and lease finish."""
    operation = _lock(
        uri=args.uri,
        name=args.name,
        task_id=args.task_id,
        command=args.command,
        paths=args.paths or [],
        wait_timeout=args.wait_timeout,
        token=args.token,
        ready_timeout=args.ready_timeout,
        release_timeout=args.release_timeout,
    )
    if (
        os.name != "posix"
        or threading.current_thread() is not threading.main_thread()
        or signal.getsignal(signal.SIGTERM) != signal.SIG_DFL
    ):
        return await operation

    loop = asyncio.get_running_loop()
    task = asyncio.create_task(operation)
    requested = False

    def terminate(_signum: int, _frame: FrameType | None) -> None:
        nonlocal requested
        if not requested:
            requested = True
            loop.call_soon_threadsafe(task.cancel)

    signal.signal(signal.SIGTERM, terminate)
    try:
        return await task
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        if requested:
            # The parent must still observe death by signal after bounded cleanup.
            os.kill(os.getpid(), signal.SIGTERM)


def _cmd_release(args: argparse.Namespace) -> int:
    """Dispatch the ``release`` subcommand: manually drop an owned claim."""
    return asyncio.run(
        _release(
            uri=args.uri,
            name=args.name,
            task_id=args.task_id,
            evidence=args.evidence,
            artifacts=args.artifacts,
            known_failures=args.known_failures,
            changed_files=args.changed_files,
            generated_artifacts=args.generated_artifacts,
            approvals=args.approvals,
            confidence=args.confidence,
            freshness_seconds=args.freshness_seconds,
            receipt=args.receipt,
            receipt_json=args.receipt_json,
            token=args.token,
            ready_timeout=args.ready_timeout,
            reply_timeout=getattr(args, "reply_timeout", 30.0),
            idem_key=getattr(args, "idem_key", None),
            request_digest=getattr(args, "request_digest", None),
            confirm_only=getattr(args, "confirm_only", False),
        )
    )


def add_parsers(subparsers: _SubParsers) -> None:
    """Register the ``lock`` and ``release`` subparsers on the top-level CLI."""
    lock = subparsers.add_parser("lock", help="Supervise a command under a renewed, fenced lease.")
    lock.add_argument("task_id")
    lock.add_argument(
        "command", nargs="+", help="The command to start after lease acquisition (after --)."
    )
    lock.add_argument("--name", default="USER")
    lock.add_argument(
        "--paths", action="append", default=None, help="File-scope paths to lock (repeatable)."
    )
    lock.add_argument(
        "--wait-timeout",
        type=float,
        default=30.0,
        help="Seconds to keep retrying while another agent holds the lease; 0 fails fast.",
    )
    lock.add_argument(
        "--release-timeout",
        type=float,
        default=None,
        metavar="SECONDS",
        help=(
            "Seconds per bounded renewal, release or read-only confirmation exchange "
            "(default ~2s; 0 < seconds <= 300). Lease TTL remains the backstop. Distinct from "
            "--wait-timeout, which bounds ACQUIRING the lease."
        ),
    )
    lock.add_argument("--uri", default=default_hub_uri())
    lock.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    lock.add_argument(
        "--ready-timeout", type=float, default=5.0, help="Seconds to await hub readiness."
    )
    lock.set_defaults(func=_cmd_lock)

    release = subparsers.add_parser(
        "release", help="Manually drop a claim you own (e.g. an --auto-release-on manual claim)."
    )
    release.add_argument("task_id")
    release.add_argument(
        "--name", default="USER", help="The releasing identity; must own the claim."
    )
    release.add_argument("--uri", default=default_hub_uri())
    release.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    release.add_argument(
        "--evidence",
        action="append",
        default=[],
        help="Evidence line for the release receipt, such as a command and result.",
    )
    release.add_argument(
        "--artifact",
        dest="artifacts",
        action="append",
        default=[],
        help="Artifact path or URI attached to the release receipt.",
    )
    release.add_argument(
        "--known-failure",
        dest="known_failures",
        action="append",
        default=[],
        help="Known remaining failure or limitation attached to the release receipt.",
    )
    release.add_argument(
        "--changed-file",
        dest="changed_files",
        action="append",
        default=[],
        help="Changed file path attached to the release receipt.",
    )
    release.add_argument(
        "--generated-artifact",
        dest="generated_artifacts",
        action="append",
        default=[],
        help="Generated artifact path attached to the release receipt.",
    )
    release.add_argument(
        "--approval",
        dest="approvals",
        action="append",
        default=[],
        help="Approval or review reference attached to the release receipt.",
    )
    release.add_argument(
        "--confidence",
        default="",
        help="Caller-supplied confidence label for the release receipt.",
    )
    release.add_argument(
        "--freshness-seconds",
        type=float,
        default=None,
        help="Age in seconds of the newest evidence attached to the receipt.",
    )
    release.add_argument(
        "--receipt",
        default=None,
        help="Verified release receipt JSON produced by 'synapse verify-release'.",
    )
    release.add_argument(
        "--receipt-json",
        action="store_true",
        help="Print the release receipt as JSON after the hub confirms release.",
    )
    release.add_argument(
        "--ready-timeout", type=float, default=5.0, help="Seconds to await hub readiness."
    )
    release.add_argument(
        "--reply-timeout",
        type=float,
        default=30.0,
        help="Bound each complete send/reply exchange (0 < seconds <= 300).",
    )
    release.add_argument(
        "--idem-key", default=None, help="Unique release operation key; generated when omitted."
    )
    release.add_argument(
        "--request-digest",
        default=None,
        help="Original SHA-256 fingerprint; required with --confirm-only.",
    )
    release.add_argument(
        "--confirm-only",
        action="store_true",
        help="Read the exact durable result without sending another release.",
    )
    release.set_defaults(func=_cmd_release)
