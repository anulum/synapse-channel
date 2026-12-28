#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the next CPython's lane: wheel census, baseline and test comparison
"""Run the test suite on the next CPython prerelease and compare it with 3.15.

``python-next.yml`` uses these steps of this tool:

``census``
    On the prerelease interpreter, decide for every pin of the hash-locked
    development requirements whether it installs as it is. A pin installs when PyPI
    has a wheel whose tags this interpreter accepts, or when it is a named pure
    source distribution. Its environment marker may exclude it here instead. Every
    other pin is *missing*. The installable pins are written back with their hashes,
    so the lane installs exactly what the lock pins. The step also refuses to run
    once the interpreter is a release candidate. At that point the exception ledger
    row has expired and must be renewed by a new record, or the lane moves into
    ``ci``.
``compare``
    Read the outcome record of every prerelease shard (``tools.pytest_outcomes``)
    and the 3.15 shard artifacts of the green ``ci`` run on the same commit. Report
    a **delta** when a test ran and failed on the prerelease but passed on 3.15, when
    a test module failed to import for any reason other than a missing dependency,
    or when a shard did not complete. Only a delta fails the run. A module that
    could not import because a missing dependency has no wheel yet is listed by name
    as *not run*, and so is a test that fails in the control run too.
``unexplained``
    List the failures of one shard whose report names no missing dependency. The
    shard then runs exactly these on 3.15, with the same packages installed and the
    same ones absent: the **control run**. It is needed because a test that starts a
    program reports that program's exit status, not the import that failed inside it.
    What fails in the control run fails for a missing wheel, not for the prerelease.
``extract``
    Print the lock block of one pin, so the census can install ``packaging`` with
    its hash before anything else.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.https_fetch import read_https

LEDGER_WORKFLOW = ".github/workflows/python-next.yml"
"""The workflow whose exception-ledger row governs this lane."""

IMPORT_ALIASES = {
    "_cffi_backend": "cffi",
    "grpc": "grpcio",
    "pkcs11": "python-pkcs11",
    "rpds": "rpds-py",
    "yaml": "pyyaml",
}
"""Top-level import names that differ from their distribution's name."""

CAPABILITIES = {
    "legacy-release fixture": "Prepare the historical hub fixture",
}
"""Test capabilities the lane prepares like ``ci``, by the text a test reports without them.

A shard records which of them it could not prepare on the prerelease, because a
dependency of theirs has no wheel yet. A test that then fails with that text is
listed as not run for the capability, by name; any other failure still counts.
"""

_REQUIREMENT = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)\s*(?:;\s*([^\\]+?))?\s*\\?$")
_MISSING_MODULE = re.compile(r"No module named '([\w.]+)'")
_COMPLETE_EXIT = frozenset({0, 1})
"""pytest exit statuses of a shard that ran to its end (1: some test or module failed)."""
_COMPLETE_CONTROL = _COMPLETE_EXIT | {5}
"""The same of a control run, which may also find that none of its modules has a listed test."""
_FAILED = frozenset({"failed", "error"})

MAX_RELEASE_BYTES = 16_000_000
"""The most bytes read of one release's record on PyPI, which lists every file it has."""

Fetch = Callable[[str, str], list[str]]
"""Returns the file names PyPI publishes for one pinned version."""


def normalise(name: str) -> str:
    """Return a distribution name in PEP 503 normal form."""
    return re.sub(r"[-_.]+", "-", name).lower()


@dataclass(frozen=True)
class LockEntry:
    """One pinned requirement of a hash-locked requirements file.

    Attributes
    ----------
    name, version : str
        The pin.
    marker : str or None
        Its environment marker, if any.
    block : str
        The pin's lines as they appear in the lock, hashes included.
    """

    name: str
    version: str
    marker: str | None
    block: str


def parse_lock(text: str) -> list[LockEntry]:
    """Split a ``--generate-hashes`` lock into its pinned blocks, in order.

    Raises
    ------
    ValueError
        When a requirement line is not an exact ``name==version`` pin.
    """
    entries: list[LockEntry] = []
    lines: list[str] = []
    head: re.Match[str] | None = None
    for line in [*text.splitlines(), ""]:
        if line[:1].isspace() and head is not None:
            lines.append(line)
            continue
        if head is not None:
            entries.append(
                LockEntry(head[1], head[2], head[3], "\n".join(lines).rstrip("\n") + "\n")
            )
            head, lines = None, []
        if line and not line.startswith("#"):
            head = _REQUIREMENT.match(line)
            if head is None:
                raise ValueError(f"not an exact pin: {line!r}")
            lines = [line]
    return entries


