# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — a replay must not hold every broadcast
"""One slow replay has a budget, a queue cap, and does not stall fan-out."""

from __future__ import annotations

import asyncio
import gc
import json
from collections import deque

import pytest

from hang_guard import HANG_GUARD_SECONDS, HUB_ANSWER_SECONDS
from synapse_channel.core.hub_broadcast import HubBroadcaster
from synapse_channel.core.hub_clients import HubClientRegistry
from synapse_channel.core.hub_relay import RelayMirror
from synapse_channel.core.outbound_send import OutboundSender
from synapse_channel.core.protocol import system_message

_HELD_CAP = 1000
_WRITE_SECONDS = HUB_ANSWER_SECONDS / 2
"""How long one write may take; a slow reader takes a tenth of it for each frame."""


class _PacedSocket:
    """Each write takes a fixed delay and records a close."""

    def __init__(self, delay: float) -> None:
        self.delay = delay
        self.sent: list[str] = []
        self.closed: list[int] = []
        self.started = asyncio.Event()

    async def send(self, raw: str) -> None:
        """Sleep, then keep the frame."""
        self.started.set()
        await asyncio.sleep(self.delay)
        self.sent.append(raw)

    async def close(self, code: int, reason: str) -> None:
        """Record a close code. ``reason`` is accepted and ignored."""
        del reason
        self.closed.append(code)


class _HoldingSocket:
    """The first write waits, so later frames can queue behind it."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.closed: list[int] = []
        self.held = asyncio.Event()
        self.release = asyncio.Event()

    async def send(self, raw: str) -> None:
        """Record the frame and block the first write."""
        self.sent.append(raw)
        if len(self.sent) == 1:
            self.held.set()
            await self.release.wait()

    async def close(self, code: int, reason: str) -> None:
        """Record a close code. ``reason`` is accepted and ignored."""
        del reason
        self.closed.append(code)


class _FastSocket:
    """Record frames with no delay."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send(self, raw: str) -> None:
        """Keep the frame."""
        self.sent.append(raw)


def _broadcaster(clients: HubClientRegistry) -> HubBroadcaster:
    return HubBroadcaster(
        clients,
        RelayMirror(None, 8),
        system=lambda payload, **extra: system_message(payload, hub_id="syn-test", **extra),
        online_agents=list,
    )


async def test_a_broadcast_does_not_wait_out_a_slow_replay() -> None:
    """Fan-out returns while a slow replay on one socket is still writing."""
    clients = HubClientRegistry(
        max_clients=8,
        max_unauth_clients=None,
        max_connections_per_host=None,
        takeover_cooldown=0.0,
        clock=lambda: 0.0,
    )
    slow = _PacedSocket(_WRITE_SECONDS / 10)
    fast = _FastSocket()
    clients.connected_clients.update({slow, fast})
    broadcaster = _broadcaster(clients)
    # The whole replay takes four times as long as one write may take.
    broadcaster._sender = OutboundSender(send_timeout=_WRITE_SECONDS, close_timeout=0.05)
    backlog = asyncio.create_task(
        broadcaster._sender.send_backlog(slow, [f"r{index}" for index in range(40)])
    )
    await slow.started.wait()
    try:
        await broadcaster.broadcast({"type": "chat", "sender": "A", "payload": "now"})
        assert not backlog.done()
        assert json.dumps({"type": "chat", "sender": "A", "payload": "now"}) in fast.sent
    finally:
        backlog.cancel()
        await asyncio.gather(backlog, return_exceptions=True)


async def test_a_slow_replay_closes_when_its_budget_is_spent() -> None:
    """Frames that each meet the write deadline still end the replay at its budget."""
    sender = OutboundSender(send_timeout=0.05, close_timeout=0.02)
    socket = _PacedSocket(0.04)
    frames = [f"f{index}" for index in range(16)]
    try:
        await sender.send_backlog(socket, frames)
    except TimeoutError:
        assert 1013 in socket.closed
        return
    raise AssertionError("the slow replay was written in full")


async def test_a_replay_queue_past_the_cap_closes_the_reader() -> None:
    """One more frame than the queue allows closes the reader."""
    sender = OutboundSender(send_timeout=HANG_GUARD_SECONDS, close_timeout=0.05)
    socket = _HoldingSocket()
    backlog = asyncio.create_task(sender.send_backlog(socket, ["backlog"]))
    await socket.held.wait()
    queued = [asyncio.create_task(sender.send(socket, f"q{index}")) for index in range(_HELD_CAP)]
    for _ in range(50):
        hold = sender._replay_holds.get(socket)
        if hold is not None and len(hold) >= _HELD_CAP:
            assert isinstance(hold, deque)
            break
        await asyncio.sleep(0)
    else:
        raise AssertionError("the replay queue did not fill")
    try:
        await asyncio.wait_for(sender.send(socket, "overflow"), timeout=0.3)
    except TimeoutError as exc:
        assert "queue is full" in str(exc)
        assert 1013 in socket.closed
    else:
        raise AssertionError("the overflow frame was accepted")
    finally:
        socket.release.set()
        backlog.cancel()
        for task in queued:
            task.cancel()
        await asyncio.gather(backlog, *queued, return_exceptions=True)


