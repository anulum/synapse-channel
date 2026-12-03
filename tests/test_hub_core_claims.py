# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL - end-to-end tests for hub claims, releases, and task updates

from __future__ import annotations

import math
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

import pytest

from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.hub import SynapseHub


async def test_claim_granted_is_broadcast_end_to_end() -> None:
    async with running_hub() as (_, uri):
        alpha = await connect_agent("ALPHA", uri)
        beta = await connect_agent("BETA", uri)
        try:
            await alpha.agent.claim("T1", note="x")
            granted = await beta.recorder.wait_for(
                lambda m: m.get("type") == "claim_granted" and m.get("task_id") == "T1"
            )
            assert granted["owner"] == "ALPHA"
        finally:
            await close_agents(alpha, beta)


async def test_claim_denied_goes_to_second_agent_end_to_end() -> None:
    async with running_hub() as (_, uri):
        alpha = await connect_agent("ALPHA", uri)
        beta = await connect_agent("BETA", uri)
        try:
            await alpha.agent.claim("T1")
            await alpha.recorder.wait_for(lambda m: m.get("type") == "claim_granted")
            await beta.agent.claim("T1")
            denied = await beta.recorder.wait_for(lambda m: m.get("type") == "claim_denied")
            assert denied["task_id"] == "T1"
        finally:
            await close_agents(alpha, beta)


async def test_claim_quota_is_principal_bound_across_name_rotation_end_to_end() -> None:
    hub = SynapseHub(
        hub_id="syn-test",
        authenticator=TokenAuthenticator(
            {"shared-secret": ["ALPHA", "ALPHA-ROTATED"], "independent-secret": ["BETA"]}
        ),
        max_claims_per_agent=1,
    )
    async with running_hub(hub) as (_, uri):
        alpha = await connect_agent("ALPHA", uri, token="shared-secret")
        rotated = await connect_agent("ALPHA-ROTATED", uri, token="shared-secret")
        beta = await connect_agent("BETA", uri, token="independent-secret")
        try:
            await alpha.agent.claim("T1", worktree="wt-alpha")
            await alpha.recorder.wait_for(
                lambda m: m.get("type") == "claim_granted" and m.get("task_id") == "T1"
            )

            await rotated.agent.claim("T2", worktree="wt-rotated")
            denied = await rotated.recorder.wait_for(
                lambda m: m.get("type") == "claim_denied" and m.get("task_id") == "T2"
            )
            assert "principal claim quota" in denied["payload"]

            await beta.agent.claim("T3", worktree="wt-beta")
            granted = await beta.recorder.wait_for(
                lambda m: m.get("type") == "claim_granted" and m.get("task_id") == "T3"
            )
            assert granted["owner"] == "BETA"
        finally:
            await close_agents(alpha, rotated, beta)


async def test_open_hub_fallback_is_host_bound_across_names_end_to_end() -> None:
    hub = SynapseHub(hub_id="syn-test", max_claims_per_agent=1)
    async with running_hub(hub) as (_, uri):
        first = await connect_agent("OPEN-A", uri)
        rotated = await connect_agent("OPEN-B", uri)
        try:
            await first.agent.claim("T1", worktree="wt-a")
            await first.recorder.wait_for(
                lambda m: m.get("type") == "claim_granted" and m.get("task_id") == "T1"
            )
            await rotated.agent.claim("T2", worktree="wt-b")
            denied = await rotated.recorder.wait_for(
                lambda m: m.get("type") == "claim_denied" and m.get("task_id") == "T2"
            )
            assert "principal claim quota" in denied["payload"]
        finally:
            await close_agents(first, rotated)


async def test_claim_with_invalid_ttl_falls_back_to_default_end_to_end() -> None:
    async with running_hub() as (hub, uri):
        alpha = await connect_agent("ALPHA", uri)
        try:
            await alpha.agent.send_message("claim", task_id="T1", ttl_seconds="abc")
            await alpha.recorder.wait_for(lambda m: m.get("type") == "claim_granted")
            assert hub.state.claims["T1"].owner == "ALPHA"
        finally:
            await close_agents(alpha)


