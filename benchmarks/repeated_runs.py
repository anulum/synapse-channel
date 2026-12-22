# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — repeat one benchmark harness and state the uncertainty of its results
r"""Repeat one committed harness and state the uncertainty of every number it measures.

A harness of this directory writes the result of one run. This tool starts it
several times, each time as a process of its own, and compares the result files
value by value. A number that differs between the runs is a measurement: it is
reported as the mean of the runs with its expanded uncertainty, see
:mod:`synapse_channel.benchmark.uncertainty`. A number that is equal in every
run is listed as constant. A part that has another shape in another run cannot
be compared and is named, so that nothing is left out in silence.

Usage::

    PYTHONPATH=src python benchmarks/repeated_runs.py --runs 5 \
        benchmarks/coordination_wire_benchmark.py -- --iterations 1000
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from synapse_channel.benchmark.scorecard import (
    capture_host_context,
    finish_scorecard,
    scorecard_to_json,
)
from synapse_channel.benchmark.uncertainty import evaluate_runs, uncertainty_to_json

DEFAULT_RUNS = 5
RESULTS_DIR = Path(__file__).parent / "results" / "repeated"

#: Fields that describe when and where a harness ran. They are no measurements.
CONTEXT_FIELDS = frozenset({"environment", "host", "machine", "measured_at", "recorded_at"})


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class Comparison:
    """The numbers of several result files of one harness, sorted by what they say.

    Attributes
    ----------
    measurements : dict[str, dict[str, float | int]]
        Mean and uncertainty of every number that differs between the runs.
    constant : dict[str, float | int]
        Every number that is equal in all runs.
    not_compared : list[str]
        Parts whose shape or text differs between the runs.
    """

    def __init__(self, documents: Sequence[Any]) -> None:
        self.measurements: dict[str, dict[str, float | int]] = {}
        self.constant: dict[str, float | int] = {}
        self.not_compared: list[str] = []
        self._walk("", documents)

    def _walk(self, path: str, values: Sequence[Any]) -> None:
        first = values[0]
        if all(isinstance(value, dict) and value.keys() == first.keys() for value in values):
            for key in sorted(first.keys() - CONTEXT_FIELDS):
                self._walk(f"{path}.{key}" if path else key, [value[key] for value in values])
        elif all(isinstance(value, list) and len(value) == len(first) for value in values):
            for index, items in enumerate(zip(*values, strict=True)):
                self._walk(f"{path}[{index}]", items)
        elif all(_is_number(value) for value in values):
            self._number(path, values)
        elif any(value != first for value in values):
            self.not_compared.append(path)

    def _number(self, path: str, values: Sequence[float]) -> None:
        if all(value == values[0] for value in values):
            self.constant[path] = values[0]
        else:
            evaluated = evaluate_runs(values)
            self.measurements[path] = {"mean": evaluated.mean, **uncertainty_to_json(evaluated)}


def run_harness(harness: Path, arguments: Sequence[str], runs: int) -> list[Any]:
    """Run one harness several times and return the documents it wrote.

    Parameters
    ----------
    harness : Path
        A script that accepts ``--results FILE``.
    arguments : Sequence[str]
        Further arguments, the same for every run.
    runs : int
        Number of runs.

    Returns
    -------
    list[Any]
        One decoded result file for each run.
    """
    documents = []
    with tempfile.TemporaryDirectory(prefix="repeated-runs-") as directory:
        for run in range(runs):
            target = Path(directory) / f"run-{run}.json"
            subprocess.run(
                [sys.executable, str(harness), *arguments, "--results", str(target)],
                check=True,
                stdout=subprocess.DEVNULL,
            )
            documents.append(json.loads(target.read_text(encoding="utf-8")))
    return documents


def _count_of_runs(value: str) -> int:
    count = int(value)
    if count < 2:
        raise argparse.ArgumentTypeError("an uncertainty needs at least two runs")
    return count


def main(argv: list[str] | None = None) -> int:
    """Repeat the harness and write the evaluated result.

    Parameters
    ----------
    argv : list[str] | None, default=None
        Command arguments; ``None`` reads the process arguments.

    Returns
    -------
    int
        Zero after every run succeeded and the result is written.
    """
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("harness", type=Path)
    parser.add_argument("arguments", nargs="*", help="arguments of the harness, after --")
    parser.add_argument("--runs", type=_count_of_runs, default=DEFAULT_RUNS)
    parser.add_argument("--results", type=Path, default=None)
    args = parser.parse_args(argv)
    context = capture_host_context()
    compared = Comparison(run_harness(args.harness, args.arguments, args.runs))
    document = {
        "harness": args.harness.name,
        "harness_sha256": hashlib.sha256(args.harness.read_bytes()).hexdigest(),
        "arguments": args.arguments,
        "runs": args.runs,
        "context": scorecard_to_json(finish_scorecard(context, ()))["context"],
        "measurements": compared.measurements,
        "constant": compared.constant,
        "not_compared": compared.not_compared,
    }
    target = args.results or RESULTS_DIR / f"{args.harness.stem}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{args.harness.name}: {args.runs} runs, written to {target}")
    for path, value in compared.measurements.items():
        print(f"  {path}: {value['mean']:,.4g} ± {value['expanded_uncertainty']:,.2g}")
    if compared.not_compared:
        print(f"  not compared: {', '.join(compared.not_compared)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
