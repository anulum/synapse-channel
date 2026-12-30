# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — durable release of a claim whose lease has lapsed
"""Write the end of a lease into the journal of a live hub.

The state drops a claim as soon as its lease has ended, whichever call notices it, and
notes the lease. The live hub writes the noted ones: after every heartbeat, and in a
claim before the row of the new claim, so the end of a lease always stands before the
next claim of its task. A row that cannot be written is tried again with the next call.

Journal replay must not call :func:`journal_lapsed_leases`. Replay restores the
release row and expires memory without appending, so a lease that ran out while no hub
was running has no row; its ``lease_expires_at`` says when it ended.
"""

from __future__ import annotations

import sqlite3
from abc import abstractmethod
from collections.abc import Iterable
from typing import Any, Final, Protocol

from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import StoredEvent
from synapse_channel.core.state import SynapseState
from synapse_channel.core.state_leases import LeaseEntry

_NEWEST_RELEASES: Final = 64
"""Releases read first when a lapse asks for an earlier row of its own."""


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
    def read_latest(
        self, *, kinds: Iterable[str] | None = None, limit: int | None = None
    ) -> list[StoredEvent]:
        """Return the newest stored events in ascending order, optionally limited to ``kinds``."""


def journal_due_leases(state: SynapseState, journal: _LapseLog | None, now: float) -> None:
    """Write the leases that ended on a live hub, or forget them on a hub without a journal.

    Replay does not call this. It lives here, beside the sweep it wraps, so the claim
    handlers can import it without importing the hub's service lifetime, which imports
    the handlers.

    Parameters
    ----------
    state : SynapseState
        Live coordination state of the hub.
    journal : _LapseLog | None
        The hub's durable log, or ``None`` for a hub without one.
    now : float
        Wall-clock time of the sweep, in seconds since the epoch. The leases end by
        that clock; the hub's own ``clock`` only measures durations.
    """
    if journal is not None:
        journal_lapsed_leases(state, journal, now)
        return
    for lapse in state.unrecorded_lapses():
        state.forget_lapse(lapse)


def journal_lapsed_leases(state: SynapseState, store: _LapseLog, now: float) -> None:
    """Expire what is due and append one ``lease_lapsed`` release for each ended lease.

    A lease whose release is already in the log gets no second one. The first append
    that fails ends the sweep; its lease and the later ones stay noted for the next
    call. Replay must not call this function.

    Parameters
    ----------
    state : SynapseState
        Live coordination state, which expires here and notes what ended.
    store : _LapseLog
        Durable log of the live hub. This function appends; replay must not pass one.
    now : float
        Wall-clock time of the sweep, in seconds since the epoch.
    """
    state.expire_stale(now)
    for lapse in state.unrecorded_lapses():
        if not lapse_already_journaled(store, lapse):
            lease_expires_at, task_id, epoch = lapse
            payload = {
                "task_id": task_id,
                "cause": "lease_lapsed",
                "lease_expires_at": lease_expires_at,
                "epoch": epoch,
            }
            try:
                store.append(EventKind.RELEASE, payload, durable=True)
            except (OSError, sqlite3.Error):
                return
        state.forget_lapse(lapse)


def lapse_already_journaled(store: _LapseLog, lapse: LeaseEntry) -> bool:
    """Return whether this task and epoch already have a lease-lapse release.

    An append can write its row and still report a failure, and a mutation can write the
    row on a copy of the state that is then discarded. The row stands at the end of the
    log in both cases, not before the end of the lease, so only the newest releases are
    read: the whole log of a busy hub holds tens of thousands of them, and this runs
    while the hub answers nobody else.

    Parameters
    ----------
    store : _LapseLog
        Durable log of the live hub.
    lapse : LeaseEntry
        End of the lease, task and epoch.

    Returns
    -------
    bool
        ``True`` when a release of the same task and epoch with the cause
        ``lease_lapsed`` was written after the lease ended.
    """
    lease_expires_at, task_id, epoch = lapse
    wanted = (task_id, "lease_lapsed", epoch)
    limit = _NEWEST_RELEASES
    while True:
        newest = store.read_latest(kinds=(EventKind.RELEASE,), limit=limit)
        for event in newest:
            row = event.payload
            if (row.get("task_id"), row.get("cause"), row.get("epoch")) == wanted:
                return True
        if len(newest) < limit or newest[0].ts < lease_expires_at:
            return False
        limit *= 4
