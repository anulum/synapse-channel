# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — lock acquisition whose grant was lost on the way back
"""A lock whose grant did not arrive is recovered, never refused by its own lease.

A real hub grants every claim here; a proxy withholds the grant frames, as a loaded
host does when the answer arrives after the client stopped waiting for it.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import shlex
import sys
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from cli_e2e_helpers import CliResult, run_cli
from hub_e2e_helpers import running_hub
from synapse_channel.client.agent_lifecycle import MAX_HUB_MESSAGE_BYTES
from synapse_channel.core.acl import CLAIM, RELEASE, AclPolicy, AclRule
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.protocol import MessageType

_TASK = "lost-grant"
_NAME = "lost/owner"


@contextlib.asynccontextmanager
async def _losing_proxy(
    uri: str, lost: int, on_loss: Callable[[], None] = lambda: None, *, then: str = "forward"
) -> AsyncIterator[tuple[str, list[str]]]:
    """Forward real traffic, withhold the first ``lost`` acquisition grants.

    Parameters
    ----------
    uri : str
        The real hub.
    lost : int
        How many grants of an acquisition do not reach the client.
    on_loss : Callable[[], None]
        Runs after each withheld grant.
    then : str
        What follows a loss: ``forward`` keeps relaying, ``close`` ends the connection,
        ``flood`` sends a frame above the client's size limit in place of the grant,
        ``refuse`` turns later connections away, and ``deny`` points the repeated
        request at a task that the hub's access policy does not grant.

    Yields
    ------
    tuple[str, list[str]]
        The proxy's address, and the idempotency key of each acquisition it forwarded.
    """
    keys: list[str] = []
    remaining = lost

    async def handle(client: ServerConnection) -> None:
        """Relay one connection in both directions until either side closes.

        Parameters
        ----------
        client : ServerConnection
            The command's connection.
        """
        nonlocal remaining
        if then == "refuse" and remaining < lost:
            await client.close(code=1013, reason="try again later")
            return
        async with connect(uri) as upstream:

            async def inbound() -> None:
                """Forward the command's frames and note each acquisition's key."""
                async for raw in client:
                    frame = json.loads(raw)
                    if frame.get("type") == MessageType.CLAIM and "renew_epoch" not in frame:
                        keys.append(frame["idem_key"])
                        if then == "deny" and len(keys) > 1:
                            await upstream.send(json.dumps({**frame, "task_id": "ungranted"}))
                            continue
                    await upstream.send(raw)

            async def outbound() -> None:
                """Forward the hub's frames except the grants to be lost."""
                nonlocal remaining
                async for raw in upstream:
                    frame = json.loads(raw)
                    if (
                        frame.get("type") == MessageType.CLAIM_GRANTED
                        and not frame.get("renewal_id")
                        and remaining > 0
                    ):
                        remaining -= 1
                        on_loss()
                        if then == "close":
                            return
                        if then == "flood":
                            await client.send("x" * (MAX_HUB_MESSAGE_BYTES + 1))
                        continue
                    await client.send(raw)

            tasks = [asyncio.create_task(inbound()), asyncio.create_task(outbound())]
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def serve_one(client: ServerConnection) -> None:
        """Relay one connection and accept its close.

        Parameters
        ----------
        client : ServerConnection
            The command's connection.
        """
        with contextlib.suppress(ConnectionClosed):
            await handle(client)

    async with serve(serve_one, "127.0.0.1", 0) as server:
        yield f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}", keys


async def _lock(uri: str, home: Path, marker: Path, wait_timeout: str) -> CliResult:
    """Run the real ``synapse lock`` command, whose child appends to ``marker``.

    Parameters
    ----------
    uri : str
        The proxy's address.
    home : Path
        The command's private state directory.
    marker : Path
        The file the locked command appends one letter to.
    wait_timeout : str
        The ``--wait-timeout`` value.

    Returns
    -------
    CliResult
        The finished command.
    """
    return await asyncio.to_thread(
        run_cli,
        "lock",
        _TASK,
        "--name",
        _NAME,
        "--wait-timeout",
        wait_timeout,
        "--",
        sys.executable,
        "-c",
        "import sys;open(sys.argv[1],'a').write('x')",
        str(marker),
        uri=uri,
        env={"SYNAPSE_TOKEN": "", "SYNAPSE_TOKEN_FILE": "", "SYN_HOME": str(home)},
        timeout=60,
    )


