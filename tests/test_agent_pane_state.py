# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — provider pane classification contracts
"""Preserve provider state and staged-hint decisions through public classifiers."""

from __future__ import annotations

import hashlib
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.agent_pane_state import (
    bound_pane_state,
    bound_screen_safety,
    bound_staged_wake_was_consumed,
    pane_state,
    provider_compatibility,
    screen_is_safe_for_submit,
    staged_wake_was_consumed,
)
from synapse_channel.agent_tmux import (
    build_wake_prompt,
    status,
)
from synapse_channel.agent_tmux_types import AgentTmuxConfig
from synapse_channel.core.private_dir import ensure_private_dir
from synapse_channel.opencode_composer import (
    PROFILE_ENV,
    PROTOCOL,
    SUPPORTED_VERSION,
    process_stamp,
)
from synapse_channel.opencode_composer_files import ComposerError, read_document, write_document
from synapse_channel.opencode_composer_probe import profile_directory
from synapse_channel.opencode_composer_state import set_stage_verified, stage_is_verified

_HINT = build_wake_prompt("E2E/pane-classification")
_UPDATE = "Update available! 0.1 -> 0.2\nSkip until next version\nPress enter to continue\n› "


_GROK_ANSWER = (
    "     ❯ read the inbox\n"
    "     The release run lists these jobs:\n"
    "     2759) test (3.12, 1) passed\n"
    "     I would approve the merge once the last shard is green.\n"
)
"""A finished Grok answer with a numbered line and the word "approve"."""


_GROK_BUSY = "Enter:send now  │  Shift+Tab:mode  │  Ctrl+c:cancel  │  Ctrl+;:queue"
"""The footer Grok shows while a turn runs."""


def _grok_box(
    composer: str,
    *,
    extra_row: str = "",
    width: int = 60,
    footer: str = "Enter:send  │  Ctrl+x:quit",
) -> str:
    """A Grok screen whose boxed composer wraps ``composer`` at word edges over its rows."""
    words = composer.split()
    rows: list[str] = []
    for word in words:
        if rows and len(rows[-1]) + 1 + len(word) <= width:
            rows[-1] += " " + word
        else:
            rows.append(word)
    rows = rows or [""]
    if extra_row:
        rows.append(extra_row)
    edge = "─" * (width + 4)
    body = [
        "  │ " + ("❯ " if index == 0 else "  ") + row.ljust(width) + " │"
        for index, row in enumerate(rows)
    ]
    return "\n".join(["  ╭" + edge + "╮", *body, "  ╰" + edge + "╯", "  " + footer])


_CODEX_ANSWER = (
    "› read the inbox\n\n"
    "• Permission selection requested: Full Access\n\n"
    "▸ Worked for 46s • 4:57 AM\n\n"
    "• The reviewer would approve these steps:\n\n"
    "  1. Confirm the balance.\n"
    "  2. Keep working on the plan.\n"
)
"""A finished ``codex`` answer with a numbered list, a start notice and busy words."""

_CODEX_BUSY = "• Reading files (7m 37s • esc to interrupt) · 1 background terminal running\n"
"""The row ``codex`` shows above its composer while a turn runs."""

_CODEX_CHOOSER = (
    "  Would you like to run the following command?\n\n  $ uname -s\n\n"
    "  1. Yes, proceed (y)\n› 2. No, keep the files as they are (esc)\n\n"
    "  Press enter to continue or esc to go back\n"
)
"""The question that takes the place of the ``codex`` composer, second answer marked."""


def _codex(composer: str, *, above: str = _CODEX_ANSWER) -> str:
    """A ``codex`` screen: earlier turns, the composer row, a blank row and the footer."""
    return (
        f"{above}\n\n› {composer}\n\n"
        "  GPT-6.3-Astra medium · Context 89% left · Standard · 0.179.0\n"
        "  ← for agents · ? for shortcuts            ⚠ 4 warnings · f2 to view\n"
    )


_AGY_RULE = "─" * 60


def _agy(composer: str, *, footer: str = "? for shortcuts", history: str = "") -> str:
    """An Antigravity CLI screen: earlier turns, the composer row between rules, the footer."""
    return f"{history}{_AGY_RULE}\n>{composer}\n{_AGY_RULE}\n{footer}   Gemini 4 Carbon · high\n"


# A past turn as agy draws it: a narrower separator rule, the turn and a thought summary
# that names busy and permission words.
_AGY_PAST_TURN = (
    "─" * 30 + "\n> earlier question\n"
    "○ Thought for 19.7s (I'm thinking through whether to approve the permission.)\n"
)
_AGY_PERMISSION = (
    "Command\n" + _AGY_RULE + "\nRequesting permission for:\n   uname -s\nRun this command?\n"
    "> 1. Yes, run command\n  4. No, cancel\nesc to cancel   Gemini 4 Carbon · high\n"
)
_AGY_TRUST = "Do you trust the contents of this project?\n> Yes, I trust this folder\n  No, exit\n"


