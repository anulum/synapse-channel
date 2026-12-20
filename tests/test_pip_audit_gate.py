# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — Python lock audit gate with expiring exceptions scoped to one lock
"""A Python advisory passes only under an active, lock-scoped, thirty-day exception."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from tools.pip_audit_gate import (
    HASHED_FLAGS,
    MAX_EXCEPTION_DAYS,
    AdvisoryException,
    AuditGateError,
    audit_command,
    canonical_name,
    judge,
    load_exceptions,
    lock_key,
    main,
    parse_exception,
    run_audit,
    unused_exception_warnings,
)

ROOT = Path(__file__).resolve().parents[1]
COMMITTED = ROOT / ".github" / "pip-audit-exceptions.json"
ADVISORY = "GHSA-qx49-fqc8-xw99"
ALIAS = "CVE-2026-115563"
LOCK = ".github/requirements/requirements-semgrep.txt"
GRANTED = date(2026, 12, 8)
EXPIRES = date(2027, 1, 7)
TODAY = date(2026, 12, 9)


def _exception(**changes: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "advisory": ADVISORY,
        "lock": LOCK,
        "package": "mcp",
        "version": "1.29.0",
        "granted": GRANTED.isoformat(),
        "expires": EXPIRES.isoformat(),
        "reason": "only Semgrep's unused MCP server reaches it",
    }
    item.update(changes)
    return item


def _granted(**changes: Any) -> AdvisoryException:
    return parse_exception(_exception(**changes))


def _vuln(vuln_id: str = ALIAS, aliases: list[str] | None = None) -> dict[str, Any]:
    return {
        "id": vuln_id,
        "fix_versions": ["1.30.0", "2.2.0"],
        "aliases": [ADVISORY] if aliases is None else aliases,
        "description": "OAuth client could send credentials elsewhere",
    }


def _report(*dependencies: dict[str, Any]) -> dict[str, Any]:
    return {"dependencies": list(dependencies), "fixes": []}


def _mcp(*vulns: dict[str, Any], version: str = "1.29.0") -> dict[str, Any]:
    return {"name": "mcp", "version": version, "vulns": list(vulns)}


class _Runner:
    """Record each command and answer with one canned pip-audit result."""

    def __init__(self, report: object, returncode: int, stderr: str = "") -> None:
        self.stdout = report if isinstance(report, str) else json.dumps(report)
        self.returncode = returncode
        self.stderr = stderr
        self.commands: list[list[str]] = []

    def __call__(self, command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        assert kwargs == {"capture_output": True, "text": True, "check": False, "timeout": 600}
        self.commands.append(command)
        return subprocess.CompletedProcess(command, self.returncode, self.stdout, self.stderr)


def _write_lock(tmp_path: Path, text: str = "mcp==1.29.0 \\\n    --hash=sha256:00\n") -> Path:
    lock = tmp_path / ".github" / "requirements" / "requirements-semgrep.txt"
    lock.parent.mkdir(parents=True)
    lock.write_text(text, encoding="utf-8")
    return lock


def _write_exceptions(tmp_path: Path, *items: dict[str, Any]) -> Path:
    path = tmp_path / "pip-audit-exceptions.json"
    path.write_text(json.dumps({"schema": 1, "exceptions": list(items)}), encoding="utf-8")
    return path


def test_an_exception_is_one_advisory_of_one_pin_in_one_lock() -> None:
    item = _granted()
    assert item == AdvisoryException(
        ADVISORY,
        LOCK,
        "mcp",
        "1.29.0",
        GRANTED,
        EXPIRES,
        "only Semgrep's unused MCP server reaches it",
    )


@pytest.mark.parametrize(
    ("item", "message"),
    [
        ([], "exactly the fields"),
        ({**_exception(), "scope": "dev"}, "exactly the fields"),
        (_exception(version=1), "every field of an exception is a string"),
        (_exception(advisory=ALIAS), "is not a GitHub advisory id"),
        (_exception(package=" "), "names its package, version and reason"),
        (_exception(version=""), "names its package, version and reason"),
        (_exception(reason=""), "names its package, version and reason"),
        (_exception(lock="/etc/requirements.txt"), "repository-relative .txt path"),
        (_exception(lock="../requirements.txt"), "repository-relative .txt path"),
        (_exception(lock="package-lock.json"), "repository-relative .txt path"),
        (_exception(lock="./requirements.txt"), "repository-relative .txt path"),
        (_exception(lock=".github//requirements.txt"), "repository-relative .txt path"),
        (_exception(expires=GRANTED.isoformat()), "1 to 30 days, not 0"),
        (_exception(expires="2027-01-08"), "1 to 30 days, not 31"),
    ],
)
def test_a_malformed_or_unbounded_exception_is_refused(item: object, message: str) -> None:
    with pytest.raises(AuditGateError, match=message):
        parse_exception(item)


def test_an_unreadable_date_is_refused() -> None:
    with pytest.raises(ValueError, match="Invalid isoformat"):
        parse_exception(_exception(granted="December 8"))


@pytest.mark.parametrize("days", [1, MAX_EXCEPTION_DAYS])
def test_an_exception_may_last_one_to_thirty_days(days: int) -> None:
    expires = date.fromordinal(GRANTED.toordinal() + days)
    assert _granted(expires=expires.isoformat()).expires == expires


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ([], "schema: 1"),
        ({"schema": 2, "exceptions": []}, "schema: 1"),
        ({"schema": 1, "exceptions": {}}, "schema: 1"),
        (
            {"schema": 1, "exceptions": [_exception(), _exception(package="MCP")]},
            "names one advisory twice",
        ),
    ],
)
def test_an_unusable_exceptions_file_is_refused(tmp_path: Path, data: object, message: str) -> None:
    path = tmp_path / "exceptions.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(AuditGateError, match=message):
        load_exceptions(path)


def test_the_same_advisory_may_be_granted_for_two_pins(tmp_path: Path) -> None:
    path = _write_exceptions(tmp_path, _exception(), _exception(version="1.29.1"))
    assert [item.version for item in load_exceptions(path)] == ["1.29.0", "1.29.1"]


def test_names_and_lock_paths_compare_in_their_normal_forms() -> None:
    assert canonical_name("Foo_Bar.baz--Qux") == "foo-bar-baz-qux"
    assert lock_key(Path("./.github/requirements/requirements-semgrep.txt")) == LOCK
    assert lock_key(LOCK) == LOCK


def test_the_command_reads_pins_as_json_from_the_chosen_service() -> None:
    lock = Path(LOCK)
    assert audit_command(lock, hashed=True, service="osv") == [
        sys.executable,
        "-m",
        "pip_audit",
        *HASHED_FLAGS,
        "-r",
        LOCK,
        "--progress-spinner=off",
        "--timeout",
        "60",
        "--format",
        "json",
        "--vulnerability-service",
        "osv",
    ]
    plain = audit_command(lock, hashed=False, service="pypi")
    assert HASHED_FLAGS[0] not in plain and HASHED_FLAGS[1] not in plain
    assert plain[-1] == "pypi"


@pytest.mark.parametrize(
    ("text", "hashed"),
    [("mcp==1.29.0 \\\n    --hash=sha256:00\n", True), ("mcp==1.29.0\n", False)],
)
def test_a_lock_with_hashes_is_audited_without_pip(tmp_path: Path, text: str, hashed: bool) -> None:
    lock = _write_lock(tmp_path, text)
    runner = _Runner(_report(_mcp()), 0)
    assert run_audit(lock, "pypi", runner) == _report(_mcp())
    assert runner.commands == [audit_command(lock, hashed=hashed, service="pypi")]


def test_a_report_with_advisories_exits_one(tmp_path: Path) -> None:
    runner = _Runner(_report(_mcp(_vuln())), 1)
    assert run_audit(_write_lock(tmp_path), "osv", runner)["dependencies"][0]["vulns"]


@pytest.mark.parametrize(
    ("stdout", "returncode", "message"),
    [
        ("", 1, "printed no JSON report \\(exit 1\\): ERROR: resolution failed"),
        (["not", "a", "report"], 0, "returned no dependency list"),
        ({"dependencies": {}}, 0, "returned no dependency list"),
        (_report(_mcp(_vuln())), 0, "exit 0 disagrees with its report"),
        (_report(_mcp()), 1, "exit 1 disagrees with its report"),
        (_report(_mcp()), 2, "exit 2 disagrees with its report"),
    ],
)
def test_an_unreadable_or_inconsistent_audit_cannot_be_judged(
    tmp_path: Path, stdout: object, returncode: int, message: str
) -> None:
    runner = _Runner(stdout, returncode, stderr="ERROR: resolution failed\n")
    with pytest.raises(AuditGateError, match=message):
        run_audit(_write_lock(tmp_path), "pypi", runner)


@pytest.mark.parametrize(
    "vuln", [_vuln(), _vuln(ADVISORY, aliases=[ALIAS]), _vuln(ADVISORY, aliases=[])]
)
def test_an_active_exception_covers_its_advisory_by_id_or_alias(vuln: dict[str, Any]) -> None:
    item = _granted()
    failures, used, skipped = judge(_report(_mcp(vuln)), LOCK, [item], TODAY)
    assert (failures, used, skipped) == ([], {item}, [])


def test_an_exception_matches_the_normal_form_of_the_package_name() -> None:
    item = _granted(package="MCP")
    assert judge(_report(_mcp(_vuln())), LOCK, [item], TODAY)[1] == {item}


@pytest.mark.parametrize(
    ("item", "lock", "version"),
    [
        (_exception(), "requirements/requirements-dev.txt", "1.29.0"),
        (_exception(), LOCK, "1.28.0"),
        (_exception(package="wcmatch"), LOCK, "1.29.0"),
        (_exception(advisory="GHSA-5h93-6whr-6q8j"), LOCK, "1.29.0"),
    ],
)
def test_an_advisory_outside_the_exception_fails(
    item: dict[str, Any], lock: str, version: str
) -> None:
    failures, used, _ = judge(
        _report(_mcp(_vuln(), version=version)), lock, [parse_exception(item)], TODAY
    )
    assert used == set()
    assert failures == [
        f"mcp {version}: {ALIAS} ({ADVISORY}) has no active exception for this lock;"
        " fixed in 1.30.0, 2.2.0"
    ]


def test_an_advisory_without_aliases_or_fixes_still_names_itself() -> None:
    report = _report({"name": "wcmatch", "version": "8.5.2", "vulns": [{"id": "PYSEC-1"}]})
    failures, _, _ = judge(report, LOCK, [], TODAY)
    assert failures == [
        "wcmatch 8.5.2: PYSEC-1 (no alias) has no active exception for this lock;"
        " fixed in no release"
    ]


def test_on_its_expiry_date_an_exception_fails_and_covers_nothing() -> None:
    item = _granted()
    failures, used, _ = judge(_report(_mcp(_vuln())), LOCK, [item], EXPIRES)
    assert used == set()
    assert failures[0] == f"{ADVISORY}: the exception expired on {EXPIRES}"
    assert "has no active exception" in failures[1]


def test_an_expired_exception_fails_every_lock_until_it_is_removed() -> None:
    failures, _, _ = judge(_report(), "requirements.txt", [_granted()], EXPIRES)
    assert failures == [f"{ADVISORY}: the exception expired on {EXPIRES}"]


def test_a_skipped_pin_is_reported_and_not_judged() -> None:
    report = _report(
        {"name": "local-tool", "version": "0", "skip_reason": "not on PyPI"},
        {"name": "rich", "version": "14.0.0", "vulns": []},
        {"name": "ruamel-yaml", "version": "0.18.0"},
    )
    assert judge(report, LOCK, [], TODAY) == ([], set(), ["local-tool: not on PyPI"])


def test_only_an_unused_active_exception_of_a_judged_lock_is_a_warning() -> None:
    unused = _granted(advisory="GHSA-5h93-6whr-6q8j")
    used = _granted()
    elsewhere = _granted(lock="requirements.txt")
    expired = _granted(advisory="GHSA-84m7-p3x7-pcfv", granted="2026-12-01", expires="2026-12-09")
    warnings = unused_exception_warnings([unused, used, elsewhere, expired], {used}, {LOCK}, TODAY)
    assert warnings == [
        "pip-audit gate: GHSA-5h93-6whr-6q8j (mcp 1.29.0 in"
        f" {LOCK}) is an exception the audit did not use"
    ]


def test_main_accepts_a_covered_advisory_and_names_its_expiry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_lock(tmp_path)
    exceptions = _write_exceptions(tmp_path, _exception())
    monkeypatch.chdir(tmp_path)
    runner = _Runner(_report(_mcp(_vuln())), 1)
    argv = ["--exceptions", str(exceptions), "--vulnerability-service", "osv", LOCK]
    assert main(argv, runner=runner, today=TODAY) == 0
    assert runner.commands[0][-1] == "osv"
    out, err = capsys.readouterr()
    assert out == (
        f"{LOCK}: {ADVISORY} in mcp 1.29.0 accepted for this lock only;"
        f" the exception expires on {EXPIRES}\n"
    )
    assert err == ""


def test_main_fails_an_uncovered_advisory_and_warns_of_an_unused_exception(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_lock(tmp_path)
    exceptions = _write_exceptions(tmp_path, _exception())
    monkeypatch.chdir(tmp_path)
    report = _report(
        _mcp(_vuln("CVE-2026-59951", aliases=["GHSA-84m7-p3x7-pcfv"])),
        {"name": "private-tool", "version": "1", "skip_reason": "not found"},
    )
    assert (
        main(["--exceptions", str(exceptions), LOCK], runner=_Runner(report, 1), today=TODAY) == 1
    )
    out, err = capsys.readouterr()
    assert out == ""
    assert err.splitlines() == [
        f"{LOCK}: not audited: private-tool: not found",
        f"{LOCK}: mcp 1.29.0: CVE-2026-59951 (GHSA-84m7-p3x7-pcfv) has no active exception"
        " for this lock; fixed in 1.30.0, 2.2.0",
        f"pip-audit gate: {ADVISORY} (mcp 1.29.0 in {LOCK}) is an exception the audit did not use",
    ]


def test_main_reports_a_clean_lock_and_judges_each_lock_on_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_lock(tmp_path)
    (tmp_path / "requirements.txt").write_text("rich==14.0.0\n", encoding="utf-8")
    # No entry, so the run on today's real date cannot meet an expiry.
    exceptions = _write_exceptions(tmp_path)
    monkeypatch.chdir(tmp_path)
    runner = _Runner(_report({"name": "rich", "version": "14.0.0", "vulns": []}), 0)
    assert main(["--exceptions", str(exceptions), "requirements.txt"], runner=runner) == 0
    out, err = capsys.readouterr()
    assert out == "requirements.txt: found 0 vulnerabilities\n"
    assert err == ""


def test_main_fails_a_lock_it_cannot_audit_without_judging_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    exceptions = _write_exceptions(tmp_path, _exception())
    monkeypatch.chdir(tmp_path)
    assert main(["--exceptions", str(exceptions), LOCK], runner=_Runner("", 1), today=TODAY) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err.startswith(f"{LOCK}: [Errno 2]")
    assert "did not use" not in err


@pytest.mark.parametrize("content", [None, "{", json.dumps({"schema": 1, "exceptions": [[]]})])
def test_main_exits_two_on_an_unusable_exceptions_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str | None
) -> None:
    path = tmp_path / "exceptions.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    assert main(["--exceptions", str(path), LOCK], runner=_Runner(_report(), 0)) == 2
    assert capsys.readouterr().err.startswith("pip-audit gate: ")


def test_the_committed_exceptions_are_bounded_in_date_and_pinned_by_their_lock() -> None:
    exceptions = load_exceptions(COMMITTED)
    assert exceptions, "an empty register needs no test of its entries"
    today = datetime.now(UTC).date()
    for item in exceptions:
        assert today < item.expires, f"{item.advisory}: the exception expired; re-review it"
        lock = (ROOT / item.lock).read_text(encoding="utf-8")
        assert f"\n{item.package}=={item.version} \\\n" in lock, (
            f"{item.advisory}: {item.lock} no longer pins {item.package}=={item.version}"
        )
    tracked = subprocess.run(  # fixed test-only Git invocation
        ["git", "ls-files", "--", *sorted({item.lock for item in exceptions})],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.split()
    assert sorted(tracked) == sorted({item.lock for item in exceptions})
