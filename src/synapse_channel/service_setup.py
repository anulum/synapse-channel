# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — provider-neutral user service setup helpers
"""Install and describe provider-neutral Synapse user services.

The package cannot assume a source checkout exists after installation, so the
``synapse init`` and ``doctor --fix`` flows render their systemd units from this
module rather than copying files out of ``deploy/``. The checked-in deploy units
remain operator-readable templates; these helpers are the installed path.

Unit text is rendered by :mod:`synapse_channel.service_templates`. The renderers
and the executable validator stay importable from this module for callers that
install services.
"""

from __future__ import annotations

import shutil
from abc import abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from synapse_channel.core import process_launch
from synapse_channel.core.errors import SynapseError
from synapse_channel.service_templates import (
    DRILL_SERVICE,
    DRILL_TIMER,
    LEDGER_SERVICE,
    LEDGER_TIMER,
    render_drill_service,
    render_drill_timer,
    render_ledger_service,
    render_ledger_timer,
)
from synapse_channel.service_templates import render_arm_unit as render_arm_unit
from synapse_channel.service_templates import render_hub_unit as render_hub_unit
from synapse_channel.service_templates import render_presence_unit as render_presence_unit
from synapse_channel.service_templates import render_waker_unit as render_waker_unit
from synapse_channel.service_templates import (
    validate_systemd_executable as validate_systemd_executable,
)
from synapse_channel.terminal_text import shell_command_arg, terminal_text
from synapse_channel.waker_commands import run_waker_command


class ServiceCommandTimeoutError(SynapseError, RuntimeError):
    """A service setup command stopped waiting before it could confirm its result."""

    code = "service_command_timeout"


class CommandRunner(Protocol):
    """Callable compatible with :func:`subprocess.run` for injectable tests."""

    @abstractmethod
    def __call__(
        self,
        args: list[str],
        *,
        capture_output: bool = False,
        text: bool = False,
        check: bool = False,
    ) -> process_launch.CompletedProcess[str]:
        """Run a command and return its completed process."""


@dataclass(frozen=True, slots=True)
class ArmServiceInstallResult:
    """Outcome and operator-facing lines from one arm-service installation."""

    ok: bool
    lines: tuple[str, ...]


def default_synapse_bin() -> str:
    """Return the preferred installed ``synapse`` executable path."""
    executable = shutil.which("synapse")
    return str(Path(executable).resolve()) if executable is not None else "synapse"


def user_systemd_dir(*, home: Path | None = None) -> Path:
    """Return the per-user systemd unit directory."""
    root = Path.home() if home is None else home
    return root / ".config" / "systemd" / "user"


def _ensure_writable_dirs(home: Path | None) -> tuple[Path, ...]:
    """Create the directories the sandboxed units are allowed to write.

    ``ReadWritePaths=`` refuses to mount a path that does not exist, so a
    hardened unit would fail its first start on a fresh machine unless the
    writable roots are created at install time: the coordination data
    directory (event store, relay feed, mailbox cursors, owner leases) and the
    machine-identity directory (trust-on-first-use key auto-provisioning).
    """
    root = Path.home() if home is None else home
    directories = (root / "synapse", root / ".local" / "share" / "synapse")
    for directory in directories:
        directory.mkdir(parents=True, exist_ok=True)
    return directories


def _call_service_command(
    command: list[str], *, runner: CommandRunner
) -> process_launch.CompletedProcess[str]:
    """Capture a setup command and report an unconfirmed result on timeout."""
    try:
        return runner(command, capture_output=True, text=True, check=False)
    except process_launch.TimeoutExpired as exc:
        detail = f"{command[0]} did not answer within {exc.timeout:g} seconds."
        if command[0] == "systemctl":
            detail += " The user service manager may still be carrying out the request."
        raise ServiceCommandTimeoutError(detail) from exc


def _run_service_command(
    command: list[str], *, runner: CommandRunner
) -> tuple[process_launch.CompletedProcess[str] | None, str]:
    """Run one fixed service command and normalize its failure description."""
    rendered = " ".join(command)
    try:
        proc = _call_service_command(command, runner=runner)
    except (OSError, ServiceCommandTimeoutError) as exc:
        return None, f"failed: {rendered} — {exc}"
    if proc.returncode == 0:
        return proc, ""
    detail = (proc.stderr or proc.stdout).strip()
    suffix = f" — {detail}" if detail else ""
    return proc, f"failed: {rendered}{suffix}"


