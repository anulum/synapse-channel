# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests for user service setup helpers

from __future__ import annotations

import argparse
import shutil
import subprocess
from functools import partial
from pathlib import Path

import pytest

from synapse_channel import cli_services
from synapse_channel.cli import main
from synapse_channel.core.errors import SynapseError
from synapse_channel.service_setup import (
    default_synapse_bin,
    escaped_instance,
    install_arm_service,
    install_user_services,
    render_arm_unit,
    render_hub_unit,
    render_presence_unit,
    render_waker_unit,
    service_suggestions,
    validate_systemd_executable,
)
from synapse_channel.terminal_text import terminal_text

MAX_ABSOLUTE_EXECUTABLE = "/" + "/".join(["x" * 255] * 15 + ["y" * 254])
OVERLONG_ABSOLUTE_EXECUTABLE = "/" + "/".join(["x" * 255] * 16)
OVERSIZED_COMPONENT_EXECUTABLE = "/" + "x" * 256
OVERSIZED_UTF8_COMPONENT_EXECUTABLE = "/" + "é" * 128
SYSTEMD_UNSAFE_EXECUTABLE_STRINGS = tuple(
    value
    for token in (
        "*",
        "?",
        "[",
        "\ud800",
        "\ufdd0",
        "\ufdef",
        "\ufffe",
        "\uffff",
        "\U0001fffe",
        "\U0010ffff",
    )
    for value in (f"synapse{token}", f"/bin/synapse{token}")
)


def test_render_arm_unit_uses_non_llm_synapse_arm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    unit = render_arm_unit(synapse_bin="/usr/bin/synapse")
    assert "ExecStart=/usr/bin/synapse arm" in unit
    assert "--directed-only" in unit
    assert "--mailbox" in unit
    assert "Restart=always" in unit
    assert "SuccessExitStatus=78" in unit
    assert "RestartPreventExitStatus=78" in unit
    assert "Restart=on-failure" not in unit
    assert "WorkingDirectory=%h/.local/share" in unit
    assert "Environment=XDG_DATA_HOME=." in unit
    assert "Wants=synapse-hub.service" not in unit
    assert "After=synapse-hub.service" in unit

    relative_bin = tmp_path / "relative-bin"
    relative_bin.mkdir()
    executable = relative_bin / "synapse"
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    executable.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "relative-bin")
    assert default_synapse_bin() == str(executable.resolve())

    longest_simple_name = "x" * 255
    assert f"ExecStart={longest_simple_name} hub" in render_hub_unit(
        synapse_bin=longest_simple_name
    )
    assert len(MAX_ABSOLUTE_EXECUTABLE.encode("utf-8")) == 4095
    assert len(OVERLONG_ABSOLUTE_EXECUTABLE.encode("utf-8")) == 4096
    assert validate_systemd_executable(MAX_ABSOLUTE_EXECUTABLE) == MAX_ABSOLUTE_EXECUTABLE
    max_utf8_component = "/" + "é" * 127 + "x"
    assert validate_systemd_executable(max_utf8_component) == max_utf8_component
    normalized_by_systemd = "/usr/bin/../bin/synapse"
    assert validate_systemd_executable(normalized_by_systemd) == normalized_by_systemd
    for valid_unicode in ("synapse-λ-😀", "/bin/synapse-λ-😀", "a;b"):
        assert validate_systemd_executable(valid_unicode) == valid_unicode


def test_render_arm_unit_adds_remote_uri_and_token_file() -> None:
    unit = render_arm_unit(
        synapse_bin="/usr/bin/synapse",
        uri="wss://hub.example:8876",
        token_file="/home/user/.config/synapse/token",
    )

    assert "--uri=wss://hub.example:8876" in unit
    assert "--token-file=/home/user/.config/synapse/token" in unit


def test_render_arm_unit_escapes_systemd_percent_specifiers() -> None:
    unit = render_arm_unit(
        synapse_bin="/usr/bin/synapse",
        uri="wss://hub.example/%2F",
        token_file="/home/user/token%name",
    )

    assert "--uri=wss://hub.example/%%2F" in unit
    assert "--token-file=/home/user/token%%name" in unit


