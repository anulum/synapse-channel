# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the `syn` agent-ergonomic layer

from __future__ import annotations

import os
import tomllib
from collections.abc import Sequence
from pathlib import Path

import pytest

import synapse_channel.ack as ack_module
from cli_e2e_helpers import git_repo
from synapse_channel import ergonomics
from synapse_channel.core import process_launch
from synapse_channel.ergonomics import (
    Identity,
    arm_argv,
    ask_argv,
    board_argv,
    inbox_argv,
    is_plausible_project,
    name_lines,
    resolve_identity,
    say_argv,
    who_argv,
)

# --- identity resolution (the CWD footgun fix) -------------------------------


def test_explicit_project_flag_wins() -> None:
    ident = resolve_identity(project="SCPN-CONTROL", env={}, cwd_basename="anulum")
    assert ident.project == "SCPN-CONTROL"
    assert ident.identity == "SCPN-CONTROL"
    assert ident.source == "flag"


def test_flag_with_id_builds_a_multi_agent_identity() -> None:
    ident = resolve_identity(project="quantum", agent_id="7f3a", env={})
    assert ident.identity == "quantum/claude-7f3a"
    assert ident.waiter_name == "quantum/claude-7f3a-rx"


def test_custom_type_in_multi_agent_identity() -> None:
    ident = resolve_identity(project="quantum", agent_id="2b40", agent_type="codex", env={})
    assert ident.identity == "quantum/codex-2b40"


def test_syn_project_env_over_cwd() -> None:
    ident = resolve_identity(env={"SYN_PROJECT": "REMANENTIA"}, cwd_basename="anulum")
    assert ident.project == "REMANENTIA"
    assert ident.source == "env"


def test_a_lone_syn_identity_is_never_a_silent_source() -> None:
    """Ambient identity without an agreeing ``$SYN_PROJECT`` is dropped.

    The shell hook exports the SYN_PROJECT/SYN_IDENTITY pair together; a lone
    SYN_IDENTITY is the borrowed-shell signature, so the resolution falls back
    to the local working directory and records what it refused to borrow.
    """
    ident = resolve_identity(env={"SYN_IDENTITY": "quantum/codex-2b40"}, cwd_basename="anulum")
    assert ident.project == "anulum"
    assert ident.identity == "anulum"
    assert ident.source == "cwd"
    assert ident.ignored_ambient == "quantum/codex-2b40"


def test_syn_project_and_identity_env_keep_full_identity() -> None:
    ident = resolve_identity(
        env={"SYN_PROJECT": "quantum", "SYN_IDENTITY": "quantum/codex-2b40"},
        cwd_basename="anulum",
    )
    assert ident.project == "quantum"
    assert ident.identity == "quantum/codex-2b40"
    assert ident.source == "env"


def test_project_checkout_replaces_user_terminal_fallback() -> None:
    ident = resolve_identity(
        env={"SYN_PROJECT": "user", "SYN_IDENTITY": "user/terminal-2280843"},
        cwd_basename="SYNAPSE-CHANNEL",
        cwd_project_bound=True,
        home_basename="anulum",
    )
    assert ident.project == "SYNAPSE-CHANNEL"
    assert ident.identity == "SYNAPSE-CHANNEL"
    assert ident.source == "cwd"
    assert ident.ignored_ambient == "user/terminal-2280843"
    assert ident.plausible is True


def test_user_terminal_remains_the_fallback_outside_a_project() -> None:
    ident = resolve_identity(
        env={"SYN_PROJECT": "user", "SYN_IDENTITY": "user/terminal-2280843"},
        cwd_basename="anulum",
        home_basename="anulum",
    )
    assert ident.project == "user"
    assert ident.identity == "user/terminal-2280843"
    assert ident.source == "env"
    assert ident.plausible is False


def test_disagreeing_syn_project_and_identity_drops_the_borrowed_identity() -> None:
    # SYN_PROJECT deliberately names one project while a stale SYN_IDENTITY from a
    # borrowed shell names another. The ambient identity did NOT supply the project,
    # so it must not be used verbatim: doing so split identity-scoped verbs onto the
    # foreign seat (the 2026-07-10 directed-delivery incident) while project-scoped
    # verbs stayed on SYN_PROJECT. The identity falls back to the bare project.
    ident = resolve_identity(
        env={"SYN_PROJECT": "quantum", "SYN_IDENTITY": "user/terminal-14753"},
        cwd_basename="anulum",
    )
    assert ident.project == "quantum"
    assert ident.identity == "quantum"  # not the borrowed "user/terminal-14753"
    assert ident.source == "env"
    assert ident.ignored_ambient == "user/terminal-14753"


def test_foreign_identity_over_the_contested_user_project_is_implausible() -> None:
    # A shell keeps the ambient SYN_PROJECT=user while a command prefixes a
    # real seat's SYN_IDENTITY. The disagreeing identity is dropped (as always), but
    # the "user" fallback must now be flagged implausible so the caller refuses
    # instead of silently coordinating as the shared "user" name.
    ident = resolve_identity(
        env={"SYN_PROJECT": "user", "SYN_IDENTITY": "SCPN-CONTROL/claude-c8f7"},
        cwd_basename="anulum",
        home_basename="anulum",
    )
    assert ident.project == "user"
    assert ident.identity == "user"  # the foreign seat is never borrowed
    assert ident.ignored_ambient == "SCPN-CONTROL/claude-c8f7"
    assert ident.plausible is False


def test_explicit_project_flag_also_drops_a_disagreeing_ambient_identity() -> None:
    # An explicit --project overrides the project; a disagreeing ambient identity is
    # likewise not trusted verbatim, so the identity stays consistent with the flag.
    ident = resolve_identity(
        project="quantum",
        env={"SYN_IDENTITY": "user/terminal-14753"},
        cwd_basename="anulum",
    )
    assert ident.project == "quantum"
    assert ident.identity == "quantum"
    assert ident.source == "flag"