@pytest.mark.parametrize(
    ("provider", "capture", "expected"),
    [
        ("codex", "› ", "idle"),
        # Only the composer, what touches it and the footer say what ``codex`` does now.
        # The answer above may hold a numbered list or the word "approve".
        ("codex", _codex(""), "idle"),
        ("codex", _codex("Ask Codex to do anything"), "idle"),
        ("codex", _codex("Find and fix a bug in @filename"), "idle"),
        ("codex", _codex("Ask Codex to do anything", above=_CODEX_ANSWER + _CODEX_BUSY), "blocked"),
        ("codex", _codex("", above="  ! Approval needed in Main [default]\n"), "blocked"),
        ("codex", _CODEX_ANSWER + _CODEX_CHOOSER, "blocked"),
        ("codex", _codex("owner's draft"), "unknown"),
        ("codex", _codex("owner's draft\n\n  second paragraph"), "unknown"),
        ("claude", "❯ ", "idle"),
        ("claude", "earlier output\nClaude Code\n\n❯ ", "idle"),
        ("claude", "earlier output\nClaude Code\n\n❯ draft", "unknown"),
        ("kimi", "> Ask", "idle"),
        ("grok", "› Type", "idle"),
        ("grok", "  │ ❯" + (" " * 8) + "│", "idle"),
        ("grok", "  ╰─ Grok 4.7 (high) · always-approve ─╯\n  │ ❯" + (" " * 4) + "│", "idle"),
        ("grok", "Approve this tool?\n  │ ❯ ", "blocked"),
        # A finished answer may hold a numbered line or the word "approve"; only
        # what follows Grok's last "Worked for" line says what the pane does.
        ("grok", _GROK_ANSWER + "     Worked for 12m9s\n\n" + _grok_box(""), "idle"),
        (
            "grok",
            _GROK_ANSWER + "     Worked for 3s\n     ❯ go on\n     Approve this tool?\n"
            "       1. Yes\n" + _grok_box(""),
            "blocked",
        ),
        (
            "grok",
            _GROK_ANSWER + "     Worked for 3s\n   ⠹ Thinking… 4s\n" + _grok_box(""),
            "blocked",
        ),
        # The last finished turn counts: an answer between two of them is history.
        (
            "grok",
            "     Worked for 1s\n" + _GROK_ANSWER + "     Worked for 2s\n" + _grok_box(""),
            "idle",
        ),
        # Without a finished turn on the screen, the whole screen is read.
        ("grok", _GROK_ANSWER + _grok_box(""), "blocked"),
        # A running turn keeps its footer while the spinner line comes and goes;
        # Enter there would send at once or queue the hint.
        (
            "grok",
            "     Worked for 3s\n     ❯ go on\n" + _grok_box("", footer=_GROK_BUSY),
            "blocked",
        ),
        ("grok", _grok_box("", footer=_GROK_BUSY), "blocked"),
        ("gemini", "Ask Gemini", "idle"),
        ("opencode", "Ask anything...", "idle"),
        ("codex", _UPDATE, "update-required"),
        ("codex", "thinking\n› ", "blocked"),
        ("claude", "Allow this tool?\n❯ ", "blocked"),
        ("codex", "1. Continue\n› ", "blocked"),
        ("codex", "session banner", "unknown"),
        ("agy", _agy(""), "idle"),
        ("agy", _agy(" " * 59), "idle"),
        # Only the composer and footer are read: a past thought that says
        # "thinking" or "approve" leaves an idle composer idle.
        ("agy", _agy("", history=_AGY_PAST_TURN), "idle"),
        ("agy", _agy("", footer="esc to cancel"), "blocked"),
        ("agy", _AGY_PERMISSION, "blocked"),
        # A chooser drawn in the composer area blocks whatever the footer says.
        ("agy", _agy(" 1. Yes, run command", footer="↑/↓ Navigate · enter Confirm"), "blocked"),
        ("agy", _agy(" owner's draft"), "unknown"),
        # The trust dialog draws no composer rules at all.
        ("agy", _AGY_TRUST, "unknown"),
    ],
)
def test_provider_state_preserves_precedence(provider: str, capture: str, expected: str) -> None:
    """Busy, permission and update observations retain precedence over idle."""
    assert pane_state(provider, capture) == expected


