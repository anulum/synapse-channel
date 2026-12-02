# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — headless Kimi CLI participant driver
"""Drive a Kimi CLI session headlessly as a bus participant.

A third concrete :class:`~synapse_channel.participants.participant.Participant`, alongside the
Claude and Codex drivers, on the ``HEADLESS`` channel: the bus owns the invocation, spawning
``kimi --print --output-format stream-json`` (adding ``-r <id>`` to continue a session) and
reading its JSONL message stream.

Three contract differences from the Claude driver, all handled here and worth stating:

- **No system-prompt channel.** Kimi has no ``--append-system-prompt`` equivalent, so the
  shared bus context (role, ground rules, and any fenced peer contribution) is prepended to
  the turn's prompt under a clear separator, as the Codex driver does. The peer-injection
  fence labels peer text as data; it does not prove model resistance to prompt injection.
- **Planning requested by default.** The driver passes ``--plan`` unless configured
  otherwise. This is a vendor-mode request, not a SYNAPSE filesystem sandbox.
  Effective tool permissions and external effects need qualification against the
  installed CLI, configuration and session.
- **No reported cost.** Kimi emits no monetary cost, so every Kimi
  :class:`~synapse_channel.participants.envelope.TurnResult` carries ``cost_usd == 0.0`` and a
  conversation's cost budget cannot bound a Kimi turn — only the round cap can.

Kimi persists sessions on disk by default and prints the resume token to stderr, so a
:class:`~synapse_channel.participants.continuity.ContinuitySeat` resumes a Kimi participant
without any extra persistence flag. As with the other headless drivers, the heavy logic is a
synchronous, dependency-injected :meth:`KimiParticipant.run_turn` (hermetically testable with
a fake runner) and the async :meth:`KimiParticipant.take_turn` is a thin
``asyncio.to_thread`` wrapper. A missing binary, a non-zero exit with no answer, or a timeout
becomes an error result, never a raised exception.
"""

from __future__ import annotations

# The Kimi CLI is this module's controlled subprocess boundary; argv is built from typed
# fields and never from a shell string.
import subprocess  # nosec B404 # fixed argument vectors only, never a shell

from synapse_channel.participants.envelope import TurnRequest, TurnResult
from synapse_channel.participants.headless_kernel import (
    CommandRunner,
    HeadlessExecutionKernel,
    validate_cli_flag_value,
)
from synapse_channel.participants.kimi_stream import parse_kimi_stream
from synapse_channel.participants.participant import ParticipantChannel, ParticipantHealth

DEFAULT_BINARY = "kimi"
"""Default Kimi executable name resolved on ``PATH``."""

DEFAULT_TIMEOUT = 600.0
"""Default wall-clock ceiling, in seconds, for one headless turn."""


def compose_kimi_prompt(context: str, prompt: str) -> str:
    """Combine shared context and the turn prompt into one Kimi prompt.

    Kimi has no separate system channel, so the context is prepended to the prompt under a
    separator. When there is no context the prompt is returned unchanged.

    Parameters
    ----------
    context : str
        Shared framing (role, ground rules, fenced peer contributions).
    prompt : str
        The turn's question.

    Returns
    -------
    str
        ``context`` then the prompt, or just the prompt when context is empty.
    """
    if not context:
        return prompt
    return f"{context}\n\n----- TASK -----\n\n{prompt}"