def install_arm_service(
    *,
    identity: str,
    uri: str = "ws://localhost:8876",
    synapse_bin: str | None = None,
    token_file: str | None = None,
    start: bool = False,
    home: Path | None = None,
    runner: CommandRunner = run_waker_command,
) -> ArmServiceInstallResult:
    """Install only the permanent waiter unit and optionally enable it.

    This deliberately does not install or start a hub or presence service. The
    exact identity is escaped by ``systemd-escape`` before ``--start`` enables
    the instance; an escape or systemctl failure is returned to the CLI instead
    of being reported as a successful installation.
    """
    synapse = synapse_bin or default_synapse_bin()
    unit_dir = user_systemd_dir(home=home)
    unit_path = unit_dir / "synapse-arm@.service"
    if not identity.strip():
        return ArmServiceInstallResult(False, ("identity must not be empty",))
    try:
        body = render_arm_unit(synapse_bin=synapse, uri=uri, token_file=token_file)
        unit_dir.mkdir(parents=True, exist_ok=True)
        writable = _ensure_writable_dirs(home)
        unit_path.write_text(body, encoding="utf-8")
    except (OSError, ValueError) as exc:
        return ArmServiceInstallResult(False, (f"failed to write {unit_path} — {exc}",))

    lines = [f"ensured {unit_dir}"]
    lines.extend(f"ensured {directory}" for directory in writable)
    lines.append(f"wrote {unit_path}")
    if not start:
        lines.extend(
            (
                "run: systemctl --user daemon-reload",
                "run: systemctl --user enable --now "
                '"$(systemd-escape --template=synapse-arm@.service -- '
                f'{shell_command_arg(identity)})"',
            )
        )
        return ArmServiceInstallResult(True, tuple(lines))

    escape_command = [
        "systemd-escape",
        "--template=synapse-arm@.service",
        "--",
        identity,
    ]
    escaped, failure = _run_service_command(escape_command, runner=runner)
    if escaped is None or failure:
        lines.append(failure)
        return ArmServiceInstallResult(False, tuple(lines))
    arm_unit = escaped.stdout.strip()
    if not arm_unit:
        lines.append("failed: systemd-escape returned an empty unit name")
        return ArmServiceInstallResult(False, tuple(lines))

    for command in (
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "--now", arm_unit],
    ):
        _proc, failure = _run_service_command(command, runner=runner)
        if failure:
            lines.append(failure)
            return ArmServiceInstallResult(False, tuple(lines))
        lines.append(f"ok: {' '.join(command)}")
    return ArmServiceInstallResult(True, tuple(lines))


def install_ledger_timer(
    *,
    synapse_bin: str | None = None,
    tmux_bin: str = "tmux",
    interval: int = 60,
    start: bool = False,
    drill: bool = False,
    home: Path | None = None,
    runner: CommandRunner = run_waker_command,
) -> ArmServiceInstallResult:
    """Install the session ledger's snapshot service and timer, and optionally enable the timer.

    Both units are rendered before either is written, so an invalid executable
    or interval writes nothing. Without ``start`` the result names the two
    ``systemctl --user`` commands to run; with it they run, and the first one
    that fails is returned instead of a success.

    Parameters
    ----------
    synapse_bin : str | None, default=None
        The ``synapse`` executable the service runs; the one on ``PATH`` by default.
    tmux_bin : str, default="tmux"
        The tmux executable the snapshot reads, ``tmux`` by default.
    interval : int, default=60
        Seconds between snapshots, within ``LEDGER_INTERVAL_RANGE``.
    start : bool, default=False
        Run ``daemon-reload`` and ``enable --now`` for the timer.
    drill : bool, default=False
        Also install the restore drill's service and its daily timer.
    home : Path | None, default=None
        Home directory override for tests.
    runner : CommandRunner, default=run_waker_command
        Command runner override for tests.

    Returns
    -------
    ArmServiceInstallResult
        Whether it succeeded, and one line per action or follow-up command.
    """
    synapse = synapse_bin or default_synapse_bin()
    unit_dir = user_systemd_dir(home=home)
    try:
        units = {
            LEDGER_SERVICE: render_ledger_service(synapse_bin=synapse, tmux_bin=tmux_bin),
            LEDGER_TIMER: render_ledger_timer(interval=interval),
        }
        if drill:
            units[DRILL_SERVICE] = render_drill_service(synapse_bin=synapse)
            units[DRILL_TIMER] = render_drill_timer()
    except ValueError as exc:
        return ArmServiceInstallResult(False, (f"nothing written — {exc}",))
    lines = [f"ensured {unit_dir}"]
    try:
        unit_dir.mkdir(parents=True, exist_ok=True)
        for filename, body in units.items():
            (unit_dir / filename).write_text(body, encoding="utf-8")
            lines.append(f"wrote {unit_dir / filename}")
    except OSError as exc:
        lines.append(f"failed to write in {unit_dir} — {exc}")
        return ArmServiceInstallResult(False, tuple(lines))
    timers = [LEDGER_TIMER, DRILL_TIMER] if drill else [LEDGER_TIMER]
    commands = (
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "--now", *timers],
    )
    if not start:
        lines.extend(f"run: {' '.join(command)}" for command in commands)
        return ArmServiceInstallResult(True, tuple(lines))
    for command in commands:
        _proc, failure = _run_service_command(list(command), runner=runner)
        if failure:
            lines.append(failure)
            return ArmServiceInstallResult(False, tuple(lines))
        lines.append(f"ok: {' '.join(command)}")
    return ArmServiceInstallResult(True, tuple(lines))


