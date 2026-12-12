# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — central pytest collection and plan publication
"""Collect one CI lane each time and publish the verified assignment."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import cast

import pytest

from tools.pytest_shard_plan import GrowthAdvisory, PlanIdentity, build_shard_plan, load_shard_plan
from tools.pytest_shard_schedule import load_shard_timings

_MAX_INVENTORY_BYTES = 16 * 1024 * 1024


class _Collector:
    """Capture the modules found by pytest's actual lane configuration."""

    def __init__(self) -> None:
        """Start with an empty native collection."""
        self.ids: tuple[str, ...] = ()
        self.config: Path | None = None

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        """Retain the complete collection after plugins have finished collecting."""
        self.ids = tuple(item.nodeid for item in session.items)
        self.config = session.config.inipath


def _collect(args: argparse.Namespace) -> int:
    """Run only pytest discovery and bind the result to its native interpreter."""
    collector = _Collector()
    selection = cast("list[str]", args.pytest_args)
    if selection and selection[0] == "--":
        selection = selection[1:]
    status = pytest.main(
        # No assertion runs during discovery. Syrupy would report every approved
        # snapshot as unused. Workers still load it and enforce their snapshots.
        ["--collect-only", "-q", "-p", "no:cacheprovider", "-p", "no:syrupy", *selection],
        plugins=[collector],
    )
    if status != pytest.ExitCode.OK:
        return int(status)
    if (
        collector.config is None
        or not collector.ids
        or len(set(collector.ids)) != len(collector.ids)
    ):
        raise ValueError("pytest discovery has no configuration or unique nonempty collection")
    digest = hashlib.sha256(collector.config.read_bytes()).hexdigest()
    identity = PlanIdentity(
        args.source, args.run_id, args.lane, sys.platform, _interpreter(), digest
    )
    _write_inventory(
        args.output, identity, sorted({node.split("::", 1)[0] for node in collector.ids})
    )
    return 0


def _interpreter() -> str:
    """Return the current Python major and minor in the planning profile format."""
    return f"{sys.version_info.major}.{sys.version_info.minor}"


def _write_inventory(path: Path, identity: PlanIdentity, modules: list[str]) -> None:
    """Write a deterministic captured module list with its collector identity."""
    payload = {
        "identity": {
            "source": identity.source,
            "run_id": identity.run_id,
            "lane": identity.lane,
            "platform": identity.platform,
            "python": identity.python,
            "config_sha256": identity.config_sha256,
        },
        "modules": modules,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(payload, sort_keys=True) + "\n")


def _load_inventory(path: Path) -> tuple[PlanIdentity, list[str]]:
    """Validate the bounded native discovery receipt before planning."""
    if path.is_symlink() or not path.is_file():
        raise ValueError("collection inventory must be an ordinary file")
    with path.open("rb") as handle:
        payload = handle.read(_MAX_INVENTORY_BYTES + 1)
    if len(payload) > _MAX_INVENTORY_BYTES:
        raise ValueError("collection inventory exceeds its byte budget")
    raw = json.loads(payload)
    if not isinstance(raw, dict) or set(raw) != {"identity", "modules"}:
        raise ValueError("invalid discovery inventory")
    fields, modules = raw["identity"], raw["modules"]
    if (
        not isinstance(fields, dict)
        or set(fields) != set(PlanIdentity.__dataclass_fields__)
        or not all(isinstance(item, str) for item in fields.values())
        or not isinstance(modules, list)
        or not all(isinstance(item, str) for item in modules)
    ):
        raise ValueError("invalid discovery fields")
    return PlanIdentity(**cast("dict[str, str]", fields)), cast("list[str]", modules)


def _warn_growth(advisory: GrowthAdvisory, lane: str, target: float) -> None:
    """Print the fitting shard count or the module that exceeds the lane target."""
    requirement = (
        f"{advisory.fitting_shards} shards fit the target"
        if advisory.fitting_shards is not None
        else "no supported shard count fits the target"
    )
    print(
        f"::warning::{lane} projects {advisory.slowest_seconds:.1f}s against {target:g}s. "
        f"{requirement}. Longest module: {advisory.dominant_module} "
        f"({advisory.dominant_seconds:.1f}s)."
    )


