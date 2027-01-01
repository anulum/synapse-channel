# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — public owner profile lifecycle acceptance
"""A ready public client owns its name; a contender cannot take it over."""

from __future__ import annotations

import asyncio
import secrets
import sys
from pathlib import Path
from typing import Any

import pytest

from claim_outcome_helpers import ClaimProxy, claim_proxy
from hang_guard import HANG_GUARD_SECONDS, HUB_ANSWER_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, running_hub, until
from synapse_channel.cli_lock_process import run_locked_subprocess
from synapse_channel.cli_lock_release import LockRelease
from synapse_channel.cli_lock_supervision import renew_lock, supervise_locked_command
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.owner_registration import close_owner, register_owner
from synapse_channel.core.auth import TokenAuthenticator
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.protocol import MessageType
from test_cli_lock_supervision import renewal_proxy


async def test_close_with_a_listener_that_has_yet_to_open_its_socket() -> None:
    """A cancelled start must not wait for a connection that has yet to open."""
    async with running_hub() as (_, uri):
        client = SynapseAgent("owner", uri=uri, verbose=False)
        listener = asyncio.create_task(client.connect())
        assert client.connection is None and not client.ready_event.is_set()
        observed: asyncio.Future[bool] = asyncio.get_running_loop().create_future()

        def after_first_turn() -> None:
            """Check the first turn and end any stray attempt before it can hang."""
            observed.set_result(listener.done())
            listener.cancel()

        asyncio.get_running_loop().call_soon(after_first_turn)
        await close_owner(client, listener)
        assert await observed
        assert listener.cancelled()
        replacement = await register_owner(client, HANG_GUARD_SECONDS)
        try:
            assert replacement is not None
        finally:
            await close_owner(client, replacement)


@pytest.mark.parametrize(
    ("receive_close", "cancel"), [(True, False), (False, False), (False, True)]
)
async def test_bound_profile_closes_normally_or_aborts_only_the_stalled_socket(
    receive_close: bool,
    cancel: bool,
) -> None:
    """A completed exchange must not announce an internal error on retirement."""
    async with running_hub(SynapseHub()) as (_, uri):
        client = SynapseAgent("owner", uri=uri, verbose=False)
        listener = await register_owner(client, HANG_GUARD_SECONDS)
        assert listener is not None
        connection = client.connection
        assert connection is not None
        if not receive_close:
            # Hold back the real close reply, without replacing any transport code.
            connection.transport.pause_reading()
        try:
            task = asyncio.create_task(close_owner(client, listener))
            if cancel:
                # Order cancellation after the first turn of the close handshake.
                asyncio.get_running_loop().call_soon(task.cancel)
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(task, HANG_GUARD_SECONDS)
            else:
                await asyncio.wait_for(task, HANG_GUARD_SECONDS)
            assert listener.done() and not client.running and client.connection is None
            assert connection.close_code == (1000 if receive_close else 1006)
        finally:
            connection.transport.resume_reading()
            if not listener.done():
                await close_owner(client, listener)
        # A lost claim answer and a busy task both reuse this very client.
        replacement = await register_owner(client, HANG_GUARD_SECONDS)
        try:
            assert replacement is not None
            assert client.connection is not None and client.connection is not connection
        finally:
            await close_owner(client, replacement)


