# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — central CI assignment and genuine worker collection
"""Exercise the verified planner and workers through their executable commands."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from tools.ci_junit_timings import read_junit_durations
from tools.pytest_shard_plan import (
    PlanIdentity,
    build_shard_plan,
    load_shard_plan,
    planned_selection,
)

from hang_guard import HANG_GUARD_SECONDS

_ROOT = Path(__file__).resolve().parents[1]
_SOURCE = "b" * 40
_MODULES = tuple(f"tests/test_{name}.py" for name in "abcd")
_UNAVAILABLE = "tests/test_unavailable.py"


def _identity() -> PlanIdentity:
    """Create source and lane coordinates for a local assignment."""
    return PlanIdentity(
        _SOURCE,
        "plan-witness",
        "package",
        sys.platform,
        f"{sys.version_info.major}.{sys.version_info.minor}",
        "c" * 64,
    )


def _command(root: Path, args: list[str]) -> subprocess.CompletedProcess[str]:
    """Run an actual collection, planning or worker command in the fixture checkout."""
    environment = {
        **os.environ,
        "PYTHONPATH": str(_ROOT),
        "GITHUB_SHA": _SOURCE,
        "GITHUB_RUN_ID": "plan-witness",
        "GITHUB_RUN_ATTEMPT": "1",
        "PYTEST_ADDOPTS": "",
    }
    environment.pop("COVERAGE_FILE", None)
    return subprocess.run(
        [sys.executable, "-m", *args],
        cwd=root,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=HANG_GUARD_SECONDS,
    )


def test_timed_planner_uses_surviving_median_and_reports_the_fitting_count() -> None:
    """Obsolete history leaves the median and projections for the current modules."""
    plan, warning = build_shard_plan(
        _identity(),
        _MODULES,
        2,
        {_MODULES[0]: 8, _MODULES[1]: 2, "tests/test_retired.py": 800},
        8,
    )
    assert plan.algorithm == "module-lpt-v2"
    assert plan.shards == ((_MODULES[0], _MODULES[1]), (_MODULES[2], _MODULES[3]))
    assert warning is not None
    assert (warning.slowest_seconds, warning.fitting_shards) == (10, 3)
    assert (warning.dominant_module, warning.dominant_seconds) == (_MODULES[0], 8)

    _, dominating = build_shard_plan(_identity(), _MODULES, 2, {_MODULES[0]: 20}, 10)
    assert dominating is not None and dominating.fitting_shards is None
    assert dominating.dominant_module == _MODULES[0]


@pytest.mark.parametrize(
    ("count", "weights", "target", "match"),
    [
        (5, {}, 10.0, "every worker"),
        (2, {_MODULES[0]: float("nan")}, 10.0, "finite duration"),
        (2, {}, float("inf"), "target"),
    ],
)
def test_invalid_inputs_refuse_to_plan(
    count: int, weights: dict[str, float], target: float, match: str
) -> None:
    """Reject invalid coordinates, historical data and projections."""
    with pytest.raises(ValueError, match=match):
        build_shard_plan(_identity(), _MODULES, count, weights, target)


def _write_unavailable_module(root: Path) -> None:
    """Create a fixture that emits a real module-level collection skip."""
    (root / _UNAVAILABLE).write_text(
        "import pytest\n\npytest.skip('native prerequisite is absent', allow_module_level=True)\n",
        encoding="utf-8",
    )


def test_real_workflow_builds_one_cold_plan_and_runs_its_complete_union(tmp_path: Path) -> None:
    """Run the real collector, build one plan, and execute each recorded module once."""
    (tmp_path / "pyproject.toml").write_text('[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')
    for module in _MODULES:
        target = tmp_path / module
        target.parent.mkdir(exist_ok=True)
        target.write_text(
            "from pathlib import Path\n\n"
            "def test_marks_real_execution():\n"
            "    with Path('executed').open('a', encoding='utf-8') as handle:\n"
            f"        handle.write({(module + chr(10))!r})\n"
        )
    _write_unavailable_module(tmp_path)
    collect = _command(
        tmp_path,
        ["tools.ci_shard_plan", "collect", "--lane", "package", "--output", "modules.json"],
    )
    assert collect.returncode == 0, collect.stdout + collect.stderr
    built = _command(
        tmp_path,
        [
            "tools.ci_shard_plan",
            "build",
            "--count",
            "2",
            "--target-seconds",
            "15",
            "--inventory",
            "modules.json",
            "--output",
            "plan.json",
        ],
    )
    assert built.returncode == 0, built.stdout + built.stderr
    assert "cold-even-v1" in built.stdout
    plan, digest = load_shard_plan(tmp_path / "plan.json")
    assert plan.shards == (_MODULES[::2], _MODULES[1::2])
    (tmp_path / "package.json").write_bytes((tmp_path / "plan.json").read_bytes())
    matrix = _command(
        tmp_path,
        [
            "tools.ci_shard_plan",
            "matrix",
            "--plans",
            ".",
            "--lanes",
            "package",
            "--count",
            "2",
            "--github-output",
            "matrix-output",
        ],
    )
    assert matrix.returncode == 0, matrix.stdout + matrix.stderr
    assert (tmp_path / "matrix-output").read_text().splitlines() == ["count=2", "indices=[0,1]"]

    for index in range(2):
        worker = _command(
            tmp_path,
            [
                "pytest",
                "-q",
                "-p",
                "tools.pytest_shard",
                "--shard-count=2",
                f"--shard-index={index}",
                f"--shard-output=worker-{index}.json",
                f"--junitxml=worker-{index}.xml",
                "-o",
                "junit_family=xunit1",
                "--shard-plan=plan.json",
                "--shard-lane=package",
            ],
        )
        assert worker.returncode == 0, worker.stdout + worker.stderr
        receipt = json.loads((tmp_path / f"worker-{index}.json").read_text())
        assert receipt["plan_sha256"] == digest and receipt["lane"] == "package"

        assert (
            planned_selection(receipt, receipt["inventory"], index, 2, tmp_path / "plan.json")
            == receipt["selected"]
        )
        assert receipt["collection_skipped"] == [_UNAVAILABLE]
        measured = read_junit_durations(
            tmp_path / f"worker-{index}.xml", receipt["selected"], receipt["collection_skipped"]
        )
        assert set(measured) == set(plan.shards[index])
        assert (
            receipt["selected"]
            == [f"{module}::test_marks_real_execution" for module in plan.shards[index]]
            == receipt["completed"]
        )
        pack = _command(
            tmp_path,
            [
                "tools.ci_portable_shards",
                "pack",
                "--manifest",
                f"worker-{index}.json",
                "--plan",
                "plan.json",
                "--junit",
                f"worker-{index}.xml",
                "--output",
                f"packed/{index}",
            ],
        )
        assert pack.returncode == 0, pack.stdout + pack.stderr
    assert sorted((tmp_path / "executed").read_text().splitlines()) == list(_MODULES)

    verified = _command(
        tmp_path,
        [
            "tools.ci_portable_shards",
            "verify",
            "--root",
            "packed",
            "--plan",
            "plan.json",
            "--source",
            _SOURCE,
            "--run-id",
            "plan-witness",
            "--attempt",
            "2",
            "--allow-earlier-attempts",
            "--platform",
            sys.platform,
            "--python",
            plan.identity.python,
            "--count",
            "2",
            "--config",
            "pyproject.toml",
            "--output",
            "verified",
        ],
    )
    assert verified.returncode == 0, verified.stdout + verified.stderr
    measured = json.loads((tmp_path / "verified/timings.json").read_text())
    assert set(measured["profiles"][plan.identity.python]) == set(_MODULES)
    warm = _command(
        tmp_path,
        [
            "tools.ci_shard_plan",
            "build",
            "--count",
            "2",
            "--target-seconds",
            "15",
            "--inventory",
            "modules.json",
            "--history",
            "verified/timings.json",
            "--output",
            "next-plan.json",
        ],
    )
    assert warm.returncode == 0, warm.stdout + warm.stderr
    assert "module-lpt-v2" in warm.stdout

    (tmp_path / _MODULES[-1]).unlink()
    refused = _command(
        tmp_path,
        [
            "pytest",
            "-q",
            "-p",
            "tools.pytest_shard",
            "--shard-count=2",
            "--shard-index=0",
            "--shard-output=refused.json",
            "--shard-plan=plan.json",
            "--shard-lane=package",
        ],
    )
    assert (
        refused.returncode != 0
        and "worker collection differs from planned modules" in refused.stderr
    )
    assert sorted((tmp_path / "executed").read_text().splitlines()) == list(_MODULES)


@pytest.mark.parametrize(
    ("document", "reason"),
    [
        ('<!DOCTYPE testsuites SYSTEM "file:///unreadable"><testsuites/>', "document type"),
        ("<testsuites>", "invalid JUnit XML"),
        ("<testsuites/>", "counts disagree"),
        ("<testsuite/>", "invalid JUnit document"),
        (
            '<testsuites><testsuite><testcase file="tests/test_a.py"/></testsuite></testsuites>',
            "unexpected JUnit testcase",
        ),
        (
            '<testsuites><testsuite><testcase file="tests/test_foreign.py" time="0"/>'
            "</testsuite></testsuites>",
            "unexpected JUnit testcase",
        ),
        ("<testsuites><testcase/></testsuites>", "invalid JUnit testcase position"),
        (
            '<testsuites><testsuite><testcase file="tests/test_a.py" time="nan"/>'
            "</testsuite></testsuites>",
            "finite duration",
        ),
        (
            '<testsuites><testsuite><testcase file="tests/test_a.py" time="0">'
            "<failure/></testcase></testsuite></testsuites>",
            "failed testcase",
        ),
    ],
)
def test_bad_junit_cannot_seed_timing_history(tmp_path: Path, document: str, reason: str) -> None:
    """Refuse unsafe, missing or unsuccessful timings through the real reader."""
    report = tmp_path / "report.xml"
    report.write_text(document, encoding="utf-8")
    with pytest.raises(ValueError, match=reason):
        read_junit_durations(report, ["tests/test_a.py::test_a"])


@pytest.mark.parametrize(
    ("records", "reported", "extra_content", "expected_error"),
    [
        ((), [_UNAVAILABLE], "", "collection skips disagree"),
        ((), [_UNAVAILABLE, _UNAVAILABLE], "", "invalid JUnit collection skips"),
        (("0",), [], "", "unexpected JUnit collection skip"),
        (("0", "0"), [_UNAVAILABLE], "", "unexpected JUnit collection skip"),
        (("0.5",), [_UNAVAILABLE], "", "unexpected JUnit collection skip"),
        (("0",), [_UNAVAILABLE], "<system-out/>", "unexpected JUnit collection skip"),
    ],
)
def test_junit_collection_skip_must_match_the_receipt(
    tmp_path: Path,
    records: tuple[str, ...],
    reported: list[str],
    extra_content: str,
    expected_error: str,
) -> None:
    """Reconcile only zero-duration collection skips independently reported by the worker."""
    path = tmp_path / "report.xml"
    execution = '<testcase file="tests/test_a.py" time="0.25"/>'
    collection = "".join(
        f'<testcase file="{_UNAVAILABLE}" time="{seconds}">'
        f'<skipped message="collection skipped"/>{extra_content}</testcase>'
        for seconds in records
    )
    path.write_text(
        f"<testsuites><testsuite>{execution}{collection}</testsuite></testsuites>",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match=expected_error):
        read_junit_durations(path, ["tests/test_a.py::test_a"], reported)


def test_an_identically_named_execution_skip_still_accounts_for_its_test(tmp_path: Path) -> None:
    """Distinguish the xunit1 execution skip type from pytest's collection marker."""
    path = tmp_path / "report.xml"
    path.write_text(
        '<testsuites><testsuite><testcase file="tests/test_a.py" time="0.25">'
        '<skipped message="collection skipped" type="pytest.skip"/>'
        "</testcase></testsuite></testsuites>",
        encoding="utf-8",
    )
    assert read_junit_durations(path, ["tests/test_a.py::test_a"]) == {"tests/test_a.py": 0.25}


