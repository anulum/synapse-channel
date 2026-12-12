# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for the session ledger's packaged snapshot timer
"""``synapse ledger install-timer``: the units it renders, writes and enables."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from invalid_arguments import invalid_arguments
from synapse_channel import cli_ledger
from synapse_channel.service_setup import install_ledger_timer
from synapse_channel.service_templates import (
    DRILL_OWNS,
    DRILL_SERVICE,
    DRILL_TIMER,
    DRILL_TIMER_OWNS,
    LEDGER_OWNS,
    LEDGER_SERVICE,
    LEDGER_TIMER,
    LEDGER_TIMER_OWNS,
    render_drill_service,
    render_drill_timer,
    render_ledger_service,
    render_ledger_timer,
)

SYN_BIN = "/opt/synapse/bin/synapse"


def _section(unit: str, name: str) -> list[str]:
    """Return the lines of one ``[name]`` section."""
    lines, inside = [], False
    for line in unit.splitlines():
        if line.startswith("["):
            inside = line == f"[{name}]"
        elif inside and line and not line.startswith("#"):
            lines.append(line)
    return lines


class Runner:
    """Answers systemctl with a fixed code; records what was run."""

    def __init__(self, failing: str | None = None) -> None:
        self.failing = failing
        self.calls: list[list[str]] = []

    def __call__(
        self,
        args: list[str],
        *,
        capture_output: bool = False,
        text: bool = False,
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        if self.failing and self.failing in args:
            return subprocess.CompletedProcess(args, 1, "", "Failed to connect to bus")
        return subprocess.CompletedProcess(args, 0, "", "")


# --- the units -----------------------------------------------------------------------------


def test_the_service_takes_one_snapshot_at_the_lowest_priority() -> None:
    unit = render_ledger_service(synapse_bin=SYN_BIN, tmux_bin="/usr/bin/tmux")
    assert unit.splitlines()[7] == f"# Owns: {LEDGER_OWNS}"
    assert _section(unit, "Service") == [
        "Type=oneshot",
        f"ExecStart={SYN_BIN} ledger snapshot --tmux-bin=/usr/bin/tmux",
        "Nice=19",
        "IOSchedulingClass=idle",
        "TimeoutStartSec=50",
        "NoNewPrivileges=yes",
    ]


def test_the_service_sees_the_real_tmp_and_proc() -> None:
    """A private /tmp or a hidden /proc would make every seat look ended."""
    unit = render_ledger_service(synapse_bin=SYN_BIN)
    for sandbox in ("PrivateTmp", "ProtectProc", "ProcSubset", "ProtectSystem", "Restart="):
        assert sandbox not in "\n".join(_section(unit, "Service")), sandbox
    assert "--tmux-bin=tmux" in unit


@pytest.mark.parametrize(
    ("synapse_bin", "tmux_bin"),
    [
        ("relative/synapse", "tmux"),
        ("-/bin/synapse", "tmux"),
        ("/bin/synapse", "tmux -L other"),
        ("/bin/synapse", "$TMUX_BIN"),
        ("/bin/synapse", ""),
    ],
)
def test_an_unsafe_executable_is_refused(synapse_bin: str, tmux_bin: str) -> None:
    with pytest.raises(ValueError):
        render_ledger_service(synapse_bin=synapse_bin, tmux_bin=tmux_bin)


def test_the_timer_starts_the_service_on_its_interval() -> None:
    unit = render_ledger_timer()
    assert unit.splitlines()[7] == f"# Owns: {LEDGER_TIMER_OWNS}"
    assert _section(unit, "Timer") == ["OnBootSec=2min", "OnUnitActiveSec=60s", "AccuracySec=5s"]
    assert _section(unit, "Install") == ["WantedBy=timers.target"]
    assert "OnUnitActiveSec=3600s" in render_ledger_timer(interval=3600)


@pytest.mark.parametrize("interval", [59, 3601, 0, -60, True, 60.0, "60"])
def test_an_interval_outside_the_range_is_refused(
    interval: object, pytestconfig: pytest.Config
) -> None:
    expected = () if isinstance(interval, int) else ("interval",)
    with pytest.raises(ValueError, match="from 60 to 3600"):
        with invalid_arguments(pytestconfig, "service_templates", *expected):
            render_ledger_timer(interval=cast(int, interval))


@pytest.mark.skipif(
    not sys.platform.startswith("linux") or shutil.which("systemd-analyze") is None,
    reason="systemd-analyze verifies units only where systemd is installed",
)
def test_systemd_accepts_both_units(tmp_path: Path) -> None:
    (tmp_path / LEDGER_SERVICE).write_text(
        render_ledger_service(synapse_bin=sys.executable), encoding="utf-8"
    )
    (tmp_path / LEDGER_TIMER).write_text(render_ledger_timer(), encoding="utf-8")
    (tmp_path / DRILL_SERVICE).write_text(
        render_drill_service(synapse_bin=sys.executable), encoding="utf-8"
    )
    (tmp_path / DRILL_TIMER).write_text(render_drill_timer(), encoding="utf-8")
    units = [
        str(tmp_path / name) for name in (LEDGER_SERVICE, LEDGER_TIMER, DRILL_SERVICE, DRILL_TIMER)
    ]
    checked = subprocess.run(
        ["systemd-analyze", "--user", "verify", *units],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert checked.returncode == 0, checked.stderr


def test_the_drill_runs_once_a_day_and_owns_everything_it_starts() -> None:
    service = render_drill_service(synapse_bin=SYN_BIN)
    assert service.splitlines()[7] == f"# Owns: {DRILL_OWNS}"
    assert _section(service, "Service") == [
        "Type=oneshot",
        f"ExecStart={SYN_BIN} ledger drill",
        "Nice=19",
        "IOSchedulingClass=idle",
        "TimeoutStartSec=900",
        "KillMode=control-group",
        "NoNewPrivileges=yes",
    ]
    timer = render_drill_timer()
    assert timer.splitlines()[7] == f"# Owns: {DRILL_TIMER_OWNS}"
    assert _section(timer, "Timer") == [
        "OnCalendar=daily",
        "RandomizedDelaySec=6h",
        "Persistent=true",
    ]
    with pytest.raises(ValueError):
        render_drill_service(synapse_bin="relative/synapse")


# --- installing them -----------------------------------------------------------------------


def test_without_start_both_units_are_written_and_the_commands_named(tmp_path: Path) -> None:
    runner = Runner()
    result = install_ledger_timer(synapse_bin=SYN_BIN, interval=120, home=tmp_path, runner=runner)
    unit_dir = tmp_path / ".config" / "systemd" / "user"
    assert result.ok
    assert sorted(path.name for path in unit_dir.iterdir()) == [LEDGER_SERVICE, LEDGER_TIMER]
    assert "OnUnitActiveSec=120s" in (unit_dir / LEDGER_TIMER).read_text(encoding="utf-8")
    assert result.lines[-2:] == (
        "run: systemctl --user daemon-reload",
        f"run: systemctl --user enable --now {LEDGER_TIMER}",
    )
    assert runner.calls == []


def test_with_start_the_timer_is_enabled(tmp_path: Path) -> None:
    runner = Runner()
    result = install_ledger_timer(synapse_bin=SYN_BIN, start=True, home=tmp_path, runner=runner)
    assert result.ok
    assert runner.calls == [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "--now", LEDGER_TIMER],
    ]
    assert result.lines[-1] == f"ok: systemctl --user enable --now {LEDGER_TIMER}"


def test_the_drill_is_installed_and_enabled_beside_the_snapshot(tmp_path: Path) -> None:
    runner = Runner()
    result = install_ledger_timer(
        synapse_bin=SYN_BIN, start=True, drill=True, home=tmp_path, runner=runner
    )
    unit_dir = tmp_path / ".config" / "systemd" / "user"
    assert result.ok
    assert sorted(path.name for path in unit_dir.iterdir()) == sorted(
        [LEDGER_SERVICE, LEDGER_TIMER, DRILL_SERVICE, DRILL_TIMER]
    )
    assert runner.calls[-1] == ["systemctl", "--user", "enable", "--now", LEDGER_TIMER, DRILL_TIMER]


def test_a_failed_systemctl_is_a_failure_and_stops(tmp_path: Path) -> None:
    runner = Runner(failing="daemon-reload")
    result = install_ledger_timer(synapse_bin=SYN_BIN, start=True, home=tmp_path, runner=runner)
    assert not result.ok
    assert result.lines[-1] == ("failed: systemctl --user daemon-reload — Failed to connect to bus")
    assert len(runner.calls) == 1  # the timer is never enabled after a failed reload


def test_an_invalid_interval_writes_nothing(tmp_path: Path) -> None:
    result = install_ledger_timer(synapse_bin=SYN_BIN, interval=30, home=tmp_path)
    assert not result.ok
    assert result.lines[0].startswith("nothing written — the snapshot interval")
    assert not (tmp_path / ".config").exists()


def test_a_unit_directory_that_cannot_be_written_is_a_failure(tmp_path: Path) -> None:
    (tmp_path / ".config").write_text("a file, not a directory", encoding="utf-8")
    result = install_ledger_timer(synapse_bin=SYN_BIN, home=tmp_path)
    assert not result.ok
    assert result.lines[-1].startswith("failed to write in ")


def test_the_executable_on_path_is_used_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("synapse_channel.service_setup.default_synapse_bin", lambda: SYN_BIN)
    install_ledger_timer(home=tmp_path)
    service = tmp_path / ".config" / "systemd" / "user" / LEDGER_SERVICE
    assert f"ExecStart={SYN_BIN} ledger snapshot" in service.read_text(encoding="utf-8")


# --- the command ---------------------------------------------------------------------------


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    cli_ledger.add_parsers(parser.add_subparsers())
    return parser.parse_args(argv)


def test_the_command_installs_into_the_users_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("sys.platform", "linux")
    args = _parse(
        ["ledger", "install-timer", "--synapse-bin", SYN_BIN, "--interval", "300", "--drill"]
    )
    assert args.func(args) == 0
    assert (tmp_path / ".config" / "systemd" / "user" / DRILL_TIMER).is_file()
    timer = tmp_path / ".config" / "systemd" / "user" / LEDGER_TIMER
    assert "OnUnitActiveSec=300s" in timer.read_text(encoding="utf-8")
    assert f"run: systemctl --user enable --now {LEDGER_TIMER}" in capsys.readouterr().out


def test_the_command_reports_a_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr("sys.platform", "linux")
    args = _parse(["ledger", "install-timer", "--synapse-bin", SYN_BIN, "--interval", "5"])
    assert args.func(args) == 1
    assert "nothing written" in capsys.readouterr().out


def test_the_command_refuses_a_host_without_systemd_user_units(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.platform", "win32")
    args = _parse(["ledger", "install-timer"])
    assert args.func(args) == cli_ledger.USAGE_EXIT_CODE
    assert "not Linux" in capsys.readouterr().out
