# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a governed run of a real hub settled from its own journal
"""A run that a real hub journalled is settled, and only when the journal names its end.

The hub and the settlement ledger read one journal. These tests let a real hub
write it, from the claim to the independent verification, and then settle the
attempt from those rows alone.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

import pytest

import operation_attempt_scenario as scene
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel.core.acl import OPERATION_ADMIT, OPERATION_CUSTODY, AclPolicy, AclRule
from synapse_channel.core.coordination_settlement import (
    VERDICT_ADMITTED,
    AdmissionRecord,
    CoordinationSettlementLedger,
    SettlementError,
)
from synapse_channel.core.execution_outcome import OutcomeState
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.operation_attempt_ledger import STATE_CLOSED, AttemptLedger
from synapse_channel.core.persistence import EventStore

ADMITTER = "ADM/reviewer"
CUSTODIAN = "CUST/keeper"
CANDIDATE = "commit:" + "1" * 40
SETTLERS = AclPolicy(
    [
        AclRule(OPERATION_ADMIT, "claim", "T*", "ADM", "the reviewer admits"),
        AclRule(OPERATION_CUSTODY, "claim", "T*", "CUST", "the keeper retains"),
    ]
)


async def _governed_run(store: EventStore) -> str:
    """Let a real hub journal one attempt that an independent seat verified; return its id."""
    names = (scene.WORKER, scene.REVIEWER, scene.APPROVER, scene.CHECKER)
    hub = SynapseHub(journal=store, acl_policy=scene.policy())
    async with running_hub(hub) as (_hub, uri), AsyncExitStack() as stack:
        seats = [await connect_agent(name, uri) for name in names]
        stack.push_async_callback(close_agents, *seats)
        worker, reviewer, approver, checker = seats
        epoch = await scene.claim(worker)
        digest = await scene.declare(worker, epoch, intent=scene.statement())
        await scene.review(reviewer, digest)
        await scene.approve(approver, digest)
        attempt = str((await scene.attempt(worker, epoch, digest, "k1"))["attempt_id"])
        for seat, fields in (
            (worker, scene.outcome(OutcomeState.CONFIRMED_DONE)),
            (checker, scene.verification("observed", "verified", attempt_id=attempt)),
        ):
            answer = await scene.record(seat, **fields)
            assert answer["status"] == "accepted", answer
    return attempt


def _admit(ledger: CoordinationSettlementLedger, attempt: str, seen: int) -> AdmissionRecord:
    return ledger.record_admission(
        operation_id=scene.OPERATION,
        attempt_id=attempt,
        sender=ADMITTER,
        verdict=VERDICT_ADMITTED,
        observation_seq=seen,
        parent_generation=1,
        expected_admission_head=0,
        current_parent_generation=1,
        acl_policy=SETTLERS,
        authenticated=True,
    )


def _observed_at(ledger: CoordinationSettlementLedger, attempt: str) -> int:
    seen = ledger.settlement_status(scene.OPERATION, attempt).latest_observation_seq
    assert seen is not None
    return seen


async def test_a_verified_run_of_a_real_hub_is_admitted_and_retained(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        attempt = await _governed_run(store)
        ledger = CoordinationSettlementLedger(store)
        assert ledger.settlement_status(scene.OPERATION, attempt).reason == "not_admitted"
        admission = _admit(ledger, attempt, _observed_at(ledger, attempt))
        ledger.record_custody(
            operation_id=scene.OPERATION,
            attempt_id=attempt,
            sender=CUSTODIAN,
            admission_sha256=admission.admission_sha256,
            candidate_id=CANDIDATE,
            acl_policy=SETTLERS,
            authenticated=True,
        )
        settled = ledger.settlement_status(scene.OPERATION, attempt)
        assert (settled.eligible, settled.reason) == (True, "eligible")
        after_a_restart = CoordinationSettlementLedger(store)
        assert after_a_restart.settlement_status(scene.OPERATION, attempt) == settled
        states = {
            ledger.attempt_state(scene.OPERATION, attempt),
            after_a_restart.attempt_state(scene.OPERATION, attempt),
            AttemptLedger(store).attempt_state(scene.OPERATION, attempt),
        }
        assert states == {STATE_CLOSED}
    finally:
        store.close()


@pytest.mark.parametrize("actor", [scene.WORKER, scene.CHECKER])
async def test_nobody_without_the_grant_admits_the_run_of_a_real_hub(
    tmp_path: Path, actor: str
) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        attempt = await _governed_run(store)
        ledger = CoordinationSettlementLedger(store)
        granted = AclPolicy([AclRule(OPERATION_ADMIT, "claim", "T*", "P", "the worker's project")])
        with pytest.raises(SettlementError) as refused:
            ledger.record_admission(
                operation_id=scene.OPERATION,
                attempt_id=attempt,
                sender=actor,
                verdict=VERDICT_ADMITTED,
                observation_seq=_observed_at(ledger, attempt),
                parent_generation=1,
                expected_admission_head=0,
                current_parent_generation=1,
                acl_policy=granted,
                authenticated=True,
            )
        expected = "actor_forbidden" if actor == scene.WORKER else "not_authorised"
        assert refused.value.reason == expected
    finally:
        store.close()


def _as_an_earlier_release(kind: str, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Return the row as a hub wrote it that did not yet name an outcome's attempt."""
    unnamed = kind == EventKind.OPERATION_OUTCOME
    return {key: value for key, value in payload.items() if not (unnamed and key == "attempt_id")}


async def test_the_end_that_an_earlier_release_left_unnamed_is_never_admitted(
    tmp_path: Path,
) -> None:
    now, before = EventStore(tmp_path / "hub.db"), EventStore(tmp_path / "earlier.db")
    try:
        attempt = await _governed_run(now)
        for row in now.iter_events():
            before.append(row.kind, _as_an_earlier_release(row.kind, row.payload), ts=row.ts)
        settled, ledger = CoordinationSettlementLedger(now), CoordinationSettlementLedger(before)
        assert ledger.attempt_state(scene.OPERATION, attempt) == STATE_CLOSED
        assert AttemptLedger(before).attempt_state(scene.OPERATION, attempt) == STATE_CLOSED
        with pytest.raises(SettlementError) as refused:
            _admit(ledger, attempt, _observed_at(ledger, attempt))
        assert refused.value.reason == "attempt_end_unnamed"

        _admit(settled, attempt, _observed_at(settled, attempt))
        (row,) = now.read_since(0, kinds=(EventKind.OPERATION_ADMISSION,))
        before.append(row.kind, dict(row.payload), durable=True)
        named_too_late = {"operation_id": scene.OPERATION, "attempt_id": attempt, "sender": "S/s"}
        before.append(EventKind.OPERATION_SEALED, named_too_late, durable=True)
        ledger.reload()
        with pytest.raises(SettlementError) as still_refused:
            _admit(ledger, attempt, _observed_at(ledger, attempt))
        assert still_refused.value.reason == "attempt_end_unnamed"
        assert ledger.settlement_status(scene.OPERATION, attempt).reason == "not_admitted"
        assert ledger.operation_eligible(scene.OPERATION) is False
    finally:
        now.close()
        before.close()
