# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — official-source vendor compatibility watch contracts
"""Exercise release parsing, source failure, review age and real CLI reporting."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from email.message import Message
from pathlib import Path
from typing import Any
from urllib.error import HTTPError

import pytest
import tools.vendor_watch as watch
from tools.vendor_watch import (
    DEFAULT_MATRIX,
    SOURCES,
    VendorWatchError,
    build_report,
    fetch_source,
    load_matrix,
    parse_release,
    source_request,
)

from hang_guard import HANG_GUARD_SECONDS
from https_site_support import Answer, PublicSites

TOOL = Path(__file__).resolve().parents[1] / "tools" / "vendor_watch.py"


def _release(tag: str, body: str = "Routine fix") -> bytes:
    """Build one bounded stable GitHub release response."""
    return json.dumps(
        {"tag_name": tag, "prerelease": False, "published_at": "2026-09-19T12:00:00Z", "body": body}
    ).encode()


def _source_payload(name: str, version: str, notes: str = "Routine fix") -> bytes:
    """Supply the official source's document shape for one release."""
    if name == "codex-cli":
        return _release(f"rust-v{version}", notes)
    return _release(version, notes)


def test_official_document_parsers_refuse_missing_and_prerelease() -> None:
    """Recognise current release shapes and fail on ambiguous source evidence."""
    historical_claude = (
        b'<Update label="2.1.278" description="September 19, 2026">\nRoutine fix\n</Update>'
    )
    assert parse_release("claude-markdown", historical_claude)[:2] == (
        "2.1.278",
        "September 19, 2026",
    )
    historical_codex = (
        b"<time>2026-09-19</time><h3>Codex CLI "
        b"<span data-release-title>0.155.1</span></h3><div>Routine fix</div>"
    )
    assert parse_release("codex-html", historical_codex)[:2] == (
        "0.155.1",
        "2026-09-19",
    )
    assert parse_release("github-release", _release("v0.60.0"))[:2] == (
        "0.60.0",
        "2026-09-19",
    )
    with pytest.raises(VendorWatchError):
        parse_release("claude-markdown", b"the changelog moved")
    with pytest.raises(VendorWatchError):
        parse_release("codex-html", b"release title unavailable")
    with pytest.raises(VendorWatchError):
        parse_release("github-release", b'{"tag_name":"v1.0.0","prerelease":true}')
    with pytest.raises(VendorWatchError):
        parse_release("github-release", _release("unexpected/tag"))
    with pytest.raises(VendorWatchError):
        parse_release(
            "github-release",
            b'{"tag_name":"v1.0.0","prerelease":false,"published_at":null,"body":null}',
        )
    with pytest.raises(VendorWatchError):
        parse_release("unknown", b"{}")


def test_codex_release_uses_the_official_stable_repository_and_exact_tag_prefix() -> None:
    """A layout change cannot hide releases or admit another vendor's tag format."""
    assert SOURCES["codex-cli"][:2] == (
        "codex-release",
        "https://api.github.com/repos/openai/codex/releases/latest",
    )
    assert parse_release("codex-release", _release("rust-v0.161.0"))[:2] == (
        "0.161.0",
        "2026-09-19",
    )
    with pytest.raises(VendorWatchError, match="unexpected shape"):
        parse_release("codex-release", _release("v0.161.0"))
    with pytest.raises(VendorWatchError, match="unexpected shape"):
        parse_release("github-release", _release("rust-v0.161.0"))