@pytest.mark.parametrize(
    ("value", "match"),
    [
        ("/bin/synapse\nExecStart=/bin/false", "non-empty systemd token"),
        ("bad'path", "non-empty systemd token"),
        ("bad\\path", "non-empty systemd token"),
        ("bad$PATH", "non-empty systemd token"),
        ("relative-bin/synapse", "valid simple file name"),
        ("./venv/bin/synapse", "valid simple file name"),
        (".", "valid simple file name"),
        ("..", "valid simple file name"),
        (";", "valid simple file name"),
        ("x" * 256, "valid simple file name"),
        (OVERSIZED_COMPONENT_EXECUTABLE, "absolute path"),
        (OVERSIZED_UTF8_COMPONENT_EXECUTABLE, "absolute path"),
        (OVERLONG_ABSOLUTE_EXECUTABLE, "absolute path"),
        ("/", "absolute path"),
        ("/usr/bin/", "absolute path"),
        ("/usr/bin/.", "absolute path"),
        ("/usr/bin/..", "absolute path"),
        *((value, "systemd-safe UTF-8") for value in SYSTEMD_UNSAFE_EXECUTABLE_STRINGS),
        *((f"{prefix}/usr/bin/synapse", "ExecStart control prefix") for prefix in "@-:+!|"),
    ],
)
def test_rendered_units_reject_ambiguous_systemd_tokens(value: str, match: str) -> None:
    for renderer in (render_hub_unit, render_presence_unit, render_arm_unit, render_waker_unit):
        with pytest.raises(ValueError, match=match):
            renderer(synapse_bin=value)


def test_rendered_units_never_order_after_their_install_target(tmp_path: Path) -> None:
    # A unit that is WantedBy=default.target and also ordered
    # After=default.target creates a boot ordering cycle; systemd breaks it by
    # deleting dependent start jobs, so presence/arm never start at boot.
    units = {
        "hub": render_hub_unit(synapse_bin="/bin/synapse"),
        "presence": render_presence_unit(synapse_bin="/bin/synapse"),
        "arm": render_arm_unit(synapse_bin="/bin/synapse"),
        "waker": render_waker_unit(synapse_bin="/bin/synapse"),
    }
    for name, unit in units.items():
        assert "WantedBy=default.target" in unit, name
        assert "After=default.target" not in unit, name

    analyzer = shutil.which("systemd-analyze")
    if analyzer is not None:
        verified_units = {
            "synapse-hub.service": render_hub_unit(synapse_bin="/bin/true"),
            "synapse-waker@.service": render_waker_unit(synapse_bin="/bin/true"),
        }
        for filename, unit in verified_units.items():
            unit_path = tmp_path / filename
            unit_path.write_text(unit, encoding="utf-8")
            completed = subprocess.run(
                [analyzer, "verify", str(unit_path)],
                capture_output=True,
                text=True,
                check=False,
            )
            assert completed.returncode == 0, completed.stderr


def test_checked_in_deploy_templates_have_no_boot_ordering_cycle() -> None:
    deploy_dir = Path(__file__).resolve().parents[1] / "deploy"
    for filename in (
        "synapse-hub.service",
        "synapse-presence@.service",
        "synapse-arm@.service",
        "synapse-waker@.service",
    ):
        template = (deploy_dir / filename).read_text(encoding="utf-8")
        directives = "\n".join(
            line for line in template.splitlines() if not line.lstrip().startswith("#")
        )
        assert "WantedBy=default.target" in directives, filename
        assert "After=default.target" not in directives, filename


def test_checked_in_arm_template_matches_generated_runtime_contract() -> None:
    template = (Path(__file__).resolve().parents[1] / "deploy" / "synapse-arm@.service").read_text(
        encoding="utf-8"
    )

    assert "After=synapse-hub.service" in template
    assert "Wants=synapse-hub.service" not in template
    assert "--directed-only --mailbox --uri=ws://localhost:8876" in template
    assert "Restart=always" in template
    assert "SuccessExitStatus=78" in template
    assert "RestartPreventExitStatus=78" in template
    assert "Restart=on-failure" not in template
    assert "WorkingDirectory=%h/.local/share" in template
    assert "Environment=XDG_DATA_HOME=." in template


