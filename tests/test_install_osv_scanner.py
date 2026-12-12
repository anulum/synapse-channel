# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the OSV-Scanner installer accepts only the pinned release
"""Check the pinned OSV-Scanner installer and the lock-file scan script without the binary.

The real executable runs only in the CI lint job. Here the release payloads are
stand-ins whose digests are substituted for the pins, so every refusal path and
the atomic install are exercised offline; the scan script runs against a stub
scanner that records its arguments.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import runpy
import stat
import subprocess
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from email.message import Message
from http.client import HTTPMessage
from pathlib import Path
from typing import Any

import pytest
from tools import install_osv_scanner as installer

ROOT = Path(__file__).resolve().parent.parent
BINARY = b"\x7fELF stand-in executable"


def _checksums(binary: bytes = BINARY) -> bytes:
    digest = hashlib.sha256(binary).hexdigest()
    return (
        f"{'0' * 64}  osv-scanner_darwin_arm64\n{digest}  {installer.OSV_SCANNER_BINARY_NAME}\n"
    ).encode()


@pytest.fixture
def pinned_to_stand_ins(monkeypatch: pytest.MonkeyPatch) -> bytes:
    """Pin the installer to the stand-in payloads and serve them from memory."""
    checksums = _checksums()
    monkeypatch.setattr(
        installer, "OSV_SCANNER_CHECKSUM_DIGEST", hashlib.sha256(checksums).hexdigest()
    )
    monkeypatch.setattr(installer, "OSV_SCANNER_BINARY_DIGEST", hashlib.sha256(BINARY).hexdigest())
    served = {
        f"{installer.RELEASE_URL}/{installer.OSV_SCANNER_CHECKSUM_NAME}": checksums,
        f"{installer.RELEASE_URL}/{installer.OSV_SCANNER_BINARY_NAME}": BINARY,
    }
    monkeypatch.setattr(installer, "download", lambda url, maximum: served[url])
    return checksums


def test_the_pins_name_the_release_and_hold_full_digests() -> None:
    assert installer.OSV_SCANNER_VERSION == "2.7.1"
    assert installer.RELEASE_URL.endswith("/google/osv-scanner/releases/download/v2.7.1")
    for digest in (installer.OSV_SCANNER_CHECKSUM_DIGEST, installer.OSV_SCANNER_BINARY_DIGEST):
        assert len(digest) == 64 and set(digest) <= set("0123456789abcdef")


def test_the_pinned_release_installs_owner_only_and_atomically(
    pinned_to_stand_ins: bytes, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    destination = tmp_path / "bin" / "osv-scanner"
    assert installer.main(["--destination", str(destination)]) == 0
    assert destination.read_bytes() == BINARY
    assert stat.S_IMODE(destination.stat().st_mode) == 0o700
    assert [path.name for path in destination.parent.iterdir()] == ["osv-scanner"]
    assert "installed OSV-Scanner 2.7.1" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("checksums", "binary", "message"),
    [
        (b"other checksums", BINARY, "checksum document digest"),
        (None, b"other binary", "binary digest"),
    ],
    ids=["checksum-document", "binary"],
)
def test_a_payload_that_is_not_the_pinned_one_is_refused(
    pinned_to_stand_ins: bytes, checksums: bytes | None, binary: bytes, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        installer.verify_release_payloads(checksums or pinned_to_stand_ins, binary)


@pytest.mark.parametrize(
    "document",
    [
        b"",
        f"{hashlib.sha256(b'other').hexdigest()}  osv-scanner_linux_amd64\n".encode(),
        _checksums() + _checksums(),
        b"\xff\xfe not text",
    ],
    ids=["unnamed", "other-digest", "named-twice", "not-utf8"],
)
def test_a_checksum_document_that_does_not_bind_the_binary_is_refused(
    monkeypatch: pytest.MonkeyPatch, document: bytes
) -> None:
    monkeypatch.setattr(
        installer, "OSV_SCANNER_CHECKSUM_DIGEST", hashlib.sha256(document).hexdigest()
    )
    monkeypatch.setattr(installer, "OSV_SCANNER_BINARY_DIGEST", hashlib.sha256(BINARY).hexdigest())
    with pytest.raises(ValueError, match="does not bind the pinned binary|is not UTF-8"):
        installer.verify_release_payloads(document, BINARY)


def test_a_refused_payload_leaves_no_file_behind(
    pinned_to_stand_ins: bytes, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(installer, "OSV_SCANNER_BINARY_DIGEST", "0" * 64)
    with pytest.raises(ValueError):
        installer.install_osv_scanner(tmp_path / "osv-scanner")
    assert list(tmp_path.iterdir()) == []


def test_a_failed_move_into_place_removes_the_verified_copy(
    pinned_to_stand_ins: bytes, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def refused(source: object, target: object) -> None:
        raise OSError("read-only destination")

    monkeypatch.setattr(os, "replace", refused)
    with pytest.raises(OSError, match="read-only destination"):
        installer.install_osv_scanner(tmp_path / "osv-scanner")
    assert list(tmp_path.iterdir()) == []


def test_the_module_runs_as_a_script(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["install_osv_scanner.py", "--help"])
    with pytest.raises(SystemExit) as exit_info:
        runpy.run_path(str(ROOT / "tools" / "install_osv_scanner.py"), run_name="__main__")
    assert exit_info.value.code == 0
    assert "--destination" in capsys.readouterr().out


class _Response(io.BytesIO):
    """A urlopen response stand-in with a final URL and headers."""

    def __init__(self, body: bytes, url: str, length: str | None) -> None:
        super().__init__(body)
        self._url = url
        self.headers = Message()
        if length is not None:
            self.headers["Content-Length"] = length

    def geturl(self) -> str:
        return self._url


class _Opener:
    """An opener stand-in that answers ``open`` with ``respond``."""

    def __init__(self, respond: Callable[[Any, float], _Response]) -> None:
        self._respond = respond

    def open(self, request: Any, timeout: float) -> _Response:
        return self._respond(request, timeout)


def _serve(
    monkeypatch: pytest.MonkeyPatch, respond: Callable[[Any, float], _Response]
) -> list[object]:
    """Make ``build_opener`` return a stand-in; return the handlers it was given."""
    handlers: list[object] = []

    def build(*given: object) -> _Opener:
        handlers.extend(given)
        return _Opener(respond)

    monkeypatch.setattr(urllib.request, "build_opener", build)
    return handlers


@pytest.mark.parametrize(
    ("final_url", "length", "body", "message"),
    [
        ("https://example.test/asset", None, b"x", "outside GitHub's release hosts"),
        ("http://github.com/asset", None, b"x", "outside GitHub's release hosts"),
        ("https://github.com/asset", "11", b"x", "exceeds its byte bound"),
        ("https://github.com/asset", None, b"x" * 11, "exceeds its byte bound"),
    ],
    ids=["foreign-host", "plain-http", "declared-too-large", "body-too-large"],
)
def test_a_download_off_github_or_over_its_bound_is_refused(
    monkeypatch: pytest.MonkeyPatch, final_url: str, length: str | None, body: bytes, message: str
) -> None:
    def opened(request: Any, timeout: float) -> _Response:
        assert timeout == 30
        return _Response(body, final_url, length)

    _serve(monkeypatch, opened)
    with pytest.raises(RuntimeError, match=message):
        installer.download("https://github.com/asset", 10)


def test_a_download_within_bounds_returns_its_bytes(monkeypatch: pytest.MonkeyPatch) -> None:
    final = "https://release-assets.githubusercontent.com/asset"
    handlers = _serve(monkeypatch, lambda request, timeout: _Response(b"ok", final, "2"))
    assert installer.download("https://github.com/asset", 10) == b"ok"
    assert [type(handler) for handler in handlers] == [installer.ReleaseHostRedirects]


def test_a_failed_request_is_a_runtime_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(request: Any, timeout: float) -> _Response:
        raise urllib.error.URLError("offline")

    _serve(monkeypatch, refused)
    with pytest.raises(RuntimeError, match="cannot retrieve"):
        installer.download("https://github.com/asset", 10)


def test_a_refused_response_is_closed_before_the_download_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An error status or a refused hop is closed at once, never left to the collector."""
    body = io.BytesIO(b"redirect body")
    refusal = urllib.error.HTTPError(
        "https://example.test/asset",
        302,
        "redirect outside GitHub's release hosts",
        HTTPMessage(),
        body,
    )

    def refuse(request: Any, timeout: float) -> _Response:
        raise refusal

    _serve(monkeypatch, refuse)
    with pytest.raises(RuntimeError, match="cannot retrieve") as failed:
        installer.download("https://github.com/asset", 10)
    assert failed.value.__cause__ is refusal
    assert body.closed


