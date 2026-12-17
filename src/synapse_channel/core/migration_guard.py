# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — refuse a migration that rewrites the event counter
"""Refuse migration statements that reset the sequence counter or drop its guarantee.

The event table's counter is the highest sequence ever handed out, including
sequences of deleted rows. A migration may not edit that counter, and it may
not recreate the event table without the counter. The check is static: it reads
the declared statements and does not execute them.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

_EVENTS_TABLE = re.compile(r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?EVENTS\b")


class UnsafeMigration(ValueError):
    """A declared migration would rewrite the event counter.

    The constructor records ``reason`` and the statement that triggered it.

    Parameters
    ----------
    reason : str
        ``sqlite_sequence`` when a statement names the counter, or
        ``events_autoincrement`` when a statement recreates the event table
        without the counter.
    statement : str
        The declared statement that was refused, unchanged.
    """

    def __init__(self, reason: str, statement: str) -> None:
        self.reason = reason
        self.statement = statement
        super().__init__(f"migration refused ({reason})")


def _normalized(statement: str) -> str:
    """Return ``statement`` as one upper-case line."""
    return " ".join(statement.upper().split())


def migration_violation(statement: str) -> str | None:
    """Return why ``statement`` is unsafe, or ``None`` when it is allowed.

    Parameters
    ----------
    statement : str
        One declared migration statement.

    Returns
    -------
    str | None
        ``sqlite_sequence`` when the statement names the counter,
        ``events_autoincrement`` when it recreates the event table without the
        counter, and ``None`` otherwise. A statement that does both reports the
        counter, because that edit is enough to refuse it.
    """
    normalized = _normalized(statement)
    if "SQLITE_SEQUENCE" in normalized:
        return "sqlite_sequence"
    if _EVENTS_TABLE.search(normalized) and "AUTOINCREMENT" not in normalized:
        return "events_autoincrement"
    return None


def require_safe_migration(statements: Sequence[str]) -> None:
    """Refuse ``statements`` before a migration transaction starts.

    Parameters
    ----------
    statements : Sequence[str]
        The migration's declared statements, in order.

    Raises
    ------
    UnsafeMigration
        When any statement names the sequence counter or recreates the event
        table without the counter. Later statements are not examined.
    """
    for statement in statements:
        reason = migration_violation(statement)
        if reason is not None:
            raise UnsafeMigration(reason, statement)
