# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — what a real hub answers in each case that was agreed before the run
"""The answers that the parties of a governed change agreed on before anybody ran it.

One case is one line of that agreement. Each runs on a hub of its own, over its socket,
and nothing here calls the ledger. The cases that a program checks offline, on the
evidence bundle and on the statement, are not the hub's: it opens neither document.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.client import connect

import operation_attempt_scenario as scene
import settlement_scenario as settle
from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import read_until_type, send_json
from synapse_channel.core.approvals import APPROVAL_NOTE_KIND, format_approval_note
from synapse_channel.core.execution_outcome import OutcomeState
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType

ADMIT = MessageType.OPERATION_ADMISSION
RETAIN = MessageType.OPERATION_CUSTODY
WITHDRAW = MessageType.OPERATION_CUSTODY_WITHDRAWAL


@pytest.fixture
def store(tmp_path: Path) -> Iterator[EventStore]:
    """Yield the journal of the hub and close it afterwards."""
    journal = EventStore(tmp_path / "hub.db")
    yield journal
    journal.close()


async def admit(run: settle.Bench, seen: int, **changes: Any) -> dict[str, Any]:
    """Ask for an admission as the admitter; the key is the number of rows so far."""
    fields = run.admission(seen, **changes)
    return await run.ask(settle.ADMITTER, ADMIT, f"admit-{len(run.rows())}", **fields)


async def retain(run: settle.Bench, digest: str, **changes: Any) -> dict[str, Any]:
    """Ask for the custody of an admission as the custodian."""
    fields = run.custody(digest, **changes)
    return await run.ask(settle.CUSTODIAN, RETAIN, f"retain-{len(run.rows())}", **fields)


async def verified(run: settle.Bench, **intent: Any) -> int:
    """Open and end the attempt and let the checker verify it."""
    await run.open(**intent)
    await run.end()
    return await run.observe()


async def settled(run: settle.Bench) -> tuple[int, str]:
    """Verify, admit and retain; return the observation and the admission."""
    seen = await verified(run)
    digest = (await admit(run, seen))["admission_sha256"]
    assert (await retain(run, digest))["answer"] == "recorded"
    assert (await eligibility(run)) == (True, "eligible")
    return seen, digest


async def eligibility(run: settle.Bench) -> tuple[bool, str]:
    """Return whether the attempt is eligible, and the reason."""
    status = await run.status()
    assert status["answer"] == "status", status
    return status["eligible"], status["reason"]


async def no_admission(run: settle.Bench) -> None:
    """The judge says nothing."""
    await verified(run)
    assert await eligibility(run) == (False, "not_admitted")


async def no_acknowledgement(run: settle.Bench) -> None:
    """The keeper says nothing."""
    assert (await admit(run, await verified(run)))["answer"] == "recorded"
    assert await eligibility(run) == (False, "no_matching_custody")


async def custody_of_another_admission(run: settle.Bench) -> None:
    """The keeper names an admission that the attempt does not have."""
    await admit(run, await verified(run))
    assert (await retain(run, "7" * 64))["answer"] == "admission_digest_mismatch"
    assert await eligibility(run) == (False, "no_matching_custody")


async def observer_is_the_executor(run: settle.Bench) -> None:
    """The hub keeps no observation of the executor, so there is nothing to admit."""
    await run.open()
    await run.end()
    seen = scene.verification("observed", "verified", attempt_id=run.attempt)
    own = await scene.record(run.seats[scene.WORKER], **seen)
    assert (own["status"], own["reason"]) == ("refused", "verifier_is_actor")
    assert (await admit(run, 1))["answer"] == "stale_state"
    assert await eligibility(run) == (False, "not_admitted")


async def actor_settles_its_own_work(run: settle.Bench) -> None:
    """The worker declared the operation and opened its attempt."""
    seen = await verified(run)
    own = await run.ask(scene.WORKER, ADMIT, "own", **run.admission(seen))
    assert own["answer"] == "actor_forbidden"
    digest = (await admit(run, seen))["admission_sha256"]
    own = await run.ask(scene.WORKER, RETAIN, "own-2", **run.custody(digest))
    assert own["answer"] == "actor_forbidden"
    named = run.about(admission_sha256=digest, reason="mine")
    own = await run.ask(scene.WORKER, WITHDRAW, "own-3", **named)
    assert own["answer"] == "actor_forbidden"


async def another_seat_takes_the_declared_task_over(run: settle.Bench) -> None:
    """Only the declarer opens an attempt, so no hub has an executor beside a declarer."""
    worker = run.seats[scene.WORKER]
    digest = await scene.declare(worker, await scene.claim(worker), intent=scene.statement())
    await scene.review(run.seats[scene.REVIEWER], digest)
    await scene.approve(run.seats[scene.APPROVER], digest)
    await scene.answer(
        worker,
        lambda: worker.agent.release(scene.TASK),
        lambda frame: (
            frame.get("type") == MessageType.RELEASE_GRANTED and frame.get("task_id") == scene.TASK
        ),
    )
    heir = run.seats[scene.CHECKER]
    opened = await scene.attempt(heir, await scene.claim(heir), digest, "k1")
    assert (opened["answer"], opened.get("attempt_id") or "") == ("not_claim_holder", "")
    assert run.rows() == []


async def caller_without_the_grant(run: settle.Bench) -> None:
    """The one that may keep cannot admit, and the one that may admit cannot keep."""
    seen = await verified(run)
    wrong = await run.ask(settle.CUSTODIAN, ADMIT, "wrong", **run.admission(seen))
    assert wrong["answer"] == "not_authorised"
    digest = (await admit(run, seen))["admission_sha256"]
    wrong = await run.ask(settle.ADMITTER, RETAIN, "wrong-2", **run.custody(digest))
    assert wrong["answer"] == "not_authorised"


async def observation_without_an_effect(run: settle.Bench) -> None:
    """Nothing is admitted after an unclear or an absent effect; a refusal is a row."""
    await run.open()
    await run.end()
    for effect in ("unknown", "absent"):
        seen = await run.observe(effect)
        assert (await admit(run, seen))["answer"] == "observation_not_decisive"
    refused = await admit(run, seen, verdict="refused", reason="effect_absent")
    assert refused["answer"] == "recorded"


async def contradiction_after_custody(run: settle.Bench) -> None:
    """A later positive observation does not bring the eligibility back."""
    await settled(run)
    await run.observe("absent")
    assert await eligibility(run) == (False, "contradiction_disqualified")
    await run.observe()
    assert await eligibility(run) == (False, "contradiction_disqualified")


async def contradiction_before_custody(run: settle.Bench) -> None:
    """The keeper may still retain the admitted result; that does not make it eligible."""
    digest = (await admit(run, await verified(run)))["admission_sha256"]
    await run.observe("absent")
    assert await eligibility(run) == (False, "contradiction_disqualified")
    assert (await retain(run, digest))["answer"] == "recorded"
    assert await eligibility(run) == (False, "contradiction_disqualified")


async def contradiction_that_names_no_attempt(run: settle.Bench) -> None:
    """The record of an older checker speaks against every attempt of the operation."""
    await settled(run)
    unnamed = scene.verification("observed", "not_verified")
    assert (await scene.record(run.seats[scene.CHECKER], **unnamed))["status"] == "accepted"
    assert await eligibility(run) == (False, "contradiction_disqualified")
    await run.observe()
    assert await eligibility(run) == (False, "contradiction_disqualified")


async def second_judgement_after_a_contradiction(run: settle.Bench) -> None:
    """The latest observation contradicts the admitted one, and the judge says so."""
    await settled(run)
    seen = await run.observe("absent")
    refused = {"admission_index": 1, "verdict": "refused", "reason": "observation_not_positive"}
    assert (await admit(run, seen, **refused))["answer"] == "recorded"
    assert await eligibility(run) == (False, "not_admitted")


async def second_judgement_after_a_repaired_contradiction(run: settle.Bench) -> None:
    """A positive observation follows the contradiction; the judge does not forget it."""
    await settled(run)
    await run.observe("absent")
    seen = await run.observe()
    refused = {"verdict": "refused", "reason": "contradicted_after_admission"}
    assert (await admit(run, seen, admission_index=1, **refused))["answer"] == "recorded"
    assert await eligibility(run) == (False, "not_admitted")
    third = await admit(run, seen, admission_index=2)
    assert third["answer"] == "correction_limit_reached"


async def correction_after_custody(run: settle.Bench) -> None:
    """The custody stays in the journal, and only its withdrawal can follow."""
    seen, first = await settled(run)
    refused = {"admission_index": 1, "verdict": "refused", "reason": "evidence_incomplete"}
    second = (await admit(run, seen, **refused))["admission_sha256"]
    assert await eligibility(run) == (False, "not_admitted")
    assert (await run.status())["custody_disposition"] == "retained"
    assert (await retain(run, second))["answer"] == "custody_already_recorded"
    named = run.about(admission_sha256=first, reason="the verdict was corrected")
    assert (await run.ask(settle.CUSTODIAN, WITHDRAW, "w", **named))["answer"] == "recorded"


async def approval_withdrawn_before_the_opening(run: settle.Bench) -> None:
    """The latest note decides, so no attempt opens and there is nothing to settle."""
    worker, approver = run.seats[scene.WORKER], run.seats[scene.APPROVER]
    epoch = await scene.claim(worker)
    digest = await scene.declare(worker, epoch, intent=scene.statement())
    await scene.review(run.seats[scene.REVIEWER], digest)
    await scene.approve(approver, digest)
    text = format_approval_note(subject=f"sha256:{digest}", state="rejected", reason="early")
    await scene.note(approver, APPROVAL_NOTE_KIND, text)
    opened = await scene.attempt(worker, epoch, digest, "k1")
    assert (opened["answer"], opened.get("attempt_id") or "") == ("not_approved", "")
    assert run.rows() == []


async def approval_withdrawn_after_the_opening(run: settle.Bench) -> None:
    """The attempt was opened on the approval, so its result is judged as any other."""
    await run.open()
    text = format_approval_note(subject=f"sha256:{run.digest}", state="rejected", reason="late")
    await scene.note(run.seats[scene.APPROVER], APPROVAL_NOTE_KIND, text)
    await run.end()
    digest = (await admit(run, await run.observe()))["admission_sha256"]
    assert (await retain(run, digest))["answer"] == "recorded"
    assert await eligibility(run) == (True, "eligible")


async def generation_and_rules_disagree(run: settle.Bench) -> None:
    """The intent names compiled rules, and this hub reads no generation of them."""
    seen = await verified(run, rule_generation="sha256:" + "a" * 64)
    assert (await admit(run, seen))["answer"] == "stale_state"
    assert (await admit(run, seen, parent_generation=1))["answer"] == "stale_state"
    assert await eligibility(run) == (False, "not_admitted")


async def field_that_the_request_does_not_know(run: settle.Bench) -> None:
    """Nobody states about itself, or in the place of the hub, what the hub knows."""
    seen = await verified(run)
    assert (await admit(run, seen, authenticated=True))["answer"] == "invalid_request"
    assert (await admit(run, seen, intent_sha256=run.digest))["answer"] == "invalid_request"
    digest = (await admit(run, seen))["admission_sha256"]
    named = f"{scene.OPERATION}:{run.attempt}"
    assert (await retain(run, digest, submission_id=named))["answer"] == "invalid_request"
    assert len(run.rows()) == 1


async def observation_older_than_the_end(run: settle.Bench) -> None:
    """What was seen before the attempt had ended can be refused and not admitted."""
    await run.open()
    early = await run.observe()
    await run.end()
    assert (await admit(run, early))["answer"] == "observation_not_decisive"
    refused = await admit(run, early, verdict="refused", reason="rows_out_of_order")
    assert refused["answer"] == "recorded"
    assert await eligibility(run) == (False, "not_admitted")
    later = await admit(run, await run.observe(), admission_index=1)
    assert later["answer"] == "recorded"


async def attempt_without_an_effect(run: settle.Bench) -> None:
    """The executor says that it did nothing; the judge refuses what is seen afterwards."""
    await run.open()
    report = scene.outcome(OutcomeState.CONFIRMED_FAILED)
    assert (await scene.record(run.seats[scene.WORKER], **report))["status"] == "accepted"
    seen = await run.observe()
    refused = await admit(run, seen, verdict="refused", reason="attempt_without_effect")
    assert refused["answer"] == "recorded"
    assert await eligibility(run) == (False, "not_admitted")


CASES: dict[str, Callable[[settle.Bench], Awaitable[None]]] = {
    "the-judge-gives-no-admission": no_admission,
    "the-keeper-gives-no-acknowledgement": no_acknowledgement,
    "custody-of-another-admission": custody_of_another_admission,
    "the-observer-is-the-executor": observer_is_the_executor,
    "an-actor-settles-its-own-work": actor_settles_its_own_work,
    "another-seat-takes-the-declared-task-over": another_seat_takes_the_declared_task_over,
    "a-caller-without-the-grant": caller_without_the_grant,
    "an-observation-without-an-effect": observation_without_an_effect,
    "a-contradiction-after-custody": contradiction_after_custody,
    "a-contradiction-before-custody": contradiction_before_custody,
    "a-contradiction-that-names-no-attempt": contradiction_that_names_no_attempt,
    "a-second-judgement-after-a-contradiction": second_judgement_after_a_contradiction,
    "a-second-judgement-after-a-repaired-contradiction": (
        second_judgement_after_a_repaired_contradiction
    ),
    "a-correction-to-refused-after-custody": correction_after_custody,
    "an-approval-withdrawn-before-the-opening": approval_withdrawn_before_the_opening,
    "an-approval-withdrawn-after-the-opening": approval_withdrawn_after_the_opening,
    "generation-and-rules-disagree": generation_and_rules_disagree,
    "a-field-that-the-request-does-not-know": field_that_the_request_does_not_know,
    "an-observation-older-than-the-end": observation_older_than_the_end,
    "an-attempt-without-an-effect": attempt_without_an_effect,
}


@pytest.mark.parametrize("case", list(CASES))
async def test_the_hub_answers_as_agreed(case: str, store: EventStore) -> None:
    """Run one case on a hub of its own."""
    async with settle.bench(store) as run:
        await CASES[case](run)


async def test_a_caller_that_is_not_authenticated_settles_nothing(store: EventStore) -> None:
    """The hub knows no credentials, so a name is only what the caller says."""
    async with settle.bench(store, known=False) as run:
        seen = await verified(run)
        assert (await admit(run, seen))["answer"] == "unauthenticated"
        assert (await retain(run, "7" * 64))["answer"] == "unauthenticated"
        assert await eligibility(run) == (False, "not_admitted")


async def test_a_connection_that_lost_its_name_settles_under_no_other(
    store: EventStore, caplog: pytest.LogCaptureFixture
) -> None:
    """Its first token proved the first name, and a shared token proves no other one."""
    caplog.set_level("INFO", logger="synapse.hub")
    async with settle.bench(store) as run:
        seen = await verified(run)
        async with connect(run.uri) as lost:
            first = {"sender": "X/desk", "token": settle.credential("X/desk")}
            await send_json(lost, **first, type="heartbeat")
            await read_until_type(lost, "welcome")
            await send_json(lost, **first, type="who_request")
            await read_until_type(lost, "who_snapshot")
            assert run.hub.clients.revoke_name("X/desk") is not None

            second = {"sender": "ADM/desk", "token": settle.SHARED, "idem_key": "second"}
            await send_json(lost, **second, type=ADMIT, **run.admission(seen))
            async with asyncio.timeout(HANG_GUARD_SECONDS):
                while not (run.rows() or "frame dropped sender=ADM/desk " in caplog.text):
                    await asyncio.sleep(0.01)
        assert run.rows() == []
        assert (await admit(run, seen))["answer"] == "recorded"


async def test_everything_in_order_is_eligible_also_after_a_cold_start(store: EventStore) -> None:
    """A second hub on the same journal says the same."""
    async with settle.bench(store) as run:
        await settled(run)
        said = await run.status()
    async with settle.bench(store) as later:
        later.attempt = run.attempt
        again = await later.status()
    compared = set(said) - {"timestamp", "sender", "target", "hub_id"}
    assert {name: again[name] for name in compared} == {name: said[name] for name in compared}
    assert (again["eligible"], again["reason"]) == (True, "eligible")
