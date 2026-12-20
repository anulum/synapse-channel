# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — Python lock audit with expiring advisory exceptions scoped to one lock
"""Fail on every advisory in a committed Python lock unless an expiring exception covers it.

``pip-audit -r LOCK --format json`` lists each pinned dependency of a lock with
the advisories it carries, each by its id and aliases. A lock passes only when
every reported advisory is named, for that lock, package and version, by an
exception that has not expired. Any other advisory, an expired exception or an
audit that cannot be read fails, as plain ``pip-audit`` would. An exception
lasts at most thirty days and covers only the lock it names; renewing it needs a
new grant. An active exception for a judged lock that its audit did not use is a
warning. A lock that pins hashes is audited with ``--disable-pip
--require-hashes``; ``--vulnerability-service`` chooses PyPI (the default) or OSV.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path, PurePosixPath
from typing import Any, cast

MAX_EXCEPTION_DAYS = 30
SERVICES = ("pypi", "osv")
HASHED_FLAGS = ("--disable-pip", "--require-hashes")
_FIELDS = frozenset({"advisory", "lock", "package", "version", "granted", "expires", "reason"})
_GHSA = re.compile(r"GHSA(?:-[a-z0-9]{4}){3}")
_NAME_SEPARATORS = re.compile(r"[-_.]+")

Runner = Callable[..., "subprocess.CompletedProcess[str]"]


class AuditGateError(ValueError):
    """The audit cannot be judged: a malformed input or an invalid exception."""


@dataclass(frozen=True)
class AdvisoryException:
    """One granted, expiring exception for one advisory of one pinned package in one lock."""

    advisory: str
    lock: str
    package: str
    version: str
    granted: date
    expires: date
    reason: str


def canonical_name(name: str) -> str:
    """Return the PEP 503 normalised form of a distribution name."""
    return _NAME_SEPARATORS.sub("-", name).lower()


def lock_key(path: Path | str) -> str:
    """Return the POSIX form of a lock path as the exceptions file names it."""
    return Path(path).as_posix()


def _lock(value: str, advisory: str) -> str:
    path = PurePosixPath(value)
    if (
        path.is_absolute()
        or ".." in path.parts
        or path.suffix != ".txt"
        or path.as_posix() != value
    ):
        raise AuditGateError(
            f"{advisory}: the lock must be a repository-relative .txt path, not {value!r}"
        )
    return value


def parse_exception(item: object) -> AdvisoryException:
    """Validate one exception entry: one lock, one pinned package, one to thirty days."""
    if not isinstance(item, dict) or set(item) != _FIELDS:
        raise AuditGateError(f"an exception needs exactly the fields {sorted(_FIELDS)}")
    if not all(isinstance(item[key], str) for key in _FIELDS):
        raise AuditGateError("every field of an exception is a string")
    advisory, lock, package, version, reason = (
        item[key].strip() for key in ("advisory", "lock", "package", "version", "reason")
    )
    if not _GHSA.fullmatch(advisory):
        raise AuditGateError(f"{advisory!r} is not a GitHub advisory id")
    if not package or not version or not reason:
        raise AuditGateError(f"{advisory}: an exception names its package, version and reason")
    granted = date.fromisoformat(item["granted"])
    expires = date.fromisoformat(item["expires"])
    span = (expires - granted).days
    if not 1 <= span <= MAX_EXCEPTION_DAYS:
        raise AuditGateError(
            f"{advisory}: an exception lasts 1 to {MAX_EXCEPTION_DAYS} days, not {span}"
        )
    return AdvisoryException(
        advisory, _lock(lock, advisory), package, version, granted, expires, reason
    )


def load_exceptions(path: Path) -> tuple[AdvisoryException, ...]:
    """Read the exceptions file: ``{"schema": 1, "exceptions": [...]}``."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if (
        not isinstance(data, dict)
        or data.get("schema") != 1
        or not isinstance(data.get("exceptions"), list)
    ):
        raise AuditGateError("the exceptions file must be {schema: 1, exceptions: [...]}")
    exceptions = tuple(parse_exception(item) for item in data["exceptions"])
    keys = [
        (item.advisory, item.lock, canonical_name(item.package), item.version)
        for item in exceptions
    ]
    if len(set(keys)) != len(keys):
        raise AuditGateError("the exceptions file names one advisory twice for the same pin")
    return exceptions


AUDIT_TIMEOUT_SECONDS = "60"
"""Socket timeout, in seconds, pip-audit gets for each vulnerability service request."""


def audit_command(lock: Path, *, hashed: bool, service: str) -> list[str]:
    """Return the pip-audit command that reads one lock's pins as JSON."""
    return [
        sys.executable,
        "-m",
        "pip_audit",
        *(HASHED_FLAGS if hashed else ()),
        "-r",
        str(lock),
        "--progress-spinner=off",
        # pip-audit's per-request socket timeout defaults to 15 s, which a slow
        # vulnerability service has exceeded on hosted runners.
        "--timeout",
        AUDIT_TIMEOUT_SECONDS,
        "--format",
        "json",
        "--vulnerability-service",
        service,
    ]


