# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — record keeping driver
"""Read-only cursor and connection contracts shared by SQLite and SQLCipher."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import Protocol

    class _Cursor(Protocol):
        """Iterate retained rows or fetch the next one."""

        def __iter__(self) -> Iterator[tuple[object, ...]]:
            """Yield the remaining rows in query order."""
            ...

        def fetchone(self) -> tuple[object, ...] | None:
            """Read one matching row, or None after exhaustion."""
            ...

    class _Connection(Protocol):
        """Execute parameterised queries on a read-only connection."""

        def execute(self, sql: str, parameters: tuple[object, ...] = ()) -> _Cursor:
            """Bind positional query parameters and return the result cursor."""
            ...

        def close(self) -> None:
            """Release the connection and its read transaction."""
            ...

    class _Driver(Protocol):
        """Open the selected journal using the driver-specific error type."""

        DatabaseError: type[Exception]

        def connect(self, database: str, *, uri: bool, timeout: float) -> _Connection:
            """Open the requested database with a bounded busy timeout."""
            ...
