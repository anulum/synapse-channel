# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — provider-neutral worker-session launcher
"""Run a provider command with a cheap Synapse wake sidecar."""

from __future__ import annotations

import os
import shlex
import sys
import threading
from collections.abc import Mapping, Sequence
from functools import partial
from pathlib import Path

from synapse_channel.agent_tmux import start_session
from synapse_channel.agent_tmux_provider import without_clean_environment
from synapse_channel.agent_tmux_types import AgentTmuxConfig
from synapse_channel.client.agent import DEFAULT_HUB_URI
from synapse_channel.core import process_launch
from synapse_channel.core.errors import SynapseError
from synapse_channel.execution_outcome import OutcomeState
from synapse_channel.launch_record import (
    make_record,
    record_dir_for,
    write_record,
)
from synapse_channel.seat_restore import start_restored_seat
from synapse_channel.session_ledger import LauncherRecord
from synapse_channel.worker_outcome import OPERATION_ID_ENV, WorkerExit, WorkerObservation

SIDECAR_SHUTDOWN_TIMEOUT_SECONDS = 5.0
"""Seconds to wait for a wake sidecar to exit after graceful termination."""

TMUX_PANE_QUERY_TIMEOUT_SECONDS = 10.0
"""Seconds tmux gets to report a new session's pane pid before the launch record is skipped."""

_PROVIDER_WAIT_SLICE_SECONDS = 0.05
"""How long one provider wait sleeps before looking again.

A main-thread interrupt is reported during the sleep, while the child is
still alive. This is not a deadline: the wait repeats until the child exits
or that interrupt arrives.
"""

INTERACTIVE_TMUX_PROVIDERS = frozenset({"codex", "claude", "kimi", "grok", "agy"})
"""Provider command names that default to persistent tmux-backed terminals."""

TERMINAL_TMUX_MODES = frozenset({"auto", "on", "off"})
"""Supported tmux autostart policy values."""


def _project_from_identity(identity: str) -> str:
    """Return the project segment of a ``project`` or ``project/worker`` identity."""
    return identity.split("/", 1)[0].strip()


def _safe_key(identity: str) -> str:
    """Return the filesystem-safe key for ``identity``."""
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in identity)


def _private_sidecar_runtime(env: Mapping[str, str], leaf: str) -> Path:
    """Return a private runtime dir for sidecars (private, never world-writable).

    Prefer ``XDG_RUNTIME_DIR``; otherwise use the same private-cache parent as
    the shell hooks (never a shared world-writable ``/tmp/synapse-*``). The leaf
    is materialised through :func:`~synapse_channel.core.private_dir.ensure_private_dir`
    so a pre-existing symlink, foreign-owned, or loose directory fails closed.
    """
    from synapse_channel.core.private_dir import ensure_private_dir
    from synapse_channel.reap import private_runtime_parent

    root = env.get("XDG_RUNTIME_DIR", "").strip()
    if root:
        runtime = Path(root) / leaf
    else:
        runtime = private_runtime_parent(env) / leaf
    return ensure_private_dir(
        runtime,
        parents=True,
        purpose=f"worker-session sidecar ({leaf})",
    )


def _sidecar_log_path(identity: str, env: Mapping[str, str]) -> Path:
    """Return the quiet sidecar log path for a worker-session identity."""
    runtime = _private_sidecar_runtime(env, "synapse-worker-session")
    return runtime / f"{_safe_key(identity)}.log"


def _terminal_tmux_runtime_dir(env: Mapping[str, str]) -> Path:
    """Return the runtime directory for tmux provider waiters."""
    return _private_sidecar_runtime(env, "synapse-provider-tmux")


def _default_tmux_session(identity: str) -> str:
    """Return the default tmux session name for a provider identity."""
    return f"synapse-{_safe_key(identity)}"


def _provider_command_name(command: Sequence[str]) -> str:
    """Return the executable basename for a provider command."""
    if not command:
        return ""
    return Path(command[0]).name


