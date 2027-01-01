# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — non-mutating lock checks on real hub sockets
"""Read only the current owner's fenced lease through the ordinary snapshot verb."""

from __future__ import annotations

import asyncio
import logging
import secrets
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import AgentHandle, close_agents, connect_agent, running_hub, until
from synapse_channel.cli import build_parser
from synapse_channel.cli_hub_config import build_cli_hub_config
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.owner_registration import LockCheck, close_owner, register_owner
from synapse_channel.core.acl import CLAIM, AclPolicy, AclRule
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.federation import FederationBundle
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.hub_config import HubConfig, config_fingerprint
from synapse_channel.core.journal import record_claim
from synapse_channel.core.message_auth import MessageAuthKey
from synapse_channel.core.namespace_ownership import NamespaceOwnership
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protected_write_custody import ProtectedClaimCustody
from synapse_channel.core.protocol import SENDER_HUB, MessageType
from synapse_channel.core.state_models import TaskClaim


def test_explicit_hub_option_changes_the_configuration_fingerprint() -> None:
    parser = build_parser()
    default = build_cli_hub_config(parser.parse_args(["hub"]), HubConfig())
    enabled = build_cli_hub_config(parser.parse_args(["hub", "--enable-lock-checks"]), HubConfig())
    assert not default.takeover.enable_lock_checks
    assert enabled.takeover.enable_lock_checks
    assert config_fingerprint(enabled) != config_fingerprint(default)
    assert build_cli_hub_config(parser.parse_args(["hub"]), enabled).takeover.enable_lock_checks


