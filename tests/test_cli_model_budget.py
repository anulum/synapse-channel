# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — model allowance CLI and native protocol boundaries
"""Exercise the allowance command with captured data and real child pipes."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from synapse_channel.cli import main
from synapse_channel.participants.allowance_read import ALLOWANCE_INPUT_LIMIT

_OBSERVED = "2026-01-02T03:04:05Z"
_RESET = 1_767_328_645
_CAPTURE_ARGS = ["--observed-at", _OBSERVED, "--cli-version", "1.2.3"]
_BASE_ARGS = ["--account", "primary", "--seat", "REPO/worker", "--host", "workstation"]


@pytest.fixture(autouse=True)
def _no_fingerprint_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Run every reader without an owner fingerprint key, as on a fresh machine."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "no-config"))


def _captured(
    reader: str, data: bytes, path: Path, capsys: pytest.CaptureFixture[str]
) -> dict[str, Any]:
    """Pass an existing capture through the registered reader."""
    path.write_bytes(data)
    assert (
        main(["models", "budget", reader, *_BASE_ARGS, *_CAPTURE_ARGS, "--input", str(path)]) == 0
    )
    output = capsys.readouterr()
    assert output.err == ""
    snapshot: dict[str, Any] = json.loads(output.out)
    return snapshot


def test_statusline_retains_capture_provenance_and_only_documented_fields(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Read both windows and retain the original observation time."""
    data = {
        "rate_limits": {
            "five_hour": {"used_percentage": 25.5, "resets_at": _RESET},
            "seven_day": {"used_percentage": 0},
            "unrelated": {"used_percentage": 88},
        },
        "identity": {"email": "private@example.invalid"},
    }
    snap = _captured("claude-statusline", json.dumps(data).encode(), tmp_path / "capture", capsys)
    assert snap == {
        "schema": "synapse.allowance-snapshot.v2",
        "vendor": "anthropic",
        "account": "primary",
        "seat": "REPO/worker",
        "host": "workstation",
        "source_command": "claude status line",
        "cli_version": "1.2.3",
        "observed_at": _OBSERVED,
        "status": "known",
        "reason": None,
        "windows": [
            {
                "bucket": "five_hour",
                "used_percent": 25.5,
                "window_minutes": 300,
                "resets_at": "2026-01-02T04:37:25Z",
                "window_started": None,
                "plan": None,
                "reserved_percent": None,
            },
            {
                "bucket": "seven_day",
                "used_percent": 0,
                "window_minutes": 10080,
                "resets_at": None,
                "window_started": None,
                "plan": None,
                "reserved_percent": None,
            },
        ],
        "account_fingerprint": None,
        "fingerprint_reason": "no_fingerprint_key",
    }


