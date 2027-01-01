# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a claim set is granted whole or refused whole
"""Witnesses for an atomic claim set."""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from synapse_channel.core.claim_set import CLAIM_SET_LIMIT, grant_claim_set
from synapse_channel.core.journal import EventKind
from synapse_channel.core.journal_replay import replay
from synapse_channel.core.namespace_ownership import NamespaceOwnership
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.state import SynapseState
from synapse_channel.dashboard_store_feeds import build_receipts_feed

ATTEMPT = "ab" * 16


def _member(task_id: str, path: str, namespace: str = "") -> dict[str, Any]:
    body: dict[str, Any] = {"task_id": task_id, "paths": [path]}
    if namespace:
        body["namespace"] = namespace
    return body


def _kinds(store: EventStore) -> list[str]:
    return [event.kind for event in store.iter_events()]


def test_a_clean_set_is_one_journal_row_and_replays_whole(tmp_path: Path) -> None:
    state = SynapseState()
    store = EventStore(tmp_path / "journal.db")
    decision = grant_claim_set(
        state,
        "H/operator",
        [_member("T1", "src/a.py"), _member("T2", "src/b.py")],
        attempt_id=ATTEMPT,
        journal=store,
        now=10.0,
    )
    assert decision.granted
    assert decision.task_ids == ("T1", "T2")
    assert set(state.claims) == {"T1", "T2"}
    assert state.claims["T1"].paths == ("src/a.py",)
    assert _kinds(store) == [EventKind.CLAIM_SET_GRANTED]

    restored = replay(store, now=10.0).state
    assert set(restored.claims) == {"T1", "T2"}
    assert restored.claims["T2"].owner == "H/operator"
    assert restored.claims["T2"].paths == ("src/b.py",)
    assert restored.claims["T1"].epoch == state.claims["T1"].epoch


def test_a_grant_row_with_a_non_object_member_restores_nothing(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "journal.db")
    store.append(EventKind.CLAIM_SET_GRANTED, {"members": ["bad"]}, durable=True)
    assert replay(store, now=10.0).state.claims == {}


def test_one_conflict_grants_nothing(tmp_path: Path) -> None:
    state = SynapseState()
    assert state.claim("other", "T2", paths=["src/shared.py"], now=10.0)[0]
    store = EventStore(tmp_path / "journal.db")
    decision = grant_claim_set(
        state,
        "H/operator",
        [_member("T1", "src/a.py"), _member("T2", "src/shared.py")],
        attempt_id=ATTEMPT,
        journal=store,
        now=10.0,
    )
    assert not decision.granted
    assert "already claimed" in decision.reason
    assert set(state.claims) == {"T2"}
    assert state.claims["T2"].owner == "other"
    assert _kinds(store) == [EventKind.CLAIM_SET_DENIED]


def test_intra_set_duplicate_and_overlap_write_nothing() -> None:
    state = SynapseState()
    duplicate = grant_claim_set(
        state,
        "H/operator",
        [_member("T1", "src/a.py"), _member("T1", "src/b.py")],
        attempt_id=ATTEMPT,
        now=10.0,
    )
    assert duplicate.reason == "duplicate task_id"
    assert state.claims == {}
    overlap = grant_claim_set(
        state,
        "H/operator",
        [_member("T1", "src/shared.py"), _member("T2", "src/shared.py")],
        attempt_id=ATTEMPT,
        now=10.0,
    )
    assert overlap.reason == "overlapping paths"
    assert state.claims == {}


def test_empty_oversize_and_bad_attempt_are_refused() -> None:
    state = SynapseState()
    assert grant_claim_set(state, "H/operator", [], attempt_id=ATTEMPT).reason == "empty claim set"
    wide = [_member(f"T{index}", f"src/{index}.py") for index in range(CLAIM_SET_LIMIT + 1)]
    assert "exceeds 64" in grant_claim_set(state, "H/operator", wide, attempt_id=ATTEMPT).reason
    assert grant_claim_set(state, "H/operator", [_member("T1", "a.py")], attempt_id="nope").reason
    assert state.claims == {}
    assert (
        grant_claim_set(state, "H/operator", "nope", attempt_id=ATTEMPT).reason
        == "claim set must be a list"
    )
    assert (
        grant_claim_set(state, "H/operator", ["nope"], attempt_id=ATTEMPT).reason
        == "claim set member must be an object"
    )
    missing = grant_claim_set(state, "H/operator", [{"paths": ["a.py"]}], attempt_id=ATTEMPT)
    assert missing.reason == "Task ID is required."


