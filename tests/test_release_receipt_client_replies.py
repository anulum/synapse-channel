# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the receipt binding client names why no binding came back
"""A refused name and a connection that ends unanswered are reported as such."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from hub_e2e_helpers import connect_agent, running_hub
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.receipt_log_binding import ReceiptLogBindingError
from synapse_channel.release_receipt_client import record_release_receipt_via_hub

pytestmark = pytest.mark.asyncio


async def test_a_name_held_by_a_live_session_is_reported_as_a_name_conflict(
    tmp_path: Path,
) -> None:
    """The hub refuses the second socket for a name; the client says so, not "timeout"."""
    store = EventStore(tmp_path / "hub.db")
    try:
        async with running_hub(SynapseHub(journal=store)) as (_hub, uri):
            holder = await connect_agent("ALPHA/held", uri)
            try:
                with pytest.raises(ReceiptLogBindingError, match="already online"):
                    await record_release_receipt_via_hub(
                        uri=uri,
                        name="ALPHA/held",
                        receipt_digest="e" * 64,
                        task_id="ALPHA/t1",
                        owner="ALPHA/held",
                        reply_timeout=30.0,
                    )
            finally:
                await holder.close()
    finally:
        store.close()


class _EndsUnanswered:
    """An agent whose connection becomes ready and then ends without any reply."""

    running = True

    def __init__(self, *_args: Any, **_kwargs: Any) -> None:
        """Accept the factory arguments of a real agent."""
        self._sent: list[str] = []

    async def connect(self) -> None:
        """Return once the request is sent, as a closed connection does."""
        while not self._sent:
            await asyncio.sleep(0)

    async def wait_until_ready(self, *, timeout: float) -> bool:
        """Report readiness at once."""
        del timeout
        return True

    async def send_message(
        self, msg_type: str, *, target: str = "all", payload: str = "", **extra: Any
    ) -> None:
        """Record the request; no reply will follow."""
        del target, payload, extra
        self._sent.append(msg_type)


async def test_a_connection_that_ends_without_a_reply_is_not_called_a_timeout() -> None:
    """The early end is reported at once, not after the full reply bound."""
    factory: Callable[..., Any] = _EndsUnanswered
    call: Awaitable[Any] = record_release_receipt_via_hub(
        uri="ws://127.0.0.1:9",
        name="ALPHA/seat",
        receipt_digest="f" * 64,
        task_id="ALPHA/t1",
        owner="ALPHA/seat",
        reply_timeout=300.0,
        agent_factory=factory,
    )
    with pytest.raises(ReceiptLogBindingError, match="closed the connection before answering"):
        await call


class _RefusedWhileConnecting:
    """An agent whose hub refuses it while it connects, then ends the connection.

    ``same_turn`` makes readiness, the refusal and the end complete in one event-loop
    turn; otherwise readiness never arrives, as under a slow scheduler.
    """

    running = True
    refusal: dict[str, Any] = {}
    same_turn = True

    def __init__(self, _name: str, on_message: Callable[..., Awaitable[None]], **_kw: Any) -> None:
        """Keep the reply callback a real agent would call."""
        self._on_message = on_message

    async def connect(self) -> None:
        """Deliver the refusal and end, as the hub does after a refused registration."""
        await self._on_message(dict(self.refusal))

    async def wait_until_ready(self, *, timeout: float) -> bool:
        """Report readiness at once, or never within the bound."""
        if not self.same_turn:
            await asyncio.sleep(timeout * 10)
        return True

    async def send_message(self, msg_type: str, **_extra: Any) -> None:
        """Fail the test if the client sends a request after a refusal."""
        raise AssertionError(f"request {msg_type} sent after the hub refused the connection")


def _refused_while_connecting(refusal: dict[str, Any], *, same_turn: bool) -> Callable[..., Any]:
    """Return an agent factory whose hub refuses with ``refusal``."""
    return type(
        "_Refusing",
        (_RefusedWhileConnecting,),
        {"refusal": refusal, "same_turn": same_turn},
    )


async def test_a_name_refused_in_the_same_turn_as_readiness_is_still_a_name_conflict() -> None:
    """The collected refusal decides, even when the connection ended before readiness was read."""
    with pytest.raises(ReceiptLogBindingError, match="already online"):
        await record_release_receipt_via_hub(
            uri="ws://127.0.0.1:9",
            name="ALPHA/held",
            receipt_digest="e" * 64,
            task_id="ALPHA/t1",
            owner="ALPHA/held",
            agent_factory=_refused_while_connecting(
                {"type": MessageType.NAME_CONFLICT}, same_turn=True
            ),
        )


async def test_a_denial_before_readiness_is_reported_not_called_a_failed_connection() -> None:
    """An authentication refusal that ends the connection is reported with its reason."""
    with pytest.raises(ReceiptLogBindingError, match="token rejected"):
        await record_release_receipt_via_hub(
            uri="ws://127.0.0.1:9",
            name="ALPHA/seat",
            receipt_digest="f" * 64,
            task_id="ALPHA/t1",
            owner="ALPHA/seat",
            ready_timeout=2.0,
            agent_factory=_refused_while_connecting(
                {"type": MessageType.AUTH_DENIED, "payload": "token rejected"}, same_turn=False
            ),
        )