def test_report_distinguishes_drift_unchanged_source_loss_and_priority() -> None:
    """A missing source never appears as unchanged or as a usable latest version."""
    matrix = load_matrix(DEFAULT_MATRIX)
    matrix["reviewed_at"] = "2026-09-22"
    matrix["next_review_at"] = "2026-09-29"
    assert matrix["surfaces"]["claude-code"]["verified_version"] == "2.1.311"
    assert matrix["surfaces"]["codex-cli"]["verified_version"] == "0.156.0"
    assert matrix["surfaces"]["codex-cli"]["capability_class"] == "manual"
    assert matrix["surfaces"]["opencode"]["verified_version"] == "1.18.32"
    assert matrix["surfaces"]["pi"]["verified_version"] == "0.87.1"
    matrix["surfaces"]["opencode"]["verified_version"] = "1.17.20"
    same_notes = parse_release(
        SOURCES["claude-code"][0], _source_payload("claude-code", "2.1.311")
    )[2]
    matrix["surfaces"]["claude-code"]["reviewed_notes_sha256"] = hashlib.sha256(
        same_notes.encode()
    ).hexdigest()
    url_to_name = {spec[1]: name for name, spec in SOURCES.items()}

    def fetch(url: str) -> bytes:
        name = url_to_name[url]
        if name == "pi":
            raise OSError("offline")
        if name == "claude-code":
            return _source_payload(name, "2.1.311")
        if name == "opencode":
            return _source_payload(name, "1.18.32", "Breaking Changes: hook permission")
        if name == "gemini-cli":
            return _source_payload(name, "0.60.0", "Security fix for extension validation")
        if name == "mcp-spec":
            return _source_payload(name, "2026-07-28")
        return _source_payload(name, "0.155.1")

    report = build_report(
        matrix,
        fetch=fetch,
        probe=lambda command: "2.1.273" if command and command[0] == "claude" else None,
        now=datetime(2026, 9, 22, tzinfo=UTC),
    )
    rows = report["surfaces"]
    assert rows["claude-code"]["status"] == "current"
    assert rows["claude-code"]["priority"] == "none"
    assert rows["claude-code"]["notes_changed"] is False
    assert rows["claude-code"]["installed_version"] == "2.1.273"
    assert rows["claude-code"]["capability_class"] == "native"
    assert rows["claude-code"]["owning_adapter"] == "integrations/claude-code"
    assert rows["opencode"]["status"] == "needs_validation"
    assert rows["opencode"]["notes_changed"] is True
    assert rows["opencode"]["priority"] == "breaking_review"
    assert rows["gemini-cli"]["priority"] == "security_review"
    assert rows["gemini-cli"]["notes_reviewed"] is False
    assert rows["pi"]["status"] == "source_unavailable"
    assert "latest_version" not in rows["pi"]
    assert rows["mcp-spec"]["status"] == "unverified"
    assert report["review_overdue"] is False
    overdue = build_report(
        matrix,
        fetch=fetch,
        probe=lambda command: None,
        now=datetime(2026, 9, 30, tzinfo=UTC),
    )
    assert overdue["review_overdue"] is True
    matrix["surfaces"]["claude-code"]["reviewed_notes_sha256"] = "0" * 64
    changed_notes = build_report(
        matrix,
        fetch=fetch,
        probe=lambda command: None,
        now=datetime(2026, 9, 22, tzinfo=UTC),
    )
    assert changed_notes["surfaces"]["claude-code"]["status"] == "needs_review"
    with pytest.raises(VendorWatchError):
        build_report(matrix, fetch=fetch, now=datetime(2026, 9, 22))


def test_matrix_validation_and_network_allowlist(tmp_path: Path) -> None:
    """Corrupt matrix shape and nonofficial URLs fail before any network request."""
    assert set(load_matrix(DEFAULT_MATRIX)["surfaces"]) == set(SOURCES)
    with pytest.raises(VendorWatchError):
        fetch_source("http://127.0.0.1:8876/secret")
    path = tmp_path / "matrix.json"
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(VendorWatchError):
        load_matrix(path)
    matrix = json.loads(DEFAULT_MATRIX.read_text(encoding="utf-8"))
    matrix["surfaces"].pop("pi")
    path.write_text(json.dumps(matrix), encoding="utf-8")
    with pytest.raises(VendorWatchError):
        load_matrix(path)
    matrix = json.loads(DEFAULT_MATRIX.read_text(encoding="utf-8"))
    matrix["review_owner"] = ""
    path.write_text(json.dumps(matrix), encoding="utf-8")
    with pytest.raises(VendorWatchError):
        load_matrix(path)
    matrix["review_owner"] = "SYNAPSE-CHANNEL/test"
    matrix.pop("reviewed_at")
    path.write_text(json.dumps(matrix), encoding="utf-8")
    with pytest.raises(VendorWatchError):
        load_matrix(path)
    matrix["reviewed_at"] = "2026-09-19"
    matrix["review_interval_days"] = 0
    path.write_text(json.dumps(matrix), encoding="utf-8")
    with pytest.raises(VendorWatchError):
        load_matrix(path)
    matrix["review_interval_days"] = 7
    matrix["surfaces"]["pi"] = []
    path.write_text(json.dumps(matrix), encoding="utf-8")
    with pytest.raises(VendorWatchError):
        load_matrix(path)
    matrix["surfaces"]["pi"] = {"verified_version": 12}
    path.write_text(json.dumps(matrix), encoding="utf-8")
    with pytest.raises(VendorWatchError):
        load_matrix(path)
    matrix["surfaces"]["pi"] = {"verified_version": None, "reviewed_notes_sha256": "bad"}
    path.write_text(json.dumps(matrix), encoding="utf-8")
    with pytest.raises(VendorWatchError):
        load_matrix(path)
    matrix["surfaces"]["pi"] = {
        "verified_version": None,
        "capability_class": "unknown",
        "owning_adapter": "integrations/pi",
        "migration_decision": "Review later",
    }
    path.write_text(json.dumps(matrix), encoding="utf-8")
    with pytest.raises(VendorWatchError):
        load_matrix(path)
    matrix["surfaces"]["pi"]["capability_class"] = "unsupported"
    matrix["surfaces"]["pi"]["owning_adapter"] = ""
    path.write_text(json.dumps(matrix), encoding="utf-8")
    with pytest.raises(VendorWatchError):
        load_matrix(path)
    matrix["surfaces"]["pi"]["owning_adapter"] = "integrations/pi"
    matrix["surfaces"]["pi"]["migration_decision"] = ""
    path.write_text(json.dumps(matrix), encoding="utf-8")
    with pytest.raises(VendorWatchError):
        load_matrix(path)


