# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a journal of an earlier release settles nothing it does not name
"""An attempt is settled only when the journal names the attempt that ended.

A real hub writes the journal here. A copy of it loses the one name that earlier
releases did not write, and everything else stays: that copy is what a hub finds
after an upgrade.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import operation_attempt_scenario as scene
import settlement_scenario as settle
from synapse_channel.core.coordination_settlement import CoordinationSettlementLedger
from synapse_channel.core.journal import EventKind
from synapse_channel.core.operation_attempt_ledger import STATE_CLOSED, AttemptLedger
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType


def _as_an_earlier_release(kind: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Return the row as a hub wrote it that did not yet name an outcome's attempt."""
    unnamed = kind == EventKind.OPERATION_OUTCOME
    return {key: value for key, value in payload.items() if not (unnamed and key == "attempt_id")}


async def test_the_end_that_an_earlier_release_left_unnamed_is_never_admitted(
    tmp_path: Path,
) -> None:
    """Ask the upgraded hub to admit, then add the row that the present release wrote."""
    now, before = EventStore(tmp_path / "hub.db"), EventStore(tmp_path / "earlier.db")
    try:
        async with settle.ended(now) as (run, seen):
            for row in now.iter_events():
                before.append(row.kind, _as_an_earlier_release(row.kind, row.payload), ts=row.ts)
            await run.ask(
                settle.ADMITTER, MessageType.OPERATION_ADMISSION, "admit", **run.admission(seen)
            )
        assert AttemptLedger(before).attempt_state(scene.OPERATION, run.attempt) == STATE_CLOSED
        async with settle.bench(before) as upgraded:
            upgraded.attempt = run.attempt
            refused = await upgraded.ask(
                settle.ADMITTER, MessageType.OPERATION_ADMISSION, "admit", **run.admission(seen)
            )
            assert (refused["answer"], refused["seq"]) == ("attempt_end_unnamed", 0)

        # Neither the admission of another journal nor a later name makes up for it.
        ((_seq, kind, admitted),) = run.rows()
        before.append(kind, admitted, durable=True)
        late = {"operation_id": scene.OPERATION, "attempt_id": run.attempt, "sender": "S/s"}
        before.append(EventKind.OPERATION_SEALED, late, durable=True)
        ledger = CoordinationSettlementLedger(before)
        assert ledger.settlement_status(scene.OPERATION, run.attempt).reason == "not_admitted"
        assert ledger.operation_eligible(scene.OPERATION) is False
    finally:
        now.close()
        before.close()


async def test_a_long_journal_is_read_to_its_end(tmp_path: Path) -> None:
    """The admission stands behind a thousand rows of other operations; hub and copy see it."""
    store = EventStore(tmp_path / "hub.db")
    try:
        async with settle.ended(store) as (run, seen):
            for number in range(1000):
                store.append(EventKind.OPERATION_VERIFIED, {"operation_id": f"other-{number}"})
            admitted = await run.ask(
                settle.ADMITTER, MessageType.OPERATION_ADMISSION, "admit", **run.admission(seen)
            )
            live = await run.status()
        cold = CoordinationSettlementLedger(store).settlement_status(scene.OPERATION, run.attempt)
    finally:
        store.close()
    assert admitted["answer"] == "recorded"
    assert live["reason"] == cold.reason == "no_matching_custody"
    assert live["admission_sha256"] == cold.admission_sha256 == admitted["admission_sha256"]
