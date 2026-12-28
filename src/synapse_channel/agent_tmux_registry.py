# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — wake-target registry for the tmux transport
"""The local record of one tmux wake target.

The record says whether a wake that was taken from the hub still waits for its pane.
Storage can refuse to take it for a passing reason, such as a full disk. The process
then keeps the entry in memory, reads it from there, and writes it once storage takes
writes again; a waiter never ends for such a reason. A lasting refusal is raised.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from synapse_channel.agent_tmux_types import AgentTmuxConfig
from synapse_channel.core.protocol import loads_document
from synapse_channel.terminal_text import terminal_text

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

PASSING_WRITE_ERRNOS = frozenset({errno.ENOSPC, errno.EDQUOT, errno.EFBIG, errno.EIO})
"""Errors of a write that storage refuses now and may take later.

They are: no space left, a used-up quota, the file size limit of the process, which an
operator can raise while it runs, and an input or output error. Every other error, such
as a missing permission, counts as a lasting refusal.
"""


@dataclass(frozen=True)
class _KeptEntry:
    """An entry that storage has not taken yet, and the one on disk it was to replace."""

    entry: dict[str, object]
    former: dict[str, object]


_KEPT_ENTRIES: dict[Path, _KeptEntry] = {}
"""Entries that storage has not taken yet, by their path."""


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


def passing_fault(error: BaseException) -> OSError | None:
    """Return the storage error behind ``error`` when a later write may succeed.

    Parameters
    ----------
    error : BaseException
        What a write raised: the error of the operating system, or a refusal of the
        registry directory that was caused by one.

    Returns
    -------
    OSError | None
        The error of the operating system when it is one of
        :data:`PASSING_WRITE_ERRNOS`; ``None`` for a lasting refusal.
    """
    cause = error if isinstance(error, OSError) else error.__cause__
    return cause if isinstance(cause, OSError) and cause.errno in PASSING_WRITE_ERRNOS else None


def log_line(text: str) -> None:
    """Write one line to standard error, and never fail for it.

    A waiter's log often lies on the same storage as the registry, so it is full at
    the same time. The stream keeps a line that the log did not take in its buffer, as
    long as that has room, and writes it before the next one that the log takes.

    Parameters
    ----------
    text : str
        The line, without its end.
    """
    with contextlib.suppress(OSError, ValueError):
        print(text, file=sys.stderr, flush=True)


def _safe_key(identity: str) -> str:
    """Return the filesystem-safe registry key for ``identity``."""
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in identity)


def _project_from_identity(identity: str) -> str:
    """Return the project segment for an identity."""
    return identity.split("/", 1)[0].strip()


def _registry_location(config: AgentTmuxConfig) -> Path:
    """Return where the registry directory of ``config`` belongs, without touching it."""
    if config.registry_dir is not None:
        return Path(config.registry_dir)
    root = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if root:
        return Path(root) / "synapse-agent-tmux"
    from synapse_channel.reap import private_runtime_parent

    return private_runtime_parent() / "synapse-agent-tmux"


def _registry_dir(config: AgentTmuxConfig) -> Path:
    """Return the registry directory for ``config`` (private, never world-writable).

    Materialises the directory through
    :func:`~synapse_channel.core.private_dir.ensure_private_dir` so a pre-existing
    symlink, foreign-owned, or loose directory fails closed.
    """
    from synapse_channel.core.private_dir import ensure_private_dir

    return ensure_private_dir(
        _registry_location(config),
        parents=True,
        purpose="agent-tmux registry directory",
    )


def registry_path(config: AgentTmuxConfig) -> Path:
    """Return the registry file path for ``config``."""
    return _registry_dir(config) / f"{_safe_key(config.identity)}.json"


def _kept_key(config: AgentTmuxConfig) -> Path:
    """Return the entry's path as the key of a kept entry; the directory may be missing."""
    return _registry_location(config) / f"{_safe_key(config.identity)}.json"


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


