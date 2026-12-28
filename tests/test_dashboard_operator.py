# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — dashboard operator relay tests
"""Tests for the dashboard operator write relay and its rate limiter."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, cast

import pytest

from invalid_arguments import invalid_arguments
from synapse_channel.client.agent import SynapseAgent
from synapse_channel.client.agent_dispatch import invoke_message_callback
from synapse_channel.core.protocol import MessageType
from synapse_channel.dashboard_operator import (
    ACCEPTED,
    DELIVERED,
    DENIED,
    REJECTED,
    UNCONFIRMED,
    UNDELIVERED,
    UNREACHABLE,
    AgentFactory,
    OperatorRelay,
    WriteRateLimiter,
)

OnSend = Callable[["_FakeAgent", str, str], Awaitable[None]]
OnTask = Callable[["_FakeAgent"], Awaitable[None]]


class _FakeAgent(SynapseAgent):
    """A stand-in client that drives the relay's collect callback on send.

    It records every outbound action in :attr:`sent` as
    ``(verb, id_or_target, body, extra)`` and, after each, invokes the matching
    injected callback so a test can emit the hub's confirmation or error.
    """

    def __init__(
        self,
        name: str,
        collect: Callable[[dict[str, Any]], Awaitable[None]],
        *,
        uri: str,
        verbose: bool = False,
        token: str | None = None,
        ready: bool,
        closed: bool,
        on_send: OnSend | None,
        on_task: OnTask | None,
    ) -> None:
        super().__init__(name, collect, uri=uri, token=token, verbose=verbose)
        self.collect = collect
        self.running = True
        self.last_close_code = 4009 if closed else None
        self.last_close_reason = "name conflict" if closed else ""
        self._ready = ready
        self._on_send = on_send
        self._on_task = on_task
        self.sent: list[tuple[str, str, str, dict[str, Any]]] = []

    async def connect(self, *, open_timeout: float = 60.0) -> None:
        while True:
            await asyncio.sleep(0.02)

    async def wait_until_ready(self, timeout: float = 5.0) -> bool:
        """Expose the admission result selected by the relay test."""
        return self._ready

    async def request_who(self, hub: str | None = None) -> None:
        """Answer the acceptance check the way an accepting hub does."""
        del hub
        if self.running and self.last_close_code is None:
            assert self.callback is not None
            await invoke_message_callback(self.callback, {"type": MessageType.WHO_SNAPSHOT})

    async def send_message(
        self,
        msg_type: str,
        *,
        target: str = "all",
        payload: str = "",
        sign_identity: bool = False,
        **extra: Any,
    ) -> None:
        """Capture the outbound envelope before the selected reply."""
        self.sent.append((msg_type, target, payload, extra))
        if self._on_send is not None:
            await self._on_send(self, target, payload)

    async def post_task(
        self,
        task_id: str,
        title: str,
        *,
        depends_on: tuple[str, ...] | list[str] = (),
        **options: Any,
    ) -> None:
        """Record the post task request and invoke its reply callback."""
        self.sent.append(("post_task", task_id, title, {"depends_on": tuple(depends_on)}))
        if self._on_task is not None:
            await self._on_task(self)

    async def update_ledger_task(
        self,
        task_id: str,
        *,
        status: str | None = None,
        suggested_owner: str | None = None,
        **options: Any,
    ) -> None:
        """Record the update ledger task request and invoke its reply callback."""
        self.sent.append(("update_ledger_task", task_id, status or "", {}))
        if self._on_task is not None:
            await self._on_task(self)

    async def post_progress(
        self, task_id: str, text: str, *, kind: str = "note", idem_key: str | None = None
    ) -> None:
        """Record the post progress request and invoke its reply callback."""
        self.sent.append(("post_progress", task_id, text, {"kind": kind}))
        if self._on_task is not None:
            await self._on_task(self)


class _HoldingFactory:
    """Callable agent factory that keeps the agent it just built."""

    def __init__(
        self,
        *,
        ready: bool,
        closed: bool,
        on_send: OnSend | None,
        on_task: OnTask | None,
    ) -> None:
        self.holder: dict[str, _FakeAgent] = {}
        self._ready = ready
        self._closed = closed
        self._on_send = on_send
        self._on_task = on_task

    def __call__(
        self,
        name: str,
        collect: Callable[[dict[str, Any]], Awaitable[None]],
        *,
        uri: str,
        verbose: bool = False,
        token: str | None = None,
    ) -> _FakeAgent:
        agent = _FakeAgent(
            name,
            collect,
            uri=uri,
            verbose=verbose,
            token=token,
            ready=self._ready,
            closed=self._closed,
            on_send=self._on_send,
            on_task=self._on_task,
        )
        self.holder["agent"] = agent
        return agent


def _factory(
    *,
    ready: bool = True,
    closed: bool = False,
    on_send: OnSend | None = None,
    on_task: OnTask | None = None,
) -> _HoldingFactory:
    """Build an agent factory yielding a configured :class:`_FakeAgent`."""

    return _HoldingFactory(ready=ready, closed=closed, on_send=on_send, on_task=on_task)


async def _deliver(agent: _FakeAgent, target: str, payload: str) -> None:
    await agent.collect(
        {"type": MessageType.DELIVERY_RECEIPT, "target": agent.name, "delivered": True}
    )


async def _dead_letter(agent: _FakeAgent, target: str, payload: str) -> None:
    await agent.collect(
        {"type": MessageType.DELIVERY_RECEIPT, "target": agent.name, "delivered": False}
    )


async def _deny(agent: _FakeAgent, target: str, payload: str) -> None:
    await agent.collect(
        {
            "type": MessageType.ERROR,
            "target": agent.name,
            "acl_reason": "no chat rule for team-b",
            "acl_decision": "deny",
        }
    )


async def _foreign_receipt(agent: _FakeAgent, target: str, payload: str) -> None:
    """Emit a delivery receipt addressed to a *different* operator."""
    await agent.collect(
        {"type": MessageType.DELIVERY_RECEIPT, "target": "operator:OTHER", "delivered": True}
    )


async def _foreign_task_error(agent: _FakeAgent) -> None:
    """Emit a hub error addressed to a *different* operator."""
    await agent.collect(
        {"type": MessageType.ERROR, "target": "operator:OTHER", "payload": "not for this operator"}
    )


async def _confirm_task(agent: _FakeAgent) -> None:
    """Emit the hub confirmation that matches the agent's most recent action."""
    verb, identifier, body, _extra = agent.sent[-1]
    if verb == "post_task":
        await agent.collect(
            {"type": MessageType.LEDGER_TASK_POSTED, "task": {"task_id": identifier}}
        )
    elif verb == "update_ledger_task":
        await agent.collect(
            {
                "type": MessageType.LEDGER_TASK_UPDATED,
                "task": {"task_id": identifier, "status": body},
            }
        )
    elif verb == "post_progress":
        await agent.collect(
            {
                "type": MessageType.LEDGER_PROGRESS_POSTED,
                "note": {"task_id": identifier, "author": agent.name},
            }
        )


