# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the hub's words of a refusal reach the terminal as text
"""A refusal shows the hub's words, and no terminal takes a part of them for a command."""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from typing import Any

import pytest

from claim_outcome_helpers import ClaimProxy, claim_proxy
from cli_e2e_helpers import git_repo
from hub_e2e_helpers import close_agents, connect_agent, running_hub, until
from synapse_channel.cli import main
from synapse_channel.core.protocol import MessageType

NEW_TITLE = "\x1b]0;another title\x07"
SHOWN = r"\x1b]0;another title\x07"
RECORD = "native-record --channel claude_cross_session --direction sent --phase outcome"
RECORD += " --outcome queued --seat team/me --peer-seat team/you --text text"
RECORD += " --sent-at 2026-10-05T09:50:22.130036Z"


def _with_a_new_title(data: dict[str, Any]) -> None:
    """Let the hub's refusal end in the command that gives a terminal another title."""
    if data.get("type") in {
        MessageType.CLAIM_DENIED,
        MessageType.RELEASE_DENIED,
        MessageType.NATIVE_MESSAGE_REJECTED,
    }:
        data["payload"] = f"{data['payload']}{NEW_TITLE}"


@pytest.mark.parametrize(
    ("command", "told"),
    [
        ("git-claim T --paths README.md --name team/me", "claim denied for 'T': "),
        ("release T --name team/me", "release refused for 'T': "),
        (RECORD, "record refused by the hub (native_record_unavailable): "),
    ],
    ids=["git-claim", "release", "native-record"],
)
async def test_a_refusal_shows_the_words_of_the_hub_as_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], command: str, told: str
) -> None:
    """Another seat holds the claim, and this hub keeps no journal for a record."""
    async with running_hub() as (hub, upstream):
        holder = await connect_agent("team/you", upstream)
        await holder.agent.claim("T", paths=["README.md"])
        await until(lambda: "T" in hub.state.claims)
        async with claim_proxy(ClaimProxy(upstream, transform=_with_a_new_title)) as uri:
            with contextlib.chdir(git_repo(tmp_path / "repo")):
                code = await asyncio.to_thread(main, [*command.split(), "--uri", uri])
        await close_agents(holder)
    out = capsys.readouterr().out
    assert code == 1
    (line,) = [line for line in out.splitlines() if line.startswith(told)]
    assert line.endswith(SHOWN)
    assert "\x1b" not in out
