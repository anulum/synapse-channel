#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — daily PyPI download snapshot, recorded to a CSV time series
"""Record SYNAPSE CHANNEL's daily PyPI downloads to its bounded CSV time series.

The package identity and writable CSV path are deliberately pinned to this
repository. The tool fetches the per-day series from pypistats' ``/overall``
endpoint and upserts it by date into a CSV, keeping both the ``without_mirrors``
count (the meaningful one — it strips mirror-sync traffic) and the
``with_mirrors`` count. Upserting by date means a missed run self-heals on the
next one and history is never lost, even as the upstream 180-day window rolls
forward.

The canonical daily series lives on the ``metrics`` branch at the exact project
path ``downloads/synapse-channel.csv``. The accompanying workflow uses the
``--project-csv-only`` guard before it can stage or push that single path. The
default-branch seed remains a recovery snapshot and is never written by the bot.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
import time
import tomllib
import urllib.error
from collections.abc import Callable
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.https_fetch import FetchRefusedError, read_https

PYPISTATS_OVERALL = "https://pypistats.org/api/packages/{package}/overall"
"""The pypistats endpoint returning the full available per-day download series."""

CATEGORIES = ("without_mirrors", "with_mirrors")
"""Recorded download categories, most-meaningful first."""

RETRYABLE_STATUSES = (429, 500, 502, 503, 504)
"""Upstream statuses worth retrying: throttles and transient server/gateway failures."""

RETRY_SCHEDULE = (30.0, 60.0, 120.0)
"""Fallback seconds between attempts when the throttle names no Retry-After."""

HTTP_TIMEOUT = 30.0
"""Maximum seconds allocated to one pypistats request."""

MAX_PAYLOAD_BYTES = 4_000_000
"""The most bytes read of one series; half a year of days takes about thirty thousand."""

MAX_RETRY_AFTER = 120.0
"""Ceiling for an upstream Retry-After, so a hostile header cannot hang the job."""

MAX_FETCH_BUDGET_SECONDS = HTTP_TIMEOUT * (len(RETRY_SCHEDULE) + 1) + MAX_RETRY_AFTER * len(
    RETRY_SCHEDULE
)
"""Worst-case request plus retry time; 480 seconds within the 20-minute job."""

PROJECT_PACKAGE = "synapse-channel"
"""Distribution identity accepted by the repository's bounded metrics writer."""

PROJECT_CSV = Path("downloads/synapse-channel.csv")
"""Only repository path the bounded metrics writer may update."""

Fetch = Callable[[str], bytes]
"""A URL-to-bytes fetcher, injected so the network call is replaceable in tests."""

Sleep = Callable[[float], None]
"""A seconds-sleeper, injected so retry pacing is instant in tests."""


def detect_package(pyproject_path: Path) -> str:
    """Return the distribution name from a ``pyproject.toml``'s ``[project] name``."""
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    name = str(data.get("project", {}).get("name", "")).strip()
    if not name:
        raise ValueError(f"no [project] name in {pyproject_path}")
    return name


def require_project_csv_target(package: str, csv_path: Path) -> None:
    """Refuse any metrics-writer target except this repository's exact CSV.

    The workflow runs from the checked-out ``metrics`` branch, so a lexical
    exact-path check is intentional: absolute paths, alternate dot spellings,
    and a different distribution name all fail closed before network access.
    """
    if package != PROJECT_PACKAGE:
        raise ValueError(f"project metrics package must be {PROJECT_PACKAGE!r}")
    if csv_path.is_absolute() or csv_path.as_posix() != PROJECT_CSV.as_posix():
        raise ValueError(f"project metrics CSV must be {PROJECT_CSV.as_posix()!r}")


def _http_get(url: str) -> bytes:
    """Fetch a URL and return its body as bytes (the default network fetcher)."""
    return read_https(url, limit=MAX_PAYLOAD_BYTES, timeout=HTTP_TIMEOUT)


def fetch_overall(package: str, fetch: Fetch = _http_get) -> dict[str, Any]:
    """Fetch and decode the pypistats ``/overall`` payload for ``package``."""
    raw = fetch(PYPISTATS_OVERALL.format(package=package))
    decoded: dict[str, Any] = json.loads(raw)
    return decoded


def _retry_delay(exc: urllib.error.HTTPError, fallback: float) -> float:
    """Honour a plausible upstream ``Retry-After``, else use the schedule's wait."""
    header = str(exc.headers.get("Retry-After", "")) if exc.headers else ""
    try:
        delay = float(header)
    except ValueError:
        return fallback
    if not math.isfinite(delay):
        return fallback
    return min(max(delay, 1.0), MAX_RETRY_AFTER)


def fetch_overall_with_retry(
    package: str, fetch: Fetch = _http_get, sleep: Sleep = time.sleep
) -> dict[str, Any] | None:
    """Fetch ``/overall``, waiting out transient upstream throttles.

    pypistats rate-limits shared CI runner addresses, so a 429 (and the
    transient server/gateway statuses) earns a paced retry per ``RETRY_SCHEDULE``.
    Returns ``None`` only when every attempt ended retryable — the caller
    records a skipped day, which the per-date upsert self-heals on the next
    run. Any other failure propagates unchanged.
    """
    for delay in (*RETRY_SCHEDULE, None):
        try:
            return fetch_overall(package, fetch)
        except urllib.error.HTTPError as exc:
            # Close the refused response's socket now, not at garbage collection.
            exc.close()
            if exc.code not in RETRYABLE_STATUSES:
                raise
            if delay is not None:
                sleep(_retry_delay(exc, delay))
    return None


