# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — CLI for the generic tmux-backed agent wake transport
"""Command-line wiring for the tmux-backed terminal-agent wake transport.

Registers ``synapse agent-tmux`` and, through :func:`register_parsers`, the
Codex-named ``synapse codex-tmux`` alias. Both share one command handler and one
configuration builder; they differ only in the subcommand name and the
``--agent-command``/``--codex-command`` flag spelling, which both resolve to the
same ``agent_command`` destination.
"""

from __future__ import annotations

import argparse
import shlex
import sys
from abc import abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from synapse_channel.agent_tmux import inject_wake, start_session, status
from synapse_channel.agent_tmux_registry import holds_unrecorded_wake, log_line, write_kept_entry
from synapse_channel.agent_tmux_types import (
    DEFAULT_PANE_PROBE_INTERVAL,
    DEFAULT_SUBMIT_DELAY,
    AgentTmuxConfig,
    AgentTmuxStatus,
    AgentTmuxWakeResult,
)
from synapse_channel.agent_tmux_wait import wait_and_wake
from synapse_channel.cli_parser_types import SubParsers as _SubParsers
from synapse_channel.client.agent import default_hub_uri
from synapse_channel.core import process_launch
from synapse_channel.core.private_dir import PrivateDirError
from synapse_channel.terminal_text import terminal_text

Starter = Callable[[AgentTmuxConfig], AgentTmuxWakeResult]
Injector = Callable[[AgentTmuxConfig], AgentTmuxWakeResult]
StatusRunner = Callable[[AgentTmuxConfig], AgentTmuxStatus]


class Waiter(Protocol):
    """Callable compatible with the wait-and-wake runner."""

    @abstractmethod
    def __call__(
        self,
        config: AgentTmuxConfig,
        *,
        max_wakes: int | None,
        max_wait_failures: int | None,
    ) -> int:
        """Run the wait loop for ``config``."""


def _config_from_args(args: argparse.Namespace) -> AgentTmuxConfig:
    """Build a tmux wake configuration from parsed CLI args."""
    return AgentTmuxConfig(
        identity=args.identity,
        session=args.session,
        cwd=args.cwd,
        agent_command=tuple(shlex.split(args.agent_command)),
        tmux_bin=args.tmux_bin,
        synapse_bin=args.synapse_bin,
        uri=args.uri,
        token=args.token,
        token_file=(
            Path(args.token_file) if getattr(args, "token_file", None) is not None else None
        ),
        submit_delay=args.submit_delay,
        pane_probe_interval=getattr(args, "pane_probe_interval", DEFAULT_PANE_PROBE_INTERVAL),
        opencode_editor_readback=getattr(args, "opencode_editor_readback", False),
        first_no_takeover=getattr(args, "first_no_takeover", False),
    )


def _print_wake_result(result: AgentTmuxWakeResult) -> None:
    """Print a compact wake operation result."""
    print(result.detail or ("ok" if result.returncode == 0 else "failed"))


def _print_status(snapshot: AgentTmuxStatus) -> None:
    """Print a compact status snapshot."""
    print(f"identity: {snapshot.identity}")
    print(f"tmux session: {'online' if snapshot.session_exists else 'missing'}")
    print(f"session binding: {'verified' if snapshot.binding_valid else 'refused'}")
    print(f"binding detail: {snapshot.binding_detail}")
    command = snapshot.pane_command or "unknown"
    print(f"pane command: {command}")
    print(f"agent pane: {'active' if snapshot.agent_active else 'inactive'}")
    print(f"pane readiness: {snapshot.pane_state}")
    print(f"pending wake: {'yes' if snapshot.pending_wake else 'no'}")
    if snapshot.pending_since is not None:
        print(f"pending since: {snapshot.pending_since:.3f}")
    if snapshot.last_wake_outcome is not None:
        print(f"last wake outcome: {snapshot.last_wake_outcome}")
    print(f"submit retried: {'yes' if snapshot.submit_retried else 'no'}")
    alignment = "aligned" if snapshot.compatibility_aligned else "degraded"
    print(f"provider compatibility: {alignment}")
    print(f"compatibility detail: {snapshot.compatibility_detail}")


