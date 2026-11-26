# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — under --ladder on, no automated approval opens an attempt at A1
"""Attempt-time enforcement of the ``--ladder on`` A1 floor for automated approvals.

An automated approval may be recorded before an operation declares its intent,
or before the hub is restarted with ``--ladder on``. At ``operation_attempt``
time the hub must still refuse to open an attempt on an automated approval
while any scope containing the operation stands at ``A1``, while allowing a
person's approval, an automated approval once every containing scope stands at
``A2`` or above, and unchanged behaviour when ``--ladder`` is off.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

import operation_attempt_scenario as scene
from hub_e2e_helpers import AgentHandle, close_agents, connect_agent, running_hub
from synapse_channel.core.acl import OPERATION_JUDGE, OPERATION_LEVEL, AclPolicy, AclRule
from synapse_channel.core.authorisation_intent import compose_intent, parse_intent_statement
from synapse_channel.core.execution_outcome import OutcomeState
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.operation_attempt_ledger import AttemptLedger
from synapse_channel.core.operation_attempts import (
    APPROVAL_EXPIRED,
    APPROVAL_STALE,
    APPROVED_FRESH,
    APPROVER_UNAUTHORISED,
    ApprovalFact,
    AttemptFacts,
    AttemptRequest,
    OperationFact,
    decide,
)
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.role_grants import RoleGrants

OPERATOR = "H/operator"
JUDGE = "R/judge"
LEAD = "P/lead"
GRANTS = RoleGrants({"P/person": frozenset({LEAD}), "H/person": frozenset({OPERATOR})})
RAISE_ITEMS = [{"item": "incorrect_acceptances", "max": 0}]
NOW = 1_800_000_000.0
DIGEST = "d" * 64


def _policy() -> AclPolicy:
    return AclPolicy(
        [
            *scene.policy().rules,
            AclRule(OPERATION_LEVEL, "level-scope", "*", "H", "operators set levels"),
            AclRule(OPERATION_JUDGE, "level-scope", "*", "R", "judges judge raises"),
        ]
    )


def _hub(store: EventStore, *, ladder_enabled: bool = True) -> SynapseHub:
    return SynapseHub(
        journal=store,
        acl_policy=_policy(),
        role_grants=GRANTS,
        ladder_enabled=ladder_enabled,
    )


@asynccontextmanager
async def _seats(uri: str) -> AsyncIterator[dict[str, AgentHandle]]:
    names = (scene.WORKER, scene.REVIEWER, scene.APPROVER, scene.CHECKER, OPERATOR, JUDGE, LEAD)
    handles = {name: await connect_agent(name, uri) for name in names}
    try:
        yield handles
    finally:
        await close_agents(*handles.values())


def _precompute_digest(operation_id: str, statement_doc: dict[str, Any]) -> str:
    statement = parse_intent_statement(statement_doc, "file")
    intent = compose_intent(
        statement,
        task_id=scene.TASK,
        operation_id=operation_id,
        effect="file",
        target={"path": "out/result.txt", "sha256": scene.TARGET_SHA},
        actor=scene.WORKER,
    )
    return intent.sha256


async def _level_msg(handle: AgentHandle, msg_type: str, key: str, **fields: Any) -> dict[str, Any]:
    return await scene.answer(
        handle,
        lambda: handle.agent.send_message(msg_type, idem_key=key, **fields),
        lambda frame: (
            frame.get("type") == MessageType.OPERATION_LEVEL_RESULT
            and frame.get("request_key") == key
        ),
    )


async def _raise_scope_to_a2(seats: dict[str, AgentHandle], scope: str, tag: str) -> None:
    crit = await _level_msg(
        seats[OPERATOR],
        MessageType.OPERATION_LEVEL_CRITERIA,
        f"{tag}-c",
        scope=scope,
        target="A2",
        items=RAISE_ITEMS,
    )
    assert crit["answer"] == "criteria_recorded", crit
    crit_digest = crit["record"]["digest"]
    judged = await _level_msg(
        seats[JUDGE],
        MessageType.OPERATION_LEVEL_JUDGEMENT,
        f"{tag}-j",
        scope=scope,
        digest=crit_digest,
        verdict="met",
    )
    assert judged["answer"] == "judgement_recorded", judged
    raised = await _level_msg(
        seats[OPERATOR],
        MessageType.OPERATION_LEVEL_RAISE,
        f"{tag}-r",
        scope=scope,
        target="A2",
        digest=crit_digest,
        judgement_seq=judged["seq"],
    )
    assert raised["answer"] == "raised", raised


async def test_pre_declared_automated_approval_is_refused_at_attempt_time_under_ladder(
    tmp_path: Path,
) -> None:
    """An automated approval posted before declaration cannot open an attempt at A1."""
    store = EventStore(tmp_path / "hub.db")
    try:
        async with running_hub(_hub(store, ladder_enabled=True)) as (_h, uri):
            async with _seats(uri) as seats:
                epoch = await scene.claim(seats[scene.WORKER])
                statement_doc = scene.statement()
                digest = _precompute_digest("op-pre", statement_doc)
                await scene.review(seats[scene.REVIEWER], digest)
                await scene.approve(seats[scene.APPROVER], digest, reason="pre-declared auto")
                declared_digest = await scene.declare(
                    seats[scene.WORKER], epoch, operation_id="op-pre", intent=statement_doc
                )
                assert declared_digest == digest
                refused = await scene.attempt(
                    seats[scene.WORKER], epoch, digest, "k-auto", operation_id="op-pre"
                )
                await scene.approve(seats[LEAD], digest, reason="person approves")
                opened = await scene.attempt(
                    seats[scene.WORKER], epoch, digest, "k-person", operation_id="op-pre"
                )
        rows = [
            dict(row.payload)
            for row in store.read_since(0, kinds=(EventKind.OPERATION_ATTEMPT_ANSWERED,))
        ]
    finally:
        store.close()
    assert (refused["answer"], refused["payload"]) == (
        APPROVER_UNAUTHORISED,
        "an automated approval needs level A2 or above (scope operation:op-pre is at A1)",
    )
    assert refused["live"] == {"attempt_state": "none", "replayed": False}
    assert opened["answer"] == APPROVED_FRESH
    assert [row["answer"] for row in rows] == [APPROVER_UNAUTHORISED, APPROVED_FRESH]


async def test_pre_declared_automated_approval_after_trigger_and_wider_a1_scope_is_refused(
    tmp_path: Path,
) -> None:
    """Post-trigger pre-declaration and wider A1 scopes both refuse automated attempts."""
    store = EventStore(tmp_path / "hub.db")
    try:
        async with running_hub(_hub(store, ladder_enabled=True)) as (_h, uri):
            async with _seats(uri) as seats:
                epoch = await scene.claim(seats[scene.WORKER])
                for index, scope in enumerate(
                    ("operation:op-1", "effect:file", "project:P", "installation")
                ):
                    await _raise_scope_to_a2(seats, scope, f"init-{index}")
                d1 = await scene.declare(
                    seats[scene.WORKER], epoch, operation_id="op-1", intent=scene.statement()
                )
                await scene.review(seats[scene.REVIEWER], d1)
                await scene.approve(seats[scene.APPROVER], d1, reason="a2 auto")
                open1 = await scene.attempt(
                    seats[scene.WORKER], epoch, d1, "k1", operation_id="op-1"
                )
                assert open1["answer"] == APPROVED_FRESH
                assert (
                    await scene.record(
                        seats[scene.WORKER], **scene.outcome(OutcomeState.CONFIRMED_DONE, "op-1")
                    )
                )["status"] == "accepted"
                assert (
                    await scene.record(
                        seats[scene.CHECKER], **scene.verification("observed", "verified", "op-1")
                    )
                )["status"] == "accepted"
                # Trigger steps all scopes back down to A1.
                assert (
                    await scene.record(
                        seats[scene.CHECKER],
                        **scene.verification("observed", "not_verified", "op-1"),
                    )
                )["status"] == "accepted"

                # Post automated approval AFTER the trigger, BEFORE declaring op-2.
                stmt2 = scene.statement(arguments_sha256="a" * 64)
                d2 = _precompute_digest("op-2", stmt2)
                await scene.review(seats[scene.REVIEWER], d2)
                await scene.approve(seats[scene.APPROVER], d2, reason="post-trigger pre-declare")
                assert (
                    await scene.declare(
                        seats[scene.WORKER], epoch, operation_id="op-2", intent=stmt2
                    )
                ) == d2
                after_trigger = await scene.attempt(
                    seats[scene.WORKER], epoch, d2, "k2", operation_id="op-2"
                )

                # Raise the three narrower scopes to A2, leaving installation at A1.
                for index, scope in enumerate(("operation:op-3", "effect:file", "project:P")):
                    await _raise_scope_to_a2(seats, scope, f"part-{index}")
                stmt3 = scene.statement(arguments_sha256="b" * 64)
                d3 = _precompute_digest("op-3", stmt3)
                await scene.review(seats[scene.REVIEWER], d3)
                await scene.approve(seats[scene.APPROVER], d3, reason="wider scope still a1")
                assert (
                    await scene.declare(
                        seats[scene.WORKER], epoch, operation_id="op-3", intent=stmt3
                    )
                ) == d3
                wider_a1 = await scene.attempt(
                    seats[scene.WORKER], epoch, d3, "k3", operation_id="op-3"
                )
    finally:
        store.close()
    assert (after_trigger["answer"], after_trigger["payload"]) == (
        APPROVER_UNAUTHORISED,
        "an automated approval needs level A2 or above (scope operation:op-2 is at A1)",
    )
    assert (wider_a1["answer"], wider_a1["payload"]) == (
        APPROVER_UNAUTHORISED,
        "an automated approval needs level A2 or above (scope installation is at A1)",
    )


async def test_automated_approval_from_non_ladder_run_is_refused_after_restart_with_ladder_on(
    tmp_path: Path,
) -> None:
    """Enabling --ladder on restart refuses an automated approval recorded while it was off."""
    path = tmp_path / "hub.db"
    store = EventStore(path)
    try:
        async with running_hub(_hub(store, ladder_enabled=False)) as (_h, uri):
            async with _seats(uri) as seats:
                epoch = await scene.claim(seats[scene.WORKER])
                digest = await scene.declare(
                    seats[scene.WORKER], epoch, operation_id="op-r", intent=scene.statement()
                )
                await scene.review(seats[scene.REVIEWER], digest)
                await scene.approve(seats[scene.APPROVER], digest, reason="before ladder")
    finally:
        store.close()

    reopened = EventStore(path)
    try:
        async with running_hub(_hub(reopened, ladder_enabled=True)) as (_h, uri):
            async with _seats(uri) as seats:
                epoch = await scene.claim(seats[scene.WORKER])
                refused = await scene.attempt(
                    seats[scene.WORKER], epoch, digest, "k-restart", operation_id="op-r"
                )
    finally:
        reopened.close()
    assert (refused["answer"], refused["payload"]) == (
        APPROVER_UNAUTHORISED,
        "an automated approval needs level A2 or above (scope operation:op-r is at A1)",
    )


async def test_person_a2_and_non_ladder_pre_declared_approvals_still_open(tmp_path: Path) -> None:
    """Person approvals at A1, all-A2 automated approvals, and non-ladder hubs remain allowed."""
    store = EventStore(tmp_path / "ladder.db")
    try:
        async with running_hub(_hub(store, ladder_enabled=True)) as (_h, uri):
            async with _seats(uri) as seats:
                epoch = await scene.claim(seats[scene.WORKER])
                # 1. Pre-declared person approval at A1 opens under --ladder on.
                stmt_person = scene.statement(arguments_sha256="1" * 64)
                d_person = _precompute_digest("op-person", stmt_person)
                await scene.review(seats[scene.REVIEWER], d_person)
                await scene.approve(seats[LEAD], d_person, reason="pre-declared person")
                await scene.declare(
                    seats[scene.WORKER], epoch, operation_id="op-person", intent=stmt_person
                )
                person_open = await scene.attempt(
                    seats[scene.WORKER], epoch, d_person, "k-p", operation_id="op-person"
                )

                # 2. Pre-declared automated approval when all four scopes are already A2 opens.
                for index, scope in enumerate(
                    ("operation:op-a2", "effect:file", "project:P", "installation")
                ):
                    await _raise_scope_to_a2(seats, scope, f"all-{index}")
                stmt_a2 = scene.statement(arguments_sha256="2" * 64)
                d_a2 = _precompute_digest("op-a2", stmt_a2)
                await scene.review(seats[scene.REVIEWER], d_a2)
                await scene.approve(seats[scene.APPROVER], d_a2, reason="pre-declared a2 auto")
                await scene.declare(
                    seats[scene.WORKER], epoch, operation_id="op-a2", intent=stmt_a2
                )
                a2_open = await scene.attempt(
                    seats[scene.WORKER], epoch, d_a2, "k-a2", operation_id="op-a2"
                )
    finally:
        store.close()

    # 3. Default hub (--ladder off) allows pre-declared automated approval at A1.
    plain_store = EventStore(tmp_path / "plain.db")
    try:
        async with running_hub(_hub(plain_store, ladder_enabled=False)) as (_h, uri):
            async with _seats(uri) as seats:
                epoch = await scene.claim(seats[scene.WORKER])
                stmt_plain = scene.statement(arguments_sha256="3" * 64)
                d_plain = _precompute_digest("op-plain", stmt_plain)
                await scene.review(seats[scene.REVIEWER], d_plain)
                await scene.approve(seats[scene.APPROVER], d_plain, reason="non-ladder auto")
                await scene.declare(
                    seats[scene.WORKER], epoch, operation_id="op-plain", intent=stmt_plain
                )
                plain_open = await scene.attempt(
                    seats[scene.WORKER], epoch, d_plain, "k-plain", operation_id="op-plain"
                )
    finally:
        plain_store.close()

    assert person_open["answer"] == APPROVED_FRESH
    assert a2_open["answer"] == APPROVED_FRESH
    assert plain_open["answer"] == APPROVED_FRESH


def test_decide_ladder_floor_precedence_and_attempt_ledger_floor_scope() -> None:
    """Pure decision precedence and narrowest-first AttemptLedger.floor_scope semantics."""
    request = AttemptRequest("T1", "op-1", 3, DIGEST, "key-1")
    operation = OperationFact("T1", scene.WORKER, DIGEST, int(NOW) + 600, NOW - 60, effect="file")
    auto = ApprovalFact(41, scene.APPROVER, False, (), kind="automated")
    person = ApprovalFact(41, LEAD, False, (), kind="person")
    base = AttemptFacts(
        claim_refusal=None,
        operation=operation,
        gate_enabled=True,
        approval=auto,
        closed=False,
        attempt_open=False,
        approval_consumed=False,
        unreconciled=False,
        now=NOW,
    )

    floored = replace(base, ladder_floor="project:P")
    decision = decide(request, floored, requester=scene.WORKER)
    assert (decision.answer, decision.detail) == (
        APPROVER_UNAUTHORISED,
        "an automated approval needs level A2 or above (scope project:P is at A1)",
    )
    assert decide(request, replace(floored, approval=person), requester=scene.WORKER).answer == (
        APPROVED_FRESH
    )
    assert decide(request, base, requester=scene.WORKER).answer == APPROVED_FRESH

    # Earlier steps (stale level_line, expired deadline, actor/project mismatch) win over floor.
    stale = decide(request, replace(floored, level_line=("project:P", 50)), requester=scene.WORKER)
    assert stale.answer == APPROVAL_STALE
    expired = decide(
        request, replace(floored, now=float(operation.deadline or 0)), requester=scene.WORKER
    )
    assert expired.answer == APPROVAL_EXPIRED
    own = decide(
        request,
        replace(floored, approval=replace(auto, approver=scene.WORKER)),
        requester=scene.WORKER,
    )
    assert (own.answer, own.detail) == (APPROVER_UNAUTHORISED, "the approver is the intent's actor")
    # Floor wins over later steps (closed, attempt_open, unreconciled).
    closed_floored = decide(
        request,
        replace(floored, closed=True, attempt_open=True, unreconciled=True),
        requester=scene.WORKER,
    )
    assert (closed_floored.answer, closed_floored.detail) == (
        APPROVER_UNAUTHORISED,
        "an automated approval needs level A2 or above (scope project:P is at A1)",
    )

    # AttemptLedger.floor_scope checks scopes narrowest-first and returns None once all are >= A2.
    ledger = AttemptLedger(None)
    ledger.note_declaration("op-1", operation)
    assert ledger.floor_scope("op-1") == "operation:op-1"
    ledger.note_level("operation:op-1", 1, level="A2", epoch=1)
    assert ledger.floor_scope("op-1") == "effect:file"
    ledger.note_level("effect:file", 2, level="A2", epoch=1)
    assert ledger.floor_scope("op-1") == "project:P"
    ledger.note_level("project:P", 3, level="A2", epoch=1)
    assert ledger.floor_scope("op-1") == "installation"
    ledger.note_level("installation", 4, level="A2", epoch=1)
    assert ledger.floor_scope("op-1") is None
