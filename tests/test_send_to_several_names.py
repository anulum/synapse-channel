# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — tests for a message to several names of which some are away
"""``synapse send`` to several names, against a real hub with a real journal.

A receipt is positive as soon as one recipient was reached. These tests hold it to naming
the ones that were not: on the wire, in the journal, in the printed line and in the exit
status. The message itself is kept for them, so the sender must not send it again.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from cli_e2e_helpers import run_cli
from home_redirect import redirect_home
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel.cli import main
from synapse_channel.core.delivery_receipts import format_receipt_event, receipt_event_to_json
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.persistence import EventStore


@asynccontextmanager
async def _hub(folder: Path) -> AsyncIterator[tuple[EventStore, str]]:
    """Serve a hub with a journal on disk."""
    store = EventStore(folder / "hub.db")
    try:
        async with running_hub(SynapseHub(hub_id="syn-several", journal=store)) as (_, uri):
            yield store, uri
    finally:
        store.close()


async def _send(uri: str, target: str, *more: str, name: str = "team/lead") -> int:
    """Run the command in a thread of its own, because it starts its own event loop."""
    command = ["send", "--uri", uri, "--name", name, "--target", target, *more]
    return await asyncio.to_thread(main, [*command, "--wait-seconds", "0", "rebase on main"])


def _receipt(store: EventStore) -> dict[str, Any]:
    """Return the only immediate receipt of the journal, as ``event-query`` prints it."""
    (event,) = (e for e in store.read_all() if e.kind == "delivery_receipt_immediate")
    assert ("unreached=" in format_receipt_event(event)) == bool(event.payload["unreached_targets"])
    return receipt_event_to_json(event)


async def test_a_name_that_is_away_is_named_and_reads_the_message_later(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """One is reached, two are not; the status is neither success nor failure."""
    async with _hub(tmp_path) as (store, uri):
        here = await connect_agent("team/here", uri)
        status = await _send(uri, "team/here, team/away,team/gone")
        printed = capsys.readouterr().out
        chat = next(event for event in store.read_all() if event.kind == "chat")
        assert status == 4
        assert "delivered to team/here" in printed
        assert "; not reached: team/away, team/gone; " in printed
        assert (
            f"the hub kept the message as event {chat.seq} for the mailbox of each name "
            "not reached, do not send it again"
        ) in printed
        receipt = _receipt(store)
        assert receipt["delivered"] is True
        assert receipt["recipients"] == ["team/here"]
        assert receipt["unreached_targets"] == ["team/away", "team/gone"]

        woken = await asyncio.to_thread(
            run_cli,
            *("arm", "--name", "team/away-rx", "--for", "team/away"),
            *("--mailbox", "--since", "0", "--max-wakes", "1"),
            uri=uri,
            env=redirect_home({}, tmp_path / "home"),
        )
        assert woken.ok(), woken.output
        assert woken.stdout.count("rebase on main") == 1
        await close_agents(here)


async def test_a_message_that_reaches_every_name_stays_silent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A seat on its own socket and a seat behind its waiter both count as reached."""
    async with _hub(tmp_path) as (store, uri):
        seats = [await connect_agent(name, uri) for name in ("team/a", "team/b-rx")]
        assert await _send(uri, "team/a,team/b") == 0
        assert capsys.readouterr().out == ""
        assert _receipt(store)["unreached_targets"] == []
        await close_agents(*seats)


@pytest.mark.parametrize(("seat", "status"), [("crew/c", 0), ("team/other", 4)])
async def test_a_pattern_is_reached_by_any_seat_it_covers(
    tmp_path: Path, seat: str, status: int, capsys: pytest.CaptureFixture[str]
) -> None:
    """A project nobody works in is named as it was written, not hidden by other seats."""
    async with _hub(tmp_path) as (store, uri):
        seats = [await connect_agent(name, uri) for name in ("team/a", seat)]
        assert await _send(uri, "team/a,crew/*", "--require-recipient") == status
        assert ("; not reached: crew/*\n" in capsys.readouterr().out) == bool(status)
        assert _receipt(store)["unreached_targets"] == (["crew/*"] if status else [])
        await close_agents(*seats)


async def test_a_sender_that_names_itself_misses_nobody(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The sender's own name in the list is no seat that was not reached."""
    async with _hub(tmp_path) as (store, uri):
        here = await connect_agent("team/here", uri)
        assert await _send(uri, "team/here,once", name="once") == 0
        assert _receipt(store)["unreached_targets"] == []
        await close_agents(here)


async def test_a_message_that_reaches_nobody_keeps_its_words_and_status(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The negative receipt says what it said before, and lists every name."""
    async with _hub(tmp_path) as (store, uri):
        assert await _send(uri, "team/away,team/gone") == 1
        printed = capsys.readouterr().out
        assert "delivery failed: no online recipient matched team/away,team/gone" in printed
        assert "for the mailbox of the recipient, do not send it again" in printed
        assert "not reached" not in printed
        assert _receipt(store)["unreached_targets"] == ["team/away", "team/gone"]