@pytest.mark.parametrize("wait_timeout", ["0", "20"])
async def test_a_lost_grant_is_recovered_and_the_command_runs_once(
    tmp_path: Path, wait_timeout: str
) -> None:
    """The retry repeats the same request, runs the command once and frees the lease.

    Parameters
    ----------
    tmp_path : Path
        Holds the marker and the command's state.
    wait_timeout : str
        Without and with time to wait for another owner.
    """
    marker = tmp_path / "ran"
    async with (
        running_hub(SynapseHub(default_ttl_seconds=60)) as (hub, direct),
        _losing_proxy(direct, 1) as (uri, keys),
    ):
        result = await _lock(uri, tmp_path / "home", marker, wait_timeout)
        assert result.returncode == 0, result.output
        assert marker.read_text(encoding="utf-8") == "x"
        assert len(keys) == 2 and len(set(keys)) == 1
        assert _TASK not in hub.state.claims


@pytest.mark.parametrize(
    ("lost", "then", "claims", "reason"),
    [
        (99, "forward", 2, "timed out"),
        (1, "close", 1, ""),
        (1, "flood", 1, "received hub message exceeds the client size limit"),
        (1, "refuse", 1, ""),
        (1, "deny", 2, "access denied: claim on claim:ungranted"),
    ],
)
async def test_a_claim_without_a_verdict_names_the_lease_the_hub_may_hold(
    tmp_path: Path, lost: int, then: str, claims: int, reason: str
) -> None:
    """No command starts, the exit is uncertain, and the printed command frees the lease.

    Parameters
    ----------
    tmp_path : Path
        Holds the marker and the command's state.
    lost : int
        How many grants do not arrive.
    then : str
        What the connection does after the loss.
    claims : int
        How often the command sends its request.
    reason : str
        What the command must say about the failed acquisition.
    """
    marker = tmp_path / "ran"
    policy = AclPolicy([AclRule(CLAIM, "claim", _TASK), AclRule(RELEASE, "claim", _TASK)])
    guarded = SynapseHub(default_ttl_seconds=60, acl_policy=policy, require_acl=True)
    async with (
        running_hub(guarded) as (hub, direct),
        _losing_proxy(direct, lost, then=then) as (uri, keys),
    ):
        result = await _lock(uri, tmp_path / "home", marker, "0")
        assert result.returncode == 3, result.output
        assert reason in result.stdout
        assert not marker.exists()
        assert len(keys) == claims and len(set(keys)) == 1
        assert hub.state.claims[_TASK].owner == _NAME
        printed = shlex.split(result.stderr.partition("free it with: ")[2])
        assert printed == ["synapse", "release", f"--name={_NAME}", f"--uri={uri}", "--", _TASK]
        freed = await asyncio.to_thread(
            run_cli,
            *["release", f"--name={_NAME}", f"--uri={direct}", "--", _TASK],
            env={"SYNAPSE_TOKEN": "", "SYNAPSE_TOKEN_FILE": "", "SYN_HOME": str(tmp_path / "home")},
        )
        assert freed.returncode == 0, freed.output
        assert _TASK not in hub.state.claims


async def test_a_replayed_grant_whose_lease_is_gone_starts_no_command(tmp_path: Path) -> None:
    """The hub replays the first grant after another owner took the lock; it is refused.

    Parameters
    ----------
    tmp_path : Path
        Holds the marker and the command's state.
    """
    marker = tmp_path / "ran"
    hub = SynapseHub(default_ttl_seconds=60)

    def hand_over() -> None:
        """Free the granted lease and give the lock to another owner."""
        epoch = hub.state.claims[_TASK].epoch
        assert hub.state.release(_NAME, _TASK, epoch=epoch)[0]
        assert hub.state.claim("other/owner", _TASK, worktree=_TASK, paths=[])[0]

    async with (
        running_hub(hub) as (_, direct),
        _losing_proxy(direct, 1, hand_over) as (uri, _keys),
    ):
        result = await _lock(uri, tmp_path / "home", marker, "0")
        assert result.returncode == 1, result.output
        assert not marker.exists()
        assert hub.state.claims[_TASK].owner == "other/owner"
