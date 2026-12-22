# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — count the spend requests a pool owner refuses without a record
"""Keep spend probing observable without giving it a write path.

A hub refuses four kinds of well-formed spend request without writing anything to its
ledger: a request for an unknown pool, one from a caller the pool does not grant, a
settlement of a reservation the caller does not hold, and a reservation or settlement
sent to a hub that does not own the pool, such as a standby before it fails over.
Writing nothing keeps another pool's chain digest, a standby's checkpoint and the
ledger's size out of a peer's reach, but it would also leave such calls invisible.
:class:`UnrecordedRefusals` counts them instead. A malformed request is refused before
any pool is read and is not counted:

- **Bounded.** One exact total per reason in :data:`UNRECORDED_REASONS`, never per
  pool id or per caller, so no request can add a key.
- **In memory, for one hub process.** The totals reset when the hub restarts, and
  they are never written to the ledger file. ``synapse spend status`` opens its own
  ledger and does not see them; the hub's ``/metrics`` and ``/health`` do.
- **A sparse log.** At most one warning line per reason per interval, carrying the
  number of refusals since that reason's previous line, so a prober cannot turn the
  log into the write path the ledger no longer offers. The caller is formatted with
  ``%r``, so a crafted name cannot forge a log line.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable
from typing import Final

logger = logging.getLogger("synapse.hub")

UNRECORDED_REASONS: Final = (
    "unknown_pool",
    "caller_not_granted",
    "foreign_reservation",
    "not_owner",
)
"""Why a spend request was refused without any ledger write."""

LOG_INTERVAL_SECONDS: Final = 60.0
"""The shortest time between two warning lines for the same reason."""


class UnrecordedRefusals:
    """Exact per-reason totals of the refusals that wrote nothing, with a rate-limited log.

    Parameters
    ----------
    interval : float, default=LOG_INTERVAL_SECONDS
        The shortest time, in seconds, between two log lines for one reason.
    clock : Callable[[], float], default=time.monotonic
        A monotonic clock; injectable for tests.

    Raises
    ------
    ValueError
        If ``interval`` is not finite and positive.
    """

    def __init__(
        self,
        *,
        interval: float = LOG_INTERVAL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not math.isfinite(interval) or interval <= 0:
            raise ValueError("interval must be a positive number of seconds")
        self._interval = interval
        self._clock = clock
        self._lock = threading.Lock()
        self._totals = dict.fromkeys(UNRECORDED_REASONS, 0)
        self._unlogged = dict.fromkeys(UNRECORDED_REASONS, 0)
        self._logged_at: dict[str, float] = {}

    def record(self, reason: str, caller: str) -> None:
        """Count one refusal of ``caller`` for ``reason`` and log it if the interval allows.

        Parameters
        ----------
        reason : str
            Refusal reason; it must be a known one.
        caller : str
            Caller that was refused.

        Raises
        ------
        ValueError
            When ``reason`` is not one of :data:`UNRECORDED_REASONS`.
        """
        if reason not in self._totals:
            raise ValueError(f"unknown unrecorded refusal reason {reason!r}")
        with self._lock:
            self._totals[reason] += 1
            self._unlogged[reason] += 1
            now = self._clock()
            last = self._logged_at.get(reason)
            if last is not None and now - last < self._interval:
                return
            count = self._unlogged[reason]
            self._unlogged[reason] = 0
            self._logged_at[reason] = now
        logger.warning(
            "spend requests refused without a record: %d for %s since the last report, "
            "the latest from %r",
            count,
            reason,
            caller,
        )

    def totals(self) -> dict[str, int]:
        """Return the exact total per reason since this process started."""
        with self._lock:
            return {reason: count for reason, count in self._totals.items()}