def build_kimi_argv(
    *,
    prompt: str,
    binary: str = DEFAULT_BINARY,
    model: str = "",
    resume_session: str = "",
    plan_mode: bool = True,
) -> list[str]:
    """Build the headless Kimi command line for one turn.

    Parameters
    ----------
    prompt : str
        The fully composed prompt (see :func:`compose_kimi_prompt`), passed via ``-p``.
    binary : str, optional
        The Kimi executable name or path.
    model : str, optional
        Model id for ``--model``; omitted when empty so the provider default applies.
    resume_session : str, optional
        Session id to resume via ``-r <id>``; omitted when empty to start fresh. Kimi
        persists sessions by default, so no extra flag is needed to make a turn resumable.
    plan_mode : bool, optional
        Request plan mode (``--plan``), enabled by default. Disabling it omits the
        flag; neither setting independently verifies the provider's effective permissions.

    Returns
    -------
    list[str]
        The argv, always requesting JSONL output with ``--print --output-format stream-json``.
    """
    validate_cli_flag_value(model, field="model", allow_spaces=True)
    validate_cli_flag_value(resume_session, field="resume_session")
    argv = [binary, "--print", "--output-format", "stream-json"]
    if plan_mode:
        argv.append("--plan")
    if model:
        argv += ["--model", model]
    if resume_session:
        argv += ["-r", resume_session]
    if prompt.startswith("-"):
        argv.append(f"-p{prompt}")
    else:
        argv += ["-p", prompt]
    return argv


class KimiParticipant:
    """A Kimi CLI session driven headlessly as a uniform bus participant.

    Parameters
    ----------
    identity : str
        The participant's bus identity.
    model : str, optional
        Model id passed to every turn; empty uses the provider default.
    binary : str, optional
        Kimi executable name or path.
    runner : CommandRunner, optional
        Subprocess runner; injectable so tests drive turns with a fake, never a real model
        call.
    timeout : float, optional
        Per-turn wall-clock ceiling, in seconds.
    plan_mode : bool, optional
        Whether turns request plan mode (see :func:`build_kimi_argv`); true by default.
    """

    def __init__(
        self,
        identity: str,
        *,
        model: str = "",
        binary: str = DEFAULT_BINARY,
        runner: CommandRunner = subprocess.run,
        timeout: float = DEFAULT_TIMEOUT,
        plan_mode: bool = True,
    ) -> None:
        self._kernel = HeadlessExecutionKernel(
            identity=identity,
            provider="kimi",
            model=model,
            binary=binary,
            runner=runner,
            timeout=timeout,
        )
        self._plan_mode = plan_mode

    @property
    def identity(self) -> str:
        """Return the participant's bus identity."""
        return self._kernel.identity

    @property
    def channel(self) -> ParticipantChannel:
        """Return :attr:`ParticipantChannel.HEADLESS`."""
        return self._kernel.channel

    def health(self) -> ParticipantHealth:
        """Report whether the Kimi binary resolves on ``PATH``.

        Returns
        -------
        ParticipantHealth
            ``available`` is true when the configured binary is found.
        """
        return self._kernel.health()

    def run_turn(self, request: TurnRequest) -> TurnResult:
        """Run one turn synchronously and return its typed result.

        Parameters
        ----------
        request : TurnRequest
            The turn to run. Its ``context`` is prepended to the prompt (Kimi has no system
            channel); its ``resume_session`` continues a prior session when set.

        Returns
        -------
        TurnResult
            The parsed outcome, or an error result when the provider could not be run.
        """
        return self._kernel.run_built_turn(
            request=request,
            build_argv=lambda: build_kimi_argv(
                prompt=compose_kimi_prompt(request.context, request.prompt),
                binary=self._kernel.binary,
                model=self._kernel.model,
                resume_session=request.resume_session,
                plan_mode=self._plan_mode,
            ),
            parser=lambda completed: parse_kimi_stream(
                (completed.stdout or "").splitlines(),
                stderr=completed.stderr or "",
            ),
            empty_stdin=True,
        )

    async def take_turn(self, request: TurnRequest) -> TurnResult:
        """Take one turn off the event loop via :meth:`run_turn`.

        Parameters
        ----------
        request : TurnRequest
            The turn to run.

        Returns
        -------
        TurnResult
            The same result :meth:`run_turn` produces, computed in a worker thread so the
            blocking subprocess never stalls the bus event loop.
        """
        return await self._kernel.take_turn(self.run_turn, request)
