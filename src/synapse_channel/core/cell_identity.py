# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — sovereign cell identity
"""Read a hub cell from the store format and admit only the same cell.

``cell_id`` is stored on ``store_format`` and is meaningful at format floor 2.
It is never parsed back out of a ``service`` string. An assigned cell seals
with ``synapse-hub:<cell_id>``. A store with no cell is ``unassigned`` and
keeps the service string ``synapse-channel``. ``unassigned`` peers only with
``unassigned``.
"""

from __future__ import annotations

import hmac
import re
from typing import Any

from synapse_channel.core.aead_envelope import (
    AeadAuthenticationError,
    AeadEnvelopeFormatError,
    hub_cell_service,
    verify_hub_cell_service,
)
from synapse_channel.core.errors import SynapseError
from synapse_channel.core.persistence_store_format import (
    read_journal_instance,
    record_store_format,
    stored_store_format,
)

UNASSIGNED_CELL = "unassigned"
"""Cell read when floor 2 has no assigned identifier."""

UNASSIGNED_SERVICE = "synapse-channel"
"""Service an unassigned store still presents. It is not ``synapse-hub:``."""

ASSIGNED_CELL_FLOOR = 2
"""Format floor at which ``store_format.cell_id`` is authoritative."""

_CELL_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
_CELL_TOKEN = re.compile(r"\bCELL_ID\b", re.IGNORECASE)


class CellIdentityError(SynapseError, ValueError):
    """A cell name, a rewrite, or a peer admission was refused."""

    code = "cell_identity"


def _columns(connection: Any) -> set[str]:
    """Return the column names of ``store_format``, or an empty set."""
    found = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'store_format'"
    ).fetchone()
    if found is None:
        return set()
    return {str(row[1]) for row in connection.execute("PRAGMA table_info(store_format)")}