def test_explicit_id_overrides_syn_identity() -> None:
    """An explicit ``--id`` composes with the resolved project, not the ambient one.

    The lone ambient identity no longer supplies even the project segment, so the
    composed identity rides on the local working directory; being explicitly
    qualified, the command carries no ignored-ambient note either.
    """
    ident = resolve_identity(
        agent_id="9999", env={"SYN_IDENTITY": "quantum/codex-2b40"}, cwd_basename="x"
    )
    assert ident.identity == "x/claude-9999"
    assert ident.ignored_ambient == ""


def test_cwd_is_the_last_resort() -> None:
    ident = resolve_identity(env={}, cwd_basename="SYNAPSE-CHANNEL", home_basename="anulum")
    assert ident.project == "SYNAPSE-CHANNEL"
    assert ident.source == "cwd"
    assert ident.plausible is True


def test_home_directory_identity_is_flagged_implausible() -> None:
    ident = resolve_identity(env={}, cwd_basename="anulum", home_basename="anulum")
    assert ident.plausible is False


# --- plausibility ------------------------------------------------------------


def test_is_plausible_project() -> None:
    assert is_plausible_project("SCPN-CONTROL", home_basename="anulum") is True
    assert is_plausible_project("anulum", home_basename="anulum") is False
    assert is_plausible_project("tmp", home_basename="anulum") is False
    assert is_plausible_project("", home_basename="anulum") is False


def test_generic_account_names_are_implausible() -> None:
    # The contested ambient identity of the 2026-07-10 incident coordinated as the
    # shared "user" name; that and its account-name siblings are never a real repo,
    # so a fallback to any of them must be flagged so callers refuse rather than
    # silently coordinate as it.
    for name in ("user", "users", "admin", "nobody", "guest"):
        assert is_plausible_project(name, home_basename="anulum") is False


# --- argv builders -----------------------------------------------------------


def _ident(project: str = "SCPN-CONTROL", identity: str | None = None) -> Identity:
    return Identity(project=project, identity=identity or project, source="flag", plausible=True)


def test_arm_argv_is_directed_only_and_distinct_by_default() -> None:
    argv = arm_argv(_ident())
    assert argv == ["arm", "--name", "SCPN-CONTROL-rx", "--for", "SCPN-CONTROL", "--directed-only"]


def test_arm_argv_waits_on_exact_identity_not_broad_project() -> None:
    argv = arm_argv(_ident(project="user", identity="user/terminal-38253"))
    assert argv == [
        "arm",
        "--name",
        "user/terminal-38253-rx",
        "--for",
        "user/terminal-38253",
        "--directed-only",
    ]


def test_arm_argv_broadcasts_drops_directed_only_and_keeps_extra() -> None:
    argv = arm_argv(_ident(), directed_only=False, extra=["--timeout", "5"])
    assert "--directed-only" not in argv
    assert argv[-2:] == ["--timeout", "5"]


# The 2026-07-16 delivery-integrity incident: injecting the ambient
# pair under an explicit pass-through --name cross-bound the waiter — it
# connected under the explicit name while the argparse-surviving ambient --for
# kept it waking on the shared ambient identity's messages, so a seat that
# tried to peel off a shared user/terminal-<id> with `syn-wait --name` stayed
# bound to it. An explicit binding must replace the ambient pair entirely.


def test_arm_argv_explicit_name_suppresses_the_ambient_pair() -> None:
    ambient = _ident(project="user", identity="user/terminal-14753")
    argv = arm_argv(ambient, extra=["--name", "quantum/claude-7f3a"])
    assert "user/terminal-14753" not in argv
    assert "user/terminal-14753-rx" not in argv
    assert argv == ["arm", "--directed-only", "--name", "quantum/claude-7f3a"]


def test_arm_argv_explicit_waiter_name_wakes_for_its_owner() -> None:
    argv = arm_argv(_ident(), extra=["--name", "quantum/claude-7f3a-rx"])
    assert argv == [
        "arm",
        "--for",
        "quantum/claude-7f3a",
        "--directed-only",
        "--name",
        "quantum/claude-7f3a-rx",
    ]


def test_arm_argv_explicit_for_gets_its_own_sidecar() -> None:
    argv = arm_argv(_ident(), extra=["--for", "quantum/claude-7f3a"])
    assert argv == [
        "arm",
        "--name",
        "quantum/claude-7f3a-rx",
        "--directed-only",
        "--for",
        "quantum/claude-7f3a",
    ]


def test_arm_argv_explicit_name_and_for_pass_through_untouched() -> None:
    argv = arm_argv(_ident(), extra=["--name", "a-rx", "--for", "b"])
    assert argv == ["arm", "--directed-only", "--name", "a-rx", "--for", "b"]


def test_arm_argv_equals_form_counts_as_explicit() -> None:
    argv = arm_argv(_ident(), extra=["--name=quantum/claude-7f3a"])
    assert argv == ["arm", "--directed-only", "--name=quantum/claude-7f3a"]


def test_arm_argv_last_explicit_value_wins_the_composition() -> None:
    argv = arm_argv(_ident(), extra=["--name", "first-rx", "--name", "second-rx"])
    assert argv[:3] == ["arm", "--for", "second"]


def test_say_argv_sends_as_the_full_identity_by_default() -> None:
    argv = say_argv(_ident(identity="SCPN-CONTROL/coordinator"), "REMANENTIA,CEO", "hello")
    assert argv == [
        "send",
        "--name",
        "SCPN-CONTROL/coordinator",
        "--target",
        "REMANENTIA,CEO",
        "hello",
    ]


