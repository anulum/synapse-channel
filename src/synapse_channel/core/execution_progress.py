# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — execution progress, separate from transport liveness
"""Accept progress beats and journal only stall and resume transitions.

``step`` must strictly increase during one hub lifetime. The first beat after
a restart re-seeds it. ``on_stall`` defaults to ``notify``. ``release`` is
accepted, and it waits out the startup grace and a stall that began before
this lifetime. Beats themselves are not journaled.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from synapse_channel.core.attention import AttentionEvidence
from synapse_channel.core.attention_store import default_attention_store, sync_evidence
from synapse_channel.core.journal import EventKind
from synapse_channel.core.protocol import loads_document

DEFAULT_ON_STALL = "notify"
"""Stall action used when a claim does not name one."""

STARTUP_GRACE_SECONDS = 30.0
"""Seconds after a lifetime starts during which a stall does not release."""

_ACTIONS = frozenset({DEFAULT_ON_STALL, "release"})


class ProgressRefused(ValueError):
    """A progress beat or stall action was refused by name."""


@dataclass
class ProgressLifetime:
    """Volatile progress remembered for one hub lifetime.

    Attributes
    ----------
    started_at : float
        Monotonic instant this lifetime began.
    steps : dict[str, int], default=field(default_factory=dict)
        Highest accepted step for each task in this lifetime.
    last_at : dict[str, float], default=field(default_factory=dict)
        Instant of the last accepted beat.
    seeded : set[str], default=field(default_factory=set)
        Tasks whose first beat of this lifetime has been accepted.
    stalled : set[str], default=field(default_factory=set)
        Tasks currently in a stall transition that has already been journaled.
    """

    started_at: float
    steps: dict[str, int] = field(default_factory=dict)
    last_at: dict[str, float] = field(default_factory=dict)
    seeded: set[str] = field(default_factory=set)
    stalled: set[str] = field(default_factory=set)


def resolve_on_stall(value: str | None) -> str:
    """Return the stall action, using the default when the claim names none.

    Parameters
    ----------
    value : str | None
        The claim's ``on_stall``, or ``None`` when it was omitted.

    Returns
    -------
    str
        ``notify`` or ``release``.

    Raises
    ------
    ProgressRefused
        When ``value`` is any other string.
    """
    if value is None:
        return DEFAULT_ON_STALL
    if value not in _ACTIONS:
        raise ProgressRefused(f"on_stall {value} is refused")
    return value


def accept_step(book: ProgressLifetime, task_id: str, step: int, now: float) -> str:
    """Accept one beat, or refuse a step that does not increase.

    Parameters
    ----------
    book : ProgressLifetime
        The open lifetime.
    task_id : str
        Claim the beat belongs to.
    step : int
        Beat step. The first beat of the lifetime may be any integer.
    now : float
        Instant of the beat on the hub's clock.

    Returns
    -------
    str
        ``accepted`` or ``resumed``.

    Raises
    ------
    ProgressRefused
        When ``step`` does not increase after the first beat.
    """
    if task_id not in book.seeded:
        book.seeded.add(task_id)
        book.steps[task_id] = step
        book.last_at[task_id] = now
        if task_id in book.stalled:
            book.stalled.discard(task_id)
            return "resumed"
        return "accepted"
    previous = book.steps[task_id]
    if step <= previous:
        raise ProgressRefused(f"step {step} does not increase")
    book.steps[task_id] = step
    book.last_at[task_id] = now
    if task_id in book.stalled:
        book.stalled.discard(task_id)
        return "resumed"
    return "accepted"


def judge_stall(
    book: ProgressLifetime,
    task_id: str,
    now: float,
    *,
    ttl: int | None,
    on_stall: str | None,
) -> str:
    """Decide whether a claim has just stalled, and whether that releases it.

    Parameters
    ----------
    book : ProgressLifetime
        The open lifetime.
    task_id : str
        Claim being judged.
    now : float
        Instant of the judgement.
    ttl : int | None
        Progress TTL in seconds. ``None`` means the claim is never judged.
    on_stall : str | None
        The claim's choice. ``None`` uses the default.

    Returns
    -------
    str
        ``unjudged``, ``live``, ``still``, ``notify``, or ``release``.

    Raises
    ------
    ProgressRefused
        When ``on_stall`` is not ``notify`` or ``release``.
    """
    if ttl is None:
        return "unjudged"
    chosen = resolve_on_stall(on_stall)
    last = book.last_at.get(task_id, book.started_at)
    if now - last < ttl:
        return "live"
    if task_id in book.stalled:
        return "still"
    book.stalled.add(task_id)
    across_restart = last < book.started_at
    in_grace = now < book.started_at + STARTUP_GRACE_SECONDS
    if chosen == "release" and not across_restart and not in_grace:
        return "release"
    return "notify"


def apply_beat(store: Any, book: ProgressLifetime, task_id: str, step: int, now: float) -> str:
    """Record one beat and journal a resume when it ends a stall.

    Parameters
    ----------
    store : Any
        Journal that receives transition rows only.
    book : ProgressLifetime
        The open lifetime.
    task_id : str
        Claim the beat belongs to.
    step : int
        Beat step.
    now : float
        Instant of the beat.

    Returns
    -------
    str
        ``accepted`` or ``resumed``.
    """
    outcome = accept_step(book, task_id, step, now)
    if outcome == "resumed":
        store.append(
            EventKind.CLAIM_PROGRESS_RESUMED,
            {"task_id": task_id, "step": step},
            durable=True,
        )
    return outcome


def apply_sweep(
    store: Any,
    book: ProgressLifetime,
    task_id: str,
    now: float,
    *,
    ttl: int | None,
    on_stall: str | None,
    owner: str,
) -> str:
    """Judge one claim and journal a stall only on the transition into it.

    Parameters
    ----------
    store : Any
        Journal that receives the stall row.
    book : ProgressLifetime
        The open lifetime.
    task_id : str
        Claim being judged.
    now : float
        Instant of the judgement.
    ttl : int | None
        Progress TTL. ``None`` leaves the claim unjudged.
    on_stall : str | None
        The claim's choice.
    owner : str
        Agent that holds the claim. A notify stall leaves the claim held.

    Returns
    -------
    str
        The judgement from :func:`judge_stall`.
    """
    action = judge_stall(book, task_id, now, ttl=ttl, on_stall=on_stall)
    if action not in {"notify", "release"}:
        return action
    held = action != "release"
    store.append(
        EventKind.CLAIM_STALLED,
        {"task_id": task_id, "action": action, "owner": owner, "held": held},
        durable=True,
    )
    observed = time.time()
    sync_evidence(
        default_attention_store(),
        source="hub",
        evidence=(
            AttentionEvidence(
                key=f"claim_stalled:{task_id}",
                kind="stale_data",
                subject=task_id,
                severity="warning",
                state="open",
                action="The claim stopped making progress",
                source_revision=str(store.max_seq()),
                observed_at=observed,
                expires_at=None,
            ),
        ),
        now=observed,
    )
    return action


def load_lifetime(path: Path, *, started_at: float) -> ProgressLifetime:
    """Load a lifetime, or start one at ``started_at`` when the file is absent.

    Parameters
    ----------
    path : Path
        Owner-only sidecar. It is not the event journal.
    started_at : float
        Instant used when the file does not exist yet.

    Returns
    -------
    ProgressLifetime
        The stored lifetime, or a new one.

    Raises
    ------
    ValueError
        If the sidecar is malformed or exceeds the JSON document depth limit.
    """
    if not path.is_file():
        return ProgressLifetime(started_at=started_at)
    document = loads_document(path.read_text(encoding="utf-8"))
    return ProgressLifetime(
        started_at=float(document["started_at"]),
        steps={str(key): int(value) for key, value in document["steps"].items()},
        last_at={str(key): float(value) for key, value in document["last_at"].items()},
        seeded=set(document["seeded"]),
        stalled=set(document["stalled"]),
    )


def save_lifetime(path: Path, book: ProgressLifetime) -> None:
    """Write the lifetime as owner-only JSON.

    Parameters
    ----------
    path : Path
        Destination sidecar.
    book : ProgressLifetime
        Lifetime to store.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "started_at": book.started_at,
        "steps": book.steps,
        "last_at": book.last_at,
        "seeded": sorted(book.seeded),
        "stalled": sorted(book.stalled),
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    path.chmod(0o600)
