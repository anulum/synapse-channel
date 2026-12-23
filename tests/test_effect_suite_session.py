# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a suite identity's connection and its bounded waits
"""A suite session refuses an absent hub and ends every wait by its deadline, with words."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.connect_failures import closed_after_ready
from synapse_channel.core.protocol import MessageType
from synapse_channel.effect_suite import session as session_module
from synapse_channel.effect_suite.session import HubSession, SuiteSessionError
from synapse_channel.effect_suite.workspace import suite_hub


async def test_a_hub_that_never_welcomes_is_refused_and_the_connection_is_stopped() -> None:
    session = HubSession("SUITE/lonely", "ws://127.0.0.1:1", answer_seconds=0.2)
    with pytest.raises(SuiteSessionError) as refused:
        await session.__aenter__()
    assert str(refused.value) == "the hub did not welcome SUITE/lonely within 0.2 seconds"
    assert refused.value.code == "effect_suite_session"
    assert session.agent.running is False
    never_entered = HubSession("SUITE/idle", "ws://127.0.0.1:1")
    await never_entered.__aexit__(None, None, None)
    assert never_entered.agent.running is False


async def test_waits_take_only_later_frames_and_end_by_their_deadline(tmp_path: Path) -> None:
    async with suite_hub(tmp_path) as hub:
        # Answers the hub must send get the default deadline, so a slow runner
        # cannot fail them; only the waits that must expire get a short one.
        async with HubSession("SUITE/waiter", hub.uri) as session:
            welcomed = session.mark()
            assert welcomed >= 1
            granted = await session.after(
                lambda: session.agent.claim("suite-wait", note="test"),
                lambda frame: frame.get("type") == MessageType.CLAIM_GRANTED,
                what="a claim grant",
            )
            assert granted["task_id"] == "suite-wait"
            session.answer_seconds = 0.3
            with pytest.raises(SuiteSessionError) as earlier:
                await session.wait_after(
                    welcomed, lambda frame: frame.get("type") == "welcome", what="a welcome"
                )
            assert str(earlier.value) == "SUITE/waiter did not receive a welcome within 0.3 seconds"
            with pytest.raises(SuiteSessionError) as fewer:
                await session.wait_count(
                    0,
                    lambda frame: frame.get("type") == MessageType.CLAIM_GRANTED,
                    2,
                    what="the claim grants",
                )
            assert str(fewer.value) == (
                "SUITE/waiter did not receive 2 of the claim grants within 0.3 seconds"
            )


async def test_entering_waits_out_a_retiring_socket_and_refuses_held_or_reserved_names(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Retry a retiring same-name socket; refuse a persistent holder or reserved identity."""
    async with suite_hub(tmp_path) as hub:
        holder = SynapseAgent("SUITE/retiring", uri=hub.uri, verbose=False)
        connection = asyncio.create_task(holder.connect())
        assert await holder.wait_until_ready(timeout=HANG_GUARD_SECONDS)
        assert not await closed_after_ready(holder, timeout=5.0)

        async def retire() -> None:
            try:
                await asyncio.sleep(0.12)
            finally:
                holder.running = False
                connection.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await connection

        retirer = asyncio.create_task(retire())
        try:
            async with HubSession("SUITE/retiring", hub.uri, answer_seconds=5.0) as session:
                granted = await session.after(
                    lambda: session.agent.claim("suite-retire", note="test"),
                    lambda frame: frame.get("type") == MessageType.CLAIM_GRANTED,
                    what="a claim grant",
                )
            assert granted["task_id"] == "suite-retire"
        finally:
            await retirer

        async with HubSession("SUITE/held", hub.uri):
            occupied = HubSession("SUITE/held", hub.uri, answer_seconds=0.15)
            with pytest.raises(SuiteSessionError) as held_refused:
                await occupied.__aenter__()
            assert "code 4009" in str(held_refused.value)
            assert occupied.agent.running is False

        caplog.set_level(logging.WARNING, logger="synapse.hub")
        caplog.clear()
        reserved = HubSession("System", hub.uri, answer_seconds=5.0)
        with pytest.raises(SuiteSessionError) as reserved_refused:
            await reserved.__aenter__()
        assert "reserved" in str(reserved_refused.value)
        assert "code 4009" in str(reserved_refused.value)
        assert reserved.agent.running is False
        assert sum("sender=System" in r.getMessage() for r in caplog.records) == 1


async def test_a_retry_that_runs_out_of_time_still_reports_the_name_conflict(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first attempt meets the holder; the second one gets no verdict in time."""
    verdicts = 0

    async def one_verdict(agent: SynapseAgent, *, timeout: float) -> bool:
        nonlocal verdicts
        verdicts += 1
        if verdicts == 1:
            return await closed_after_ready(agent, timeout=timeout)
        return True

    async with suite_hub(tmp_path) as hub, HubSession("SUITE/kept", hub.uri):
        monkeypatch.setattr(session_module, "closed_after_ready", one_verdict)
        late = HubSession("SUITE/kept", hub.uri, answer_seconds=5.0)
        with pytest.raises(SuiteSessionError) as refused:
            await late.__aenter__()
        assert verdicts == 2
        assert "code 4009" in str(refused.value)
        assert "Could not reach hub" not in str(refused.value)
        assert late.agent.running is False