@pytest.mark.parametrize(
    ("provider", "capture", "required", "expected"),
    [
        ("codex", _UPDATE, None, False),
        ("claude", "permission\n❯ ", _HINT, False),
        ("codex", "session banner", None, False),
        ("kimi", "> Ask", _HINT, False),
        ("kimi", "> Ask\n" + _HINT, _HINT, True),
        ("kimi", "session banner", _HINT, False),
        ("opencode", "BUILD model ctrl+p cmd", None, False),
        ("opencode", "BUILD model ctrl+p cmd", _HINT, False),
        ("opencode", _HINT + "\nBUILD model ctrl+o cmd", _HINT, False),
        ("opencode", _HINT + "\nBUILD model ctrl+p cmd", _HINT, True),
        ("codex", "› ", None, True),
        ("codex", "› owner's draft", _HINT, False),
        ("codex", "› " + _HINT, _HINT, True),
        ("codex", "› " + _HINT.replace(" ", "\n"), _HINT, True),
        ("codex", _codex(_HINT), _HINT, True),
        ("codex", _codex(_HINT, above=_CODEX_ANSWER + _CODEX_BUSY), _HINT, False),
        # An earlier wake is still on the screen as a past turn, and the owner is
        # typing: Enter would submit the owner's draft, so the wake stays queued.
        ("codex", _codex("owner's draft", above=f"› {_HINT}\n\n• Done.\n"), _HINT, False),
        ("codex", _codex("", above=f"› {_HINT}\n\n• Done.\n"), _HINT, False),
        ("codex", _codex("owner's draft " + _HINT), _HINT, False),
        ("codex", _codex(_HINT + "\n\n  and more · later"), _HINT, False),
        ("grok", "> " + _HINT, _HINT, True),
        ("grok", "[rx] waiting for messages\n> " + _HINT, _HINT, True),
        ("grok", "  │ ❯ " + _HINT + " │", _HINT, True),
        (
            "grok",
            "  ╰─ Grok 4.7 (high) · always-approve ─╯\n  │ ❯ " + _HINT + " │",
            _HINT,
            True,
        ),
        ("grok", "> owner's draft", _HINT, False),
        ("grok", "thinking\n> " + _HINT, _HINT, False),
        ("grok", "Approve this tool?\n  │ ❯ " + _HINT + " │", _HINT, False),
        ("grok", "scrollback " + _HINT, _HINT, False),
        ("grok", "     ❯ earlier turn\n  │ ❯" + (" " * 4) + "│", _HINT, False),
        # An earlier wake is still on the screen as a past turn, and the owner is
        # typing: Enter would submit the owner's draft, so the wake stays queued.
        ("grok", "     ❯ " + _HINT + "\n  │ ❯ owner's draft │", _HINT, False),
        ("grok", "> " + _HINT + "\n> owner's draft", _HINT, False),
        # Text typed after the pasted hint is a draft too.
        ("grok", "  │ ❯ " + _HINT + " and more │", _HINT, False),
        # Rows below the composer that are not prompt rows do not block the wake.
        ("grok", "  │ ❯ " + _HINT + " │\n  ╰─ Grok 4.7 (high) · always-approve ─╯", _HINT, True),
        # The box wraps the long hint over several rows, each edged with │.
        ("grok", _grok_box(_HINT), _HINT, True),
        # A draft on a new composer row under the hint would be sent with it.
        ("grok", _grok_box(_HINT, extra_row="owner's draft"), _HINT, False),
        ("grok", _grok_box(_HINT + " and more"), _HINT, False),
        # A finished wake in history (above "Worked for") or a submitted user turn
        # above an empty composer never counts as a staged hint in the live composer.
        (
            "grok",
            "     ❯ " + _HINT + "\n     Reading the inbox.\n     Worked for 9s\n\n" + _grok_box(""),
            _HINT,
            False,
        ),
        (
            "grok",
            "     ❯ " + _HINT + "\n     Worked for 9s\n\nstatus line",
            _HINT,
            False,
        ),
        ("grok", "     ❯ " + _HINT + "\n" + _grok_box(""), _HINT, False),
        (
            "grok",
            "     ❯ " + _HINT + "\n     Worked for 9s\n\n" + _grok_box(_HINT),
            _HINT,
            True,
        ),
        ("agy", _agy(" " + _HINT), _HINT, True),
        ("agy", _agy(" " + _HINT, history=_AGY_PAST_TURN), _HINT, True),
        ("agy", _agy(" owner's draft"), _HINT, False),
        ("agy", _agy(" " + _HINT + " and more"), _HINT, False),
        ("agy", _agy(" owner's draft " + _HINT), _HINT, False),
        ("agy", _agy(" " + _HINT, footer="esc to cancel"), _HINT, False),
        # The same hint in an earlier turn, above an empty or drafted composer.
        ("agy", _agy("", history="> " + _HINT + "\n"), _HINT, False),
        ("agy", _agy(" owner's draft", history="> " + _HINT + "\n"), _HINT, False),
        ("agy", _AGY_TRUST + "> " + _HINT + "\n", _HINT, False),
    ],
)
def test_submit_readiness_preserves_exact_staged_hint(
    provider: str, capture: str, required: str | None, expected: bool
) -> None:
    """Readiness keeps payload-free reasons and requires the entire hint."""
    ready, reason = screen_is_safe_for_submit(provider, capture, required_text=required)
    assert ready is expected
    assert reason
    assert _HINT not in reason
    assert "owner's draft" not in reason