@pytest.mark.parametrize("cap", [True, 0, -1])
def test_a_replay_queue_cap_must_be_a_positive_integer(cap: int) -> None:
    """A boolean or a non-positive cap is refused."""
    with pytest.raises(ValueError, match="positive integer"):
        OutboundSender(held_frame_cap=cap)


def test_a_replay_budget_must_be_positive_and_finite() -> None:
    """A non-positive budget is refused before any write."""
    with pytest.raises(ValueError, match="positive and finite"):
        OutboundSender(replay_budget=0)


async def test_a_second_backlog_past_the_cap_closes_the_reader() -> None:
    """A backlog queued behind a full replay closes the reader."""
    sender = OutboundSender(send_timeout=HANG_GUARD_SECONDS, close_timeout=0.05, held_frame_cap=1)
    socket = _HoldingSocket()
    first = asyncio.create_task(sender.send_backlog(socket, ["a"]))
    await socket.held.wait()
    try:
        with pytest.raises(TimeoutError, match="queue is full"):
            await sender.send_backlog(socket, ["b", "c"])
        assert 1013 in socket.closed
    finally:
        socket.release.set()
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)


async def test_a_waiter_closes_the_reader_when_the_budget_is_spent() -> None:
    """A live frame waiting on a slow write closes the reader at the budget."""
    sender = OutboundSender(send_timeout=0.3, close_timeout=0.05, replay_budget=0.1)
    socket = _PacedSocket(0.2)
    backlog = asyncio.create_task(sender.send_backlog(socket, ["a", "b"]))
    await socket.started.wait()
    try:
        with pytest.raises(TimeoutError, match="replay budget"):
            await sender.send(socket, "live")
        assert 1013 in socket.closed
    finally:
        backlog.cancel()
        await asyncio.gather(backlog, return_exceptions=True)


async def test_a_second_backlog_behind_a_replay_is_written_in_order() -> None:
    """A healthy backlog queued behind an active replay succeeds, frame by frame."""
    sender = OutboundSender(send_timeout=HANG_GUARD_SECONDS, close_timeout=0.05)
    socket = _PacedSocket(0.01)
    first = asyncio.create_task(sender.send_backlog(socket, ["a1", "a2", "a3"]))
    await socket.started.wait()
    await sender.send_backlog(socket, ["b1", "b2", "b3"])
    await first
    assert socket.sent == ["a1", "a2", "a3", "b1", "b2", "b3"]
    assert socket.closed == []


async def test_a_broadcast_behind_a_healthy_replay_is_written_after_it() -> None:
    """Fan-out stops waiting, but the frame is written after the replay, in order."""
    clients = HubClientRegistry(
        max_clients=8,
        max_unauth_clients=None,
        max_connections_per_host=None,
        takeover_cooldown=0.0,
        clock=lambda: 0.0,
    )
    slow = _PacedSocket(_WRITE_SECONDS / 10)
    clients.connected_clients.update({slow})
    broadcaster = _broadcaster(clients)
    broadcaster._sender = OutboundSender(send_timeout=_WRITE_SECONDS, close_timeout=0.05)
    replay = [f"m{index}" for index in range(30)]
    backlog = asyncio.create_task(broadcaster._sender.send_backlog(slow, replay))
    await slow.started.wait()
    live = {"type": "chat", "sender": "A", "payload": "live-event"}
    await broadcaster.broadcast(live)
    assert not backlog.done()
    await backlog
    assert slow.sent == [*replay, json.dumps(live)]
    assert slow.closed == []


async def test_a_fanout_frame_written_within_the_deadline_is_delivered() -> None:
    """A short replay writes the fan-out frame in time, so the send reports delivery."""
    sender = OutboundSender(send_timeout=HANG_GUARD_SECONDS, close_timeout=0.05)
    socket = _PacedSocket(0.02)
    backlog = asyncio.create_task(sender.send_backlog(socket, ["b0", "b1"]))
    await socket.started.wait()
    await sender.send(socket, "live", fanout=True)
    await backlog
    assert socket.sent == ["b0", "b1", "live"]
    assert socket.closed == []


def test_a_socket_without_a_replay_has_no_budget_left() -> None:
    """Outside a replay there is no budget to wait on."""
    assert OutboundSender()._remaining(_FastSocket()) == 0.0