def test_single_native_selection_packs_a_real_coverage_artifact(tmp_path: Path) -> None:
    """Qualify a single native lane from collection through JUnit and coverage packing."""
    (tmp_path / "pyproject.toml").write_text('[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')
    (tmp_path / "product.py").write_text("def answer():\n    return 7\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_product.py").write_text(
        "from product import answer\n\ndef test_answer():\n    assert answer() == 7\n"
    )
    _write_unavailable_module(tmp_path)
    plan = "native.json"
    collected = _command(
        tmp_path,
        [
            "tools.ci_shard_plan",
            "collect",
            "--lane",
            "native",
            "--output",
            "inventory.json",
            "--",
            "tests/test_product.py",
            _UNAVAILABLE,
        ],
    )
    assert collected.returncode == 0, collected.stdout + collected.stderr
    built = _command(
        tmp_path,
        [
            "tools.ci_shard_plan",
            "build",
            "--inventory",
            "inventory.json",
            "--output",
            plan,
            "--count",
            "1",
            "--target-seconds",
            "20",
        ],
    )
    assert built.returncode == 0, built.stdout + built.stderr
    execution = _command(
        tmp_path,
        [
            "pytest",
            "-q",
            "-p",
            "tools.pytest_shard",
            "--shard-index=0",
            "--shard-count=1",
            "--shard-output=worker.json",
            f"--shard-plan={plan}",
            "--shard-lane=native",
            "--junitxml=worker.xml",
            "-o",
            "junit_family=xunit1",
            "--cov=product",
            "--cov-report=",
            "--cov-fail-under=0",
            "--",
            "tests/test_product.py",
            _UNAVAILABLE,
        ],
    )
    assert execution.returncode == 0, execution.stdout + execution.stderr
    packed = _command(
        tmp_path,
        [
            "tools.ci_shard_artifacts",
            "pack",
            "--manifest",
            "worker.json",
            "--plan",
            plan,
            "--junit",
            "worker.xml",
            "--coverage-file",
            ".coverage",
            "--platform",
            sys.platform,
            "--output",
            "artifact",
        ],
    )
    assert packed.returncode == 0, packed.stdout + packed.stderr
    record = json.loads((tmp_path / "artifact/artifact.json").read_text())
    assert set(record["main"]["junit_durations"]) == {"tests/test_product.py"}
    assert record["main"]["collection_skipped"] == [_UNAVAILABLE]
    assert record["main"]["completed"] == ["tests/test_product.py::test_answer"]
    assert (tmp_path / "artifact/coverage.data").is_file()


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"schema": 91}, "invalid shard plan schema"),
        ({"identity": {"source": _SOURCE}}, "invalid shard plan fields"),
        ({"algorithm": "invented"}, "invalid shard plan algorithm"),
        ({"modules": ["../outside.py"]}, "invalid plan module paths"),
        ({"modules": list(reversed(_MODULES))}, "sorted and unique"),
        ({"shards": [list(_MODULES), [_MODULES[0]]]}, "omitted or duplicated"),
    ],
)
def test_matrix_refuses_a_corrupt_published_plan(
    tmp_path: Path, changes: dict[str, object], reason: str
) -> None:
    """Block matrix creation when the plan's assignment or provenance is malformed."""
    published, _ = build_shard_plan(_identity(), _MODULES, 2, {}, 20)
    payload = json.loads(published.json_bytes())
    payload.update(changes)
    plan = tmp_path / "package.json"
    plan.write_text(json.dumps(payload), encoding="utf-8")
    result = _command(
        tmp_path,
        [
            "tools.ci_shard_plan",
            "matrix",
            "--plans",
            ".",
            "--lanes",
            "package",
            "--count",
            "2",
            "--github-output",
            "matrix-output",
        ],
    )
    assert result.returncode == 2
    assert reason in result.stderr
    assert not (tmp_path / "matrix-output").exists()


