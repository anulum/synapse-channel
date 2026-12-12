#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — complete indexed CI artifact and coverage union gate
"""Publish only completed shards, verify every index, and gate the complete coverage union.

The union is the coverage interpreter's indexed shards together with each named platform
part: one complete shard measured on another operating system (hosted Windows), whose
lines no Linux run can reach. A named platform part that is missing, failed, foreign or
altered refuses the gate; the threshold is the same with or without it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any, cast

from coverage import Coverage
from coverage.exceptions import CoverageException

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.ci_junit_timings import read_junit_durations, verified_junit_durations
from tools.pytest_shard_plan import planned_selection
from tools.pytest_shard_schedule import (
    load_shard_timings,
    partition_test_modules,
    validate_module_durations,
)

DEFAULT_COMPLETE_COVERAGE = 99.90
NATIVE_PREFIX = "tests/fixtures/opencode/metadata_denial_linux.py::"


def _read(path: Path) -> dict[str, Any]:
    """Require an ordinary JSON object from a downloaded indexed artifact."""
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"missing ordinary artifact: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("artifact must contain a JSON object")
    return cast("dict[str, Any]", value)


def _ids(record: dict[str, Any], key: str) -> list[str]:
    """Reject duplicate, empty or unsorted inventory entries."""
    value = record.get(key)
    if (
        not isinstance(value, list)
        or not all(isinstance(item, str) and item for item in value)
        or value != sorted(set(value))
    ):
        raise ValueError(f"invalid {key} test inventory")
    return cast("list[str]", value)


def _coordinates(record: dict[str, Any]) -> tuple[int, int]:
    """Validate a bounded actual worker index before using it in either gate."""
    index, count = record.get("index"), record.get("count")
    if (
        type(index) is not int
        or type(count) is not int
        or not 1 <= count <= 128
        or not 0 <= index < count
    ):
        raise ValueError("incomplete or misidentified pytest shard")
    return index, count


def _expected_selection(
    record: dict[str, Any], inventory: list[str], plan: Path | None
) -> list[str]:
    """Require the central assignment or recompute the explicitly requested legacy mode."""
    index, count = _coordinates(record)
    if plan is not None:
        return planned_selection(record, inventory, index, count, plan)
    if "plan_sha256" in record or "lane" in record:
        raise ValueError("central shard receipt requires its published plan")
    schedule = record.get("schedule")
    expected = inventory[index::count]
    if schedule is not None:
        if (
            not isinstance(schedule, dict)
            or set(schedule) != {"algorithm", "timings_sha256", "weights"}
            or schedule["algorithm"] != "module-lpt-v1"
            or not isinstance(schedule["timings_sha256"], str)
            or len(schedule["timings_sha256"]) != 64
        ):
            raise ValueError("invalid indexed timing schedule")
        partitions = partition_test_modules(inventory, count, schedule["weights"])
        expected = list(partitions[index])
    return expected


def _completed(record: dict[str, Any], plan: Path | None = None) -> None:
    """Require the exact partition and every actual completed pytest execution."""
    inventory = _ids(record, "inventory")
    selected = _ids(record, "selected")
    expected = _expected_selection(record, inventory, plan)
    if (
        record.get("schema") != 1
        or record.get("success") is not True
        or record.get("exitstatus") != 0
        or not selected
        or selected != expected
        or _ids(record, "completed") != selected
    ):
        raise ValueError("incomplete or misidentified pytest shard")


def _native(main: dict[str, Any], native: dict[str, Any] | None) -> None:
    """Require the actual non-skipped native follow-up exactly once per interpreter."""
    if main["index"] != 0:
        if native is not None:
            raise ValueError("native follow-up belongs only to shard zero")
        return
    if native is None:
        raise ValueError("missing mandatory native metadata-refusal follow-up")
    if not isinstance(native, dict):
        raise ValueError("malformed native metadata-refusal follow-up")
    _completed(native)
    for key in ("source", "run_id", "attempt", "python", "config_sha256"):
        if native.get(key) != main.get(key):
            raise ValueError(f"native follow-up has a different {key}")
    if (
        native["count"] != 1
        or native["index"] != 0
        or _ids(native, "skipped")
        or _ids(native, "called") != native["selected"]
        or not all(node.startswith(NATIVE_PREFIX) for node in native["inventory"])
        or set(native["inventory"]).intersection(main["inventory"])
    ):
        raise ValueError("native metadata-refusal profile did not execute completely")


def _platform_shard(main: dict[str, Any], native: object, coverage: object, platform: str) -> None:
    """Require one whole shard measured on ``platform`` with its own coverage and no follow-up."""
    if (
        native is not None
        or coverage is None
        or main.get("platform") != platform
        or (main["index"], main["count"]) != (0, 1)
    ):
        raise ValueError(f"a {platform} coverage part is one complete shard with its own coverage")


def pack(
    manifest: Path,
    native_manifest: Path | None,
    coverage: Path | None,
    output: Path,
    platform: str | None = None,
    *,
    plan: Path | None = None,
    junit: Path | None = None,
) -> None:
    """Write an indexed artifact only after all of its mandatory commands succeeded.

    Parameters
    ----------
    manifest : Path
        Successful main pytest receipt.
    native_manifest : Path or None
        Actual mandatory native follow-up receipt, required only for index zero.
    coverage : Path or None
        Actual accumulated coverage data for the coverage interpreter.
    output : Path
        New artifact directory; existing output is refused.
    platform : str or None, optional
        For a platform coverage part, the ``sys.platform`` the receipt was made on.
        Such a part is the single shard of its run, carries coverage data and has
        no native follow-up; the record names its platform.
    plan, junit : pathlib.Path or None, optional
        Exact central assignment and its worker's complete xunit1 timing report.
        Supply both for a planned worker.
    """
    main = _read(manifest)
    native = _read(native_manifest) if native_manifest else None
    _completed(main, plan)
    if (junit is None) != (plan is None):
        raise ValueError("a planned shard requires its JUnit duration report")
    if junit is not None:
        main.setdefault("collection_skipped", [])
        main["junit_durations"] = read_junit_durations(
            junit, _ids(main, "completed"), _ids(main, "collection_skipped")
        )
    if platform is None:
        _native(main, native)
    else:
        _platform_shard(main, native, coverage, platform)
    digest = None
    if coverage is not None:
        if not coverage.is_file() or coverage.is_symlink() or coverage.stat().st_size == 0:
            raise ValueError("missing ordinary accumulated coverage data")
        digest = hashlib.sha256(coverage.read_bytes()).hexdigest()
    output.mkdir(parents=True, exist_ok=False)
    if coverage is not None:
        shutil.copyfile(coverage, output / "coverage.data")
    record = {"schema": 1, "main": main, "native": native, "coverage_sha256": digest}
    if platform is not None:
        record["platform"] = platform
    (output / "artifact.json").write_text(json.dumps(record, sort_keys=True) + "\n")


def _profile(
    records: list[tuple[Path, dict[str, Any]]], python: str, count: int
) -> list[tuple[Path, dict[str, Any]]]:
    """Require every expected index and one identical complete interpreter inventory."""
    selected = [(path, record) for path, record in records if record["main"]["python"] == python]
    if len(selected) != count or {r["main"]["index"] for _, r in selected} != set(range(count)):
        raise ValueError(f"missing or duplicate indexed shard for Python {python}")
    reference = selected[0][1]["main"]["inventory"]
    union: list[str] = []
    for _, record in selected:
        main = record["main"]
        if main["count"] != count or main["inventory"] != reference:
            raise ValueError("shard count or complete collection differs")
        union.extend(main["selected"])
    if sorted(union) != reference:
        raise ValueError(
            "shard union omitted or duplicated tests: incomplete or misidentified pytest shard"
        )
    return selected


def _coverage(paths: list[Path], config: Path, output: Path, fail_under: float) -> None:
    """Combine actual data files and apply the whole-package threshold before display rounding.

    The configuration's ``[paths]`` aliases map a platform part's checkout onto this
    repository's source while the parts are combined. The combined data is reported
    as it is; mapping it again for each report would only copy it.
    """
    output.mkdir(parents=True, exist_ok=False)
    data_file = str(output / "combined.coverage")
    combined = Coverage(data_file=data_file, data_suffix=False, config_file=str(config))
    try:
        combined.combine(data_paths=[str(path) for path in paths], strict=True, keep=True)
        combined.save()
    finally:
        combined.get_data().close(force=True)
    measured = Coverage(data_file=data_file, data_suffix=False, config_file=str(config))
    measured.set_option("paths", {})
    try:
        measured.load()
        total = measured.report()
        if total < fail_under:
            raise ValueError(f"complete coverage {total:.8f}% is below {fail_under:g}%")
        measured.json_report(outfile=str(output / "coverage.json"))
        measured.xml_report(outfile=str(output / "coverage.xml"))
    finally:
        measured.get_data().close(force=True)


def _bound_artifact(record: dict[str, Any], expected: dict[str, str], pythons: list[str]) -> None:
    """Validate a completed main/native observation against this exact hosted invocation."""
    main = record.get("main")
    if record.get("schema") != 1 or not isinstance(main, dict):
        raise ValueError("invalid artifact schema")
    _coordinates(main)
    _ids(main, "inventory")
    _ids(main, "selected")
    _native(main, record.get("native"))
    if (
        any(main.get(key) != value for key, value in expected.items())
        or main.get("python") not in pythons
    ):
        raise ValueError("artifact source, run, configuration or interpreter does not match")


def _shared_timings(record: dict[str, Any], timings: Path | None) -> None:
    """Bind timed workers to the single snapshot selected for this invocation."""
    if timings is not None:
        digest, weights = load_shard_timings(timings, record["main"]["python"])
        if record["main"].get("schedule") != {
            "algorithm": "module-lpt-v1",
            "timings_sha256": digest,
            "weights": weights,
        }:
            raise ValueError("shard used a different shared timing snapshot")


def _timing_history(records: list[tuple[Path, dict[str, Any]]]) -> dict[str, dict[str, float]]:
    """Collect genuine completed module durations before publishing the next history."""
    profiles: dict[str, dict[str, float]] = {}
    for _, record in records:
        main = record["main"]
        profile = profiles.setdefault(main["python"], {})
        durations = (
            verified_junit_durations(main.get("junit_durations"), _ids(main, "completed"))
            if "plan_sha256" in main
            else validate_module_durations(main["module_durations"])
        )
        for module, seconds in durations.items():
            profile[module] = profile.get(module, 0.0) + seconds
    return profiles


def _attempt(value: object) -> int:
    """Require an ordinary canonical positive hosted-attempt string."""
    if (
        type(value) is not str
        or not value.isascii()
        or not value.isdecimal()
        or value.startswith("0")
        or len(value) > 10
    ):
        raise ValueError("invalid hosted attempt")
    return int(value)


def _expected_run(
    source: str, run_id: str, attempt: str, config_digest: str, allow_earlier: bool
) -> dict[str, str]:
    """Build the hosted identity every shard must match."""
    expected = {
        "source": source,
        "run_id": run_id,
        "attempt": attempt,
        "config_sha256": config_digest,
    }
    if allow_earlier:
        expected.pop("attempt")
        _attempt(attempt)
    return expected


def _coverage_data(directory: Path, record: dict[str, Any], label: str) -> Path:
    """Return a part's coverage data after checking it against the digest it was packed with."""
    path = directory / "coverage.data"
    if (
        not path.is_file()
        or path.is_symlink()
        or hashlib.sha256(path.read_bytes()).hexdigest() != record.get("coverage_sha256")
    ):
        raise ValueError(f"missing or altered {label}coverage data")
    return path


