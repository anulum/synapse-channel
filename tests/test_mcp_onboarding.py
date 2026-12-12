# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — MCP onboarding identity and entry-point tests

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from synapse_channel import cli, cli_mcp, ergonomics
from synapse_channel.mcp.onboarding import (
    McpIdentityResolution,
    resolve_mcp_identity,
    suffixed_seat_identity,
)


def test_explicit_name_beats_poisoned_ambient_identity() -> None:
    resolved = resolve_mcp_identity(
        "PROJ/codex",
        env={"SYN_PROJECT": "OTHER", "SYN_IDENTITY": "OTHER/foreign"},
    )

    assert resolved == McpIdentityResolution(
        name="PROJ/codex",
        project="PROJ",
        source="flag",
        note="explicit --name overrides ambient SYN_IDENTITY=OTHER/foreign",
    )


def test_explicit_name_without_ambient_state_has_no_warning() -> None:
    resolved = resolve_mcp_identity("PROJ/client", env={})

    assert resolved == McpIdentityResolution("PROJ/client", "PROJ", "flag")


def test_agreeing_environment_keeps_the_exact_client_identity() -> None:
    resolved = resolve_mcp_identity(
        None,
        env={"SYN_PROJECT": "PROJ", "SYN_IDENTITY": "PROJ/claude", "HOME": "/home/me"},
        cwd_basename="OTHER",
        home_basename="me",
    )

    assert resolved == McpIdentityResolution("PROJ/claude", "PROJ", "env")


def test_project_or_cwd_fallback_gets_a_stable_mcp_subidentity() -> None:
    from_project = resolve_mcp_identity(
        None,
        env={"SYN_PROJECT": "PROJ", "HOME": "/home/me"},
        cwd_basename="OTHER",
        home_basename="me",
    )
    from_cwd = resolve_mcp_identity(
        None,
        env={"HOME": "/home/me"},
        cwd_basename="REPO",
        home_basename="me",
    )

    assert from_project == McpIdentityResolution("PROJ/mcp", "PROJ", "env")
    assert from_cwd == McpIdentityResolution("REPO/mcp", "REPO", "cwd")


def test_unpaired_ambient_identity_is_ignored_visibly() -> None:
    resolved = resolve_mcp_identity(
        None,
        env={"SYN_IDENTITY": "FOREIGN/seat", "HOME": "/home/me"},
        cwd_basename="REPO",
        home_basename="me",
    )

    assert resolved.name == "REPO/mcp"
    assert "ignored ambient SYN_IDENTITY=FOREIGN/seat" in resolved.note


def test_blank_or_implausible_identity_is_refused() -> None:
    with pytest.raises(ValueError, match="must not be blank"):
        resolve_mcp_identity("  ", env={})
    with pytest.raises(ValueError, match="cannot derive a safe project identity"):
        resolve_mcp_identity(
            None,
            env={"HOME": "/home/anulum"},
            cwd_basename="anulum",
            home_basename="anulum",
        )


def test_lazy_cwd_resolution_uses_the_shared_git_aware_resolver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ergonomics, "cwd_basename", lambda: "GITROOT")

    resolved = resolve_mcp_identity(
        None,
        env={"HOME": "/home/me"},
        home_basename="me",
    )

    assert resolved.name == "GITROOT/mcp"


def test_dedicated_registry_entry_dispatches_to_synapse_mcp() -> None:
    calls: list[list[str] | None] = []

    def dispatch(argv: list[str] | None) -> int:
        calls.append(argv)
        return 7

    assert cli_mcp.main(["--name", "PROJ/client"], dispatcher=dispatch) == 7
    assert calls == [["mcp", "--name", "PROJ/client"]]


def test_dedicated_registry_entry_uses_process_arguments_and_live_dispatcher(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str] | None] = []

    def dispatch(argv: list[str] | None) -> int:
        calls.append(argv)
        return 8

    monkeypatch.setattr(cli, "main", dispatch)
    monkeypatch.setattr(sys, "argv", ["synapse-channel", "--name", "PROJ/client"])

    assert cli_mcp.main() == 8
    assert calls == [["mcp", "--name", "PROJ/client"]]