def _terminal_tmux_enabled(
    *,
    command: Sequence[str],
    mode: str,
    env: Mapping[str, str],
) -> bool:
    """Return whether ``command`` should launch through persistent tmux."""
    if mode not in TERMINAL_TMUX_MODES:
        raise ValueError("terminal_tmux must be one of: auto, on, off")
    if mode == "off" or env.get("SYNAPSE_PROVIDER_TMUX") == "0":
        return False
    if _provider_command_name(command) not in INTERACTIVE_TMUX_PROVIDERS:
        return False
    if mode == "on":
        return True
    return sys.stdin.isatty() and sys.stdout.isatty()


def _waiter_paths(identity: str, env: Mapping[str, str]) -> tuple[Path, Path]:
    """Return pidfile and logfile paths for a persistent tmux waiter."""
    runtime = _terminal_tmux_runtime_dir(env)
    safe = _safe_key(identity)
    return runtime / f"{safe}.pid", runtime / f"{safe}.log"


def _pid_is_alive(pidfile: Path) -> bool:
    """Return whether ``pidfile`` points at a live non-zombie process."""
    try:
        pid_text = pidfile.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return False
    if not pid_text:
        return False
    try:
        pid = int(pid_text)
    except ValueError:
        return False
    # Shared with shell_integration: reject zombies so a defunct agent-tmux does
    # not block waiter restart (kill(pid,0) is true for zombies).
    from synapse_channel.shell_integration import pid_is_live_process

    return pid_is_live_process(pid)


def _waiter_command(
    *,
    identity: str,
    session: str,
    cwd: Path,
    command: Sequence[str],
    synapse_bin: str,
    tmux_bin: str,
    uri: str,
    token: str | None,
    token_file: str | None,
    first_no_takeover: bool = False,
) -> list[str]:
    """Build the fixed waiter argument vector, preferring a token file."""
    wait_command = [
        synapse_bin,
        "agent-tmux",
        "wait",
        "--identity",
        identity,
        "--session",
        session,
        "--cwd",
        str(cwd),
        "--agent-command",
        shlex.join(command),
        "--synapse-bin",
        synapse_bin,
        "--tmux-bin",
        tmux_bin,
    ]
    # Prefer --token-file so the child argv never carries a process-visible secret
    # Inline --token remains only when no file was supplied.
    if token_file:
        wait_command.extend(["--token-file", token_file])
    elif token:
        wait_command.extend(["--token", token])
    if uri != DEFAULT_HUB_URI:
        wait_command.extend(["--uri", uri])
    if first_no_takeover:
        wait_command.append("--first-no-takeover")
    return wait_command


def _stop_failed_waiter(waiter: process_launch.Popen[bytes]) -> None:
    """Stop a waiter whose pid file could not be written, and reap it."""
    waiter.terminate()
    try:
        waiter.wait(timeout=SIDECAR_SHUTDOWN_TIMEOUT_SECONDS)
    except process_launch.TimeoutExpired:
        waiter.kill()
        waiter.wait()


def _start_tmux_waiter(
    *,
    identity: str,
    session: str,
    cwd: Path,
    command: Sequence[str],
    synapse_bin: str,
    tmux_bin: str = "tmux",
    uri: str,
    token: str | None,
    token_file: str | None = None,
    env: Mapping[str, str],
    first_no_takeover: bool = False,
) -> None:
    """Start the persistent directed waiter for a provider tmux session.

    ``first_no_takeover`` makes the waiter join the session only and never
    displace a live waiter of the same seat.
    """
    pidfile, logfile = _waiter_paths(identity, env)
    if _pid_is_alive(pidfile):
        return

    with logfile.open("ab") as log_handle:
        waiter = process_launch.spawn(
            _waiter_command(
                identity=identity,
                session=session,
                cwd=cwd,
                command=command,
                synapse_bin=synapse_bin,
                tmux_bin=tmux_bin,
                uri=uri,
                token=token,
                token_file=token_file,
                first_no_takeover=first_no_takeover,
            ),
            env=env,
            stdout=log_handle,
            stderr=process_launch.STDOUT,
            start_new_session=True,
        )
    try:
        pidfile.write_text(f"{waiter.pid}\n", encoding="utf-8")
        threading.Thread(target=waiter.wait, name="synapse-waiter-reaper", daemon=True).start()
    except BaseException:
        _stop_failed_waiter(waiter)
        raise