def _creating(connection: Any) -> bool:
    """Return whether this open is the store's first format record.

    The event table already exists by the time the format is recorded. A store
    that already has a format record, a journal instance, or any event is not
    being created.
    """
    if read_journal_instance(connection) is not None:
        return False
    tables = {
        str(row[0])
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    if "store_format" in tables:
        return False
    row = connection.execute("SELECT coalesce(max(seq), 0) FROM events").fetchone()
    return int(row[0]) == 0


def read_cell_id(connection: Any) -> str:
    """Return the cell recorded at floor 2, or ``unassigned``.

    Parameters
    ----------
    connection : connection
        The store owner's connection. Only ``store_format`` is read.

    Returns
    -------
    str
        The assigned cell, or ``unassigned`` when the floor is below 2 or the
        floor-2 record has no cell. A lower floor ignores any cell column.
    """
    if stored_store_format(connection) < ASSIGNED_CELL_FLOOR:
        return UNASSIGNED_CELL
    if "cell_id" not in _columns(connection):
        return UNASSIGNED_CELL
    row = connection.execute("SELECT cell_id FROM store_format WHERE id = 1").fetchone()
    if row is None or row[0] is None or str(row[0]) == "":
        return UNASSIGNED_CELL
    return str(row[0])


def expected_service(cell_id: str) -> str:
    """Return the service computed from a cell, without reading a service.

    Parameters
    ----------
    cell_id : str
        A cell already read from ``store_format``.

    Returns
    -------
    str
        ``synapse-channel`` for ``unassigned``, otherwise ``synapse-hub:<cell_id>``.
    """
    if cell_id == UNASSIGNED_CELL:
        return UNASSIGNED_SERVICE
    return hub_cell_service(cell_id)


def admit_peer(local_cell: str, peer_cell: str, peer_service: str) -> None:
    """Admit a peer only when its cell matches and its service was computed.

    Parameters
    ----------
    local_cell : str
        This store's cell, from :func:`read_cell_id`.
    peer_cell : str
        The cell the peer declared on the handshake. It is not taken from
        ``peer_service``.
    peer_service : str
        The service the peer presented. It is compared with the service
        computed from ``local_cell``.

    Raises
    ------
    CellIdentityError
        When the cells differ, or the presented service is not the one
        computed for this cell. ``unassigned`` admits only ``unassigned``.
    """
    if peer_cell != local_cell:
        raise CellIdentityError(f"cell {local_cell} refuses peer cell {peer_cell}")
    if local_cell == UNASSIGNED_CELL:
        if not hmac.compare_digest(peer_service.encode(), UNASSIGNED_SERVICE.encode()):
            raise CellIdentityError("unassigned cell refuses a different service")
        return
    try:
        verify_hub_cell_service(peer_service, expected_cell_id=local_cell)
    except (AeadAuthenticationError, AeadEnvelopeFormatError) as exc:
        raise CellIdentityError(str(exc)) from exc


def open_cell_peer(store: Any, peer_cell: str, peer_service: str) -> None:
    """Admit one peer against the store's recorded cell, and journal a refusal.

    Parameters
    ----------
    store : EventStore
        The open hub store. Its cell is read from ``store_format``.
    peer_cell : str
        Cell declared by the peer handshake.
    peer_service : str
        Service presented by the peer.

    Raises
    ------
    CellIdentityError
        When the peer is refused. The refusal is journaled first.
    """
    local = read_cell_id(store.storage.connection)
    try:
        admit_peer(local, peer_cell, peer_service)
    except CellIdentityError:
        # Imported here: the store opens this module while the journal is still loading.
        from synapse_channel.core.journal import EventKind

        store.append(
            EventKind.CELL_FEDERATION_REFUSED,
            {"local_cell": local, "peer_cell": peer_cell},
            durable=True,
        )
        raise


def refuse_cell_migration(statements: tuple[str, ...]) -> None:
    """Refuse a migration that writes ``cell_id`` onto an existing store.

    Parameters
    ----------
    statements : tuple of str
        The migration's SQL statements, before they run.

    Raises
    ------
    CellIdentityError
        When a statement names ``cell_id``.
    """
    for statement in statements:
        if _CELL_TOKEN.search(statement):
            raise CellIdentityError("a migration must not write cell_id")


def _bind_cell(connection: Any, cell_id: str | None, *, creating: bool) -> None:
    """Write ``cell_id`` once on a store that is being created."""
    columns = _columns(connection)
    if "cell_id" not in columns:
        connection.execute("ALTER TABLE store_format ADD COLUMN cell_id TEXT")
    if cell_id is None:
        return
    if not isinstance(cell_id, str) or cell_id == UNASSIGNED_CELL:
        raise CellIdentityError("cell identifier must match [a-z0-9][a-z0-9-]{0,62}")
    if _CELL_NAME.fullmatch(cell_id) is None:
        raise CellIdentityError("cell identifier must match [a-z0-9][a-z0-9-]{0,62}")
    current = read_cell_id(connection)
    if not creating:
        if current not in {UNASSIGNED_CELL, cell_id}:
            raise CellIdentityError("cell_id is written once, when the store is created")
        if current == UNASSIGNED_CELL:
            raise CellIdentityError("cell_id is written once, when the store is created")
        return
    connection.execute("UPDATE store_format SET cell_id = ? WHERE id = 1", (cell_id,))


def open_store_cell(connection: Any, *, release: str, cell_id: str | None) -> int:
    """Record the store format, then bind a cell when the store is being created.

    Parameters
    ----------
    connection : connection
        The store owner's connection, after the schema exists.
    release : str
        This release's version.
    cell_id : str or None
        Assigned cell for a new store. ``None`` leaves the store unassigned.

    Returns
    -------
    int
        The recorded format floor.

    Raises
    ------
    CellIdentityError
        When a cell is supplied for a store that already exists, or the name
        is not an assigned cell name.
    """
    creating = _creating(connection)
    floor = record_store_format(connection, release=release)
    _bind_cell(connection, cell_id, creating=creating)
    return floor
