# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — granted first-use allowance starts
"""Run one explicitly granted start while its account's seat holds an idle slot."""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from synapse_channel.core.allowance_clock import (
    ALLOWANCE_CLOCK_OPERATION,
    AllowanceClockRefused,
    AllowanceClockRequest,
    allowance_clock_request,
)
from synapse_channel.core.allowance_snapshot import label
from synapse_channel.core.secure_path import assert_owner_only_dir_path
from synapse_channel.operations.allowance_clock_transport import ClockTransport, reserve_clock_seat
from synapse_channel.operations.runner import (
    AUTHORITY_SOURCE,
    OperationRunRefused,
    RunPlan,
    RunReport,
    authorised,
    inquire,
    load_grants,
    recheck_plan,
)
from synapse_channel.operations.runner_journal import read_record, run_directory, write_record


@dataclass(frozen=True)
class ClockExecution:
    """Private evidence, operator grants and the end-to-end transport deadline."""

    store: Path
    grants: Path
    timeout: float = 60.0


def clock_run_journal(store: Path) -> Path:
    """Keep one durable attempt namespace beside the canonical owner ledger."""
    return store.resolve().parent / "allowance-clock-runs"


def _require_current(
    run: RunPlan,
    request: AllowanceClockRequest,
    execution: ClockExecution,
    now: float,
) -> None:
    current = allowance_clock_request(
        execution.store, request.account, now=datetime.fromtimestamp(now, UTC)
    )
    if current != request:
        raise AllowanceClockRefused("the clock request changed before the seat was ready")
    if not authorised(
        load_grants(execution.grants), subject=request.binding.seat, row=run.row, now=now
    ):
        raise AllowanceClockRefused("the bound seat has no current operation-execute grant")


def _check_plan(run: RunPlan, request: AllowanceClockRequest) -> None:
    if (
        run.row.operation != ALLOWANCE_CLOCK_OPERATION
        or run.row.transport != "cli"
        or run.row.effects != ("execute",)
        or (run.row.host, run.row.vendor) != (request.binding.host, request.vendor)
        or run.argv != (run.executable, *run.row.argv(request.arguments())[1:])
    ):
        raise AllowanceClockRefused("the adapter plan differs from the exact granted clock request")


def _record_start(
    directory: Path,
    run: RunPlan,
    request: AllowanceClockRequest,
    authority: str,
    now: float,
) -> None:
    try:
        write_record(
            directory,
            "start.json",
            {
                "operation_id": request.operation_id,
                "operation": ALLOWANCE_CLOCK_OPERATION,
                "account": request.account,
                "seat": request.binding.seat,
                "bucket": request.binding.bucket,
                "episode_id": request.episode_id,
                "reading_id": request.reading_id,
                "row": list(run.row.key),
                "authority": authority,
                "started_at": now,
            },
        )
    except FileExistsError:
        raise AllowanceClockRefused(
            "this allowance recovery already has a recorded attempt"
        ) from None


def _previous_attempt(journal: Path, request: AllowanceClockRequest) -> RunReport | None:
    """Reconcile an existing start without letting a bucket-key change replay it."""
    for operation_id in (request.operation_id, request.legacy_operation_id):
        directory = run_directory(journal, operation_id)
        if not directory.exists() and not directory.is_symlink():
            continue
        assert_owner_only_dir_path(directory, purpose="allowance clock operation")
        previous = inquire(journal, operation_id)
        if previous.state == "absent":
            continue
        if operation_id == request.operation_id or _legacy_matches(directory, request):
            return previous
    return None


def _legacy_matches(directory: Path, request: AllowanceClockRequest) -> bool:
    start = read_record(directory, "start.json")
    bucket = None if start is None else label(start.get("bucket"))
    if (
        start is None
        or start.get("operation") != ALLOWANCE_CLOCK_OPERATION
        or start.get("operation_id") != request.legacy_operation_id
        or start.get("account") != request.account
        or start.get("episode_id") != request.episode_id
        or bucket is None
    ):
        raise AllowanceClockRefused(
            "the earlier allowance attempt has no trustworthy bucket binding"
        )
    return bucket == request.binding.bucket


async def start_allowance_clock(
    run: RunPlan,
    request: AllowanceClockRequest,
    execution: ClockExecution,
    *,
    transport: ClockTransport = reserve_clock_seat,
    clock: Callable[[], float] = time.time,
) -> RunReport:
    """Fail closed before admission and persist a one-time attempt before dispatch."""
    if not math.isfinite(execution.timeout) or execution.timeout <= 0:
        raise AllowanceClockRefused("the allowance start needs a positive finite deadline")
    _check_plan(run, request)
    now = clock()
    _require_current(run, request, execution, now)
    recheck_plan(run, now)
    journal = clock_run_journal(execution.store)
    journal.mkdir(mode=0o700, parents=True, exist_ok=True)
    assert_owner_only_dir_path(journal, purpose="allowance clock journal")
    directory = run_directory(journal, request.operation_id)
    previous = _previous_attempt(journal, request)
    if previous is not None:
        return previous
    authority = f"{AUTHORITY_SOURCE} {execution.grants}"
    started = False
    try:
        async with asyncio.timeout(execution.timeout), transport(run, request) as apply:
            now = clock()
            recheck_plan(run, now)
            _require_current(run, request, execution, now)
            _record_start(directory, run, request, authority, now)
            started = True
            await apply()
    except (OSError, TimeoutError, AllowanceClockRefused, OperationRunRefused) as exc:
        if not started:
            if isinstance(exc, (AllowanceClockRefused, OperationRunRefused)):
                raise
            raise AllowanceClockRefused("the seat reservation could not be established") from None
        state, observation = "unknown", "allowance_start_unconfirmed"
    else:
        state, observation = "confirmed_done", "seat_confirmed_submission"
    return _outcome(directory, request, authority, state, observation)


def _outcome(
    directory: Path, request: AllowanceClockRequest, authority: str, state: str, observation: str
) -> RunReport:
    try:
        write_record(
            directory,
            "outcome.json",
            {
                "operation_id": request.operation_id,
                "operation": ALLOWANCE_CLOCK_OPERATION,
                "account": request.account,
                "state": state,
                "observation": observation,
                "authority": authority,
            },
        )
    except OSError:
        state, observation = "unknown", "outcome_not_recorded"
    return RunReport(request.operation_id, state, observation, authority=authority)