def fetch_pypi_files(name: str, version: str) -> list[str]:
    """Return the file names PyPI publishes for ``name==version``."""
    url = f"https://pypi.org/pypi/{name}/{version}/json"
    payload = json.loads(read_https(url, limit=MAX_RELEASE_BYTES, timeout=30))
    return [str(item["filename"]) for item in payload["urls"]]


@dataclass
class Census:
    """What of a lock installs on one interpreter.

    Attributes
    ----------
    python : str
        The interpreter's version.
    installable : list of LockEntry
        Pins with an accepted wheel, or named pure source distributions.
    missing : list of str
        ``name==version`` pins with neither.
    excluded : list of str
        Pins whose marker excludes this interpreter or platform.
    """

    python: str
    installable: list[LockEntry] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    excluded: list[str] = field(default_factory=list)


def take_census(
    entries: Iterable[LockEntry],
    *,
    fetch: Fetch,
    accepts: Callable[[str], bool],
    applies: Callable[[str], bool],
    pure_sdists: Iterable[str],
    python: str,
) -> Census:
    """Sort every pin into installable, missing or excluded.

    Parameters
    ----------
    entries : Iterable[LockEntry]
        The lock's pins.
    fetch : Fetch
        Lists the files PyPI publishes for a pin.
    accepts : Callable[[str], bool]
        Whether this interpreter accepts a wheel file name.
    applies : Callable[[str], bool]
        Whether an environment marker holds here.
    pure_sdists : Iterable[str]
        Distributions allowed to install from their pure-Python source archive.
    python : str
        The interpreter's version, for the record.

    Returns
    -------
    Census
        The sorted pins.
    """
    pure = {normalise(name) for name in pure_sdists}
    census = Census(python)
    for entry in entries:
        pin = f"{entry.name}=={entry.version}"
        if entry.marker is not None and not applies(entry.marker):
            census.excluded.append(pin)
            continue
        files = fetch(entry.name, entry.version)
        wheel = any(name.endswith(".whl") and accepts(name) for name in files)
        sdist = normalise(entry.name) in pure and any(name.endswith(".tar.gz") for name in files)
        if wheel or sdist:
            census.installable.append(entry)
        else:
            census.missing.append(pin)
    return census


def has_expired(release: tuple[int, int, str], expires: str) -> bool:
    """Return whether an interpreter release reached a ledger row's expiry.

    Parameters
    ----------
    release : tuple of (int, int, str)
        Major, minor and ``sys.version_info.releaselevel``.
    expires : str
        The row's expiry, a release candidate such as ``3.16.0rc1``.

    Returns
    -------
    bool
        ``True`` when the interpreter is that minor version's candidate or final.

    Raises
    ------
    ValueError
        When ``expires`` does not name a first release candidate.
    """
    match = re.fullmatch(r"(\d+)\.(\d+)\.0rc1", expires)
    if match is None:
        raise ValueError(f"expiry must name a first release candidate: {expires!r}")
    major, minor, level = release
    same = (major, minor) == (int(match[1]), int(match[2]))
    return same and level in {"candidate", "final"}


def ledger_expiry(ledger: Mapping[str, Any]) -> str:
    """Return the expiry of the one ledger row that governs this lane.

    Raises
    ------
    ValueError
        When the ledger does not hold exactly one row for the lane.
    """
    rows = [row for row in ledger.get("exceptions", []) if row.get("workflow") == LEDGER_WORKFLOW]
    if len(rows) != 1:
        raise ValueError(f"the ledger must hold exactly one row for {LEDGER_WORKFLOW}")
    return str(rows[0]["expires_at_release"])