def _attach_tmux_session(
    *,
    session: str,
    tmux_bin: str,
    env: Mapping[str, str],
) -> int:
    """Attach the current terminal to ``session``."""
    command = [tmux_bin, "switch-client" if env.get("TMUX") else "attach-session", "-t", session]
    return process_launch.run_interactive(command, env=env).returncode


def _record_launch(
    identity: str, command: Sequence[str], pid: int, env: Mapping[str, str], *, cwd: Path
) -> None:
    """Keep the record of one launch; say so and go on when it cannot be kept.

    The session matters more than its record: a record that cannot be made or
    written is reported on standard error and the launch continues. An
    environment that names no state or home directory has no place for
    records, and none is written.
    """
    directory = record_dir_for(env)
    if directory is None:
        return
    try:
        write_record(
            directory, make_record(seat=identity, command=command, pid=pid, environ=env, cwd=cwd)
        )
    except (SynapseError, OSError) as exc:
        print(f"synapse worker-session: launch record not written: {exc}", file=sys.stderr)


def _wait_for_provider(provider: process_launch.Popen[bytes]) -> int:
    """Return the child's exit code unless a pending interrupt arrives first.

    ``Popen.wait`` without a timeout blocks in ``waitpid``. That call is
    restarted when a signal arrives, so an interrupt armed on the main thread
    stays pending until the child exits. The exit is then observed and the
    interrupt is lost. A short wait sleeps in a way the armed interrupt wakes,
    so it is raised while the child is still alive.
    """
    while True:
        try:
            return provider.wait(timeout=_PROVIDER_WAIT_SLICE_SECONDS)
        except process_launch.TimeoutExpired:
            continue


def _run_provider(
    command: Sequence[str], env: Mapping[str, str], *, cwd: Path, outcome: WorkerObservation
) -> WorkerExit:
    """Observe one native child; confirmed exit never establishes external effect undo."""
    outcome.observe(OutcomeState.STARTED, "provider_launch_invoked")
    try:
        # The provider is interactive: it keeps this terminal's input and output.
        provider = process_launch.spawn(command, stdin=process_launch.INHERIT, env=env, cwd=cwd)
    except OSError:
        outcome.observe(OutcomeState.NOT_STARTED, "provider_launch_refused")
        raise
    ledger = LauncherRecord("worker-session", environ=env)
    with provider:
        try:
            outcome.observe(OutcomeState.STARTED, "provider_started")
            _record_launch(env["SYN_IDENTITY"], command, provider.pid, env, cwd=cwd)
            ledger.started(provider.pid, identity=env["SYN_IDENTITY"], argv=command, cwd=cwd)
            returncode = _wait_for_provider(provider)
            ledger.ended(returncode)
        except BaseException:
            # An interrupted wait must not leave the provider behind, running or unreaped.
            provider.kill()
            provider.wait()
            ledger.ended(provider.returncode)
            outcome.observe(
                OutcomeState.UNKNOWN,
                "provider_wait_interrupted",
                stop_requested=True,
                stop_confirmed=True,
            )
            raise
    return outcome.finish(returncode)


def _record_started_pane(
    *,
    identity: str,
    command: Sequence[str],
    env: Mapping[str, str],
    tmux_bin: str,
    session: str,
    cwd: Path,
) -> None:
    """Record the pane pid when tmux reports one in time; the launch never waits longer."""
    try:
        pane = process_launch.run(
            [tmux_bin, "display-message", "-p", "-t", session, "#{pane_pid}"],
            timeout=TMUX_PANE_QUERY_TIMEOUT_SECONDS,
            text=True,
            stdout=process_launch.PIPE,
            stderr=process_launch.PIPE,
            env=env,
        ).stdout.strip()
    except process_launch.TimeoutExpired:
        print(
            "synapse worker-session: launch record not written: tmux did not report the pane "
            f"within {TMUX_PANE_QUERY_TIMEOUT_SECONDS:g} seconds",
            file=sys.stderr,
        )
        return
    if pane.isdigit():
        _record_launch(identity, command, int(pane), env, cwd=cwd)


