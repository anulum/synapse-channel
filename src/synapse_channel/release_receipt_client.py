# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — one-shot hub client for release-receipt log binding
"""Record a release receipt's content digest on a live durable hub."""

from __future__ import annotations

import asyncio
import contextlib
import math
import uuid
from abc import abstractmethod
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.connection_protocols import StoppableConnection
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.receipt_log_binding import (
    RECEIPT_CONTENT_PROFILE,
    ReceiptLogBindingError,
)

MAX_BINDING_TIMEOUT = 300.0
"""Upper bound on readiness or reply wait timeout in seconds."""


class ReleaseReceiptAgent(StoppableConnection, Protocol):
    """Minimal client surface needed by the one-shot receipt-binding helper."""

    async def connect(self) -> None:
        """Connect until cancelled."""

    @abstractmethod
    async def wait_until_ready(self, *, timeout: float) -> bool:
        """Return whether registration completed within ``timeout``."""

    async def send_message(
        self,
        msg_type: str,
        *,
        target: str = "all",
        payload: str = "",
        **extra: Any,
    ) -> None:
        """Send one framed message."""


ReleaseReceiptAgentFactory = Callable[..., ReleaseReceiptAgent]


def _binding_from_reply(
    reply: Mapping[str, Any] | None,
    connection_ended: bool,
    uri: str,
    name: str,
    reply_limit: float,
    receipt_digest: str,
) -> tuple[dict[str, object], dict[str, object]]:
    """Turn the collected reply, or its absence, into the binding or a named refusal.

    The reply decides, not which task finished first: the hub may answer and end
    the connection in one turn of the event loop, before the reply waiter resumes.

    Parameters
    ----------
    reply : Mapping[str, Any] | None
        The hub frame the client collected, or ``None`` when none arrived.
    connection_ended : bool
        Whether the connection ended before the reply wait did.
    uri : str
        Hub address, named in the refusal text.
    name : str
        Agent name, named in the refusal text.
    reply_limit : float
        The reply bound in seconds, for the refusal text.
    receipt_digest : str
        The submitted digest that a binding must echo.

    Returns
    -------
    tuple[dict[str, object], dict[str, object]]
        The committed Merkle and log-binding objects.

    Raises
    ------
    ReceiptLogBindingError
        When no reply came, the name was refused, or the hub refused the binding.
    """
    if reply is None:
        if connection_ended:
            raise ReceiptLogBindingError(
                f"hub {uri} closed the connection before answering release_receipt_record"
            )
        raise ReceiptLogBindingError(
            f"hub {uri} did not answer release_receipt_record within {reply_limit}s"
        )
    if reply.get("type") == MessageType.NAME_CONFLICT:
        raise ReceiptLogBindingError(
            f"hub {uri} refused the name {name!r}: it is already online from another session"
        )
    return _extract_reply_binding(reply, expected_digest=receipt_digest)


def _validate_timeout(value: float, *, label: str) -> float:
    seconds = float(value)
    if not math.isfinite(seconds) or seconds <= 0 or seconds > MAX_BINDING_TIMEOUT:
        raise ReceiptLogBindingError(
            f"{label} must be finite and in (0, {MAX_BINDING_TIMEOUT}] seconds"
        )
    return seconds


def _extract_reply_binding(
    reply: Mapping[str, Any], *, expected_digest: str
) -> tuple[dict[str, object], dict[str, object]]:
    if reply.get("type") in (MessageType.ERROR, MessageType.AUTH_DENIED):
        detail = str(reply.get("payload") or reply.get("error_code") or "hub refused binding")
        raise ReceiptLogBindingError(detail)
    if reply.get("type") != MessageType.RELEASE_RECEIPT_RECORDED:
        raise ReceiptLogBindingError("unexpected hub reply while binding release receipt")
    if reply.get("receipt_digest") != expected_digest:
        raise ReceiptLogBindingError("hub reply receipt_digest does not match request")
    merkle = reply.get("merkle")
    log_binding = reply.get("log_binding")
    if not isinstance(merkle, Mapping) or not isinstance(log_binding, Mapping):
        raise ReceiptLogBindingError("hub reply omitted merkle or log_binding object")
    return dict(merkle), dict(log_binding)


async def record_release_receipt_via_hub(
    *,
    uri: str,
    name: str,
    receipt_digest: str,
    task_id: str,
    owner: str,
    git_head: str = "",
    git_tree: str = "",
    token: str | None = None,
    ready_timeout: float = 5.0,
    reply_timeout: float = 30.0,
    idem_key: str | None = None,
    agent_factory: ReleaseReceiptAgentFactory = SynapseAgent,
) -> tuple[dict[str, object], dict[str, object]]:
    """Submit a release-receipt content digest to ``uri`` and return its commitment.

    Returns ``(merkle_json, log_binding_json)`` committed by the hub. Raises
    :class:`~synapse_channel.core.receipt_log_binding.ReceiptLogBindingError` on
    connection failure, timeout, hub refusal, or a malformed reply. A hub that
    refuses ``name`` because another session holds it, or that ends the
    connection without answering, is reported as such rather than as a timeout.
    """
    ready_limit = _validate_timeout(ready_timeout, label="ready_timeout")
    reply_limit = _validate_timeout(reply_timeout, label="reply_timeout")
    completed = asyncio.Event()
    outcome: dict[str, Any] = {}

    async def collect(data: dict[str, Any]) -> None:
        if data.get("type") in (
            MessageType.RELEASE_RECEIPT_RECORDED,
            MessageType.ERROR,
            MessageType.AUTH_DENIED,
            MessageType.NAME_CONFLICT,
        ):
            outcome.update(data)
            completed.set()

    agent: SynapseAgent | ReleaseReceiptAgent | None = None
    connection: asyncio.Task[None] | None = None
    readiness: asyncio.Task[bool] | None = None
    response_wait: asyncio.Task[bool] | None = None
    try:
        agent = agent_factory(name, collect, uri=uri, verbose=False, token=token)
        connection = asyncio.create_task(agent.connect())
        readiness = asyncio.create_task(agent.wait_until_ready(timeout=ready_limit))
        done, _ = await asyncio.wait(
            {connection, readiness}, timeout=ready_limit, return_when=asyncio.FIRST_COMPLETED
        )
        if completed.is_set():  # a refusal while connecting decides, whichever task ended first
            ended = connection in done
            return _binding_from_reply(outcome, ended, uri, name, reply_limit, receipt_digest)
        if connection in done or readiness not in done or not readiness.result():
            raise ReceiptLogBindingError(f"could not connect to hub {uri} within {ready_limit}s")
        await agent.send_message(
            MessageType.RELEASE_RECEIPT_RECORD,
            target="System",
            payload="",
            digest_profile=RECEIPT_CONTENT_PROFILE,
            receipt_digest=receipt_digest,
            task_id=task_id,
            owner=owner,
            git_head=git_head,
            git_tree=git_tree,
            idem_key=idem_key or f"release-receipt:{uuid.uuid4().hex}",
        )
        response_wait = asyncio.create_task(completed.wait())
        done, _ = await asyncio.wait(
            {connection, response_wait}, timeout=reply_limit, return_when=asyncio.FIRST_COMPLETED
        )
        reply = outcome if completed.is_set() else None
        ended = connection in done
        return _binding_from_reply(reply, ended, uri, name, reply_limit, receipt_digest)
    except OSError as exc:
        raise ReceiptLogBindingError(f"transport error contacting hub {uri}: {exc}") from exc
    finally:
        if agent is not None:
            agent.running = False
        for task in (response_wait, readiness, connection):
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task


__all__ = ["record_release_receipt_via_hub"]