def baseline_passed(artifacts: Sequence[Mapping[str, Any]], *, source: str, lane: str) -> set[str]:
    """Return every test that ran and passed in one green ``ci`` lane.

    A green run only publishes a shard after every test of it passed, so a test
    whose body was called passed. Every shard of the lane must be present.

    Raises
    ------
    ValueError
        When a shard belongs to another commit or lane, did not succeed, or is missing.
    """
    passed: set[str] = set()
    seen: set[int] = set()
    counts: set[int] = set()
    for artifact in artifacts:
        main = artifact["main"]
        if main["source"] != source or main["lane"] != lane or main["success"] is not True:
            raise ValueError(f"shard {main.get('index')} is not a green {lane} shard of {source}")
        seen.add(int(main["index"]))
        counts.add(int(main["count"]))
        passed.update(main["called"])
        passed.update((artifact.get("native") or {}).get("called", []))
    if len(counts) != 1 or seen != set(range(counts.pop())):
        raise ValueError(f"the {lane} lane of {source} is incomplete: shards {sorted(seen)}")
    return passed


@dataclass
class Comparison:
    """The prerelease run measured against the 3.15 baseline.

    Attributes
    ----------
    deltas : list of str
        Tests that failed here and passed on 3.15.
    import_failures : list of str
        Modules that failed to import for a reason other than a missing dependency.
    incomplete : list of str
        Shards that did not run to their end.
    not_run : dict of str to list of str
        Modules and tests not run, by the missing distribution or capability they need.
    uncompared : list of str
        Tests that failed here but did not pass on 3.15 (skipped or absent there).
    skipped_here : list of str
        Tests that passed on 3.15 but skipped themselves here, for example because an
        optional dependency is missing. They never fail the run and are always listed.
    failed_in_control : list of str
        Tests and modules that failed here and also on 3.15 without the missing wheels.
    ran : int
        How many tests ran here.
    """

    deltas: list[str] = field(default_factory=list)
    import_failures: list[str] = field(default_factory=list)
    incomplete: list[str] = field(default_factory=list)
    not_run: dict[str, list[str]] = field(default_factory=dict)
    uncompared: list[str] = field(default_factory=list)
    skipped_here: list[str] = field(default_factory=list)
    ran: int = 0
    failed_in_control: list[str] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        """Whether the run shows a real difference of the prerelease."""
        return bool(self.deltas or self.import_failures or self.incomplete)


def missing_distribution(error: str, missing: Iterable[str]) -> str | None:
    """Return the missing distribution a collection failure names, if it is one."""
    match = _MISSING_MODULE.search(error)
    if match is None:
        return None
    top = match[1].split(".")[0]
    wanted = normalise(IMPORT_ALIASES.get(top, top))
    names = {normalise(pin.split("==")[0]): pin.split("==")[0] for pin in missing}
    return names.get(wanted)


def not_run_cause(message: str, missing: Iterable[str], unavailable: Iterable[str]) -> str | None:
    """Return the missing distribution or unprepared capability a failure report names.

    Parameters
    ----------
    message : str
        The end of the failure's report.
    missing : Iterable[str]
        ``name==version`` pins without an accepted wheel.
    unavailable : Iterable[str]
        Names from :data:`CAPABILITIES` the shard could not prepare.

    Returns
    -------
    str or None
        The cause, or ``None`` when the failure is the test's own.
    """
    dist = missing_distribution(message, missing)
    if dist is not None:
        return dist
    for name in unavailable:
        if CAPABILITIES[name] in message:
            return name
    return None


def unexplained_failures(
    record: Mapping[str, Any], missing: Sequence[str], unavailable: Sequence[str]
) -> list[str]:
    """Return the failed tests and modules of one shard that name no missing cause.

    Parameters
    ----------
    record : mapping
        The shard's outcome record.
    missing : sequence of str
        ``name==version`` pins without an accepted wheel.
    unavailable : sequence of str
        Names from :data:`CAPABILITIES` the shard could not prepare.

    Returns
    -------
    list of str
        Sorted node IDs, each a test or a module.
    """
    modules = {
        failure["nodeid"]
        for failure in record["collection_errors"]
        if not_run_cause(failure["error"], missing, ()) is None
    }
    tests = {
        nodeid
        for nodeid, outcome in record["tests"].items()
        if outcome in _FAILED
        and not_run_cause(record["messages"].get(nodeid, ""), missing, unavailable) is None
    }
    return sorted(modules | tests)


