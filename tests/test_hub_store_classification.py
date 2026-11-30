# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — hub store classification on the real openers
"""Conformance of the pinned store classes against databases the product opens."""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from synapse_channel.core.aef_emission import AefReceiptLog
from synapse_channel.core.aef_replay_store import AefDurableReceiptIndex
from synapse_channel.core.app_tasks import AppTaskError, get
from synapse_channel.core.attachment_store import AttachmentStore
from synapse_channel.core.hub_store_classification import (
    AEF_OUTBOX_TABLE,
    MIXED,
    PRIMARY,
    PROJECTION,
    MissingClassifiedTableError,
    UnclassifiedTableError,
    full_catalogue,
    hub_table_classes,
    missing_classified_tables,
    read_table_names,
    require_classified,
    separate_store_classes,
    unclassified_tables,
)
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.receipt_signing import ReceiptSigningKey, receipt_key_id
from synapse_channel.core.spend_ledger import SpendLedger
from synapse_channel.core.sqlite_schema import schema_digest
from synapse_channel.core.store_migration import (
    DeclaredMigration,
    MigrationRefused,
    apply_declared_migration,
)


def _assert_live_pin(connection: sqlite3.Connection, classified: Mapping[str, str]) -> None:
    names = read_table_names(connection)
    assert unclassified_tables(names, classified) == ()
    assert missing_classified_tables(names, classified) == ()
    require_classified(names, classified)


def _signing_key() -> ReceiptSigningKey:
    private = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
    public = private.public_key().public_bytes(encoding=Encoding.Raw, format=PublicFormat.Raw)
    return ReceiptSigningKey(key_id=receipt_key_id(public), private_key=private)


def test_a_plain_hub_matches_the_pin_and_an_unclassed_table_fails(tmp_path: Path) -> None:
    """The real hub opener meets the pin, and a table with no class is named."""
    store = EventStore(tmp_path / "hub.db")
    try:
        connection = store.storage.connection
        classes = hub_table_classes(aef_enrolled=False)
        names = read_table_names(connection)
        assert classes["events"] == PRIMARY
        assert classes["operation_outbox"] == PRIMARY
        assert classes["delivery_receipts"] == PROJECTION
        assert classes["delivery_receipt_outbox"] == MIXED
        assert classes["delivery_quarantine"] == PRIMARY
        assert classes["mailbox_pending_layout"] == PROJECTION
        assert classes["message_forward_outbox"] == PRIMARY
        assert classes["store_format"] == PRIMARY
        assert classes["sqlite_sequence"] == PRIMARY
        assert "sqlite_sequence" in names
        assert AEF_OUTBOX_TABLE not in names
        assert AEF_OUTBOX_TABLE not in classes
        _assert_live_pin(connection, classes)
        connection.execute("CREATE TABLE zeta (id INTEGER)")
        connection.execute("CREATE TABLE alpha (id INTEGER)")
        unknown = unclassified_tables(read_table_names(connection), classes)
        assert unknown == ("alpha", "zeta")
        with pytest.raises(UnclassifiedTableError) as caught:
            require_classified(read_table_names(connection), classes)
        assert caught.value.names == ("alpha", "zeta")
    finally:
        store.close()


def test_an_enrolled_receipt_outbox_is_pinned(tmp_path: Path) -> None:
    """Enrolling the receipt family adds its table and no other hub table."""
    store = EventStore(tmp_path / "hub.db", aef_outbox_kinds=("chat",))
    try:
        classes = hub_table_classes(aef_enrolled=True)
        names = read_table_names(store.storage.connection)
        assert AEF_OUTBOX_TABLE in names
        assert classes[AEF_OUTBOX_TABLE] == PRIMARY
        assert classes["sqlite_sequence"] == PRIMARY
        _assert_live_pin(store.storage.connection, classes)
        catalogue = full_catalogue(aef_enrolled=True)
        assert catalogue[AEF_OUTBOX_TABLE] == PRIMARY
        assert catalogue["objects"] == PRIMARY
        assert catalogue["schema_migrations"] == PRIMARY
        assert "aef_outbox" not in full_catalogue(aef_enrolled=False)
    finally:
        store.close()