async def test_claim_with_an_overflowing_integer_ttl_falls_back_to_default_end_to_end() -> None:
    # A 400-digit ttl is finite JSON, but float() of it raises OverflowError; the old
    # bare conversion escaped the frame handler and dropped the sender's socket. The
    # claim must now be granted with the hub's finite default lease instead.
    async with running_hub() as (hub, uri):
        alpha = await connect_agent("ALPHA", uri)
        try:
            await alpha.agent.send_message("claim", task_id="T1", ttl_seconds=10**400)
            await alpha.recorder.wait_for(lambda m: m.get("type") == "claim_granted")
            claim = hub.state.claims["T1"]
            assert claim.owner == "ALPHA"
            assert math.isfinite(claim.lease_expires_at)
        finally:
            await close_agents(alpha)


async def test_claim_with_numeric_ttl_is_used_end_to_end() -> None:
    async with running_hub() as (hub, uri):
        alpha = await connect_agent("ALPHA", uri)
        try:
            await alpha.agent.claim("T1", ttl_seconds=120)
            await alpha.recorder.wait_for(lambda m: m.get("type") == "claim_granted")
            assert "T1" in hub.state.claims
        finally:
            await close_agents(alpha)


async def test_release_granted_and_denied_end_to_end() -> None:
    async with running_hub() as (_, uri):
        alpha = await connect_agent("ALPHA", uri)
        try:
            await alpha.agent.claim("T1")
            await alpha.recorder.wait_for(lambda m: m.get("type") == "claim_granted")
            await alpha.agent.release("T1")
            await alpha.recorder.wait_for(lambda m: m.get("type") == "release_granted")
            await alpha.agent.release("GHOST")
            await alpha.recorder.wait_for(lambda m: m.get("type") == "release_denied")
        finally:
            await close_agents(alpha)


async def test_release_granted_carries_receipt_and_records_progress_end_to_end() -> None:
    async with running_hub() as (hub, uri):
        alpha = await connect_agent("ALPHA", uri)
        beta = await connect_agent("BETA", uri)
        try:
            await alpha.agent.claim("T1")
            await alpha.recorder.wait_for(lambda m: m.get("type") == "claim_granted")
            await alpha.agent.release(
                "T1",
                evidence=["pytest tests/test_hub_core_claims.py -q"],
                artifacts=["coverage.xml"],
                known_failures=["mkdocs pending on unrelated branch"],
                changed_files=["src/synapse_channel/core/handlers/leasing.py"],
                generated_artifacts=["docs/_generated/capability_manifest.json"],
                approvals=["reviewed-by=owner"],
                confidence="medium",
                freshness_seconds=30.0,
            )
            granted = await beta.recorder.wait_for(
                lambda m: m.get("type") == "release_granted" and m.get("task_id") == "T1"
            )
            progress = await beta.recorder.wait_for(
                lambda m: (
                    m.get("type") == "ledger_progress_posted"
                    and m.get("note", {}).get("task_id") == "T1"
                )
            )
        finally:
            await close_agents(alpha, beta)

    assert granted["receipt"] == {
        "artifacts": ["coverage.xml"],
        "approvals": ["reviewed-by=owner"],
        "changed_files": ["src/synapse_channel/core/handlers/leasing.py"],
        "confidence": "medium",
        "evidence": ["pytest tests/test_hub_core_claims.py -q"],
        "epistemic_reasons": ["known failures declared", "positive evidence present"],
        "epistemic_status": "degraded",
        "freshness_seconds": 30.0,
        "generated_artifacts": ["docs/_generated/capability_manifest.json"],
        "known_failures": ["mkdocs pending on unrelated branch"],
        "owner": "ALPHA",
        "released": True,
        "task_id": "T1",
    }
    assert progress["note"]["kind"] == "assessment"
    assert progress["note"]["text"] == (
        "release receipt: evidence=pytest tests/test_hub_core_claims.py -q; "
        "artifacts=coverage.xml; known_failures=mkdocs pending on unrelated branch; "
        "changed_files=src/synapse_channel/core/handlers/leasing.py; "
        "generated_artifacts=docs/_generated/capability_manifest.json; "
        "approvals=reviewed-by=owner; confidence=medium; freshness_seconds=30.0; "
        "epistemic_status=degraded; "
        "epistemic_reasons=known failures declared, positive evidence present"
    )
    assert hub.blackboard.progress[-1].text == progress["note"]["text"]