def test_stream_preserves_latest_event_without_a_guessed_window(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Preserve the provider fraction and drop account and billing information."""
    output = b"""{"type":"rate_limit_event","rate_limit_info":{"utilization":0.9}}
{"type":"assistant","message":{"private":true}}
{"type":"rate_limit_event","rate_limit_info":{"utilization":0.125,"resetsAt":1767328645,"overageStatus":"private"}}
{"type":"result","total_cost_usd":1}
"""
    snap = _captured("claude-stream", output, tmp_path / "claude.jsonl", capsys)
    assert snap["windows"] == [
        {
            "bucket": "reported",
            "used_percent": 12.5,
            "window_minutes": None,
            "resets_at": "2026-01-02T04:37:25Z",
            "window_started": None,
            "plan": None,
            "reserved_percent": None,
        }
    ]


@pytest.mark.parametrize(
    ("reader", "payload"),
    [
        ("claude-stream", b'{"type":"rate_limit_event","rate_limit_info":{"utilization":1e999}}'),
        ("claude-statusline", b'{"rate_limits":{"five_hour":{"used_percentage":true}}}'),
        ("grok", b'{"usage":{"session_id":"fake","input_tokens":123,"cost":1}}'),
        ("agy", b'{"command":{"data":{"groups":[{"buckets":42}]}}}'),
        ("codex", b'{"rateLimits":{"primary":{"usedPercent":-5}}}'),
        ("codex", b"[" * 50_000),
        ("codex", b"\xff"),
    ],
)
def test_missing_or_invalid_quota_is_unknown(
    reader: str, payload: bytes, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Keep unavailable data distinct from a zero allowance reading."""
    snap = _captured(reader, payload, tmp_path / "payload", capsys)
    assert (snap["status"], snap["reason"], snap["windows"]) == ("unknown", "no_quota_data", [])


def test_agy_preserves_sentinel_and_discards_conflicting_buckets(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Show a dormant window without treating an absent reset as dormant."""

    def bucket(name: str, window: str, fraction: float, reset: str | None) -> dict[str, object]:
        return {"id": name, "window": window, "remaining_fraction": fraction, "reset_time": reset}

    activity = [
        bucket("3p-weekly", "weekly", 1, "1970-01-01T00:00:00Z"),
        bucket("gemini-five-hour", "5h", 0.98, None),
        bucket("bad-window", "day", 0.75, None),
        bucket("invalid@example.invalid", "weekly", 0.8, None),
        bucket("conflict", "weekly", 0.75, None),
    ]
    next_group = [
        activity[0],
        bucket("conflict", "weekly", 0.25, None),
        bucket("gemini-week", "weekly", 0.27, "2026-01-06T08:16:51Z"),
    ]
    data = {"command": {"data": {"groups": [{"buckets": rows} for rows in (activity, next_group)]}}}
    snap = _captured("agy", json.dumps(data).encode(), tmp_path / "agy.json", capsys)
    assert [(w["bucket"], w["used_percent"], w["window_minutes"]) for w in snap["windows"]] == [
        ("3p-weekly", 0, 10080),
        ("gemini-five-hour", 2, 300),
        ("gemini-week", 73, 10080),
    ]
    assert [(w["window_started"], w["resets_at"]) for w in snap["windows"]] == [
        (False, None),
        (None, None),
        (True, "2026-01-06T08:16:51Z"),
    ]


def test_codex_precedence_and_legacy_capture(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Take exact multi-bucket windows with a legacy fallback when absent."""
    legacy = {"primary": {"usedPercent": 17}, "limitId": "codex"}
    multi = {
        "codex": {
            "primary": None,
            "secondary": {"usedPercent": 6, "windowDurationMins": 10080},
            "planType": "pro",
        },
        "other@example.invalid": legacy,
        "spark": {
            "primary": {"usedPercent": 0, "windowDurationMins": -3, "resetsAt": 1e300},
            "planType": "private@example.invalid",
        },
    }
    file = tmp_path / "response.json"
    data = {"result": {"rateLimits": legacy, "rateLimitsByLimitId": multi}}
    snap = _captured("codex", json.dumps(data).encode(), file, capsys)
    assert [(w["bucket"], w["used_percent"]) for w in snap["windows"]] == [
        ("codex:secondary", 6),
        ("spark:primary", 0),
    ]
    assert snap["windows"][0]["plan"] == "pro"
    assert snap["windows"][1]["plan"] is None
    assert snap["windows"][1]["window_minutes"] is None
    assert snap["windows"][1]["resets_at"] is None
    assert (
        _captured("codex", json.dumps({"rateLimits": legacy}).encode(), file, capsys)["windows"][0][
            "bucket"
        ]
        == "codex:primary"
    )


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--timeout", "NaN"], "timeout"),
        (["--account", "private@example.invalid"], "account"),
        (["--seat", ""], "seat and host"),
        (["--observed-at", _OBSERVED], "only for captures"),
        (["--input", "missing"], "valid past or present UTC instant"),
        (["--input", "missing", "--observed-at", "yesterday"], "valid past or present UTC instant"),
        (["--input", "missing", *_CAPTURE_ARGS, "--cli-version", "CLI 1.2.3"], "version token"),
        (["--input", "missing", *_CAPTURE_ARGS], "could not read the capture"),
    ],
)
def test_invalid_arguments_report_only_a_bounded_diagnostic(
    args: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """Refuse unknown provenance and avoid leaking local paths in errors."""
    assert main(["models", "budget", "codex", *_BASE_ARGS, *args]) == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert message in output.err
    assert "private@example.invalid" not in output.err
    assert "missing" not in output.err


def test_capture_limit_and_stdin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Apply the same byte bound to captured files and stdin."""
    file = tmp_path / "input"
    file.write_bytes(b" " * (ALLOWANCE_INPUT_LIMIT + 1))
    with file.open() as source:
        monkeypatch.setattr(sys, "stdin", source)
        assert main(["models", "budget", "codex", *_BASE_ARGS, *_CAPTURE_ARGS, "--input", "-"]) == 2
    assert "exceeds 1 MiB" in capsys.readouterr().err
    file.write_bytes(b'{"rateLimits":{"primary":{"usedPercent":1}}}')
    with file.open() as source:
        monkeypatch.setattr(sys, "stdin", source)
        assert main(["models", "budget", "codex", *_BASE_ARGS, *_CAPTURE_ARGS, "--input", "-"]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "known"


def test_claude_live_returns_capture_required(capsys: pytest.CaptureFixture[str]) -> None:
    """Request captured telemetry without starting a Claude process."""
    assert main(["models", "budget", "claude-stream", *_BASE_ARGS]) == 0
    snap = json.loads(capsys.readouterr().out)
    assert (snap["status"], snap["reason"], snap["cli_version"]) == (
        "unknown",
        "capture_required",
        None,
    )
