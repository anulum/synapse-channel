# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — pinned OpenCode headless participant
"""Drive source-verified OpenCode 1.18.32 locally or through ``run --attach``."""

from __future__ import annotations

import asyncio
import os
import shutil
from abc import abstractmethod
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Protocol

from synapse_channel.core import process_launch
from synapse_channel.participants.envelope import (
    TurnRequest,
    TurnResult,
    build_turn_result,
    error_turn_result,
    stamp_model,
)
from synapse_channel.participants.headless_kernel import (
    CliOptionRefused,
    validate_cli_flag_value,
)
from synapse_channel.participants.opencode_auth import load_password_file, validate_endpoint
from synapse_channel.participants.opencode_stream import (
    OPENCODE_SCHEMA_VERIFIED,
    OPENCODE_SCHEMA_VERSION,
    parse_opencode_stream,
)
from synapse_channel.participants.participant import ParticipantChannel, ParticipantHealth
from synapse_channel.participants.process_error import (
    format_process_failure,
    format_process_start_failure,
)

DEFAULT_BINARY = "opencode"
DEFAULT_TIMEOUT = 600.0


class CommandRunner(Protocol):
    """Subprocess runner interface used at the OpenCode process boundary."""

    @abstractmethod
    def __call__(
        self,
        args: Sequence[str],
        *,
        capture_output: bool,
        text: bool,
        check: bool,
        timeout: float | None,
        input: str | None = None,
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> process_launch.CompletedProcess[str]:
        """Run one argv without a shell and return its completed process."""


def compose_opencode_prompt(context: str, prompt: str) -> str:
    """Prepend fenced participant context when OpenCode has no separate system input."""
    return prompt if not context else f"{context}\n\n----- TASK -----\n\n{prompt}"


def build_opencode_argv(
    *,
    prompt: str,
    directory: Path,
    binary: str = DEFAULT_BINARY,
    model: str = "",
    resume_session: str = "",
    attach: str = "",
    thinking: bool = False,
) -> list[str]:
    """Build one safe OpenCode JSONL invocation; never enable ``--auto``."""
    validate_cli_flag_value(model, field="model", allow_spaces=True)
    validate_cli_flag_value(resume_session, field="resume_session")
    validate_cli_flag_value(attach, field="attach")
    argv = [binary, "run", "--format", "json", "--dir", str(directory)]
    if model:
        argv.extend(["--model", model])
    if resume_session:
        argv.extend(["--session", resume_session])
    if attach:
        argv.extend(["--attach", attach])
    if thinking:
        argv.append("--thinking")
    if prompt.startswith("-"):
        argv.append("--")
    argv.append(prompt)
    return argv


class OpenCodeParticipant:
    """A pinned OpenCode CLI participant for local and attached server turns."""

    def __init__(
        self,
        identity: str,
        *,
        directory: str | Path = ".",
        model: str = "",
        binary: str = DEFAULT_BINARY,
        attach: str = "",
        username: str = "opencode",
        password_file: str | None = None,
        allow_insecure_http: bool = False,
        thinking: bool = False,
        runner: CommandRunner | None = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self._identity = identity
        self._directory = Path(directory).expanduser().resolve()
        self._model = model
        self._binary = binary
        self._attach = (
            validate_endpoint(attach, allow_insecure_http=allow_insecure_http) if attach else ""
        )
        self._username = username
        self._password_file = password_file
        self._thinking = thinking
        self._runner = runner
        self._timeout = timeout

    @property
    def identity(self) -> str:
        """Return the participant identity."""
        return self._identity

    @property
    def channel(self) -> ParticipantChannel:
        """Return the headless transport channel."""
        return ParticipantChannel.HEADLESS

    def _run_cli(
        self, argv: Sequence[str], *, timeout: float, env: Mapping[str, str] | None = None
    ) -> process_launch.CompletedProcess[str]:
        """Capture an OpenCode command with empty stdin in the project directory."""
        cwd = str(self._directory)
        if self._runner is None:
            return process_launch.run(
                argv,
                timeout=timeout,
                text=True,
                input="",
                stdout=process_launch.PIPE,
                stderr=process_launch.PIPE,
                cwd=cwd,
                env=env,
            )
        return self._runner(
            argv,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
            input="",
            cwd=cwd,
            env=env,
        )

    def _probe(self, *, require_local: bool) -> tuple[str, str]:
        """Return the probed executable and a safe refusal, empty on success.

        A supplied runner may provide its own executable for a turn. Local
        readiness and native turns use the launcher's project-relative lookup.
        """
        binary = self._binary
        try:
            if require_local:
                if not self._directory.is_dir():
                    return "", "OpenCode project directory is unavailable"
                candidate = process_launch.resolve_argv([binary], cwd=self._directory)[0]
                executable = shutil.which(candidate)
                if executable is None:
                    raise FileNotFoundError(candidate)
                # A Windows PATH lookup can return a path relative to this
                # process. Anchor it before the launcher applies the project cwd.
                binary = str(Path(executable).absolute())
            completed = self._run_cli([binary, "--version"], timeout=min(self._timeout, 10.0))
        except (OSError, ValueError, process_launch.SubprocessError) as exc:
            return "", format_process_start_failure(binary=DEFAULT_BINARY, error=exc)
        version = (completed.stdout or "").strip() if completed.returncode == 0 else ""
        if version != OPENCODE_SCHEMA_VERSION or not OPENCODE_SCHEMA_VERIFIED:
            return "", f"OpenCode is outside verified schema {OPENCODE_SCHEMA_VERSION}"
        return binary, ""

    def health(self) -> ParticipantHealth:
        """Require both a resolvable local binary and the exact verified emitter version."""
        binary, refusal = self._probe(require_local=True)
        detail = refusal or f"opencode {OPENCODE_SCHEMA_VERSION} at {binary}"
        return ParticipantHealth(self._identity, self.channel, not refusal, detail)

    def _environment(self) -> Mapping[str, str] | None:
        if not self._attach or not self._password_file:
            return None
        environment = dict(os.environ)
        environment["OPENCODE_SERVER_USERNAME"] = self._username
        environment["OPENCODE_SERVER_PASSWORD"] = load_password_file(self._password_file)
        return environment

    def _build_turn_argv(self, request: TurnRequest, binary: str) -> list[str] | TurnResult:
        """Build validated OpenCode argv or return a refused error result."""
        try:
            return build_opencode_argv(
                prompt=compose_opencode_prompt(request.context, request.prompt),
                directory=self._directory,
                binary=binary,
                model=self._model,
                resume_session=request.resume_session,
                attach=self._attach,
                thinking=self._thinking,
            )
        except CliOptionRefused as exc:
            return error_turn_result(
                participant=self._identity,
                channel=self.channel,
                request=request,
                reason=str(exc),
            )

    def run_turn(self, request: TurnRequest) -> TurnResult:
        """Run one exact-version JSONL turn and normalize its typed result."""
        binary, refusal = self._probe(require_local=self._runner is None)
        if refusal:
            return error_turn_result(
                participant=self._identity, channel=self.channel, request=request, reason=refusal
            )
        built = self._build_turn_argv(request, binary)
        if not isinstance(built, list):
            return built
        argv = built
        try:
            completed = self._run_cli(argv, timeout=self._timeout, env=self._environment())
        except process_launch.TimeoutExpired:
            return error_turn_result(
                participant=self._identity,
                channel=self.channel,
                request=request,
                reason=f"headless turn exceeded {self._timeout:g}s timeout",
            )
        except (OSError, ValueError, process_launch.SubprocessError) as exc:
            return error_turn_result(
                participant=self._identity,
                channel=self.channel,
                request=request,
                reason=format_process_start_failure(binary=self._binary, error=exc),
            )
        outcome = parse_opencode_stream((completed.stdout or "").splitlines())
        if completed.returncode != 0:
            return error_turn_result(
                participant=self._identity,
                channel=self.channel,
                request=request,
                reason=format_process_failure(
                    provider="opencode",
                    binary=self._binary,
                    returncode=completed.returncode,
                    stderr=completed.stderr or "",
                ),
            )
        return build_turn_result(
            participant=self._identity, channel=self.channel, request=request, outcome=outcome
        )

    async def take_turn(self, request: TurnRequest) -> TurnResult:
        """Run the blocking process boundary in a worker thread."""
        return stamp_model(await asyncio.to_thread(self.run_turn, request), self._model)