def run_audit(lock: Path, service: str, runner: Runner = subprocess.run) -> dict[str, Any]:
    """Run pip-audit over one lock and return its JSON report."""
    hashed = "--hash=" in lock.read_text(encoding="utf-8")
    completed = runner(
        audit_command(lock, hashed=hashed, service=service),
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    try:
        report = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise AuditGateError(
            f"pip-audit printed no JSON report (exit {completed.returncode}):"
            f" {completed.stderr.strip()[-300:]}"
        ) from exc
    if not isinstance(report, dict) or not isinstance(report.get("dependencies"), list):
        raise AuditGateError(f"pip-audit returned no dependency list: {str(report)[:300]}")
    found = any(dependency.get("vulns") for dependency in report["dependencies"])
    if (completed.returncode, found) not in {(0, False), (1, True)}:
        raise AuditGateError(f"pip-audit exit {completed.returncode} disagrees with its report")
    return cast(dict[str, Any], report)


def _covering(
    vuln: Mapping[str, Any],
    name: str,
    version: str,
    active: Sequence[AdvisoryException],
) -> AdvisoryException | None:
    ids = {str(vuln.get("id")), *(str(alias) for alias in vuln.get("aliases") or [])}
    for item in active:
        if (
            item.advisory in ids
            and canonical_name(item.package) == canonical_name(name)
            and item.version == version
        ):
            return item
    return None


def judge(
    report: Mapping[str, Any],
    lock: str,
    exceptions: Sequence[AdvisoryException],
    today: date,
) -> tuple[list[str], set[AdvisoryException], list[str]]:
    """Return the failures, the exceptions used and the skipped pins of one lock's report."""
    failures = [
        f"{item.advisory}: the exception expired on {item.expires}"
        for item in exceptions
        if today >= item.expires
    ]
    active = [item for item in exceptions if today < item.expires and item.lock == lock]
    used: set[AdvisoryException] = set()
    skipped: list[str] = []
    for dependency in report["dependencies"]:
        name, version = str(dependency.get("name")), str(dependency.get("version"))
        if "skip_reason" in dependency:
            skipped.append(f"{name}: {dependency['skip_reason']}")
            continue
        for vuln in dependency.get("vulns") or []:
            covering = _covering(vuln, name, version, active)
            if covering is not None:
                used.add(covering)
                continue
            aliases = ", ".join(str(alias) for alias in vuln.get("aliases") or []) or "no alias"
            fixes = ", ".join(str(fix) for fix in vuln.get("fix_versions") or []) or "no release"
            failures.append(
                f"{name} {version}: {vuln.get('id')} ({aliases}) has no active exception"
                f" for this lock; fixed in {fixes}"
            )
    return failures, used, skipped


def unused_exception_warnings(
    exceptions: Sequence[AdvisoryException],
    used: set[AdvisoryException],
    judged: set[str],
    today: date,
) -> list[str]:
    """Return warnings for active exceptions of judged locks that no audit used.

    An expired exception is already a failure, and an exception for a lock this
    run did not judge is left to the run that judges it.
    """
    return [
        f"pip-audit gate: {item.advisory} ({item.package} {item.version} in {item.lock})"
        " is an exception the audit did not use"
        for item in exceptions
        if today < item.expires and item.lock in judged and item not in used
    ]


def _check_lock(
    lock_path: Path,
    exceptions: Sequence[AdvisoryException],
    today: date,
    service: str,
    runner: Runner,
) -> tuple[list[str], set[AdvisoryException] | None, list[str]]:
    try:
        report = run_audit(lock_path, service, runner)
    except (OSError, ValueError) as exc:
        return [str(exc)], None, []
    return judge(report, lock_key(lock_path), exceptions, today)


def main(
    argv: Sequence[str] | None = None, *, runner: Runner = subprocess.run, today: date | None = None
) -> int:
    """Audit each named lock; exit 1 on any failure, 2 on an unusable exceptions file."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--exceptions", type=Path, required=True)
    parser.add_argument("--vulnerability-service", choices=SERVICES, default="pypi")
    parser.add_argument("locks", nargs="+", type=Path)
    args = parser.parse_args(argv)
    day = today or datetime.now(UTC).date()
    try:
        exceptions = load_exceptions(args.exceptions)
    except (OSError, ValueError) as exc:
        print(f"pip-audit gate: {exc}", file=sys.stderr)
        return 2
    status = 0
    used_all: set[AdvisoryException] = set()
    judged: set[str] = set()
    for lock_path in args.locks:
        failures, used, skipped = _check_lock(
            lock_path, exceptions, day, args.vulnerability_service, runner
        )
        accepted = used or set()
        if used is not None:
            judged.add(lock_key(lock_path))
            used_all.update(used)
        for item in sorted(accepted, key=lambda entry: (entry.package, entry.advisory)):
            print(
                f"{lock_path}: {item.advisory} in {item.package} {item.version} accepted for"
                f" this lock only; the exception expires on {item.expires}"
            )
        for skip in skipped:
            print(f"{lock_path}: not audited: {skip}", file=sys.stderr)
        for failure in failures:
            print(f"{lock_path}: {failure}", file=sys.stderr)
        status = 1 if failures else status
        if not failures and not accepted:
            print(f"{lock_path}: found 0 vulnerabilities")
    for warning in unused_exception_warnings(exceptions, used_all, judged, day):
        print(warning, file=sys.stderr)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