@pytest.mark.parametrize(
    ("body", "run_id", "reason"),
    [
        ("[]", "plan-witness", "invalid discovery inventory"),
        ('{"identity": {}, "modules": []}', "plan-witness", "invalid discovery fields"),
        (None, "different-run", "discovery inventory is from a different source or run"),
    ],
)
def test_builder_refuses_unqualified_discovery(
    tmp_path: Path, body: str | None, run_id: str, reason: str
) -> None:
    """Require a complete collection inventory from the requested run."""
    inventory = tmp_path / "inventory.json"
    valid_plan, _ = build_shard_plan(_identity(), _MODULES, 2, {}, 20)
    document = json.loads(valid_plan.json_bytes())
    if body is None:
        body = json.dumps({"identity": document["identity"], "modules": document["modules"]})
    inventory.write_text(body, encoding="utf-8")
    result = _command(
        tmp_path,
        [
            "tools.ci_shard_plan",
            "build",
            "--run-id",
            run_id,
            "--count",
            "2",
            "--target-seconds",
            "20",
            "--inventory",
            "inventory.json",
            "--output",
            "plan.json",
        ],
    )
    assert result.returncode == 2
    assert reason in result.stderr
    assert not (tmp_path / "plan.json").exists()


@pytest.mark.parametrize(
    ("lane_arguments", "reason"),
    [
        ([], "a central shard plan requires its lane"),
        (["--shard-lane="], "a central shard plan requires its lane"),
        (["--shard-lane=unrelated"], "shard plan identity differs from worker"),
    ],
)
def test_worker_refuses_a_missing_or_foreign_lane(
    tmp_path: Path, lane_arguments: list[str], reason: str
) -> None:
    """Refuse to execute when a worker has no matching shared lane."""
    configuration = tmp_path / "pyproject.toml"
    configuration.write_text("[tool.pytest.ini_options]\n", encoding="utf-8")
    source = tmp_path / "test_example.py"
    source.write_text(
        "def test_should_never_start():\n    raise AssertionError\n", encoding="utf-8"
    )
    discovered = _command(
        tmp_path,
        ["tools.ci_shard_plan", "collect", "--lane", "package", "--output", "inventory.json"],
    )
    assert discovered.returncode == 0, discovered.stdout + discovered.stderr
    built = _command(
        tmp_path,
        [
            "tools.ci_shard_plan",
            "build",
            "--count",
            "1",
            "--target-seconds",
            "20",
            "--inventory",
            "inventory.json",
            "--output",
            "plan.json",
        ],
    )
    assert built.returncode == 0, built.stdout + built.stderr
    result = _command(
        tmp_path,
        [
            "pytest",
            "-q",
            "-p",
            "tools.pytest_shard",
            "--shard-index=0",
            "--shard-count=1",
            "--shard-output=worker.json",
            "--shard-plan=plan.json",
            *lane_arguments,
        ],
    )
    assert result.returncode == pytest.ExitCode.USAGE_ERROR
    assert reason in result.stderr
    assert not (tmp_path / "worker.json").exists()


