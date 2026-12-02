# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — sovereign cell identity
"""The store opener records a cell, and the peer opener refuses every other cell."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import ExitStack, closing
from pathlib import Path

import pytest

from synapse_channel import __version__
from synapse_channel.cli import build_parser
from synapse_channel.cli_hub_journal import open_event_journal
from synapse_channel.cli_hub_startup import HubStartup, HubStartupFactories
from synapse_channel.core.aef_runtime import AefRuntimeConfig
from synapse_channel.core.cell_identity import (
    UNASSIGNED_CELL,
    CellIdentityError,
    expected_service,
    open_cell_peer,
    open_store_cell,
    read_cell_id,
    refuse_cell_migration,
)
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.message_auth_durable import DurableMessageAuthReplayStore
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.persistence_store_format import STORE_FORMAT
from synapse_channel.core.store_migration import DeclaredMigration, apply_declared_migration
from synapse_channel.dashboard_store_feeds import build_receipts_feed


def _unused(*_args: object, **_kwargs: object) -> None:
    raise AssertionError("unused")


def _hub(*_args: object, **_kwargs: object) -> SynapseHub:
    raise AssertionError("unused")


def _replay(*_args: object, **_kwargs: object) -> DurableMessageAuthReplayStore:
    raise AssertionError("unused")


def _drain(_config: AefRuntimeConfig) -> int:
    raise AssertionError("unused")


def test_a_new_journal_records_its_cell_and_a_reopen_cannot_change_it(tmp_path: Path) -> None:
    """The cell is written once, at creation, and read back from the store."""
    database = tmp_path / "hub.db"
    created = EventStore(database, cell_id="cell-a")
    try:
        assert read_cell_id(created.storage.connection) == "cell-a"
        assert expected_service("cell-a") == "synapse-hub:cell-a"
        assert STORE_FORMAT == 2
    finally:
        created.close()
    reopened = EventStore(database, cell_id="cell-a")
    try:
        assert read_cell_id(reopened.storage.connection) == "cell-a"
    finally:
        reopened.close()
    with pytest.raises(CellIdentityError, match="written once"):
        EventStore(database, cell_id="cell-b").close()


def test_an_unassigned_journal_peers_only_with_unassigned(tmp_path: Path) -> None:
    """No cell stays unassigned and refuses an assigned peer."""
    database = tmp_path / "hub.db"
    store = EventStore(database)
    try:
        assert read_cell_id(store.storage.connection) == UNASSIGNED_CELL
        assert expected_service(UNASSIGNED_CELL) == "synapse-channel"
        open_cell_peer(store, UNASSIGNED_CELL, "synapse-channel")
        with pytest.raises(CellIdentityError, match="refuses peer"):
            open_cell_peer(store, "cell-a", "synapse-hub:cell-a")
        with pytest.raises(CellIdentityError, match="different service"):
            open_cell_peer(store, UNASSIGNED_CELL, "synapse-hub:cell-a")
        kinds = [
            row[0]
            for row in store.storage.connection.execute(
                "SELECT kind FROM events WHERE kind = 'cell_federation_refused'"
            )
        ]
    finally:
        store.close()
    assert kinds == ["cell_federation_refused", "cell_federation_refused"]


def test_a_cell_refuses_another_cell_even_when_the_service_names_itself(tmp_path: Path) -> None:
    """A service that spells this cell does not admit a peer that declared another."""
    database = tmp_path / "hub.db"
    store = EventStore(database, cell_id="cell-a")
    try:
        open_cell_peer(store, "cell-a", "synapse-hub:cell-a")
        with pytest.raises(CellIdentityError, match="refuses peer cell cell-b"):
            open_cell_peer(store, "cell-b", "synapse-hub:cell-a")
        with pytest.raises(CellIdentityError, match="does not match"):
            open_cell_peer(store, "cell-a", "synapse-channel")
        row = store.storage.connection.execute(
            "SELECT payload FROM events WHERE kind = 'cell_federation_refused'"
        ).fetchone()
    finally:
        store.close()
    assert row is not None
    assert "cell-b" in row[0]


def test_floor_below_two_does_not_trust_a_cell_column(tmp_path: Path) -> None:
    """A floor-1 record is unassigned even if a cell value is sitting in the row."""
    database = tmp_path / "hub.db"
    EventStore(database, cell_id="cell-a").close()
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("UPDATE store_format SET floor = 1 WHERE id = 1")
        connection.execute("PRAGMA user_version = 1")
        connection.commit()
        assert read_cell_id(connection) == UNASSIGNED_CELL
    empty = sqlite3.connect(":memory:")
    empty.execute("PRAGMA user_version = 2")
    assert read_cell_id(empty) == UNASSIGNED_CELL
    empty.close()


def test_the_hub_journal_opener_records_the_cell_flag(tmp_path: Path) -> None:
    """``synapse hub --cell`` reaches the store through the journal opener."""
    database = tmp_path / "hub.db"
    args = build_parser().parse_args(["hub", "--db", str(database), "--cell", "cell-a"])
    context = HubStartup(
        args=args,
        factories=HubStartupFactories(
            runner=_unused,
            hub=_hub,
            journal=EventStore,
            replay=_replay,
            logging=_unused,
            tls=_unused,
            certificate_pin_support=_unused,
            drain_aef=_drain,
        ),
        resources=ExitStack(),
    )
    open_event_journal(context)
    assert context.config.journal is not None
    try:
        assert read_cell_id(context.config.journal.storage.connection) == "cell-a"
    finally:
        context.config.journal.close()


def test_a_migration_that_writes_a_cell_is_refused(tmp_path: Path) -> None:
    """An existing store stays unchanged when a migration names the cell column."""
    database = tmp_path / "hub.db"
    store = EventStore(database)
    try:
        migration = DeclaredMigration(
            identity="cell-write",
            base_schema_sha256="ab" * 32,
            statements=("UPDATE store_format SET cell_id = 'cell-a'",),
            schema_sha256="cd" * 32,
            user_version=1,
        )
        with pytest.raises(CellIdentityError, match="must not write"):
            apply_declared_migration(store.storage.connection, migration, attempt="once")
        assert read_cell_id(store.storage.connection) == UNASSIGNED_CELL
        present = store.storage.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'schema_migrations'"
        ).fetchone()
    finally:
        store.close()
    assert present is None
    refuse_cell_migration(("SELECT 1",))


def test_bad_cell_names_and_a_store_that_already_has_rows_are_refused(tmp_path: Path) -> None:
    """Assignment accepts one lowercase cell name, and only on a new store."""
    with pytest.raises(CellIdentityError, match="must match"):
        EventStore(tmp_path / "reserved.db", cell_id="unassigned").close()
    with pytest.raises(CellIdentityError, match="must match"):
        EventStore(tmp_path / "upper.db", cell_id="Cell").close()
    bare = sqlite3.connect(tmp_path / "rows.db")
    bare.execute("CREATE TABLE events (seq INTEGER)")
    bare.execute("INSERT INTO events VALUES (3)")
    bare.commit()
    with pytest.raises(CellIdentityError, match="written once"):
        open_store_cell(bare, release=__version__, cell_id="cell-a")
    bare.close()
    prior = sqlite3.connect(tmp_path / "prior.db")
    prior.execute("CREATE TABLE events (seq INTEGER)")
    prior.execute(
        "CREATE TABLE store_format ("
        "id INTEGER PRIMARY KEY, floor INTEGER NOT NULL, "
        "floor_release TEXT NOT NULL, last_writer_release TEXT NOT NULL)"
    )
    prior.execute("INSERT INTO store_format VALUES (1, 1, 'x', 'x')")
    prior.commit()
    with pytest.raises(CellIdentityError, match="written once"):
        open_store_cell(prior, release=__version__, cell_id="cell-a")
    prior.close()
    missing = sqlite3.connect(":memory:")
    missing.execute("PRAGMA user_version = 2")
    missing.execute(
        "CREATE TABLE store_format ("
        "id INTEGER PRIMARY KEY, floor INTEGER NOT NULL, "
        "floor_release TEXT NOT NULL, last_writer_release TEXT NOT NULL)"
    )
    missing.execute("INSERT INTO store_format VALUES (1, 2, 'x', 'x')")
    assert read_cell_id(missing) == UNASSIGNED_CELL
    missing.close()


@pytest.mark.parametrize(
    ("peer", "reason"), [("other-cell", "cell_mismatch"), ("local-cell", "service_mismatch")]
)
def test_cell_refusal_receipt_exposes_only_cell_digests(
    tmp_path: Path, peer: str, reason: str
) -> None:
    """Read an actual federation refusal through the universal receipt feed."""
    path = tmp_path / "journal.db"
    with EventStore(path, cell_id="local-cell") as store:
        with pytest.raises(CellIdentityError):
            open_cell_peer(store, peer, "private-service")
        row = next(iter(store.iter_events()))
    raw = build_receipts_feed(path)["receipts"]
    assert isinstance(raw, list) and len(raw) == 1
    (receipt,) = raw
    assert receipt["kind"] == "cell-federation-refusal"
    assert receipt["actor"] == hashlib.sha256(b"local-cell").hexdigest()
    assert receipt["subject"] == hashlib.sha256(peer.encode()).hexdigest()
    assert receipt["payload"] == {"reason_code": reason}
    assert receipt["seq"] == row.seq and receipt["ts"] == row.ts
    assert all(
        value not in json.dumps(receipt) for value in (peer, "local-cell", "private-service")
    )
