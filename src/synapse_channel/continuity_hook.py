# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — Claude Code lifecycle hooks for an external continuity checker
"""Turn a continuity checker's verdict into Claude Code hook replies that never fail closed.

A continuity checker (contract ``continuity-enforcement/1``) reports what a seat's
rules say is due: exit 0 nothing, 1 something, 2 the checker itself failed. For a
Claude Code command hook, exit 2 *blocks* the Stop and even the compaction, so the
checker is never a hook itself. This adapter runs it, always exits 0 and carries
each decision as JSON:

* ``session-start`` adds the checker's briefing as context; after a compaction it
  also asks whether that compaction left a record (``<session>:recent``): the
  pre-compaction entry or the segment line, whichever the host wrote first.
* ``stop`` blocks only on exit 1, only once per continuation (``stop_hook_active``),
  and turns a failed or timed-out checker into a visible warning.
* ``pre-compact`` appends a dated entry to the session log before the compaction
  and prints the briefing as instructions for the summary. It never blocks.
* ``post-compact`` records the summary's SHA-256 as the next segment line and
  reconciles the summary's open-work items with the ledger.
* ``user-prompt-submit`` records each input in the seat's intake register; an
  approval-like one comes back as context telling the seat to cite it in the ledger,
  and the Stop check then blocks until it does. It never rejects a prompt.

The seat's newest session log is the newest ``<vendor>-<id>_*.md`` file in the
configured folder, because each session starts its own log.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from synapse_channel.core import process_launch
from synapse_channel.core.protocol import loads_document

EVENTS: Final = ("user-prompt-submit", "session-start", "stop", "pre-compact", "post-compact")
HOOK_EVENT_NAMES: Final = {
    "user-prompt-submit": "UserPromptSubmit",
    "session-start": "SessionStart",
    "stop": "Stop",
    "pre-compact": "PreCompact",
    "post-compact": "PostCompact",
}
HOST_TIMEOUT: Final = 15
DEFAULT_CHECKER_TIMEOUT: Final = 12.0
MISSING_LOG_SUFFIX: Final = "_NO_SESSION_LOG.md"

Launcher = Callable[..., "process_launch.CompletedProcess[Any]"]


@dataclass(frozen=True)
class ContinuityTarget:
    """Where the checker is and which seat's records it reads.

    Attributes
    ----------
    checker : Path
        The checker program; a ``.py`` file runs with this interpreter.
    seat : str
        The seat name ``GROUP/vendor-id``.
    ledger : Path
        The seat's task ledger.
    log_dir : Path
        The folder holding the seat's session logs.
    coordination_root : Path
        The coordination records the checker reads.
    hub_db : Path | None
        The hub's event store, read only, when hub messages count as intake.
    timeout : float
        Seconds the checker may run; less than the host's hook timeout.
    """

    checker: Path
    seat: str
    ledger: Path
    log_dir: Path
    coordination_root: Path
    hub_db: Path | None
    timeout: float


@dataclass(frozen=True)
class CheckerResult:
    """One checker run: its exit status and output, or status 2 when it could not run."""

    status: int
    stdout: str
    stderr: str

    @property
    def detail(self) -> str:
        """Return the most useful text of the run for a person."""
        return (self.stderr.strip() or self.stdout.strip() or f"exit {self.status}")[:2000]


def session_log(target: ContinuityTarget) -> Path:
    """Return the seat's newest session log, or a path that does not exist yet.

    Parameters
    ----------
    target : ContinuityTarget
        The configured seat and log folder.

    Returns
    -------
    Path
        The newest ``<vendor>-<id>_*.md`` file by modification time; when there is
        none, a missing path, which the checker reports as a stale log.
    """
    prefix = target.seat.split("/", 1)[-1]
    logs = [path for path in target.log_dir.glob(f"{prefix}_*.md") if path.is_file()]
    if not logs:
        return target.log_dir / f"{prefix}{MISSING_LOG_SUFFIX}"
    return max(logs, key=lambda path: (path.stat().st_mtime, path.name))


def checker_argv(target: ContinuityTarget, command: list[str], log: Path) -> list[str]:
    """Return the full argument vector for one checker subcommand.

    Parameters
    ----------
    target : ContinuityTarget
        The configured checker and records.
    command : list[str]
        The subcommand and its own options.
    log : Path
        The session log the run reads or appends to.

    Returns
    -------
    list[str]
        An argument vector; never a shell command.
    """
    program = (
        [sys.executable, str(target.checker)]
        if target.checker.suffix == ".py"
        else [str(target.checker)]
    )
    common = [
        "--seat",
        target.seat,
        "--coordination-root",
        str(target.coordination_root),
        "--ledger",
        str(target.ledger),
        "--session-log",
        str(log),
    ]
    if target.hub_db is not None:
        common += ["--hub-db", str(target.hub_db)]
    return [*program, *command, *common]


def run_checker(
    target: ContinuityTarget,
    command: list[str],
    log: Path,
    *,
    stdin_text: str | None = None,
    launcher: Launcher = process_launch.run,
) -> CheckerResult:
    """Run the checker once; a launch failure or a timeout reads as status 2.

    Parameters
    ----------
    target : ContinuityTarget
        The configured checker and records.
    command : list[str]
        The subcommand and its own options.
    log : Path
        The session log.
    stdin_text : str | None, default=None
        Text for the checker's standard input.
    launcher : Launcher, default=process_launch.run
        The process runner; tests replace it.

    Returns
    -------
    CheckerResult
        The checker's status and output; status 2 when it could not run in time.
    """
    try:
        completed = launcher(
            checker_argv(target, command, log),
            timeout=target.timeout,
            text=True,
            input=stdin_text,
            stdout=process_launch.PIPE,
            stderr=process_launch.PIPE,
        )
    except process_launch.TimeoutExpired:
        return CheckerResult(2, "", f"the checker did not finish within {target.timeout:g} s")
    except OSError as exc:
        return CheckerResult(2, "", f"the checker could not start: {exc}")
    return CheckerResult(completed.returncode, completed.stdout or "", completed.stderr or "")


def _failure(result: CheckerResult) -> str:
    return f"CONTINUITY CHECKER FAILED (exit {result.status}; never blocks): {result.detail}"


def _session_id(event: Mapping[str, Any]) -> str | None:
    value = event.get("session_id")
    if isinstance(value, str) and value and all(c.isalnum() or c in "._-" for c in value):
        return value
    return None


def _transcript(event: Mapping[str, Any]) -> list[str]:
    value = event.get("transcript_path")
    return ["--transcript", value] if isinstance(value, str) and Path(value).is_file() else []


def _digest(path: object) -> str:
    if isinstance(path, str) and Path(path).is_file():
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    return "unavailable"


def session_start(target: ContinuityTarget, event: Mapping[str, Any], launcher: Launcher) -> str:
    """Return the SessionStart reply: the briefing as additional context."""
    command = ["check", "--profile", "briefing", *_transcript(event)]
    session = _session_id(event)
    if event.get("source") == "compact" and session is not None:
        command += ["--compaction", f"{session}:recent"]
    result = run_checker(target, command, session_log(target), launcher=launcher)
    text = result.stdout.strip() if result.status in (0, 1) else _failure(result)
    return json.dumps(
        {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}
    )


def stop(target: ContinuityTarget, event: Mapping[str, Any], launcher: Launcher) -> str:
    """Return the Stop reply: block only when something is due, once per continuation."""
    if event.get("stop_hook_active") is True:
        return ""
    command = ["check", "--profile", "stop", *_transcript(event)]
    result = run_checker(target, command, session_log(target), launcher=launcher)
    if result.status == 0:
        return ""
    if result.status == 1:
        return json.dumps({"decision": "block", "reason": result.stdout.strip()})
    return json.dumps({"systemMessage": _failure(result)})


def pre_compact(
    target: ContinuityTarget, event: Mapping[str, Any], launcher: Launcher, now: datetime
) -> str:
    """Return the PreCompact reply: log the boundary first, then brief the summary."""
    trigger = str(event.get("trigger") or "unknown")
    body = "\n".join(
        [
            f"- transcript: {_session_id(event) or 'unknown'}",
            f"- trigger: {trigger}",
            f"- utc: {now:%Y-%m-%dT%H:%M:%SZ}",
            f"- transcript sha256 before compaction: {_digest(event.get('transcript_path'))}",
        ]
    )
    command = ["log-append", "--heading", f"before compaction ({trigger})", "--body-file", "-"]
    result = run_checker(target, command, session_log(target), stdin_text=body, launcher=launcher)
    if result.status in (0, 1):
        return "Carry into the compaction summary, verbatim:\n" + result.stdout.strip()
    return (
        "Carry into the compaction summary: the pre-compaction log entry failed, so the "
        f"seat must log this boundary by hand. {_failure(result)}"
    )


def user_prompt_submit(
    target: ContinuityTarget, event: Mapping[str, Any], launcher: Launcher
) -> str:
    """Return the UserPromptSubmit reply: the intake id as context; never a rejection."""
    prompt = event.get("prompt")
    if not isinstance(prompt, str):
        return ""
    command = ["intake-record", "--prompt-file", "-"]
    session = _session_id(event)
    if session is not None:
        command += ["--session-id", session]
    result = run_checker(target, command, session_log(target), stdin_text=prompt, launcher=launcher)
    text = result.stdout.strip() if result.status == 0 else _failure(result)
    return json.dumps(
        {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}
    )


def post_compact(target: ContinuityTarget, event: Mapping[str, Any], launcher: Launcher) -> str:
    """Record the summary's segment line and reconcile it with the ledger; reply nothing."""
    session = _session_id(event)
    summary = event.get("compact_summary")
    if session is None or not isinstance(summary, str):
        return ""
    digest = hashlib.sha256(summary.encode("utf-8")).hexdigest()
    command = [
        "segment-record",
        "--transcript-id",
        session,
        "--segment",
        "next",
        "--summary-sha256",
        digest,
    ]
    log = session_log(target)
    run_checker(target, command, log, launcher=launcher)
    reconcile = ["reconcile-summary", "--summary-file", "-", "--transcript-id", session]
    run_checker(target, reconcile, log, stdin_text=summary, launcher=launcher)
    return ""


