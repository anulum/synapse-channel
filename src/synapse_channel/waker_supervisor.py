# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — active-waker runtime and systemd watchdog
"""Run an active terminal waker under a truthful systemd watchdog contract."""

from __future__ import annotations

import os
from abc import abstractmethod
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from synapse_channel.agent_tmux_types import AgentTmuxConfig
from synapse_channel.agent_tmux_wait import wait_and_wake
from synapse_channel.core.systemd_notify import systemd_notify as systemd_notify
from synapse_channel.service_templates import WAKER_WATCHDOG_SECONDS
from synapse_channel.waker_config import DESIRED_INHIBITED, load_waker_config
from synapse_channel.waker_transition import transition_state

INHIBITED_EXIT_CODE = 78
"""Exit code reserved for an explicit persistent operator or agent inhibit."""

RELOAD_EXIT_CODE = 75
"""Temporary exit that asks systemd to restart with a newer armed generation."""


class _ControlChange(RuntimeError):
    """Internal main-loop signal for a durable desired-state change."""

    def __init__(self, exit_code: int) -> None:
        self.exit_code = exit_code


class WakeRunner(Protocol):
    """Callable compatible with the active tmux wake loop."""

    @abstractmethod
    def __call__(
        self,
        config: AgentTmuxConfig,
        *,
        max_wakes: int | None,
        max_wait_failures: int | None,
        heartbeat: Callable[[], None] | None,
    ) -> int:
        """Run the active wake loop for ``config``."""


def _ready(generation: int) -> str:
    """Return the message that the waker is armed, with the watchdog that a cycle needs.

    A unit of an earlier version still names a shorter one. systemd takes the longer one
    from this message. Without a watchdog in the unit nothing asks for one.
    """
    message = f"READY=1\nSTATUS=armed generation {generation}"
    if "WATCHDOG_USEC" in os.environ:
        message += f"\nWATCHDOG_USEC={WAKER_WATCHDOG_SECONDS * 1_000_000}"
    return message


def run_waker(
    identity: str,
    *,
    home: Path | None = None,
    wake_runner: WakeRunner = wait_and_wake,
    notifier: Callable[[str], bool] = systemd_notify,
) -> int:
    """Run the configured active bridge until stopped or fatally refused."""
    config = load_waker_config(identity, home=home)
    if transition_state(identity, home=home, generation=config.generation) == "uncertain":
        print(f"waker {identity} requires explicit recovery of an uncertain control operation")
        return INHIBITED_EXIT_CODE
    if config.desired_state == DESIRED_INHIBITED:
        print(
            f"waker {identity} is inhibited at generation {config.generation}: "
            f"{config.inhibit_reason or 'no reason recorded'}"
        )
        return INHIBITED_EXIT_CODE
    notifier(_ready(config.generation))

    def heartbeat() -> None:
        current = load_waker_config(identity, home=home)
        if transition_state(identity, home=home, generation=current.generation) == "uncertain":
            raise _ControlChange(INHIBITED_EXIT_CODE)
        if current.desired_state == DESIRED_INHIBITED:
            raise _ControlChange(INHIBITED_EXIT_CODE)
        if current.generation != config.generation:
            raise _ControlChange(RELOAD_EXIT_CODE)
        notifier("WATCHDOG=1")

    try:
        try:
            return wake_runner(
                config.agent_tmux_config(),
                max_wakes=None,
                max_wait_failures=None,
                heartbeat=heartbeat,
            )
        except _ControlChange as change:
            return change.exit_code
    finally:
        notifier("STOPPING=1")