@pytest.mark.parametrize(
    ("provider", "capture", "expected"),
    [
        ("codex", "› ", True),
        ("codex", "› " + _HINT, False),
        ("codex", "› " + _HINT + "\n› ", True),
        ("claude", "❯ " + _HINT + "\n❯ ", True),
        ("opencode", _HINT + "\nBUILD model ctrl+p cmd", False),
        ("opencode", "› " + _HINT + "\nBUILD esc interrupt ctrl+p cmd", True),
        ("opencode", "draft " + _HINT + "\nBUILD esc interrupt ctrl+p cmd", False),
        ("opencode", "› " + _HINT + "\nBUILD model ctrl+p cmd", False),
        ("opencode", "› " + _HINT + "\nAsk anything...", True),
        (
            "opencode",
            _HINT + "\nAsk anything...\n" + _HINT + "\nBUILD model ctrl+p cmd",
            False,
        ),
        ("agy", _agy(" " + _HINT), False),
        ("agy", _agy("", history="> " + _HINT + "\n"), True),
        (
            "agy",
            _agy("", footer="esc to cancel", history="> " + _HINT + "\n⣷  Generating...\n"),
            True,
        ),
        ("agy", _agy(" " + _HINT, history="> " + _HINT + "\n"), False),
        # A hint wrapped in Grok's box is still staged, not consumed, even with an
        # extra blank row inside the box or an earlier blockquote above it.
        ("grok", _grok_box(_HINT), False),
        ("grok", _grok_box(_HINT, extra_row="   "), False),
        ("grok", "> quoted line\n" + _grok_box(_HINT), False),
        # An empty Grok composer alone — or a past wake above "Worked for" — never
        # settles a staged wake: a turn must visibly start in the live region.
        ("grok", _grok_box(""), False),
        ("grok", "     ❯ " + _HINT + "\n     Worked for 12m9s\n\n" + _grok_box(""), False),
        ("grok", _grok_box("owner's draft"), False),
        ("grok", "working on the task\n", False),
        # Visible turn start 1: running-turn footer in the live region, as long as
        # the hint no longer sits unsubmitted in the composer.
        ("grok", _grok_box("", footer=_GROK_BUSY), True),
        (
            "grok",
            "     Worked for 3s\n     ❯ "
            + _HINT
            + "\n   ⠹ Thinking… 1s\n"
            + _grok_box("", footer=_GROK_BUSY),
            True,
        ),
        ("grok", _grok_box(_HINT, footer=_GROK_BUSY), False),
        # Visible turn start 2: the hint rendered as a non-boxed user turn above an
        # empty composer in the live region (single-line or wrapped), never above a draft.
        ("grok", "     ❯ " + _HINT + "\n" + _grok_box(""), True),
        (
            "grok",
            "     Worked for 5s\n     ❯ " + _HINT.replace(" ", "\n       ") + "\n" + _grok_box(""),
            True,
        ),
        ("grok", "     ❯ " + _HINT + "\n" + _grok_box("owner's draft"), False),
        ("grok", "> " + _HINT + "\n> ", True),
        ("grok", "> " + _HINT, False),
        # A boxed copy of the hint above an empty composer row is not a user turn.
        ("grok", "  │ ❯ " + _HINT + " │\n  │ ❯      │", False),
        ("grok", "     ❯ " + _HINT.replace(" ", " │\n  │ ", 1) + "\n" + _grok_box(""), False),
        # Plain text containing the hint without a user-turn prompt prefix does not settle.
        ("grok", "scrollback " + _HINT + "\n" + _grok_box(""), False),
    ],
)
def test_staged_hint_observation_uses_last_rendered_occurrence(
    provider: str, capture: str, expected: bool
) -> None:
    """A previous idle marker cannot settle a newer still-staged hint."""
    assert staged_wake_was_consumed(provider, capture, _HINT) is expected