def _stored_entry(config: AgentTmuxConfig) -> dict[str, object]:
    """Return the entry on disk, or an empty mapping when there is none to read."""
    try:
        loaded = loads_document(registry_path(config).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        # A directory that storage has no room for yet holds no entry. One that is
        # refused for good is reported, and so is an entry that is not UTF-8.
        absent = isinstance(exc, (OSError, json.JSONDecodeError))
        if not absent and passing_fault(exc) is None:
            raise
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _kept_entry(config: AgentTmuxConfig) -> dict[str, object] | None:
    """Return the entry that this process still keeps, or ``None`` when it keeps none.

    Another process, such as a command that starts or wakes the same pane, may write the
    entry meanwhile. Its entry is the newer one, and the kept one is dropped, except when
    only the kept one has a queued wake: a wake queued in either must not be lost.
    """
    key = _kept_key(config)
    kept = _KEPT_ENTRIES.get(key)
    if kept is None:
        return None
    stored = _stored_entry(config)
    queued_here_only = (
        kept.entry.get("pending_wake") is True and stored.get("pending_wake") is not True
    )
    if stored and stored != kept.former and not queued_here_only:
        _drop_kept_entry(config)
        return None
    return kept.entry


def _drop_kept_entry(config: AgentTmuxConfig) -> None:
    """Forget the kept entry, if there is one, and say that the disk has an entry again."""
    if _KEPT_ENTRIES.pop(_kept_key(config), None) is not None:
        who = terminal_text(config.identity)
        log_line(f"agent-tmux {who}: the registry entry is written again")


def _read_entry(config: AgentTmuxConfig) -> dict[str, object]:
    """Return the newest entry: the one this process still keeps, or the one on disk."""
    kept = _kept_entry(config)
    return dict(kept) if kept is not None else _stored_entry(config)


def _save_entry(config: AgentTmuxConfig, entry: Mapping[str, object]) -> None:
    """Replace the entry on disk whole, or keep it while storage takes no writes.

    Raising a passing fault would end a waiter, and with it every later wake of its
    seat. The entry is therefore kept, read in place of the older one on disk, and
    written again by the next write or by :func:`write_kept_entry`. The log says once
    that this began and once that it is over.
    """
    from synapse_channel.core.owner_only_output import replace_owner_only_text

    try:
        replace_owner_only_text(
            registry_path(config), json.dumps(dict(entry), sort_keys=True) + "\n"
        )
    except (OSError, ValueError) as exc:
        fault = passing_fault(exc)
        if fault is None:
            raise
        key = _kept_key(config)
        kept = _KEPT_ENTRIES.get(key)
        if kept is None:
            log_line(
                f"agent-tmux {terminal_text(config.identity)}: the registry entry cannot be "
                f"written for now and is kept in memory: {terminal_text(fault)}"
            )
        former = _stored_entry(config) if kept is None else kept.former
        _KEPT_ENTRIES[key] = _KeptEntry(dict(entry), former)
        return
    _drop_kept_entry(config)


def write_kept_entry(config: AgentTmuxConfig) -> bool:
    """Write the entry that storage has not taken yet, and return whether none is left.

    A waiter calls it at every probe, so the entry reaches the disk soon after
    storage takes writes again, also when no further wake arrives. An entry that
    another process wrote meanwhile stays, unless only the kept one has a queued wake.

    Parameters
    ----------
    config : AgentTmuxConfig
        Wake target whose entry may be kept.

    Returns
    -------
    bool
        ``True`` when this process keeps no entry of the target any more.
    """
    kept = _kept_entry(config)
    if kept is not None:
        _save_entry(config, kept)
    return _kept_key(config) not in _KEPT_ENTRIES


def holds_unrecorded_wake(config: AgentTmuxConfig) -> bool:
    """Return whether a queued wake is known to this process alone.

    Such a wake ends with the process: a later start reads the disk only.

    Parameters
    ----------
    config : AgentTmuxConfig
        Wake target whose entry may be kept.

    Returns
    -------
    bool
        ``True`` when the kept entry has a pending wake that the one on disk lacks.
    """
    kept = _kept_entry(config)
    if kept is None or kept.get("pending_wake") is not True:
        return False
    return _stored_entry(config).get("pending_wake") is not True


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
    """Write the local wake-target registry atomically, preserving prior state.

    An entry that storage cannot take now is kept in memory; see :func:`_save_entry`.
    """
    existing = _read_entry(config)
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
    _save_entry(config, record.__dict__)


def record_waiter_stop(config: AgentTmuxConfig, reason: str) -> None:
    """Record in the seat's registry entry that its pane waiter stopped, and why.

    A seat whose waiter stopped still runs but is no longer woken; the entry
    lets a restore, a supervisor or a person see that. The next full registry
    write, by a new start or a new waiter, replaces the entry. While storage takes
    no writes the record is kept, and :func:`write_kept_entry` writes it later.
    """
    entry = _read_entry(config)
    entry["waiter_stopped"] = {
        "reason": reason,
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    _save_entry(config, entry)


def _optional_int(value: object) -> int | None:
    """Return a stored integer without accepting booleans or loose coercion."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _pending_wake(config: AgentTmuxConfig) -> bool:
    """Return whether a consumed wake remains queued for safe pane delivery."""
    return _read_entry(config).get("pending_wake") is True


def _pending_since(config: AgentTmuxConfig) -> float | None:
    """Return when the current queued wake first became pending."""
    value = _read_entry(config).get("pending_since")
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return None


def _wake_prompt_staged(config: AgentTmuxConfig) -> bool:
    """Return whether the queued wake prompt is already present in the pane."""
    payload = _read_entry(config)
    staged = payload.get("pending_wake") is True and payload.get("wake_prompt_staged") is True
    if staged and config.opencode_editor_readback:
        from synapse_channel.opencode_composer_state import launch_has_changed

        return not launch_has_changed(config, payload.get("wake_launch_nonce"))
    return staged


def _submit_retried(config: AgentTmuxConfig) -> bool:
    """Return whether the currently staged wake has already used its one submit retry."""
    payload = _read_entry(config)
    return (
        payload.get("pending_wake") is True
        and payload.get("wake_prompt_staged") is True
        and payload.get("submit_retried") is True
    )


def _last_wake_outcome(config: AgentTmuxConfig) -> str | None:
    """Return the validated last wake-outcome token from the local registry."""
    payload = _read_entry(config)
    return _optional_token(payload.get("last_wake_outcome"), VALID_WAKE_OUTCOMES)