async def test_repeated_cancellation_leaves_the_same_client_ready_to_register() -> None:
    """A second cancellation must not interrupt the reader's own shutdown."""
    entered = asyncio.Event()
    unwinding = asyncio.Event()
    release = asyncio.Event()
    joined = asyncio.Event()

    async def consume(data: dict[str, Any]) -> None:
        """Delay completion of one actual inbound message until its cleanup finishes."""
        if data.get("type") == MessageType.CHAT:
            entered.set()
            try:
                await release.wait()
            finally:
                unwinding.set()
                await release.wait()
                joined.set()

    async with running_hub() as (_, uri):
        client = SynapseAgent("P/owner", consume, uri=uri, verbose=False)
        listener = await register_owner(client, HANG_GUARD_SECONDS)
        assert listener is not None
        sender = await connect_agent("P/peer", uri)
        closing: asyncio.Task[None] | None = None
        try:
            async with asyncio.timeout(HANG_GUARD_SECONDS):
                await sender.agent.send_message(MessageType.CHAT, target=client.name, payload="one")
                await entered.wait()
                closing = asyncio.create_task(close_owner(client, listener))
                await unwinding.wait()
                for _ in range(2):
                    closing.cancel()
                    await asyncio.sleep(0)
                release.set()
                with pytest.raises(asyncio.CancelledError):
                    await closing
                assert joined.is_set() and listener.done()
                replacement = await register_owner(client, HANG_GUARD_SECONDS)
                try:
                    assert replacement is not None
                finally:
                    await close_owner(client, replacement)
        finally:
            release.set()
            if closing is None:
                await close_owner(client, listener)
            else:
                await asyncio.gather(closing, return_exceptions=True)
            await sender.close()


async def test_owner_close_retries_after_a_callback_absorbs_cancellation() -> None:
    """A missed cancellation must not hold the owner or its name indefinitely."""
    entered = asyncio.Event()
    absorbed = asyncio.Event()
    release = asyncio.Event()

    async def receive(data: dict[str, Any]) -> None:
        """Hold the first cancellation inside an actual message callback."""
        if data.get("type") == MessageType.CHAT:
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                absorbed.set()
                await release.wait()

    async with running_hub() as (_, uri):
        client = SynapseAgent("P/owner", receive, uri=uri, verbose=False)
        listener = await register_owner(client, HANG_GUARD_SECONDS)
        assert listener is not None
        sender = await connect_agent("P/peer", uri)
        closing: asyncio.Task[None] | None = None
        try:
            await sender.agent.send_message(MessageType.CHAT, target=client.name, payload="one")
            await asyncio.wait_for(entered.wait(), HANG_GUARD_SECONDS)
            closing = asyncio.create_task(close_owner(client, listener))
            done, _ = await asyncio.wait((closing,), timeout=HANG_GUARD_SECONDS)
            assert closing in done and absorbed.is_set()
            await closing
            assert listener.done() and client.connection is None
            replacement = await register_owner(client, HANG_GUARD_SECONDS)
            try:
                assert replacement is not None
            finally:
                await close_owner(client, replacement)
        finally:
            release.set()
            if closing is None:
                await close_owner(client, listener)
            else:
                await asyncio.gather(closing, return_exceptions=True)
            await sender.close()


async def test_direct_renewal_retires_the_owner_after_session_refusal_and_success() -> None:
    """The public renewal call releases the name before the next caller uses it."""
    async with running_hub(SynapseHub()) as (hub, uri):
        owner = await connect_agent("owner", uri)
        try:
            welcome = await owner.recorder.wait_for(
                lambda row: row.get("type") == MessageType.WELCOME
            )
            await owner.agent.claim("unit", local_renewal=True)
            grant = await owner.recorder.wait_for(
                lambda row: row.get("type") == MessageType.CLAIM_GRANTED
            )
        finally:
            await owner.close()
        await until(lambda: "owner" not in hub.clients.agent_sockets)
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
        before = hub.state.claims["unit"].as_dict()
        session = welcome["lock_renewal_session"]
        stale = await renew_lock(profile, hub_id=hub.hub_id, session=session + "-stale")
        assert stale.connected and stale.code == 3 and stale.duration is None
        assert hub.state.claims["unit"].as_dict() == before
        renewed = await renew_lock(profile, hub_id=hub.hub_id, session=session)
        assert renewed.connected and renewed.code == 0
        assert renewed.duration == grant["lease_duration_seconds"]
        await until(lambda: "owner" not in hub.clients.agent_sockets)
        claim = hub.state.claims["unit"]
        assert claim.owner == "owner"
        assert claim.epoch == grant["epoch"]
        assert claim.lease_expires_at > before["lease_expires_at"]