def test_say_argv_can_send_as_the_bare_project() -> None:
    argv = say_argv(
        _ident(identity="SCPN-CONTROL/coordinator"), "REMANENTIA,CEO", "hello", as_project=True
    )
    assert argv == ["send", "--name", "SCPN-CONTROL", "--target", "REMANENTIA,CEO", "hello"]


def test_ask_argv_waits_and_requires_recipient_by_default() -> None:
    argv = ergonomics.ask_argv(
        _ident(identity="SCPN-CONTROL/codex-1"),
        "SCPN-CONTROL/tester",
        "status?",
        wait_seconds=15.0,
    )
    assert argv == [
        "send",
        "--name",
        "SCPN-CONTROL/codex-1",
        "--target",
        "SCPN-CONTROL/tester",
        "--wait-seconds",
        "15",
        "--require-recipient",
        "status?",
    ]


def test_say_argv_explicit_passthrough_name_replaces_the_sender() -> None:
    # One --name in the final argv, the explicit one — the ambient
    # sender must not ride along and rely on argparse last-wins ordering.
    argv = say_argv(
        _ident(project="user", identity="user/terminal-14753"),
        "CEO",
        "hello",
        extra=["--name", "SYNAPSE-CHANNEL"],
    )
    assert argv.count("--name") == 1
    assert "user/terminal-14753" not in argv
    assert argv == ["send", "--target", "CEO", "--name", "SYNAPSE-CHANNEL", "hello"]


def test_ask_argv_explicit_passthrough_name_replaces_the_sender() -> None:
    argv = ask_argv(
        _ident(project="user", identity="user/terminal-14753"),
        "CEO",
        "ready?",
        extra=["--name", "SYNAPSE-CHANNEL"],
    )
    assert argv.count("--name") == 1
    assert "user/terminal-14753" not in argv


def test_ask_argv_can_skip_recipient_requirement_and_keep_extra() -> None:
    argv = ergonomics.ask_argv(
        _ident(identity="SCPN-CONTROL/codex-1"),
        "all",
        "status?",
        wait_seconds=2.5,
        require_recipient=False,
        extra=["--receipt-timeout", "1"],
    )
    assert "--require-recipient" not in argv
    assert argv[-3:] == ["--receipt-timeout", "1", "status?"]


def test_inbox_argv_is_exact_identity_scoped_and_cursored() -> None:
    argv = inbox_argv(
        _ident(project="user", identity="user/terminal-23696"),
        feed="/h/feed.ndjson",
        cursor="/h/user__terminal-23696.cursor",
    )
    assert argv == [
        "relay",
        "/h/feed.ndjson",
        "--for",
        "user/terminal-23696",
        "--cursor",
        "/h/user__terminal-23696.cursor",
    ]


def test_board_argv() -> None:
    assert board_argv(_ident()) == ["board", "--name", "SCPN-CONTROL"]


def test_who_argv_uses_identity_as_the_subject() -> None:
    assert who_argv(_ident(identity="SCPN-CONTROL/codex-1"), extra=["--me"]) == [
        "who",
        "--name",
        "SCPN-CONTROL/codex-1",
        "--me",
    ]


def test_name_lines_reports_plausible_and_implausible() -> None:
    ok = name_lines(_ident())
    assert any("plausible: yes" in line for line in ok)
    bad = name_lines(Identity("anulum", "anulum", "cwd", plausible=False))
    assert any("accidental" in line for line in bad)


# --- cwd basename + syn home -------------------------------------------------


def test_cwd_basename_uses_git_toplevel() -> None:
    assert ergonomics.cwd_basename(runner=lambda cmd: "/work/MyRepo") == "MyRepo"


def test_cwd_basename_falls_back_to_cwd_when_git_blank(tmp_path: Path) -> None:
    old_cwd = Path.cwd()
    try:
        os.chdir(tmp_path)
        assert ergonomics.cwd_basename(runner=lambda cmd: "") == tmp_path.name
    finally:
        os.chdir(old_cwd)


@pytest.mark.parametrize("error", [OSError("no git"), process_launch.TimeoutExpired("git", 2)])
def test_cwd_basename_falls_back_when_git_errors(tmp_path: Path, error: Exception) -> None:
    """An unavailable or timed-out probe uses the same directory fallback."""

    def boom(cmd: Sequence[str]) -> str:
        assert list(cmd) == ["git", "rev-parse", "--show-toplevel"]
        raise error

    old_cwd = Path.cwd()
    try:
        os.chdir(tmp_path)
        assert ergonomics.cwd_basename(runner=boom) == tmp_path.name
    finally:
        os.chdir(old_cwd)


