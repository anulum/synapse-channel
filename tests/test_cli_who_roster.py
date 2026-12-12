# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — public roster queries on a disposable hub
"""Exercise roster visibility and local storage failures through the CLI process."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
from pathlib import Path

from cli_e2e_helpers import run_cli
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel.core.hub import SynapseHub


async def test_project_roster_with_unavailable_local_storage(tmp_path: Path) -> None:
    """A project query on an open hub keeps the real seats and their receiver names."""
    occupied = tmp_path / "synapse"
    occupied.write_bytes(b"owner data")
    async with running_hub(SynapseHub()) as (_, uri), AsyncExitStack() as agents:
        for name in ("demo/worker", "demo/worker-rx", "demo-extra/other", "demo-extra/other-rx"):
            agents.push_async_callback(close_agents, await connect_agent(name, uri))
        result = await asyncio.to_thread(
            run_cli,
            "who",
            "--name",
            "observer/query",
            "--project",
            "demo",
            uri=uri,
            env={"XDG_DATA_HOME": str(tmp_path)},
        )

    assert result.returncode == 0, result.output
    assert "Online in demo (1 agents · 1 waiters)" in result.stdout
    assert "  demo/worker  (direct agent)" in result.stdout
    assert "  demo/worker-rx" in result.stdout
    assert "demo-extra" not in result.stdout and "observer/query" not in result.stdout
    assert occupied.read_bytes() == b"owner data"


async def test_me_reports_waiter_without_creating_presence(tmp_path: Path) -> None:
    """The inspection connection must never create the presence it reports."""
    async with running_hub(SynapseHub()) as (_, uri):
        waiter = await connect_agent("demo/worker-rx", uri)
        try:
            result = await asyncio.to_thread(
                run_cli,
                "who",
                "--name",
                "demo/worker",
                "--me",
                uri=uri,
                env={"XDG_DATA_HOME": str(tmp_path)},
            )
        finally:
            await close_agents(waiter)

    assert result.returncode == 0, result.output
    assert "Me: demo/worker" in result.stdout
    assert "presence: missing" in result.stdout
    assert "waiter: online (demo/worker-rx)" in result.stdout
    assert "demo/worker-who" not in result.stdout


def test_roster_rejects_an_unmatched_observed_peer(tmp_path: Path) -> None:
    """A misspelled peer reference must not produce a partial roster."""
    result = run_cli(
        "who",
        "--observed-pin",
        "east=sha256:" + "a" * 64,
        uri="ws://127.0.0.1:1",
        env={"XDG_DATA_HOME": str(tmp_path)},
    )
    assert result.returncode == 2, result.output
    assert (
        "synapse who: --observed-pin names 'east', which --observed-peer does not fetch"
        in result.stderr
    )
    assert "Online" not in result.stdout