async def test_a_frame_already_written_needs_no_wait() -> None:
    """A frame the replay finished before its waiter ran returns at once."""
    sender = OutboundSender()
    socket = _FastSocket()
    future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
    future.set_result(None)
    await sender._await_held(socket, deque(), future)
    assert future.done()


async def test_expiring_a_stale_hold_keeps_the_current_replay_registered() -> None:
    """Only the hold that is still registered is removed when a replay expires."""
    sender = OutboundSender(send_timeout=HANG_GUARD_SECONDS, close_timeout=0.05)
    socket = _HoldingSocket()
    backlog = asyncio.create_task(sender.send_backlog(socket, ["a"]))
    await socket.held.wait()
    try:
        current = sender._replay_holds[socket]
        await sender._expire_replay(socket, deque())
        assert sender._replay_holds.get(socket) is current
    finally:
        socket.release.set()
        backlog.cancel()
        await asyncio.gather(backlog, return_exceptions=True)


async def test_a_deferred_fanout_frame_stays_queued() -> None:
    """The fan-out caller is told the frame is deferred, not delivered."""
    from synapse_channel.core.outbound_send import OutboundFrameDeferred

    sender = OutboundSender(send_timeout=0.1, close_timeout=0.05)
    socket = _PacedSocket(0.08)
    replay = [f"b{index}" for index in range(4)]
    backlog = asyncio.create_task(sender.send_backlog(socket, replay))
    await socket.started.wait()
    try:
        with pytest.raises(OutboundFrameDeferred):
            await sender.send(socket, "live", fanout=True)
        assert "live" in [raw for raw, _future in sender._replay_holds[socket]]
        await backlog
        assert socket.sent == [*replay, "live"]
        assert socket.closed == []
    finally:
        await asyncio.gather(backlog, return_exceptions=True)


async def test_a_fanout_wait_past_the_replay_budget_closes_the_reader() -> None:
    """A fan-out frame does not outlive a spent replay budget."""
    sender = OutboundSender(send_timeout=0.3, close_timeout=0.05, replay_budget=0.1)
    socket = _PacedSocket(0.2)
    backlog = asyncio.create_task(sender.send_backlog(socket, ["a", "b"]))
    await socket.started.wait()
    try:
        with pytest.raises(TimeoutError, match="replay budget"):
            await sender.send(socket, "live", fanout=True)
        assert 1013 in socket.closed
    finally:
        backlog.cancel()
        await asyncio.gather(backlog, return_exceptions=True)


async def test_a_cancelled_fanout_wait_withdraws_its_frame() -> None:
    """A broadcaster cancelled while waiting leaves no runnable frame behind."""
    sender = OutboundSender(send_timeout=HANG_GUARD_SECONDS, close_timeout=0.05)
    socket = _HoldingSocket()
    backlog = asyncio.create_task(sender.send_backlog(socket, ["a"]))
    await socket.held.wait()
    waiter = asyncio.create_task(sender.send(socket, "live", fanout=True))
    for _ in range(50):
        if sender._replay_holds.get(socket):
            break
        await asyncio.sleep(0)
    queued = next(future for raw, future in sender._replay_holds[socket] if raw == "live")
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    assert queued.cancelled()
    socket.release.set()
    await backlog
    assert socket.sent == ["a"]


async def test_a_deferred_frame_that_fails_later_reports_no_unretrieved_error() -> None:
    """Nobody awaits a deferred frame any more, so its failure is consumed."""
    from synapse_channel.core.outbound_send import OutboundFrameDeferred

    loop = asyncio.get_running_loop()
    contexts: list[dict[str, object]] = []
    loop.set_exception_handler(lambda _loop, context: contexts.append(context))
    sender = OutboundSender(send_timeout=0.1, close_timeout=0.02, replay_budget=0.3)
    socket = _PacedSocket(0.08)
    backlog = asyncio.create_task(sender.send_backlog(socket, [f"b{index}" for index in range(10)]))
    await socket.started.wait()
    try:
        with pytest.raises(OutboundFrameDeferred):
            await sender.send(socket, "live", fanout=True)
        with pytest.raises(TimeoutError, match="replay budget"):
            await backlog
        assert 1013 in socket.closed
        assert "live" not in socket.sent
    finally:
        await asyncio.gather(backlog, return_exceptions=True)
        gc.collect()
        await asyncio.sleep(0)
        loop.set_exception_handler(None)
    assert not [context for context in contexts if "never retrieved" in str(context.get("message"))]


async def test_a_cancelled_frame_outcome_is_consumed_quietly() -> None:
    """The outcome reader accepts a frame that was cancelled."""
    from synapse_channel.core.outbound_send import _retrieve_outcome

    future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
    future.cancel()
    _retrieve_outcome(future)
    assert future.cancelled()
