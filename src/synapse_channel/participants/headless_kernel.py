# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — provider-neutral headless subprocess execution kernel
"""Common execution semantics for bus-owned headless provider processes.

Provider drivers keep their argv construction, context placement, resume rules,
and output parser.  This kernel owns only the behaviour that must be identical:
identity/channel projection, binary health, bounded subprocess execution,
process-failure conversion, typed result construction, and off-loop dispatch.
OpenCode is deliberately excluded because its attach/auth/stream contract is a
separate execution model rather than one of these stateless command turns.
"""

from __future__ import annotations

import asyncio
import shutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

from synapse_channel.core import process_launch
from synapse_channel.participants.envelope import (
    TurnRequest,
    TurnResult,
    build_turn_result,
    error_turn_result,
    stamp_model,
)
from synapse_channel.participants.participant import ParticipantChannel, ParticipantHealth
from synapse_channel.participants.process_error import (
    format_process_failure,
    format_process_start_failure,
)
from synapse_channel.participants.stream_json import StreamOutcome

CommandRunner = Callable[..., process_launch.CompletedProcess[str]]
"""Callable compatible with :func:`subprocess.run` for injectable tests."""


def _run_command(
    argv: Sequence[str],
    *,
    capture_output: bool,
    text: Literal[True],
    check: bool,
    timeout: float,
    input: str | None = None,
) -> process_launch.CompletedProcess[str]:
    """Run one provider through the audited launcher and preserve its stdin mode."""
    stream = process_launch.PIPE if capture_output else process_launch.INHERIT
    return process_launch.run(
        argv,
        timeout=timeout,
        text=text,
        check=check,
        input=input,
        stdin=process_launch.INHERIT,
        stdout=stream,
        stderr=stream,
    )


DEFAULT_COMMAND_RUNNER: CommandRunner = _run_command
"""The audited runner used by the production headless drivers."""


CompletedParser = Callable[[process_launch.CompletedProcess[str]], StreamOutcome]
"""Provider-owned adapter from a completed process to one stream outcome."""


class CliOptionRefused(ValueError):
    """A headless CLI option value was refused before subprocess launch."""


def validate_cli_flag_value(
    value: str,
    *,
    field: str,
    allow_spaces: bool = False,
    allow_leading_dash: bool = False,
) -> str:
    """Reject flag-like or control-bearing CLI option values before subprocess launch."""
    if not value:
        return ""
    if not allow_leading_dash and value.startswith("-"):
        raise CliOptionRefused(f"{field} must not start with '-'")
    for ch in value:
        if ord(ch) < 32 or ord(ch) == 127 or (not allow_spaces and ch.isspace()):
            msg = f"{field} must not contain control or disallowed whitespace characters"
            raise CliOptionRefused(msg)
    return value


@dataclass(frozen=True)
class HeadlessExecutionKernel:
    """Provider-neutral process boundary for one headless participant."""

    identity: str
    provider: str
    model: str
    binary: str
    runner: CommandRunner
    timeout: float
    timeout_subject: str = "headless"
    health_available_suffix: str = ""

    @property
    def channel(self) -> ParticipantChannel:
        """Return the shared headless participant channel."""
        return ParticipantChannel.HEADLESS

    def health(self) -> ParticipantHealth:
        """Report whether the configured provider binary resolves on ``PATH``."""
        resolved = shutil.which(self.binary)
        return ParticipantHealth(
            identity=self.identity,
            channel=self.channel,
            available=resolved is not None,
            detail=(
                f"{self.provider} binary at {resolved}{self.health_available_suffix}"
                if resolved is not None
                else f"{self.provider} binary {self.binary!r} not found on PATH"
            ),
        )

    def run_turn(
        self,
        request: TurnRequest,
        *,
        argv: Sequence[str],
        parser: CompletedParser,
        empty_stdin: bool,
    ) -> TurnResult:
        """Run one provider command and convert every process outcome to a turn result."""
        kwargs: dict[str, object] = {
            "capture_output": True,
            "text": True,
            "check": False,
            "timeout": self.timeout,
        }
        if empty_stdin:
            kwargs["input"] = ""
        try:
            completed = self.runner(argv, **kwargs)
        except process_launch.TimeoutExpired:
            return error_turn_result(
                participant=self.identity,
                channel=self.channel,
                request=request,
                reason=f"{self.timeout_subject} turn exceeded {self.timeout:g}s timeout",
            )
        except (OSError, ValueError, process_launch.SubprocessError) as exc:
            return error_turn_result(
                participant=self.identity,
                channel=self.channel,
                request=request,
                reason=format_process_start_failure(binary=self.binary, error=exc),
            )
        outcome = parser(completed)
        if completed.returncode != 0 and outcome.answer == "":
            return error_turn_result(
                participant=self.identity,
                channel=self.channel,
                request=request,
                reason=format_process_failure(
                    provider=self.provider,
                    binary=self.binary,
                    returncode=completed.returncode,
                    stderr=completed.stderr or "",
                ),
            )
        return build_turn_result(
            participant=self.identity,
            channel=self.channel,
            request=request,
            outcome=outcome,
        )

    def run_built_turn(
        self,
        request: TurnRequest,
        *,
        build_argv: Callable[[], Sequence[str]],
        parser: CompletedParser,
        empty_stdin: bool,
    ) -> TurnResult:
        """Build argv and run one turn, returning an error result on refused CLI options."""
        try:
            argv = build_argv()
        except CliOptionRefused as exc:
            return error_turn_result(
                participant=self.identity,
                channel=self.channel,
                request=request,
                reason=str(exc),
            )
        return self.run_turn(request=request, argv=argv, parser=parser, empty_stdin=empty_stdin)

    async def take_turn(
        self,
        run_turn: Callable[[TurnRequest], TurnResult],
        request: TurnRequest,
    ) -> TurnResult:
        """Execute the blocking provider turn in a worker thread and stamp its model."""
        result = await asyncio.to_thread(run_turn, request)
        return stamp_model(result, self.model)
