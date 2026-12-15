# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — Claude Code continuity hook replies: block only on due, never on failure
"""Each lifecycle event's reply follows the checker's verdict and never fails closed."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from synapse_channel import continuity_hook as hook
from synapse_channel.core import process_launch

NOW = datetime(2026, 12, 8, 21, 0, tzinfo=UTC)


class _Launcher:
    """Record each argument vector and answer with one canned checker result."""

    def __init__(self, status: int = 0, stdout: str | None = "", stderr: str | None = "") -> None:
        self.result: tuple[int, str | None, str | None] = (status, stdout, stderr)
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def __call__(self, argv: list[str], **options: Any) -> process_launch.CompletedProcess[Any]:
        self.calls.append((list(argv), options))
        status, stdout, stderr = self.result
        return process_launch.CompletedProcess(argv, status, stdout, stderr)


def _raising(error: Exception) -> hook.Launcher:
    def launch(argv: list[str], **options: Any) -> process_launch.CompletedProcess[Any]:
        raise error

    return launch


def _target(tmp_path: Path, checker: str = "check.py", hub_db: Path | None = None) -> Any:
    logs = tmp_path / "logs"
    logs.mkdir(exist_ok=True)
    return hook.ContinuityTarget(
        checker=tmp_path / checker,
        seat="SYNAPSE-CHANNEL/claude-f636",
        ledger=tmp_path / "TASK_LEDGER.md",
        log_dir=logs,
        coordination_root=tmp_path / ".coordination",
        hub_db=hub_db,
        timeout=12.0,
    )


def _log(target: Any, name: str, mtime: float) -> Path:
    path = Path(target.log_dir) / name
    path.write_text("# log\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def test_the_newest_session_log_of_the_seat_is_used(tmp_path: Path) -> None:
    target = _target(tmp_path)
    assert hook.session_log(target).name == "claude-f636_NO_SESSION_LOG.md"
    _log(target, "claude-f636_2026-12-07T0100Z_old.md", 100)
    newest = _log(target, "claude-f636_2026-12-08T0423Z_new.md", 200)
    _log(target, "claude-b0f9_2026-12-08T0900Z_other_seat.md", 300)
    (target.log_dir / "claude-f636_folder.md").mkdir()
    assert hook.session_log(target) == newest


def test_the_argument_vector_runs_a_python_checker_with_this_interpreter(tmp_path: Path) -> None:
    log = tmp_path / "log.md"
    argv = hook.checker_argv(_target(tmp_path, hub_db=tmp_path / "hub.db"), ["check"], log)
    assert argv[:3] == [sys.executable, str(tmp_path / "check.py"), "check"]
    assert argv[-2:] == ["--hub-db", str(tmp_path / "hub.db")]
    assert argv[argv.index("--session-log") + 1] == str(log)
    other = hook.checker_argv(_target(tmp_path, checker="checker"), ["check"], log)
    assert other[:2] == [str(tmp_path / "checker"), "check"]
    assert "--hub-db" not in other


def test_a_checker_that_cannot_run_in_time_reads_as_status_two(tmp_path: Path) -> None:
    target = _target(tmp_path)
    log = tmp_path / "log.md"
    late = hook.run_checker(
        target, ["check"], log, launcher=_raising(process_launch.TimeoutExpired(["x"], 12))
    )
    assert (late.status, late.detail) == (2, "the checker did not finish within 12 s")
    missing = hook.run_checker(target, ["check"], log, launcher=_raising(FileNotFoundError("gone")))
    assert missing.status == 2 and missing.detail == "the checker could not start: gone"


def test_the_checker_runs_bounded_with_captured_text_and_optional_input(tmp_path: Path) -> None:
    launcher = _Launcher(1, "due\n", "")
    log = tmp_path / "log.md"
    result = hook.run_checker(
        _target(tmp_path), ["log-append"], log, stdin_text="body", launcher=launcher
    )
    assert (result.status, result.stdout, result.detail) == (1, "due\n", "due")
    assert launcher.calls[0][1] == {
        "timeout": 12.0,
        "text": True,
        "input": "body",
        "stdout": process_launch.PIPE,
        "stderr": process_launch.PIPE,
    }
    assert hook.CheckerResult(3, "", "").detail == "exit 3"
    quiet = _Launcher(0, None, None)
    assert hook.run_checker(_target(tmp_path), ["check"], log, launcher=quiet).stdout == ""


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (0, ""),
        (1, {"decision": "block", "reason": "continuity: 1 due (log_stale)"}),
        (2, {"systemMessage": "CONTINUITY CHECKER FAILED (exit 2; never blocks): broken"}),
        (139, {"systemMessage": "CONTINUITY CHECKER FAILED (exit 139; never blocks): broken"}),
    ],
)
def test_stop_blocks_only_when_something_is_due(
    tmp_path: Path, status: int, expected: object
) -> None:
    stdout = "continuity: 1 due (log_stale)\n" if status == 1 else ""
    launcher = _Launcher(status, stdout, "broken" if status > 1 else "")
    transcript = tmp_path / "t.jsonl"
    transcript.write_text("{}", encoding="utf-8")
    event = {"stop_hook_active": False, "transcript_path": str(transcript)}
    text = hook.reply(_target(tmp_path), "stop", event, launcher=launcher)
    assert (json.loads(text) if text else "") == expected
    argv = launcher.calls[0][0]
    assert argv[2:7] == ["check", "--profile", "stop", "--transcript", str(transcript)]


def test_stop_never_blocks_twice_in_a_row(tmp_path: Path) -> None:
    launcher = _Launcher(1, "due")
    assert (
        hook.reply(_target(tmp_path), "stop", {"stop_hook_active": True}, launcher=launcher) == ""
    )
    assert launcher.calls == []


@pytest.mark.parametrize(
    ("event", "extra"),
    [
        ({"source": "startup"}, []),
        ({"source": "compact", "session_id": "b7721bfd-1"}, ["--compaction", "b7721bfd-1:recent"]),
        ({"source": "compact", "session_id": "bad id"}, []),
        ({"source": "compact", "session_id": 7}, []),
        ({"source": "compact", "session_id": ""}, []),
        ({"source": "resume", "transcript_path": "/nonexistent.jsonl"}, []),
    ],
)
def test_session_start_briefs_and_checks_a_fresh_compaction(
    tmp_path: Path, event: dict[str, Any], extra: list[str]
) -> None:
    launcher = _Launcher(1, "continuity: 1 due (ledger_due)\n")
    text = hook.reply(_target(tmp_path), "session-start", event, launcher=launcher)
    assert json.loads(text) == {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": "continuity: 1 due (ledger_due)",
        }
    }
    argv = launcher.calls[0][0]
    assert argv[2:5] == ["check", "--profile", "briefing"]
    assert argv[5 : 5 + len(extra)] == extra
    assert argv[5 + len(extra)] == "--seat"


def test_session_start_shows_a_failed_checker_as_context(tmp_path: Path) -> None:
    text = hook.reply(_target(tmp_path), "session-start", {}, launcher=_Launcher(2, "", "boom"))
    context = json.loads(text)["hookSpecificOutput"]["additionalContext"]
    assert context == "CONTINUITY CHECKER FAILED (exit 2; never blocks): boom"


def test_pre_compact_logs_the_boundary_first_and_never_blocks(tmp_path: Path) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_bytes(b"transcript")
    launcher = _Launcher(1, "continuity: appended\ncontinuity: 1 due (ledger_due)\n")
    event = {"session_id": "b7721bfd", "trigger": "auto", "transcript_path": str(transcript)}
    text = hook.reply(_target(tmp_path), "pre-compact", event, launcher=launcher, now=NOW)
    assert text == (
        "Carry into the compaction summary, verbatim:\n"
        "continuity: appended\ncontinuity: 1 due (ledger_due)"
    )
    argv, options = launcher.calls[0]
    assert argv[2:7] == ["log-append", "--heading", "before compaction (auto)", "--body-file", "-"]
    assert options["input"] == "\n".join(
        [
            "- transcript: b7721bfd",
            "- trigger: auto",
            "- utc: 2026-12-08T21:00:00Z",
            f"- transcript sha256 before compaction: {hashlib.sha256(b'transcript').hexdigest()}",
        ]
    )


def test_pre_compact_asks_for_a_hand_written_entry_when_logging_fails(tmp_path: Path) -> None:
    launcher = _Launcher(2, "", "disk full")
    text = hook.reply(_target(tmp_path), "pre-compact", {}, launcher=launcher)
    assert text.startswith("Carry into the compaction summary: the pre-compaction log entry")
    assert text.endswith("CONTINUITY CHECKER FAILED (exit 2; never blocks): disk full")
    body = launcher.calls[0][1]["input"]
    assert "- transcript: unknown\n- trigger: unknown\n" in body
    assert body.endswith("before compaction: unavailable")


def test_post_compact_records_the_summary_digest_as_the_next_segment(tmp_path: Path) -> None:
    launcher = _Launcher(0)
    event = {"session_id": "b7721bfd", "compact_summary": "the summary"}
    assert hook.reply(_target(tmp_path), "post-compact", event, launcher=launcher) == ""
    digest = hashlib.sha256(b"the summary").hexdigest()
    assert launcher.calls[0][0][2:9] == [
        "segment-record",
        "--transcript-id",
        "b7721bfd",
        "--segment",
        "next",
        "--summary-sha256",
        digest,
    ]
    argv, options = launcher.calls[1]
    assert argv[2:7] == [
        "reconcile-summary",
        "--summary-file",
        "-",
        "--transcript-id",
        "b7721bfd",
    ]
    assert options["input"] == "the summary"
    assert len(launcher.calls) == 2


@pytest.mark.parametrize(
    ("event", "extra"),
    [
        ({"prompt": "áno, pokračuj", "session_id": "s-1"}, ["--session-id", "s-1"]),
        ({"prompt": "what changed?", "session_id": "bad id"}, []),
    ],
)
def test_user_prompt_submit_records_the_input_and_returns_its_id_as_context(
    tmp_path: Path, event: dict[str, Any], extra: list[str]
) -> None:
    launcher = _Launcher(0, "continuity: intake IN-1 recorded\n")
    text = hook.reply(_target(tmp_path), "user-prompt-submit", event, launcher=launcher)
    assert json.loads(text) == {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": "continuity: intake IN-1 recorded",
        }
    }
    argv, options = launcher.calls[0]
    assert argv[2 : 5 + len(extra)] == ["intake-record", "--prompt-file", "-", *extra]
    assert argv[5 + len(extra)] == "--seat"
    assert options["input"] == event["prompt"]


def test_user_prompt_submit_never_rejects_a_prompt(tmp_path: Path) -> None:
    failed = hook.reply(
        _target(tmp_path), "user-prompt-submit", {"prompt": "x"}, launcher=_Launcher(1, "", "boom")
    )
    context = json.loads(failed)["hookSpecificOutput"]["additionalContext"]
    assert context == "CONTINUITY CHECKER FAILED (exit 1; never blocks): boom"
    assert "decision" not in json.loads(failed)
    launcher = _Launcher(0)
    assert hook.reply(_target(tmp_path), "user-prompt-submit", {}, launcher=launcher) == ""
    assert launcher.calls == []


@pytest.mark.parametrize("event", [{"compact_summary": "s"}, {"session_id": "b7721bfd"}])
def test_post_compact_without_a_session_or_summary_records_nothing(
    tmp_path: Path, event: dict[str, Any]
) -> None:
    launcher = _Launcher(0)
    assert hook.reply(_target(tmp_path), "post-compact", event, launcher=launcher) == ""
    assert launcher.calls == []


def test_an_unknown_event_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="unknown continuity hook event 'nope'"):
        hook.reply(_target(tmp_path), "nope", {}, launcher=_Launcher())


def test_pre_compact_defaults_to_the_current_clock(tmp_path: Path) -> None:
    launcher = _Launcher(0, "ok")
    hook.reply(_target(tmp_path), "pre-compact", {"trigger": "manual"}, launcher=launcher)
    stamp = launcher.calls[0][1]["input"].splitlines()[2].removeprefix("- utc: ")
    assert datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").year >= 2026


@pytest.mark.parametrize(
    ("text", "expected"),
    [('{"a": 1}', {"a": 1}), ("[1]", {}), ("{", {}), ("[" * 5000 + "]" * 5000, {})],
)
def test_only_a_json_object_is_an_event(text: str, expected: dict[str, Any]) -> None:
    assert hook.read_event(text) == expected


def test_the_settings_fragment_runs_the_adapter_for_all_four_events() -> None:
    fragment = hook.hook_settings("/bin/synapse", ["adapters", "claude-continuity-hook"])
    assert list(fragment["hooks"]) == [
        "UserPromptSubmit",
        "SessionStart",
        "Stop",
        "PreCompact",
        "PostCompact",
    ]
    assert fragment["hooks"]["Stop"][0]["hooks"][0] == {
        "type": "command",
        "command": "/bin/synapse",
        "args": ["adapters", "claude-continuity-hook", "--event", "stop"],
        "timeout": 15,
    }
    assert all("matcher" not in entry[0] for entry in fragment["hooks"].values())


def test_a_real_checker_process_is_run_through_the_launcher(tmp_path: Path) -> None:
    checker = tmp_path / "check.py"
    checker.write_text(
        "import sys\nprint('continuity: 1 due (log_stale)')\nsys.exit(1)\n", encoding="utf-8"
    )
    text = hook.reply(_target(tmp_path), "stop", {})
    assert json.loads(text) == {"decision": "block", "reason": "continuity: 1 due (log_stale)"}
