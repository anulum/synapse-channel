# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests: which cut seats a restore starts, and with what
"""The restore plan: candidates, what holds a row back, the resume table and the order."""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Callable, Collection, Iterable
from typing import Any

import pytest

from synapse_channel.restore_plan import (
    BEFORE_SINCE,
    CAUSE_UNKNOWN,
    CWD_GONE,
    ELSEWHERE,
    ENDED,
    LIVE,
    NEEDS_ATTENTION,
    NEEDS_PROFILE,
    NO_HANDLE,
    OTHER_BOOT,
    RESUME_FORMS,
    START,
    TMUX_IN_USE,
    Entry,
    Scope,
    failures,
    last_rows,
    plan,
    previous_boot,
)
from synapse_channel.restore_profiles import NO_PROFILES, Profiles
from synapse_channel.session_ledger import Row, fold

HOST = "ws"
NOW, PREV, OLD = "boot-now", "boot-prev", "boot-old"
SID = "11111111-2222-3333-4444-555555555555"


def _start(
    boot: str,
    pid: int,
    identity: str | None = "P/a",
    *,
    launcher: str = "seat-hold",
    vendor: str | None = "claude",
    host: str = HOST,
    cwd: str | None = "/work",
    profile: str | None = None,
    priority: int | None = None,
    started_at: str = "2026-11-18T10:00:00Z",
) -> dict[str, Any]:
    return {
        "event": "start",
        "row_id": f"{boot}:{pid}:7",
        "host": host,
        "boot_id": boot,
        "identity": identity,
        "project": identity.partition("/")[0] if identity else None,
        "vendor": vendor,
        "pid": pid,
        "pid_starttime": 7,
        "cwd": cwd,
        "started_at": started_at,
        "launcher": launcher,
        "holder": None,
        "tmux": None,
        "permission_profile": profile,
        "restore_priority": priority,
    }


def _native(
    row_id: str, native: object = SID, source: str = "claude_sessions_file"
) -> dict[str, Any]:
    return {
        "event": "observe",
        "row_id": row_id,
        "native_session_id": native,
        "native_session_id_source": source,
    }


def _end(row_id: str, kind: str) -> dict[str, Any]:
    event = "end" if kind in ("exit", "signal") else "ended_unobserved"
    return {"event": event, "row_id": row_id, "end_kind": kind}


def _seat(boot: str, pid: int, end: str | None, **start: Any) -> list[dict[str, Any]]:
    """A row with a native id and, when given, its end."""
    opened = _start(boot, pid, **start)
    events = [opened, _native(opened["row_id"])]
    return events + ([] if end is None else [_end(opened["row_id"], end)])


def _plan(
    events: Iterable[dict[str, Any]],
    *,
    scope: Scope | None = None,
    live: Collection[str] = (),
    alive: Callable[[Row], bool] = lambda _row: False,
    cwd_ok: bool = True,
    taken: Collection[str] = (),
    profiles: Profiles = NO_PROFILES,
) -> list[Entry]:
    return plan(
        fold(events),
        scope or Scope(HOST, NOW, PREV),
        live=live,
        alive=alive,
        cwd_exists=lambda _cwd: cwd_ok,
        tmux_taken=lambda name: name in taken,
        profiles=profiles,
    )


def _states(entries: list[Entry]) -> dict[str, str]:
    return {entry.identity: entry.state for entry in entries}


# --- candidates ----------------------------------------------------------------------


def test_a_reboot_cut_row_starts_again_with_its_vendors_resume_command() -> None:
    (entry,) = _plan(_seat(PREV, 10, "boot_cut", priority=3))
    assert entry.state == START
    assert entry.command == ("claude", "--resume", SID)
    assert (entry.cwd, entry.session, entry.project) == ("/work", "synapse-P_a", "P")
    assert (entry.row_id, entry.vendor, entry.priority) == (f"{PREV}:10:7", "claude", 3)
    assert entry.as_dict()["command"] == ("claude", "--resume", SID)


@pytest.mark.parametrize("launcher", ["seat-hold", "worker-session", "observed"])
def test_an_open_row_of_the_previous_boot_was_cut_whoever_launched_it(launcher: str) -> None:
    (entry,) = _plan(_seat(PREV, 10, None, launcher=launcher))
    assert entry.state == START


@pytest.mark.parametrize("kind", ["exit", "signal", "something-new", ""])
def test_a_real_or_unknown_end_is_never_started(kind: str) -> None:
    assert _states(_plan(_seat(PREV, 10, kind))) == {"P/a": ENDED}


