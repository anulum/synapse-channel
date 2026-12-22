# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — installed-version benchmark CLI command
"""CLI wrapper for the installed-version benchmark suite.

``synapse benchmark`` runs the packaged probes — durable event-store writes and replay,
lite relay encoding, and real WebSocket round-trips against an in-process hub — and
prints a scorecard carrying the host context (load, CPU, governor) and an explicit
shared-workstation isolation label. With ``--runs N`` every probe is repeated and each
value is the mean of the runs with its expanded uncertainty. With ``--compare
BASELINE.json`` (a file an earlier run saved with ``--results``) the run is gated
against the baseline: throughput and latency drift beyond ``--tolerance`` exits ``1``,
and a baseline from a different CPU model is refused. With ``--trend STORE.db`` the
finished scorecard is appended to a local SQLite history and every stored run renders as
per-metric sparkline trend lines — slow drift no single gate catches stays visible —
with host or package context changes annotated as explicit breaks rather than silently
connected. ``--ascii`` renders those trend lines with printable ASCII glyphs for
consoles and CI log viewers without UTF-8. ``--alert`` turns the history into a
statistical gate: a metric further than ``--alert-sigma`` from the median of its
same-host predecessors, in units of the scaled median absolute deviation, exits ``1``. A
series with fewer than ``--alert-min-samples`` same-host samples is reported as
insufficient rather than silently gated. ``--same-package-version`` keeps that
population inside one package version.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from synapse_channel.benchmark.comparison import (
    DEFAULT_TOLERANCE_PCT,
    compare_scorecards,
    comparison_to_json,
    load_baseline,
    render_comparison_human,
)
from synapse_channel.benchmark.drift import (
    DEFAULT_ALERT_SIGMA,
    DEFAULT_MIN_SAMPLES,
    MIN_SAMPLES_FLOOR,
    assess_drift,
    drift_to_json,
    render_drift_human,
)
from synapse_channel.benchmark.probes import PROBES, run_probes
from synapse_channel.benchmark.scorecard import (
    capture_host_context,
    finish_scorecard,
    render_scorecard_human,
    scorecard_to_json,
    write_scorecard,
)
from synapse_channel.benchmark.trend import (
    append_scorecard,
    load_history,
    render_trend_human,
    trend_to_csv,
    trend_to_json,
)
from synapse_channel.cli_parser_types import SubParsers as _SubParsers


def _trend_usage_error(args: argparse.Namespace) -> str | None:
    """Return a refusal when a trend flag is used without its store."""
    if args.ascii and args.trend is None:
        return "--ascii requires --trend"
    if args.alert and args.trend is None:
        return "--alert requires --trend"
    if args.export_csv is not None and args.trend is None:
        return "--export-csv requires --trend"
    return None


def _alert_usage_error(args: argparse.Namespace) -> str | None:
    """Return a refusal when an alert flag is used without the gate."""
    if (args.alert_sigma is not None or args.alert_min_samples is not None) and not args.alert:
        return "--alert-sigma/--alert-min-samples require --alert"
    if args.same_package_version and not args.alert:
        return "--same-package-version requires --alert"
    if args.alert_sigma is not None and args.alert_sigma <= 0:
        return "--alert-sigma must be positive"
    if args.alert_min_samples is not None and args.alert_min_samples < MIN_SAMPLES_FLOOR:
        return f"--alert-min-samples must be at least {MIN_SAMPLES_FLOOR}"
    return None


def _benchmark_usage_error(args: argparse.Namespace) -> str | None:
    """Return the usage refusal for an inconsistent benchmark invocation."""
    if args.tolerance is not None and args.compare is None:
        return "--tolerance requires --compare"
    if args.tolerance is not None and args.tolerance <= 0:
        return "tolerance must be positive"
    trend = _trend_usage_error(args)
    if trend is not None:
        return trend
    return _alert_usage_error(args)


def _cmd_benchmark(args: argparse.Namespace) -> int:
    """Run the selected probes and print (and optionally write) the scorecard."""
    if args.list:
        for name in sorted(PROBES):
            default_iterations, implementation = PROBES[name]
            summary = (implementation.__doc__ or "").strip().splitlines()[0]
            print(f"{name} (default {default_iterations} iterations): {summary}")
        return 0
    usage = _benchmark_usage_error(args)
    if usage is not None:
        print(usage, file=sys.stderr)
        return 2
    names = args.probe if args.probe else sorted(PROBES)
    context = capture_host_context()
    try:
        results = run_probes(names, iterations=args.iterations, runs=args.runs)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    scorecard = finish_scorecard(context, results)
    comparison = None
    if args.compare is not None:
        tolerance = DEFAULT_TOLERANCE_PCT if args.tolerance is None else args.tolerance
        try:
            baseline = load_baseline(Path(args.compare))
            comparison = compare_scorecards(baseline, scorecard, tolerance_pct=tolerance)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    history = None
    if args.trend is not None:
        try:
            append_scorecard(Path(args.trend), scorecard)
            history = load_history(Path(args.trend))
        except (OSError, sqlite3.Error) as exc:
            print(f"cannot record the trend run: {exc}", file=sys.stderr)
            return 2
    drift = None
    if args.alert and history is not None:
        drift = assess_drift(
            history,
            sigma=args.alert_sigma if args.alert_sigma is not None else DEFAULT_ALERT_SIGMA,
            min_samples=(
                args.alert_min_samples
                if args.alert_min_samples is not None
                else DEFAULT_MIN_SAMPLES
            ),
            same_package_version=args.same_package_version,
        )
    if args.json:
        document = scorecard_to_json(scorecard)
        if comparison is not None:
            document["comparison"] = comparison_to_json(comparison)
        if history is not None:
            document["trend"] = trend_to_json(history)
        if drift is not None:
            document["drift"] = drift_to_json(drift)
        print(json.dumps(document, indent=2, sort_keys=True))
    else:
        print(render_scorecard_human(scorecard))
        if comparison is not None:
            print()
            print(render_comparison_human(comparison))
        if history is not None:
            print()
            print(render_trend_human(history, ascii_glyphs=args.ascii))
        if drift is not None:
            print()
            print(render_drift_human(drift))
    if args.export_csv is not None and history is not None:
        try:
            Path(args.export_csv).write_text(trend_to_csv(history), encoding="utf-8")
        except OSError as exc:
            print(f"cannot write the trend CSV: {exc}", file=sys.stderr)
            return 2
        print(f"trend CSV written to {args.export_csv}")
    if args.results is not None:
        write_scorecard(Path(args.results), scorecard)
    if comparison is not None and comparison.regressions:
        return 1
    if drift is not None and drift.findings:
        return 1
    return 0


def _add_alert_arguments(parser: argparse.ArgumentParser) -> None:
    """Register the statistical-gate flags on the benchmark parser."""
    parser.add_argument(
        "--alert",
        action="store_true",
        help=(
            "Gate the run against its own --trend history: a metric further than "
            "--alert-sigma from the median of its same-host predecessors exits 1. "
            "A series with fewer than --alert-min-samples same-host samples is "
            "reported as insufficient, never silently gated."
        ),
    )
    parser.add_argument(
        "--same-package-version",
        action="store_true",
        help=(
            "With --alert, keep the drift population inside one package version. "
            "By default it is the same CPU model and governor across versions."
        ),
    )
    parser.add_argument(
        "--alert-sigma",
        type=float,
        default=None,
        metavar="SIGMA",
        help=(
            "Sigma distance beyond which --alert counts a metric as drift "
            f"(default {DEFAULT_ALERT_SIGMA:g})."
        ),
    )
    parser.add_argument(
        "--alert-min-samples",
        type=int,
        default=None,
        metavar="N",
        help=(
            "Same-host samples (latest included) a series needs before --alert "
            f"gates it (default {DEFAULT_MIN_SAMPLES}, floor {MIN_SAMPLES_FLOOR})."
        ),
    )


def _add_measurement_arguments(parser: argparse.ArgumentParser) -> None:
    """Register the flags that select and repeat the probes."""
    parser.add_argument(
        "--probe",
        action="append",
        default=None,
        metavar="NAME",
        help="Run only this probe (repeatable); default runs every probe. See --list.",
    )
    parser.add_argument(
        "--iterations",
        type=int,
        default=None,
        help="Override every selected probe's default iteration count (positive).",
    )
    parser.add_argument(
        "--runs",
        type=int,
        default=1,
        metavar="N",
        help=(
            "Repeat the selected probes N times and report the mean of the runs with "
            "its expanded uncertainty (95 %%, from the spread of the runs). The default "
            "is one run, which states no uncertainty."
        ),
    )


def add_parsers(subparsers: _SubParsers) -> None:
    """Register the ``benchmark`` subparser."""
    parser = subparsers.add_parser(
        "benchmark",
        help=(
            "Benchmark the installed package (event store, relay encoding, live hub "
            "round-trips) and print a scorecard with honest host context."
        ),
    )
    _add_measurement_arguments(parser)
    parser.add_argument(
        "--results",
        default=None,
        metavar="FILE",
        help="Also write the scorecard JSON to this file.",
    )
    parser.add_argument(
        "--compare",
        default=None,
        metavar="BASELINE",
        help=(
            "Compare against a scorecard saved with --results; exit 1 when throughput "
            "or latency regresses beyond the tolerance. Refused across CPU models."
        ),
    )
    parser.add_argument(
        "--tolerance",
        type=float,
        default=None,
        metavar="PCT",
        help=(
            "Allowed drift in percent before --compare counts a regression "
            f"(default {DEFAULT_TOLERANCE_PCT:g}, sized for shared-workstation noise)."
        ),
    )
    parser.add_argument(
        "--trend",
        default=None,
        metavar="STORE",
        help=(
            "Append this run to a local SQLite history and render per-metric sparkline "
            "trends across every stored run; host/package context changes are annotated "
            "as breaks, not silently connected."
        ),
    )
    _add_alert_arguments(parser)
    parser.add_argument(
        "--export-csv",
        default=None,
        metavar="FILE",
        help=(
            "Also write the --trend history as long-format CSV (one row per stored "
            "metric value, context columns on every row) for spreadsheets and "
            "external monitors."
        ),
    )
    parser.add_argument(
        "--ascii",
        action="store_true",
        help=(
            "Render the --trend sparklines with printable ASCII glyphs instead of "
            "Unicode blocks, for consoles and CI log viewers without UTF-8."
        ),
    )
    parser.add_argument("--list", action="store_true", help="List the available probes and exit.")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")
    parser.set_defaults(func=_cmd_benchmark)