def test_worker_selection_refuses_a_count_different_from_the_plan() -> None:
    """Require the advertised worker count to equal the published assignment."""
    plan, _ = build_shard_plan(_identity(), _MODULES, 2, {}, 20)
    inventory = [f"{module}::test_case" for module in _MODULES]
    with pytest.raises(ValueError, match="matrix shard count differs from plan"):
        plan.select(inventory, 0, 1)


def test_plan_loader_refuses_a_repeated_json_key(tmp_path: Path) -> None:
    """Refuse duplicated fields even when the repeated value would be valid."""
    plan, _ = build_shard_plan(_identity(), _MODULES, 2, {}, 20)
    path = tmp_path / "published-plan.json"
    path.write_bytes(b'{"schema": 1,' + plan.json_bytes()[1:])
    with pytest.raises(ValueError, match="duplicate shard plan field"):
        load_shard_plan(path)


def test_discovery_preserves_snapshots_and_workers_still_check_them(tmp_path: Path) -> None:
    """Collect a snapshot module without consuming or rewriting the approved value."""
    (tmp_path / "pyproject.toml").write_text('[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')
    module = tmp_path / "tests/test_report.py"
    approved = module.parent / "__snapshots__/test_report.ambr"
    approved.parent.mkdir(parents=True)
    original = "# serializer version: 1\n# name: test_report\n  'ready'\n# ---\n"
    approved.write_text(original)
    module.write_text("def test_report(snapshot):\n    assert snapshot == 'ready'\n")
    collect = _command(
        tmp_path,
        ["tools.ci_shard_plan", "collect", "--lane", "package", "--output", "modules.json"],
    )
    assert collect.returncode == 0, collect.stdout + collect.stderr
    inventory = json.loads((tmp_path / "modules.json").read_text())
    assert inventory["modules"] == ["tests/test_report.py"]
    assert approved.read_text() == original
    matched = _command(tmp_path, ["pytest", "-q"])
    assert matched.returncode == 0, matched.stdout + matched.stderr
    module.write_text("def test_report(snapshot):\n    assert snapshot == 'changed'\n")
    changed = _command(tmp_path, ["pytest", "-q"])
    assert changed.returncode == pytest.ExitCode.TESTS_FAILED
    assert "changed" in changed.stdout and "ready" in changed.stdout
    assert approved.read_text() == original


