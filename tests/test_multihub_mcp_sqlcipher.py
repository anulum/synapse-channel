# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — multihub observe + MCP store joins open SQLCipher stores

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import connect_agent, running_hub
from mcp_server_helpers import seed_task, start_bridge
from synapse_channel import cli
from synapse_channel.core.at_rest_keys import generate_key_file
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.persistence_sqlcipher import sqlcipher_available
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.state import TaskClaim
from synapse_channel.mcp.bridge import SynapseHubBridge

pytestmark = pytest.mark.skipif(
    not sqlcipher_available(),
    reason="sqlcipher3 not installed",
)


def _encrypted_claim_store(tmp_path: Path) -> tuple[Path, Path]:
    """Write a claim, recall telemetry and a searchable finding to an encrypted store."""
    key = generate_key_file(tmp_path / "peer.key")
    db = tmp_path / "peer.db"
    store = EventStore(db, key_file=key)
    claim = TaskClaim(
        task_id="T-PEER",
        owner="agent/peer",
        note="multihub sqlcipher probe",
        claimed_at=10.0,
        lease_expires_at=9999.0,
        status="claimed",
        data_ref="",
        worktree="repo",
        paths=("src/x.py",),
        epoch=1,
        checkpoint="",
    )
    store.append(EventKind.CLAIM, claim.as_dict(), ts=10.0, durable=True)
    store.append(
        EventKind.RECALL,
        {
            "author": "agent/peer",
            "task_id": "T-PEER",
            "text": "remembered: packaging release notes for synapse channel",
        },
        ts=11.0,
        durable=True,
    )
    store.append(
        EventKind.FINDING,
        {
            "author": "agent/peer",
            "task_id": "T-PEER",
            "statement": "packaging release notes verified",
        },
        ts=12.0,
        durable=True,
    )
    store.close()
    return db, key