async def _reject_task(agent: _FakeAgent) -> None:
    await agent.collect(
        {"type": MessageType.ERROR, "target": agent.name, "payload": "Task title is required."}
    )


async def _deny_task(agent: _FakeAgent) -> None:
    await agent.collect(
        {
            "type": MessageType.ERROR,
            "target": agent.name,
            "acl_reason": "no board rule for team-b",
            "acl_decision": "deny",
        }
    )


def _relay(factory: Callable[..., _FakeAgent]) -> OperatorRelay:
    return OperatorRelay(
        uri="ws://hub.test",
        operator_name="operator:DASH",
        ready_timeout=0.5,
        response_timeout=0.5,
        agent_factory=cast(AgentFactory, factory),
    )


async def _record_stop(agent: _FakeAgent, target: str, payload: str) -> None:
    extra = agent.sent[-1][3]
    await agent.collect(
        {
            "type": MessageType.OPERATION_STOP_RESULT,
            "target": agent.name,
            "request_key": extra["idem_key"],
            "answer": "stop_recorded",
            "scope": extra["scope"],
            "payload": "the scope is stopped",
            "live": {"replayed": False},
        }
    )


async def _deny_stop(agent: _FakeAgent, target: str, payload: str) -> None:
    await agent.collect(
        {
            "type": MessageType.ERROR,
            "target": agent.name,
            "acl_reason": "no operation-stop",
            "acl_decision": "deny",
        }
    )


async def _reject_stop(agent: _FakeAgent, target: str, payload: str) -> None:
    extra = agent.sent[-1][3]
    await agent.collect(
        {
            "type": MessageType.OPERATION_STOP_RESULT,
            "request_key": extra["idem_key"],
            "answer": "invalid_request",
            "payload": "malformed",
        }
    )