@pytest.mark.parametrize(("overdue", "checks"), [(False, False), (True, False), (True, True)])
async def test_supervision_covers_startup_and_stops_before_the_refusing_connection_closes(
    tmp_path: Path, overdue: bool, checks: bool
) -> None:
    """An overdue start checks first. Later refusals precede socket retirement."""
    async with running_hub(SynapseHub(default_ttl_seconds=30, enable_lock_checks=checks)) as (
        hub,
        uri,
    ):
        owner = await connect_agent("owner", uri)
        successor = await connect_agent("successor", uri)
        try:
            welcome = await owner.recorder.wait_for(
                lambda row: row.get("type") == MessageType.WELCOME
            )
            started = asyncio.get_running_loop().time()
            await owner.agent.claim("unit", local_renewal=True)
            grant = await owner.recorder.wait_for(
                lambda row: row.get("type") == MessageType.CLAIM_GRANTED
            )
            await owner.agent.handoff("unit", "successor", epoch=grant["epoch"])
            await owner.recorder.wait_for(
                lambda row: row.get("type") == MessageType.HANDOFF_GRANTED
            )
        finally:
            await close_agents(owner, successor)
        await until(lambda: "owner" not in hub.clients.agent_sockets)
        moved = hub.state.claims["unit"].as_dict()
        assert moved["owner"] == "successor"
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
        marker = tmp_path / "started"
        child = (
            "import sys, time\nfrom pathlib import Path\n"
            "Path(sys.argv[1]).touch()\ntime.sleep(float(sys.argv[2]))"
        )
        profile.lock_check_v1 = checks
        invoked = bound_at_stop = False

        async def run_and_record(command: list[str]) -> int:
            """Observe cancellation before passing it to the real subprocess runner."""
            nonlocal bound_at_stop, invoked
            invoked = True
            process = asyncio.create_task(run_locked_subprocess(command))
            try:
                return await asyncio.shield(process)
            except asyncio.CancelledError:
                bound_at_stop = "owner" in hub.clients.agent_sockets
                process.cancel()
                await asyncio.gather(process, return_exceptions=True)
                raise

        if overdue:
            # Account for real time spent after the grant. There is plenty
            # of lease left, but its first five-second tick has passed.
            await asyncio.sleep(5)
        result = await supervise_locked_command(
            [sys.executable, "-c", child, str(marker), str(HANG_GUARD_SECONDS)],
            run_and_record,
            profile,
            hub_id=hub.hub_id,
            session=welcome["lock_renewal_session"],
            duration=grant["lease_duration_seconds"],
            acquired_at=started,
        )
        if overdue:
            assert not invoked and not marker.exists()
            assert result == 1
        else:
            assert invoked and marker.exists()
            assert result == 1 and bound_at_stop
        await until(lambda: "owner" not in hub.clients.agent_sockets)
        assert hub.state.claims["unit"].as_dict() == moved


@pytest.mark.parametrize("secured", [False, True])
async def test_callbackless_registration_confirms_binding_and_preserves_a_live_owner(
    secured: bool,
) -> None:
    token = secrets.token_urlsafe(32) if secured else None
    authenticator = TokenAuthenticator({token: ["library/owner"]}) if token else None
    async with running_hub(SynapseHub(authenticator=authenticator)) as (hub, uri):
        owner = SynapseAgent("library/owner", uri=uri, token=token, verbose=False)
        listener = await register_owner(owner, HANG_GUARD_SECONDS)
        try:
            assert listener is not None and not listener.done()
            assert owner.name in hub.clients.agent_sockets
            contender = SynapseAgent(owner.name, uri=uri, token=token, verbose=False)
            # The budget must cover the hub close. A timeout also returns None
            # and leaves no close code, so the assertion is the close itself.
            refused = await register_owner(contender, HUB_ANSWER_SECONDS)
            await close_owner(contender, refused)
            assert refused is None
            assert contender.last_close_code == 4009
            assert contender.last_close_reason == "name conflict"
            assert owner.name in hub.clients.agent_sockets
            assert owner.running and not listener.done()
        finally:
            await close_owner(owner, listener)