def test_unsupported_provider_keeps_existing_lookup_error() -> None:
    """An unsupported provider is not silently assigned a supported profile."""
    with pytest.raises(KeyError, match="unsupported"):
        pane_state("unsupported", "session banner")
    with pytest.raises(KeyError, match="unsupported"):
        screen_is_safe_for_submit("unsupported", "session banner")
    with pytest.raises(KeyError, match="unsupported"):
        staged_wake_was_consumed("unsupported", _HINT, _HINT)


_FOOTER = "BUILD model ctrl+p cmd\n"


def _digest(text: str) -> tuple[int, str]:
    encoded = text.encode()
    return len(encoded), hashlib.sha256(encoded).hexdigest()


def _rename_sleeper() -> subprocess.Popen[bytes]:
    """Start a sleeper whose kernel name is the native client."""
    program = (
        "import ctypes, time\n"
        "assert ctypes.CDLL(None).prctl(15, b'opencode', 0, 0, 0) == 0\n"
        "time.sleep(60)\n"
    )
    child = subprocess.Popen([sys.executable, "-c", program])
    deadline = time.monotonic() + HANG_GUARD_SECONDS
    while time.monotonic() < deadline:
        try:
            _parent, _started, name = process_stamp(child.pid)
        except ComposerError:
            time.sleep(0.02)
            continue
        if name == "opencode":
            return child
        time.sleep(0.02)
    child.kill()
    child.wait(timeout=HANG_GUARD_SECONDS)
    raise AssertionError("kernel name did not become opencode")