@pytest.mark.parametrize("launcher", ["seat-hold", "worker-session"])
def test_a_launcher_that_vanished_in_this_boot_starts_again(launcher: str) -> None:
    assert _states(_plan(_seat(NOW, 10, "observed_gone", launcher=launcher))) == {"P/a": START}
    # Its open row whose process is gone vanished the same way, before any snapshot saw it.
    assert _states(_plan(_seat(NOW, 10, None, launcher=launcher))) == {"P/a": START}


def test_a_bare_agents_end_is_started_only_when_the_run_names_it() -> None:
    # The owner's /exit and a crash look the same to the collector.
    events = _seat(NOW, 10, "observed_gone", launcher="observed")
    assert _states(_plan(events)) == {"P/a": CAUSE_UNKNOWN}
    named = Scope(HOST, NOW, PREV, only=frozenset({"P/a"}))
    assert _states(_plan(events, scope=named)) == {"P/a": START}


def test_a_row_cut_in_an_older_boot_needs_its_boot_named() -> None:
    events = _seat(OLD, 10, "boot_cut")
    assert _states(_plan(events)) == {"P/a": OTHER_BOOT}
    assert _states(_plan(events, scope=Scope(HOST, NOW, OLD, by_default=False))) == {"P/a": START}


def test_a_named_boot_does_not_read_this_boots_vanished_launchers() -> None:
    events = _seat(NOW, 10, "observed_gone")
    assert _states(_plan(events, scope=Scope(HOST, NOW, OLD, by_default=False))) == {
        "P/a": OTHER_BOOT
    }


def test_with_no_earlier_boot_only_this_boots_vanished_launchers_are_read() -> None:
    events = _seat(NOW, 10, "observed_gone") + _seat(NOW, 11, "boot_cut", identity="P/b")
    assert _states(_plan(events, scope=Scope(HOST, NOW, None))) == {
        "P/a": START,
        "P/b": OTHER_BOOT,
    }


def test_another_hosts_row_is_elsewhere() -> None:
    assert _states(_plan(_seat(PREV, 10, "boot_cut", host="ml350"))) == {"P/a": ELSEWHERE}


def test_an_identity_the_snapshot_sees_running_is_live() -> None:
    assert _states(_plan(_seat(PREV, 10, "boot_cut"), live={"P/a"})) == {"P/a": LIVE}


def test_an_open_row_of_this_boot_is_live_while_its_process_runs() -> None:
    events = _seat(NOW, 10, None) + _seat(NOW, 11, None, identity="P/b", launcher="observed")
    assert _states(_plan(events, alive=lambda _row: True)) == {"P/a": LIVE, "P/b": LIVE}
    # Gone: a launcher row starts, an observed row needs the identity named.
    assert _states(_plan(events)) == {"P/a": START, "P/b": CAUSE_UNKNOWN}


def test_two_failed_restores_need_attention_until_the_run_names_the_row() -> None:
    events = _seat(PREV, 10, "boot_cut")
    failing = {"event": "observe", "row_id": f"{PREV}:10:7", "restore": {"failures": 2}}
    assert _states(_plan([*events, failing])) == {"P/a": NEEDS_ATTENTION}
    named = Scope(HOST, NOW, PREV, only=frozenset({"P/a"}))
    assert _states(_plan([*events, failing], scope=named)) == {"P/a": START}
    once = {**failing, "restore": {"failures": 1}}
    (entry,) = _plan([*events, once])
    assert (entry.state, entry.failures) == (START, 1)


@pytest.mark.parametrize("recorded", [None, "two", {"failures": "2"}, {"failures": None}])
def test_an_unreadable_failure_count_counts_as_none(recorded: object) -> None:
    row = Row("r", observed={"restore": recorded})
    assert failures(row) == 0


def test_a_row_without_an_identity_is_never_a_candidate() -> None:
    assert _plan(_seat(PREV, 10, "boot_cut", identity=None)) == []
    assert _plan(_seat(PREV, 10, "boot_cut", identity="")) == []


def test_the_last_row_of_an_identity_decides() -> None:
    events = _seat(PREV, 10, "boot_cut") + _seat(NOW, 11, "exit")
    assert _states(_plan(events)) == {"P/a": ENDED}
    rows = fold(events)
    assert last_rows(rows.values())["P/a"].row_id == f"{NOW}:11:7"