def control_failures(controls: Iterable[Mapping[str, Any]]) -> set[str]:
    """Return what failed on 3.15 without the missing wheels, from the complete control runs.

    A control run that did not end properly proves nothing, so its shard's failures keep
    counting as differences of the prerelease.
    """
    failed: set[str] = set()
    for record in controls:
        if record["exitstatus"] in _COMPLETE_CONTROL:
            failed |= {name for name, outcome in record["tests"].items() if outcome in _FAILED}
            failed |= {failure["nodeid"] for failure in record["collection_errors"]}
    return failed


def incomplete_shards(
    records: Sequence[Mapping[str, Any]], *, expected: int | None = None
) -> list[str]:
    """Return why the prerelease shard records do not make one complete run.

    Parameters
    ----------
    records : sequence of mapping
        The shard outcome records, each with its pytest ``exitstatus``.
    expected : int, optional
        How many shard records a complete run has; ``None`` checks the exits only.

    Returns
    -------
    list of str
        One line per record whose pytest exit is not 0 or 1, which did not finish its
        tests, and one when fewer records than ``expected`` arrived; empty when complete.
    """
    problems = [
        f"shard record {index}: pytest exit {record['exitstatus']}"
        for index, record in enumerate(records)
        if record["exitstatus"] not in _COMPLETE_EXIT
    ]
    if expected is not None and len(records) < expected:
        problems.append(f"only {len(records)} of {expected} shard records")
    return problems


def compare(
    records: Sequence[Mapping[str, Any]],
    *,
    baseline: set[str],
    missing: Sequence[str],
    unavailable: Sequence[str] = (),
    controls: Sequence[Mapping[str, Any]] = (),
) -> Comparison:
    """Measure the prerelease shard records against the 3.15 baseline and the control runs."""
    result = Comparison(incomplete=incomplete_shards(records))
    in_control = control_failures(controls)
    for record in records:
        unexplained = set(unexplained_failures(record, missing, unavailable))
        modules = {failure["nodeid"]: failure["error"] for failure in record["collection_errors"]}
        failed = {name for name, outcome in record["tests"].items() if outcome in _FAILED}
        for nodeid in (modules.keys() | failed) - unexplained:
            text = modules.get(nodeid) or record["messages"][nodeid]
            cause = str(not_run_cause(text, missing, unavailable))
            result.not_run.setdefault(cause, []).append(nodeid)
        result.failed_in_control += unexplained & in_control
        for nodeid in unexplained - in_control:
            if nodeid in modules:
                result.import_failures.append(nodeid)
            else:
                (result.deltas if nodeid in baseline else result.uncompared).append(nodeid)
        skipped = {name for name, outcome in record["tests"].items() if outcome == "skipped"}
        result.skipped_here += skipped & baseline
        result.ran += len(record["tests"]) - len(skipped)
    for values in (
        result.deltas,
        result.import_failures,
        result.uncompared,
        result.skipped_here,
        result.failed_in_control,
    ):
        values.sort()
    return result


def render_summary(
    comparison: Comparison | None, *, census: Mapping[str, Any], source: str, note: str = ""
) -> str:
    """Return the run's Markdown summary; ``comparison`` is ``None`` without a baseline."""
    lines = [
        f"## python-next: CPython {census['python']} against 3.15 on `{source}`",
        "",
        f"- Missing wheels, not installed ({len(census['missing'])}): "
        + (", ".join(f"`{pin}`" for pin in census["missing"]) or "none"),
    ]
    if note:
        lines.append(f"- {note}")
    if comparison is None:
        lines.append("- No green 3.15 baseline for this commit: nothing was compared.")
        return "\n".join(lines) + "\n"
    verdict = "**FAILED**: a real 3.16 difference" if comparison.failed else "passed"
    lines += [f"- Tests run: {comparison.ran}. Verdict: {verdict}.", ""]
    sections = [
        ("Failed here, passed on 3.15", comparison.deltas),
        ("Modules that failed to import", comparison.import_failures),
        ("Shards that did not complete", comparison.incomplete),
        ("Failed here, not passed on 3.15 (not compared)", comparison.uncompared),
        ("Skipped here, passed on 3.15", comparison.skipped_here),
        ("Not run: fails on 3.15 too without the missing wheels", comparison.failed_in_control),
    ]
    for title, items in sections:
        if items:
            lines += [f"### {title} ({len(items)})", "", *(f"- `{item}`" for item in items), ""]
    for dist, modules in sorted(comparison.not_run.items()):
        lines += [f"### Not run: missing `{dist}` ({len(modules)})", ""]
        lines += [*(f"- `{module}`" for module in sorted(modules)), ""]
    return "\n".join(lines)