def test_cmd_refuses_an_unsafe_derived_identity(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("SYN_PROJECT", raising=False)
    monkeypatch.delenv("SYN_IDENTITY", raising=False)
    monkeypatch.setattr(ergonomics, "cwd_basename", lambda: "home")

    namespace = cli.build_parser().parse_args(["mcp"])

    assert cli_mcp._cmd_mcp(namespace) == 2
    assert "cannot derive a safe project identity" in capsys.readouterr().err


def test_cmd_reports_resolved_identity_only_on_stderr(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("SYN_IDENTITY", raising=False)

    async def stop(**kwargs: Any) -> int:
        assert kwargs["name"] == "PROJ/client"
        return 0

    monkeypatch.setattr(cli_mcp, "serve_stdio", stop)
    namespace = cli.build_parser().parse_args(
        [
            "mcp",
            "--uri",
            "ws://localhost:1",
            "--name",
            "PROJ/client",
            "--request-timeout",
            "1",
            "--ready-timeout",
            "1",
            "--role",
            "PROJ/reviewer",
            "--inbox-feed",
            str(tmp_path / "feed"),
            "--inbox-cursor",
            str(tmp_path / "cursor"),
        ]
    )

    assert cli_mcp._cmd_mcp(namespace) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "[PROJ/client] MCP bridge identity resolved from flag" in captured.err
    assert "note:" not in captured.err


def test_cmd_surfaces_an_ambient_identity_override_only_on_stderr(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    async def stop(**_: Any) -> int:
        return 0

    monkeypatch.setenv("SYN_IDENTITY", "OTHER/foreign")
    monkeypatch.setattr(cli_mcp, "serve_stdio", stop)
    namespace = cli.build_parser().parse_args(
        [
            "mcp",
            "--uri",
            "ws://localhost:1",
            "--name",
            "PROJ/client",
            "--request-timeout",
            "1",
            "--ready-timeout",
            "1",
        ]
    )

    assert cli_mcp._cmd_mcp(namespace) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "explicit --name overrides ambient SYN_IDENTITY=OTHER/foreign" in captured.err


_SEAT_ENV = {"SYN_PROJECT": "PROJ", "SYN_IDENTITY": "PROJ/terminal-7", "HOME": "/home/me"}


def _seat_identity(env: dict[str, str]) -> McpIdentityResolution:
    return resolve_mcp_identity(None, env=env, cwd_basename="OTHER", home_basename="me")


def test_name_suffix_derives_a_seat_specific_bridge_name() -> None:
    """An agreeing seat pair gives the bridge ``<SYN_IDENTITY>-<suffix>``."""
    resolved = suffixed_seat_identity(_seat_identity(_SEAT_ENV), "mcp", env=_SEAT_ENV)

    assert resolved == McpIdentityResolution(
        name="PROJ/terminal-7-mcp",
        project="PROJ",
        source="env",
        note="name derived from SYN_IDENTITY with suffix mcp",
    )


def test_two_seats_with_one_static_config_get_distinct_names() -> None:
    """The same configured suffix stays distinct across seats, unlike a static ``--name``."""
    other = {**_SEAT_ENV, "SYN_IDENTITY": "PROJ/terminal-8"}

    names = {
        suffixed_seat_identity(_seat_identity(env), "mcp", env=env).name
        for env in (_SEAT_ENV, other)
    }

    assert names == {"PROJ/terminal-7-mcp", "PROJ/terminal-8-mcp"}


@pytest.mark.parametrize(
    "suffix",
    ["", "MCP", "-mcp", "m/cp", "m cp", "m_cp", "a" * 33, "mcp\n"],
)
def test_name_suffix_refuses_a_malformed_suffix(suffix: str) -> None:
    """Only 1-32 lowercase letters, digits or ``-`` with a leading letter or digit pass."""
    with pytest.raises(ValueError, match="--name-suffix must be 1-32"):
        suffixed_seat_identity(_seat_identity(_SEAT_ENV), suffix, env=_SEAT_ENV)


def test_name_suffix_accepts_the_longest_suffix() -> None:
    """A 32-character suffix is the upper bound that still resolves."""
    resolved = suffixed_seat_identity(_seat_identity(_SEAT_ENV), "a" * 32, env=_SEAT_ENV)

    assert resolved.name == "PROJ/terminal-7-" + "a" * 32


@pytest.mark.parametrize(
    "env",
    [
        {"SYN_PROJECT": "PROJ", "HOME": "/home/me"},
        {"SYN_IDENTITY": "PROJ/terminal-7", "HOME": "/home/me"},
        {"SYN_PROJECT": "OTHER", "SYN_IDENTITY": "PROJ/terminal-7", "HOME": "/home/me"},
        {"SYN_PROJECT": "PROJ", "SYN_IDENTITY": "PROJ", "HOME": "/home/me"},
        {"HOME": "/home/me"},
    ],
)
def test_name_suffix_requires_an_agreeing_seat_pair(env: dict[str, str]) -> None:
    """A project alone, an unpaired identity or the git fallback never gets a suffix."""
    with pytest.raises(ValueError, match="requires an agreeing SYN_PROJECT and SYN_IDENTITY"):
        suffixed_seat_identity(_seat_identity(env), "mcp", env=env)


def test_name_suffix_refuses_a_flag_resolution() -> None:
    """An explicit ``--name`` resolution is never suffixed, even with an agreeing pair."""
    explicit = resolve_mcp_identity("PROJ/terminal-7", env=_SEAT_ENV)

    with pytest.raises(ValueError, match="requires an agreeing"):
        suffixed_seat_identity(explicit, "mcp", env=_SEAT_ENV)


def test_name_suffix_refuses_a_name_beyond_the_identity_limit() -> None:
    """A seat name near 256 characters cannot grow past the hub's identity limit."""
    seat = "PROJ/" + "t" * 250
    env = {**_SEAT_ENV, "SYN_IDENTITY": seat}

    with pytest.raises(ValueError, match="not a valid hub identity"):
        suffixed_seat_identity(_seat_identity(env), "mcp", env=env)


def test_name_suffix_reads_the_process_environment_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without ``env`` the suffix is derived from ``os.environ``."""
    for key, value in _SEAT_ENV.items():
        monkeypatch.setenv(key, value)

    resolved = suffixed_seat_identity(_seat_identity(_SEAT_ENV), "codex")

    assert resolved.name == "PROJ/terminal-7-codex"


def _real_mcp(args: list[str], *, seat: str | None = "PROJ/terminal-7") -> Any:
    """Run the public ``synapse mcp`` command as a real process with a seat pair or none."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("SYN_")}
    if seat is not None:
        env.update({"SYN_PROJECT": seat.split("/", 1)[0], "SYN_IDENTITY": seat})
    return subprocess.run(
        [sys.executable, "-m", "synapse_channel.cli", "mcp", *args],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_real_cli_derives_the_suffixed_seat_name_before_connecting() -> None:
    """The real command names the bridge ``<SYN_IDENTITY>-<suffix>`` and says so on stderr."""
    result = _real_mcp(
        ["--uri", os.environ["SYNAPSE_URI"], "--ready-timeout", "1", "--name-suffix", "codex"]
    )

    assert result.stdout == ""
    assert "[PROJ/terminal-7-codex] note: name derived from SYN_IDENTITY with suffix codex" in (
        result.stderr
    )
    assert "[PROJ/terminal-7-codex] MCP bridge identity resolved from env" in result.stderr


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["--name", "PROJ/x", "--name-suffix", "mcp"], "cannot be combined with --name"),
        (["--name", "", "--name-suffix", "mcp"], "cannot be combined with --name"),
        (
            ["--native-client", "claude", "--name-suffix", "mcp"],
            "cannot be combined with --name or --native-client",
        ),
        (["--name-suffix", "MCP"], "--name-suffix must be 1-32"),
        (
            ["--transport", "streamable-http", "--name-suffix", "mcp"],
            "--name-suffix requires stdio transport",
        ),
    ],
)
def test_real_cli_refuses_a_suffix_conflict_before_any_connection(
    args: list[str], message: str
) -> None:
    """Conflicting, blank-name, malformed or HTTPS suffix requests exit 2 from the real command."""
    result = _real_mcp(["--uri", os.environ["SYNAPSE_URI"], *args])

    assert result.returncode == 2
    assert result.stdout == ""
    assert message in result.stderr
    assert "MCP bridge identity resolved" not in result.stderr


def test_real_cli_refuses_a_suffix_without_an_agreeing_seat_pair() -> None:
    """Without a forwarded seat pair the real command refuses the suffix."""
    result = _real_mcp(["--uri", os.environ["SYNAPSE_URI"], "--name-suffix", "mcp"], seat=None)

    assert result.returncode == 2
    assert "requires an agreeing SYN_PROJECT and SYN_IDENTITY" in result.stderr


def test_parser_accepts_the_name_suffix_option() -> None:
    """The real top-level parser exposes ``--name-suffix`` on ``synapse mcp``."""
    args = cli.build_parser().parse_args(["mcp", "--name-suffix", "codex"])

    assert args.name_suffix == "codex"
    assert args.name is None