def test_only_restricts_the_run_to_the_named_identities() -> None:
    events = _seat(PREV, 10, "boot_cut") + _seat(PREV, 11, "boot_cut", identity="P/b")
    named = Scope(HOST, NOW, PREV, only=frozenset({"P/b"}))
    assert _states(_plan(events, scope=named)) == {"P/b": START}


def test_same_boot_events_since_starts_cut_seats_and_skips_earlier_ones() -> None:
    """A same-boot event cut selects rows that vanished at or after ``since``, bare rows too."""
    since = "2026-11-21T20:23:00Z"

    def gone(
        pid: int, identity: str, *, launcher: str = "observed", **end_fields: Any
    ) -> list[Any]:
        opened = _start(NOW, pid, identity, launcher=launcher, vendor="agy")
        return [
            opened,
            _native(opened["row_id"]),
            {
                "event": "ended_unobserved",
                "row_id": opened["row_id"],
                "end_kind": "observed_gone",
                **end_fields,
            },
        ]

    failing = gone(19, "P/failing", ended_at="2026-11-21T20:24:00Z") + [
        {"event": "observe", "row_id": f"{NOW}:19:7", "restore": {"failures": 2}}
    ]
    events = (
        gone(10, "P/bare-cut", ended_at="2026-11-21T20:24:00Z")
        + gone(11, "P/ts-only", ts="2026-11-21T20:23:00Z")
        + _seat(NOW, 12, None, identity="P/open-gone", launcher="observed", vendor="agy")
        + gone(13, "P/before", ended_at="2026-11-21T14:00:00Z")
        + gone(14, "P/undated", launcher="seat-hold")
        + _seat(PREV, 15, "boot_cut", identity="P/prev")
        + _seat(NOW, 16, "boot_cut", identity="P/boot-cut-now")
        + _seat(NOW, 17, "exit", identity="P/exited")
        + failing
    )
    scope = Scope(HOST, NOW, NOW, by_default=False, since=since)
    assert _states(_plan(events, scope=scope)) == {
        "P/bare-cut": START,
        "P/ts-only": START,
        "P/open-gone": START,
        "P/before": BEFORE_SINCE,
        "P/undated": BEFORE_SINCE,
        "P/prev": OTHER_BOOT,
        "P/boot-cut-now": OTHER_BOOT,
        "P/exited": ENDED,
        "P/failing": NEEDS_ATTENTION,
    }
    named = Scope(HOST, NOW, NOW, by_default=False, only=frozenset({"P/failing"}), since=since)
    assert _states(_plan(events, scope=named)) == {"P/failing": START}


# --- what holds a candidate back -----------------------------------------------------


@pytest.mark.parametrize(
    ("native", "source", "vendor"),
    [
        (None, "claude_sessions_file", "claude"),  # no native id
        (SID, "carried", "claude"),  # carried over, not read from this session
        (SID, "claude_sessions_file", "unlisted"),  # a vendor without a resume form
        (SID, "claude_sessions_file", None),
        (SID, "kimi_session_index", "kimi"),  # not the shape Kimi's option takes
        (SID, "opencode_session_db", "opencode"),
        ("latest", "argv_resume_flag", "gemini"),  # Gemini's other values are not ids
        (f"session_{SID}", "argv_resume_flag", "claude"),
        ("--dangerously-skip-permissions", "argv_resume_flag", "claude"),  # never a flag
        ("-r", "argv_resume_flag", "claude"),
        ("a b", "argv_resume_flag", "claude"),
        ("x" * 129, "argv_resume_flag", "claude"),
        (7, "argv_resume_flag", "claude"),
    ],
)
def test_a_seat_without_a_usable_resume_handle_is_not_started(
    native: object, source: str, vendor: str | None
) -> None:
    opened = _start(PREV, 10, vendor=vendor)
    events = [opened, _native(opened["row_id"], native, source), _end(opened["row_id"], "boot_cut")]
    (entry,) = _plan(events)
    assert (entry.state, entry.command) == (NO_HANDLE, ())


@pytest.mark.parametrize(
    ("vendor", "native", "command"),
    [
        ("grok", SID, ("grok", "--resume", SID)),
        ("gemini", SID, ("gemini", "--resume", SID)),
        ("agy", SID, ("agy", "--conversation", SID)),
        ("kimi", f"session_{SID}", ("kimi", "--session", f"session_{SID}")),
        (
            "opencode",
            "ses_eb4a3c45bffetFRSAJVp55",
            ("opencode", "--session", "ses_eb4a3c45bffetFRSAJVp55"),
        ),
    ],
)
def test_each_vendor_resumes_with_its_own_form_and_id(
    vendor: str, native: str, command: tuple[str, ...]
) -> None:
    opened = _start(PREV, 10, vendor=vendor)
    events = [opened, _native(opened["row_id"], native), _end(opened["row_id"], "boot_cut")]
    (entry,) = _plan(events)
    assert (entry.state, entry.command) == (START, command)


