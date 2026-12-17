# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — pinned durability class of every hub store table
"""Pin a durability class for every table the hub and its separate stores create.

The hub database always opens the journal, the operation records, the delivery
families, the mailbox projection, the message-forward ledger, the format record
and the sequence counter. The receipt outbox appears only when that family is
enrolled. A table found in the live database and absent from the pin fails
conformance. The attachment ledger, the receipt log, the replay index, the
spend ledger, the app-task store and the migration bookkeeping tables carry
their own pins. Nothing in this module parses a service name.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import Any

from synapse_channel.core.errors import SynapseError

PRIMARY = "primary"
"""Durability class of a table that is not rebuilt from the journal."""

PROJECTION = "projection"
"""Durability class of a table that a startup walk rebuilds from the journal."""

MIXED = "mixed"
"""Durability class of a table whose rows follow the journal and whose marks do not."""

HUB_TABLE_CLASSES: Mapping[str, str] = MappingProxyType(
    {
        "events": PRIMARY,
        "operations": PRIMARY,
        "operation_outbox": PRIMARY,
        "delivery_receipts": PROJECTION,
        "delivery_receipt_outbox": MIXED,
        "delivery_requests": PRIMARY,
        "delivery_mutations": PRIMARY,
        "delivery_notifications": PRIMARY,
        "delivery_quarantine": PRIMARY,
        "mailbox_address_hits": PROJECTION,
        "mailbox_name_mentions": PROJECTION,
        "mailbox_pending_counts": PROJECTION,
        "mailbox_pending_layout": PROJECTION,
        "message_forward_outbox": PRIMARY,
        "message_forward_inbound": PRIMARY,
        "message_forward_remote_deliveries": PRIMARY,
        "store_format": PRIMARY,
        "sqlite_sequence": PRIMARY,
    }
)
"""Classes of the tables every hub database opens, including the sequence counter."""

AEF_OUTBOX_TABLE = "aef_outbox"
"""Table created only when the receipt outbox family is enrolled."""

SEPARATE_STORE_CLASSES: Mapping[str, Mapping[str, str]] = MappingProxyType(
    {
        "attachment": MappingProxyType(
            {
                "objects": PRIMARY,
                "refs": PRIMARY,
                "uploads": PRIMARY,
                "peer_read_audit": PRIMARY,
            }
        ),
        "aef-emission": MappingProxyType(
            {
                "aef_log_metadata": PRIMARY,
                "aef_receipts": PRIMARY,
            }
        ),
        "aef-replay": MappingProxyType({"aef_receipt_index": PRIMARY}),
        "app-tasks": MappingProxyType(
            {
                "tasks": PRIMARY,
                "events": PRIMARY,
                "sqlite_sequence": PRIMARY,
            }
        ),
        "spend": MappingProxyType(
            {
                "events": PRIMARY,
                "operations": PRIMARY,
                "sqlite_sequence": PRIMARY,
            }
        ),
        "migration": MappingProxyType(
            {
                "schema_migrations": PRIMARY,
                "store_migration_attempts": PRIMARY,
            }
        ),
    }
)
"""Classes of the tables that live in a store file other than the hub database."""


class UnclassifiedTableError(SynapseError, ValueError):
    """A live table has no pinned durability class.

    The constructor records ``names`` and explains the conformance failure.

    Parameters
    ----------
    names : tuple[str, ...]
        Table names the catalogue does not classify, in sorted order.

    Attributes
    ----------
    code : str, default="unclassified_table"
        Stable machine-readable failure class of this error.
    """

    code: str = "unclassified_table"

    def __init__(self, names: tuple[str, ...]) -> None:
        self.names = names
        joined = ", ".join(names)
        super().__init__(f"unclassified tables: {joined}")


class MissingClassifiedTableError(SynapseError, ValueError):
    """A pinned table is absent from the live database.

    The constructor records ``names`` and explains the missing pin.

    Parameters
    ----------
    names : tuple[str, ...]
        Pinned table names the live database did not create, in sorted order.

    Attributes
    ----------
    code : str, default="missing_classified_table"
        Stable machine-readable failure class of this error.
    """

    code: str = "missing_classified_table"

    def __init__(self, names: tuple[str, ...]) -> None:
        self.names = names
        joined = ", ".join(names)
        super().__init__(f"missing classified tables: {joined}")


def hub_table_classes(*, aef_enrolled: bool) -> Mapping[str, str]:
    """Return the hub pin, including the receipt outbox only when it is enrolled.

    Parameters
    ----------
    aef_enrolled : bool
        Whether the opener created the receipt outbox. The sequence counter is
        always included.

    Returns
    -------
    Mapping[str, str]
        An immutable name-to-class map.
    """
    classes = dict(HUB_TABLE_CLASSES)
    if aef_enrolled:
        classes[AEF_OUTBOX_TABLE] = PRIMARY
    return MappingProxyType(classes)


def separate_store_classes(store: str) -> Mapping[str, str]:
    """Return the pin for one separate store.

    Parameters
    ----------
    store : str
        One of ``attachment``, ``aef-emission``, ``aef-replay``, ``app-tasks``,
        ``spend`` or ``migration``.

    Returns
    -------
    Mapping[str, str]
        An immutable name-to-class map for that store.

    Raises
    ------
    ValueError
        When ``store`` is not one of the named stores.
    """
    try:
        classes = SEPARATE_STORE_CLASSES[store]
    except KeyError:
        raise ValueError(f"unknown store {store!r}") from None
    return classes


def full_catalogue(*, aef_enrolled: bool) -> Mapping[str, str]:
    """Return every pinned table, hub and separate stores together.

    Parameters
    ----------
    aef_enrolled : bool
        Whether the hub pin includes the receipt outbox. Separate-store tables
        are always included. A name that appears in more than one store keeps
        the same class.

    Returns
    -------
    Mapping[str, str]
        An immutable name-to-class map.
    """
    merged: dict[str, str] = dict(hub_table_classes(aef_enrolled=aef_enrolled))
    for classes in SEPARATE_STORE_CLASSES.values():
        merged.update(classes)
    return MappingProxyType(merged)


def read_table_names(connection: Any) -> tuple[str, ...]:
    """Read the table names a live database actually created.

    Parameters
    ----------
    connection : Any
        A DB-API connection. Indexes and views are not tables and are omitted.
        The caller keeps ownership of the connection.

    Returns
    -------
    tuple[str, ...]
        Table names in the database order ``ORDER BY name``.
    """
    cursor = connection.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")
    rows: Sequence[Sequence[object]] = cursor.fetchall()
    return tuple(str(row[0]) for row in rows)


def unclassified_tables(names: Iterable[str], classified: Mapping[str, str]) -> tuple[str, ...]:
    """Return live table names that the pin does not classify.

    Parameters
    ----------
    names : Iterable[str]
        Table names read from a live database.
    classified : Mapping[str, str]
        The pin for that database.

    Returns
    -------
    tuple[str, ...]
        The names with no class, sorted. An empty tuple means every live table
        is pinned.
    """
    return tuple(sorted(name for name in names if name not in classified))


def missing_classified_tables(
    names: Iterable[str], classified: Mapping[str, str]
) -> tuple[str, ...]:
    """Return pinned names that the live database did not create.

    Parameters
    ----------
    names : Iterable[str]
        Table names read from a live database.
    classified : Mapping[str, str]
        The pin that database is required to meet.

    Returns
    -------
    tuple[str, ...]
        Pinned names absent from ``names``, sorted.
    """
    present = set(names)
    return tuple(sorted(name for name in classified if name not in present))


def require_classified(names: Iterable[str], classified: Mapping[str, str]) -> None:
    """Refuse a database whose live tables and pin disagree.

    Parameters
    ----------
    names : Iterable[str]
        Table names read from a live database.
    classified : Mapping[str, str]
        The pin for that database.

    Raises
    ------
    UnclassifiedTableError
        When a live table has no class. This is reported before any missing pin.
    MissingClassifiedTableError
        When a pinned table was not created.
    """
    present = tuple(names)
    unknown = unclassified_tables(present, classified)
    if unknown:
        raise UnclassifiedTableError(unknown)
    missing = missing_classified_tables(present, classified)
    if missing:
        raise MissingClassifiedTableError(missing)