@pytest.mark.parametrize("fault", ["drop", "target", "request_id", "hub_id"])
async def test_registration_refuses_missing_or_mismatched_binding_then_rebinds(
    fault: str,
) -> None:
    """A real wire fault blocks mutation and leaves the name available afterward."""

    def damage(data: dict[str, object]) -> None:
        if data.get("type") == "state_snapshot":
            data[fault] = "unrelated-binding"

    async with running_hub() as (hub, upstream):
        proxy = ClaimProxy(
            upstream,
            drop_grants=False,
            drop_snapshots=fault == "drop",
            transform=damage,
            preserve_registration=False,
        )
        async with claim_proxy(proxy) as uri:
            agent = SynapseAgent("binding/owner", uri=uri, verbose=False)
            # The refusal arrives with the damaged snapshot, so a full budget
            # costs nothing; a short one let a slow runner time out before the
            # state request was even sent.
            listener = await register_owner(agent, HUB_ANSWER_SECONDS)
            assert listener is None and not agent.running
            assert proxy.requests.count("state_request") == 1
            assert "claim" not in proxy.requests and "release" not in proxy.requests
        recovered = SynapseAgent(agent.name, uri=upstream, verbose=False)
        listener = await register_owner(recovered, HANG_GUARD_SECONDS)
        try:
            assert listener is not None and not listener.done()
            assert recovered.name in hub.clients.agent_sockets
        finally:
            await close_owner(recovered, listener)


async def test_pending_retry_retains_the_last_observed_name_refusal(tmp_path: Path) -> None:
    """A real delayed retry cannot erase the preceding actual hub close reason."""
    retried = tmp_path / "retried"
    async with running_hub() as (hub, upstream):
        owner = SynapseAgent("diagnostic/owner", uri=upstream, verbose=False)
        listener = await register_owner(owner, HANG_GUARD_SECONDS)
        try:
            assert listener is not None
            async with renewal_proxy(upstream, "stall-reconnect", gate=retried) as uri:
                contender = SynapseAgent(owner.name, uri=uri, verbose=False)
                # The retry must happen inside the budget; a slow runner needs room.
                refused = await register_owner(contender, HUB_ANSWER_SECONDS)
                assert refused is None and retried.exists()
                assert contender.last_close_code == 4009
                assert contender.last_close_reason == "name conflict"
                assert not contender.running
                assert owner.name in hub.clients.agent_sockets
                assert owner.running and not listener.done()
        finally:
            await close_owner(owner, listener)


@pytest.mark.parametrize("absorb_first", [False, True])
async def test_cancelled_registration_joins_the_actual_listener_and_probe(
    absorb_first: bool,
) -> None:
    """A cancellation during the welcome callback also joins a slow callback."""
    entered = asyncio.Event()
    cancelled = 0

    async def inspect_welcome(message: dict[str, Any]) -> None:
        """Record the client lifetime while waiting for its peer to close."""
        nonlocal cancelled
        if message.get("type") != MessageType.WELCOME:
            return
        connection = owner.connection
        assert connection is not None
        entered.set()
        try:
            await connection.wait_closed()
        except asyncio.CancelledError:
            cancelled += 1
            if not absorb_first:
                raise
            try:
                await connection.wait_closed()
            except asyncio.CancelledError:
                cancelled += 1
                raise

    async with running_hub() as (hub, uri):
        owner = SynapseAgent("P/owner", inspect_welcome, uri=uri, verbose=False)
        async with asyncio.timeout(HANG_GUARD_SECONDS):
            registration = asyncio.create_task(register_owner(owner, HANG_GUARD_SECONDS))
            try:
                await entered.wait()
                await until(lambda: owner.name in hub.clients.agent_sockets)
            finally:
                registration.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await registration
            assert cancelled == (2 if absorb_first else 1)
            assert owner.callback is inspect_welcome
            assert not owner.running and owner.connection is None
            await until(lambda: owner.name not in hub.clients.agent_sockets)


