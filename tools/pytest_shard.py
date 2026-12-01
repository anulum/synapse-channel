# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — complete native pytest collection and indexed execution receipts
"""Partition pytest's actual collected node IDs and record completed executions."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import cast

import pytest

from tools.pytest_shard_plan import PlanIdentity, ShardPlan, load_shard_plan
from tools.pytest_shard_schedule import load_shard_timings, partition_test_modules


def pytest_addoption(parser: pytest.Parser) -> None:
    """Register an explicit, all-or-nothing indexed shard profile."""
    group = parser.getgroup("complete-shards")
    group.addoption("--shard-index", type=int)
    group.addoption("--shard-count", type=int)
    group.addoption("--shard-output", type=Path)
    group.addoption("--shard-timings", type=Path)
    group.addoption("--shard-plan", type=Path)
    group.addoption("--shard-lane")


def pytest_configure(config: pytest.Config) -> None:
    """Reject partial or unbound profiles before executing tests."""
    index = cast("int | None", config.getoption("shard_index"))
    count = cast("int | None", config.getoption("shard_count"))
    output = cast("Path | None", config.getoption("shard_output"))
    timings = cast("Path | None", config.getoption("shard_timings"))
    plan_path = cast("Path | None", config.getoption("shard_plan"))
    lane = cast("str | None", config.getoption("shard_lane"))
    if all(option is None for option in (index, count, output, timings, plan_path, lane)):
        return
    if (
        (plan_path is None) != (lane is None)
        or (plan_path is not None and timings is not None)
        or lane == ""
    ):
        raise pytest.UsageError("a central shard plan requires its lane and owns selection")
    source = os.environ.get("GITHUB_SHA", "")
    if (
        index is None
        or count is None
        or output is None
        or not 1 <= count <= 128
        or not 0 <= index < count
        or re.fullmatch(r"[0-9a-f]{40}", source) is None
    ):
        raise pytest.UsageError("shards require an index, count, output and exact GITHUB_SHA")
    schedule = _worker_schedule(timings)
    plan = _worker_plan(config, plan_path, lane, source)
    config.pluginmanager.register(
        ShardRecorder(config, index, count, output, source, schedule, plan)
    )


def _config_digest(config: pytest.Config) -> str:
    """Bind the receipt to the configuration pytest actually selected."""
    config_bytes = config.inipath.read_bytes() if config.inipath else b""
    return hashlib.sha256(config_bytes).hexdigest()


def _worker_schedule(timings: Path | None) -> tuple[str, dict[str, float]] | None:
    """Load the explicit legacy schedule and retain its actionable CLI error."""
    if timings is None:
        return None
    try:
        return load_shard_timings(timings, f"{sys.version_info.major}.{sys.version_info.minor}")
    except (OSError, ValueError) as error:
        raise pytest.UsageError(f"invalid shared shard timings: {error}") from error


def _worker_plan(
    config: pytest.Config, path: Path | None, lane: str | None, source: str
) -> tuple[ShardPlan, str] | None:
    """Load and bind the plan to this exact run and native collector profile."""
    if path is None or lane is None:
        return None
    identity = PlanIdentity(
        source,
        os.environ.get("GITHUB_RUN_ID", "local"),
        lane,
        sys.platform,
        f"{sys.version_info.major}.{sys.version_info.minor}",
        _config_digest(config),
    )
    try:
        plan, digest = load_shard_plan(path)
        if plan.identity != identity:
            raise ValueError("shard plan identity differs from worker")
    except (OSError, ValueError) as error:
        raise pytest.UsageError(f"invalid shared shard plan: {error}") from error
    return plan, digest


class ShardRecorder:
    """Keep the complete collection and require teardown completion for every selected ID."""

    def __init__(
        self,
        config: pytest.Config,
        index: int,
        count: int,
        output: Path,
        source: str,
        schedule: tuple[str, dict[str, float]] | None = None,
        plan: tuple[ShardPlan, str] | None = None,
    ) -> None:
        """Start recording one validated shard coordinate."""
        self.config = config
        self.index = index
        self.count = count
        self.output = output
        self.source = source
        self.inventory: list[str] = []
        self.selected: list[str] = []
        self.completed: set[str] = set()
        self.skipped: set[str] = set()
        self.collection_skipped: set[str] = set()
        self.called: set[str] = set()
        self.failed = False
        self.schedule = schedule
        self.plan = plan
        self.module_durations: dict[str, float] = {}

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, items: list[pytest.Item]) -> None:
        """Partition complete discovery without changing native execution order."""
        self.inventory = sorted(item.nodeid for item in items)
        if len(set(self.inventory)) != len(self.inventory):
            raise pytest.UsageError("shard inventory contains duplicate node IDs")
        try:
            self.selected = self._select()
        except ValueError as error:
            raise pytest.UsageError(str(error)) from error
        if not self.selected:
            raise pytest.UsageError("shard has no collected tests")
        chosen = set(self.selected)
        removed = [item for item in items if item.nodeid not in chosen]
        items[:] = [item for item in items if item.nodeid in chosen]
        self.config.hook.pytest_deselected(items=removed)

    def _select(self) -> list[str]:
        """Apply the central assignment or the explicit legacy scheduling mode."""
        if self.plan is not None:
            return self.plan[0].select(self.inventory, self.index, self.count)
        if self.schedule is not None:
            return list(
                partition_test_modules(self.inventory, self.count, self.schedule[1])[self.index]
            )
        return self.inventory[self.index :: self.count]

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        """Track producer-side discovery skips outside the execution inventory."""
        if report.skipped:
            self.collection_skipped.add(report.nodeid)

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        """Observe actual pytest outcomes, including setup and teardown failures."""
        self.failed |= report.failed
        module = report.nodeid.split("::", 1)[0]
        self.module_durations[module] = self.module_durations.get(module, 0.0) + report.duration
        if report.skipped:
            self.skipped.add(report.nodeid)
        if report.when == "call":
            self.called.add(report.nodeid)
        if report.when == "teardown":
            self.completed.add(report.nodeid)

    def pytest_sessionfinish(self, session: pytest.Session, exitstatus: int) -> None:
        """Refuse early successful exit and retain an honest failure receipt."""
        success = (
            exitstatus == 0
            and not self.failed
            and bool(self.selected)
            and self.completed == set(self.selected)
        )
        if exitstatus == 0 and not success:
            session.exitstatus = pytest.ExitCode.TESTS_FAILED
        record = {
            "schema": 1,
            "source": self.source,
            "run_id": os.environ.get("GITHUB_RUN_ID", "local"),
            "attempt": os.environ.get("GITHUB_RUN_ATTEMPT", "1"),
            "python": f"{sys.version_info.major}.{sys.version_info.minor}",
            "platform": sys.platform,
            "config_sha256": _config_digest(self.config),
            "index": self.index,
            "count": self.count,
            "inventory": self.inventory,
            "selected": self.selected,
            "completed": sorted(self.completed),
            "called": sorted(self.called),
            "skipped": sorted(self.skipped),
            "success": success,
            "exitstatus": int(session.exitstatus),
            "module_durations": self.module_durations,
        }
        if self.schedule is not None:
            record["schedule"] = {
                "algorithm": "module-lpt-v1",
                "timings_sha256": self.schedule[0],
                "weights": self.schedule[1],
            }
        if self.plan is not None:
            record["plan_sha256"] = self.plan[1]
            record["lane"] = self.plan[0].identity.lane
            record["collection_skipped"] = sorted(self.collection_skipped)
        self.output.parent.mkdir(parents=True, exist_ok=True)
        self.output.write_text(json.dumps(record, sort_keys=True) + "\n", encoding="utf-8")