def _run_terminal_tmux_session(
    *,
    identity: str,
    command: Sequence[str],
    env: Mapping[str, str],
    uri: str,
    token: str | None,
    token_file: str | None = None,
    tmux_bin: str,
    synapse_bin: str,
    session: str | None,
    cwd: Path,
) -> int:
    """Run an interactive provider through a persistent tmux-backed terminal."""
    resolved_session = session or _default_tmux_session(identity)
    config = AgentTmuxConfig(
        identity=identity,
        session=resolved_session,
        cwd=cwd,
        agent_command=tuple(command),
        tmux_bin=tmux_bin,
        synapse_bin=synapse_bin,
        uri=uri,
        token=token,
    )
    started = start_session(config)
    if started.returncode != 0:
        print(started.detail)
        return started.returncode
    _record_started_pane(
        identity=identity,
        command=command,
        env=env,
        tmux_bin=tmux_bin,
        session=resolved_session,
        cwd=cwd,
    )
    _start_tmux_waiter(
        identity=identity,
        session=resolved_session,
        cwd=cwd,
        command=command,
        synapse_bin=synapse_bin,
        tmux_bin=tmux_bin,
        uri=uri,
        token=token,
        token_file=token_file,
        env=env,
    )
    return _attach_tmux_session(session=resolved_session, tmux_bin=tmux_bin, env=env)


def _prepare_worker_launch(
    *,
    identity: str,
    project: str | None,
    cwd: Path | None,
    environ: Mapping[str, str] | None,
    outcome_file: Path | None,
) -> tuple[Path, dict[str, str], WorkerObservation]:
    """Resolve the working directory, identity environment, and outcome record."""
    resolved_cwd = Path.cwd() if cwd is None else cwd.absolute()
    env = dict(os.environ if environ is None else environ)
    resolved_project = (project or _project_from_identity(identity)).strip()
    env["SYN_PROJECT"] = resolved_project
    env["SYN_IDENTITY"] = identity.strip()
    outcome = WorkerObservation(outcome_file)
    env[OPERATION_ID_ENV] = outcome.operation_id
    return resolved_cwd, env, outcome


def _launch_terminal_worker(
    *,
    outcome: WorkerObservation,
    env: dict[str, str],
    command: Sequence[str],
    uri: str,
    token: str | None,
    token_file: str | None,
    tmux_bin: str,
    synapse_bin: str,
    session: str | None,
    cwd: Path,
) -> WorkerExit:
    """Run the provider through tmux and report that outcome."""
    env["SYN_TMUX_PROVIDER"] = "1"
    env["SYNAPSE_AUTO_CONNECT"] = "0"
    return outcome.tmux_result(
        lambda: _run_terminal_tmux_session(
            identity=env["SYN_IDENTITY"],
            command=command,
            env=env,
            uri=uri,
            token=token,
            token_file=token_file,
            tmux_bin=tmux_bin,
            synapse_bin=synapse_bin,
            session=session,
            cwd=cwd,
        )
    )


def _launch_restored_worker(
    *,
    outcome: WorkerObservation,
    env: dict[str, str],
    command: Sequence[str],
    uri: str,
    token: str | None,
    token_file: str | None,
    tmux_bin: str,
    synapse_bin: str,
    session: str | None,
    cwd: Path,
    attach: bool = True,
) -> WorkerExit:
    """Start a cut seat again behind its seat holder, and report that outcome.

    The pane runs ``synapse seat-hold``, which also runs the pane's waiter in
    its own process. Only once it holds the seat's name are the pane recorded
    and, unless ``attach`` is false, the terminal attached. A caller with no
    terminal to give the seat passes ``attach`` false.
    """
    env["SYN_TMUX_PROVIDER"] = "1"
    env["SYNAPSE_AUTO_CONNECT"] = "0"
    identity = env["SYN_IDENTITY"]
    resolved = session or _default_tmux_session(identity)

    def after_ready(pane: Sequence[str]) -> int:
        """Record the held pane and attach the terminal; the holder runs the waiter."""
        # The launch record names the holder, not the pane's clean-environment prefix.
        _record_started_pane(
            identity=identity,
            command=without_clean_environment(tuple(pane)),
            env=env,
            tmux_bin=tmux_bin,
            session=resolved,
            cwd=cwd,
        )
        return _attach_tmux_session(session=resolved, tmux_bin=tmux_bin, env=env) if attach else 0

    return outcome.tmux_result(
        lambda: start_restored_seat(
            identity=identity,
            command=command,
            session=resolved,
            cwd=cwd,
            uri=uri,
            token=token,
            token_file=token_file,
            tmux_bin=tmux_bin,
            synapse_bin=synapse_bin,
            env=env,
            after_ready=after_ready,
        )
    )