def _platform_part(
    name: str,
    directory: Path,
    expected: dict[str, str],
    coverage_python: str,
    plan: Path | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Validate one named platform part against this hosted invocation and return its data."""
    record = _read(directory / "artifact.json")
    main = record.get("main")
    if record.get("schema") != 1 or record.get("platform") != name or not isinstance(main, dict):
        raise ValueError(f"invalid {name} coverage artifact")
    _coordinates(main)
    _completed(main, plan)
    if plan is not None:
        verified_junit_durations(main.get("junit_durations"), _ids(main, "completed"))
    _platform_shard(main, record.get("native"), record.get("coverage_sha256"), name)
    if main.get("python") != coverage_python or any(
        main.get(key) != value for key, value in expected.items()
    ):
        raise ValueError(f"{name} coverage artifact does not match this run")
    return _coverage_data(directory, record, name + " "), record


def _earlier_attempt(record: dict[str, Any], attempt: str, allow_earlier: bool) -> None:
    """Accept a same-run producer that is not newer than the aggregate."""
    if not allow_earlier:
        return
    if _attempt(record["main"].get("attempt")) > _attempt(attempt):
        raise ValueError("shard attempt is newer than the aggregate")


def _qualify_profile(
    records: list[tuple[Path, dict[str, Any]]],
    python: str,
    count: int,
    plans: Path | None,
    measure_coverage: bool,
) -> list[Path]:
    """Validate all shards of one interpreter and return its qualified coverage paths."""
    plan = plans / f"linux-{python}.json" if plans is not None else None
    coverage_paths = []
    for directory, record in _profile(records, python, count):
        main = record["main"]
        if plan is not None and (
            main.get("platform") != "linux" or main.get("lane") != f"linux-{python}"
        ):
            raise ValueError("incorrect Linux plan lane")
        _completed(main, plan)
        if measure_coverage:
            coverage_paths.append(_coverage_data(directory, record, ""))
        elif record.get("coverage_sha256") is not None:
            raise ValueError("unexpected coverage interpreter")
    return coverage_paths


def _plan_inputs(
    plans: Path | None,
    timings: Path | None,
    pythons: list[str],
    platforms: dict[str, Path] | None,
) -> None:
    """Verify central plan coordinates before resolving artifact paths."""
    if timings is not None and plans is not None:
        raise ValueError("central plans and legacy timings are mutually exclusive")
    if plans is not None and (
        any(re.fullmatch(r"[0-9]+\.[0-9]+", python) is None for python in pythons)
        or set(platforms or {}) - {"linux", "darwin", "win32"}
    ):
        raise ValueError("invalid central plan profile name")


def _qualify_platforms(
    platforms: dict[str, Path],
    expected: dict[str, str],
    coverage_python: str,
    plans: Path | None,
    attempt: str,
    allow_earlier_attempts: bool,
) -> tuple[list[Path], dict[str, dict[str, float]]]:
    """Qualify named native coverage parts and bind any JUnit timing observations."""
    coverage_paths = []
    platform_profiles: dict[str, dict[str, float]] = {}
    for name, directory in sorted(platforms.items()):
        plan = plans / f"{name}-{coverage_python}.json" if plans is not None else None
        path, part = _platform_part(name, directory, expected, coverage_python, plan)
        _earlier_attempt(part, attempt, allow_earlier_attempts)
        coverage_paths.append(path)
        if plan is not None:
            platform_profiles[name] = part["main"]["junit_durations"]

    return coverage_paths, platform_profiles


def verify(
    root: Path,
    source: str,
    run_id: str,
    attempt: str,
    pythons: list[str],
    count: int,
    coverage_python: str,
    config: Path,
    output: Path,
    fail_under: float = DEFAULT_COMPLETE_COVERAGE,
    timings: Path | None = None,
    *,
    allow_earlier_attempts: bool = False,
    platforms: dict[str, Path] | None = None,
    coverage_count: int | None = None,
    plans: Path | None = None,
) -> None:
    """Refuse incomplete, failed or foreign artifacts before measuring their full union.

    Parameters
    ----------
    root : Path
        Downloaded artifact directories containing exactly the expected shard set.
    source, run_id, attempt : str
        Required exact source SHA and current hosted run identity.
    pythons : list of str
        Complete advertised interpreter matrix.
    count : int
        Default number of shards per interpreter.
    coverage_count : int or None, optional
        Separate expected shard count for the coverage interpreter.
    coverage_python : str
        Interpreter whose actual branch/subprocess coverage forms the union.
    config : Path
        Original coverage configuration, also bound to the pytest receipt.
    output : Path
        New combined data and authoritative report directory.
    fail_under : float, optional
        Whole-package threshold. Defaults to the current complete coverage floor.
    timings : Path or None, optional
        Exact shared scheduling snapshot; when supplied, every main shard must
        bind its digest and interpreter weights. Native follow-ups remain independent.
    allow_earlier_attempts : bool, optional
        Accept successful shards from this same run whose attempt is not newer
        than the aggregate. Source, run, configuration and complete execution
        evidence must still match. The default requires the exact attempt.
    platforms : dict of str to Path, optional
        Platform coverage parts by ``sys.platform`` name, each a downloaded
        artifact directory outside ``root``. Every named part must be one complete
        shard of this run on the coverage interpreter; its data joins the union.
    plans : pathlib.Path or None, optional
        Run's immutable central plans named by native platform and Python profile.
    """
    _plan_inputs(plans, timings, pythons, platforms)
    paths = sorted(root.glob("*/artifact.json"))
    if not 1 <= count <= 128:
        raise ValueError("invalid default shard count")
    counts = dict.fromkeys(pythons, count)
    if coverage_count is not None:
        if coverage_python not in counts or not 1 <= coverage_count <= 128:
            raise ValueError("invalid coverage shard count or interpreter")
        counts[coverage_python] = coverage_count
    if len(paths) != sum(counts.values()) or len(counts) != len(pythons):
        raise ValueError("missing or extra shard artifacts")
    records = [(path.parent, _read(path)) for path in paths]
    config_digest = hashlib.sha256(config.read_bytes()).hexdigest()
    expected = _expected_run(source, run_id, attempt, config_digest, allow_earlier_attempts)
    for _, record in records:
        _bound_artifact(record, expected, pythons)
        _earlier_attempt(record, attempt, allow_earlier_attempts)
        _shared_timings(record, timings)
    coverage_paths = [
        path
        for python in pythons
        for path in _qualify_profile(
            records, python, counts[python], plans, python == coverage_python
        )
    ]
    if coverage_python not in pythons or not 0 <= fail_under <= 100:
        raise ValueError("invalid coverage profile")
    platform_paths, platform_profiles = _qualify_platforms(
        platforms or {}, expected, coverage_python, plans, attempt, allow_earlier_attempts
    )
    profiles = _timing_history(records)
    _coverage([*coverage_paths, *platform_paths], config, output, fail_under)
    (output / "timings.json").write_text(
        json.dumps({"schema": 1, "profiles": profiles}, sort_keys=True) + "\n"
    )
    for name, durations in platform_profiles.items():
        (output / f"timings-{name}.json").write_text(
            json.dumps({"schema": 1, "profiles": {coverage_python: durations}}, sort_keys=True)
            + "\n",
            encoding="utf-8",
        )


def _named_parts(values: list[str] | None) -> dict[str, Path]:
    """Parse repeated ``NAME=DIRECTORY`` platform parts, each name once."""
    parts: dict[str, Path] = {}
    for value in values or []:
        name, separator, directory = value.partition("=")
        if not separator or not name or not directory or name in parts:
            raise ValueError("platform coverage is NAME=DIRECTORY, each name once")
        parts[name] = Path(directory)
    return parts


def main() -> int:
    """Run the same public pack/verify commands used by hosted CI."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    publish = commands.add_parser("pack")
    publish.add_argument("--manifest", type=Path, required=True)
    publish.add_argument("--native-manifest", type=Path)
    publish.add_argument("--coverage-file", type=Path)
    publish.add_argument("--output", type=Path, required=True)
    publish.add_argument("--platform")
    publish.add_argument("--plan", type=Path)
    publish.add_argument("--junit", type=Path)
    check = commands.add_parser("verify")
    for name in ("root", "coverage-config", "output"):
        check.add_argument("--" + name, type=Path, required=True)
    for name in ("source", "run-id", "attempt"):
        check.add_argument("--" + name, required=True)
    check.add_argument("--python", nargs="+", required=True)
    check.add_argument("--count", type=int, required=True)
    check.add_argument("--coverage-count", type=int)
    check.add_argument("--coverage-python", default="3.12")
    check.add_argument("--fail-under", type=float, default=DEFAULT_COMPLETE_COVERAGE)
    check.add_argument("--timings", type=Path)
    check.add_argument("--plans", type=Path)
    check.add_argument("--allow-earlier-attempts", action="store_true")
    check.add_argument("--platform-coverage", action="append")
    args = parser.parse_args()
    try:
        if args.command == "pack":
            pack(
                args.manifest,
                args.native_manifest,
                args.coverage_file,
                args.output,
                args.platform,
                plan=args.plan,
                junit=args.junit,
            )
        else:
            verify(
                args.root,
                args.source,
                args.run_id,
                args.attempt,
                args.python,
                args.count,
                args.coverage_python,
                args.coverage_config,
                args.output,
                args.fail_under,
                args.timings,
                allow_earlier_attempts=args.allow_earlier_attempts,
                coverage_count=args.coverage_count,
                platforms=_named_parts(args.platform_coverage),
                plans=args.plans,
            )
    except (OSError, ValueError, KeyError, TypeError, CoverageException) as error:
        print(f"CI shard refused: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
