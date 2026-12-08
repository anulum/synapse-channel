# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — wake-target registry for the tmux transport
"""The local record of one tmux wake target."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from synapse_channel.agent_tmux_types import AgentTmuxConfig
from synapse_channel.core.protocol import loads_document

VALID_PANE_STATES = frozenset(
    {
        "idle",
        "blocked",
        "unknown",
        "update-required",
        "readback-required",
        "readback-unavailable",
        "capture-failed",
        "unprobed",
    }
)
"""Closed pane-classification labels allowed in the local wake registry."""

VALID_WAKE_STEPS = frozenset(
    {
        "admit",
        "probe-staged",
        "adopt-staged",
        "paste",
        "post-paste",
        "post-submit",
        "retry-submit",
        "post-retry-submit",
        "retry-exhausted",
    }
)
"""Closed wake-step labels recorded in the local wake registry."""

VALID_WAKE_OUTCOMES = frozenset(
    {
        "binding-refused",
        "no-profile",
        "safe",
        "queued",
        "consumed",
        "unobserved",
        "paste-failed",
        "submit-failed",
        "still-staged",
        "unsettled",
        "retry-exhausted",
    }
)
"""Closed wake-outcome labels recorded in the local wake registry."""


@dataclass(frozen=True)
class WakeClassification:
    """Text-free pane classification recorded at one step of a wake attempt.

    Every field is constrained to a closed vocabulary so captured terminal text
    and wake prompts can never be persisted to the local registry.
    """

    pane_state: str
    step: str
    outcome: str

    def __post_init__(self) -> None:
        """Refuse any value outside the closed classification vocabularies."""
        if self.pane_state not in VALID_PANE_STATES:
            raise ValueError(f"invalid wake registry pane_state: {self.pane_state!r}")
        if self.step not in VALID_WAKE_STEPS:
            raise ValueError(f"invalid wake registry step: {self.step!r}")
        if self.outcome not in VALID_WAKE_OUTCOMES:
            raise ValueError(f"invalid wake registry outcome: {self.outcome!r}")


@dataclass(frozen=True)
class RegistryRecord:
    """Local registry record for one tmux-backed terminal-agent wake target."""

    identity: str
    session: str
    cwd: str
    updated_at: float = field(default_factory=time.time)
    last_start_returncode: int | None = None
    last_inject_returncode: int | None = None
    pending_wake: bool = False
    wake_prompt_staged: bool = False
    pending_since: float | None = None
    wake_launch_nonce: str | None = None
    last_pane_state: str | None = None
    last_wake_step: str | None = None
    last_wake_outcome: str | None = None
    submit_retried: bool = False
    last_submit_retried: bool = False


def _safe_key(identity: str) -> str:
    """Return the filesystem-safe registry key for ``identity``."""
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in identity)


def _project_from_identity(identity: str) -> str:
    """Return the project segment for an identity."""
    return identity.split("/", 1)[0].strip()


def _registry_dir(config: AgentTmuxConfig) -> Path:
    """Return the registry directory for ``config`` (private, never world-writable).

    Materialises the directory through
    :func:`~synapse_channel.core.private_dir.ensure_private_dir` so a pre-existing
    symlink, foreign-owned, or loose directory fails closed.
    """
    from synapse_channel.core.private_dir import ensure_private_dir

    if config.registry_dir is not None:
        return ensure_private_dir(
            config.registry_dir,
            parents=True,
            purpose="agent-tmux registry directory",
        )
    root = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if root:
        runtime = Path(root) / "synapse-agent-tmux"
    else:
        from synapse_channel.reap import private_runtime_parent

        runtime = private_runtime_parent() / "synapse-agent-tmux"
    return ensure_private_dir(
        runtime,
        parents=True,
        purpose="agent-tmux registry directory",
    )


def registry_path(config: AgentTmuxConfig) -> Path:
    """Return the registry file path for ``config``."""
    return _registry_dir(config) / f"{_safe_key(config.identity)}.json"


def _record_wake_launch(
    config: AgentTmuxConfig,
    existing: Mapping[str, object],
    pending_wake: bool | None,
    wake_prompt_staged: bool | None,
) -> str | None:
    """Bind a native paste to its launch before any text reaches the pane."""
    if not config.opencode_editor_readback:
        return None
    from synapse_channel.opencode_composer_state import current_launch_nonce, set_stage_verified

    value = existing.get("wake_launch_nonce")
    previous = value if isinstance(value, str) else None
    if pending_wake is False:
        set_stage_verified(config, False)
        return None
    if wake_prompt_staged is False:
        return None
    if wake_prompt_staged is not True:
        return previous
    nonce = current_launch_nonce(config)
    if previous != nonce or existing.get("wake_prompt_staged") is not True:
        set_stage_verified(config, False)
    return nonce


def _optional_token(value: object, allowed: frozenset[str]) -> str | None:
    """Return a stored closed-vocabulary token, dropping unknown or non-string values."""
    return value if isinstance(value, str) and value in allowed else None


def _resolve_classification_fields(
    existing: Mapping[str, object],
    classification: WakeClassification | None,
) -> tuple[str | None, str | None, str | None]:
    """Return the pane-classification tokens to persist, preserving valid prior ones."""
    if classification is not None:
        return classification.pane_state, classification.step, classification.outcome
    return (
        _optional_token(existing.get("last_pane_state"), VALID_PANE_STATES),
        _optional_token(existing.get("last_wake_step"), VALID_WAKE_STEPS),
        _optional_token(existing.get("last_wake_outcome"), VALID_WAKE_OUTCOMES),
    )


def _load_existing_registry(path: Path) -> dict[str, object]:
    """Return the existing registry mapping on disk, or an empty mapping."""
    try:
        loaded = loads_document(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _resolve_pending_since(existing: Mapping[str, object], resolved_pending: bool) -> float | None:
    """Preserve the initial pending timestamp while pending, or stamp a new one."""
    if not resolved_pending:
        return None
    existing_pending = existing.get("pending_wake") is True
    previous = existing.get("pending_since")
    if existing_pending and isinstance(previous, int | float) and not isinstance(previous, bool):
        return float(previous)
    return time.time()


def _write_registry(
    config: AgentTmuxConfig,
    *,
    last_start_returncode: int | None = None,
    last_inject_returncode: int | None = None,
    pending_wake: bool | None = None,
    wake_prompt_staged: bool | None = None,
    classification: WakeClassification | None = None,
    submit_retried: bool | None = None,
    last_submit_retried: bool | None = None,
) -> None:
    """Write the local wake-target registry atomically, preserving prior state."""
    # Parent is already an owner-only directory via :func:`_registry_dir`.
    path = registry_path(config)
    existing = _load_existing_registry(path)
    launch_nonce = _record_wake_launch(config, existing, pending_wake, wake_prompt_staged)
    resolved_pending = (
        pending_wake if pending_wake is not None else existing.get("pending_wake") is True
    )
    resolved_staged = (
        wake_prompt_staged
        if wake_prompt_staged is not None
        else existing.get("wake_prompt_staged") is True
    )
    pane_state_token, wake_step_token, wake_outcome_token = _resolve_classification_fields(
        existing, classification
    )
    resolved_submit_retried = (
        False
        if not resolved_pending or not resolved_staged
        else submit_retried
        if submit_retried is not None
        else existing.get("submit_retried") is True
    )
    record = RegistryRecord(
        identity=config.identity,
        session=config.session,
        cwd=str(config.cwd),
        last_start_returncode=(
            last_start_returncode
            if last_start_returncode is not None
            else _optional_int(existing.get("last_start_returncode"))
        ),
        last_inject_returncode=(
            last_inject_returncode
            if last_inject_returncode is not None
            else _optional_int(existing.get("last_inject_returncode"))
        ),
        pending_wake=resolved_pending,
        wake_prompt_staged=resolved_staged,
        pending_since=_resolve_pending_since(existing, resolved_pending),
        wake_launch_nonce=launch_nonce,
        last_pane_state=pane_state_token,
        last_wake_step=wake_step_token,
        last_wake_outcome=wake_outcome_token,
        submit_retried=resolved_submit_retried,
        last_submit_retried=(
            last_submit_retried
            if last_submit_retried is not None
            else existing.get("last_submit_retried") is True
        ),
    )
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(record.__dict__, sort_keys=True) + "\n", encoding="utf-8")
    temp.replace(path)


def record_waiter_stop(config: AgentTmuxConfig, reason: str) -> None:
    """Record in the seat's registry entry that its pane waiter stopped, and why.

    A seat whose waiter stopped still runs but is no longer woken; the entry
    lets a restore, a supervisor or a person see that. The next full registry
    write, by a new start or a new waiter, replaces the entry.
    """
    path = registry_path(config)
    try:
        loaded = loads_document(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        loaded = {}
    entry = loaded if isinstance(loaded, dict) else {}
    entry["waiter_stopped"] = {
        "reason": reason,
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(entry, sort_keys=True) + "\n", encoding="utf-8")
    temp.replace(path)


def _optional_int(value: object) -> int | None:
    """Return a stored integer without accepting booleans or loose coercion."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _pending_wake(config: AgentTmuxConfig) -> bool:
    """Return whether a consumed wake remains queued for safe pane delivery."""
    try:
        payload = loads_document(registry_path(config).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(payload, dict) and payload.get("pending_wake") is True


def _pending_since(config: AgentTmuxConfig) -> float | None:
    """Return when the current queued wake first became pending."""
    try:
        payload = loads_document(registry_path(config).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    value = payload.get("pending_since") if isinstance(payload, dict) else None
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return None


def _wake_prompt_staged(config: AgentTmuxConfig) -> bool:
    """Return whether the queued wake prompt is already present in the pane."""
    try:
        payload = loads_document(registry_path(config).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    staged = (
        isinstance(payload, dict)
        and payload.get("pending_wake") is True
        and payload.get("wake_prompt_staged") is True
    )
    if staged and config.opencode_editor_readback:
        from synapse_channel.opencode_composer_state import launch_has_changed

        return not launch_has_changed(config, payload.get("wake_launch_nonce"))
    return staged


def _submit_retried(config: AgentTmuxConfig) -> bool:
    """Return whether the currently staged wake has already used its one submit retry."""
    try:
        payload = loads_document(registry_path(config).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return (
        isinstance(payload, dict)
        and payload.get("pending_wake") is True
        and payload.get("wake_prompt_staged") is True
        and payload.get("submit_retried") is True
    )


def _last_wake_outcome(config: AgentTmuxConfig) -> str | None:
    """Return the validated last wake-outcome token from the local registry."""
    payload = _load_existing_registry(registry_path(config))
    return _optional_token(payload.get("last_wake_outcome"), VALID_WAKE_OUTCOMES)