def daily_counts(overall: dict[str, Any]) -> dict[str, dict[str, int]]:
    """Reduce an ``/overall`` payload to ``{date: {category: downloads}}``.

    Rows with an unknown category, a missing date, or a non-integer count are
    skipped rather than aborting the snapshot, so one malformed row upstream does
    not lose the whole day.
    """
    counts: dict[str, dict[str, int]] = {}
    for row in overall.get("data", []):
        category = str(row.get("category", ""))
        if category not in CATEGORIES:
            continue
        date = str(row.get("date", "")).strip()
        if not date:
            continue
        try:
            downloads = int(row.get("downloads", 0))
        except (TypeError, ValueError):
            continue
        counts.setdefault(date, {})[category] = downloads
    return counts


def read_csv(path: Path) -> dict[str, dict[str, int]]:
    """Read an existing snapshot CSV into ``{date: {category: downloads}}``."""
    if not path.exists():
        return {}
    rows: dict[str, dict[str, int]] = {}
    with path.open(newline="", encoding="utf-8") as handle:
        for record in csv.DictReader(handle):
            date = (record.get("date") or "").strip()
            if not date:
                continue
            rows[date] = {category: int(record.get(category) or 0) for category in CATEGORIES}
    return rows


def merge(
    existing: dict[str, dict[str, int]], fresh: dict[str, dict[str, int]]
) -> dict[str, dict[str, int]]:
    """Upsert ``fresh`` per-date counts onto ``existing``, preserving older dates."""
    merged: dict[str, dict[str, int]] = {date: dict(values) for date, values in existing.items()}
    for date, values in fresh.items():
        merged.setdefault(date, {}).update(values)
    return merged


def write_csv(path: Path, rows: dict[str, dict[str, int]]) -> None:
    """Write the per-date counts to ``path`` as a header + date-sorted CSV."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["date", *CATEGORIES])
        for date in sorted(rows):
            writer.writerow([date, *(rows[date].get(category, 0) for category in CATEGORIES)])


def _summary(package: str, rows: dict[str, dict[str, int]]) -> str:
    """Return a one-line summary of the latest recorded day, or an empty-series note."""
    if not rows:
        return f"{package}: no download data available yet"
    latest = max(rows)
    without = rows[latest].get("without_mirrors", 0)
    with_mirrors = rows[latest].get("with_mirrors", 0)
    return (
        f"{package}: {len(rows)} days recorded; latest {latest} "
        f"without_mirrors={without} with_mirrors={with_mirrors}"
    )


def main(argv: list[str] | None = None, fetch: Fetch = _http_get, sleep: Sleep = time.sleep) -> int:
    """Snapshot downloads for the resolved package and upsert them into ``--csv``."""
    parser = argparse.ArgumentParser(description="Record a daily PyPI download snapshot.")
    parser.add_argument("--pyproject", default="pyproject.toml", help="Path to pyproject.toml.")
    parser.add_argument("--package", default=None, help="Override the package name.")
    parser.add_argument("--csv", default=None, help="CSV time series to upsert into.")
    parser.add_argument(
        "--project-csv-only",
        action="store_true",
        help="Refuse every package/path except downloads/synapse-channel.csv.",
    )
    parser.add_argument(
        "--print-package",
        action="store_true",
        help="Print the resolved package name and exit (for shell use).",
    )
    args = parser.parse_args(argv)

    package = args.package or detect_package(Path(args.pyproject))
    if args.print_package:
        print(package)
        return 0
    if not args.csv:
        parser.error("--csv is required unless --print-package is given")

    csv_path = Path(args.csv)
    if args.project_csv_only:
        try:
            require_project_csv_target(package, csv_path)
        except ValueError as exc:
            parser.error(str(exc))

    try:
        overall = fetch_overall_with_retry(package, fetch, sleep)
    except (urllib.error.URLError, FetchRefusedError) as exc:
        # A genuine failure must not crash with a traceback or corrupt the
        # existing series; fail cleanly and let the next run backfill the day.
        print(f"{package}: could not fetch download stats: {exc}", file=sys.stderr)
        return 1
    if overall is None:
        # A transient upstream failure that outlasts all retries leaves the
        # existing series intact; report the skipped day — the upsert model
        # backfills the missing day from the rolling window on the next run.
        print(
            f"{package}: upstream throttle or server failure persisted across retries; "
            "skipping this snapshot (the per-date upsert self-heals next run)",
            file=sys.stderr,
        )
        return 0
    fresh = daily_counts(overall)
    merged = merge(read_csv(csv_path), fresh)
    write_csv(csv_path, merged)
    print(_summary(package, merged))
    return 0


if __name__ == "__main__":
    sys.exit(main())
