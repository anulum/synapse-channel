# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — journal rows for connect-token admissions and token-set changes
"""Record which connect token admitted a session and when the token set changed.

A hub that follows a token set and has a journal writes six audit-only kinds.
Coordination replay skips them; they hold no secret and no digest. The rows of a
change in the set in force are queued where the change is put in force and
written by the set's check in a worker thread
(:class:`~synapse_channel.core.deferred_writes.DeferredWrites`).

``connect_token_set_applied``
    The file now in force, with its token identifiers.
``connect_token_set_rejected``
    A file that was not applied and why; the previous set stays in force.
``connect_token_admitted``
    One row per admitted session: the token identifier and the agent name.
    When the socket name differs from that seat, the row also names the
    connection.
``connect_token_session_ended``
    A session that outlived its token, with ``reason`` ``expired`` or
    ``retired``: ``closed`` is true when the hub ended it, false when it
    stayed open until the client left.
``connect_token_refused``
    Refusals, aggregated per reason and token identifier. The first refusal
    of a window is written at once; the others in the next
    :data:`REFUSAL_WINDOW_SECONDS` are counted and written as one row when the
    window closes, so a flood of bad tokens cannot flood the journal. When the
    socket name differs from the seat the token was judged for, the row also
    names that connection.
``connect_token_audit_overflow``
    How many queued rows were not kept because the queue was full while the
    journal could not take them; written when the journal takes rows again.

Agent names come from the connecting client and are cut to
:data:`AGENT_FIELD_LIMIT` characters.

A hub whose metrics bearer follows a token set (``--metrics-token-set``) writes five
more audit-only kinds for that set. The first two and the last have the same
fields as their connect-token counterparts:

``metrics_token_set_applied``
    The metrics token-set file now in force, with its token identifiers.
``metrics_token_set_rejected``
    A metrics token-set file that was not applied and why.
``metrics_token_expired``
    An entry of the set in force passed its ``not_after``: the token identifier,
    its ``not_after`` and whether the periodic check or a request saw it first
    (``observed`` ``watcher`` or ``request``). One row per identifier while one
    hub process runs; a restarted hub records an entry that is still expired
    again.
``metrics_token_retiring_admission``
    A metrics request was admitted by a *retiring* entry, one that a newer valid
    entry is meant to replace: the token identifier, the newest valid
    identifier and the start of the hour (``hour_start``). One row per
    identifier and hour while one hub process runs, so an overlap still in use
    shows without flooding the journal.
``metrics_token_audit_overflow``
    How many queued rows of the metrics token set were not kept.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.token_set import TokenSetAuthenticator

ADMITTED_KIND = "connect_token_admitted"
REFUSED_KIND = "connect_token_refused"
SET_APPLIED_KIND = "connect_token_set_applied"
SET_REJECTED_KIND = "connect_token_set_rejected"
SESSION_ENDED_KIND = "connect_token_session_ended"
AUDIT_OVERFLOW_KIND = "connect_token_audit_overflow"
METRICS_SET_APPLIED_KIND = "metrics_token_set_applied"
METRICS_SET_REJECTED_KIND = "metrics_token_set_rejected"
METRICS_EXPIRED_KIND = "metrics_token_expired"
METRICS_RETIRING_ADMISSION_KIND = "metrics_token_retiring_admission"
METRICS_AUDIT_OVERFLOW_KIND = "metrics_token_audit_overflow"

REFUSAL_WINDOW_SECONDS = 60.0
"""Length of one refusal aggregation window."""

AGENT_FIELD_LIMIT = 128
"""Most characters of a client-supplied agent name kept in a row."""


def _agent_field(agent: str) -> str:
    """Cut a client-supplied agent name to the stored length."""
    return agent[:AGENT_FIELD_LIMIT]


@dataclass
class _Window:
    """An open refusal window for one reason and token identifier."""

    start: float
    agent: str
    suppressed: int = 0
    connection: str | None = None


class TokenAudit:
    """Write connect-token audit rows to a hub journal.

    Parameters
    ----------
    journal : EventStore
        The hub's durable event store.
    clock : Callable[[], float], default=time.time
        Source of the current POSIX time for refusal windows.
    """

    def __init__(self, journal: EventStore, *, clock: Callable[[], float] = time.time) -> None:
        self._journal = journal
        self._clock = clock
        self._windows: dict[tuple[str, str | None], _Window] = {}

    def set_applied(self, path: Path, token_ids: tuple[str, ...]) -> None:
        """Record that the set at ``path`` is in force."""
        self._journal.append(
            SET_APPLIED_KIND,
            {"path": str(path), "token_ids": list(token_ids)},
            durable=True,
        )

    def set_rejected(self, path: Path, reason: str) -> None:
        """Record that the set at ``path`` was not applied."""
        self._journal.append(SET_REJECTED_KIND, {"path": str(path), "reason": reason}, durable=True)

    def overflow(self, dropped: int) -> None:
        """Record that ``dropped`` queued rows were not kept because the queue was full."""
        self._journal.append(AUDIT_OVERFLOW_KIND, {"dropped": dropped}, durable=True)

    def admitted(self, token_id: str | None, agent: str, *, connection: str | None = None) -> None:
        """Record the token that admitted one session.

        ``agent`` is the seat the token was judged for. ``connection`` is the
        socket name when that is a release sidecar rather than the seat.
        """
        self._close_expired(self._clock())
        payload: dict[str, Any] = {"token_id": token_id, "agent": _agent_field(agent)}
        if connection is not None and connection != agent:
            payload["connection"] = _agent_field(connection)
        self._journal.append(ADMITTED_KIND, payload)

    def session_ended(self, token_id: str | None, agent: str, *, closed: bool, reason: str) -> None:
        """Record a session that was still open when its token stopped admitting it."""
        self._journal.append(
            SESSION_ENDED_KIND,
            {
                "token_id": token_id,
                "agent": _agent_field(agent),
                "closed": closed,
                "reason": reason,
            },
            durable=True,
        )

    def refused(
        self, token_id: str | None, code: str, agent: str, *, connection: str | None = None
    ) -> None:
        """Count one refusal, writing a row only when a window opens or closes.

        Parameters
        ----------
        token_id : str | None
            The matched entry, or ``None`` for a token that matched nothing.
        code : str
            The stable reason code of the refusal.
        agent : str
            The seat the token was judged for.
        connection : str | None, default=None
            The socket name when that is a release sidecar rather than the seat.
        """
        now = self._clock()
        self._close_expired(now)
        key = (code, token_id)
        window = self._windows.get(key)
        if window is not None:
            window.suppressed += 1
            return
        shown = _connection_field(agent, connection)
        self._windows[key] = _Window(now, _agent_field(agent), connection=shown)
        self._write_refusal(
            key, count=1, start=now, end=now, agent=_agent_field(agent), connection=shown
        )

    def flush(self) -> None:
        """Write every open window that counted refusals after its first row."""
        for key in list(self._windows):
            self._close(key, self._clock())

    def _close_expired(self, now: float) -> None:
        """Close each window that ended before ``now``."""
        for key, window in list(self._windows.items()):
            if now - window.start >= REFUSAL_WINDOW_SECONDS:
                self._close(key, now)

    def _close(self, key: tuple[str, str | None], now: float) -> None:
        """Remove one window and write its count when it suppressed rows."""
        window = self._windows.pop(key)
        if window.suppressed:
            end = min(now, window.start + REFUSAL_WINDOW_SECONDS)
            self._write_refusal(
                key,
                count=window.suppressed,
                start=window.start,
                end=end,
                agent=window.agent,
                connection=window.connection,
            )

    def _write_refusal(
        self,
        key: tuple[str, str | None],
        *,
        count: int,
        start: float,
        end: float,
        agent: str,
        connection: str | None = None,
    ) -> None:
        """Append one aggregated refusal row."""
        code, token_id = key
        payload: dict[str, Any] = {
            "reason": code,
            "token_id": token_id,
            "agent": agent,
            "count": count,
            "window_start": start,
            "window_end": end,
        }
        if connection is not None:
            payload["connection"] = connection
        self._journal.append(REFUSED_KIND, payload, durable=True)


def _connection_field(agent: str, connection: str | None) -> str | None:
    """Return the stored socket name when it is not the judged seat."""
    if connection is None or connection == agent:
        return None
    return _agent_field(connection)


def token_audit_for(
    authenticator: TokenAuthenticator | None, journal: EventStore | None
) -> TokenAudit | None:
    """Attach an audit to a token-set authenticator when the hub has a journal.

    Parameters
    ----------
    authenticator : TokenAuthenticator | None
        The hub's connect authenticator.
    journal : EventStore | None
        The hub's durable event store.

    Returns
    -------
    TokenAudit | None
        The attached audit, already holding the set in force; ``None`` for a
        hub without a token set or without a journal. It observes the set
        deferred: the rows of a later change are written by the set's check.
    """
    if journal is None or not isinstance(authenticator, TokenSetAuthenticator):
        return None
    audit = TokenAudit(journal)
    authenticator.observe(audit, deferred=True)
    authenticator.count_overflow_with(audit.overflow)
    return audit


class MetricsTokenAudit:
    """Write the rows of a metrics token set to a hub journal.

    Parameters
    ----------
    journal : EventStore
        The hub's durable event store.
    """

    def __init__(self, journal: EventStore) -> None:
        self._journal = journal

    def set_applied(self, path: Path, token_ids: tuple[str, ...]) -> None:
        """Record that the metrics token set at ``path`` is in force."""
        self._journal.append(
            METRICS_SET_APPLIED_KIND,
            {"path": str(path), "token_ids": list(token_ids)},
            durable=True,
        )

    def set_rejected(self, path: Path, reason: str) -> None:
        """Record that the metrics token set at ``path`` was not applied."""
        self._journal.append(
            METRICS_SET_REJECTED_KIND, {"path": str(path), "reason": reason}, durable=True
        )

    def expired(self, token_id: str, not_after: float, observed: str) -> None:
        """Record that the metrics token ``token_id`` passed its ``not_after``.

        Parameters
        ----------
        token_id : str
            The entry that expired.
        not_after : float
            Its end of validity, in POSIX seconds.
        observed : str
            ``watcher`` or ``request``: which check saw the expiry first.
        """
        self._journal.append(
            METRICS_EXPIRED_KIND,
            {"token_id": token_id, "not_after": not_after, "observed": observed},
            durable=True,
        )

    def retiring_admission(self, token_id: str, newest_token_id: str, hour_start: float) -> None:
        """Record that a retiring metrics token admitted a request in this hour.

        Parameters
        ----------
        token_id : str
            The retiring entry that admitted the request.
        newest_token_id : str
            The newest valid entry, the one meant to replace it.
        hour_start : float
            Start of the hour the row stands for, in POSIX seconds.
        """
        self._journal.append(
            METRICS_RETIRING_ADMISSION_KIND,
            {"token_id": token_id, "newest_token_id": newest_token_id, "hour_start": hour_start},
            durable=True,
        )

    def overflow(self, dropped: int) -> None:
        """Record that ``dropped`` queued rows were not kept because the queue was full."""
        self._journal.append(METRICS_AUDIT_OVERFLOW_KIND, {"dropped": dropped}, durable=True)


def metrics_token_audit_for(
    token_set: TokenAuthenticator | None, journal: EventStore | None
) -> MetricsTokenAudit | None:
    """Attach an audit to the metrics token set when the hub has a journal.

    Parameters
    ----------
    token_set : TokenAuthenticator | None
        The authenticator the metrics bearer follows; only a
        :class:`~synapse_channel.core.token_set.TokenSetAuthenticator` has a set to
        audit.
    journal : EventStore | None
        The hub's durable event store.

    Returns
    -------
    MetricsTokenAudit | None
        The attached audit, already holding the set in force; ``None`` for a hub
        without a metrics token set or without a journal. It observes the set
        deferred, as the connect-token audit does.
    """
    if journal is None or not isinstance(token_set, TokenSetAuthenticator):
        return None
    audit = MetricsTokenAudit(journal)
    token_set.observe(audit, deferred=True)
    token_set.count_overflow_with(audit.overflow)
    return audit