# --- permission profiles -------------------------------------------------------------------

PROFILES = Profiles(
    {
        "owner-bypass": {
            "agy": ("--dangerously-skip-permissions",),
            "codex": ("--dangerously-bypass-approvals-and-sandbox",),
        }
    },
    {"P/a": "owner-bypass"},
)


@pytest.mark.parametrize(
    ("vendor", "command"),
    [
        ("agy", ("agy", "--dangerously-skip-permissions", "--conversation", SID)),
        ("codex", ("codex", "--dangerously-bypass-approvals-and-sandbox", "resume", SID)),
    ],
)
def test_a_seat_the_host_gives_a_profile_resumes_with_its_options(
    vendor: str, command: tuple[str, ...]
) -> None:
    (entry,) = _plan(_seat(PREV, 10, "boot_cut", vendor=vendor), profiles=PROFILES)
    assert (entry.state, entry.command, entry.profile) == (START, command, "owner-bypass")
    assert entry.as_dict()["profile"] == "owner-bypass"


def test_a_profile_without_options_for_the_seats_vendor_holds_it_back() -> None:
    (entry,) = _plan(_seat(PREV, 10, "boot_cut", vendor="claude"), profiles=PROFILES)
    assert (entry.state, entry.profile) == (NEEDS_PROFILE, "owner-bypass")
    assert entry.command == ("claude", "--resume", SID)  # shown, never with another's options


def test_a_recorded_profile_wins_and_an_undefined_one_holds_the_seat_back() -> None:
    events = _seat(PREV, 10, "boot_cut", vendor="agy", profile="owner-bypass")
    other = Profiles(PROFILES.profiles, {"P/a": "nothing-defined"})
    (entry,) = _plan(events, profiles=other)
    assert entry.command == ("agy", "--dangerously-skip-permissions", "--conversation", SID)
    (entry,) = _plan(
        _seat(PREV, 10, "boot_cut", vendor="agy", profile="unknown"), profiles=PROFILES
    )
    assert (entry.state, entry.profile) == (NEEDS_PROFILE, "unknown")


def test_a_seat_without_a_profile_gets_no_options() -> None:
    (entry,) = _plan(_seat(PREV, 10, "boot_cut", identity="P/b", vendor="agy"), profiles=PROFILES)
    assert (entry.state, entry.command, entry.profile) == (
        START,
        ("agy", "--conversation", SID),
        None,
    )


def test_a_profile_never_gives_a_seat_without_a_handle_a_command() -> None:
    opened = _start(PREV, 10, vendor="agy")
    (entry,) = _plan([opened, _end(opened["row_id"], "boot_cut")], profiles=PROFILES)
    assert (entry.state, entry.command) == (NO_HANDLE, ())


def test_a_seats_recorded_placement_is_carried_to_its_entry() -> None:
    opened = _start(PREV, 10)
    place = {"adapter": "kitty", "os_window": "Seats-A", "tab": 2, "tab_title": "P a"}
    observed = {"event": "observe", "row_id": opened["row_id"], "placement": place}
    (entry,) = _plan(
        [opened, _native(opened["row_id"]), observed, _end(opened["row_id"], "boot_cut")]
    )
    assert entry.placement == place
    observed["placement"] = "not a place"
    (entry,) = _plan(
        [opened, _native(opened["row_id"]), observed, _end(opened["row_id"], "boot_cut")]
    )
    assert entry.placement is None


def test_a_native_id_read_at_the_start_is_used_when_nothing_was_observed() -> None:
    opened = {**_start(PREV, 10, vendor="codex"), "native_session_id": SID}
    (entry,) = _plan([opened, _end(opened["row_id"], "boot_cut")])
    assert entry.command == ("codex", "resume", SID)


def test_a_permission_profile_holds_the_row_until_it_can_be_applied() -> None:
    assert _states(_plan(_seat(PREV, 10, "boot_cut", profile="safe"))) == {"P/a": NEEDS_PROFILE}