def test_relay_operation_stop_reports_a_grant_denial_and_another_answer() -> None:
    denied = asyncio.run(
        _relay(_factory(on_send=_deny_stop)).relay_operation_stop("installation", "hold", "k")
    )
    rejected = asyncio.run(
        _relay(_factory(on_send=_reject_stop)).relay_operation_stop("installation", "hold", "k")
    )
    silent = asyncio.run(_relay(_factory()).relay_operation_stop("installation", "hold", "k"))
    assert denied.status == DENIED
    assert rejected.status == REJECTED
    assert silent.status == UNCONFIRMED


def test_relay_operation_stop_sends_the_socket_frame() -> None:
    factory = _factory(on_send=_record_stop)
    outcome = asyncio.run(
        _relay(factory).relay_operation_stop("installation", "hold the line", "k1")
    )
    sent = factory.holder["agent"].sent
    assert sent == [
        (
            MessageType.OPERATION_STOP,
            "System",
            "",
            {"scope": "installation", "reason": "hold the line", "idem_key": "k1"},
        )
    ]
    assert outcome.status == "recorded"
    assert outcome.confirm["answer"] == "stop_recorded"
    assert outcome.confirm["live"] == {"replayed": False}


def test_relay_message_reports_delivered() -> None:
    factory = _factory(on_send=_deliver)
    outcome = asyncio.run(_relay(factory).relay_message("SC-NEUROCORE", "ship it"))

    assert outcome.status == DELIVERED
    assert outcome.ok is True
    agent = factory.holder["agent"]
    assert agent.sent == [
        (MessageType.CHAT, "SC-NEUROCORE", "ship it", {"receipt_requested": True})
    ]
    assert agent.running is False  # torn down


def test_relay_message_reports_undelivered_when_no_recipient() -> None:
    outcome = asyncio.run(_relay(_factory(on_send=_dead_letter)).relay_message("ghost", "hi"))

    assert outcome.status == UNDELIVERED
    assert outcome.ok is True
    assert "dead-lettered" in outcome.detail


def test_relay_message_reports_denied_on_acl_error() -> None:
    outcome = asyncio.run(_relay(_factory(on_send=_deny)).relay_message("team-b", "hi"))

    assert outcome.status == DENIED
    assert outcome.ok is False
    assert "team-b" in outcome.detail


def test_relay_message_response_carries_exact_sequence_status_and_note() -> None:
    factory = _factory(on_send=_deliver)
    outcome = asyncio.run(
        _relay(factory).relay_message_response(
            314,
            "ALPHA",
            "needs_input",
            note="Which revision?",
        )
    )

    assert outcome.status == DELIVERED
    assert "semantic response" in outcome.detail
    agent = factory.holder["agent"]
    assert agent.sent == [
        (
            MessageType.CHAT,
            "ALPHA",
            "Which revision?",
            {
                "receipt_requested": True,
                "response_to_seq": 314,
                "response_status": "needs_input",
                "response_evidence_scope": "operator_commentary",
            },
        )
    ]


def test_relay_message_response_generates_a_visible_default_body() -> None:
    factory = _factory(on_send=_dead_letter)
    outcome = asyncio.run(_relay(factory).relay_message_response(9, "ALPHA", "acknowledged"))

    assert outcome.status == UNDELIVERED
    agent = factory.holder["agent"]
    assert agent.sent[0][2] == "acknowledged message #9."


def test_relay_message_response_reports_denied_on_acl_error() -> None:
    outcome = asyncio.run(
        _relay(_factory(on_send=_deny)).relay_message_response(5, "team-b", "acknowledged")
    )

    assert outcome.status == DENIED
    assert outcome.ok is False
    assert "team-b" in outcome.detail


def test_relay_message_response_waits_out_frames_for_another_operator() -> None:
    async def foreign_frames(agent: _FakeAgent, target: str, payload: str) -> None:
        await _foreign_receipt(agent, target, payload)
        await agent.collect(
            {"type": MessageType.ERROR, "target": "operator:OTHER", "payload": "not this one"}
        )
        await agent.collect({"type": MessageType.PRESENCE_UPDATE, "target": agent.name})

    outcome = asyncio.run(
        _relay(_factory(on_send=foreign_frames)).relay_message_response(5, "ALPHA", "done")
    )

    assert outcome.status == UNCONFIRMED
    assert "no semantic-response delivery outcome" in outcome.detail