def test_multihub_observe_reads_encrypted_store(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db, key = _encrypted_claim_store(tmp_path)
    code = cli.main(
        [
            "multihub",
            "observe",
            "--peer-db",
            str(db),
            "--db-key-file",
            str(key),
            "--json",
        ]
    )
    assert code == 0
    out = capsys.readouterr().out
    assert "T-PEER" in out or "observed_claims" in out


def test_multihub_observe_without_key_fails_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db, _key = _encrypted_claim_store(tmp_path)
    code = cli.main(
        [
            "multihub",
            "observe",
            "--peer-db",
            str(db),
            "--json",
        ]
    )
    assert code != 0
    err = capsys.readouterr().err.lower()
    assert "t-peer" not in err
    assert any(
        token in err
        for token in ("key", "sqlcipher", "encrypt", "cipher", "db-key-file", "database")
    )


def test_multihub_observe_wrong_key_fails_closed(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Wrong SQLCipher key must fail closed (not return empty observed state)."""
    db, _key = _encrypted_claim_store(tmp_path)
    wrong = generate_key_file(tmp_path / "wrong.key")
    code = cli.main(
        [
            "multihub",
            "observe",
            "--peer-db",
            str(db),
            "--db-key-file",
            str(wrong),
            "--json",
        ]
    )
    assert code != 0
    err = capsys.readouterr().err.lower()
    assert "t-peer" not in err
    assert any(
        token in err
        for token in ("key", "sqlcipher", "encrypt", "cipher", "db-key-file", "database")
    )


@pytest.mark.asyncio
async def test_mcp_memory_recall_reads_encrypted_store(tmp_path: Path) -> None:
    """Recall the encrypted finding through an offline MCP bridge with the correct key."""
    db, key = _encrypted_claim_store(tmp_path)
    bridge = SynapseHubBridge()
    out = await bridge.memory_recall(
        str(db),
        "packaging",
        limit=5,
        since_seq=0,
        event_store_key_file=str(key),
    )
    assert "file is not a database" not in out.lower()
    hits = json.loads(out)["hits"]
    assert [(hit["task_id"], hit["text"]) for hit in hits] == [
        ("T-PEER", "packaging release notes verified")
    ]
    assert "missing event store" not in out.lower()
    assert not out.lower().startswith("sqlcipher")
    assert "db-key-file" not in out.lower() or "packaging" in out.lower() or "{" in out


@pytest.mark.asyncio
async def test_mcp_memory_recall_without_key_fails_closed(tmp_path: Path) -> None:
    """Refuse encrypted recall without a key and keep the path and content private."""
    db, _key = _encrypted_claim_store(tmp_path)
    bridge = SynapseHubBridge()
    out = await bridge.memory_recall(
        str(db),
        "packaging",
        limit=5,
        since_seq=0,
    )
    text = out.lower()
    assert "packaging release notes" not in text
    assert text == "cannot read memory recall event store"
    assert str(db) not in out


@pytest.mark.asyncio
async def test_mcp_memory_recall_wrong_key_fails_closed(tmp_path: Path) -> None:
    """Refuse encrypted recall with a different key without leaking the path or content."""
    db, _key = _encrypted_claim_store(tmp_path)
    wrong = generate_key_file(tmp_path / "wrong-mem.key")
    bridge = SynapseHubBridge()
    out = await bridge.memory_recall(
        str(db),
        "packaging",
        limit=5,
        since_seq=0,
        event_store_key_file=str(wrong),
    )
    text = out.lower()
    assert "packaging release notes" not in text
    assert text == "cannot read memory recall event store"
    assert str(db) not in out


def _encrypted_route_store(tmp_path: Path) -> tuple[Path, Path]:
    """Write a prior packaging task and its release receipt to an encrypted journal."""
    key = generate_key_file(tmp_path / "route.key")
    db = tmp_path / "route.db"
    with EventStore(db, key_file=key) as store:
        store.append(
            EventKind.LEDGER_TASK,
            {"task_id": "PACKAGING-DONE", "title": "Packaging", "status": "done"},
            ts=10.0,
            durable=True,
        )
        store.append(
            EventKind.LEDGER_PROGRESS,
            {
                "task_id": "PACKAGING-DONE",
                "author": "PACKAGER",
                "kind": "assessment",
                "text": "release receipt: evidence=package manifest checked",
            },
            ts=11.0,
            durable=True,
        )
    return db, key


@pytest.fixture
async def route_bridge() -> AsyncIterator[SynapseHubBridge]:
    """Connect an MCP bridge to a local hub with a real task and capability card."""
    async with running_hub() as (_, uri):
        await seed_task(uri, "T1", "Packaging release notes")
        packager = await connect_agent("PACKAGER", uri)
        try:
            await packager.agent.advertise(skills=["maintenance"])
            await packager.recorder.wait_for(
                lambda msg: (
                    msg.get("type") == MessageType.CAPABILITY_ADVERTISED
                    and msg.get("agent") == "PACKAGER"
                )
            )
            handle = await start_bridge(uri, request_timeout=HANG_GUARD_SECONDS)
            try:
                yield handle.bridge
            finally:
                await handle.close()
        finally:
            await packager.close()


@pytest.mark.asyncio
async def test_mcp_route_task_observation_store_without_key_fails_closed(
    tmp_path: Path, route_bridge: SynapseHubBridge
) -> None:
    """Refuse an encrypted observation journal when the caller omits the key."""
    db, _key = _encrypted_route_store(tmp_path)

    out = await route_bridge.route_task("T1", event_store=str(db))

    assert out == "cannot read observed capability event store"
    assert str(db) not in out


@pytest.mark.asyncio
async def test_mcp_route_task_observation_store_wrong_key_fails_closed(
    tmp_path: Path, route_bridge: SynapseHubBridge
) -> None:
    """Refuse an encrypted observation journal when the supplied key differs."""
    db, _key = _encrypted_route_store(tmp_path)
    wrong = generate_key_file(tmp_path / "wrong-route.key")

    out = await route_bridge.route_task("T1", event_store=str(db), event_store_key_file=str(wrong))

    assert out == "cannot read observed capability event store"
    assert str(db) not in out


@pytest.mark.asyncio
async def test_mcp_route_task_observation_store_with_key_succeeds(
    tmp_path: Path, route_bridge: SynapseHubBridge
) -> None:
    """Include provenance from the encrypted journal in a live advisory recommendation."""
    db, key = _encrypted_route_store(tmp_path)
    unobserved = json.loads(await route_bridge.route_task("T1"))
    assert unobserved["task_id"] == "T1"
    assert unobserved["candidates"] == []

    result = json.loads(
        await route_bridge.route_task("T1", event_store=str(db), event_store_key_file=str(key))
    )

    assert result["task_id"] == "T1"
    (candidate,) = result["candidates"]
    assert candidate["agent"] == "PACKAGER"
    assert candidate["trust"] == "advisory-only"
    assert candidate["observed_evidence"] == [
        {"task_id": "PACKAGING-DONE", "seq": 2, "tokens": ["packaging"]}
    ]