@pytest.mark.parametrize(
    "fault", ["", "missing", "python", "platform", "count", "overflow", "default"]
)
def test_linux_matrix_uses_each_interpreters_verified_plan(tmp_path: Path, fault: str) -> None:
    """Produce real immutable plans and refuse incomplete or mismatched fan-out."""
    versions = ["3.12", "3.11", "3.13"]
    counts = [3, 2, 2]
    modules = _MODULES
    if fault == "overflow":
        counts = [87, 85, 85]
        modules = tuple(f"tests/test_{n}.py" for n in range(90))
    for version, count in zip(versions, counts, strict=True):
        lane = f"linux-{version}"
        identity = PlanIdentity(
            _SOURCE,
            "plan-witness",
            lane,
            "win32" if fault == "platform" else "linux",
            "3.14" if fault == "python" else version,
            "c" * 64,
        )
        plan, _ = build_shard_plan(identity, modules, count, {}, 600)
        (tmp_path / f"{lane}.json").write_bytes(plan.json_bytes())
    result = _command(
        tmp_path,
        [
            "tools.ci_shard_plan",
            "matrix",
            "--plans",
            ".",
            "--lanes",
            *(f"linux-{v}" for v in versions),
            "--count",
            "0" if fault == "default" else str(counts[1]),
            "--coverage-python",
            "3.15" if fault == "missing" else "3.12",
            "--coverage-count",
            "2" if fault == "count" else str(counts[0]),
            "--github-output",
            "matrix-output",
        ],
    )
    output = tmp_path / "matrix-output"
    if fault:
        assert result.returncode != 0 and "shard plan:" in result.stderr
        assert not output.exists()
        return
    assert result.returncode == 0, result.stderr
    values = dict(line.split("=", 1) for line in output.read_text().splitlines())
    assert values["count"] == "2" and values["coverage_count"] == "3"
    assert json.loads(values["workers"]) == [
        {"python-version": version, "shard": index}
        for version, count in zip(versions, counts, strict=True)
        for index in range(count)
    ]


def test_matrix_rejects_path_in_place_of_lane(tmp_path: Path) -> None:
    """Reject a path before trying to open a plan outside its directory."""
    result = _command(
        tmp_path,
        [
            "tools.ci_shard_plan",
            "matrix",
            "--plans",
            ".",
            "--lanes",
            "../package",
            "--count",
            "2",
            "--github-output",
            "matrix-output",
        ],
    )
    assert result.returncode != 0 and "unsafe planned lane" in result.stderr
    assert not (tmp_path / "matrix-output").exists()