def test_cwd_basename_default_runner_resolves_git_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The public identity diagnostic resolves a non-ASCII Git root from a subdirectory."""
    repository = git_repo(tmp_path / "Research Δ")
    nested = repository / "subdir"
    nested.mkdir()
    monkeypatch.chdir(nested)

    assert ergonomics.cwd_basename() == repository.name
    assert ergonomics.main(["name"], env={"HOME": str(tmp_path)}) == 0
    assert capsys.readouterr().out.splitlines()[:2] == [
        "project:  Research Δ",
        "identity: Research Δ",
    ]


def test_syn_home_prefers_override() -> None:
    assert ergonomics._syn_home({"SYN_HOME": "/custom/syn"}) == Path("/custom/syn")


def test_syn_home_defaults_under_home() -> None:
    assert ergonomics._syn_home({"HOME": "/home/u"}) == Path("/home/u/synapse")


# --- the `syn` dispatcher ----------------------------------------------------


class CapturedCalls(list[list[str]]):
    """Collected CLI dispatches for ergonomics tests."""

    def dispatch(self, argv: Sequence[str] | None = None) -> int:
        """Record an argv vector and report success."""
        self.append(list(argv or []))
        return 0


@pytest.fixture
def captured_cli() -> CapturedCalls:
    return CapturedCalls()


def _dispatch(captured_cli: CapturedCalls) -> ergonomics.CliDispatcher:
    return captured_cli.dispatch


def test_main_without_a_verb_prints_help_and_returns_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert ergonomics.main([]) == 2
    assert "syn" in capsys.readouterr().out


def test_main_name_prints_identity_without_calling_the_cli(
    captured_cli: CapturedCalls, capsys: pytest.CaptureFixture[str]
) -> None:
    assert ergonomics.main(["name"], env={"HOME": "/home/u"}, cwd_basename="SYNAPSE-CHANNEL") == 0
    assert "project:  SYNAPSE-CHANNEL" in capsys.readouterr().out
    assert captured_cli == []  # name never reaches the package CLI


def test_main_arm_builds_a_directed_only_waiter(captured_cli: CapturedCalls) -> None:
    assert (
        ergonomics.main(
            ["arm"],
            env={"HOME": "/home/u"},
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    assert captured_cli[0] == [
        "arm",
        "--name",
        "SYNAPSE-CHANNEL-rx",
        "--for",
        "SYNAPSE-CHANNEL",
        "--directed-only",
    ]


def test_main_arm_explicit_name_under_ambient_env_binds_only_the_explicit_seat(
    captured_cli: CapturedCalls,
) -> None:
    # End-to-end at the alias front door: a seat peeling off a shared
    # ambient identity with an explicit --name must not stay bound to it.
    rc = ergonomics.main(
        ["arm", "--name", "quantum/claude-7f3a"],
        env={
            "HOME": "/home/u",
            "SYN_PROJECT": "user",
            "SYN_IDENTITY": "user/terminal-14753",
        },
        cwd_basename="anulum",
        dispatcher=_dispatch(captured_cli),
    )
    assert rc == 0
    dispatched = captured_cli[0]
    assert "user/terminal-14753" not in dispatched
    assert "user/terminal-14753-rx" not in dispatched
    assert dispatched[-2:] == ["--name", "quantum/claude-7f3a"]


def test_main_arm_broadcasts_and_passthrough(captured_cli: CapturedCalls) -> None:
    assert (
        ergonomics.main(
            ["arm", "--broadcasts", "--timeout", "5"],
            env={"HOME": "/home/u"},
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    argv = captured_cli[0]
    assert "--directed-only" not in argv
    assert argv[-2:] == ["--timeout", "5"]


def test_main_say_routes_target_and_message(captured_cli: CapturedCalls) -> None:
    assert (
        ergonomics.main(
            ["say", "CEO", "ack"],
            env={"HOME": "/home/u"},
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    assert captured_cli[0] == ["send", "--name", "SYNAPSE-CHANNEL", "--target", "CEO", "ack"]


def test_main_say_uses_syn_identity_for_exact_replies(captured_cli: CapturedCalls) -> None:
    assert (
        ergonomics.main(
            ["say", "CEO", "ack"],
            env={
                "HOME": "/home/u",
                "SYN_PROJECT": "SYNAPSE-CHANNEL",
                "SYN_IDENTITY": "SYNAPSE-CHANNEL/coordinator",
            },
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    assert captured_cli[0] == [
        "send",
        "--name",
        "SYNAPSE-CHANNEL/coordinator",
        "--target",
        "CEO",
        "ack",
    ]


def test_main_say_as_project_keeps_shared_project_sender(captured_cli: CapturedCalls) -> None:
    assert (
        ergonomics.main(
            ["say", "--as-project", "CEO", "ack"],
            env={
                "HOME": "/home/u",
                "SYN_PROJECT": "SYNAPSE-CHANNEL",
                "SYN_IDENTITY": "SYNAPSE-CHANNEL/coordinator",
            },
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    assert captured_cli[0] == ["send", "--name", "SYNAPSE-CHANNEL", "--target", "CEO", "ack"]


def test_main_say_without_a_message_is_a_usage_error(
    captured_cli: CapturedCalls, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        ergonomics.main(
            ["say", "CEO"],
            env={"HOME": "/home/u"},
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 2
    )
    assert "usage" in capsys.readouterr().err
    assert captured_cli == []


def test_main_say_as_project_without_target_and_message_is_a_usage_error(
    captured_cli: CapturedCalls, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        ergonomics.main(
            ["say", "--as-project", "CEO"],
            env={"HOME": "/home/u"},
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 2
    )
    assert "usage" in capsys.readouterr().err
    assert captured_cli == []


def test_main_say_refuses_a_flag_where_the_target_belongs(
    captured_cli: CapturedCalls, capsys: pytest.CaptureFixture[str]
) -> None:
    # `syn-say --name X CEO msg` used to swallow `--name` as the target and
    # explode later inside `synapse send` with an unrelated parse error. The
    # refusal must be loud, local, and point at the identity flags instead.
    assert (
        ergonomics.main(
            ["say", "--name", "SYNAPSE-CHANNEL/claude-a7c2", "CEO", "ack"],
            env={"HOME": "/home/u"},
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 2
    )
    err = capsys.readouterr().err
    assert "usage" in err
    assert "--project" in err
    assert "AFTER the message" in err
    assert captured_cli == []


def test_main_say_passes_trailing_package_flags_through_after_the_message(
    captured_cli: CapturedCalls,
) -> None:
    # The convention the refusal advertises: package flags written AFTER the
    # message on the syn command line reach the underlying send (say_argv
    # slots them before the positional message so argparse reads them as
    # options; an explicit trailing --name then wins by argparse last-wins).
    assert (
        ergonomics.main(
            ["say", "CEO", "ack", "--priority"],
            env={"HOME": "/home/u"},
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    assert captured_cli[0] == [
        "send",
        "--name",
        "SYNAPSE-CHANNEL",
        "--target",
        "CEO",
        "--priority",
        "ack",
    ]


def test_main_ask_routes_target_message_wait_and_receipt(captured_cli: CapturedCalls) -> None:
    assert (
        ergonomics.main(
            ["ask", "--wait", "15", "CEO", "status?"],
            env={
                "HOME": "/home/u",
                "SYN_PROJECT": "SYNAPSE-CHANNEL",
                "SYN_IDENTITY": "SYNAPSE-CHANNEL/codex-1",
            },
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    assert captured_cli[0] == [
        "send",
        "--name",
        "SYNAPSE-CHANNEL/codex-1",
        "--target",
        "CEO",
        "--wait-seconds",
        "15",
        "--require-recipient",
        "status?",
    ]


def test_main_ask_can_disable_recipient_requirement(captured_cli: CapturedCalls) -> None:
    assert (
        ergonomics.main(
            ["ask", "--no-require-recipient", "all", "status?"],
            env={
                "HOME": "/home/u",
                "SYN_PROJECT": "SYNAPSE-CHANNEL",
                "SYN_IDENTITY": "SYNAPSE-CHANNEL/codex-1",
            },
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    assert "--require-recipient" not in captured_cli[0]
    assert captured_cli[0][-1] == "status?"


def test_main_ask_keeps_extra_send_options(captured_cli: CapturedCalls) -> None:
    assert (
        ergonomics.main(
            ["ask", "--receipt-timeout", "1", "CEO", "status?", "--priority"],
            env={
                "HOME": "/home/u",
                "SYN_PROJECT": "SYNAPSE-CHANNEL",
                "SYN_IDENTITY": "SYNAPSE-CHANNEL/codex-1",
            },
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    assert captured_cli[0] == [
        "send",
        "--name",
        "SYNAPSE-CHANNEL/codex-1",
        "--target",
        "CEO",
        "--wait-seconds",
        "30",
        "--require-recipient",
        "--receipt-timeout",
        "1",
        "--priority",
        "status?",
    ]


def test_main_ask_keeps_extra_flag_without_value(captured_cli: CapturedCalls) -> None:
    assert (
        ergonomics.main(
            ["ask", "--priority", "--receipt-timeout", "1", "CEO", "status?"],
            env={
                "HOME": "/home/u",
                "SYN_PROJECT": "SYNAPSE-CHANNEL",
                "SYN_IDENTITY": "SYNAPSE-CHANNEL/codex-1",
            },
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    assert captured_cli[0][-4:] == ["--priority", "--receipt-timeout", "1", "status?"]


def test_main_ask_wait_without_seconds_is_a_usage_error(
    captured_cli: CapturedCalls, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        ergonomics.main(
            ["ask", "--wait"],
            env={"HOME": "/home/u"},
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 2
    )
    assert "usage" in capsys.readouterr().err
    assert captured_cli == []


def test_main_ask_wait_needs_number(
    captured_cli: CapturedCalls, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        ergonomics.main(
            ["ask", "--wait", "soon", "CEO", "status?"],
            env={"HOME": "/home/u"},
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 2
    )
    assert "--wait needs a number" in capsys.readouterr().err
    assert captured_cli == []


def test_main_ask_without_a_message_is_a_usage_error(
    captured_cli: CapturedCalls, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        ergonomics.main(
            ["ask", "CEO"],
            env={"HOME": "/home/u"},
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 2
    )
    assert "usage" in capsys.readouterr().err
    assert captured_cli == []


def test_main_inbox_is_exact_identity_scoped(captured_cli: CapturedCalls) -> None:
    assert (
        ergonomics.main(
            ["inbox"],
            env={"HOME": "/home/u"},
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    # HOME is joined with pathlib, so the spelling follows the platform.
    home = Path("/home/u") / "synapse"
    assert captured_cli[0] == [
        "relay",
        str(home / "feed.ndjson"),
        "--for",
        "SYNAPSE-CHANNEL",
        "--cursor",
        str(home / "SYNAPSE-CHANNEL.cursor"),
    ]


def test_main_board(captured_cli: CapturedCalls) -> None:
    assert (
        ergonomics.main(
            ["board"],
            env={"HOME": "/home/u"},
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    assert captured_cli[0] == ["board", "--name", "SYNAPSE-CHANNEL"]


def test_main_who_me_uses_resolved_identity(captured_cli: CapturedCalls) -> None:
    assert (
        ergonomics.main(
            ["who", "--me"],
            env={
                "HOME": "/home/u",
                "SYN_PROJECT": "SYNAPSE-CHANNEL",
                "SYN_IDENTITY": "SYNAPSE-CHANNEL/codex-1",
            },
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    assert captured_cli[0] == ["who", "--name", "SYNAPSE-CHANNEL/codex-1", "--me"]


def test_main_reap_uses_resolved_identity() -> None:
    seen: list[tuple[Identity, list[str]]] = []

    def reap_runner(identity: Identity, rest: Sequence[str]) -> int:
        seen.append((identity, list(rest)))
        return 0

    assert (
        ergonomics.main(
            ["reap", "--pid", "1234"],
            env={
                "HOME": "/home/u",
                "SYN_PROJECT": "SYNAPSE-CHANNEL",
                "SYN_IDENTITY": "SYNAPSE-CHANNEL/codex-1",
            },
            cwd_basename="SYNAPSE-CHANNEL",
            reap_runner=reap_runner,
        )
        == 0
    )
    assert seen == [
        (
            Identity(
                project="SYNAPSE-CHANNEL",
                identity="SYNAPSE-CHANNEL/codex-1",
                source="env",
                plausible=True,
            ),
            ["--pid", "1234"],
        )
    ]


def test_main_locks_uses_resolved_identity() -> None:
    seen: list[tuple[Identity, list[str]]] = []

    def locks_runner(identity: Identity, rest: Sequence[str]) -> int:
        seen.append((identity, list(rest)))
        return 0

    assert (
        ergonomics.main(
            ["locks", "--all"],
            env={
                "HOME": "/home/u",
                "SYN_PROJECT": "SYNAPSE-CHANNEL",
                "SYN_IDENTITY": "SYNAPSE-CHANNEL/codex-1",
            },
            cwd_basename="SYNAPSE-CHANNEL",
            locks_runner=locks_runner,
        )
        == 0
    )
    assert seen == [
        (
            Identity(
                project="SYNAPSE-CHANNEL",
                identity="SYNAPSE-CHANNEL/codex-1",
                source="env",
                plausible=True,
            ),
            ["--all"],
        )
    ]


def test_main_ack_uses_resolved_identity() -> None:
    seen: list[tuple[Identity, list[str]]] = []

    def ack_runner(identity: Identity, rest: Sequence[str]) -> int:
        seen.append((identity, list(rest)))
        return 0

    assert (
        ergonomics.main(
            ["ack", "BUILD", "--evidence", "pytest"],
            env={
                "HOME": "/home/u",
                "SYN_PROJECT": "SYNAPSE-CHANNEL",
                "SYN_IDENTITY": "SYNAPSE-CHANNEL/codex-1",
            },
            cwd_basename="SYNAPSE-CHANNEL",
            ack_runner=ack_runner,
        )
        == 0
    )
    assert seen == [
        (
            Identity(
                project="SYNAPSE-CHANNEL",
                identity="SYNAPSE-CHANNEL/codex-1",
                source="env",
                plausible=True,
            ),
            ["BUILD", "--evidence", "pytest"],
        )
    ]


def test_main_ack_default_runner_dispatches_ack_module(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[Identity, list[str]]] = []

    def ack_main(identity: Identity, rest: Sequence[str] | None = None) -> int:
        seen.append((identity, list(rest or [])))
        return 0

    monkeypatch.setattr(ack_module, "main", ack_main)

    assert (
        ergonomics.main(
            ["ack", "BUILD", "--evidence", "pytest"],
            env={
                "HOME": "/home/u",
                "SYN_PROJECT": "SYNAPSE-CHANNEL",
                "SYN_IDENTITY": "SYNAPSE-CHANNEL/codex-1",
            },
            cwd_basename="SYNAPSE-CHANNEL",
        )
        == 0
    )
    assert seen == [
        (
            Identity(
                project="SYNAPSE-CHANNEL",
                identity="SYNAPSE-CHANNEL/codex-1",
                source="env",
                plausible=True,
            ),
            ["BUILD", "--evidence", "pytest"],
        )
    ]


def test_main_commit_uses_resolved_identity() -> None:
    seen: list[tuple[Identity, list[str]]] = []

    def commit_runner(identity: Identity, rest: Sequence[str]) -> int:
        seen.append((identity, list(rest)))
        return 0

    assert (
        ergonomics.main(
            ["commit", "README.md", "-m", "docs"],
            env={
                "HOME": "/home/u",
                "SYN_PROJECT": "SYNAPSE-CHANNEL",
                "SYN_IDENTITY": "SYNAPSE-CHANNEL/codex-1",
            },
            cwd_basename="SYNAPSE-CHANNEL",
            commit_runner=commit_runner,
        )
        == 0
    )
    assert seen == [
        (
            Identity(
                project="SYNAPSE-CHANNEL",
                identity="SYNAPSE-CHANNEL/codex-1",
                source="env",
                plausible=True,
            ),
            ["README.md", "-m", "docs"],
        )
    ]


def test_main_warns_on_an_implausible_identity(capsys: pytest.CaptureFixture[str]) -> None:
    def dispatch(argv: list[str] | None = None) -> int:
        return 0

    ergonomics.main(
        ["arm"],
        env={"HOME": "/home/anulum"},
        cwd_basename="anulum",
        dispatcher=dispatch,
    )
    assert "looks accidental" in capsys.readouterr().err


# --- alias entry points ------------------------------------------------------


def test_aliases_dispatch_to_their_verb() -> None:
    seen: list[list[str]] = []

    def dispatch(argv: Sequence[str]) -> int:
        seen.append(list(argv or []))
        return 0

    assert ergonomics.alias_arm(["--timeout", "5"], dispatcher=dispatch) == 0
    assert ergonomics.alias_say(["CEO", "hi"], dispatcher=dispatch) == 0
    assert ergonomics.alias_ask(["CEO", "status?"], dispatcher=dispatch) == 0
    assert ergonomics.alias_name([], dispatcher=dispatch) == 0
    assert ergonomics.alias_inbox([], dispatcher=dispatch) == 0
    assert ergonomics.alias_board([], dispatcher=dispatch) == 0
    assert ergonomics.alias_reap(["--pid", "1234"], dispatcher=dispatch) == 0
    assert ergonomics.alias_locks(["--all"], dispatcher=dispatch) == 0
    assert ergonomics.alias_ack(["BUILD", "--evidence", "pytest"], dispatcher=dispatch) == 0
    assert ergonomics.alias_commit(["README.md", "-m", "docs"], dispatcher=dispatch) == 0
    assert seen == [
        ["arm", "--timeout", "5", "--max-wakes", "1", "--mailbox"],
        ["say", "CEO", "hi"],
        ["ask", "CEO", "status?"],
        ["name"],
        ["inbox"],
        ["board"],
        ["reap", "--pid", "1234"],
        ["locks", "--all"],
        ["ack", "BUILD", "--evidence", "pytest"],
        ["commit", "README.md", "-m", "docs"],
    ]


def test_alias_arm_defaults_to_a_single_wake() -> None:
    # syn-wait must exit on the first wake so the harness re-invokes the agent;
    # a bare arm re-arms forever and the wake never surfaces.
    seen: list[list[str]] = []

    def dispatch(argv: Sequence[str]) -> int:
        seen.append(list(argv or []))
        return 0

    assert ergonomics.alias_arm(["--directed-only"], dispatcher=dispatch) == 0
    assert seen == [["arm", "--directed-only", "--max-wakes", "1", "--mailbox"]]


def test_alias_arm_respects_an_explicit_max_wakes() -> None:
    # A caller who pins their own count keeps it; the default is not appended.
    seen: list[list[str]] = []

    def dispatch(argv: Sequence[str]) -> int:
        seen.append(list(argv or []))
        return 0

    assert ergonomics.alias_arm(["--max-wakes", "5"], dispatcher=dispatch) == 0
    assert seen == [["arm", "--max-wakes", "5", "--mailbox"]]


def test_alias_arm_respects_an_explicit_max_wakes_equals_form() -> None:
    # The ``--max-wakes=N`` spelling is honoured too, so no default is injected.
    seen: list[list[str]] = []

    def dispatch(argv: Sequence[str]) -> int:
        seen.append(list(argv or []))
        return 0

    assert ergonomics.alias_arm(["--max-wakes=3", "--directed-only"], dispatcher=dispatch) == 0
    assert seen == [["arm", "--max-wakes=3", "--directed-only", "--mailbox"]]


def test_alias_arm_defaults_to_mailbox() -> None:
    # syn-wait defaults to --mailbox so a waiter recovers directed messages that arrived
    # during a reconnect or re-arm gap; a bare arm leaves it off.
    seen: list[list[str]] = []

    def dispatch(argv: Sequence[str]) -> int:
        seen.append(list(argv or []))
        return 0

    assert ergonomics.alias_arm([], dispatcher=dispatch) == 0
    assert seen == [["arm", "--max-wakes", "1", "--mailbox"]]


def test_alias_arm_does_not_double_an_explicit_mailbox() -> None:
    seen: list[list[str]] = []

    def dispatch(argv: Sequence[str]) -> int:
        seen.append(list(argv or []))
        return 0

    assert ergonomics.alias_arm(["--mailbox"], dispatcher=dispatch) == 0
    assert seen == [["arm", "--mailbox", "--max-wakes", "1"]]


def test_alias_arm_honours_an_explicit_no_mailbox_opt_out() -> None:
    # A caller can opt a syn-wait waiter out of mailbox mode; the default is not injected.
    seen: list[list[str]] = []

    def dispatch(argv: Sequence[str]) -> int:
        seen.append(list(argv or []))
        return 0

    assert ergonomics.alias_arm(["--no-mailbox"], dispatcher=dispatch) == 0
    assert seen == [["arm", "--no-mailbox", "--max-wakes", "1"]]


def test_syn_ask_is_packaged_and_documented() -> None:

    root = Path(__file__).resolve().parents[1]
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = pyproject["project"]["scripts"]
    readme = (root / "README.md").read_text(encoding="utf-8")
    cli_docs = (root / "docs" / "cli.md").read_text(encoding="utf-8")
    recipes = (root / "docs" / "recipes.md").read_text(encoding="utf-8")

    assert scripts["syn-ask"] == "synapse_channel.ergonomics:alias_ask"
    assert 'syn ask CEO "status?"' in readme
    assert "syn ask <target> <message>" in cli_docs
    assert 'syn ask test-dev "status?"' in recipes


# --- multi-identity inbox (--as / $SYN_ALIASES) --------------------------------------


def test_split_as_names_reads_flags_in_both_forms() -> None:
    names = ergonomics.split_as_names(
        ["--as", "SYNAPSE-CHANNEL/coordinator", "--as=OTHER", "noise"], env={}
    )
    assert names == ["SYNAPSE-CHANNEL/coordinator", "OTHER"]


def test_split_as_names_falls_back_to_the_env_aliases() -> None:
    names = ergonomics.split_as_names([], env={"SYN_ALIASES": "A/coord, B ,, "})
    assert names == ["A/coord", "B"]


def test_explicit_as_flags_beat_the_env_aliases() -> None:
    names = ergonomics.split_as_names(["--as", "X"], env={"SYN_ALIASES": "A,B"})
    assert names == ["X"]


def test_split_as_names_drops_blanks_and_dangling_flag() -> None:
    assert ergonomics.split_as_names(["--as"], env={}) == []
    assert ergonomics.split_as_names(["--as", "  "], env={}) == []


def test_aliased_inbox_argv_scopes_projects_and_exact_names(tmp_path: Path) -> None:
    project = ergonomics.aliased_inbox_argv("ACME", feed="/h/feed.ndjson", home=tmp_path)
    assert project == [
        "relay",
        "/h/feed.ndjson",
        "--project",
        "ACME",
        "--cursor",
        str(tmp_path / "ACME.cursor"),
    ]

    exact = ergonomics.aliased_inbox_argv("ACME/coordinator", feed="/h/feed.ndjson", home=tmp_path)
    assert exact == [
        "relay",
        "/h/feed.ndjson",
        "--for",
        "ACME/coordinator",
        "--cursor",
        str(tmp_path / "ACME__coordinator.cursor"),
    ]


def test_main_inbox_drains_every_as_identity_under_its_own_cursor(
    captured_cli: CapturedCalls, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        ergonomics.main(
            ["inbox", "--as", "SYNAPSE-CHANNEL/coordinator", "--as", "ACME"],
            env={"HOME": "/home/u"},
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    assert len(captured_cli) == 3
    home = Path("/home/u") / "synapse"
    assert captured_cli[0][:4] == [
        "relay",
        str(home / "feed.ndjson"),
        "--for",
        "SYNAPSE-CHANNEL",
    ]
    assert captured_cli[1] == [
        "relay",
        str(home / "feed.ndjson"),
        "--for",
        "SYNAPSE-CHANNEL/coordinator",
        "--cursor",
        str(home / "SYNAPSE-CHANNEL__coordinator.cursor"),
    ]
    assert captured_cli[2][2:4] == ["--project", "ACME"]
    out = capsys.readouterr().out
    assert "--- inbox as SYNAPSE-CHANNEL/coordinator ---" in out
    assert "--- inbox as ACME ---" in out


def test_main_inbox_env_aliases_apply_without_flags(captured_cli: CapturedCalls) -> None:
    assert (
        ergonomics.main(
            ["inbox"],
            env={"HOME": "/home/u", "SYN_ALIASES": "SYNAPSE-CHANNEL/coordinator"},
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    assert len(captured_cli) == 2
    assert captured_cli[1][2:4] == ["--for", "SYNAPSE-CHANNEL/coordinator"]


# --- ambient SYN_IDENTITY is never a silent source (env-never-silent) ---


def test_poisoned_shell_with_plausible_cwd_proceeds_locally_and_says_so(
    captured_cli: CapturedCalls, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unqualified verb in a poisoned shell acts as the local identity, out loud."""
    assert (
        ergonomics.main(
            ["say", "CEO", "ack"],
            env={"HOME": "/home/u", "SYN_IDENTITY": "user/terminal-14753"},
            cwd_basename="SYNAPSE-CHANNEL",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    assert captured_cli[0][1:3] == ["--name", "SYNAPSE-CHANNEL"]  # local, not borrowed
    err = capsys.readouterr().err
    assert "ignoring ambient SYN_IDENTITY=user/terminal-14753" in err


def test_poisoned_shell_with_an_accidental_fallback_refuses(
    captured_cli: CapturedCalls, capsys: pytest.CaptureFixture[str]
) -> None:
    """Nothing trustworthy to act as: foreign ambient plus accidental cwd refuses."""
    assert (
        ergonomics.main(
            ["say", "CEO", "ack"],
            env={"HOME": "/home/u", "SYN_IDENTITY": "user/terminal-14753"},
            cwd_basename="tmp",
            dispatcher=_dispatch(captured_cli),
        )
        == 2
    )
    assert captured_cli == []  # the verb never reaches the package CLI
    err = capsys.readouterr().err
    assert "REFUSED" in err
    assert "user/terminal-14753" in err


def test_foreign_identity_over_the_contested_user_project_refuses(
    captured_cli: CapturedCalls, capsys: pytest.CaptureFixture[str]
) -> None:
    """A foreign SYN_IDENTITY atop the contested SYN_PROJECT=user refuses.

    The shell keeps ambient ``SYN_PROJECT=user`` while a command prefixes a real
    seat's ``SYN_IDENTITY``. The disagreeing identity is dropped, and because the
    ``user`` fallback is now implausible the verb refuses rather than sending as
    the shared ``user`` name — the misattribution that corrupted a directed
    release verdict's provenance.
    """
    assert (
        ergonomics.main(
            ["say", "CEO", "release APPROVE"],
            env={
                "HOME": "/home/u",
                "SYN_PROJECT": "user",
                "SYN_IDENTITY": "SCPN-CONTROL/claude-c8f7",
            },
            cwd_basename="anulum",
            dispatcher=_dispatch(captured_cli),
        )
        == 2
    )
    assert captured_cli == []  # the message never goes out as "user"
    err = capsys.readouterr().err
    assert "REFUSED" in err
    assert "SCPN-CONTROL/claude-c8f7" in err


def test_syn_name_reports_the_ignored_ambient_identity(
    captured_cli: CapturedCalls, capsys: pytest.CaptureFixture[str]
) -> None:
    """The diagnostic verb never refuses and names the dropped ambient identity."""
    assert (
        ergonomics.main(
            ["name"],
            env={"HOME": "/home/u", "SYN_IDENTITY": "user/terminal-14753"},
            cwd_basename="tmp",
            dispatcher=_dispatch(captured_cli),
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "ambient:" in out
    assert "user/terminal-14753" in out
    assert "NOT honoured" in out


async def test_poisoned_shell_says_as_the_local_identity_against_a_live_hub() -> None:
    """Live proof: the production say path never borrows the ambient identity.

    A real hub runs, a real observer socket listens, and the full ``syn say``
    production path (ergonomics dispatch into the package CLI, real WebSocket
    send) executes in a shell whose environment carries a foreign
    ``SYN_IDENTITY``. The message that reaches the hub must be authored by the
    LOCAL project identity, never by the borrowed name.
    """
    import asyncio
    import functools

    from websockets.asyncio.client import connect

    from hub_e2e_helpers import read_json, read_until_type, running_hub, send_json
    from synapse_channel.core.hub import SynapseHub

    async with running_hub(SynapseHub(hub_id="syn-pa")) as (_, uri):
        async with connect(uri) as observer:
            await read_json(observer)  # welcome
            await send_json(observer, sender="OBSERVER", type="heartbeat")

            loop = asyncio.get_event_loop()
            exit_code = await loop.run_in_executor(
                None,
                functools.partial(
                    ergonomics.main,
                    ["say", "all", "pa-proof", "--uri", uri],
                    env={"HOME": "/home/u", "SYN_IDENTITY": "user/terminal-14753"},
                    cwd_basename="PROJ-LOCAL",
                ),
            )
            assert exit_code == 0

            chat = await read_until_type(observer, "chat")
            assert chat["payload"] == "pa-proof"
            assert chat["sender"] == "PROJ-LOCAL"
            assert chat["sender"] != "user/terminal-14753"


def test_module_entry_exits_when_no_verb_is_given(monkeypatch: pytest.MonkeyPatch) -> None:
    """Running the module as a program without a verb exits with the help status."""
    import importlib.util
    import sys

    monkeypatch.setattr(sys, "argv", ["syn"])
    spec = importlib.util.spec_from_file_location("__main__", ergonomics.__file__)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with pytest.raises(SystemExit) as caught:
        spec.loader.exec_module(module)
    assert caught.value.code == 2
