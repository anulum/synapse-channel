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
from synapse_channel.connect_failures import describe_connect_failure
from synapse_channel.core.acl import AclPolicy
from synapse_channel.core.entitlement_store import append_event
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.protocol import MessageType
from test_entitlement_advert import ledger

NEW_TITLE = "\x1b]0;another title\x07"
SHOWN = r"\x1b]0;another title\x07"
RECORD = "native-record --channel claude_cross_session --direction sent --phase outcome"
RECORD += " --outcome queued --seat team/me --peer-seat team/you --text text"
RECORD += " --sent-at 2026-10-05T09:50:22.130036Z"
DECLARE = "operation declare --task T --name team/me --operation-id o --epoch 1 --effect file"
DECLARE += f" --path README.md --sha256 {'0' * 64}"


def _with_a_new_title(data: dict[str, Any]) -> None:
    """Let the hub's refusal end in the command that gives a terminal another title."""
    if data.get("type") in {
        MessageType.CLAIM_DENIED,
        MessageType.ENTITLEMENT_ADVERT_RESULT,
        MessageType.ERROR,
        MessageType.MAILBOX_HANDOVER_RESULT,
        MessageType.NATIVE_MESSAGE_REJECTED,
        MessageType.OPERATION_RECORD_RESULT,
        MessageType.RELEASE_DENIED,
    }:
        for key in ("payload", "error_code", "reason"):
            if isinstance(data.get(key), str):
                data[key] += NEW_TITLE


def _addressed(command: str, uri: str) -> list[str]:
    """Return the arguments of ``command`` with the hub's address in front of a child command."""
    head, child, tail = command.partition(" -- ")
    return [*head.split(), "--uri", uri, *([child.strip(), tail] if child else [])]


@pytest.mark.parametrize(
    ("command", "told"),
    [
        ("git-claim T --paths README.md --name team/me", "claim denied for 'T': "),
        ("release T --name team/me", "release refused for 'T': "),
        ("lock T --name team/me -- true", "Could not acquire lock 'T': "),
        (RECORD, f"record refused by the hub (native_record_unavailable{SHOWN}): "),
        ("mailbox close team/you --reason r --name team/me", "mailbox handover refused ("),
        (DECLARE, "operation record refused ("),
    ],
    ids=["git-claim", "release", "lock", "native-record", "mailbox", "operation"],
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
                code = await asyncio.to_thread(main, _addressed(command, uri))
        await close_agents(holder)
    out = capsys.readouterr().out
    assert code == 1
    (line,) = [line for line in out.splitlines() if line.startswith(told)]
    assert line.endswith(SHOWN)
    assert "\x1b" not in out


@pytest.mark.parametrize(
    ("command", "told"),
    [
        ("lock T --name team/me -- true", "Could not acquire lock 'T': access denied: "),
        ("task declare T --title t --name team/me", "access denied: "),
        ("task update T --status done --name team/me", "access denied: "),
        ("approval request --subject s --name team/me", "access denied: "),
        ("mailbox close team/you --reason r --name team/me", "mailbox handover refused ("),
    ],
    ids=["lock", "task-declare", "task-update", "approval", "mailbox"],
)
async def test_a_rule_that_refuses_a_command_is_shown_as_text(
    capsys: pytest.CaptureFixture[str], command: str, told: str
) -> None:
    """The access rules of this hub let nobody do anything."""
    guarded = SynapseHub(acl_policy=AclPolicy([]), require_acl=True)
    async with running_hub(guarded) as (_hub, upstream):
        async with claim_proxy(ClaimProxy(upstream, transform=_with_a_new_title)) as uri:
            code = await asyncio.to_thread(main, _addressed(command, uri))
    shown = capsys.readouterr()
    assert code == 1
    (line,) = [line for line in f"{shown.out}{shown.err}".splitlines() if line.startswith(told)]
    assert line.endswith(SHOWN)
    assert "\x1b" not in shown.out + shown.err


async def test_a_refused_advertisement_is_shown_as_text(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The hub does not take the sender's word for a pool; its answer is shown as text."""
    store = tmp_path / "ledger.sqlite3"
    for event in ledger():
        append_event(store, event)
    command = f"entitlements advertise --pool pool-1 --alias a --store {store} --name team/me"
    async with running_hub() as (_hub, upstream):
        async with claim_proxy(ClaimProxy(upstream, transform=_with_a_new_title)) as uri:
            code = await asyncio.to_thread(main, _addressed(command, uri))
    (line,) = capsys.readouterr().out.splitlines()
    assert code == 1
    assert line.startswith("advertisement refused: ")
    assert line.endswith(SHOWN)


@pytest.mark.parametrize("code", [None, 4013, 4999], ids=["no close", "known code", "other code"])
def test_the_reason_of_a_close_is_shown_as_text(code: int | None) -> None:
    """The hub words the reason of a close, and of a refusal that leaves the socket open."""
    line = describe_connect_failure(
        "team/me", "ws://hub", close_code=code, close_reason=f"no{NEW_TITLE}"
    )
    assert f"no{SHOWN}" in line
    assert "\x1b" not in line