def test_checked_in_waker_template_matches_active_runtime_contract() -> None:
    template = (
        Path(__file__).resolve().parents[1] / "deploy" / "synapse-waker@.service"
    ).read_text(encoding="utf-8")
    generated = render_waker_unit(synapse_bin="synapse")

    for contract in (
        "ExecStart=synapse waker run --identity=%I",
        "Type=notify",
        "WatchdogSec=600",
        "Restart=always",
        "RestartPreventExitStatus=78",
        "PrivateTmp=no",
        "KillMode=control-group",
    ):
        assert contract in template
        assert contract in generated


def test_install_arm_service_writes_only_waiter_unit(tmp_path: Path) -> None:
    result = install_arm_service(
        identity="repo/ux",
        synapse_bin="/bin/synapse",
        home=tmp_path,
    )

    unit_dir = tmp_path / ".config" / "systemd" / "user"
    assert result.ok is True
    assert sorted(path.name for path in unit_dir.iterdir()) == ["synapse-arm@.service"]
    installed_unit = (unit_dir / "synapse-arm@.service").read_text(encoding="utf-8")
    assert "Restart=always" in installed_unit
    assert "SuccessExitStatus=78" in installed_unit
    assert "RestartPreventExitStatus=78" in installed_unit
    assert "Restart=on-failure" not in installed_unit
    assert "WorkingDirectory=%h/.local/share" in installed_unit
    assert "Environment=XDG_DATA_HOME=." in installed_unit
    assert any(
        "systemd-escape --template=synapse-arm@.service -- repo/ux" in line for line in result.lines
    )
    # Still no hub or presence unit — but the sandboxed unit's ReadWritePaths
    # targets must exist before the first start, so the data dirs are created.
    assert (tmp_path / "synapse").is_dir()
    assert (tmp_path / ".local" / "share" / "synapse").is_dir()

    hostile = "repo/ux\x1b]52;c;YQ==\x07\nforged\u202e"
    hostile_result = install_arm_service(
        identity=hostile,
        synapse_bin="/bin/synapse",
        home=tmp_path,
    )
    hostile_command = hostile_result.lines[-1].removeprefix("run: ")
    assert all(control not in hostile_command for control in ("\x1b", "\x07", "\n", "\u202e"))
    _assert_copyable_service_command_quotes_identity(
        hostile_command, hostile, tmp_path, expected_identity=terminal_text(hostile)
    )


def test_install_arm_service_start_enables_exact_escaped_instance(tmp_path: Path) -> None:
    commands: list[list[str]] = []

    def runner(
        args: list[str], *, capture_output: bool = False, text: bool = False, check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        commands.append(args)
        stdout = "synapse-arm@repo-ux.service\n" if args[0] == "systemd-escape" else ""
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")

    result = install_arm_service(
        identity="repo/ux",
        synapse_bin="/bin/synapse",
        start=True,
        home=tmp_path,
        runner=runner,
    )

    assert result.ok is True
    assert commands == [
        ["systemd-escape", "--template=synapse-arm@.service", "--", "repo/ux"],
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "--now", "synapse-arm@repo-ux.service"],
    ]
    assert result.lines[-1] == ("ok: systemctl --user enable --now synapse-arm@repo-ux.service")


def test_install_arm_service_fails_closed_when_escape_fails(tmp_path: Path) -> None:
    commands: list[list[str]] = []

    def runner(
        args: list[str], *, capture_output: bool = False, text: bool = False, check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        commands.append(args)
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="bad identity")

    result = install_arm_service(
        identity="repo/ux",
        start=True,
        home=tmp_path,
        runner=runner,
    )

    assert result.ok is False
    assert commands == [["systemd-escape", "--template=synapse-arm@.service", "--", "repo/ux"]]
    assert result.lines[-1].endswith("— bad identity")