def test_mixed_owners_and_a_remote_owner_are_refused() -> None:
    state = SynapseState()
    mixed = NamespaceOwnership(owners={"ALPHA": "hub-a", "BETA": "hub-b"}, local_hub_id="hub-a")
    decision = grant_claim_set(
        state,
        "H/operator",
        [
            _member("ALPHA/one", "src/a.py", "ALPHA"),
            _member("BETA/two", "src/b.py", "BETA"),
        ],
        attempt_id=ATTEMPT,
        ownership=mixed,
        now=10.0,
    )
    assert decision.reason == "mixed_owner_claim_set"
    assert state.claims == {}
    remote = NamespaceOwnership(owners={"ALPHA": "hub-b"}, local_hub_id="hub-a")
    refused = grant_claim_set(
        state,
        "H/operator",
        [_member("ALPHA/one", "src/a.py", "ALPHA")],
        attempt_id=ATTEMPT,
        ownership=remote,
        now=10.0,
    )
    assert refused.reason == "this hub does not own the claim set"
    local = NamespaceOwnership(owners={"ALPHA": "hub-a"}, local_hub_id="hub-a")
    granted = grant_claim_set(
        state,
        "H/operator",
        [_member("ALPHA/one", "src/a.py", "ALPHA"), _member("ALPHA/two", "src/b.py", "ALPHA")],
        attempt_id=ATTEMPT,
        ownership=local,
        now=10.0,
    )
    assert granted.granted
    assert set(state.claims) == {"ALPHA/one", "ALPHA/two"}


def test_a_failed_write_drops_leases_this_set_added(monkeypatch: pytest.MonkeyPatch) -> None:
    state = SynapseState()
    original = SynapseState.claim
    calls = {"count": 0}

    def fail_second(self: SynapseState, *args: Any, **kwargs: Any) -> tuple[bool, str]:
        calls["count"] += 1
        if calls["count"] == 2:
            return False, "forced refusal"
        return original(self, *args, **kwargs)

    monkeypatch.setattr(SynapseState, "claim", fail_second)
    decision = grant_claim_set(
        state,
        "H/operator",
        [_member("T1", "src/a.py"), _member("T2", "src/b.py")],
        attempt_id=ATTEMPT,
        now=10.0,
    )
    assert decision.reason == "forced refusal"
    assert state.claims == {}


def test_overlapping_sets_never_split_across_a_thousand_trials() -> None:
    for _trial in range(1000):
        state = SynapseState()
        barrier = threading.Barrier(2)
        results: dict[str, bool] = {}

        def run(
            name: str,
            tasks: tuple[tuple[str, str], ...],
            *,
            barrier: threading.Barrier = barrier,
            state: SynapseState = state,
            results: dict[str, bool] = results,
        ) -> None:
            barrier.wait()
            decision = grant_claim_set(
                state,
                name,
                [_member(task_id, path) for task_id, path in tasks],
                attempt_id=ATTEMPT,
                now=50.0,
            )
            results[name] = decision.granted

        first = threading.Thread(
            target=run, args=("A", (("T1", "src/a.py"), ("T2", "src/shared.py")))
        )
        second = threading.Thread(
            target=run, args=("B", (("T2", "src/shared.py"), ("T3", "src/c.py")))
        )
        first.start()
        second.start()
        first.join()
        second.join()
        winners = [name for name, granted in results.items() if granted]
        assert len(winners) == 1
        expected = {"T1", "T2"} if winners[0] == "A" else {"T2", "T3"}
        assert set(state.claims) == expected