def _cmd_agent_tmux(
    args: argparse.Namespace,
    *,
    starter: Starter = start_session,
    injector: Injector = inject_wake,
    status_runner: StatusRunner = status,
    waiter: Waiter = wait_and_wake,
) -> int:
    """Dispatch ``synapse agent-tmux`` / ``codex-tmux`` subcommands.

    A tmux that does not answer in time, a missing executable, or a registry that is
    refused for good, ends any subcommand with one line on standard error and exit
    ``2``. A registry that takes no entry for now, as on a full disk, ends none.
    """
    config = _config_from_args(args)
    try:
        code = _dispatch(
            args,
            config,
            starter=starter,
            injector=injector,
            status_runner=status_runner,
            waiter=waiter,
        )
        return code if write_kept_entry(config) else _report_unwritten_entry(config, code)
    except process_launch.TimeoutExpired as exc:
        print(f"agent-tmux: tmux did not answer within {exc.timeout:g} s", file=sys.stderr)
    except FileNotFoundError as exc:
        missing = terminal_text(str(exc.filename))
        print(f"agent-tmux: {exc.strerror or 'not found'}: {missing}", file=sys.stderr)
    except (OSError, PrivateDirError) as exc:
        print(f"agent-tmux: {terminal_text(exc)}", file=sys.stderr)
    return 2


def _report_unwritten_entry(config: AgentTmuxConfig, code: int) -> int:
    """Say what ends with this command because storage never took its registry entry.

    A queued wake that only this process knows is lost with it, so the command then
    fails; nothing else in the entry changes what the command did.
    """
    who = f"agent-tmux {terminal_text(config.identity)}"
    if holds_unrecorded_wake(config):
        log_line(
            f"{who}: the queued wake ends with this command, because it could not be "
            "recorded; wake the pane again once the registry can be written"
        )
        return code or 1
    log_line(
        f"{who}: this command ends before its registry entry could be written; no wake is lost"
    )
    return code


def _dispatch(
    args: argparse.Namespace,
    config: AgentTmuxConfig,
    *,
    starter: Starter,
    injector: Injector,
    status_runner: StatusRunner,
    waiter: Waiter,
) -> int:
    """Run one subcommand and return its exit status."""
    if args.agent_tmux_command == "start":
        result = starter(config)
        _print_wake_result(result)
        return result.returncode
    if args.agent_tmux_command == "wake":
        result = injector(config)
        _print_wake_result(result)
        return result.returncode
    if args.agent_tmux_command == "status":
        snapshot = status_runner(config)
        _print_status(snapshot)
        return (
            0 if snapshot.session_exists and snapshot.binding_valid and snapshot.agent_active else 1
        )
    if args.agent_tmux_command == "wait":
        # A waiter that must not take its name over joins an existing session only.
        start_result = None if config.first_no_takeover else starter(config)
        if start_result is not None and start_result.returncode != 0:
            _print_wake_result(start_result)
            return start_result.returncode
        snapshot = status_runner(config)
        if not snapshot.session_exists or not snapshot.binding_valid or not snapshot.agent_active:
            _print_status(snapshot)
            return 1
        return waiter(config, max_wakes=args.max_wakes, max_wait_failures=args.max_wait_failures)
    print("agent-tmux requires a subcommand")
    return 2