@pytest.mark.parametrize("url", ["http://github.com/asset", "https://example.test/asset"])
def test_a_url_off_the_release_hosts_is_refused_before_any_connection(
    monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    handlers = _serve(monkeypatch, lambda request, timeout: pytest.fail("connected"))
    with pytest.raises(RuntimeError, match="URL is outside GitHub's release hosts"):
        installer.download(url, 10)
    assert handlers == []


@pytest.mark.parametrize(
    "hop",
    ["https://example.test/asset", "http://release-assets.githubusercontent.com/asset"],
    ids=["foreign-host", "plain-http"],
)
def test_a_redirect_hop_off_the_release_hosts_is_refused_before_it_is_followed(hop: str) -> None:
    request = urllib.request.Request("https://github.com/asset")
    with pytest.raises(urllib.error.HTTPError, match="outside GitHub's release hosts") as refused:
        installer.ReleaseHostRedirects().redirect_request(
            request, io.BytesIO(), 302, "Found", HTTPMessage(), hop
        )
    assert refused.value.url == hop
    refused.value.close()


def test_a_redirect_hop_to_a_release_host_is_followed() -> None:
    hop = "https://release-assets.githubusercontent.com/asset"
    followed = installer.ReleaseHostRedirects().redirect_request(
        urllib.request.Request("https://github.com/asset"),
        io.BytesIO(),
        302,
        "Found",
        HTTPMessage(),
        hop,
    )
    assert followed is not None
    assert followed.full_url == hop


def test_the_scan_script_passes_every_committed_lock_file_but_semgrep_s(tmp_path: Path) -> None:
    record = tmp_path / "arguments"
    stub = tmp_path / "osv-scanner"
    stub.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" > "{record}"\nexit 3\n', encoding="utf-8")
    stub.chmod(0o700)
    done = subprocess.run(  # test-only stub scanner, fixed argument vector
        [str(ROOT / "tools" / "run_osv_scanner.sh"), str(stub)], check=False, timeout=30
    )
    assert done.returncode == 3
    tracked = subprocess.run(  # fixed test-only Git invocation
        [
            "git",
            "ls-files",
            "--",
            ".github/requirements/*.txt",
            "*package-lock.json",
            "pylock.toml",
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    ).stdout.split()
    semgrep = ".github/requirements/requirements-semgrep.txt"
    assert semgrep in tracked
    assert "pylock.toml" in tracked
    expected = ["scan", "source"] + [
        f"--lockfile=requirements.txt:{path}" if path.endswith(".txt") else f"--lockfile={path}"
        for path in tracked
        if path != semgrep
    ]
    # tools/pip_audit_gate.py audits Semgrep's own lock against OSV in the same step.
    assert record.read_text(encoding="utf-8").split() == expected
    assert any(path.endswith("requirements-dev.txt") for path in tracked)
    assert any(path.endswith("package-lock.json") for path in tracked)


def test_the_ci_lint_job_installs_the_pinned_release_and_scans() -> None:
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    job = re.search(r"\n  lint:\n(.*?)(?=\n  [a-z0-9_-]+:\n)", workflow, re.DOTALL)
    assert job is not None
    install = 'python tools/install_osv_scanner.py --destination "$RUNNER_TEMP/osv/osv-scanner"'
    scan = 'tools/run_osv_scanner.sh "$RUNNER_TEMP/osv/osv-scanner"'
    semgrep_lock = (
        "python tools/pip_audit_gate.py --exceptions .github/pip-audit-exceptions.json \\\n"
        "            --vulnerability-service osv .github/requirements/requirements-semgrep.txt\n"
    )
    assert job.group(1).index(install) < job.group(1).index(scan) < job.group(1).index(semgrep_lock)