def _load_json_files(directory: Path, pattern: str) -> list[dict[str, Any]]:
    return [
        json.loads(path.read_text(encoding="utf-8")) for path in sorted(directory.rglob(pattern))
    ]


def ci_pytest_files(workflow_text: str) -> str:
    """Return the ``python_files`` override ``ci`` gives every test shard.

    The lane collects exactly the files ``ci`` collects, so a test is compared with
    the same test, and the list is read from ``ci.yml`` rather than copied.

    Raises
    ------
    ValueError
        When ``ci.yml`` does not set ``CI_PYTEST_FILES`` exactly once.
    """
    values = re.findall(r'^\s*CI_PYTEST_FILES:\s*"([^"\n]+)"\s*$', workflow_text, re.MULTILINE)
    if len(values) != 1:
        raise ValueError("ci.yml must set CI_PYTEST_FILES exactly once")
    return str(values[0])


def unavailable_capabilities(records: Iterable[Mapping[str, Any]]) -> list[str]:
    """Return the capabilities any shard could not prepare.

    Raises
    ------
    ValueError
        When a shard names a capability this tool does not know.
    """
    names = sorted({name for record in records for name in record["unavailable"]})
    unknown = [name for name in names if name not in CAPABILITIES]
    if unknown:
        raise ValueError(f"unknown capabilities: {unknown}")
    return names


def _cmd_extract(args: argparse.Namespace) -> int:
    entries = parse_lock(Path(args.lock).read_text(encoding="utf-8"))
    blocks = [entry.block for entry in entries if normalise(entry.name) == normalise(args.name)]
    if len(blocks) != 1:
        print(f"python-next: {args.name} is not pinned once in {args.lock}", file=sys.stderr)
        return 2
    sys.stdout.write(blocks[0])
    return 0


def _cmd_pytest_files(args: argparse.Namespace) -> int:
    print(ci_pytest_files(Path(args.workflow).read_text(encoding="utf-8")))
    return 0


def _cmd_census(args: argparse.Namespace) -> int:
    from packaging.markers import Marker
    from packaging.tags import sys_tags
    from packaging.utils import parse_wheel_filename

    expires = ledger_expiry(json.loads(Path(args.ledger).read_text(encoding="utf-8")))
    info = sys.version_info
    if has_expired((info.major, info.minor, info.releaselevel), expires):
        print(
            f"python-next: the ledger row expired at {expires}; renew it by a new record "
            "or move this lane into ci",
            file=sys.stderr,
        )
        return 1
    tags = set(sys_tags())
    version = ".".join(str(part) for part in info[:3]) + f"{info.releaselevel}{info.serial}"

    def sort(lock: str) -> Census:
        return take_census(
            parse_lock(Path(lock).read_text(encoding="utf-8")),
            fetch=fetch_pypi_files,
            accepts=lambda name: bool(tags & set(parse_wheel_filename(name)[3])),
            applies=lambda marker: Marker(marker).evaluate(),
            pure_sdists=args.pure_sdist,
            python=version,
        )

    census = sort(args.lock)
    missing = list(census.missing)
    for lock in args.report_lock:
        missing += [pin for pin in sort(lock).missing if pin not in missing]
    Path(args.filtered).write_text(
        "".join(entry.block for entry in census.installable), encoding="utf-8"
    )
    record = {"python": version, "missing": missing, "excluded": census.excluded}
    Path(args.output).write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    print(f"python-next: {len(census.installable)} installable, missing: {missing}")
    return 0


