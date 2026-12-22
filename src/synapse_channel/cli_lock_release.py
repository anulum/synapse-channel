# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — bounded lock-release confirmation
"""Settle one lock teardown without replaying an uncertain release mutation."""

from __future__ import annotations

import asyncio
import logging
import math
import shlex
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from websockets.exceptions import ConnectionClosed

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.lease_ownership import claim_continues
from synapse_channel.client.owner_registration import register_owner
from synapse_channel.core.protocol import SENDER_HUB, MessageType
from synapse_channel.core.release_confirmation import ReleaseIntent

AgentFactory = Callable[..., SynapseAgent]
logger = logging.getLogger("synapse.lock")


def display_hub_uri(uri: str) -> str:
    """Return a failure-display address without URI authentication material."""
    return "<configured hub>" if any(marker in uri for marker in ("@", "?", "#")) else uri


def valid_lock_timeouts(wait: float, ready: float, reply: float) -> bool:
    """Require finite acquisition and positive bounded cleanup deadlines."""
    return (
        math.isfinite(wait)
        and wait >= 0
        and all(math.isfinite(value) and 0 < value <= 300 for value in (ready, reply))
    )


class LockRelease:
    """Retain the identity of a single release across interrupted cleanup.

    Parameters
    ----------
    uri : str
        Hub endpoint.
    name : str
        Authenticated owner of the lock.
    task_id : str
        Mutex being released.
    initial_epoch : int | None
        Actual original grant, used only when a fresh client has no stored epoch.
    token : str | None
        Existing connection credential; never included in recovery output.
    agent_factory : AgentFactory
        Construct the same client profile used to acquire the mutex.
    ready_timeout : float
        Seconds to wait for connection readiness.
    reply_timeout : float
        Seconds allowed for each complete protocol exchange.
    pinned_epoch : bool, default=False
        Bind the release to a lease epoch: the hub's current one, else
        ``initial_epoch``.
    expected_hub_id : str | None, default=None
        Hub the lease was acquired on; another hub is refused. ``None`` checks
        none.
    expected_session : str | None, default=None
        Welcome session of that hub; a restarted hub is refused. ``None``
        checks none.
    """

    def __init__(
        self,
        *,
        uri: str,
        name: str,
        task_id: str,
        initial_epoch: int | None,
        token: str | None,
        agent_factory: AgentFactory,
        ready_timeout: float,
        reply_timeout: float,
        pinned_epoch: bool = False,
        expected_hub_id: str | None = None,
        expected_session: str | None = None,
    ) -> None:
        self.uri, self.name, self.task_id = uri, name, task_id
        self.initial_epoch, self.token = initial_epoch, token
        self.pinned_epoch = pinned_epoch
        self.expected_hub_id = expected_hub_id
        self.expected_session = expected_session
        self.welcome_session: object = None
        self.renewal_paths: tuple[str, ...] = ()
        self.agent_factory = agent_factory
        self.ready_timeout, self.reply_timeout = ready_timeout, reply_timeout
        self.intent: ReleaseIntent | None = None
        self.pending: (
            tuple[Callable[[dict[str, Any]], bool], asyncio.Future[dict[str, Any]]] | None
        ) = None

    async def collect(self, data: dict[str, Any]) -> None:
        """Accept only the currently registered, correlated protocol response."""
        if data.get("type") == MessageType.WELCOME:
            self.welcome_session = data.get("lock_renewal_session")
        if self.pending is not None and not self.pending[1].done() and self.pending[0](data):
            self.pending[1].set_result(data)

    async def exchange(
        self,
        match: Callable[[dict[str, Any]], bool],
        send: Callable[[], Awaitable[None]],
    ) -> dict[str, Any] | None:
        """Bound send and reply together, registering the callback before dispatch."""
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self.pending = match, future

        async def complete() -> dict[str, Any]:
            """Send once and await the registered response."""
            await send()
            return await future

        try:
            return await asyncio.wait_for(complete(), self.reply_timeout)
        except (TimeoutError, ConnectionClosed, OSError):
            return None
        finally:
            self.pending = None

    def verdict(self, agent: SynapseAgent, intent: ReleaseIntent, data: dict[str, Any]) -> bool:
        """Match a keyed grant or explicit refusal from this connected hub."""
        if data.get("sender") != SENDER_HUB or data.get("hub_id") != agent.hub_id:
            return False
        if data.get("type") == MessageType.RELEASE_GRANTED:
            return intent.matching_receipt(data) is not None
        return (
            data.get("type") in (MessageType.ERROR, MessageType.RELEASE_DENIED)
            and data.get("target") == self.name
            and data.get("task_id") == self.task_id
            and data.get("release_operation_id") == intent.operation_id
        )

    async def confirm(self, agent: SynapseAgent, intent: ReleaseIntent) -> bool:
        """Read the exact durable operation; lease absence is never confirmation."""
        request_id = uuid.uuid4().hex
        reply = await self.exchange(
            lambda data: (
                data.get("sender") == SENDER_HUB
                and data.get("hub_id") == agent.hub_id
                and data.get("type") == MessageType.STATE_SNAPSHOT
                and data.get("target") == self.name
                and data.get("request_id") == request_id
            ),
            lambda: agent.request_release_confirmation(
                self.task_id,
                intent.operation_id,
                intent.request_digest,
                request_id,
            ),
        )
        projection = reply.get("release_confirmation") if reply is not None else None
        return (
            isinstance(projection, dict)
            and projection.get("status") == "confirmed"
            and intent.matching_receipt(projection) is not None
        )

    async def current_epoch(self, agent: SynapseAgent) -> int | None:
        """Reconcile only an unbroken owner/scope continuation from a correlated snapshot."""
        request_id = uuid.uuid4().hex
        reply = await self.exchange(
            lambda data: (
                data.get("sender") == SENDER_HUB
                and data.get("hub_id") == agent.hub_id
                and data.get("type") == MessageType.STATE_SNAPSHOT
                and data.get("target") == self.name
                and data.get("request_id") == request_id
            ),
            lambda: agent.send_message(
                MessageType.STATE_REQUEST,
                target="System",
                payload="snapshot",
                request_id=request_id,
            ),
        )
        snapshot = reply.get("snapshot") if reply is not None else None
        if not isinstance(snapshot, dict) or not isinstance(snapshot.get("active_claims"), list):
            return None
        for claim in snapshot["active_claims"]:
            if not isinstance(claim, dict) or claim.get("task_id") != self.task_id:
                continue
            epoch = claim.get("epoch")
            if claim_continues(claim, self.name, self.initial_epoch) and type(epoch) is int:
                return epoch
        return self.initial_epoch

    def prepare_release(
        self,
        agent: SynapseAgent,
        epoch: int | None = None,
    ) -> tuple[dict[str, Any], ReleaseIntent]:
        """Bind and retain the fresh profile's epoch before entering the transport."""
        request = agent.prepare_release(
            self.task_id,
            idem_key=uuid.uuid4().hex,
            epoch=(epoch if epoch is not None else self.initial_epoch)
            if self.pinned_epoch
            else None,
        )
        if "epoch" not in request and self.initial_epoch is not None:
            request = agent.prepare_release(
                self.task_id,
                epoch=self.initial_epoch,
                idem_key=request["idem_key"],
            )
        self.intent = ReleaseIntent.from_request(request)
        return request, self.intent

    async def send_release(
        self, agent: SynapseAgent, request: dict[str, Any], intent: ReleaseIntent
    ) -> dict[str, Any] | None:
        """Dispatch this prepared mutation once and await only its own verdict."""

        async def send() -> None:
            """Retain uncertainty before entering the transport's send boundary."""
            await agent.send_message(
                MessageType.RELEASE,
                target=request["target"],
                payload=request["payload"],
                **{
                    key: value
                    for key, value in request.items()
                    if key not in {"sender", "type", "target", "payload", "timestamp"}
                },
            )

        return await self.exchange(lambda data: self.verdict(agent, intent, data), send)

    async def run(self) -> int:
        """Return zero for confirmation, one for refusal, or three for uncertainty."""
        try:
            return await self.settle()
        except Exception:
            logger.debug(
                "best-effort release of %r failed on teardown", self.task_id, exc_info=True
            )
            return 3

    async def register_owner(self, agent: SynapseAgent) -> asyncio.Task[None] | None:
        """Wait within one budget for a retiring same-name socket, without takeover."""
        return await register_owner(agent, self.ready_timeout)

    async def settle(self) -> int:
        """Construct the fresh profile and join its listener on every connected exit."""
        agent = self.agent_factory(
            self.name, self.collect, uri=self.uri, verbose=False, token=self.token
        )
        listener = await self.register_owner(agent)
        if listener is None:
            logger.debug("could not reconnect to release the held claim")
            return 3
        try:
            if (self.expected_hub_id is not None and agent.hub_id != self.expected_hub_id) or (
                self.expected_session is not None and self.welcome_session != self.expected_session
            ):
                return 3
            intent = self.intent
            if intent is None:
                epoch = await self.current_epoch(agent) if self.pinned_epoch else None
                if self.pinned_epoch and epoch is None:
                    return 3
                request, intent = self.prepare_release(agent, epoch)
                reply = await self.send_release(agent, request, intent)
                if reply is not None:
                    return 0 if reply.get("type") == MessageType.RELEASE_GRANTED else 1
            return 0 if await self.confirm(agent, intent) else 3
        finally:
            agent.running = False
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)

    def diagnostic(self, code: int, child_code: int | None) -> str:
        """Describe cleanup separately from the child's outcome without credentials."""
        status = "refused" if code == 1 else "unknown"
        text = (
            f"lock: release {status} for {self.task_id!r}; "
            f"child exit={child_code}; lease may remain held"
        )
        if code == 3 and self.intent is not None:
            arguments = [
                "synapse",
                "release",
                f"--name={self.name}",
                "--confirm-only",
                f"--idem-key={self.intent.operation_id}",
                f"--request-digest={self.intent.request_digest}",
                "--",
                self.task_id,
            ]
            text += self.recovery("Do not replay release. Read-only recovery: ", arguments)
        return text

    def unanswered_claim(self) -> str:
        """Say which lease the hub may hold after a claim it never answered."""
        return (
            f"lock: the hub did not answer the claim of {self.task_id!r}; it may hold that "
            f"lease for {self.name!r}. No command started."
        ) + self.recovery(
            "If 'syn locks' lists it, free it with: ",
            ["synapse", "release", f"--name={self.name}", "--", self.task_id],
        )

    def recovery(self, introduction: str, arguments: list[str]) -> str:
        """Return the lines that name a follow-up command, without a credential in its URI.

        Parameters
        ----------
        introduction : str
            Text that precedes the command on its line.
        arguments : list[str]
            The command, whose third item is its ``--name`` option.

        Returns
        -------
        str
            The lines, each with its leading line break.
        """
        if display_hub_uri(self.uri) != self.uri:
            restore = "\nRestore the original hub URI privately in SYNAPSE_URI before recovery."
            return f"{restore}\n{introduction}{shlex.join(arguments)}"
        located = [*arguments[:3], f"--uri={self.uri}", *arguments[3:]]
        return f"\n{introduction}{shlex.join(located)}"