def _open_arm_sidecar(
    env: dict[str, str],
    *,
    syn_bin: str,
    uri: str,
    token: str | None,
    token_file: str | None,
) -> process_launch.Popen[bytes]:
    """Start the local arm sidecar and return it with its log already closed."""
    arm_cmd = [syn_bin, "arm", "--uri", uri]
    if token:
        arm_cmd.extend(["--token", token])
    if token_file:
        arm_cmd.extend(["--token-file", token_file])
    log_handle = _sidecar_log_path(env["SYN_IDENTITY"], env).open("ab")
    try:
        return process_launch.spawn(
            arm_cmd,
            env=env,
            stdout=log_handle,
            stderr=process_launch.STDOUT,
            start_new_session=True,
        )
    finally:
        log_handle.close()


def _stop_arm_sidecar(sidecar: process_launch.Popen[bytes] | None, timeout: float) -> None:
    """Terminate a live arm sidecar, killing it when it ignores the request."""
    if sidecar is None or sidecar.poll() is not None:
        return
    sidecar.terminate()
    try:
        sidecar.wait(timeout=timeout)
    except process_launch.TimeoutExpired:
        sidecar.kill()
        sidecar.wait()


def run_worker_session(
    *,
    identity: str,
    command: Sequence[str],
    project: str | None = None,
    uri: str = DEFAULT_HUB_URI,
    syn_bin: str = "syn",
    token: str | None = None,
    token_file: str | None = None,
    arm: bool = True,
    terminal_tmux: str = "auto",
    tmux_bin: str = "tmux",
    synapse_bin: str = "synapse",
    tmux_session: str | None = None,
    cwd: Path | None = None,
    environ: Mapping[str, str] | None = None,
    sidecar_shutdown_timeout_seconds: float = SIDECAR_SHUTDOWN_TIMEOUT_SECONDS,
    outcome_file: Path | None = None,
    restore: bool = False,
    attach: bool = True,
) -> WorkerExit:
    """Run ``command`` with ``SYN_PROJECT``/``SYN_IDENTITY`` and an optional waker.

    The provider also receives ``SYN_OPERATION_ID``, the operation id this launch's
    outcome report carries, so it can declare that operation on its claimed task
    (``synapse operation declare``) before its effect.

    The sidecar is a local ``syn arm`` process. It holds a socket and prints wake
    messages, but it does not call a model provider and therefore does not spend
    tokens while waiting. ``cwd`` sets the provider working directory in both
    direct and tmux modes; it defaults to the directory at the time of this call.
    That same directory resolves POSIX executable paths in the launch record.

    ``restore`` starts a seat that a crash or reboot cut: always through tmux,
    and only behind its seat holder (:mod:`synapse_channel.seat_restore`).
    ``attach`` false leaves the restored pane unattached; without ``restore``
    it is refused before anything starts.
    """
    if not command:
        raise ValueError("worker-session requires a provider command")
    if not (attach or restore):
        raise ValueError("worker-session --no-attach needs --restore")
    resolved_cwd, env, outcome = _prepare_worker_launch(
        identity=identity,
        project=project,
        cwd=cwd,
        environ=environ,
        outcome_file=outcome_file,
    )
    if restore or _terminal_tmux_enabled(command=command, mode=terminal_tmux, env=env):
        launch = (
            partial(_launch_restored_worker, attach=attach) if restore else _launch_terminal_worker
        )
        return launch(
            outcome=outcome,
            env=env,
            command=command,
            uri=uri,
            token=token,
            token_file=token_file,
            tmux_bin=tmux_bin,
            synapse_bin=synapse_bin,
            session=tmux_session,
            cwd=resolved_cwd,
        )
    sidecar = (
        _open_arm_sidecar(env, syn_bin=syn_bin, uri=uri, token=token, token_file=token_file)
        if arm
        else None
    )
    try:
        return _run_provider(command, env, cwd=resolved_cwd, outcome=outcome)
    finally:
        _stop_arm_sidecar(sidecar, sidecar_shutdown_timeout_seconds)
