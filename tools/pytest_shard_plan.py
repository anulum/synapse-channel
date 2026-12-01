# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — central pytest module assignments
"""Build and validate a complete module assignment for a pytest CI lane."""

from __future__ import annotations

import hashlib
import heapq
import json
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from statistics import median
from typing import cast

from tools.pytest_shard_schedule import validate_module_durations

_MAX_BYTES = 16 * 1024 * 1024
_MAX_SHARDS = 128
_MIN_WEIGHT = 1e-9
_SCHEMA = "pytest-module-plan.v1"
_COLD = "cold-even-v1"
_TIMED = "module-lpt-v2"
Shards = tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class PlanIdentity:
    """Bind a lane to its exact checkout, workflow run and collector profile."""

    source: str
    run_id: str
    lane: str
    platform: str
    python: str
    config_sha256: str

    def __post_init__(self) -> None:
        """Reject invalid identity fields before the plan can select tests."""
        if (
            re.fullmatch(r"[0-9a-f]{40}", self.source) is None
            or not self.run_id.strip()
            or re.fullmatch(r"[a-z0-9][a-z0-9.-]*", self.lane) is None
            or self.platform not in {"linux", "darwin", "win32"}
            or re.fullmatch(r"[0-9]+\.[0-9]+", self.python) is None
            or re.fullmatch(r"[0-9a-f]{64}", self.config_sha256) is None
        ):
            raise ValueError("invalid shard plan identity")


@dataclass(frozen=True)
class ShardPlan:
    """Hold the full collected module inventory and its indexed assignment."""

    identity: PlanIdentity
    modules: tuple[str, ...]
    shards: Shards
    algorithm: str

    def __post_init__(self) -> None:
        """Require one exact owner for every sorted collected module."""
        if self.algorithm not in {_COLD, _TIMED} or not 1 <= len(self.shards) <= _MAX_SHARDS:
            raise ValueError("invalid shard plan algorithm or count")
        _module_list(self.modules)
        for shard in self.shards:
            _module_list(shard)
        if tuple(sorted(module for shard in self.shards for module in shard)) != self.modules:
            raise ValueError("shard plan omitted or duplicated collected modules")

    def select(self, inventory: Sequence[str], index: int, count: int) -> list[str]:
        """Check the worker's full collection and return its assigned node IDs.

        Parameters
        ----------
        inventory : sequence of str
            Actual, sorted pytest node IDs before any plan selection.
        index : int
            Zero-based matrix worker index.
        count : int
            Worker count declared by the workflow matrix.

        Returns
        -------
        list of str
            Only node IDs from the modules assigned to this worker.

        Raises
        ------
        ValueError
            If the matrix or collected module inventory disagrees with the plan.
        """
        if type(index) is not int or type(count) is not int or count != len(self.shards):
            raise ValueError("matrix shard count differs from plan")
        if not 0 <= index < count:
            raise ValueError("matrix shard index is absent from plan")
        by_module = tuple(node.split("::", 1)[0] for node in inventory)
        if tuple(sorted(set(by_module))) != self.modules or len(set(inventory)) != len(inventory):
            raise ValueError("worker collection differs from planned modules")
        owned = set(self.shards[index])
        return [node for node, module in zip(inventory, by_module, strict=True) if module in owned]

    def json_bytes(self) -> bytes:
        """Serialize the verified assignment in a stable form for upload."""
        return (json.dumps({"schema": _SCHEMA, **asdict(self)}, sort_keys=True) + "\n").encode()


@dataclass(frozen=True)
class GrowthAdvisory:
    """Describe a measured projection above the configured lane target."""

    slowest_seconds: float
    fitting_shards: int | None
    dominant_module: str
    dominant_seconds: float


def _module_list(value: object) -> tuple[str, ...]:
    """Require a nonempty sorted collection of distinct relative Python files."""
    if (
        not isinstance(value, (list, tuple))
        or not value
        or not all(
            isinstance(item, str)
            and re.fullmatch(r"[\w./-]+\.py", item, flags=re.ASCII) is not None
            and not PurePosixPath(item).is_absolute()
            and ".." not in PurePosixPath(item).parts
            and PurePosixPath(item).as_posix() == item
            for item in value
        )
    ):
        raise ValueError("invalid plan module paths")
    modules = cast("tuple[str, ...]", tuple(value))
    if modules != tuple(sorted(set(modules))):
        raise ValueError("plan module paths must be sorted and unique")
    return modules


def _lpt(costs: Mapping[str, float], count: int) -> tuple[Shards, float]:
    """Place the longest module on the least loaded shard, breaking ties by index."""
    assignments: list[list[str]] = [[] for _ in range(count)]
    queue = [(0.0, index) for index in range(count)]
    for module in sorted(costs, key=lambda name: (-costs[name], name)):
        total, index = heapq.heappop(queue)
        assignments[index].append(module)
        heapq.heappush(queue, (total + costs[module], index))
    return tuple(tuple(sorted(shard)) for shard in assignments), max(total for total, _ in queue)