@pytest.mark.parametrize("cwd", ["/gone", None])
def test_a_working_directory_that_is_gone_or_unknown_holds_the_row(cwd: str | None) -> None:
    entries = _plan(_seat(PREV, 10, "boot_cut", cwd=cwd), cwd_ok=cwd is None)
    assert _states(entries) == {"P/a": CWD_GONE}


def test_a_tmux_name_in_use_holds_the_row_and_the_rows_own_session_is_kept() -> None:
    events = _seat(PREV, 10, "boot_cut")
    placed = {"event": "observe", "row_id": f"{PREV}:10:7", "tmux": {"session": "work-1"}}
    (entry,) = _plan([*events, placed], taken={"work-1"})
    assert (entry.state, entry.session) == (TMUX_IN_USE, "work-1")
    (default,) = _plan(events, taken={"work-1"})
    assert (default.state, default.session) == (START, "synapse-P_a")
    blank = {**placed, "tmux": {"session": ""}}
    assert _plan([*events, blank])[0].session == "synapse-P_a"


# --- order ---------------------------------------------------------------------------


def test_starts_come_first_by_priority_then_in_the_order_they_started() -> None:
    events = (
        _seat(PREV, 1, "boot_cut", identity="P/late", started_at="2026-11-18T12:00:00Z")
        + _seat(PREV, 2, "boot_cut", identity="P/early", started_at="2026-11-18T09:00:00Z")
        + _seat(PREV, 3, "boot_cut", identity="P/second", priority=2)
        + _seat(PREV, 4, "exit", identity="P/done", priority=0)
        + _seat(PREV, 5, "boot_cut", identity="P/first", priority=1)
        + _seat(PREV, 6, "boot_cut", identity="P/zero", priority=0)
    )
    order = [entry.identity for entry in _plan(events)]
    assert order == ["P/zero", "P/first", "P/second", "P/early", "P/late", "P/done"]


def test_the_previous_boot_is_the_last_boot_before_this_one() -> None:
    rows = fold(_seat(OLD, 1, "boot_cut") + _seat(PREV, 2, "boot_cut") + _seat(NOW, 3, None))
    assert previous_boot(rows.values(), NOW) == PREV
    assert previous_boot(fold(_seat(NOW, 3, None)).values(), NOW) is None


# --- the resume table ----------------------------------------------------------------

PERMISSION_WORDS = ("permission", "dangerous", "yolo", "full-auto", "bypass", "skip", "trust")


def test_no_resume_form_carries_a_permission_flag() -> None:
    for vendor, form in RESUME_FORMS.items():
        assert form[0] == vendor
        assert not [word for word in PERMISSION_WORDS for part in form if word in part.lower()]


def _lists_flag(text: str, flag: str) -> bool:
    """Return whether ``text`` lists ``flag`` as a whole word, never inside a longer flag."""
    return re.search(rf"(?<![\w-]){re.escape(flag)}(?![\w-])", text) is not None


def test_a_flag_is_listed_only_as_a_whole_word() -> None:
    assert _lists_flag("  -r, --resume [ID]  resume a session", "--resume")
    assert _lists_flag("--resume=ID", "--resume")
    assert not _lists_flag("  --resume-last  resume the last session", "--resume")
    assert not _lists_flag("  --no--resume", "--resume")


def _cli_knows(binary: str, word: str) -> bool:
    """Return whether the installed CLI lists ``word``: a flag in its help, or a subcommand."""
    probe = ["--help"] if word.startswith("-") else [word, "--help"]
    shown = subprocess.run([binary, *probe], capture_output=True, text=True, timeout=60)
    text = shown.stdout + shown.stderr
    # A flag must be listed; a subcommand must answer and take the session id as its argument.
    return shown.returncode == 0 and (
        _lists_flag(text, word) if word.startswith("-") else "SESSION_ID" in text
    )


@pytest.mark.parametrize("vendor", sorted(RESUME_FORMS))
def test_each_resume_form_exists_in_the_installed_cli(vendor: str) -> None:
    """The table's flag is in the CLI's help; its subcommand answers its own help.

    A form the CLI does not know would start a fresh, unresumed session. A
    made-up form of the same kind must fail the same check, or the check
    proves nothing.
    """
    binary, word = RESUME_FORMS[vendor]
    found = shutil.which(binary)
    if found is None:
        pytest.skip(f"{vendor} is not installed on this host")
    assert _cli_knows(found, word)
    made_up = "--no-such-resume-form" if word.startswith("-") else "no-such-resume-command"
    assert not _cli_knows(found, made_up)
