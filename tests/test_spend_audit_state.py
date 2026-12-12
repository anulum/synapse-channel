# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — spend pool audit replay
"""Replay durable owner events to distinguish closure, exposure and overrun blocks."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from synapse_channel.core.spend_ledger import SpendLedger
from synapse_channel.core.spend_pool import fold
from test_spend_ledger import OWNER, PEER, T0, _ledger, _request, _settle


def test_expired_fully_charged_grant_stays_open_until_reconciliation(tmp_path: Path) -> None:
    """A closed sibling and zero remaining exposure must not hide an unfinished grant."""
    ledger = _ledger(tmp_path)
    assert not fold(ledger.audit("pool-a")).unresolved()
    first = ledger.reserve(PEER, _request(), now=T0)
    assert ledger.settle(PEER, _settle(str(first["reservation_id"])), now=T0)["settled"]
    second = ledger.reserve(PEER, _request(key="k2", operation="call-2"), now=T0)
    rid = str(second["reservation_id"])
    assert ledger.settle(PEER, _settle(rid, amount="11", final=False), now=T0)["settled"]

    later = T0 + timedelta(hours=1)
    owner = SpendLedger(tmp_path / "spend" / "ledger.sqlite3", owner_hub_id=OWNER)
    status = owner.status("pool-a", now=later)
    assert status["active_agents"] == 0 and status["outstanding"] == "0"
    assert status["settled"] == "16" and status["overruns"] == []
    before = owner.audit("pool-a")
    assert fold(before).unresolved()
    receipt = {
        "pool_id": "pool-a",
        "reservation_id": rid,
        "amount": "11",
        "evidence_ref": "invoice-42",
        "cause": "confirmed total",
    }
    assert owner.reconcile(receipt, now=later)["reconciled"]
    assert not fold(ledger.audit("pool-a")).unresolved()
    assert ledger.status("pool-a", now=later) == status
    assert fold(before).unresolved()


def test_final_overrun_blocks_grants_even_with_no_open_reservations(tmp_path: Path) -> None:
    """Final usage closes a grant while its overrun still requires owner evidence."""
    ledger = _ledger(tmp_path)
    rid = str(ledger.reserve(PEER, _request(), now=T0)["reservation_id"])
    assert ledger.settle(PEER, _settle(rid, amount="12"), now=T0)["overrun"]
    owner = SpendLedger(tmp_path / "spend" / "ledger.sqlite3", owner_hub_id=OWNER)
    state = fold(owner.audit("pool-a"))
    assert not state.unresolved()
    assert state.overruns() == (rid,)
    refused = owner.reserve(PEER, _request(key="k2"), now=T0)
    assert refused["admitted"] is False
    assert owner.audit("pool-a")[-1]["body"]["reason"] == "unreconciled_overrun"
    assert not fold(owner.audit("pool-a")).unresolved()
    assert owner.reconcile(
        {
            "pool_id": "pool-a",
            "reservation_id": rid,
            "amount": "12",
            "evidence_ref": "invoice-43",
            "cause": "confirmed overrun",
        },
        now=T0,
    )["reconciled"]
    cleared = fold(ledger.audit("pool-a"))
    assert not cleared.unresolved() and cleared.overruns() == ()
    assert ledger.reserve(PEER, _request(key="k3"), now=T0)["admitted"]
    assert fold(ledger.audit("pool-a")).unresolved()