def test_install_arm_service_rejects_empty_escaped_instance(tmp_path: Path) -> None:
    def runner(
        args: list[str], *, capture_output: bool = False, text: bool = False, check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 0, stdout="\n", stderr="")

    result = install_arm_service(
        identity="repo/ux",
        start=True,
        home=tmp_path,
        runner=runner,
    )

    assert result.ok is False
    assert result.lines[-1] == "failed: systemd-escape returned an empty unit name"


@pytest.mark.parametrize("timed_out", [False, True])
def test_install_arm_service_reports_systemctl_failure(tmp_path: Path, timed_out: bool) -> None:
    """A failed or unconfirmed reload leaves the waiter disabled by the installer."""
    calls: list[list[str]] = []

    def runner(
        args: list[str], *, capture_output: bool = False, text: bool = False, check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        calls.append(list(args))
        if args[0] == "systemd-escape":
            return subprocess.CompletedProcess(
                args, 0, stdout="synapse-arm@repo.service\n", stderr=""
            )
        if timed_out:
            raise subprocess.TimeoutExpired(args, 30)
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="no user bus")

    result = install_arm_service(
        identity="repo",
        start=True,
        home=tmp_path,
        runner=runner,
    )

    assert result.ok is False
    assert len(calls) == 2
    if timed_out:
        assert "systemctl did not answer within 30 seconds." in result.lines[-1]
        assert "manager may still be carrying out the request" in result.lines[-1]
    else:
        assert result.lines[-1] == "failed: systemctl --user daemon-reload — no user bus"


def test_install_arm_service_reports_enable_failure(tmp_path: Path) -> None:
    def runner(
        args: list[str], *, capture_output: bool = False, text: bool = False, check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        if args[0] == "systemd-escape":
            return subprocess.CompletedProcess(
                args, 0, stdout="synapse-arm@repo.service\n", stderr=""
            )
        if args[-1] == "daemon-reload":
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="enable refused")

    result = install_arm_service(
        identity="repo",
        start=True,
        home=tmp_path,
        runner=runner,
    )

    assert result.ok is False
    assert result.lines[-2:] == (
        "ok: systemctl --user daemon-reload",
        "failed: systemctl --user enable --now synapse-arm@repo.service — enable refused",
    )