def test_a_pin_that_names_an_uncreated_table_fails(tmp_path: Path) -> None:
    """A class with no live table is a conformance failure of its own."""
    store = EventStore(tmp_path / "hub.db")
    try:
        names = read_table_names(store.storage.connection)
        padded = dict(hub_table_classes(aef_enrolled=False))
        padded["absent_table"] = PRIMARY
        assert missing_classified_tables(names, padded) == ("absent_table",)
        with pytest.raises(MissingClassifiedTableError) as caught:
            require_classified(names, padded)
        assert caught.value.names == ("absent_table",)
        assert unclassified_tables((), padded) == ()
    finally:
        store.close()


def test_an_unknown_store_name_is_refused() -> None:
    """The separate-store pin accepts only the stores the catalogue names."""
    with pytest.raises(ValueError, match="unknown store"):
        separate_store_classes("no-such-store")


def test_separate_store_openers_match_their_pins(tmp_path: Path) -> None:
    """Each separate store the product opens contains exactly its pinned tables."""
    attachment_root = tmp_path / "attachments"
    attachment_root.mkdir(mode=0o700)
    attachment = AttachmentStore(attachment_root)
    try:
        _assert_live_pin(attachment.db, separate_store_classes("attachment"))
    finally:
        attachment.db.close()

    replay_path = tmp_path / "replay.db"
    replay = AefDurableReceiptIndex(replay_path)
    try:
        with closing(sqlite3.connect(replay_path)) as connection:
            _assert_live_pin(connection, separate_store_classes("aef-replay"))
    finally:
        replay.close()

    emission_path = tmp_path / "emission.db"
    with AefReceiptLog(emission_path, hub_id="hub.example", signing_key=_signing_key()):
        pass
    with closing(sqlite3.connect(emission_path)) as connection:
        _assert_live_pin(connection, separate_store_classes("aef-emission"))

    spend_home = tmp_path / "spend"
    spend_home.mkdir(mode=0o700)
    ledger = SpendLedger(spend_home / "ledger.sqlite3", owner_hub_id="hub-owner")
    with closing(sqlite3.connect(ledger.path)) as connection:
        _assert_live_pin(connection, separate_store_classes("spend"))

    app_path = tmp_path / "tasks" / "app.sqlite3"
    with pytest.raises(AppTaskError, match="task not found"):
        get(app_path, "missing-task")
    with closing(sqlite3.connect(app_path)) as connection:
        _assert_live_pin(connection, separate_store_classes("app-tasks"))


def test_migration_bookkeeping_tables_are_pinned(tmp_path: Path) -> None:
    """The migration opener's bookkeeping tables have the migration pin."""
    path = tmp_path / "migrated.db"
    with closing(sqlite3.connect(path)) as connection:
        base = schema_digest(connection)
        refused = DeclaredMigration(
            identity="bookkeeping-pin",
            base_schema_sha256=base,
            statements=("SELECT 1",),
            schema_sha256="0" * 64,
            user_version=1,
        )
        with pytest.raises(MigrationRefused) as caught:
            apply_declared_migration(connection, refused, attempt="bookkeeping-pin-1")
        assert caught.value.reason == "produced_schema_differs"
        accepted = DeclaredMigration(
            identity="bookkeeping-pin",
            base_schema_sha256=base,
            statements=("SELECT 1",),
            schema_sha256=caught.value.observed_schema_sha256,
            user_version=1,
        )
        assert (
            apply_declared_migration(connection, accepted, attempt="bookkeeping-pin-1") == "applied"
        )
        _assert_live_pin(connection, separate_store_classes("migration"))
