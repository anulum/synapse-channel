# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — supervised commands between lease extensions
"""Exercise checks, fenced renewals and child shutdown on real CLI and hub sockets."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from cli_e2e_helpers import CliResult
from hang_guard import HANG_GUARD_SECONDS, HUB_ANSWER_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, running_hub, until
from synapse_channel.cli_lock_process import run_locked_subprocess
from synapse_channel.cli_lock_release import LockRelease
from synapse_channel.cli_lock_supervision import renew_lock, supervise_locked_command
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from test_cli_lock_supervision import locked_command, renewal_proxy, wait_started


@asynccontextmanager
async def _running(
    uri: str, root: Path, *, reply_timeout: float = HANG_GUARD_SECONDS
) -> AsyncIterator[asyncio.Task[CliResult]]:
    task = asyncio.create_task(
        asyncio.to_thread(
            locked_command,
            uri,
            root,
            connection_timeout=HANG_GUARD_SECONDS,
            reply_timeout=reply_timeout,
        )
    )
    try:
        await wait_started(root / "started", task)
        yield task
    finally:
        (root / "finish").touch()
        await asyncio.wait_for(task, HANG_GUARD_SECONDS)


@pytest.mark.parametrize(("ttl", "enabled"), [(60, True), (3600, False), (66, True)])
async def test_only_long_negotiated_leases_wait_a_third_before_renewal(
    tmp_path: Path, ttl: int, enabled: bool
) -> None:
    journal = EventStore(tmp_path / "hub.db")
    try:
        hub = SynapseHub(default_ttl_seconds=ttl, enable_lock_checks=enabled, journal=journal)
        async with running_hub(hub) as (_, uri):
            marker = tmp_path / "checked"
            async with renewal_proxy(uri, "observe-check", gate=marker) as proxy:
                async with _running(proxy, tmp_path) as task:
                    original = hub.state.claims["supervised"]
                    if enabled and ttl > 60:
                        await wait_started(marker, task)
                        assert hub.state.claims["supervised"] == original
                        # The real command writes the initial claim and its replayable answer.
                        issued = list(journal.iter_events())
                        assert [e.kind for e in issued] == ["claim", "idempotency"]
                        assert issued[1].payload["response"]["type"] == MessageType.CLAIM_GRANTED
                        assert issued[1].payload["response"]["claim_request_id"]
                    deadline = asyncio.get_running_loop().time() + HANG_GUARD_SECONDS
                    while (
                        hub.state.claims["supervised"].lease_expires_at == original.lease_expires_at
                    ):
                        assert not task.done(), task.result().output
                        assert asyncio.get_running_loop().time() < deadline
                        await asyncio.sleep(0.04)
                    renewed = hub.state.claims["supervised"]
                    assert renewed.epoch == original.epoch
                    assert renewed.lease_expires_at > original.lease_expires_at
                    assert marker.exists() is (enabled and ttl > 60)
                    if enabled and ttl > 60:
                        # The supervisor measures from the send, before hub receipt.
                        # A renewal at the first or second five-second tick is too early.
                        assert renewed.claimed_at - original.claimed_at > ttl / 4
                        events = list(journal.iter_events())
                        assert events[:2] == issued
                        assert [e.kind for e in events[2:]] == ["claim", "idempotency"]
                        assert events[3].payload["response"]["type"] == MessageType.CLAIM_GRANTED
                        assert events[3].payload["response"]["renewal_id"]
                result = task.result()
                assert result.returncode == 0, result.output
                assert "CHILD_FINISHED" in result.stdout
                assert "supervised" not in hub.state.claims
    finally:
        journal.close()


async def test_first_check_after_handoff_stops_the_child_and_preserves_the_successor(
    tmp_path: Path,
) -> None:
    journal = EventStore(tmp_path / "hub.db")
    try:
        async with running_hub(
            SynapseHub(default_ttl_seconds=3600, enable_lock_checks=True, journal=journal)
        ) as (hub, uri):
            async with _running(uri, tmp_path) as task:
                owner = await connect_agent("lock-owner", uri)
                successor = await connect_agent("successor", uri)
                try:
                    await owner.agent.handoff(
                        "supervised", "successor", epoch=hub.state.claims["supervised"].epoch
                    )
                    await owner.recorder.wait_for(
                        lambda row: row.get("type") == MessageType.HANDOFF_GRANTED
                    )
                finally:
                    await close_agents(owner, successor)
                moved = hub.state.claims["supervised"].as_dict()
                assert moved["owner"] == "successor"
                result = await asyncio.wait_for(task, HANG_GUARD_SECONDS)
                assert result.returncode == 1, result.output
                assert "the hub refused the lock check" in result.stderr
                assert "CHILD_FINISHED" not in result.stdout
                assert hub.state.claims["supervised"].as_dict() == moved
                assert sum(e.kind == "claim" for e in journal.iter_events()) == 1
                assert all(e.kind != "release" for e in journal.iter_events())
    finally:
        journal.close()


@pytest.mark.parametrize(
    "fault",
    [
        "restarted-session",
        "withdraw-check",
        "drop-check",
        "wrong-check-type",
        "stale-check",
        "misdirect-check",
        "malformed-state",
    ],
)
async def test_uncertain_checks_stop_the_command_without_falling_back_to_renewal(
    tmp_path: Path, fault: str
) -> None:
    journal = EventStore(tmp_path / "hub.db")
    try:
        async with running_hub(
            SynapseHub(default_ttl_seconds=3600, enable_lock_checks=True, journal=journal)
        ) as (_, uri):
            marker = tmp_path / "question"
            async with renewal_proxy(uri, fault, gate=marker) as proxy:
                # Allow a full guard for initial registration. Only these two cases
                # wait out a missing reply with the right request and destination.
                missing = fault in {"drop-check", "misdirect-check"}
                reply = HANG_GUARD_SECONDS / 12 if missing else HANG_GUARD_SECONDS
                async with _running(proxy, tmp_path, reply_timeout=reply) as task:
                    result = await asyncio.wait_for(task, HANG_GUARD_SECONDS)
                    assert result.returncode == 3, result.output
                    assert "lease unknown" in result.stderr
                    assert "CHILD_FINISHED" not in result.stdout
                    assert marker.exists() is (fault not in {"restarted-session", "withdraw-check"})
                    assert sum(e.kind == "claim" for e in journal.iter_events()) == 1
    finally:
        journal.close()


@pytest.mark.parametrize("epoch", [None, 0, -1, True])
async def test_supervision_and_extension_require_the_original_positive_epoch(
    tmp_path: Path, epoch: int | None
) -> None:
    """No malformed fence can start work or turn a renewal into an acquisition."""
    async with running_hub(SynapseHub(enable_lock_checks=True)) as (hub, uri):
        session = hub.lock_check_session
        assert session is not None
        profile = LockRelease(
            uri=uri,
            name="owner",
            task_id="unit",
            initial_epoch=epoch,
            token=None,
            agent_factory=SynapseAgent,
            ready_timeout=HANG_GUARD_SECONDS,
            reply_timeout=HANG_GUARD_SECONDS,
        )
        profile.lock_check_v1 = True
        marker = tmp_path / "started"
        command = [
            sys.executable,
            "-c",
            "import sys;from pathlib import Path;Path(sys.argv[1]).touch()",
            str(marker),
        ]
        code = await supervise_locked_command(
            command,
            run_locked_subprocess,
            profile,
            hub_id=hub.hub_id,
            session=session,
            duration=3600,
            acquired_at=asyncio.get_running_loop().time(),
        )
        assert code == 3 and not marker.exists()
        outcome = await renew_lock(profile, hub_id=hub.hub_id, session=session)
        assert outcome.code == 3 and "epoch" in outcome.reason
        assert "unit" not in hub.state.claims


async def test_losing_the_initial_epoch_between_ticks_stops_the_owned_process(
    tmp_path: Path,
) -> None:
    """The supervisor must still have its original fence at each check."""
    async with running_hub(SynapseHub(enable_lock_checks=True, default_ttl_seconds=3600)) as (
        hub,
        uri,
    ):
        owner = await connect_agent("owner", uri)
        try:
            started = asyncio.get_running_loop().time()
            await owner.agent.claim("unit", local_renewal=True)
            grant = await owner.recorder.wait_for(
                lambda row: row.get("type") == MessageType.CLAIM_GRANTED
            )
        finally:
            await owner.close()
        before = hub.state.claims["unit"].as_dict()
        session = hub.lock_check_session
        assert session is not None
        profile = LockRelease(
            uri=uri,
            name="owner",
            task_id="unit",
            initial_epoch=grant["epoch"],
            token=None,
            agent_factory=SynapseAgent,
            ready_timeout=HANG_GUARD_SECONDS,
            reply_timeout=HANG_GUARD_SECONDS,
        )
        profile.lock_check_v1 = True
        marker = tmp_path / "started"
        child = (
            "import sys, time\nfrom pathlib import Path\n"
            "Path(sys.argv[1]).touch()\ntime.sleep(float(sys.argv[2]))"
        )
        command = [sys.executable, "-c", child, str(marker), str(HANG_GUARD_SECONDS)]
        task = asyncio.create_task(
            supervise_locked_command(
                command,
                run_locked_subprocess,
                profile,
                hub_id=hub.hub_id,
                session=session,
                duration=grant["lease_duration_seconds"],
                acquired_at=started,
            )
        )
        try:
            await until(lambda: marker.exists() or task.done())
            assert marker.exists() and not task.done()
            profile.initial_epoch = None
            assert await asyncio.wait_for(task, HANG_GUARD_SECONDS) == 3
            assert hub.state.claims["unit"].as_dict() == before
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_capability_must_still_be_present_on_the_extension_connection() -> None:
    async with running_hub(SynapseHub(enable_lock_checks=True)) as (hub, uri):
        owner = await connect_agent("owner", uri)
        try:
            await owner.agent.claim("unit", local_renewal=True)
            grant = await owner.recorder.wait_for(
                lambda row: row.get("type") == MessageType.CLAIM_GRANTED
            )
        finally:
            await owner.close()
        before = hub.state.claims["unit"].as_dict()
        session = hub.lock_check_session
        assert session is not None
        async with renewal_proxy(uri, "no-check-support") as proxy:
            profile = LockRelease(
                uri=proxy,
                name="owner",
                task_id="unit",
                initial_epoch=grant["epoch"],
                token=None,
                agent_factory=SynapseAgent,
                ready_timeout=HANG_GUARD_SECONDS,
                reply_timeout=HANG_GUARD_SECONDS,
            )
            profile.lock_check_v1 = True
            outcome = await renew_lock(profile, hub_id=hub.hub_id, session=session)
            assert outcome.code == 3 and "withdrew" in outcome.reason
            assert hub.state.claims["unit"].as_dict() == before


@pytest.mark.parametrize(
    ("checks", "fault"),
    [(True, "observe-check"), (False, "observe-check"), (True, "drop-check"), (False, "drop")],
)
async def test_delayed_start_needs_an_answer_before_launch(
    tmp_path: Path, checks: bool, fault: str
) -> None:
    """Spend the first tick after a real grant, then observe the handoff to a real process."""
    async with running_hub(SynapseHub(default_ttl_seconds=30, enable_lock_checks=checks)) as (
        hub,
        uri,
    ):
        owner = await connect_agent("owner", uri)
        try:
            welcome = await owner.recorder.wait_for(
                lambda row: row.get("type") == MessageType.WELCOME
            )
            started = asyncio.get_running_loop().time()
            await owner.agent.claim("unit", local_renewal=True)
            grant = await owner.recorder.wait_for(
                lambda row: row.get("type") == MessageType.CLAIM_GRANTED
            )
        finally:
            await owner.close()
        await until(lambda: "owner" not in hub.clients.agent_sockets)
        original = hub.state.claims["unit"].as_dict()
        marker = tmp_path / "started"
        checked = tmp_path / "checked"
        command = [
            sys.executable,
            "-c",
            "import sys;from pathlib import Path;Path(sys.argv[1]).touch()",
            str(marker),
        ]
        async with renewal_proxy(uri, fault, gate=checked) as proxy:
            profile = LockRelease(
                uri=proxy,
                name="owner",
                task_id="unit",
                initial_epoch=grant["epoch"],
                token=None,
                agent_factory=SynapseAgent,
                ready_timeout=HANG_GUARD_SECONDS,
                reply_timeout=HUB_ANSWER_SECONDS,
            )
            profile.lock_check_v1 = checks
            await asyncio.sleep(5)
            code = await supervise_locked_command(
                command,
                run_locked_subprocess,
                profile,
                hub_id=hub.hub_id,
                session=welcome["lock_renewal_session"],
                duration=grant["lease_duration_seconds"],
                acquired_at=started,
            )
        assert checked.exists() is checks
        assert marker.exists() is (fault == "observe-check")
        assert code == (0 if marker.exists() else 3)
        await until(lambda: "owner" not in hub.clients.agent_sockets)
        held = hub.state.claims["unit"]
        if checks:
            assert held.as_dict() == original
        else:
            assert held.epoch == grant["epoch"]
            assert held.lease_expires_at > original["lease_expires_at"]