def build_shard_plan(
    identity: PlanIdentity,
    modules: Sequence[str],
    count: int,
    durations: Mapping[str, float],
    target_seconds: float,
) -> tuple[ShardPlan, GrowthAdvisory | None]:
    """Assign one current collection using validated duration history.

    Parameters
    ----------
    identity : PlanIdentity
        Exact source, run and interpreter identity of the collection.
    modules : sequence of str
        Current unique collected modules. Their input order does not affect placement.
    count : int
        Matrix shard count, bounded by the current collection and 128.
    durations : mapping of str to float
        Measured historical seconds. Removed modules are excluded from the median.
    target_seconds : float
        Positive finite maximum desired shard duration for growth advice.

    Returns
    -------
    tuple of ShardPlan and GrowthAdvisory or None
        Assignment and an advisory when measured scheduling exceeds the target.

    Raises
    ------
    ValueError
        If the collection, count, target or history is invalid.
    """
    ordered = _module_list(tuple(sorted(modules)))
    if type(count) is not int or not 1 <= count <= min(len(ordered), _MAX_SHARDS):
        raise ValueError("shard count cannot give every worker a module")
    if not math.isfinite(target_seconds) or target_seconds <= 0:
        raise ValueError("shard growth target must be positive and finite")
    measured = validate_module_durations(dict(durations))
    active = {module: measured[module] for module in ordered if module in measured}
    if not active:
        assignments = tuple(ordered[index::count] for index in range(count))
        return ShardPlan(identity, ordered, assignments, _COLD), None
    typical = median(active.values())
    costs = {module: max(active.get(module, typical), _MIN_WEIGHT) for module in ordered}
    assignments, slowest = _lpt(costs, count)
    plan = ShardPlan(identity, ordered, assignments, _TIMED)
    if slowest <= target_seconds:
        return plan, None
    dominant = min(costs, key=lambda module: (-costs[module], module))
    fitting = None
    if costs[dominant] <= target_seconds:
        fitting = next(
            (
                candidate
                for candidate in range(count + 1, min(_MAX_SHARDS, len(ordered)) + 1)
                if _lpt(costs, candidate)[1] <= target_seconds
            ),
            None,
        )
    return plan, GrowthAdvisory(slowest, fitting, dominant, costs[dominant])


def _unique_fields(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate JSON fields instead of accepting the last value."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate shard plan field")
    return result


def load_shard_plan(path: Path) -> tuple[ShardPlan, str]:
    """Read a bounded ordinary plan artifact and compute its exact byte digest.

    Parameters
    ----------
    path : pathlib.Path
        Shared artifact file generated by the planning job.

    Returns
    -------
    tuple of ShardPlan and str
        Validated assignment and SHA-256 digest of its exact bytes.

    Raises
    ------
    OSError
        If the plan cannot be read.
    ValueError
        If it is too large, linked or contains invalid fields or assignments.
    """
    if path.is_symlink() or not path.is_file():
        raise ValueError("shard plan must be an ordinary file")
    with path.open("rb") as file:
        raw = file.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError("shard plan exceeds its byte budget")
    body = json.loads(raw, object_pairs_hook=_unique_fields)
    keys = {"schema", "identity", "modules", "shards", "algorithm"}
    if not isinstance(body, dict) or set(body) != keys or body["schema"] != _SCHEMA:
        raise ValueError("invalid shard plan schema")
    fields = body["identity"]
    if (
        not isinstance(fields, dict)
        or set(fields) != set(PlanIdentity.__dataclass_fields__)
        or not all(isinstance(value, str) for value in fields.values())
        or not isinstance(body["shards"], list)
        or not isinstance(body["algorithm"], str)
    ):
        raise ValueError("invalid shard plan fields")
    identity = PlanIdentity(**cast("dict[str, str]", fields))
    modules = _module_list(body["modules"])
    shards = tuple(_module_list(shard) for shard in body["shards"])
    return ShardPlan(identity, modules, shards, body["algorithm"]), hashlib.sha256(raw).hexdigest()


def planned_selection(
    record: Mapping[str, object],
    inventory: Sequence[str],
    index: int,
    count: int,
    path: Path,
) -> list[str]:
    """Check a receipt against the plan published for its run and native lane.

    Parameters
    ----------
    record : mapping of str to object
        Actual worker receipt containing lane identity and plan digest.
    inventory : sequence of str
        Worker's complete collection of node IDs.
    index, count : int
        Worker's verified matrix coordinates.
    path : pathlib.Path
        Run's published plan for the expected lane.

    Returns
    -------
    list of str
        Exact node IDs planned for the receipt's worker.

    Raises
    ------
    OSError
        If the published plan cannot be read.
    ValueError
        If the receipt used another plan, lane or collection.
    """
    plan, digest = load_shard_plan(path)
    if (
        any(record.get(key) != value for key, value in asdict(plan.identity).items())
        or record.get("plan_sha256") != digest
        or "schedule" in record
    ):
        raise ValueError("worker receipt used a different central plan")
    return plan.select(inventory, index, count)