def _build(args: argparse.Namespace) -> int:
    """Produce one immutable assignment and a cold or measured planning summary."""
    identity, modules = _load_inventory(args.inventory)
    if (identity.source, identity.run_id) != (args.source, args.run_id):
        raise ValueError("discovery inventory is from a different source or run")
    durations = load_shard_timings(args.history, identity.python)[1] if args.history else {}
    plan, advisory = build_shard_plan(identity, modules, args.count, durations, args.target_seconds)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("xb") as handle:
        handle.write(plan.json_bytes())
    if advisory is not None:
        _warn_growth(advisory, identity.lane, args.target_seconds)
    print(
        f"{identity.lane}: {plan.algorithm}, {len(plan.modules)} modules, {len(plan.shards)} shards"
    )
    return 0


def _matrix_lane(args: argparse.Namespace, lane: str) -> list[dict[str, str | int]]:
    """Validate a frozen assignment and emit explicit workers for a mixed Linux matrix."""
    if re.fullmatch(r"[a-z0-9][a-z0-9.-]*", lane) is None:
        raise ValueError("unsafe planned lane")
    plan, _ = load_shard_plan(args.plans / f"{lane}.json")
    version = plan.identity.python
    count = args.count
    if args.coverage_count is not None:
        if plan.identity.platform != "linux" or lane != f"linux-{version}":
            raise ValueError("Linux matrix lane differs from its interpreter")
        if version == args.coverage_python:
            count = args.coverage_count
    if (plan.identity.source, plan.identity.run_id, plan.identity.lane) != (
        args.source,
        args.run_id,
        lane,
    ) or len(plan.shards) != count:
        raise ValueError("published plan differs from declared source, run, lane or matrix")
    if args.coverage_count is None:
        return []
    return [{"python-version": version, "shard": index} for index in range(count)]


def _matrix(args: argparse.Namespace) -> int:
    """Prove the published lanes agree with the workflow's matrix before fan-out."""
    lanes = cast("list[str]", args.lanes)
    if not lanes or len(set(lanes)) != len(lanes):
        raise ValueError("expected lane names must be unique")
    coverage_lane = f"linux-{args.coverage_python}"
    if args.coverage_count is not None and coverage_lane not in lanes:
        raise ValueError("coverage lane missing from matrix")
    if not 1 <= args.count <= 128:
        raise ValueError("invalid matrix shard count")
    workers = [row for lane in lanes for row in _matrix_lane(args, lane)]
    if len(workers) > 256:
        raise ValueError("Linux matrix exceeds 256 jobs")
    indices = json.dumps(list(range(args.count)), separators=(",", ":"))
    with args.github_output.open("a", encoding="utf-8") as handle:
        handle.write(f"count={args.count}\nindices={indices}\n")
        if workers:
            rows = json.dumps(workers, separators=(",", ":"))
            handle.write(f"coverage_count={args.coverage_count}\nworkers={rows}\n")
    return 0


def _parser() -> argparse.ArgumentParser:
    """Declare the collection and plan publication commands."""
    parser = argparse.ArgumentParser(description=__doc__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--source", default=os.getenv("GITHUB_SHA", ""))
    common.add_argument("--run-id", default=os.getenv("GITHUB_RUN_ID", ""))
    common.add_argument("--output", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    collect = commands.add_parser("collect", parents=[common])
    collect.add_argument("--lane", required=True)
    collect.add_argument("pytest_args", nargs=argparse.REMAINDER)
    build = commands.add_parser("build", parents=[common])
    build.add_argument("--inventory", type=Path, required=True)
    build.add_argument("--history", type=Path)
    build.add_argument("--count", type=int, required=True)
    build.add_argument("--target-seconds", type=float, required=True)
    matrix = commands.add_parser("matrix")
    matrix.add_argument("--source", default=os.getenv("GITHUB_SHA", ""))
    matrix.add_argument("--run-id", default=os.getenv("GITHUB_RUN_ID", ""))
    matrix.add_argument("--plans", type=Path, required=True)
    matrix.add_argument("--lanes", nargs="+", required=True)
    matrix.add_argument("--count", type=int, required=True)
    matrix.add_argument("--coverage-python", default="3.12")
    matrix.add_argument("--coverage-count", type=int)
    matrix.add_argument("--github-output", type=Path, required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Collect a lane or publish its verified assignment from the command line."""
    args = _parser().parse_args(argv)
    try:
        commands = {"collect": _collect, "build": _build, "matrix": _matrix}
        return commands[args.command](args)
    except (OSError, ValueError) as error:
        print(f"shard plan: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
