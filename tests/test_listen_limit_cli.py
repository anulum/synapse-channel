# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — finite CLI listeners on a live hub
"""Run the public listen command against a real loopback hub."""

from __future__ import annotations

import asyncio

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import connect_agent, running_hub
from synapse_channel.cli import main


async def _listen(uri: str, limit: int, *options: str) -> int:
    """Let the command own its event loop while the test serves the hub."""
    return await asyncio.to_thread(
        main, ["listen", "--name", "WATCH", "--uri", uri, "--max-messages", str(limit), *options]
    )


@pytest.mark.parametrize("value", ["-1", "1.5"])
def test_invalid_limit_is_an_argument_error(value: str, capsys: pytest.CaptureFixture[str]) -> None:
    """Explain invalid limits before opening a connection."""
    with pytest.raises(SystemExit) as error:
        main(["listen", "--max-messages", value])
    assert error.value.code == 2
    assert "non-negative integer" in capsys.readouterr().err


async def test_probe_suppresses_presence(capsys: pytest.CaptureFixture[str]) -> None:
    """A healthy zero-limit probe must not present its own join as a message."""
    async with running_hub() as (_, uri):
        assert await _listen(uri, 0) == 0
    assert "[presence]" not in capsys.readouterr().out


async def test_probe_reports_immediate_shutdown() -> None:
    """A hub that goes away during the welcome interval cannot pass a probe."""
    async with running_hub() as (_, uri):
        observer = await connect_agent("OBSERVER", uri)
        try:
            probe = asyncio.create_task(_listen(uri, 0))
            await observer.recorder.wait_for(
                lambda m: m.get("agent") == "WATCH" and m.get("event") == "joined",
                timeout=HANG_GUARD_SECONDS,
            )
        finally:
            await observer.close()
    assert await probe == 1


async def test_filtered_limit_stops_after_matching_messages(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Unrelated chat and presence do not spend a filtered listener's limit."""
    async with running_hub() as (_, uri):
        sender = await connect_agent("ALICE", uri)
        try:
            task = asyncio.create_task(_listen(uri, 2, "--for", "BOB"))
            await sender.recorder.wait_for(
                lambda m: m.get("agent") == "WATCH" and m.get("event") == "joined",
                timeout=HANG_GUARD_SECONDS,
            )
            await sender.agent.chat("other", target="CAROL")
            await sender.agent.chat("first", target="BOB")
            await sender.agent.chat("second", target="all")
            await sender.agent.chat("excess", target="all")
            assert await asyncio.wait_for(task, HANG_GUARD_SECONDS) == 0
        finally:
            await sender.close()
    lines = capsys.readouterr().out.splitlines()
    assert [line for line in lines if line.startswith("ALICE:")] == [
        "ALICE: first",
        "ALICE: second",
    ]
    assert not any(line.startswith("[presence]") for line in lines)


async def test_default_listener_reports_loss_after_presence(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Without a limit, a presence update keeps the listener open until hub shutdown."""
    async with running_hub() as (_, uri):
        observer = await connect_agent("OBSERVER", uri)
        try:
            listener = asyncio.create_task(
                asyncio.to_thread(main, ["listen", "--name", "WATCH", "--uri", uri])
            )
            await observer.recorder.wait_for(
                lambda m: m.get("agent") == "WATCH" and m.get("event") == "joined",
                timeout=HANG_GUARD_SECONDS,
            )
            newcomer = await connect_agent("NEW", uri)
            await newcomer.close()
        finally:
            await observer.close()
    assert await listener == 1
    assert "[presence] joined" in capsys.readouterr().out