def test_relay_message_unreachable_when_not_ready() -> None:
    outcome = asyncio.run(_relay(_factory(ready=False)).relay_message("x", "hi"))

    assert outcome.status == UNREACHABLE
    assert outcome.ok is False


def test_relay_message_unreachable_when_closed_after_ready() -> None:
    outcome = asyncio.run(_relay(_factory(closed=True)).relay_message("x", "hi"))

    assert outcome.status == UNREACHABLE
    assert "name conflict" in outcome.detail


class _RetiringAgent(_FakeAgent):
    """The hub still holds the previous relay's socket, so the first registration is refused."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.connects = 0

    async def connect(self, *, open_timeout: float = 60.0) -> None:
        # Like the real transport, every attempt re-arms the client and clears
        # the previous close; the first one is then refused by name.
        self.connects += 1
        self.running = True
        if self.connects == 1:
            self.last_close_code, self.last_close_reason = 4009, "name conflict"
            return
        self.last_close_code, self.last_close_reason = None, ""
        await super().connect()


def test_relay_operation_stop_retries_a_name_conflict_from_a_retiring_relay() -> None:
    """A stop right after another relay waits out that socket instead of failing."""
    agents: list[_RetiringAgent] = []

    def factory(
        name: str,
        collect: Callable[[dict[str, Any]], Awaitable[None]],
        *,
        uri: str,
        verbose: bool = False,
        token: str | None = None,
    ) -> _RetiringAgent:
        agent = _RetiringAgent(
            name,
            collect,
            uri=uri,
            verbose=verbose,
            token=token,
            ready=True,
            closed=True,
            on_send=_record_stop,
            on_task=None,
        )
        agents.append(agent)
        return agent

    outcome = asyncio.run(
        _relay(cast(Callable[..., _FakeAgent], factory)).relay_operation_stop(
            "installation", "hold the line", "k1"
        )
    )

    assert outcome.status == "recorded"
    assert outcome.confirm["answer"] == "stop_recorded"
    (agent,) = agents
    assert agent.connects == 2
    assert [frame[0] for frame in agent.sent] == [MessageType.OPERATION_STOP]


def test_relay_message_unconfirmed_on_no_outcome_in_time() -> None:
    # on_send=None → the hub never answers → the bounded wait expires.
    outcome = asyncio.run(_relay(_factory(on_send=None)).relay_message("x", "hi"))

    assert outcome.status == UNCONFIRMED
    assert "no delivery outcome" in outcome.detail


def test_relay_message_ignores_a_receipt_for_another_operator() -> None:
    # A delivery receipt whose target is not this operator falls through the
    # collect guard, so no outcome settles and the bounded wait expires.
    outcome = asyncio.run(_relay(_factory(on_send=_foreign_receipt)).relay_message("x", "hi"))

    assert outcome.status == UNCONFIRMED
    assert "no delivery outcome" in outcome.detail


def test_relay_task_reports_accepted() -> None:
    factory = _factory(on_task=_confirm_task)
    outcome = asyncio.run(
        _relay(factory).relay_task("T-100", "Ship the release", depends_on=["T-1", "T-2"])
    )

    assert outcome.status == ACCEPTED
    assert outcome.ok is True
    agent = factory.holder["agent"]
    assert agent.sent == [
        ("post_task", "T-100", "Ship the release", {"depends_on": ("T-1", "T-2")})
    ]
    assert agent.running is False  # torn down


def test_relay_task_reports_denied_on_acl_error() -> None:
    outcome = asyncio.run(_relay(_factory(on_task=_deny_task)).relay_task("T-1", "title"))

    assert outcome.status == DENIED
    assert outcome.ok is False
    assert "team-b" in outcome.detail


def test_relay_task_reports_rejected_on_blackboard_error() -> None:
    outcome = asyncio.run(_relay(_factory(on_task=_reject_task)).relay_task("T-1", "title"))

    assert outcome.status == REJECTED
    assert outcome.ok is False
    assert "title is required" in outcome.detail


def test_relay_task_unconfirmed_on_no_outcome_in_time() -> None:
    outcome = asyncio.run(_relay(_factory(on_task=None)).relay_task("T-1", "title"))

    assert outcome.status == UNCONFIRMED
    assert "task declaration" in outcome.detail


def test_relay_task_ignores_an_error_for_another_operator() -> None:
    # A hub error addressed to a different operator is not this relay's denial;
    # the collect guard falls through and the outcome stays unconfirmed.
    outcome = asyncio.run(_relay(_factory(on_task=_foreign_task_error)).relay_task("T-1", "title"))

    assert outcome.status == UNCONFIRMED
    assert "task declaration" in outcome.detail


def test_relay_task_update_status_reports_accepted() -> None:
    factory = _factory(on_task=_confirm_task)
    outcome = asyncio.run(_relay(factory).relay_task_update("T-9", status="done"))

    assert outcome.status == ACCEPTED
    assert outcome.ok is True
    agent = factory.holder["agent"]
    assert agent.sent == [("update_ledger_task", "T-9", "done", {})]


def test_relay_task_update_note_reports_accepted() -> None:
    factory = _factory(on_task=_confirm_task)
    outcome = asyncio.run(_relay(factory).relay_task_update("T-9", note="halfway there"))

    assert outcome.status == ACCEPTED
    agent = factory.holder["agent"]
    assert agent.sent == [("post_progress", "T-9", "halfway there", {"kind": "note"})]


def test_relay_task_update_status_and_note_sends_both_and_waits_for_both() -> None:
    factory = _factory(on_task=_confirm_task)
    outcome = asyncio.run(
        _relay(factory).relay_task_update("T-9", status="blocked", note="waiting on CI")
    )

    assert outcome.status == ACCEPTED
    agent = factory.holder["agent"]
    assert agent.sent == [
        ("update_ledger_task", "T-9", "blocked", {}),
        ("post_progress", "T-9", "waiting on CI", {"kind": "note"}),
    ]


def test_relay_task_update_denied_on_acl_error() -> None:
    outcome = asyncio.run(
        _relay(_factory(on_task=_deny_task)).relay_task_update("T-1", status="done")
    )

    assert outcome.status == DENIED
    assert outcome.ok is False


def test_relay_task_update_unconfirmed_on_no_outcome_in_time() -> None:
    outcome = asyncio.run(_relay(_factory(on_task=None)).relay_task_update("T-1", status="done"))

    assert outcome.status == UNCONFIRMED
    assert "task update" in outcome.detail


def test_relay_task_update_ignores_an_error_for_another_operator() -> None:
    # Same guard on the update path: a foreign-addressed error is not collected.
    outcome = asyncio.run(
        _relay(_factory(on_task=_foreign_task_error)).relay_task_update("T-1", status="done")
    )

    assert outcome.status == UNCONFIRMED
    assert "task update" in outcome.detail


def test_rate_limiter_allows_up_to_the_budget_then_refuses() -> None:
    limiter = WriteRateLimiter(max_calls=3, window_seconds=60.0)

    assert [limiter.allow(now=0.0) for _ in range(3)] == [True, True, True]
    assert limiter.allow(now=1.0) is False


def test_rate_limiter_frees_slots_after_the_window() -> None:
    limiter = WriteRateLimiter(max_calls=2, window_seconds=10.0)

    assert limiter.allow(now=0.0) is True
    assert limiter.allow(now=1.0) is True
    assert limiter.allow(now=2.0) is False
    # The first two fall outside a 10s window measured from t=12.
    assert limiter.allow(now=12.0) is True


def test_rate_limiter_refused_call_consumes_no_slot() -> None:
    limiter = WriteRateLimiter(max_calls=1, window_seconds=100.0)

    assert limiter.allow(now=0.0) is True
    assert limiter.allow(now=1.0) is False
    assert limiter.allow(now=2.0) is False
    # After the window clears, exactly one slot is available again.
    assert limiter.allow(now=101.0) is True


@pytest.mark.parametrize("max_calls", [0, -5])
def test_rate_limiter_floors_max_calls_at_one(max_calls: int) -> None:
    limiter = WriteRateLimiter(max_calls=max_calls, window_seconds=10.0)

    assert limiter.allow(now=0.0) is True
    assert limiter.allow(now=0.0) is False


def test_rate_limiter_coerces_non_finite_configuration(pytestconfig: pytest.Config) -> None:
    with invalid_arguments(pytestconfig, "dashboard_operator", "max_calls"):
        limiter = WriteRateLimiter(
            max_calls=cast(int, float("inf")),
            window_seconds=float("nan"),
        )

    assert limiter.allow(now=0.0) is True
    assert limiter.allow(now=0.0) is False
