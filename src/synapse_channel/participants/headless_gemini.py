# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — headless Gemini CLI participant driver
"""Drive a Gemini CLI session headlessly as a bus participant.

.. note::

   **Gemini is a first-class headless provider.** The ``stream-json`` envelope is
   verified against a capture from the installed ``gemini`` 0.47.0 binary's real
   emitter (the ``--fake-responses-non-strict`` harness substitutes only the model
   API client); see :mod:`~synapse_channel.participants.gemini_stream` and
   :data:`~synapse_channel.participants.gemini_stream.GEMINI_SCHEMA_VERIFIED`. Turns
   are enabled while that flag is true. Note the account-side constraint: the CLI's
   an earlier personal-account setup returned ``IneligibleTierError``. That
   observation does not establish current eligibility for all personal accounts;
   qualify the actual account and installed CLI. The driver reports a setup
   failure as an ordinary error result.

A sixth concrete :class:`~synapse_channel.participants.participant.Participant`, on the
``HEADLESS`` channel: the bus owns the invocation, spawning ``gemini -p <prompt>
--output-format stream-json --approval-mode plan`` (adding ``--resume <value>`` to resume)
and reading its event stream via
:func:`~synapse_channel.participants.gemini_stream.parse_gemini_stream`. Gemini exposes no
system-prompt append flag, so like Codex/Kimi/Ollama the shared bus context — role, ground
rules, and any fenced peer contribution — is prepended to the user prompt under an explicit
separator. Turns request the configured approval mode, defaulting to ``plan``;
the caller may override it. Effective tool permissions and external effects
depend on the installed CLI, configuration and session and need separate
qualification. Prompt framing is not proof of resistance to prompt injection.

As with the other headless drivers, the heavy logic is a synchronous, dependency-injected
:meth:`GeminiParticipant.run_turn` (hermetically testable with a fake runner) and the async
:meth:`GeminiParticipant.take_turn` is a thin ``asyncio.to_thread`` wrapper. A missing
binary, a non-zero exit with no answer, or a timeout becomes an error result, never a
raised exception.
"""

from __future__ import annotations

# The Gemini CLI is this module's controlled subprocess boundary; argv is built from typed
# fields and never from a shell string.
import subprocess  # nosec B404 # fixed argument vectors only, never a shell

from synapse_channel.participants.envelope import TurnRequest, TurnResult
from synapse_channel.participants.gemini_stream import parse_gemini_stream
from synapse_channel.participants.headless_kernel import (
    CommandRunner,
    HeadlessExecutionKernel,
    validate_cli_flag_value,
)
from synapse_channel.participants.participant import ParticipantChannel, ParticipantHealth

DEFAULT_BINARY = "gemini"
"""Default Gemini executable name resolved on ``PATH``."""

DEFAULT_TIMEOUT = 600.0
"""Default wall-clock ceiling, in seconds, for one headless turn."""

DEFAULT_APPROVAL_MODE = "plan"
"""Default approval-mode request; not an independent filesystem sandbox."""