def _watch(
    tmp_path: Path, answers: Mapping[str, Answer], **environment: str
) -> tuple[subprocess.CompletedProcess[str], dict[str, Any], list[tuple[str, dict[str, str]]]]:
    """Run the real command against ``answers`` and return it, its rows and the requests it sent.

    Its search path is empty, so no vendor program of this host answers a version question.
    """
    report = tmp_path / "report.json"
    with PublicSites(tmp_path / "sites", answers) as sites:
        result = subprocess.run(
            [sys.executable, str(TOOL), "--report", str(report)],
            capture_output=True,
            text=True,
            timeout=HANG_GUARD_SECONDS,
            check=False,
            env=sites.environment(PATH="", **environment),
        )
    assert result.returncode == 0, result.stderr
    rows = json.loads(report.read_text(encoding="utf-8"))["surfaces"]
    return result, rows, sites.requests


def _answers() -> dict[str, Answer]:
    """Return a stable release at every official source."""
    return {
        source[1]: Answer(_source_payload(name, "2026-07-28" if name == "mcp-spec" else "9.8.7"))
        for name, source in SOURCES.items()
    }


def test_the_command_reads_every_official_source_with_the_workflow_token(tmp_path: Path) -> None:
    result, rows, requests = _watch(tmp_path, _answers(), GITHUB_TOKEN="workflow-token")
    assert {name: row["latest_version"] for name, row in rows.items()} == {
        name: "2026-07-28" if name == "mcp-spec" else "9.8.7" for name in SOURCES
    }
    assert {row["installed_version"] for row in rows.values()} == {None}
    assert sorted(address for address, _ in requests) == sorted(row[1] for row in SOURCES.values())
    assert {headers["Authorization"] for _, headers in requests} == {"Bearer workflow-token"}
    assert "workflow-token" not in result.stdout + result.stderr


def test_a_redirect_is_followed_on_its_host_alone_and_without_the_token(tmp_path: Path) -> None:
    """The move of a repository is followed, a redirect to another host is not even asked."""
    moved, taken = SOURCES["pi"][1], SOURCES["opencode"][1]
    here, elsewhere = "https://api.github.com/repositories/7", "https://elsewhere.example.org/notes"
    answers = _answers() | {
        moved: Answer(status=302, headers={"Location": here}),
        here: Answer(_source_payload("pi", "1.2.3")),
        taken: Answer(status=302, headers={"Location": elsewhere}),
        elsewhere: Answer(_source_payload("opencode", "6.6.6")),
    }
    _, rows, requests = _watch(tmp_path, answers, GITHUB_TOKEN="workflow-token")
    assert rows["pi"]["latest_version"] == "1.2.3"
    assert rows["opencode"]["status"] == "source_unavailable"
    assert rows["opencode"]["error"] == "FetchRefusedError"
    seen = dict(requests)
    assert "Authorization" not in seen[here]
    assert elsewhere not in seen


def test_an_oversized_and_a_refused_source_are_recorded(tmp_path: Path) -> None:
    answers = _answers() | {
        SOURCES["pi"][1]: Answer(b"x" * (watch.MAX_SOURCE_BYTES + 1)),
        SOURCES["opencode"][1]: Answer(b"rate limit exceeded", status=403),
    }
    _, rows, _ = _watch(tmp_path, answers)
    assert rows["pi"]["error"] == "FetchRefusedError"
    assert rows["opencode"]["error"] == "HTTPError 403"
    assert rows["claude-code"]["latest_version"] == "9.8.7"


def test_only_a_declared_source_is_read() -> None:
    with pytest.raises(VendorWatchError, match="official allowlist"):
        fetch_source("https://api.github.com/repos/example/tool/releases/latest")


