# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — durable release of a claim whose lease has lapsed
"""Journal a lapsed lease before the live sweep drops it.

Journal replay must not call :func:`journal_lapsed_leases`. Replay restores the
release row and then expires memory without appending. A failed append leaves
the claim in place so the next live sweep can retry it.
"""

from __future__ import annotations

import math
import sqlite3
from abc import abstractmethod
from collections.abc import Iterable, Iterator
from typing import Any, Protocol

from synapse_channel.core.journal import EventKind
from synapse_channel.core.state import SynapseState
from synapse_channel.core.state_models import TaskClaim


class _LapseLog(Protocol):
    """The slice of the event log the lapse sweep appends and rereads."""

    @abstractmethod
    def append(
        self,
        kind: str,
        payload: dict[str, Any],
        *,
        ts: float | None = None,
        durable: bool = False,
    ) -> int:
        """Append one event and return its sequence."""

    @abstractmethod
    def iter_events(self, *, kinds: Iterable[str] | None = None) -> Iterator[Any]:
        """Yield stored events, optionally limited to ``kinds``."""


def journal_due_leases(state: SynapseState, journal: _LapseLog | None, now: float) -> None:
    """Append lease-lapse releases on a live hub that has a journal.

    Replay does not call this. A hub with no journal keeps the memory-only expiry.
    It lives here, beside the sweep it wraps, so the claim handlers can import it
    without importing the hub's service lifetime, which imports the handlers.

    Parameters
    ----------
    state : SynapseState
        Live coordination state of the hub.
    journal : _LapseLog | None
        The hub's durable log, or ``None`` for a hub without one.
    now : float
        Sweep clock, in seconds.
    """
    if journal is None:
        return
    journal_lapsed_leases(state, journal, now)


def journal_lapsed_leases(state: SynapseState, store: _LapseLog, now: float) -> None:
    """Append one ``lease_lapsed`` release for each due claim, then drop that claim.

    A claim whose release is already in the log is left in memory for
    :meth:`SynapseState.expire_stale`. A failed append leaves the claim in place.
    Replay must not call this function.

    Parameters
    ----------
    state : SynapseState
        Live coordination state the sweep reads and, on a new release, updates.
    store : _LapseLog
        Durable log of the live hub. This function appends; replay must not pass one.
    now : float
        Sweep clock, in seconds.
    """
    state.clear_lapse_holds()
    for task_id, epoch in state.pop_due_leases(now):
        claim = state.claims.get(task_id)
        if claim is None or claim.epoch != epoch:
            continue
        _prepare_due_claim(state, store, claim, now)


def _prepare_due_claim(state: SynapseState, store: _LapseLog, claim: TaskClaim, now: float) -> None:
    """Journal one due claim, or hold it when it has no lease or the append fails."""
    if not math.isfinite(claim.lease_expires_at):
        state.hold_lapse(claim.task_id)
        return
    if claim.lease_expires_at > now:
        return
    if lapse_already_journaled(store, claim):
        state.requeue_lease(claim.task_id)
        return
    try:
        _commit_lapsed_release(state, store, claim)
    except (OSError, sqlite3.Error):
        state.hold_lapse(claim.task_id)
        state.requeue_lease(claim.task_id)


def _commit_lapsed_release(state: SynapseState, store: _LapseLog, claim: TaskClaim) -> None:
    """Append the release, then drop the claim. A failure leaves the claim untouched."""
    _journal_lapse(store, claim)
    state.drop_lapsed_claim(claim)


def _journal_lapse(store: _LapseLog, claim: TaskClaim) -> None:
    """Append one durable release for ``claim``."""
    store.append(
        EventKind.RELEASE,
        {
            "task_id": claim.task_id,
            "cause": "lease_lapsed",
            "lease_expires_at": claim.lease_expires_at,
            "epoch": claim.epoch,
        },
        durable=True,
    )


def lapse_already_journaled(store: _LapseLog, claim: TaskClaim) -> bool:
    """Return whether this task and epoch already have a lease-lapse release."""
    for event in store.iter_events(kinds=(EventKind.RELEASE,)):
        payload = event.payload
        cause = payload.get("cause")
        if (
            payload.get("task_id") == claim.task_id
            and cause == "lease_lapsed"
            and payload.get("epoch") == claim.epoch
        ):
            return True
    return False
