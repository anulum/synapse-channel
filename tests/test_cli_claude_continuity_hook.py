# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — adapters claude-continuity-hook: exit 0 on every hook path, a read-only recipe
"""The command answers hooks with exit 0 even when misconfigured, and prints recipes read-only."""

from __future__ import annotations

import argparse
import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from synapse_channel import cli_claude_continuity_hook as cli
from synapse_channel.core import process_launch


def _parse(*argv: str) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command")
    cli.add_parser(commands)
    return parser.parse_args(["claude-continuity-hook", *argv])


def _options(tmp_path: Path, *extra: str) -> list[str]:
    checker = tmp_path / "check.py"
    checker.write_text("print('continuity: nothing due')\n", encoding="utf-8")
    return [
        "--checker",
        str(checker),
        "--seat",
        "SYNAPSE-CHANNEL/claude-f636",
        "--ledger",
        str(tmp_path / "TASK_LEDGER.md"),
        "--session-log-dir",
        str(tmp_path),
        "--coordination-root",
        str(tmp_path / ".coordination"),
        *extra,
    ]


def _launcher(status: int, stdout: str) -> Any:
    def launch(argv: list[str], **options: Any) -> process_launch.CompletedProcess[Any]:
        return process_launch.CompletedProcess(argv, status, stdout, "")

    return launch


def test_a_hook_run_prints_the_reply_and_exits_zero(tmp_path: Path) -> None:
    args = _parse(*_options(tmp_path, "--event", "stop"))
    out = io.StringIO()
    status = cli.run_hook(
        args, stdin=io.StringIO("{}"), stdout=out, launcher=_launcher(1, "continuity: 1 due\n")
    )
    assert status == 0
    assert json.loads(out.getvalue()) == {"decision": "block", "reason": "continuity: 1 due"}


def test_a_quiet_reply_prints_nothing(tmp_path: Path) -> None:
    out = io.StringIO()
    args = _parse(*_options(tmp_path, "--event", "stop"))
    assert cli.run_hook(args, stdin=io.StringIO("{}"), stdout=out, launcher=_launcher(0, "")) == 0
    assert out.getvalue() == ""


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--event", "nope"], "--event must be one of"),
        ([], "--event must be one of"),
        (["--event", "stop", "--seat", "no-group"], "is not GROUP/vendor-id"),
        (["--event", "stop", "--checker-timeout", "15"], "below 15 seconds"),
        (["--event", "stop", "--checker-timeout", "nan"], "finite"),
        (["--event", "stop", "--checker-timeout", "soon"], "could not convert"),
    ],
)
def test_a_misconfigured_hook_warns_and_still_exits_zero(
    tmp_path: Path, argv: list[str], message: str
) -> None:
    options = _options(tmp_path)
    if "--seat" in argv:
        options[options.index("--seat") + 1] = argv[argv.index("--seat") + 1]
        argv = [item for item in argv if item not in ("--seat", "no-group")]
    out = io.StringIO()
    status = cli.run_hook(_parse(*options, *argv), stdin=io.StringIO("{}"), stdout=out)
    assert status == 0
    warning = json.loads(out.getvalue())["systemMessage"]
    assert warning.startswith("Synapse continuity hook failed (never blocks): ")
    assert message in warning


def test_a_missing_option_is_named_in_the_warning() -> None:
    out = io.StringIO()
    assert cli.run_hook(_parse("--event", "stop"), stdin=io.StringIO("{}"), stdout=out) == 0
    assert "missing --checker, --seat, --ledger, --session-log-dir, --coordination-root" in (
        out.getvalue()
    )


def test_the_target_resolves_every_path_and_the_optional_hub(tmp_path: Path) -> None:
    target = cli.build_target(_parse(*_options(tmp_path, "--hub-db", "~/hub.db")))
    assert target.hub_db == Path("~/hub.db").expanduser().resolve()
    assert target.timeout == 12.0 and target.log_dir == tmp_path.resolve()
    assert cli.build_target(_parse(*_options(tmp_path))).hub_db is None


def test_print_config_renders_absolute_paths_for_all_four_events(tmp_path: Path) -> None:
    args = _parse(*_options(tmp_path, "--print-config", "--hub-db", str(tmp_path / "hub.db")))
    fragment = json.loads(cli.render_config(args, which=lambda name: f"/usr/bin/{name}"))
    stop = fragment["hooks"]["Stop"][0]["hooks"][0]
    assert stop["command"] == "/usr/bin/synapse"
    assert stop["args"][:4] == [
        "adapters",
        "claude-continuity-hook",
        "--checker",
        str(tmp_path / "check.py"),
    ]
    assert stop["args"][-4:] == ["--hub-db", str(tmp_path / "hub.db"), "--event", "stop"]
    assert "12" in stop["args"]
    assert list(fragment["hooks"]) == [
        "UserPromptSubmit",
        "SessionStart",
        "Stop",
        "PreCompact",
        "PostCompact",
    ]


@pytest.mark.parametrize(
    ("change", "which_result", "message"),
    [
        ({"--checker": "missing.py"}, "/usr/bin/synapse", "is not a file"),
        ({}, None, "cannot resolve Synapse executable 'synapse'"),
    ],
)
def test_print_config_refuses_a_missing_checker_or_executable(
    tmp_path: Path, change: dict[str, str], which_result: str | None, message: str
) -> None:
    options = _options(tmp_path, "--print-config")
    for flag, value in change.items():
        options[options.index(flag) + 1] = str(tmp_path / value)
    with pytest.raises(ValueError, match=message):
        cli.render_config(_parse(*options), which=lambda name: which_result)


def test_the_command_prints_the_recipe_or_answers_stdin(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    args = _parse(*_options(tmp_path, "--print-config", "--synapse-bin", sys.executable))
    assert args.func(args) == 0
    assert "PostCompact" in json.loads(capsys.readouterr().out)["hooks"]
    broken = _parse(*_options(tmp_path, "--print-config", "--synapse-bin", "no-such-synapse"))
    assert broken.func(broken) == 2
    assert "cannot resolve Synapse executable" in capsys.readouterr().err
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"stop_hook_active": true}'))
    hook_args = _parse(*_options(tmp_path, "--event", "stop"))
    assert hook_args.func(hook_args) == 0
    assert capsys.readouterr().out == ""


def test_the_command_is_registered_under_adapters() -> None:
    from synapse_channel.cli import build_parser

    args = build_parser().parse_args(["adapters", "claude-continuity-hook", "--event", "stop"])
    assert args.func is cli._cmd_claude_continuity_hook