def _add_common_args(
    parser: argparse.ArgumentParser, *, command_flag: str, command_default: str, command_help: str
) -> None:
    """Add common target options to one wake subcommand."""
    parser.add_argument("--identity", required=True, help="Synapse identity to wake.")
    parser.add_argument(
        "--opencode-editor-readback",
        action="store_true",
        help=(
            "Configure exact native input readback for a new pinned OpenCode --mini client; "
            "existing clients are preserved. Use the same flag for wake and wait."
        ),
    )
    parser.add_argument("--session", required=True, help="tmux session target.")
    parser.add_argument("--cwd", type=Path, default=Path.cwd(), help="Agent working directory.")
    parser.add_argument(
        command_flag,
        dest="agent_command",
        default=command_default,
        help=command_help,
    )
    parser.add_argument(
        "--pane-probe-interval",
        type=float,
        default=DEFAULT_PANE_PROBE_INTERVAL,
        help=(
            "Maximum seconds the pane bridge stays registered before rechecking "
            "the tmux session, exact identity binding, and agent pane."
        ),
    )
    parser.add_argument("--tmux-bin", default="tmux", help="tmux executable.")
    parser.add_argument("--synapse-bin", default="synapse", help="synapse executable.")
    parser.add_argument("--uri", default=default_hub_uri(), help="Synapse hub URI.")
    parser.add_argument("--token", default=None, help="Shared-secret token for a secured hub.")
    parser.add_argument(
        "--token-file",
        default=None,
        help="Read the shared-secret token from an owner-only file.",
    )
    parser.add_argument(
        "--submit-delay",
        type=float,
        default=DEFAULT_SUBMIT_DELAY,
        help=(
            "Seconds between the bracketed wake paste and the second idle-pane "
            "safety probe before Enter may be submitted."
        ),
    )


def register_parsers(
    subparsers: _SubParsers,
    *,
    command_name: str,
    command_help: str,
    command_flag: str,
    command_default: str,
    command_flag_help: str,
) -> None:
    """Register one wake subparser group (``agent-tmux`` or ``codex-tmux``).

    Parameters
    ----------
    subparsers : _SubParsers
        The top-level ``synapse`` subparser registry.
    command_name : str
        Subcommand name to expose (e.g. ``agent-tmux`` or ``codex-tmux``).
    command_help : str
        Group help text for the subcommand.
    command_flag : str
        Launch-command flag spelling (e.g. ``--agent-command``).
    command_default : str
        Default launch command when the flag is omitted.
    command_flag_help : str
        Help text for the launch-command flag.
    """
    group = subparsers.add_parser(command_name, help=command_help)
    nested = group.add_subparsers(dest="agent_tmux_command", required=True)

    def _common(parser: argparse.ArgumentParser) -> None:
        _add_common_args(
            parser,
            command_flag=command_flag,
            command_default=command_default,
            command_help=command_flag_help,
        )

    start = nested.add_parser("start", help="Start or verify the agent tmux session.")
    _common(start)
    start.set_defaults(func=_cmd_agent_tmux)

    wake = nested.add_parser("wake", help="Inject the fixed wake prompt into the tmux pane.")
    _common(wake)
    wake.set_defaults(func=_cmd_agent_tmux)

    status_parser = nested.add_parser("status", help="Report tmux and agent pane health.")
    _common(status_parser)
    status_parser.set_defaults(func=_cmd_agent_tmux)

    wait = nested.add_parser(
        "wait", help="Start and verify the tmux agent pane, then wait on Synapse to wake it."
    )
    _common(wait)
    wait.add_argument(
        "--max-wakes",
        type=int,
        default=None,
        help="Stop after N wakes; omit to run until interrupted.",
    )
    wait.add_argument(
        "--max-wait-failures",
        type=int,
        default=None,
        help=(
            "Give up after N consecutive failed waits; omit to retry the hub "
            "indefinitely with backoff (the counter resets on every wake)."
        ),
    )
    wait.add_argument(
        "--first-no-takeover",
        action="store_true",
        help=(
            "Join an existing session only, and register the pane waiter's name without a "
            "takeover until one wait has held it: exit 6 when a live waiter holds it."
        ),
    )
    wait.set_defaults(func=_cmd_agent_tmux)


def add_parsers(subparsers: _SubParsers) -> None:
    """Register the generic ``agent-tmux`` subparser group."""
    register_parsers(
        subparsers,
        command_name="agent-tmux",
        command_help="Keep a terminal-agent tmux session wakeable from Synapse messages.",
        command_flag="--agent-command",
        command_default="codex",
        command_flag_help=(
            "Shell-style command used when starting the tmux session "
            "(e.g. codex or kimi); defaults to codex."
        ),
    )
