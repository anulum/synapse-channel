# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — verified staged pane wake orchestration
"""Stage and submit one verified pane wake without repasting uncertain work."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from synapse_channel.agent_tmux_registry import WakeClassification

if TYPE_CHECKING:
    from typing import Protocol

    from synapse_channel.agent_tmux_types import (
        AgentTmuxConfig,
        AgentTmuxWakeResult,
        CommandRunner,
        Sleeper,
    )

    class ScreenSafety(Protocol):
        """Classify an already captured provider pane."""

        def __call__(
            self, provider: str, screen: str, *, required_text: str | None = None
        ) -> tuple[bool, str]:
            """Return the captured screen safety verdict without disclosing it."""
            ...

    class WakeRegistryWriter(Protocol):
        """Update only the existing wake registry fields."""

        def __call__(
            self,
            *,
            last_inject_returncode: int | None = None,
            pending_wake: bool | None = None,
            wake_prompt_staged: bool | None = None,
            classification: WakeClassification | None = None,
            submit_retried: bool | None = None,
            last_submit_retried: bool | None = None,
        ) -> None:
            """Persist the supplied wake fields while retaining omitted fields."""
            ...


@dataclass(frozen=True)
class PaneWakeBindings:
    """Late-bound owner callbacks for one exact pane wake.

    Attributes
    ----------
    binding : Callable[[], tuple[bool, str]]
        Owner probe of the pane's identity binding, bound to the configuration.
    provider : Callable[[], str | None]
        Owner probe of the provider running in the pane.
    prompt : Callable[[], str]
        Owner probe returning the fixed wake prompt.
    staged : Callable[[], bool]
        Owner probe of whether the prompt is already staged.
    submit_retried : Callable[[], bool]
        Owner probe of whether a submission was already retried.
    capture : Callable[[], tuple[str | None, str]]
        Owner probe capturing the pane's screen; the text stays local.
    classify : Callable[[str, str], str]
        Provider classifier of the captured screen.
    consumed : Callable[[str, str, str], bool]
        Provider classifier of whether the staged prompt was consumed.
    screen_safe : ScreenSafety
        Provider classifier of whether the screen is safe to type into.
    submit : Callable[[str, str], AgentTmuxWakeResult]
        Existing submission callback, in its old order.
    record : WakeRegistryWriter
        Existing durable registry callback, in its old order.
    buffer_key : Callable[[], str]
        Deferred safe buffer-name calculation, evaluated only before staging.
    result : type[AgentTmuxWakeResult]
        Existing public result type.
    binding_refusal_code : int
        Existing identity-binding refusal code.
    adopt_visible_stage : bool
        Whether a composer that holds exactly the fixed hint, while the registry
        does not record it as staged, is adopted as the staged wake. False for a
        target whose staging is proven by its own composer files.
    """

    binding: Callable[[], tuple[bool, str]]
    provider: Callable[[], str | None]
    prompt: Callable[[], str]
    staged: Callable[[], bool]
    submit_retried: Callable[[], bool]
    capture: Callable[[], tuple[str | None, str]]
    classify: Callable[[str, str], str]
    consumed: Callable[[str, str, str], bool]
    screen_safe: ScreenSafety
    submit: Callable[[str, str], AgentTmuxWakeResult]
    record: WakeRegistryWriter
    buffer_key: Callable[[], str]
    result: type[AgentTmuxWakeResult]
    binding_refusal_code: int
    adopt_visible_stage: bool


@dataclass(frozen=True)
class _ReadyPane:
    """Exact provider and fixed prompt admitted by the local probes."""

    provider: str
    prompt: str
    staged: bool
    pane_state: str


def _capture_and_classify(ports: PaneWakeBindings, provider: str) -> tuple[str | None, str, str]:
    """Capture the pane once and return ``(screen, pane_state_token, capture_detail)``."""
    screen, capture_detail = ports.capture()
    if screen is None:
        return None, "capture-failed", capture_detail
    return screen, ports.classify(provider, screen), capture_detail


def _settle_staged_wake(
    ports: PaneWakeBindings, state: str, *, outcome: str, detail: str
) -> AgentTmuxWakeResult:
    """Clear a staged wake with a text-free terminal outcome and return injected."""
    ports.record(
        last_inject_returncode=0,
        pending_wake=False,
        wake_prompt_staged=False,
        submit_retried=False,
        classification=WakeClassification(state, "probe-staged", outcome),
    )
    return ports.result(injected=True, started=False, returncode=0, detail=detail)


def _probe_staged(
    ports: PaneWakeBindings, provider: str, prompt: str
) -> _ReadyPane | AgentTmuxWakeResult:
    """Check an already staged wake: settle if consumed/unobserved, cap retries, or queue."""
    screen, state, capture_detail = _capture_and_classify(ports, provider)
    if screen is None:
        ports.record(
            last_inject_returncode=0,
            pending_wake=True,
            wake_prompt_staged=True,
            classification=WakeClassification(state, "probe-staged", "queued"),
        )
        return ports.result(
            injected=False, started=False, returncode=0, detail=f"wake queued: {capture_detail}"
        )
    if ports.consumed(provider, screen, prompt):
        return _settle_staged_wake(
            ports,
            state,
            outcome="consumed",
            detail="staged wake consumption observed; not repasted",
        )
    safe, safety_detail = ports.screen_safe(provider, screen, required_text=prompt)
    if not safe:
        if provider == "grok" and state == "idle":
            return _settle_staged_wake(
                ports,
                state,
                outcome="unobserved",
                detail="staged wake absent from idle composer; settled unobserved",
            )
        ports.record(
            last_inject_returncode=0,
            pending_wake=True,
            wake_prompt_staged=True,
            classification=WakeClassification(state, "probe-staged", "queued"),
        )
        return ports.result(
            injected=False, started=False, returncode=0, detail=f"wake queued: {safety_detail}"
        )
    if provider == "grok" and ports.submit_retried():
        ports.record(
            last_inject_returncode=0,
            pending_wake=True,
            wake_prompt_staged=True,
            submit_retried=True,
            classification=WakeClassification(state, "retry-exhausted", "retry-exhausted"),
        )
        return ports.result(
            injected=False,
            started=False,
            returncode=0,
            detail="wake submit retry already exhausted",
        )
    return _ReadyPane(provider, prompt, staged=True, pane_state=state)


def _probe_unstaged(
    ports: PaneWakeBindings, provider: str, prompt: str
) -> _ReadyPane | AgentTmuxWakeResult:
    """Admit an idle pane, adopt a visibly staged hint, or queue the wake."""
    screen, state, capture_detail = _capture_and_classify(ports, provider)
    if screen is None:
        ports.record(
            last_inject_returncode=0,
            pending_wake=True,
            wake_prompt_staged=False,
            classification=WakeClassification(state, "admit", "queued"),
        )
        return ports.result(
            injected=False,
            started=False,
            returncode=0,
            detail=f"wake queued: {capture_detail}",
        )
    safe, safety_detail = ports.screen_safe(provider, screen)
    if safe:
        return _ReadyPane(provider, prompt, staged=False, pane_state=state)
    if ports.adopt_visible_stage and ports.screen_safe(provider, screen, required_text=prompt)[0]:
        # The composer still holds exactly the hint of a paste the registry no
        # longer records as staged. It is adopted: Enter is retried, and the
        # hint is never pasted a second time.
        ports.record(
            last_inject_returncode=0,
            pending_wake=True,
            wake_prompt_staged=True,
            submit_retried=False,
            classification=WakeClassification(state, "adopt-staged", "safe"),
        )
        return _ReadyPane(provider, prompt, staged=True, pane_state=state)
    ports.record(
        last_inject_returncode=0,
        pending_wake=True,
        wake_prompt_staged=False,
        classification=WakeClassification(state, "admit", "queued"),
    )
    return ports.result(
        injected=False,
        started=False,
        returncode=0,
        detail=f"wake queued: {safety_detail}",
    )


def _admit_pane(ports: PaneWakeBindings) -> _ReadyPane | AgentTmuxWakeResult:
    """Prove the exact session and provider before preparing any pane mutation."""
    valid, detail = ports.binding()
    if not valid:
        ports.record(
            pending_wake=True,
            classification=WakeClassification("unprobed", "admit", "binding-refused"),
        )
        return ports.result(
            injected=False,
            started=False,
            returncode=ports.binding_refusal_code,
            detail=f"refusing wake injection: {detail}",
        )
    provider = ports.provider()
    if provider is None:
        ports.record(
            last_inject_returncode=0,
            pending_wake=True,
            classification=WakeClassification("unprobed", "admit", "no-profile"),
        )
        return ports.result(
            injected=False,
            started=False,
            returncode=0,
            detail="wake queued: provider has no fail-closed idle profile",
        )
    prompt = ports.prompt()
    if ports.staged():
        return _probe_staged(ports, provider, prompt)
    return _probe_unstaged(ports, provider, prompt)


def _paste_prompt(
    config: AgentTmuxConfig,
    ports: PaneWakeBindings,
    ready: _ReadyPane,
    runner: CommandRunner,
) -> AgentTmuxWakeResult | None:
    """Set the fixed buffer and paste it once, retaining exact failure state."""
    buffer_name = f"synapse-wake-{ports.buffer_key()}"
    process = runner(
        [config.tmux_bin, "set-buffer", "-b", buffer_name, "--", ready.prompt],
        capture_output=True,
        text=True,
        check=False,
    )
    if process.returncode != 0:
        ports.record(
            last_inject_returncode=process.returncode,
            pending_wake=True,
            wake_prompt_staged=False,
            classification=WakeClassification(ready.pane_state, "paste", "paste-failed"),
        )
        return ports.result(
            injected=False,
            started=False,
            returncode=process.returncode,
            detail=(process.stderr or process.stdout).strip() or "buffer setup failed",
        )
    ports.record(
        last_inject_returncode=0,
        pending_wake=True,
        wake_prompt_staged=True,
        submit_retried=False,
        classification=WakeClassification(ready.pane_state, "paste", "safe"),
    )
    process = runner(
        [config.tmux_bin, "paste-buffer", "-b", buffer_name, "-d", "-p", "-t", config.session],
        capture_output=True,
        text=True,
        check=False,
    )
    if process.returncode != 0:
        ports.record(
            last_inject_returncode=process.returncode,
            pending_wake=True,
            wake_prompt_staged=True,
            submit_retried=False,
            classification=WakeClassification(ready.pane_state, "paste", "paste-failed"),
        )
        return ports.result(
            injected=False,
            started=False,
            returncode=process.returncode,
            detail=(process.stderr or process.stdout).strip() or "paste failed",
        )
    ports.record(
        last_inject_returncode=0,
        pending_wake=True,
        wake_prompt_staged=True,
        submit_retried=False,
        classification=WakeClassification(ready.pane_state, "paste", "safe"),
    )
    return None


def inject_pane_wake(
    config: AgentTmuxConfig,
    ports: PaneWakeBindings,
    *,
    runner: CommandRunner,
    sleeper: Sleeper,
) -> AgentTmuxWakeResult:
    """Submit an admitted staged prompt, or paste and persist it before reproving.

    Parameters
    ----------
    config : AgentTmuxConfig
        Exact existing tmux configuration whose session and delay are used.
    ports : PaneWakeBindings
        Owner callbacks captured when the public wake entrypoint is invoked.
    runner : CommandRunner
        Command runner for the terminal multiplexer.
    sleeper : Sleeper
        Sleeper used for the submit delay.

    Returns
    -------
    AgentTmuxWakeResult
        Existing refusal, pending or observed-consumption result. An uncertain
        staged prompt is never pasted again.
    """
    ready = _admit_pane(ports)
    if not isinstance(ready, _ReadyPane):
        return ready
    if ready.staged:
        return ports.submit(ready.provider, ready.prompt)
    failure = _paste_prompt(config, ports, ready, runner)
    if failure is not None:
        return failure
    sleeper(max(config.submit_delay, 0.0))
    screen, state, capture_detail = _capture_and_classify(ports, ready.provider)
    if screen is None:
        safe, detail = False, capture_detail
    else:
        safe, detail = ports.screen_safe(ready.provider, screen, required_text=ready.prompt)
    if not safe:
        ports.record(
            last_inject_returncode=0,
            pending_wake=True,
            wake_prompt_staged=True,
            classification=WakeClassification(state, "post-paste", "queued"),
        )
        return ports.result(
            injected=False,
            started=False,
            returncode=0,
            detail=f"wake queued after paste: {detail}",
        )
    ports.record(
        last_inject_returncode=0,
        pending_wake=True,
        wake_prompt_staged=True,
        classification=WakeClassification(state, "post-paste", "safe"),
    )
    return ports.submit(ready.provider, ready.prompt)
