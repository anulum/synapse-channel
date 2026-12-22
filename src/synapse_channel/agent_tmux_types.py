# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — vocabulary for the tmux wake transport
"""Names shared by the tmux wake transport, its registry and its wait loop."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from synapse_channel.client.agent import DEFAULT_HUB_URI
from synapse_channel.core import process_launch

# Command consumers retain the standard result and exception identities.
CompletedProcess = process_launch.CompletedProcess
TimeoutExpired = process_launch.TimeoutExpired

DEFAULT_AGENT_PANE_COMMANDS = frozenset(
    {"codex", "node", "kimi", "claude", "grok", "gemini", "agy", "opencode"}
)
"""Pane command names that, on their own, indicate a live agent stack.

Terminal agents usually run under a shell (``fish``/``bash``), so the live agent
is normally identified from the pane's *start* command rather than its current
command. This set covers the cases where the agent binary is itself the pane
command — every first-class provider binary (Codex, Kimi, Claude, Grok, Gemini,
Antigravity's ``agy``, plus ``node`` for Node-launched stacks) — and it is unioned
with the per-config binary derived from :attr:`AgentTmuxConfig.agent_command`, so a
custom or renamed binary is always detected too.
"""

DEFAULT_SUBMIT_DELAY = 0.4
"""Seconds between the bracketed wake paste and its second safety probe.

The bridge never batches prompt text with Enter. It lets the provider composer
settle, re-captures the pane, and submits only if the exact prompt remains in a
known idle composer with no modal or busy marker. See :func:`inject_wake`.
"""

DEFAULT_WAIT_RETRY_BASE = 1.0
"""Initial backoff, in seconds, after a failed ``synapse wait`` attempt."""

DEFAULT_WAIT_RETRY_CAP = 30.0
"""Maximum backoff, in seconds, between failed ``synapse wait`` attempts."""

DEFAULT_WAIT_RETRY_JITTER = 0.25
"""Fraction of the backoff added as random jitter, in ``[0, jitter]``.

A fleet of wakers that all lose the hub at the same instant — a hub restart — and
retry on the same exponential schedule would reconnect in a synchronised burst.
Spreading each delay by a random fraction de-correlates them so the hub does not
face a thundering herd on recovery.
"""

DEFAULT_PANE_PROBE_INTERVAL = 5.0
"""Seconds a pane bridge may advertise before re-proving its live target."""


class Sleeper(Protocol):
    """Callable compatible with :func:`time.sleep` for injectable tests."""

    def __call__(self, seconds: float, /) -> object:
        """Sleep for ``seconds``."""


class CommandRunner(Protocol):
    """Callable compatible with :func:`subprocess.run` for injectable tests."""

    @abstractmethod
    def __call__(
        self,
        args: Sequence[str],
        *,
        capture_output: bool = False,
        text: bool = False,
        check: bool = False,
        env: Mapping[str, str] | None = None,
    ) -> CompletedProcess[str]:
        """Run ``args`` and return the completed process."""


TMUX_COMMAND_TIMEOUT = 10.0
"""Seconds one tmux control command may take before it is stopped and refused.

The same bound as the restore and worker-session tmux queries. A tmux server that
does not answer by then is never read as "no session": the caller gets
:class:`TimeoutExpired` and fails closed.
"""


def run_tmux_command(
    args: Sequence[str],
    *,
    capture_output: bool = False,
    text: bool = True,
    check: bool = False,
    env: Mapping[str, str] | None = None,
) -> CompletedProcess[str]:
    """Run one tmux control command through the audited launcher, within a deadline.

    This is the production :class:`CommandRunner` of the tmux wake transport.
    Standard input is closed; standard output and error are captured only when
    ``capture_output`` is set and are otherwise shared with this process.

    Parameters
    ----------
    args : Sequence[str]
        The command, executable first; never a shell.
    capture_output : bool, default=False
        Capture standard output and error.
    text : bool, default=True
        Must stay true: every tmux control command is read as text.
    check : bool, default=False
        Raise :class:`process_launch.CalledProcessError` on a non-zero exit.
    env : Mapping[str, str] | None, default=None
        The child's complete environment; this process's when ``None``.

    Returns
    -------
    CompletedProcess[str]
        The exit status and any captured output.

    Raises
    ------
    TimeoutExpired
        When the command did not finish within :data:`TMUX_COMMAND_TIMEOUT`.
    FileNotFoundError
        When the executable does not exist.
    ValueError
        When ``text`` is false.
    """
    if not text:
        raise ValueError("tmux control commands are read as text")
    stream = process_launch.PIPE if capture_output else process_launch.INHERIT
    return process_launch.run(
        args,
        timeout=TMUX_COMMAND_TIMEOUT,
        text=True,
        stdout=stream,
        stderr=stream,
        check=check,
        env=env,
    )


@dataclass(frozen=True)
class AgentTmuxConfig:
    """Configuration for one tmux-backed terminal-agent wake target.

    Attributes
    ----------
    identity : str
        Synapse identity to wake (the agent's own name, not its ``-rx`` waiter).
    session : str
        tmux session target that hosts the agent's pane.
    cwd : Path
        Working directory used when starting the session.
    agent_command : tuple[str, ...], default=("codex",)
        Shell-style command that launches the agent (e.g. ``("codex",)`` or
        ``("kimi",)``). Its first token's basename is also the binary looked for
        when probing whether the pane is running the agent.
    pane_commands : frozenset[str], default=DEFAULT_AGENT_PANE_COMMANDS
        Pane current-command names that count as a live agent on their own.
    tmux_bin : str, default="tmux"
        Executable name of tmux; injectable for testing.
    synapse_bin : str, default="synapse"
        Executable name of the synapse CLI; injectable for testing.
    uri : str, default=DEFAULT_HUB_URI
        Synapse hub URI.
    token : str | None, default=None
        Shared-secret token for a secured hub.
    registry_dir : Path | None, default=None
        Override for the local wake-target registry directory.
    submit_delay : float, default=DEFAULT_SUBMIT_DELAY
        Seconds between the bracketed paste and the second pane-safety probe.
    pane_probe_interval : float, default=DEFAULT_PANE_PROBE_INTERVAL
        Maximum seconds between live pane and identity-binding probes.
    token_file : Path | None, default=None
        Owner-only token file passed to the wait child instead of exposing the
        secret value in its process arguments.
    opencode_editor_readback : bool, default=False
        Opt a new pinned OpenCode mini client into exact native input readback.
        Existing owner clients are never reconfigured or restarted.
    first_no_takeover : bool, default=False
        Register the pane waiter's name without a takeover until one wait has
        held it, so a live waiter is never displaced (see
        :func:`_first_registration`). Such a waiter joins an existing session
        only; it never starts one.
    """

    identity: str
    session: str
    cwd: Path
    agent_command: tuple[str, ...] = ("codex",)
    pane_commands: frozenset[str] = DEFAULT_AGENT_PANE_COMMANDS
    tmux_bin: str = "tmux"
    synapse_bin: str = "synapse"
    uri: str = DEFAULT_HUB_URI
    token: str | None = None
    registry_dir: Path | None = None
    submit_delay: float = DEFAULT_SUBMIT_DELAY
    pane_probe_interval: float = DEFAULT_PANE_PROBE_INTERVAL
    token_file: Path | None = None
    opencode_editor_readback: bool = False
    first_no_takeover: bool = False


@dataclass(frozen=True)
class AgentTmuxWakeResult:
    """Result returned by tmux start and wake operations."""

    injected: bool
    started: bool
    returncode: int
    detail: str


@dataclass(frozen=True)
class AgentTmuxStatus:
    """Health snapshot for one tmux-backed terminal-agent wake target."""

    identity: str
    session: str
    session_exists: bool
    pane_command: str | None
    pane_start_command: str | None
    agent_active: bool
    binding_valid: bool = False
    binding_detail: str = "session binding was not verified"
    pane_state: str = "unknown"
    pending_wake: bool = False
    pending_since: float | None = None
    compatibility_aligned: bool = False
    compatibility_detail: str = "provider compatibility was not evaluated"
    last_wake_outcome: str | None = None
    submit_retried: bool = False