class _LegacyPathRunner:
    """Fail when a classification that should stay on the screen runs a command."""

    def __call__(
        self,
        args: Sequence[str],
        *,
        capture_output: bool = False,
        text: bool = False,
        check: bool = False,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        del args, capture_output, text, check, env
        raise AssertionError("the legacy path must not run a command")


class _ReadbackRunner:
    """Answer the tmux commands the native reader issues, and record its reply."""

    def __init__(
        self, root: Path, pid: int, started: str, text: str, *, fail: bool = False
    ) -> None:
        self.root = root
        self.pid = pid
        self.started = started
        self.text = text
        self.fail = fail

    def __call__(
        self,
        args: Sequence[str],
        *,
        capture_output: bool = False,
        text: bool = False,
        check: bool = False,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        del capture_output, text, check, env
        command = args[1] if len(args) > 1 else ""
        if self.fail and command == "send-keys":
            return subprocess.CompletedProcess(list(args), 1, "", "refused")
        if command == "show-environment" and PROFILE_ENV in args:
            return subprocess.CompletedProcess(list(args), 0, f"{PROFILE_ENV}={self.root}\n", "")
        if command == "show-environment":
            return subprocess.CompletedProcess(
                list(args), 0, "SYN_PROJECT=E2E\nSYN_IDENTITY=E2E/readback\n", ""
            )
        if command == "display-message" and "#{pane_pid}" in args:
            return subprocess.CompletedProcess(list(args), 0, f"{self.pid}\n", "")
        if command == "display-message":
            return subprocess.CompletedProcess(list(args), 0, "opencode\topencode --mini\n", "")
        if command == "has-session":
            return subprocess.CompletedProcess(list(args), 0, "", "")
        if command == "send-keys":
            request = read_document(self.root / "request.json")
            length, digest = _digest(self.text)
            write_document(
                self.root,
                "response.json",
                {
                    "protocol": PROTOCOL,
                    "nonce": request["nonce"],
                    "byte_count": length,
                    "sha256": digest,
                    "native_pid": self.pid,
                    "native_start": self.started,
                    "callback_pid": self.pid + 1_000_000,
                    "callback_start": "done",
                },
            )
            return subprocess.CompletedProcess(list(args), 0, "", "")
        if command == "capture-pane":
            return subprocess.CompletedProcess(list(args), 0, _FOOTER, "")
        return subprocess.CompletedProcess(list(args), 1, "", "unexpected")


def _qualified(tmp_path: Path) -> tuple[AgentTmuxConfig, subprocess.Popen[bytes], Path, str]:
    child = _rename_sleeper()
    _parent, started, name = process_stamp(child.pid)
    assert name == "opencode"
    config = AgentTmuxConfig(
        "E2E/readback",
        "synapse-readback",
        tmp_path,
        ("opencode", "--mini"),
        registry_dir=tmp_path / "registry",
        opencode_editor_readback=True,
    )
    root = profile_directory(config)
    ensure_private_dir(root, parents=True, purpose="native composer profile")
    nonce = "ab" * 16
    write_document(
        root,
        "profile.json",
        {
            "protocol": PROTOCOL,
            "identity": config.identity,
            "session": config.session,
            "version": SUPPORTED_VERSION,
            "launch_nonce": nonce,
        },
    )
    length, digest = _digest("")
    write_document(
        root,
        "binding.json",
        {
            "protocol": PROTOCOL,
            "nonce": nonce,
            "identity": config.identity,
            "session": config.session,
            "shortcut": "C-x e",
            "byte_count": length,
            "sha256": digest,
            "native_pid": child.pid,
            "native_start": started,
        },
    )
    return config, child, root, started


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="the live client name is set with Linux prctl, which macOS and Windows do not provide",
)
def test_native_readback_classifies_the_live_composer(tmp_path: Path) -> None:
    """Readback admits only the verified draft and names every other native result."""
    legacy_runner = _LegacyPathRunner()
    legacy = AgentTmuxConfig("E2E/readback", "synapse-readback", tmp_path, ("opencode", "--mini"))
    ready, reason = bound_screen_safety(
        legacy, "opencode", "Ask anything...\n", runner=legacy_runner
    )
    assert ready is True and reason == "opencode idle composer verified"
    assert bound_pane_state(legacy, "opencode", "Ask anything...\n", runner=legacy_runner) == "idle"
    assert bound_staged_wake_was_consumed(
        legacy, "opencode", "Ask anything...\n", _HINT, runner=legacy_runner
    )
    refused, why = bound_screen_safety(
        AgentTmuxConfig(
            "E2E/readback",
            "synapse-readback",
            tmp_path,
            ("codex",),
            registry_dir=tmp_path / "registry",
            opencode_editor_readback=True,
        ),
        "codex",
        _FOOTER,
        runner=_LegacyPathRunner(),
    )
    assert refused is False and why == "native input readback requires an OpenCode pane"
    missing = AgentTmuxConfig(
        "E2E/readback",
        "synapse-readback",
        tmp_path,
        ("opencode", "--mini"),
        registry_dir=tmp_path / "absent",
        opencode_editor_readback=True,
    )
    unavailable, detail = bound_screen_safety(missing, "opencode", _FOOTER, runner=_FailRunner())
    assert unavailable is False and detail == "native OpenCode input readback is unavailable"
    assert bound_pane_state(missing, "codex", _FOOTER, runner=_FailRunner()) == "unknown"
    assert bound_pane_state(missing, "opencode", _FOOTER, runner=_FailRunner()) == (
        "readback-unavailable"
    )
    observed = status(missing, runner=_FailRunner())
    assert observed.pane_state == "readback-unavailable"
    assert observed.compatibility_detail == (
        "native editor profile is not bound to this running client"
    )

    config, child, root, started = _qualified(tmp_path)
    try:
        other = _ReadbackRunner(root, child.pid, started, "another draft")
        rejected, reject_reason = bound_screen_safety(
            config, "opencode", _FOOTER, runner=other, required_text=_HINT
        )
        assert rejected is False and reject_reason == "native OpenCode input contains another draft"
        verified = _ReadbackRunner(root, child.pid, started, _HINT)
        admitted, admit_reason = bound_screen_safety(
            config, "opencode", _FOOTER, runner=verified, required_text=_HINT
        )
        assert admitted is True and admit_reason == "native OpenCode input verified"
        assert stage_is_verified(config) is True
        empty = _ReadbackRunner(root, child.pid, started, "")
        empty_ready, empty_reason = bound_screen_safety(
            config, "opencode", _FOOTER, runner=empty, required_text=None
        )
        assert empty_ready is True and empty_reason == "native OpenCode input verified"
        settled = "› " + _HINT + "\nAsk anything...\n"
        assert bound_staged_wake_was_consumed(config, "opencode", settled, _HINT, runner=empty)
        holding = _HINT + "\n" + _FOOTER
        assert bound_staged_wake_was_consumed(config, "opencode", holding, _HINT, runner=empty)
        occupied = _ReadbackRunner(root, child.pid, started, _HINT)
        assert (
            bound_staged_wake_was_consumed(config, "opencode", holding, _HINT, runner=occupied)
            is False
        )
        failed = _ReadbackRunner(root, child.pid, started, "", fail=True)
        assert (
            bound_staged_wake_was_consumed(config, "opencode", holding, _HINT, runner=failed)
            is False
        )
        set_stage_verified(config, False)
        assert bound_staged_wake_was_consumed(config, "opencode", _FOOTER, _HINT, runner=empty) is (
            False
        )
        assert bound_pane_state(config, "opencode", _FOOTER, runner=empty) == "readback-required"
        assert bound_pane_state(config, "opencode", "session banner\n", runner=empty) == "blocked"
    finally:
        child.kill()
        child.wait(timeout=HANG_GUARD_SECONDS)


class _FailRunner:
    """Report a live session whose native profile was never published."""

    def __call__(
        self,
        args: Sequence[str],
        *,
        capture_output: bool = False,
        text: bool = False,
        check: bool = False,
        env: Mapping[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        del capture_output, text, check, env
        command = args[1] if len(args) > 1 else ""
        if command == "has-session":
            return subprocess.CompletedProcess(list(args), 0, "", "")
        if command == "show-environment" and PROFILE_ENV not in args:
            return subprocess.CompletedProcess(
                list(args), 0, "SYN_PROJECT=E2E\nSYN_IDENTITY=E2E/readback\n", ""
            )
        if command == "display-message":
            return subprocess.CompletedProcess(list(args), 0, "opencode\topencode --mini\n", "")
        if command == "capture-pane":
            return subprocess.CompletedProcess(list(args), 0, _FOOTER, "")
        return subprocess.CompletedProcess(list(args), 1, "", "unbound")


def test_a_legacy_command_is_refused_when_issued() -> None:
    """The runner handed to a screen-only classification fails if it is called."""
    with pytest.raises(AssertionError, match="legacy path"):
        _LegacyPathRunner()(["tmux", "capture-pane"])


def test_an_unknown_tmux_command_is_refused(tmp_path: Path) -> None:
    """A tmux verb the native double does not know is a failed command."""
    runner = _ReadbackRunner(tmp_path, 7, "start", "")
    result = runner(["tmux", "list-keys"])
    assert result.returncode == 1
    assert result.stderr == "unexpected"
    identity = runner(["tmux", "show-environment"])
    assert "SYN_IDENTITY=E2E/readback" in identity.stdout
    pane = runner(["tmux", "display-message", "-p", "#{pane_pid}"])
    assert pane.stdout == "7\n"
    command = runner(["tmux", "display-message", "-p", "#{pane_current_command}"])
    assert command.stdout.startswith("opencode")
    session = runner(["tmux", "has-session", "-t", "synapse-readback"])
    assert session.returncode == 0
    bare = runner(["tmux"])
    assert bare.returncode == 1


def test_a_kernel_name_that_never_arrives_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    """The rename wait stops the child when the kernel name never becomes the client."""
    seen = {"calls": 0}

    def unread(pid: int) -> tuple[int, str, str]:
        seen["calls"] += 1
        if seen["calls"] == 1:
            raise ComposerError(f"unread {pid}")
        return pid, "start", "python"

    monkeypatch.setattr(f"{__name__}.process_stamp", unread)
    with pytest.raises(AssertionError, match="kernel name"):
        _rename_sleeper()
    assert seen["calls"] > 1


def test_compatibility_names_each_readback_and_update_state() -> None:
    """Launch compatibility stays distinct from permission to submit a wake."""
    update_aligned, update_reason = provider_compatibility(
        "codex", "update-required", active=True, codex_policy_aligned=True
    )
    assert update_aligned is False
    assert update_reason == "provider update chooser blocks automatic wake delivery"
    required_aligned, required_reason = provider_compatibility(
        "opencode", "readback-required", active=True, codex_policy_aligned=True
    )
    assert required_aligned is True
    assert required_reason == "native input readback is required before wake submission"
    inactive, inactive_reason = provider_compatibility(
        None, "readback-unavailable", active=False, codex_policy_aligned=False
    )
    assert inactive is False and inactive_reason == "active provider pane was not verified"
    aligned, aligned_reason = provider_compatibility(
        "codex", "idle", active=True, codex_policy_aligned=True
    )
    assert aligned is True and aligned_reason == "provider launch and pane profile are aligned"
    unknown, unknown_reason = provider_compatibility(
        "codex", "unknown", active=True, codex_policy_aligned=True
    )
    assert unknown is False and unknown_reason == "provider pane readiness is unknown"
    unnamed, unnamed_reason = provider_compatibility(
        None, "idle", active=True, codex_policy_aligned=True
    )
    assert unnamed is False and unnamed_reason == "provider has no supported pane profile"
    unmanaged, unmanaged_reason = provider_compatibility(
        "codex", "blocked", active=True, codex_policy_aligned=False
    )
    assert unmanaged is False
    assert unmanaged_reason == "Codex update checks are not centrally managed for this session"


def _claude_box(text: str = "", *, before: str = "", after: str = "") -> str:
    rule = "─" * 80
    return (
        f"{before}\n{rule}\n❯\xa0{text}\n{rule}\n"
        f"  Opus 5.5 · effort xhigh · thinking │ v2.1.346 │ project\n{after}"
    )


def test_claude_finished_history_and_mode_do_not_block_empty_composer() -> None:
    history = "1. check permission\nThinking\n✻ Crunched for 1m 25s · done Tuesday"
    screen = _claude_box(before=history)
    assert screen_is_safe_for_submit("claude", screen)[0]
    assert pane_state("claude", screen.replace("│", "|")) == "idle"
    assert pane_state("claude", "Thinking\n❯ ") == "blocked"


@pytest.mark.parametrize(
    "marker", ["Thinking…", "✻ Crunching…", "Allow this tool?", "1. Yes", "esc to interrupt"]
)
def test_claude_live_blockers_override_box_and_staged_text(marker: str) -> None:
    for screen in (_claude_box(_HINT, before=marker), _claude_box(_HINT, after=marker)):
        assert pane_state("claude", screen) == "blocked"
        assert not screen_is_safe_for_submit("claude", screen, required_text=_HINT)[0]


def test_claude_requires_exact_live_hint_and_empty_initial_composer() -> None:
    history = "❯ " + _HINT
    for draft in ("", "draft", _HINT + "\nextra", "extra " + _HINT):
        screen = _claude_box(draft, before=history)
        assert not screen_is_safe_for_submit("claude", screen, required_text=_HINT)[0]
        assert screen_is_safe_for_submit("claude", screen)[0] == (not draft)
    staged = _claude_box(_HINT.replace(" Routing", "\n  Routing"))
    assert screen_is_safe_for_submit("claude", staged, required_text=_HINT)[0]
    assert not staged_wake_was_consumed("claude", staged, _HINT)
    assert staged_wake_was_consumed("claude", _claude_box(before=history), _HINT)
    for partial in ("❯ draft", "❯ \nmore", "─" * 80 + "\n❯ ", _claude_box() + "❯ "):
        assert not screen_is_safe_for_submit("claude", partial)[0]


def test_claude_credit_tip_only_suppresses_the_exact_notice_above_input() -> None:
    tip = "     /usage-credits to finish what you’re working on."
    assert pane_state("claude", _claude_box(before=tip)) == "idle"
    assert pane_state("claude", _claude_box(before=tip + "\nWorking")) == "blocked"
    assert pane_state("claude", _claude_box(after=tip)) == "blocked"
    assert pane_state("claude", _claude_box(before=tip + " Allow?")) == "blocked"


_NAMED_FOOTERS = {
    "claude": lambda name: _claude_box(
        after=f"  alice@host:/srv/{name} │ hub ✓\n  cache warm │ {name} the deny rules\n"
        "  ⏵⏵ auto mode on · 2 shells · ← 3 agents · ↓ to manage\n"
    ),
    "codex": lambda name: _codex("").replace("· Standard", f"· ~/{name} · {name}/fix · Standard"),
}
"""Idle screens whose footer names a folder, a branch or the title of a session."""


@pytest.mark.parametrize("provider", list(_NAMED_FOOTERS))
@pytest.mark.parametrize("name", ["allow-list", "trust", "working", "approve", "permission"])
def test_a_name_in_the_status_rows_never_blocks_an_idle_pane(provider: str, name: str) -> None:
    screen = _NAMED_FOOTERS[provider](name)
    assert name in screen
    assert screen_is_safe_for_submit(provider, screen) == (
        True,
        f"{provider} idle composer verified",
    )


@pytest.mark.parametrize("provider", list(_NAMED_FOOTERS))
@pytest.mark.parametrize(
    "row",
    [
        "  ⏵⏵ auto mode on · 1 shell · esc to interrupt · ← 3 agents",
        "  main · press ctrl+c to cancel",
        "  Allow this tool? · y/n",
        "  1. Yes · 2. No",
        "  Trust this folder",
    ],
)
def test_a_running_turn_or_a_question_in_the_footer_still_blocks(provider: str, row: str) -> None:
    screen = _NAMED_FOOTERS[provider]("project").rstrip("\n") + f"\n{row}\n"
    assert pane_state(provider, screen) == "blocked"


@pytest.mark.parametrize("title", ["film, part 0", "allow the deny rules?", "a"])
def test_a_named_claude_session_keeps_a_readable_composer(title: str) -> None:
    """The upper rule carries the title of a named session, down to a short rest of the rule."""
    for left in ("─" * 40, "──"):
        for text, expected in (("", "idle"), ("draft", "unknown")):
            screen = _claude_box(text).replace("─" * 80, f"{left} {title} ─", 1)
            assert pane_state("claude", screen) == expected
        staged = _claude_box(_HINT).replace("─" * 80, f"{left} {title} ─", 1)
        assert screen_is_safe_for_submit("claude", staged, required_text=_HINT)[0]


def test_a_spinner_below_the_claude_box_still_blocks() -> None:
    assert pane_state("claude", _claude_box(after="  ✻ Crunching… (3s · 12 tokens)\n")) == "blocked"