def test_the_workflow_token_goes_to_the_github_api_only() -> None:
    """A set token is sent to the GitHub API over HTTPS on its own port, and nowhere else."""
    github_url = "https://api.github.com/repos/example/tool/releases/latest"
    requests = [
        source_request(github_url, ""),
        source_request(github_url, "workflow-token"),
        source_request("https://releases.example.org/notes", "workflow-token"),
        source_request("http://api.github.com/repos/example/tool", "workflow-token"),
        source_request("https://api.github.com:8443/repos/example/tool", "workflow-token"),
        source_request("https://api.github.com@releases.example.org/notes", "workflow-token"),
    ]

    assert [request.get_header("Authorization") for request in requests] == [
        None,
        "Bearer workflow-token",
        None,
        None,
        None,
        None,
    ]


def test_a_refused_source_records_its_http_status() -> None:
    """A source answering with an HTTP error is reported with the status, not only its class."""

    refusals: list[HTTPError] = []

    def refuse(url: str) -> bytes:
        refusal = HTTPError(url, 403, "rate limit exceeded", Message(), None)
        refusals.append(refusal)
        raise refusal

    report = build_report(
        load_matrix(DEFAULT_MATRIX),
        fetch=refuse,
        probe=lambda command: None,
        now=datetime(2026, 11, 17, tzinfo=UTC),
    )

    assert {row["error"] for row in report["surfaces"].values()} == {"HTTPError 403"}
    assert {row["status"] for row in report["surfaces"].values()} == {"source_unavailable"}
    assert refusals
    assert all(refusal.fp.closed for refusal in refusals)


def test_installed_probe_and_strict_report_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only version-only process probes run; strict review failures reach the CLI exit code."""
    assert watch.installed_version((sys.executable, "--version")) is not None
    assert watch.installed_version(("missing-vendor-executable-12345", "--version")) is None
    assert watch.installed_version(None) is None
    matrix = load_matrix(DEFAULT_MATRIX)
    matrix["reviewed_at"] = "2026-09-22"
    matrix["next_review_at"] = "2026-09-29"
    report = build_report(
        matrix,
        fetch=lambda url: _source_payload(
            next(name for name, source in SOURCES.items() if source[1] == url), "0.0.1"
        ),
        probe=lambda command: None,
        now=datetime(2026, 10, 10, tzinfo=UTC),
    )
    target = tmp_path / "report.json"
    monkeypatch.setattr(watch, "build_report", lambda matrix: report)
    monkeypatch.setattr(sys, "argv", ["vendor-watch", "--report", str(target), "--strict"])
    assert watch.main() == 1
    assert json.loads(target.read_text(encoding="utf-8"))["review_overdue"] is True
    report["review_overdue"] = False
    row = report["surfaces"]["codex-cli"]
    row.update(priority="security_review", notes_reviewed=False)
    assert watch.main() == 1
    row["notes_reviewed"] = True
    assert watch.main() == 0
    # Review acknowledges the notes, never admits an untested host version.
    assert json.loads(target.read_text())["surfaces"]["codex-cli"]["status"] == "needs_validation"
    row.update(status="source_unavailable", priority="source_failure")
    assert watch.main() == 1
    row.update(status="needs_validation", priority="breaking_review", notes_reviewed=True)
    assert watch.main() == 0
    row["notes_reviewed"] = False
    assert watch.main() == 1
    monkeypatch.setattr(sys, "argv", ["vendor-watch", "--report", str(target)])
    assert watch.main() == 0

    def bad_matrix(_path: Path) -> dict[str, object]:
        """Simulate a local matrix read failure without reaching network."""
        raise VendorWatchError("private")

    monkeypatch.setattr(watch, "load_matrix", bad_matrix)
    assert watch.main() == 2


def test_public_tool_reports_bad_matrix_without_secret_echo(tmp_path: Path) -> None:
    """The actual CLI exits with a bounded diagnostic for invalid local input."""
    source = tmp_path / "matrix.json"
    source.write_text("{invalid credential=private}", encoding="utf-8")
    result = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve().parents[1] / "tools" / "vendor_watch.py"),
            "--matrix",
            str(source),
            "--report",
            str(tmp_path / "report.json"),
        ],
        capture_output=True,
        text=True,
        timeout=HANG_GUARD_SECONDS,
        check=False,
    )
    assert result.returncode == 2
    assert "private" not in result.stderr
    assert not (tmp_path / "report.json").exists()
    guide = (Path(__file__).resolve().parents[1] / "docs" / "vendor-watch.md").read_text(
        encoding="utf-8"
    )
    assert "tested behaviour" in guide
    assert "behavior" not in guide