async def test_task_update_success_is_broadcast_end_to_end() -> None:
    async with running_hub() as (_, uri):
        alpha = await connect_agent("ALPHA", uri)
        beta = await connect_agent("BETA", uri)
        try:
            await alpha.agent.claim("T1")
            await alpha.recorder.wait_for(lambda m: m.get("type") == "claim_granted")
            await alpha.agent.update_task("T1", status="working", data_ref="r")
            updated = await beta.recorder.wait_for(lambda m: m.get("type") == "task_updated")
            assert updated["status"] == "working"
            assert updated["data_ref"] == "r"
            assert updated["version"] == 1
        finally:
            await close_agents(alpha, beta)


async def test_task_update_failure_errors_sender_end_to_end() -> None:
    async with running_hub() as (_, uri):
        alpha = await connect_agent("ALPHA", uri)
        try:
            await alpha.agent.update_task("MISSING")
            await alpha.recorder.wait_for(lambda m: m.get("type") == "error")
        finally:
            await close_agents(alpha)


async def _observe_release_progress(hub: SynapseHub) -> list[dict[str, Any]]:
    """Collect the peer's progress frames through the next message from the lease owner."""
    async with running_hub(hub) as (_, uri), AsyncExitStack() as agents:
        owner = await connect_agent("ALPHA", uri)
        agents.push_async_callback(owner.close)
        peer = await connect_agent("BETA", uri)
        agents.push_async_callback(peer.close)

        await owner.agent.claim("T1")
        await owner.recorder.wait_for(lambda m: m["type"] == "claim_granted")
        await owner.agent.release("T1", evidence=["finished check"])
        granted = await peer.recorder.wait_for(lambda m: m["type"] == "release_granted")
        assert granted["receipt"]["evidence"] == ["finished check"]

        # The same owner connection sends both messages. Once the peer sees the chat,
        # it has received every progress frame the hub broadcast while handling release.
        await owner.agent.chat("release complete", target="BETA")
        await peer.recorder.wait_for(
            lambda m: (
                m["type"] == "chat"
                and m["sender"] == "ALPHA"
                and m["payload"] == "release complete"
            )
        )
        return [m["note"] for m in peer.recorder.messages if m["type"] == "ledger_progress_posted"]


async def test_release_receipt_progress_is_not_broadcast_when_the_board_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Releasing succeeds when an unsupported note kind makes the board refuse the append."""
    from synapse_channel.core.handlers import leasing

    monkeypatch.setattr(leasing, "RELEASE_RECEIPT_NOTE_KIND", "unsupported-receipt-kind")
    hub = SynapseHub(hub_id="syn-test")
    assert await _observe_release_progress(hub) == []
    assert not hub.blackboard.progress


async def test_release_receipt_progress_broadcasts_without_a_journal() -> None:
    """The peer sees precisely the assessment stored on the in-memory board."""
    hub = SynapseHub(hub_id="syn-test")
    notes = await _observe_release_progress(hub)
    (note,) = hub.blackboard.progress
    assert (note.task_id, note.author, note.kind) == ("T1", "ALPHA", "assessment")
    assert "evidence=finished check" in note.text
    assert notes == [note.as_dict()]


async def test_release_receipt_progress_records_into_a_journal(tmp_path: Path) -> None:
    """The peer, the board and the reopened journal agree on the complete release note."""
    from synapse_channel.core.persistence import EventStore

    path = tmp_path / "hub.db"
    with EventStore(path) as journal:
        hub = SynapseHub(hub_id="syn-test", journal=journal, anti_rollback_checkpoint=False)
        notes = await _observe_release_progress(hub)
        (note,) = hub.blackboard.progress
        assert notes == [note.as_dict()]

    with EventStore(path) as reopened:
        assert [e.payload for e in reopened.read_since(0) if e.kind == "ledger_progress"] == notes


async def test_a_handoff_to_an_agent_that_is_not_online_is_denied_end_to_end() -> None:
    async with running_hub() as (hub, uri):
        alpha = await connect_agent("ALPHA", uri)
        try:
            await alpha.agent.claim("T1", worktree="wt-alpha")
            await alpha.recorder.wait_for(lambda m: m.get("type") == "claim_granted")
            await alpha.agent.handoff("T1", "GHOST")
            denied = await alpha.recorder.wait_for(lambda m: m.get("type") == "handoff_denied")
        finally:
            await close_agents(alpha)
    assert denied["payload"] == "Handoff target 'GHOST' is not online."
    assert (denied["task_id"], denied["target"]) == ("T1", "ALPHA")
    assert hub.state.claims["T1"].owner == "ALPHA"