def compose_gemini_prompt(context: str, prompt: str) -> str:
    """Combine shared context and the turn prompt into one Gemini prompt.

    Gemini has no system-prompt append flag (``--help`` on 0.47.0 offers none), so the
    context is prepended to the prompt under a separator. When there is no context the
    prompt is returned unchanged.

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


def build_gemini_argv(
    *,
    prompt: str,
    binary: str = DEFAULT_BINARY,
    model: str = "",
    resume_session: str = "",
    approval_mode: str = DEFAULT_APPROVAL_MODE,
) -> list[str]:
    """Build the headless Gemini command line for one turn.

    Every flag is verified against ``gemini --help`` (Gemini CLI 0.47.0): ``-p/--prompt``
    is documented as "Run in non-interactive (headless) mode with the given prompt",
    ``--output-format`` offers ``stream-json``, ``--approval-mode`` offers
    ``plan``, ``-m/--model`` selects the model, and ``-r/--resume`` is documented as
    "Resume a previous session. Use 'latest' for most recent or index number".

    Parameters
    ----------
    prompt : str
        The turn's full prompt (context already folded in), passed via ``--prompt``.
    binary : str, optional
        The Gemini executable name or path.
    model : str, optional
        Model id for ``--model``; omitted when empty so the provider default applies.
    resume_session : str, optional
        Session selector for ``--resume``; omitted when empty to start fresh. The CLI
        documents ``latest`` and index values; whether a session UUID resolves too is
        unverified until a live capture exists.
    approval_mode : str, optional
        Requested Gemini approval mode; defaults to ``plan``. Enforcement is vendor-owned.

    Returns
    -------
    list[str]
        The argv, requesting ``stream-json`` output and the supplied approval mode.
    """
    validate_cli_flag_value(model, field="model", allow_spaces=True)
    validate_cli_flag_value(resume_session, field="resume_session")
    validate_cli_flag_value(approval_mode, field="approval_mode")
    prompt_args = [f"--prompt={prompt}"] if prompt.startswith("-") else ["--prompt", prompt]
    argv = [
        binary,
        *prompt_args,
        "--output-format",
        "stream-json",
        "--approval-mode",
        approval_mode,
    ]
    if model:
        argv += ["--model", model]
    if resume_session:
        argv += ["--resume", resume_session]
    return argv


class GeminiParticipant:
    """A Gemini CLI session driven headlessly as a uniform bus participant.

    Built against the installed 0.47.0 bundle-source event shape; turns are refused at
    the operator surface until
    :data:`~synapse_channel.participants.gemini_stream.GEMINI_SCHEMA_VERIFIED` is true
    (see the module note). Parameters mirror the other headless drivers.

    Parameters
    ----------
    identity : str
        The participant's bus identity.
    model : str, optional
        Model id passed to every turn; empty uses the provider default.
    binary : str, optional
        Gemini executable name or path.
    runner : CommandRunner, optional
        Subprocess runner; injectable so tests drive turns with a fake, never a real
        model call.
    timeout : float, optional
        Per-turn wall-clock ceiling, in seconds.
    approval_mode : str, optional
        Requested Gemini approval mode for each turn; defaults to ``plan``.
    """

    def __init__(
        self,
        identity: str,
        *,
        model: str = "",
        binary: str = DEFAULT_BINARY,
        runner: CommandRunner = subprocess.run,
        timeout: float = DEFAULT_TIMEOUT,
        approval_mode: str = DEFAULT_APPROVAL_MODE,
    ) -> None:
        self._kernel = HeadlessExecutionKernel(
            identity=identity,
            provider="gemini",
            model=model,
            binary=binary,
            runner=runner,
            timeout=timeout,
            health_available_suffix="; account entitlement not probed",
        )
        self._approval_mode = approval_mode

    @property
    def identity(self) -> str:
        """Return the participant's bus identity."""
        return self._kernel.identity

    @property
    def channel(self) -> ParticipantChannel:
        """Return :attr:`ParticipantChannel.HEADLESS`."""
        return self._kernel.channel

    def health(self) -> ParticipantHealth:
        """Report whether the Gemini binary resolves on ``PATH``.

        Returns
        -------
        ParticipantHealth
            ``available`` is true when the configured binary is found. Turn enablement
            is separate: ``synapse ask --provider gemini`` is gated on
            :data:`~synapse_channel.participants.gemini_stream.GEMINI_SCHEMA_VERIFIED`,
            and account eligibility/setup can fail independently of this probe.
        """
        return self._kernel.health()

    def run_turn(self, request: TurnRequest) -> TurnResult:
        """Run one turn synchronously and return its typed result.

        Parameters
        ----------
        request : TurnRequest
            The turn to run. Its ``context`` is folded into the prompt via
            :func:`compose_gemini_prompt`; its ``resume_session`` continues a prior
            session when set.

        Returns
        -------
        TurnResult
            The parsed outcome, or an error result when the provider could not be run.
        """
        return self._kernel.run_built_turn(
            request=request,
            build_argv=lambda: build_gemini_argv(
                prompt=compose_gemini_prompt(request.context, request.prompt),
                binary=self._kernel.binary,
                model=self._kernel.model,
                resume_session=request.resume_session,
                approval_mode=self._approval_mode,
            ),
            parser=lambda completed: parse_gemini_stream((completed.stdout or "").splitlines()),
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