def read_event(stream_text: str) -> dict[str, Any]:
    """Parse the hook's input JSON, depth-bounded; anything but an object reads as empty."""
    try:
        value = loads_document(stream_text)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def reply(
    target: ContinuityTarget,
    event_name: str,
    event: Mapping[str, Any],
    *,
    launcher: Launcher = process_launch.run,
    now: datetime | None = None,
) -> str:
    """Return what the hook prints for one event; the hook's exit status is always 0.

    Parameters
    ----------
    target : ContinuityTarget
        The configured checker and records.
    event_name : str
        One of :data:`EVENTS`.
    event : Mapping[str, Any]
        The hook's input.
    launcher : Launcher, default=process_launch.run
        The process runner; tests replace it.
    now : datetime | None, default=None
        The clock for the pre-compaction entry.

    Returns
    -------
    str
        JSON, plain summary instructions, or nothing.

    Raises
    ------
    ValueError
        If the event name is unknown.
    """
    if event_name == "user-prompt-submit":
        return user_prompt_submit(target, event, launcher)
    if event_name == "session-start":
        return session_start(target, event, launcher)
    if event_name == "stop":
        return stop(target, event, launcher)
    if event_name == "pre-compact":
        return pre_compact(target, event, launcher, now or datetime.now(UTC))
    if event_name == "post-compact":
        return post_compact(target, event, launcher)
    raise ValueError(f"unknown continuity hook event {event_name!r}")


def hook_settings(binary: str, base_args: list[str]) -> dict[str, Any]:
    """Return a mergeable Claude settings fragment that runs this adapter for every event.

    Parameters
    ----------
    binary : str
        Absolute Synapse executable.
    base_args : list[str]
        The adapter's arguments, without ``--event``.

    Returns
    -------
    dict[str, Any]
        Settings for SessionStart, Stop, PreCompact and PostCompact.
    """
    return {
        "hooks": {
            HOOK_EVENT_NAMES[name]: [
                {
                    "hooks": [
                        {
                            "type": "command",
                            "command": binary,
                            "args": [*base_args, "--event", name],
                            "timeout": HOST_TIMEOUT,
                        }
                    ]
                }
            ]
            for name in EVENTS
        }
    }
