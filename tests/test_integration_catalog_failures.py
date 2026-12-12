# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — host integration catalog failure journeys
"""Distinguish unavailable hosts, incomplete installations and adapter failures."""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from synapse_channel import cli


def test_opencode_inspection_distinguishes_invalid_and_partial_profiles(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Read both profiles through the child process without repairing either."""
    profile = tmp_path / "profile"
    config = profile / "opencode" / "opencode.json"
    config.parent.mkdir(parents=True, mode=0o700)
    config.write_text('{"mcp":false}', encoding="utf-8")
    config.chmod(0o600)
    inspect = [
        "integrations",
        "inspect",
        "opencode",
        "--profile-root",
        str(profile),
        "--host-bin",
        str(tmp_path / "unavailable"),
    ]
    assert cli.main(inspect) == 2
    error = json.loads(capsys.readouterr().out)
    assert error["state"] == "error"
    assert "cannot inspect OpenCode adapter" in error["details"]
    assert config.read_bytes() == b'{"mcp":false}'

    entry = {"environment": {"SYNAPSE_ADAPTER_OWNER": "synapse-channel"}}
    partial = json.dumps({"mcp": {"synapse": entry}})
    config.write_text(partial, encoding="utf-8")
    assert cli.main(inspect) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["state"] == "partial"
    assert "config: installed" in result["details"]
    assert "plugin: absent" in result["details"]
    assert config.read_text(encoding="utf-8") == partial
    assert not (config.parent / "plugins").exists()


@pytest.mark.parametrize("action,host", [("inspect", "claude-code"), ("install", "opencode")])
def test_native_session_requires_a_claude_install(
    action: str, host: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reject an inapplicable option before the host can change the profile."""
    profile = tmp_path / "isolated"
    assert (
        cli.main(["integrations", action, host, "--native-session", "--profile-root", str(profile)])
        == 2
    )
    assert "only to Claude Code installation" in capsys.readouterr().err
    assert not profile.exists()


def test_broken_executable_cannot_admit_an_install(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A selected executable with a bad image cannot satisfy the version check."""
    binary = tmp_path / ("invalid.exe" if os.name == "nt" else "invalid")
    binary.write_bytes(b"invalid executable image")
    binary.chmod(0o700)
    profile = tmp_path / "isolated"
    assert (
        cli.main(
            [
                "integrations",
                "install",
                "codex-cli",
                "--host-bin",
                str(binary),
                "--profile-root",
                str(profile),
            ]
        )
        == 2
    )
    result = json.loads(capsys.readouterr().out)
    assert result["state"] == "unverified_version"
    assert result["observed_version"] is None
    assert not profile.exists()


def test_missing_adapter_runtime_cannot_report_partial_installation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unavailable interpreter is a launch failure, even for status queries."""
    profile = tmp_path / "isolated"
    monkeypatch.setattr(sys, "executable", str(tmp_path / "unavailable-python"))
    assert (
        cli.main(
            [
                "integrations",
                "inspect",
                "opencode",
                "--host-bin",
                str(tmp_path / "absent"),
                "--profile-root",
                str(profile),
            ]
        )
        == 2
    )
    result = json.loads(capsys.readouterr().out)
    assert result["state"] == "error"
    assert result["details"] == "native adapter command failed"
    assert not profile.exists()


@pytest.mark.parametrize(
    ("host", "verdict"),
    [
        ("claude-code", '"state": "absent"'),
        ("opencode", "config: absent"),
    ],
)
def test_inspection_refuses_a_malformed_adapter_document(
    host: str,
    verdict: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A startup banner before a real verdict must invalidate the document."""
    profile = tmp_path / "isolated"
    (tmp_path / "sitecustomize.py").write_text("print('startup banner')\n", encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path), prepend=os.pathsep)
    assert (
        cli.main(
            [
                "integrations",
                "inspect",
                host,
                "--host-bin",
                str(tmp_path / "absent"),
                "--profile-root",
                str(profile),
            ]
        )
        == 2
    )
    report = json.loads(capsys.readouterr().out)
    assert report["state"] == "error"
    assert report["details"].startswith("startup banner")
    assert verdict in report["details"]
    assert not profile.exists()


def test_unsuccessful_version_probe_cannot_admit_an_install(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A process rejecting the version request gives no evidence of compatibility."""
    binary = shutil.which("where.exe" if os.name == "nt" else "false")
    assert binary is not None
    profile = tmp_path / "profile"
    assert (
        cli.main(
            [
                "integrations",
                "install",
                "opencode",
                "--host-bin",
                binary,
                "--profile-root",
                str(profile),
            ]
        )
        == 2
    )
    result = json.loads(capsys.readouterr().out)
    assert result["state"] == "unverified_version"
    assert result["observed_version"] is None
    assert not profile.exists()
