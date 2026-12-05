# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — private allowance alert receipt database
"""Verify durable attempt claims and store separation."""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest

from synapse_channel.core.allowance_alert_receipts import (
    AlertReceipt,
    begin_alert_attempt,
    finish_alert_attempt,
    open_alert_receipts,
    previous_alert_receipt,
)
from synapse_channel.core.allowance_alerts import AllowanceAlertError


def test_concurrent_claims_and_interrupted_attempt_survive_reopen(tmp_path: Path) -> None:
    """Only one concurrent process may claim a stable recipient notice."""
    path = tmp_path / "receipts" / "receipts.db"
    source = tmp_path / "allowance" / "ledger.db"

    def attempt() -> bool:
        with closing(open_alert_receipts(path, allowance_store=source)) as connection:
            return begin_alert_attempt(connection, "stable-notice")

    with ThreadPoolExecutor(2) as pool:
        left, right = (pool.submit(attempt) for _ in range(2))
        assert sorted([left.result(), right.result()]) == [False, True]

    with closing(open_alert_receipts(path, allowance_store=source)) as connection:
        assert previous_alert_receipt(connection, "stable-notice") == AlertReceipt("attempting")
        assert not begin_alert_attempt(connection, "stable-notice")
        finish_alert_attempt(connection, "stable-notice", AlertReceipt("queued", 42))
        assert previous_alert_receipt(connection, "stable-notice") == AlertReceipt("queued", 42)
        assert previous_alert_receipt(connection, "missing-notice") is None
        with pytest.raises(AllowanceAlertError, match="missing"):
            finish_alert_attempt(connection, "stable-notice", AlertReceipt("delivered", 42))
        with pytest.raises(AllowanceAlertError, match="invalid"):
            finish_alert_attempt(connection, "another-notice", AlertReceipt("attempting"))


def test_receipt_store_refuses_a_distinct_existing_sqlite_layout(tmp_path: Path) -> None:
    """Never initialise alert receipts on top of an unrelated database."""
    path = tmp_path / "user.db"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE archive (content TEXT)")
        connection.execute("INSERT INTO archive VALUES ('prior data')")
        connection.execute("PRAGMA user_version=1")
    path.chmod(0o600)
    before = path.read_bytes()
    with pytest.raises(AllowanceAlertError, match="separate file"):
        open_alert_receipts(path, allowance_store=path)
    with pytest.raises(AllowanceAlertError, match="does not contain"):
        open_alert_receipts(path, allowance_store=tmp_path / "other.db")
    assert path.read_bytes() == before


def test_corrupt_receipt_cannot_be_reused_as_delivery_evidence(tmp_path: Path) -> None:
    """Refuse a receipt with a status outside the durable delivery vocabulary."""
    path = tmp_path / "receipts" / "receipts.db"
    source = tmp_path / "allowance" / "ledger.db"
    with closing(open_alert_receipts(path, allowance_store=source)) as connection:
        assert begin_alert_attempt(connection, "notice")
    with closing(sqlite3.connect(path)) as archive, archive:
        archive.execute("PRAGMA ignore_check_constraints=ON")
        archive.execute("UPDATE allowance_alert_receipts SET status = 'unknown'")
    initial = path.read_bytes()

    with (
        closing(open_alert_receipts(path, allowance_store=source)) as connection,
        pytest.raises(AllowanceAlertError, match="invalid recorded allowance alert status"),
    ):
        previous_alert_receipt(connection, "notice")

    assert path.read_bytes() == initial


def test_receipt_store_refuses_damaged_sqlite(tmp_path: Path) -> None:
    """Report unusable state without replacing the evidence."""
    path = tmp_path / "damaged.db"
    path.write_bytes(b"broken database")
    path.chmod(0o600)
    with pytest.raises(AllowanceAlertError, match="cannot open"):
        open_alert_receipts(path, allowance_store=tmp_path / "other.db")
    assert path.read_bytes() == b"broken database"