def test_install_arm_service_normalizes_missing_command(tmp_path: Path) -> None:
    def runner(
        args: list[str], *, capture_output: bool = False, text: bool = False, check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("systemd-escape not installed")

    result = install_arm_service(
        identity="repo",
        start=True,
        home=tmp_path,
        runner=runner,
    )

    assert result.ok is False
    assert "systemd-escape not installed" in result.lines[-1]


@pytest.mark.parametrize(
    "synapse_bin",
    ["/bin/synapse\nExecStart=/bin/false", *(f"{prefix}/bin/synapse" for prefix in "@-:+!|")],
)
def test_install_arm_service_rejects_unit_directive_injection(
    tmp_path: Path, synapse_bin: str
) -> None:
    result = install_arm_service(
        identity="repo",
        synapse_bin=synapse_bin,
        home=tmp_path,
    )

    assert result.ok is False
    assert "failed to write" in result.lines[-1]
    assert not (tmp_path / ".config").exists()


def test_install_arm_service_requires_nonempty_identity(tmp_path: Path) -> None:
    result = install_arm_service(identity="  ", home=tmp_path)

    assert result == install_arm_service(identity="", home=tmp_path)
    assert result.ok is False
    assert result.lines == ("identity must not be empty",)
    assert not (tmp_path / ".config").exists()


def test_service_suggestions_include_hub_presence_and_arm() -> None:
    lines = service_suggestions(project="repo", identity="repo/ux", synapse_bin="/bin/synapse")
    text = "\n".join(lines)
    assert "synapse-hub.service" in text
    assert "synapse-presence@.service" in text
    assert "synapse-arm@.service" in text
    assert "/bin/synapse" in text


def _assert_copyable_service_command_quotes_identity(
    command: str,
    identity: str,
    tmp_path: Path,
    *,
    expected_identity: str | None = None,
) -> None:
    capture = tmp_path / "systemd-escape-argv"
    script = """
systemctl() { :; }
systemd-escape() {
  printf '%s\n' "$@" > "$CAPTURE"
  printf 'escaped.service'
}
"""
    completed = subprocess.run(
        ["bash", "-c", f"{script}\n{command}"],
        capture_output=True,
        text=True,
        check=False,
        env={"CAPTURE": str(capture)},
    )

    assert completed.returncode == 0
    assert completed.stderr == ""
    assert capture.read_text(encoding="utf-8").splitlines()[-1] == (
        identity if expected_identity is None else expected_identity
    )


def test_service_suggestions_shell_quote_untrusted_identity(tmp_path: Path) -> None:
    identity = "repo'$(printf INJECTED >&2)\x1b]52;c;YQ==\x07\nforged\u202e"
    command = service_suggestions(
        project="safe",
        identity=identity,
        synapse_bin="/bin/synapse",
    )[5]

    assert all(control not in command for control in ("\x1b", "\x07", "\n", "\u202e"))
    _assert_copyable_service_command_quotes_identity(
        command, identity, tmp_path, expected_identity=terminal_text(identity)
    )


def test_install_user_services_writes_three_units(tmp_path: Path) -> None:
    lines = install_user_services(
        project="repo",
        identity="repo/ux",
        synapse_bin="/bin/synapse",
        home=tmp_path,
    )
    unit_dir = tmp_path / ".config" / "systemd" / "user"
    assert (unit_dir / "synapse-hub.service").exists()
    assert (unit_dir / "synapse-presence@.service").exists()
    assert (unit_dir / "synapse-arm@.service").exists()
    assert any("systemctl --user enable --now synapse-hub.service" in line for line in lines)

    for index, prefix in enumerate("@-:+!|"):
        rejected_home = tmp_path / f"rejected-{index}"
        with pytest.raises(ValueError, match="ExecStart control prefix"):
            install_user_services(
                project="repo",
                identity="repo/ux",
                synapse_bin=f"{prefix}/bin/synapse",
                home=rejected_home,
            )
        assert not rejected_home.exists()

    rejected_values = (
        "relative-bin/synapse",
        "./venv/bin/synapse",
        ".",
        "..",
        ";",
        "x" * 256,
        OVERSIZED_COMPONENT_EXECUTABLE,
        OVERSIZED_UTF8_COMPONENT_EXECUTABLE,
        OVERLONG_ABSOLUTE_EXECUTABLE,
        "/",
        "/usr/bin/",
        "/usr/bin/.",
        "/usr/bin/..",
        *SYSTEMD_UNSAFE_EXECUTABLE_STRINGS,
    )
    for index, synapse_bin in enumerate(rejected_values):
        rejected_home = tmp_path / f"rejected-relative-{index}"
        with pytest.raises(ValueError, match="simple file name|absolute path|systemd-safe"):
            install_user_services(
                project="repo",
                identity="repo/ux",
                synapse_bin=synapse_bin,
                home=rejected_home,
            )
        assert not rejected_home.exists()


def test_install_user_services_shell_quotes_untrusted_project(tmp_path: Path) -> None:
    project = "repo'$(printf INJECTED >&2)\x1b]52;c;YQ==\x07\nforged\u202e"
    lines = install_user_services(
        project=project,
        identity="safe",
        synapse_bin="/bin/synapse",
        home=tmp_path,
    )
    command = next(
        line.removeprefix("run: ")
        for line in lines
        if line.startswith("run: ") and "synapse-presence" in line
    )

    assert all(control not in command for control in ("\x1b", "\x07", "\n", "\u202e"))
    _assert_copyable_service_command_quotes_identity(
        command, project, tmp_path, expected_identity=terminal_text(project)
    )


def test_install_user_services_start_runs_systemctl(tmp_path: Path) -> None:
    commands: list[list[str]] = []

    def runner(
        args: list[str], *, capture_output: bool = False, text: bool = False, check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        commands.append(args)
        if args[0] == "systemd-escape":
            return subprocess.CompletedProcess(args, 0, stdout="escaped.service\n", stderr="")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    install_user_services(
        project="repo",
        identity="repo/ux",
        synapse_bin="/bin/synapse",
        start=True,
        home=tmp_path,
        runner=runner,
    )
    assert ["systemctl", "--user", "daemon-reload"] in commands
    assert ["systemctl", "--user", "enable", "--now", "synapse-hub.service"] in commands
    assert ["systemctl", "--user", "enable", "--now", "escaped.service"] in commands


def test_install_user_services_start_terminates_escape_options(tmp_path: Path) -> None:
    commands: list[list[str]] = []

    def runner(
        args: list[str], *, capture_output: bool = False, text: bool = False, check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        commands.append(args)
        if args[0] == "systemd-escape":
            return subprocess.CompletedProcess(args, 0, stdout="escaped.service\n", stderr="")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    install_user_services(
        project="--version",
        identity="--help",
        synapse_bin="/bin/synapse",
        start=True,
        home=tmp_path,
        runner=runner,
    )

    assert commands[:2] == [
        ["systemd-escape", "--template=synapse-presence@.service", "--", "--version"],
        ["systemd-escape", "--template=synapse-arm@.service", "--", "--help"],
    ]


def test_install_user_services_reports_systemctl_failures(tmp_path: Path) -> None:
    def runner(
        args: list[str], *, capture_output: bool = False, text: bool = False, check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        if args[0] == "systemd-escape":
            return subprocess.CompletedProcess(args, 0, stdout="escaped.service\n", stderr="")
        if args[-1] == "synapse-hub.service":
            return subprocess.CompletedProcess(args, 1, stdout="", stderr="unit failed")
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

    lines = install_user_services(
        project="repo",
        identity="repo/ux",
        synapse_bin="/bin/synapse",
        start=True,
        home=tmp_path,
        runner=runner,
    )

    assert any(
        "failed: systemctl --user enable --now synapse-hub.service" in line for line in lines
    )
    assert any("unit failed" in line for line in lines)


@pytest.mark.parametrize(
    ("slow_command", "attempted"),
    [
        ("systemd-escape", ["systemd-escape"]),
        ("systemctl", ["systemd-escape", "systemd-escape", "systemctl"]),
    ],
)
def test_init_stops_on_a_service_command_deadline(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    slow_command: str,
    attempted: list[str],
) -> None:
    """The CLI reports an unconfirmed command without attempting later steps."""
    calls: list[str] = []

    def runner(
        args: list[str], *, capture_output: bool = False, text: bool = False, check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        """Return an escaped unit until the selected command stops answering."""
        calls.append(args[0])
        if args[0] == slow_command:
            raise subprocess.TimeoutExpired(args, 30)
        return subprocess.CompletedProcess(args, 0, "escaped.service\n", "")

    installer = partial(install_user_services, runner=runner, home=tmp_path)
    monkeypatch.setattr(
        cli_services, "_cmd_init", partial(cli_services._cmd_init, service_installer=installer)
    )
    assert main(["init", "--project", "repo", "--start-user-services"]) == 1
    assert calls == attempted
    assert f"{slow_command} did not answer within 30 seconds." in capsys.readouterr().err
    assert (tmp_path / ".config" / "systemd" / "user" / "synapse-hub.service").is_file()


def test_command_dispatch_preserves_other_domain_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    """The service timeout boundary leaves unrelated exceptions with their callers."""
    problem = SynapseError("other handler failure")

    def broken(_args: argparse.Namespace) -> int:
        """Raise the original error from dispatch."""
        raise problem

    monkeypatch.setattr(cli_services, "_cmd_init", broken)
    with pytest.raises(SynapseError) as failure:
        main(["init"])
    assert failure.value is problem


def test_escaped_instance_falls_back_when_systemd_escape_fails() -> None:
    def runner(
        args: list[str], *, capture_output: bool = False, text: bool = False, check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="missing")

    assert (
        escaped_instance("repo/ux", template="synapse-arm@.service", runner=runner)
        == "synapse-arm@repo-ux.service"
    )


def test_escaped_instance_falls_back_for_non_template_unit() -> None:
    def runner(
        args: list[str], *, capture_output: bool = False, text: bool = False, check: bool = False
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 1, stdout="", stderr="missing")

    assert (
        escaped_instance("repo/ux", template="synapse-arm.service", runner=runner)
        == "synapse-arm.service-repo-ux"
    )