def _cmd_unexplained(args: argparse.Namespace) -> int:
    census = json.loads(Path(args.census).read_text(encoding="utf-8"))
    record = json.loads(Path(args.outcomes).read_text(encoding="utf-8"))
    unavailable = unavailable_capabilities(
        [json.loads(Path(args.capabilities).read_text(encoding="utf-8"))]
    )
    nodeids = unexplained_failures(record, census["missing"], unavailable)
    files = sorted({nodeid.split("::")[0] for nodeid in nodeids})
    Path(args.output).write_text(json.dumps(nodeids, indent=1) + "\n", encoding="utf-8")
    Path(args.files).write_text("".join(f"{name}\n" for name in files), encoding="utf-8")
    print(f"count={len(nodeids)}")
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    census = json.loads(Path(args.census).read_text(encoding="utf-8"))
    records = _load_json_files(Path(args.outcomes), "outcomes*.json")
    unavailable = unavailable_capabilities(
        _load_json_files(Path(args.capabilities), "capabilities*.json")
    )
    controls = _load_json_files(Path(args.outcomes), "control*.json")
    artifacts = _load_json_files(Path(args.baseline), "artifact.json")
    comparison: Comparison | None = None
    refused = False
    notes = [f"Capability not prepared: {name}." for name in unavailable]
    if not records:
        notes.append("No prerelease shard record was found.")
    unfinished = [r["exitstatus"] for r in controls if r["exitstatus"] not in _COMPLETE_CONTROL]
    if unfinished:
        notes.append(f"Control runs that did not complete, not used: pytest exit {unfinished}.")
    if artifacts:
        try:
            passed = baseline_passed(artifacts, source=args.source, lane="linux-3.15")
        except ValueError as exc:
            notes.append(f"Baseline refused: {exc}.")
            refused = True
        else:
            comparison = compare(
                records,
                baseline=passed,
                missing=census["missing"],
                unavailable=unavailable,
                controls=controls,
            )
    # A run that did not complete fails whether or not a baseline was there to compare.
    problems = incomplete_shards(records, expected=args.expected_shards)
    if comparison is not None:
        comparison.incomplete.extend(p for p in problems if p not in comparison.incomplete)
    elif problems:
        notes.append(f"Shards that did not complete: {'; '.join(problems)}.")
    summary = render_summary(comparison, census=census, source=args.source, note=" ".join(notes))
    Path(args.summary).write_text(summary, encoding="utf-8")
    print(summary)
    # Absent artifacts are a known gap; artifacts that are present but refused are not.
    if not records or refused:
        return 1
    if comparison is None:
        return 1 if problems else 0
    return 1 if comparison.failed else 0


def build_parser() -> argparse.ArgumentParser:
    """Return the command-line parser of the lane's steps."""
    parser = argparse.ArgumentParser(prog="python_next", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    extract = sub.add_parser("extract", help="print one pin's lock block")
    extract.add_argument("--lock", required=True)
    extract.add_argument("--name", required=True)
    extract.set_defaults(func=_cmd_extract)
    files = sub.add_parser("pytest-files", help="print the python_files override of ci")
    files.add_argument("--workflow", required=True)
    files.set_defaults(func=_cmd_pytest_files)
    census = sub.add_parser("census", help="sort the lock's pins for this interpreter")
    census.add_argument("--lock", required=True)
    census.add_argument("--report-lock", action="append", default=[])
    census.add_argument("--ledger", required=True)
    census.add_argument("--pure-sdist", action="append", default=[])
    census.add_argument("--output", required=True)
    census.add_argument("--filtered", required=True)
    census.set_defaults(func=_cmd_census)
    unexplained = sub.add_parser("unexplained", help="list the failures no missing wheel explains")
    unexplained.add_argument("--census", required=True)
    unexplained.add_argument("--outcomes", required=True)
    unexplained.add_argument("--capabilities", required=True)
    unexplained.add_argument("--output", required=True)
    unexplained.add_argument("--files", required=True)
    unexplained.set_defaults(func=_cmd_unexplained)
    comparison = sub.add_parser("compare", help="measure the shards against the 3.15 baseline")
    comparison.add_argument("--census", required=True)
    comparison.add_argument("--outcomes", required=True)
    comparison.add_argument("--capabilities", required=True)
    comparison.add_argument("--baseline", required=True)
    comparison.add_argument("--expected-shards", type=int, required=True)
    comparison.add_argument("--source", required=True)
    comparison.add_argument("--summary", required=True)
    comparison.set_defaults(func=_cmd_compare)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run one step and return its exit status."""
    args = build_parser().parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
