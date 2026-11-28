# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the approval-load emergency reserve
"""Ordinary requests leave a reserve, and only an authorised sender may spend it."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, cast

import pytest

from synapse_channel.core.approval_load import LIMIT_ROLE, ApprovalLoad
from synapse_channel.core.approval_load_policy import (
    APPROVAL_LOAD_POLICY_SCHEMA,
    ApprovalLoadPolicy,
    ApprovalLoadPolicyError,
    ApprovalLoadRule,
    parse_approval_load_policy,
)
from synapse_channel.core.approvals import (
    ADDRESSING_TOKENS,
    ApprovalAddressing,
    ApprovalEvent,
    ApprovalReport,
    ApprovalStatus,
    approvals_to_json,
    format_approval_note,
)
from synapse_channel.core.handlers.approval_load_admission import (
    URGENCY_UNAUTHORISED,
    ApprovalLoadAdmission,
    approval_load_admission,
)
from synapse_channel.core.handlers.operation_stops import handle_operation_stop
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.role_grants import RoleGrants

RULE = {"request_rate": 4, "window_seconds": 100, "min_review_seconds": 1, "max_batch": 5}
GRANTS = RoleGrants({"P/lead": frozenset({"P/alice"})})


def _document(**sections: object) -> dict[str, object]:
    return {"schema": APPROVAL_LOAD_POLICY_SCHEMA, **sections}


def _rule(**extra: object) -> dict[str, object]:
    return {**RULE, **extra}


def _policy(*roles: str, **rule: object) -> ApprovalLoadPolicy:
    body = _rule(**rule)
    document: dict[str, object] = _document(roles={"P/person": body})
    reserved = body.get("reserved_rate", 0)
    if isinstance(reserved, int) and reserved > 0:
        document["reserve_roles"] = list(roles) or ["P/lead"]
    return parse_approval_load_policy(document)


class _Clock:
    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class _Hub:
    def __init__(self, load: ApprovalLoad, journal: EventStore, grants: RoleGrants | None) -> None:
        self.approval_load = load
        self.journal = journal
        self.role_grants = grants


def _note(state: str = "requested", **tokens: str) -> str:
    return format_approval_note(subject="S-1", state=state, **tokens)


def test_a_policy_without_a_reserve_keeps_its_digest() -> None:
    policy = parse_approval_load_policy(_document(roles={"P/person": RULE}, approvers={}))
    expected = {
        "schema": APPROVAL_LOAD_POLICY_SCHEMA,
        "roles": {"P/person": policy.roles["P/person"].to_json_obj()},
        "approvers": {},
    }
    canonical = json.dumps(expected, sort_keys=True, separators=(",", ":"))
    rendered = policy.to_json_obj()
    assert rendered == expected
    assert policy.sha256 == hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert "reserve_roles" not in rendered
    assert "reserved_rate" not in policy.roles["P/person"].to_json_obj()
    assert policy.reserve_roles == ()


def test_a_reserve_is_canonical_only_when_it_is_set() -> None:
    policy = _policy("P/lead", "P/duty", reserved_rate=2)
    assert policy.reserve_roles == ("P/duty", "P/lead")
    rendered = policy.to_json_obj()
    assert rendered["reserve_roles"] == ["P/duty", "P/lead"]
    assert rendered["roles"]["P/person"]["reserved_rate"] == 2
    explicit = parse_approval_load_policy(
        _document(roles={"P/person": _rule(reserved_rate=0)}, reserve_roles=[])
    )
    assert explicit.sha256 == parse_approval_load_policy(_document(roles={"P/person": RULE})).sha256


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (
            _document(roles={"P/person": _rule(reserved_rate=True)}, reserve_roles=["P/lead"]),
            "integer",
        ),
        (
            _document(roles={"P/person": _rule(reserved_rate=-1)}, reserve_roles=["P/lead"]),
            "integer",
        ),
        (
            _document(roles={"P/person": _rule(reserved_rate=5)}, reserve_roles=["P/lead"]),
            "integer",
        ),
        (
            _document(roles={"P/person": _rule(reserved_rate="2")}, reserve_roles=["P/lead"]),
            "integer",
        ),
        (_document(roles={"P/person": _rule(reserved_rate=2)}), "declared together"),
        (_document(roles={"P/person": RULE}, reserve_roles=["P/lead"]), "declared together"),
        (
            _document(roles={"P/person": _rule(reserved_rate=1)}, reserve_roles="P/lead"),
            "must be a list",
        ),
        (
            _document(roles={"P/person": _rule(reserved_rate=1)}, reserve_roles=[1]),
            "must be strings",
        ),
        (
            _document(
                roles={"P/person": _rule(reserved_rate=1)}, reserve_roles=["P/lead", "P/lead"]
            ),
            "repeats",
        ),
        (
            _document(roles={"P/person": _rule(reserved_rate=1)}, reserve_roles=["lead"]),
            "<project>/<name>",
        ),
    ],
)
def test_a_malformed_reserve_is_refused(data: object, message: str) -> None:
    with pytest.raises(ApprovalLoadPolicyError, match=message):
        parse_approval_load_policy(data)


def test_ordinary_requests_stop_at_the_unreserved_places_and_emergency_uses_the_rest() -> None:
    clock = _Clock(1000.0)
    load = ApprovalLoad(_policy(reserved_rate=2), clock=clock)
    matched = load.matched_rules(ApprovalAddressing(approver_role="P/person"), None)
    for _ in range(2):
        clock.now += 1
        assert load.reserve(matched)[0] is not None
    assert load.reserve(matched)[0] is None
    emergency, reason = load.reserve(matched, emergency=True)
    assert emergency is not None and emergency.is_emergency and reason is None
    clock.now += 1
    assert load.reserve(matched, emergency=True)[0] is not None
    assert load.reserve(matched, emergency=True)[0] is None
    assert load.reserve(matched)[0] is None


def test_an_emergency_only_rule_admits_no_ordinary_request() -> None:
    load = ApprovalLoad(_policy(reserved_rate=4))
    matched = load.matched_rules(ApprovalAddressing(approver_role="P/person"), None)
    assert load.reserve(matched)[0] is None
    assert load.reserve(matched, emergency=True)[0] is not None


def test_releasing_one_lane_at_the_same_instant_keeps_the_other() -> None:
    clock = _Clock(50.0)
    load = ApprovalLoad(_policy(reserved_rate=1, request_rate=2), clock=clock)
    matched = load.matched_rules(ApprovalAddressing(approver_role="P/person"), None)
    ordinary, _ = load.reserve(matched)
    emergency, _ = load.reserve(matched, emergency=True)
    assert ordinary is not None and emergency is not None
    assert ordinary.at == emergency.at
    load.release(ordinary)
    again, reason = load.reserve(matched)
    assert again is not None and reason is None


def test_the_admitted_row_names_only_an_emergency() -> None:
    load = ApprovalLoad(_policy(reserved_rate=1))
    matched = load.matched_rules(ApprovalAddressing(approver_role="P/person"), None)
    ordinary, _ = load.reserve(matched)
    emergency, _ = load.reserve(matched, emergency=True)
    assert ordinary is not None and emergency is not None
    plain = load.admission_row(
        ordinary,
        author="P/bob",
        subject="S-1",
        text_sha256="a" * 64,
        addressing=ApprovalAddressing(approver_role="P/person"),
    )
    marked = load.admission_row(
        emergency,
        author="P/alice",
        subject="S-1",
        text_sha256="b" * 64,
        addressing=ApprovalAddressing(approver_role="P/person", urgency="emergency"),
    )
    assert "urgency" not in plain
    assert marked["urgency"] == "emergency"


def test_a_restart_recounts_each_class(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        now = 20_000.0
        store.append(
            EventKind.APPROVAL_LOAD_ADMITTED,
            {"limits": [[LIMIT_ROLE, "P/person"]], "urgency": "emergency"},
            ts=now - 10,
            durable=True,
        )
        store.append(
            EventKind.APPROVAL_LOAD_ADMITTED,
            {"limits": [[LIMIT_ROLE, "P/person"]]},
            ts=now - 9,
            durable=True,
        )
        load = ApprovalLoad(_policy(reserved_rate=2, request_rate=3), clock=_Clock(now))
        load.start(store)
        matched = load.matched_rules(ApprovalAddressing(approver_role="P/person"), None)
        # The ordinary row already holds the one unreserved place. Emergency still fits.
        assert load.reserve(matched)[0] is None
        assert load.reserve(matched, emergency=True)[0] is not None
    finally:
        store.close()


def test_a_recounted_emergency_does_not_spend_the_ordinary_ceiling(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        now = 30_000.0
        store.append(
            EventKind.APPROVAL_LOAD_ADMITTED,
            {"limits": [[LIMIT_ROLE, "P/person"]], "urgency": "emergency"},
            ts=now - 5,
            durable=True,
        )
        load = ApprovalLoad(_policy(reserved_rate=1, request_rate=2), clock=_Clock(now))
        load.start(store)
        matched = load.matched_rules(ApprovalAddressing(approver_role="P/person"), None)
        assert load.reserve(matched)[0] is not None
    finally:
        store.close()


def _admit(
    hub: _Hub, sender: str, text: str, kind: str = "approval"
) -> tuple[str | None, ApprovalLoadAdmission | None]:
    return approval_load_admission(
        cast(Any, hub), sender=sender, task_id="T-1", kind=kind, text=text
    )


def test_an_unauthorised_emergency_is_not_counted(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        load = ApprovalLoad(_policy(reserved_rate=2))
        hub = _Hub(load, store, GRANTS)
        reason, admission = _admit(
            hub, "P/bob", _note(approver_role="P/person", urgency="emergency")
        )
        assert reason == URGENCY_UNAUTHORISED and admission is None
        assert _admit(hub, "P/bob", _note(approver_role="P/person"))[0] is None
        refused = store.read_since(0, kinds=(EventKind.VERDICT_RECORD_REFUSED,))
        assert refused[0].payload["reason"] == URGENCY_UNAUTHORISED
    finally:
        store.close()


def test_emergency_without_grants_or_roles_is_refused(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        bare = ApprovalLoadPolicy(
            roles={"P/person": ApprovalLoadRule(4, 100.0, 1.0, 5, reserved_rate=2)},
            approvers={},
        )
        text = _note(approver_role="P/person", urgency="emergency")
        for grants in (None, GRANTS):
            hub = _Hub(ApprovalLoad(bare), store, grants)
            reason, admission = _admit(hub, "P/alice", text)
            assert reason == URGENCY_UNAUTHORISED and admission is None
    finally:
        store.close()


def test_an_authorised_emergency_is_admitted_and_a_stray_one_matches_nothing(
    tmp_path: Path,
) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        load = ApprovalLoad(_policy(reserved_rate=2))
        hub = _Hub(load, store, GRANTS)
        reason, admission = _admit(
            hub, "P/alice", _note(approver_role="P/none", urgency="emergency")
        )
        assert reason is None and admission is None
        reason, admission = _admit(hub, "P/alice", _note(urgency="emergency"))
        assert reason is not None and "unaddressed" in reason and admission is None
        reason, admission = _admit(
            hub, "P/alice", _note(approver_role="P/person", urgency="emergency")
        )
        assert reason is None and isinstance(admission, ApprovalLoadAdmission)
        assert admission.row()["urgency"] == "emergency"
    finally:
        store.close()


def test_a_malformed_urgency_and_a_decision_do_not_touch_the_window(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        load = ApprovalLoad(_policy(request_rate=1))
        hub = _Hub(load, store, GRANTS)
        raw = "approval subject=S-1 state=requested approver_role=P/person urgency=soon"
        reason, _admission = _admit(hub, "P/alice", raw)
        assert reason is not None and "malformed" in reason
        decision = "approval subject=S-1 state=approved urgency=emergency approver=P/alice"
        assert _admit(hub, "P/alice", decision) == (None, None)
        assert load.reserve(load.matched_rules(ApprovalAddressing(approver_role="P/person"), None))[
            0
        ]
    finally:
        store.close()


def test_a_stop_is_outside_the_reserve_even_when_the_window_is_full(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        load = ApprovalLoad(_policy(reserved_rate=0, request_rate=1))
        matched = load.matched_rules(ApprovalAddressing(approver_role="P/person"), None)
        assert load.reserve(matched)[0] is not None
        hub = _Hub(load, store, GRANTS)
        assert _admit(hub, "P/alice", _note(approver_role="P/person"), kind="operation_stop") == (
            None,
            None,
        )
        source = Path(handle_operation_stop.__code__.co_filename).read_text(encoding="utf-8")
        assert "approval_load" not in source
    finally:
        store.close()


def test_urgency_is_a_request_token_and_does_not_address_a_note() -> None:
    text = _note(approver="P/alice", urgency="emergency")
    assert text.endswith("approver=P/alice urgency=emergency")
    assert "urgency" in ADDRESSING_TOKENS
    addressing = ApprovalAddressing(urgency="emergency")
    assert not addressing.is_addressed
    assert addressing.present() == {"urgency": "emergency"}
    with pytest.raises(ValueError, match="belong only to a request"):
        _note("approved", urgency="emergency")
    report = ApprovalReport(
        generated_from_seq=1,
        as_of=1.0,
        statuses=(
            ApprovalStatus(
                subject="S-1",
                current_state="awaiting_approval",
                requested_by="P/alice",
                requested_at=1.0,
                decided_by="",
                decided_at=0.0,
                decision_reason="",
                history=(
                    ApprovalEvent(
                        subject="S-1",
                        state="requested",
                        actor="P/alice",
                        reason="",
                        seq=1,
                        ts=1.0,
                        addressing=ApprovalAddressing(urgency="emergency", approver="P/alice"),
                    ),
                ),
            ),
        ),
    )
    statuses = approvals_to_json(report)["statuses"]
    assert isinstance(statuses, list)
    first = statuses[0]
    assert isinstance(first, dict)
    history = first["history"]
    assert isinstance(history, list)
    event = history[0]
    assert isinstance(event, dict)
    assert event["urgency"] == "emergency"
