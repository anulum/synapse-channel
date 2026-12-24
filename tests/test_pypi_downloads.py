# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the daily PyPI download snapshot tool

from __future__ import annotations

import json
import ssl
import subprocess
import sys
import urllib.error
from email.message import Message
from pathlib import Path
from typing import Any

import pytest
from tools import pypi_downloads as dl
from tools.https_fetch import read_https

from hang_guard import HANG_GUARD_SECONDS
from http_server_helpers import LocalHttpResponder
from https_site_support import Answer, PublicSites
from self_signed_support import write_self_signed

_PATH = Path(__file__).resolve().parents[1] / "tools" / "pypi_downloads.py"

_SAMPLE = {
    "data": [
        {"category": "without_mirrors", "date": "2026-06-21", "downloads": 100},
        {"category": "with_mirrors", "date": "2026-06-21", "downloads": 300},
        {"category": "without_mirrors", "date": "2026-06-22", "downloads": 120},
        {"category": "with_mirrors", "date": "2026-06-22", "downloads": 340},
    ],
    "package": "synapse-channel",
    "type": "overall_downloads",
}


def test_detect_package_reads_project_name(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "synapse-channel"\nversion = "0.1.0"\n')
    assert dl.detect_package(pyproject) == "synapse-channel"


def test_detect_package_missing_name_raises(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[build-system]\nrequires = ["setuptools"]\n')
    with pytest.raises(ValueError, match="no \\[project\\] name"):
        dl.detect_package(pyproject)
    dl.require_project_csv_target("synapse-channel", Path("downloads/synapse-channel.csv"))
    with pytest.raises(ValueError, match="package must be"):
        dl.require_project_csv_target("other-package", Path("downloads/synapse-channel.csv"))
    for refused in (
        Path("downloads/other.csv"),
        Path("./downloads/../downloads/synapse-channel.csv"),
        Path("/tmp/downloads/synapse-channel.csv"),
    ):
        with pytest.raises(ValueError, match="metrics CSV must be"):
            dl.require_project_csv_target("synapse-channel", refused)


def test_daily_counts_parses_both_categories() -> None:
    counts = dl.daily_counts(_SAMPLE)
    assert counts["2026-06-21"] == {"without_mirrors": 100, "with_mirrors": 300}
    assert counts["2026-06-22"] == {"without_mirrors": 120, "with_mirrors": 340}


def test_daily_counts_skips_malformed_rows() -> None:
    payload: dict[str, Any] = {
        "data": [
            {"category": "weird", "date": "2026-06-21", "downloads": 9},
            {"category": "without_mirrors", "date": "", "downloads": 9},
            {"category": "with_mirrors", "date": "2026-06-21", "downloads": "NaN"},
            {"category": "without_mirrors", "date": "2026-06-21", "downloads": 7},
        ]
    }
    counts = dl.daily_counts(payload)
    assert counts == {"2026-06-21": {"without_mirrors": 7}}


def test_daily_counts_empty_payload() -> None:
    assert dl.daily_counts({}) == {}


def test_read_csv_missing_returns_empty(tmp_path: Path) -> None:
    assert dl.read_csv(tmp_path / "nope.csv") == {}


def test_read_write_csv_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "downloads" / "synapse-channel.csv"
    rows = {
        "2026-06-22": {"without_mirrors": 120, "with_mirrors": 340},
        "2026-06-21": {"without_mirrors": 100, "with_mirrors": 300},
    }
    dl.write_csv(path, rows)
    text = path.read_text()
    assert text.splitlines()[0] == "date,without_mirrors,with_mirrors"
    # rows are written date-sorted regardless of insertion order
    assert text.splitlines()[1].startswith("2026-06-21,")
    assert dl.read_csv(path) == rows


def test_read_csv_skips_blank_date(tmp_path: Path) -> None:
    path = tmp_path / "c.csv"
    path.write_text("date,without_mirrors,with_mirrors\n,5,5\n2026-06-21,1,2\n")
    assert dl.read_csv(path) == {"2026-06-21": {"without_mirrors": 1, "with_mirrors": 2}}


def test_merge_upserts_new_date_and_updates_existing() -> None:
    existing = {"2026-06-21": {"without_mirrors": 100, "with_mirrors": 300}}
    fresh = {
        "2026-06-21": {"without_mirrors": 110},  # a later, corrected figure for the same day
        "2026-06-22": {"without_mirrors": 120, "with_mirrors": 340},
    }
    merged = dl.merge(existing, fresh)
    assert merged["2026-06-21"] == {"without_mirrors": 110, "with_mirrors": 300}
    assert merged["2026-06-22"] == {"without_mirrors": 120, "with_mirrors": 340}
    # the original mapping is not mutated
    assert existing["2026-06-21"] == {"without_mirrors": 100, "with_mirrors": 300}


def test_fetch_overall_decodes_injected_body() -> None:
    body = json.dumps(_SAMPLE).encode()
    result = dl.fetch_overall("synapse-channel", fetch=lambda url: body)
    assert result["package"] == "synapse-channel"


def test_fetch_overall_builds_endpoint_url() -> None:
    seen: dict[str, str] = {}

    def spy(url: str) -> bytes:
        seen["url"] = url
        return b"{}"

    dl.fetch_overall("my-pkg", fetch=spy)
    assert seen["url"] == "https://pypistats.org/api/packages/my-pkg/overall"


def _record(tmp_path: Path, answer: Answer) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Run the real command while pypistats gives ``answer``; return it and its CSV."""
    csv_path = tmp_path / "downloads.csv"
    command = [sys.executable, str(_PATH), "--package", "synapse-channel", "--csv", str(csv_path)]
    address = "https://pypistats.org/api/packages/synapse-channel/overall"
    with PublicSites(tmp_path / "sites", {address: answer}) as sites:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=HANG_GUARD_SECONDS,
            check=False,
            env=sites.environment(),
        )
    assert [url for url, _ in sites.requests] == [address]
    return result, csv_path


def test_the_command_records_the_published_series(tmp_path: Path) -> None:
    result, csv_path = _record(tmp_path, Answer(json.dumps(_SAMPLE).encode()))
    assert result.returncode == 0, result.stderr
    assert dl.read_csv(csv_path) == dl.daily_counts(_SAMPLE)


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        (Answer(status=404), "HTTP Error 404"),
        (Answer(status=302, headers={"Location": "https://evil.example/"}), "another host"),
    ],
    ids=["not found", "redirected elsewhere"],
)
def test_the_command_ends_with_a_reason_when_the_series_is_not_served(
    tmp_path: Path, answer: Answer, reason: str
) -> None:
    result, csv_path = _record(tmp_path, answer)
    assert result.returncode == 1
    assert reason in result.stderr
    assert "Traceback" not in result.stderr
    assert not csv_path.exists()


def test_summary_empty_series() -> None:
    assert dl._summary("pkg", {}) == "pkg: no download data available yet"


def test_summary_reports_latest_day() -> None:
    rows = {
        "2026-06-21": {"without_mirrors": 100, "with_mirrors": 300},
        "2026-06-22": {"without_mirrors": 120, "with_mirrors": 340},
    }
    summary = dl._summary("pkg", rows)
    assert "latest 2026-06-22" in summary
    assert "without_mirrors=120" in summary
    assert "with_mirrors=340" in summary


def test_main_print_package(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "synapse-channel"\n')
    rc = dl.main(["--pyproject", str(pyproject), "--print-package"])
    assert rc == 0
    assert capsys.readouterr().out.strip() == "synapse-channel"


def test_main_writes_csv_and_prints_summary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    csv_path = tmp_path / "downloads" / "synapse-channel.csv"
    body = json.dumps(_SAMPLE).encode()
    rc = dl.main(
        ["--package", "synapse-channel", "--csv", str(csv_path)],
        fetch=lambda url: body,
    )
    assert rc == 0
    assert csv_path.exists()
    assert dl.read_csv(csv_path)["2026-06-22"] == {"without_mirrors": 120, "with_mirrors": 340}
    assert "synapse-channel: 2 days recorded" in capsys.readouterr().out


def test_main_upserts_into_existing_csv(tmp_path: Path) -> None:
    csv_path = tmp_path / "synapse-channel.csv"
    dl.write_csv(csv_path, {"2026-06-20": {"without_mirrors": 50, "with_mirrors": 90}})
    body = json.dumps(_SAMPLE).encode()
    dl.main(["--package", "synapse-channel", "--csv", str(csv_path)], fetch=lambda url: body)
    rows = dl.read_csv(csv_path)
    # the pre-existing day survives and the fetched days are added
    assert set(rows) == {"2026-06-20", "2026-06-21", "2026-06-22"}


def test_main_requires_csv_and_metrics_writer_is_bounded(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\nname = "synapse-channel"\n')
    with pytest.raises(SystemExit):
        dl.main(["--pyproject", str(pyproject)])
    fetched = False

    def unexpected_fetch(url: str) -> bytes:
        nonlocal fetched
        fetched = True
        return b"{}"

    with pytest.raises(SystemExit):
        dl.main(
            [
                "--package",
                "synapse-channel",
                "--csv",
                str(tmp_path / "downloads" / "synapse-channel.csv"),
                "--project-csv-only",
            ],
            fetch=unexpected_fetch,
        )
    assert not fetched
    workflow = (
        Path(__file__).resolve().parents[1] / ".github" / "workflows" / "pypi-downloads.yml"
    ).read_text(encoding="utf-8")
    assert workflow.count("contents: write") == 1
    assert workflow.count("contents: read") == 1
    assert "if: github.ref == 'refs/heads/main'" in workflow
    assert "ref: ${{ github.sha }}" in workflow
    assert "ref: metrics" in workflow
    assert "path: metrics-branch" in workflow
    assert "persist-credentials: false" in workflow
    assert workflow.count("downloads/synapse-channel.csv") >= 3
    assert "--project-csv-only" in workflow
    assert "git diff --cached --name-only" in workflow
    assert "git push origin HEAD:refs/heads/metrics" in workflow
    assert "x-access-token" not in workflow


def test_main_returns_one_on_fetch_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    csv_path = tmp_path / "synapse-channel.csv"
    dl.write_csv(csv_path, {"2026-06-20": {"without_mirrors": 50, "with_mirrors": 90}})

    def boom(url: str) -> bytes:
        raise urllib.error.URLError("rate limited")

    rc = dl.main(["--package", "synapse-channel", "--csv", str(csv_path)], fetch=boom)
    assert rc == 1
    assert "could not fetch download stats" in capsys.readouterr().err
    # the existing series is left untouched on a fetch failure
    assert dl.read_csv(csv_path) == {"2026-06-20": {"without_mirrors": 50, "with_mirrors": 90}}


def _throttle(code: int = 429, retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return urllib.error.HTTPError("https://pypistats.org", code, "throttled", headers, None)


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
def test_fetch_overall_with_retry_recovers_after_a_throttle(tmp_path: Path, status: int) -> None:
    body = json.dumps(_SAMPLE).encode()
    waits: list[float] = []
    certificate, key = write_self_signed(tmp_path)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(certificate, key)
    trust = ssl.create_default_context(cafile=str(certificate))
    with LocalHttpResponder(body=body, status=status, tls=tls) as server:

        def fetch(_url: str) -> bytes:
            return read_https(
                server.url, limit=len(body), timeout=HANG_GUARD_SECONDS, context=trust
            )

        def recover(seconds: float) -> None:
            waits.append(seconds)
            server.status = 200

        overall = dl.fetch_overall_with_retry("synapse-channel", fetch, recover)
    assert overall == _SAMPLE
    assert len(server.requests) == 2
    assert waits == [dl.RETRY_SCHEDULE[0]]


def test_fetch_overall_with_retry_honours_a_sane_retry_after() -> None:
    calls: list[int] = []
    waits: list[float] = []
    body = json.dumps(_SAMPLE).encode()

    def flaky(url: str) -> bytes:
        calls.append(1)
        if len(calls) == 1:
            raise _throttle(retry_after="7")
        return body

    assert dl.fetch_overall_with_retry("synapse-channel", flaky, waits.append) == _SAMPLE
    assert waits == [7.0]
    # A hostile header is clamped instead of hanging the job.
    for retry_after, expected in (
        ("99999", dl.MAX_RETRY_AFTER),
        ("0", 1.0),
        ("soon", 30.0),
        ("NaN", 30.0),
        ("Infinity", 30.0),
    ):
        with _throttle(retry_after=retry_after) as throttled:
            assert dl._retry_delay(throttled, 30.0) == expected


def test_each_refused_attempt_is_closed_before_the_next() -> None:
    """A throttled or refused response never stays open until garbage collection."""
    refused: list[urllib.error.HTTPError] = []

    def throttled_then_missing(url: str) -> bytes:
        error = _throttle(code=503 if len(refused) < 2 else 404)
        refused.append(error)
        raise error

    with pytest.raises(urllib.error.HTTPError):
        dl.fetch_overall_with_retry("synapse-channel", throttled_then_missing, lambda _s: None)
    assert [error.code for error in refused] == [503, 503, 404]
    assert all(error.fp.closed for error in refused)


def test_fetch_overall_with_retry_gives_up_after_the_schedule() -> None:
    waits: list[float] = []

    def always_throttled(url: str) -> bytes:
        raise _throttle(code=503, retry_after="600")

    assert dl.fetch_overall_with_retry("synapse-channel", always_throttled, waits.append) is None
    assert waits == [dl.MAX_RETRY_AFTER] * len(dl.RETRY_SCHEDULE)
    assert sum(waits) + dl.HTTP_TIMEOUT * (len(waits) + 1) == dl.MAX_FETCH_BUDGET_SECONDS
    assert dl.MAX_FETCH_BUDGET_SECONDS == 480.0
    assert dl.MAX_FETCH_BUDGET_SECONDS < 20 * 60


def test_fetch_overall_with_retry_propagates_a_hard_http_error() -> None:
    def gone(url: str) -> bytes:
        raise _throttle(code=404)

    with pytest.raises(urllib.error.HTTPError):
        dl.fetch_overall_with_retry("synapse-channel", gone, lambda _seconds: None)


def test_main_skips_cleanly_when_the_throttle_outlasts_retries(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    csv_path = tmp_path / "synapse-channel.csv"
    dl.write_csv(csv_path, {"2026-06-20": {"without_mirrors": 50, "with_mirrors": 90}})

    def always_throttled(url: str) -> bytes:
        raise _throttle()

    rc = dl.main(
        ["--package", "synapse-channel", "--csv", str(csv_path)],
        fetch=always_throttled,
        sleep=lambda _seconds: None,
    )
    assert rc == 0
    assert "throttle or server failure persisted" in capsys.readouterr().err
    # the series is left untouched; the next successful run backfills the day
    assert dl.read_csv(csv_path) == {"2026-06-20": {"without_mirrors": 50, "with_mirrors": 90}}
