# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — repeated runs of real benchmark harnesses

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

_BENCHMARKS = Path(__file__).resolve().parents[1] / "benchmarks"
_WIRE = _BENCHMARKS / "coordination_wire_benchmark.py"
_SPEC = importlib.util.spec_from_file_location("repeated_runs", _BENCHMARKS / "repeated_runs.py")
assert _SPEC is not None and _SPEC.loader is not None
repeated_runs = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(repeated_runs)


def test_a_real_harness_gets_an_uncertainty_for_every_timing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "new" / "wire.json"
    argv = ["--runs", "2", "--results", str(target), str(_WIRE), "--", "--iterations", "20"]
    assert repeated_runs.main(argv) == 0
    document = json.loads(target.read_text(encoding="utf-8"))
    assert (document["harness"], document["runs"]) == ("coordination_wire_benchmark.py", 2)
    assert document["arguments"] == ["--iterations", "20"]
    assert document["context"]["cpu_count"] > 0
    assert document["constant"]["iterations_per_frame"] == 20
    assert document["not_compared"] == []
    timings = {path for path in document["measurements"] if path.endswith("_median_us")}
    assert timings and timings == set(document["measurements"])
    path, timing = next(iter(document["measurements"].items()))
    assert timing["degrees_of_freedom"] == 1
    assert timing["expanded_uncertainty"] == pytest.approx(12.71 * timing["standard_uncertainty"])
    printed = capsys.readouterr().out
    assert "coordination_wire_benchmark.py: 2 runs, written to" in printed
    assert f"  {path}: " in printed and " ± " in printed
    assert "not compared" not in printed


def test_each_part_of_the_results_is_measured_constant_or_named() -> None:
    first = {
        "host": {"load": 1.0},
        "ok": True,
        "tasks": 4,
        "policy": "strict",
        "runs": [{"p50": 1.0}, {"p50": 5.0}],
        "attempts": [1, 2],
        "winner": "a",
        "extra": {"one": 1},
    }
    second = {
        **first,
        "host": {"load": 9.0},
        "runs": [{"p50": 3.0}, {"p50": 5.0}],
        "attempts": [1, 2, 3],
        "winner": "b",
        "extra": {"two": 1},
    }
    compared = repeated_runs.Comparison([first, second])
    assert list(compared.measurements) == ["runs[0].p50"]
    assert compared.measurements["runs[0].p50"]["mean"] == 2.0
    assert compared.measurements["runs[0].p50"]["standard_uncertainty"] == pytest.approx(1.0)
    assert compared.constant == {"tasks": 4, "runs[1].p50": 5.0}
    assert compared.not_compared == ["attempts", "extra", "winner"]


def test_parts_that_cannot_be_compared_are_printed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    harness = tmp_path / "process_number.py"
    harness.write_bytes(
        b"import json, os, pathlib, sys\n"
        b"document = {'process': str(os.getpid())}\n"
        b"pathlib.Path(sys.argv[2]).write_text(json.dumps(document), encoding='utf-8')\n"
    )
    target = tmp_path / "result.json"
    assert repeated_runs.main(["--runs", "2", "--results", str(target), str(harness)]) == 0
    assert "  not compared: process\n" in capsys.readouterr().out


def test_a_harness_that_fails_leaves_no_result(tmp_path: Path) -> None:
    target = tmp_path / "wire.json"
    argv = ["--runs", "2", "--results", str(target), str(_WIRE), "--", "--iterations", "none"]
    with pytest.raises(subprocess.CalledProcessError):
        repeated_runs.main(argv)
    assert not target.exists()


def test_one_run_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as refused:
        repeated_runs.main(["--runs", "1", str(_WIRE)])
    assert refused.value.code == 2
    assert "an uncertainty needs at least two runs" in capsys.readouterr().err