def escaped_instance(
    identity: str, *, template: str, runner: CommandRunner = run_waker_command
) -> str:
    """Return a systemd-safe unit instance name for ``identity``.

    ``systemd-escape`` is used when available so identities containing ``/`` or
    other special characters work. A conservative fallback keeps simple project
    names usable when the command returns without a usable name. A timeout
    raises :class:`ServiceCommandTimeoutError` before any instance can be selected.
    """
    proc = _call_service_command(
        ["systemd-escape", f"--template={template}", "--", identity], runner=runner
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    safe = identity.replace("/", "-").replace(" ", "-")
    if template.endswith("@.service"):
        return template.replace("@.service", f"@{safe}.service")
    return f"{template}-{safe}"


def service_suggestions(
    *, project: str, identity: str, synapse_bin: str | None = None
) -> list[str]:
    """Return exact commands for manually installing and starting user services."""
    synapse = synapse_bin or default_synapse_bin()
    return [
        "mkdir -p ~/.config/systemd/user ~/synapse ~/.local/share/synapse",
        "synapse init --install-user-services",
        "systemctl --user daemon-reload",
        "systemctl --user enable --now synapse-hub.service",
        "systemctl --user enable --now "
        '"$(systemd-escape --template=synapse-presence@.service -- '
        f'{shell_command_arg(project)})"',
        "systemctl --user enable --now "
        '"$(systemd-escape --template=synapse-arm@.service -- '
        f'{shell_command_arg(identity)})"',
        "synapse install-shell-hook --shell auto",
        f"# installed synapse binary detected as: {terminal_text(synapse)}",
    ]


def install_user_services(
    *,
    project: str,
    identity: str,
    synapse_bin: str | None = None,
    start: bool = False,
    home: Path | None = None,
    runner: CommandRunner = run_waker_command,
) -> list[str]:
    """Install local-first user services and optionally start them.

    Parameters
    ----------
    project : str
        Project whose presence identity the presence service runs.
    identity : str
        Worker identity the wake service arms.
    synapse_bin : str | None, default=None
        ``synapse`` executable path baked into generated units. Defaults to the
        executable found on ``PATH``.
    start : bool, default=False
        When ``True``, run ``systemctl --user daemon-reload`` and enable/start
        hub, presence, and wake-listener units.
    home : Path | None, default=None
        Home directory override for tests.
    runner : CommandRunner, default=run_waker_command
        Command runner override for tests.

    Returns
    -------
    list[str]
        Human-readable actions taken or exact follow-up commands.

    Raises
    ------
    ServiceCommandTimeoutError
        The current command did not confirm its result. Later commands are withheld.
    """
    synapse = synapse_bin or default_synapse_bin()
    units = {
        "synapse-hub.service": render_hub_unit(synapse_bin=synapse),
        "synapse-presence@.service": render_presence_unit(synapse_bin=synapse),
        "synapse-arm@.service": render_arm_unit(synapse_bin=synapse),
    }
    unit_dir = user_systemd_dir(home=home)
    unit_dir.mkdir(parents=True, exist_ok=True)
    writable = _ensure_writable_dirs(home)
    lines = [f"ensured {unit_dir}"]
    lines.extend(f"ensured {directory}" for directory in writable)
    for filename, body in units.items():
        path = unit_dir / filename
        path.write_text(body, encoding="utf-8")
        lines.append(f"wrote {path}")

    if not start:
        lines.append("run: systemctl --user daemon-reload")
        lines.append("run: systemctl --user enable --now synapse-hub.service")
        lines.append(
            "run: systemctl --user enable --now "
            '"$(systemd-escape --template=synapse-presence@.service -- '
            f'{shell_command_arg(project)})"'
        )
        lines.append(
            "run: systemctl --user enable --now "
            '"$(systemd-escape --template=synapse-arm@.service -- '
            f'{shell_command_arg(identity)})"'
        )
        return lines

    presence_unit = escaped_instance(project, template="synapse-presence@.service", runner=runner)
    arm_unit = escaped_instance(identity, template="synapse-arm@.service", runner=runner)
    commands = [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", "--now", "synapse-hub.service"],
        ["systemctl", "--user", "enable", "--now", presence_unit],
        ["systemctl", "--user", "enable", "--now", arm_unit],
    ]
    for command in commands:
        proc = _call_service_command(command, runner=runner)
        rendered = " ".join(command)
        if proc.returncode == 0:
            lines.append(f"ok: {rendered}")
        else:
            detail = (proc.stderr or proc.stdout).strip()
            lines.append(f"failed: {rendered}" + (f" — {detail}" if detail else ""))
    return lines