def test_quota_scope_and_numeric_ttl_follow_single_claim_rules() -> None:
    state = SynapseState()
    state.max_claims_per_agent = 1
    quota = grant_claim_set(
        state,
        "H/operator",
        [_member("T1", "src/a.py"), _member("T2", "src/b.py")],
        attempt_id=ATTEMPT,
        now=10.0,
    )
    assert "quota" in quota.reason
    assert state.claims == {}

    scoped = SynapseState()
    assert scoped.claim("other", "T9", paths=["src/shared.py"], now=10.0)[0]
    conflict = grant_claim_set(
        scoped,
        "H/operator",
        [_member("T1", "src/shared.py")],
        attempt_id=ATTEMPT,
        now=10.0,
    )
    assert "file scope conflicts" in conflict.reason
    assert set(scoped.claims) == {"T9"}

    timed = SynapseState()
    decision = grant_claim_set(
        timed,
        "H/operator",
        [
            {
                "task_id": "T1",
                "paths": ["src/a.py"],
                "ttl_seconds": 12,
                "worktree": "main",
                "note": "kept",
            }
        ],
        attempt_id=ATTEMPT,
        now=10.0,
    )
    assert decision.granted
    assert timed.claims["T1"].lease_expires_at > 10.0
    assert timed.claims["T1"].note == "kept"
    assert timed.claims["T1"].worktree == "main"


def test_a_boolean_ttl_uses_the_default_duration() -> None:
    state = SynapseState()
    decision = grant_claim_set(
        state,
        "H/operator",
        [{"task_id": "T1", "paths": ["src/a.py"], "ttl_seconds": True}],
        attempt_id=ATTEMPT,
        now=10.0,
    )
    assert decision.granted
    assert state.claims["T1"].lease_expires_at == pytest.approx(10.0 + state.default_ttl_seconds)


def test_claim_set_denial_receipt_exposes_only_order_independent_digests(tmp_path: Path) -> None:
    """Read refused claim sets through the dashboard feed on a real journal."""
    state = SynapseState()
    assert state.claim("other-owner", "held-task", paths=["private/file.py"], now=10.0)[0]
    member = _member("held-task", "private/file.py", "private-project")
    other = _member("free-task", "private/other.py", "private-project")
    path = tmp_path / "journal.db"
    with EventStore(path) as store:
        for members in ([member, other], [other, member]):
            result = grant_claim_set(
                state, "private-claimant", members, attempt_id=ATTEMPT, now=10.0, journal=store
            )
            assert not result.granted and "other-owner" in result.reason
        rows = tuple(store.iter_events())
    raw = build_receipts_feed(path)["receipts"]
    assert isinstance(raw, list) and len(raw) == 2
    payload = raw[0]["payload"]
    expected_members = sorted(
        hashlib.sha256(json.dumps(item, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        for item in rows[0].payload["members"]
    )
    assert payload == {
        "member_sha256s": expected_members,
        "scope_sha256": hashlib.sha256(
            json.dumps(expected_members, separators=(",", ":")).encode()
        ).hexdigest(),
        "reason_code": "task_held",
    }
    assert raw[0]["kind"] == "claim-set-denial"
    assert raw[0]["subject"] == payload["scope_sha256"]
    assert raw[0]["seq"] == rows[0].seq and raw[0]["ts"] == rows[0].ts
    assert raw[1]["payload"] == payload == {key: rows[0].payload[key] for key in payload}
    rendered = json.dumps(raw)
    assert all(
        value not in rendered
        for value in (
            "held-task",
            "free-task",
            "private/",
            "private-project",
            "other-owner",
            ATTEMPT,
        )
    )


def test_a_lease_beyond_a_float_falls_back_to_the_usual_one() -> None:
    """The set is granted with the time that a member without a number gets."""
    ends = []
    for extra in ({}, {"ttl_seconds": 10**400}):
        state = SynapseState()
        member = {**_member("T1", "src/a.py"), **extra}
        assert grant_claim_set(state, "H/operator", [member], attempt_id=ATTEMPT, now=10.0).granted
        ends.append(state.claims["T1"].lease_expires_at)
    assert ends[0] == ends[1]