@pytest.mark.parametrize("orderly", [False, True])
async def test_probe_joins_a_live_listener_when_the_welcomed_socket_ends(orderly: bool) -> None:
    """End a real connection before the binding probe can receive its answer."""
    ended = asyncio.Event()

    async def end_on_welcome(message: dict[str, Any]) -> None:
        """Retire the current connection directly from the public welcome callback."""
        if message.get("type") != MessageType.WELCOME:
            return
        connection = owner.connection
        assert connection is not None
        if orderly:
            await connection.close()
        else:
            connection.transport.abort()
            await connection.wait_closed()
        ended.set()

    async with running_hub() as (hub, uri):
        owner = SynapseAgent("P/owner", end_on_welcome, uri=uri, verbose=False)
        assert await register_owner(owner, HANG_GUARD_SECONDS) is None
        assert ended.is_set() and owner.callback is end_on_welcome
        assert not owner.running and owner.connection is None
        await until(lambda: owner.name not in hub.clients.agent_sockets)


async def test_a_connection_closed_before_welcome_cannot_register() -> None:
    """A closed registration has no listener and restores the callback."""
    token = secrets.token_urlsafe(32)
    auth = TokenAuthenticator({token: ["P/owner"]})
    async with running_hub(SynapseHub(authenticator=auth)) as (hub, uri):
        relay = ClaimProxy(uri, ends_at="heartbeat")
        async with claim_proxy(relay) as local:
            owner = SynapseAgent("P/owner", uri=local, token=token, verbose=False)
            assert await register_owner(owner, HANG_GUARD_SECONDS) is None
            assert relay.requests == ["heartbeat"]
            assert owner.last_close_code == 4013
            assert owner.callback is None and not owner.running and owner.connection is None
            assert owner.name not in hub.clients.agent_sockets


async def test_unanswered_welcome_cancels_the_connection() -> None:
    """A deadline ends the attempt if a valid welcome never reaches this socket."""
    async with running_hub() as (hub, uri):

        def hold(message: dict[str, Any]) -> None:
            if message.get("type") == "welcome":
                message["type"] = "withheld"

        relay = ClaimProxy(uri, transform=hold)
        async with claim_proxy(relay) as local:
            owner = SynapseAgent("P/owner", uri=local, verbose=False)
            # Eager clients start their readiness timer before the outer registration timer.
            # On Python 3.11 the outer timer starts first. Both must release the name.
            loop = asyncio.get_running_loop()
            previous = loop.get_task_factory()
            try:
                loop.set_task_factory(getattr(asyncio, "eager_task_factory", previous))
                assert await register_owner(owner, HUB_ANSWER_SECONDS) is None
            finally:
                loop.set_task_factory(previous)
            assert "heartbeat" in relay.requests and "state_request" not in relay.requests
            assert owner.callback is None and not owner.running and owner.connection is None
        await until(lambda: owner.name not in hub.clients.agent_sockets)


async def test_cancelled_registration_joins_its_tasks_and_propagates() -> None:
    """Cancel between the real binding probe and its withheld confirmation."""
    async with running_hub() as (hub, upstream):
        relay = ClaimProxy(upstream, drop_snapshots=True, preserve_registration=False)
        async with claim_proxy(relay) as uri:
            owner = SynapseAgent("P/owner", uri=uri, verbose=False)
            registration = asyncio.create_task(register_owner(owner, HANG_GUARD_SECONDS))
            try:
                await until(lambda: "state_request" in relay.requests or registration.done())
                assert not registration.done() and owner.name in hub.clients.agent_sockets
            finally:
                registration.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(registration, HANG_GUARD_SECONDS)
            assert owner.callback is None and not owner.running and owner.connection is None
        await until(lambda: owner.name not in hub.clients.agent_sockets)