async def _ask(
    client: AgentHandle,
    question: object,
    *,
    target: str = "System",
    request_id: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    nonce = uuid.uuid4().hex if request_id is None else request_id
    await client.agent.send_message(
        MessageType.STATE_REQUEST,
        target=target,
        payload="snapshot",
        request_id=nonce,
        lock_check=question,
        **extra,
    )
    reply = await client.recorder.wait_for(
        lambda row: (
            row.get("type") == MessageType.STATE_SNAPSHOT
            and row.get("request_id") == (nonce if 0 < len(nonce) <= 128 else None)
        )
    )
    assert reply["sender"] == SENDER_HUB
    assert reply["target"] == client.agent.name
    assert reply["hub_id"] == client.agent.hub_id
    assert reply["request_id"] == (nonce if 0 < len(nonce) <= 128 else None)
    assert {"snapshot", "release_confirmation", "owner", "paths"}.isdisjoint(reply)
    return reply


async def _grant(client: AgentHandle, path: str = "src") -> dict[str, Any]:
    client.recorder.messages.clear()
    await client.agent.claim("unit", worktree="repo", paths=[path])
    grant = await client.recorder.wait_for(lambda row: row.get("type") == MessageType.CLAIM_GRANTED)
    return {"session": None, "task_id": "unit", "epoch": grant["epoch"], "paths": [path]}


async def _welcome(client: AgentHandle) -> dict[str, Any]:
    return await client.recorder.wait_for(lambda row: row.get("type") == MessageType.WELCOME)


@pytest.mark.parametrize("mode", ["default", "per-message", "federation"])
async def test_hubs_that_cannot_offer_checks_do_not_answer_them(mode: str) -> None:
    if mode == "per-message":
        hub = SynapseHub(
            enable_lock_checks=True,
            require_per_message_auth=True,
            per_message_auth_keys=[
                MessageAuthKey(
                    key_id="unit", secret=secrets.token_bytes(32), senders=frozenset({"owner"})
                )
            ],
        )
    elif mode == "federation":
        hub = SynapseHub(enable_lock_checks=True, federation_bundle=FederationBundle())
    else:
        hub = SynapseHub()
    async with running_hub(hub) as (_, uri):
        owner = await connect_agent("owner", uri)
        try:
            welcome = await _welcome(owner)
            assert "lock_check_v1" not in welcome
            question = {
                "session": welcome["lock_renewal_session"],
                "task_id": "unit",
                "epoch": 1,
                "paths": [],
            }
            assert (await _ask(owner, question))["lock_check"] is None
        finally:
            await owner.close()


async def test_checks_are_private_leave_no_rows_and_follow_only_the_same_scope(
    tmp_path: Path,
) -> None:
    journal = EventStore(tmp_path / "hub.db")
    try:
        async with running_hub(SynapseHub(enable_lock_checks=True, journal=journal)) as (hub, uri):
            owner = await connect_agent("project/owner", uri)
            other = await connect_agent("project/other", uri)
            try:
                offer = await _welcome(owner)
                assert offer["lock_check_v1"] is True
                question = await _grant(owner)
                question["session"] = offer["lock_renewal_session"]
                reply = {
                    "session": question["session"],
                    "task_id": "unit",
                    "epoch": question["epoch"],
                    "held": True,
                }
                original = hub.state.claims["unit"].as_dict()
                events = list(journal.iter_events())
                assert [event.kind for event in events] == ["claim"]
                other.recorder.messages.clear()
                probe = LockCheck(
                    hub.hub_id, offer["lock_renewal_session"], "unit", question["epoch"], ("src",)
                )
                assert probe.begin(offer)
                assert probe.request() == question
                positive = await _ask(owner, probe.request())
                assert positive["lock_check"] == reply
                probe.receive(positive)
                assert probe.held is True
                # A second delivery cannot establish ownership a second time.
                probe.receive(positive)
                assert probe.held is None
                # The other socket's own reply also acts as a delivery barrier.
                denied = await _ask(other, question)
                assert denied["lock_check"] == {**reply, "held": False}
                assert [r for r in other.recorder.messages if "lock_check" in r] == [denied]
                for different in (
                    {"paths": []},
                    {"paths": ["tests"]},
                    {"epoch": question["epoch"] + 1},
                    {"task_id": "missing"},
                ):
                    answer = await _ask(owner, {**question, **different})
                    assert answer["lock_check"]["held"] is False
                assert hub.state.claims["unit"].as_dict() == original
                assert list(journal.iter_events()) == events
                renewed = await _grant(owner)
                assert renewed["epoch"] != question["epoch"]
                assert (await _ask(owner, question))["lock_check"] == reply
                await _grant(owner, "tests")
                assert (await _ask(owner, question))["lock_check"]["held"] is False
                assert [event.kind for event in journal.iter_events()] == ["claim"] * 3
            finally:
                await close_agents(owner, other)
    finally:
        journal.close()


async def test_incomplete_recovery_withholds_lock_checks(tmp_path: Path) -> None:
    """Recover a real journal with an unreadable tail before offering any checks."""
    path = tmp_path / "events.db"
    # This journal has not yet been opened by a hub. Damage to an already
    # checkpointed prefix prevents startup altogether.
    now = time.time()
    question: dict[str, Any] = {"task_id": "unit", "epoch": 1, "paths": ["src"]}
    with EventStore(path) as journal:
        for epoch in (1, 2):
            record_claim(
                journal,
                TaskClaim(
                    task_id="unit",
                    owner="owner",
                    note="",
                    epoch=epoch,
                    claimed_at=now,
                    lease_expires_at=now + 3600,
                    paths=("src",),
                ),
            )
        last = journal.max_seq()
    with closing(sqlite3.connect(path)) as database, database:
        # The first row will still replay as a live grant. The second is incomplete.
        changed = database.execute(
            "UPDATE events SET payload = 'incomplete' WHERE kind = 'claim' AND seq = ?",
            (last,),
        )
        assert changed.rowcount == 1
    with EventStore(path) as recovered:
        async with running_hub(SynapseHub(journal=recovered, enable_lock_checks=True)) as (
            hub,
            uri,
        ):
            assert len(hub.journal_corrupt_rows) == 1
            assert hub.state.claims["unit"].epoch == question["epoch"]
            reader = await connect_agent("owner", uri)
            try:
                welcome = await _welcome(reader)
                assert "lock_check_v1" not in welcome
                question["session"] = welcome["lock_renewal_session"]
                assert (await _ask(reader, question))["lock_check"] is None
            finally:
                await reader.close()


async def test_a_checked_lease_still_lapses_when_the_owner_goes_offline(tmp_path: Path) -> None:
    """A positive answer cannot override the ordinary departure timer."""
    with EventStore(tmp_path / "offline.db") as journal:
        hub = SynapseHub(enable_lock_checks=True, journal=journal, lease_offline_ttl=1.0)
        async with running_hub(hub) as (_, uri):
            observer = await connect_agent("next", uri)
            try:
                owner = await connect_agent("owner", uri)
                try:
                    original = await _grant(owner)
                    original["session"] = hub.lock_check_session
                    rows = journal.count()
                    assert (await _ask(owner, original))["lock_check"]["held"] is True
                    assert journal.count() == rows
                finally:
                    await owner.close()
                await until(lambda: "owner" not in hub.clients.agent_sockets)
                holders = hub.claim_holders
                assert holders.window == 1.0
                departed = hub.clock()
                await until(lambda: hub.clock() - departed >= holders.window)
                successor = await _grant(observer)
                assert successor["epoch"] > original["epoch"]
                saved = hub.state.claims["unit"].as_dict()
                assert saved["owner"] == "next"
                back = await connect_agent("owner", uri)
                try:
                    assert (await _ask(back, original))["lock_check"]["held"] is False
                    assert hub.state.claims["unit"].as_dict() == saved
                finally:
                    await back.close()
                assert [e.kind for e in journal.iter_events()].count("release") == 1
            finally:
                await observer.close()


async def test_malformed_queries_do_not_fall_through_to_a_full_snapshot() -> None:
    async with running_hub(SynapseHub(enable_lock_checks=True)) as (hub, uri):
        owner = await connect_agent("owner", uri)
        try:
            question = await _grant(owner)
            question["session"] = hub.lock_check_session
            invalid: list[object] = [None, [], {}, {**question, "unexpected": True}]
            for key, bad in (
                ("task_id", ["", " unit", 1]),
                ("epoch", [0, -1, True, "1", 1.0]),
                ("paths", [None, "src", [1]]),
                ("session", ["wrong"]),
            ):
                invalid.extend({**question, key: value} for value in bad)
            for broken in invalid:
                assert (await _ask(owner, broken))["lock_check"] is None
            assert (await _ask(owner, question, release_confirmation={}))["lock_check"] is None
            assert (await _ask(owner, question, target="any"))["lock_check"] is None
            for nonce in ("", "x" * 129):
                owner.recorder.messages.clear()
                assert (await _ask(owner, question, request_id=nonce))["lock_check"] is None
        finally:
            await owner.close()


@pytest.mark.parametrize("path", ["src", ""])
async def test_live_acl_and_local_authority_are_rechecked_for_each_question(path: str) -> None:
    policy = AclPolicy([AclRule(CLAIM, "claim", "*"), AclRule(CLAIM, "path", path)])
    owners = {"project": "local"}
    hub = SynapseHub(
        hub_id="local",
        namespace_ownership=NamespaceOwnership(owners=owners, local_hub_id="local"),
        enable_lock_checks=True,
        require_acl=True,
        acl_policy=policy,
    )
    async with running_hub(hub) as (_, uri):
        owner = await connect_agent("project/owner", uri)
        try:
            question = await _grant(owner, path)
            question["session"] = hub.lock_check_session
            assert (await _ask(owner, question))["lock_check"]["held"] is True
            path_rule = policy.rules.pop()
            assert (await _ask(owner, question))["lock_check"]["held"] is False
            assert (await _ask(owner, {**question, "paths": []}))["lock_check"]["held"] is False
            policy.rules.append(path_rule)
            assert (await _ask(owner, question))["lock_check"]["held"] is True
            owners["project"] = "remote"
            assert (await _ask(owner, question))["lock_check"]["held"] is False
        finally:
            await owner.close()


@pytest.mark.parametrize("refusal", ["forwarded", "expired", "custody"])
async def test_local_questions_refuse_forwarded_expired_or_protected_claims(refusal: str) -> None:
    async with running_hub(SynapseHub(enable_lock_checks=True)) as (hub, uri):
        owner = await connect_agent("owner", uri)
        try:
            state = hub.state
            started = time.time() - (120 if refusal == "expired" else 0)
            assert state.claim(
                "owner",
                "unit",
                paths=["src"],
                worktree="repo",
                ttl_seconds=60,
                via_peer="peer" if refusal == "forwarded" else "",
                now=started,
            )[0]
            claim = state.claims["unit"]
            original = claim.as_dict()
            if refusal == "custody":
                state.protected_claim_custody["reservation"] = (
                    ProtectedClaimCustody.capture(claim),
                )
                assert state.protected_task_held("unit")
            question = {
                "session": hub.lock_check_session,
                "task_id": "unit",
                "paths": ["src"],
                "epoch": claim.epoch,
            }
            assert (await _ask(owner, question))["lock_check"]["held"] is False
            if refusal == "expired":
                assert "unit" not in state.claims
            else:
                assert state.claims["unit"].as_dict() == original
        finally:
            await owner.close()


@pytest.mark.parametrize("secured", [False, True])
async def test_a_busy_hook_can_retire_before_a_check_without_losing_the_lease(
    secured: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """Neither an early welcome nor an authenticated connection takes over a busy name."""
    token = secrets.token_urlsafe(32) if secured else None
    name = "project/owner"
    auth = TokenAuthenticator({token: [name]}) if token is not None else None
    caplog.set_level(logging.INFO, logger="synapse.hub")
    async with running_hub(SynapseHub(authenticator=auth, enable_lock_checks=True)) as (hub, uri):
        owner = await connect_agent(name, uri, token=token)
        try:
            grant = await _grant(owner)
            session = hub.lock_check_session
            assert session is not None
            before = hub.state.claims["unit"].as_dict()
            client = SynapseAgent(name, uri=uri, token=token, verbose=False)
            question = LockCheck(hub.hub_id, session, "unit", grant["epoch"], ("src",))
            pending = asyncio.create_task(
                register_owner(client, HANG_GUARD_SECONDS, check=question)
            )
            await until(
                lambda: "name conflict sender=project/owner" in caplog.text or pending.done()
            )
            assert not pending.done()
            assert owner.agent.running and not owner.task.done()
        finally:
            await owner.close()
        listener = await pending
        try:
            assert listener is not None
            assert question.held is True
            assert hub.state.claims["unit"].as_dict() == before
            if secured:
                # This hub refuses a busy name before it supplies any welcome.
                duplicate = SynapseAgent(name, uri=uri, token=token, verbose=False)
                denied = await register_owner(duplicate, HANG_GUARD_SECONDS, check=question)
                await close_owner(duplicate, denied)
                assert denied is None and duplicate.last_close_code == 4009
                assert question.held is None
        finally:
            await close_owner(client, listener)
        # A previous positive result cannot bind another connection.
        reused = SynapseAgent(name, uri=uri, token=token, verbose=False)
        again = await register_owner(reused, HANG_GUARD_SECONDS, check=question)
        await close_owner(reused, again)
        assert again is None and question.held is None
