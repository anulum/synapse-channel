# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — bound outbound socket writes and isolate stalled consumers
"""Bound writes so one unread transport cannot freeze hub fan-out."""

from __future__ import annotations

import asyncio
import weakref
from collections import deque
from contextlib import suppress
from typing import Any

from synapse_channel.core.finite_numbers import finite_number

DEFAULT_SEND_TIMEOUT = 5.0
"""Maximum seconds to wait for one outbound write to drain."""
DEFAULT_CLOSE_TIMEOUT = 1.0
"""Maximum graceful close wait before aborting a stalled transport."""
DEFAULT_RECEIPT_TIMEOUT = 10.0
"""Seconds a sender waits for the receipt of its message by default.

The hub writes a receipt after it has tried the recipients of the message. One that
stopped reading holds that for the write deadline and the close deadline together. A
sender that waits for less calls the delivery unknown before the hub has answered,
and the hub still holds its name when it connects again.
"""
DEFAULT_REPLAY_BUDGET_FACTOR = 10
"""Write deadlines one replay may consume, including frames that arrive during it.

A healthy replay runs longer than a single write and still finishes inside this
budget. A reader that stays just under the per-frame deadline would otherwise
hold every broadcast for the whole mailbox window: 1,000 frames at the default
write deadline is about 83 minutes.
"""
DEFAULT_HELD_FRAME_CAP = 1000
"""Frames that may wait behind the replay already being written.

This matches the mailbox replay scan. One further frame closes the reader.
"""


class OutboundFrameDeferred(Exception):
    """A fan-out frame stays queued behind this socket's replay.

    Fan-out stops waiting after one write deadline, so one replay cannot hold
    every other socket. The frame is not dropped: the replay writes it after
    the backlog, in order, and it still counts against the queue cap. No write
    has happened when this is raised, so the caller must not record delivery.
    """


def _retrieve_outcome(future: asyncio.Future[None]) -> None:
    """Consume the outcome of a frame no caller waits for any more."""
    if not future.cancelled():
        future.exception()


def _withdraw(future: asyncio.Future[None]) -> None:
    """Cancel a pending write or collect a failure that beat caller cancellation."""
    if not future.cancel():
        _retrieve_outcome(future)


class OutboundSender:
    """Own finite write and close deadlines without persistent background tasks.

    The constructor validates both finite deadlines before any write can start.

    Parameters
    ----------
    send_timeout : float, default=DEFAULT_SEND_TIMEOUT
        Positive finite write deadline, in seconds.
    close_timeout : float, default=DEFAULT_CLOSE_TIMEOUT
        Positive finite graceful close deadline, in seconds.
    held_frame_cap : int, default=DEFAULT_HELD_FRAME_CAP
        Most frames held for one connection while its replay drains; at least
        1.
    replay_budget : float | None, default=None
        Seconds a whole replay may take; ``None`` uses a multiple of
        ``send_timeout``.

    Raises
    ------
    ValueError
        If ``send_timeout`` or ``close_timeout`` is not finite and positive,
        ``held_frame_cap`` is not a positive integer, or the replay budget
        (``replay_budget``, or its default derived from ``send_timeout``) is
        not finite and positive.
    """

    def __init__(
        self,
        *,
        send_timeout: float = DEFAULT_SEND_TIMEOUT,
        close_timeout: float = DEFAULT_CLOSE_TIMEOUT,
        held_frame_cap: int = DEFAULT_HELD_FRAME_CAP,
        replay_budget: float | None = None,
    ) -> None:
        for value in (send_timeout, close_timeout):
            if finite_number(value) is None or value <= 0:
                raise ValueError("outbound deadlines must be positive and finite")
        if isinstance(held_frame_cap, bool) or held_frame_cap < 1:
            raise ValueError("replay queue cap must be a positive integer")
        budget = (
            send_timeout * DEFAULT_REPLAY_BUDGET_FACTOR if replay_budget is None else replay_budget
        )
        if finite_number(budget) is None or budget <= 0:
            raise ValueError("replay budget must be positive and finite")
        self.send_timeout = send_timeout
        self.close_timeout = close_timeout
        self.replay_budget = budget
        self.held_frame_cap = held_frame_cap
        self._replay_holds: weakref.WeakKeyDictionary[
            Any, deque[tuple[str, asyncio.Future[None]]]
        ] = weakref.WeakKeyDictionary()
        self._replay_deadlines: weakref.WeakKeyDictionary[Any, float] = weakref.WeakKeyDictionary()

    @staticmethod
    def _abort(websocket: Any) -> None:
        """Abort an available transport so pending drain operations can finish."""
        transport = getattr(websocket, "transport", None)
        if transport is not None:
            with suppress(Exception):
                transport.abort()

    async def send(self, websocket: Any, raw: str, *, fanout: bool = False) -> None:
        """Write one frame, or wait until a replay on this socket writes it.

        A direct write that does not drain within ``send_timeout`` closes the
        socket with 1013, then aborts the transport and drains the write task.
        A frame queued behind a replay waits for that replay, and no longer
        than the replay budget. Fan-out waits at most one write deadline, so
        one replay cannot hold every other socket: past it the frame stays
        queued and :class:`OutboundFrameDeferred` is raised. A queue past the
        cap closes the reader with 1013. Caller cancellation withdraws a queued
        frame and aborts an unfinished direct write. Transport errors propagate
        to callers, which must not count them as delivery.
        """
        hold = self._replay_holds.get(websocket)
        if hold is not None:
            if self._queue_full(hold):
                await self._expire_replay(websocket, hold)
                raise TimeoutError("outbound replay queue is full")
            future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            hold.append((raw, future))
            if fanout:
                await self._await_fanout(websocket, hold, future)
                return
            try:
                await self._await_held(websocket, hold, future)
            finally:
                _withdraw(future)
            return
        await self._write(websocket, raw)

    async def send_backlog(self, websocket: Any, raws: list[str]) -> None:
        """Write a replay backlog, then any live frames that arrived during it.

        Live ``send`` calls for this socket wait until every backlog frame has
        been written. If a backlog write fails, those waiting frames are not
        written, so a later sequence cannot pass a gap.

        Parameters
        ----------
        websocket : Any
            Socket that receives the backlog.
        raws : list[str]
            Encoded frames in journal order.

        Raises
        ------
        TimeoutError
            If one backlog write does not drain within ``send_timeout``, or the
            replay's own budget is spent. Each write stays bounded, and the
            whole replay may not outlast ``replay_budget``. Frames still
            waiting are failed and are not written.
        """
        if not raws:
            return
        active = self._replay_holds.get(websocket)
        if active is not None:
            await self._enqueue_backlog(websocket, active, raws)
            return
        held: deque[tuple[str, asyncio.Future[None]]] = deque()
        self._replay_holds[websocket] = held
        self._replay_deadlines[websocket] = asyncio.get_running_loop().time() + self.replay_budget
        try:
            for raw in raws:
                await self._refuse_expired(websocket, held)
                await self._write(websocket, raw)
            await self._flush_held(websocket, held)
        finally:
            self._replay_holds.pop(websocket, None)
            self._replay_deadlines.pop(websocket, None)
            self._fail_held(held)

    def _queue_full(self, held: deque[tuple[str, asyncio.Future[None]]]) -> bool:
        """Reclaim withdrawn slots at the cap without moving live frames out of order."""
        if len(held) < self.held_frame_cap:
            return False
        live = [entry for entry in held if not entry[1].cancelled()]
        held.clear()
        held.extend(live)
        return len(held) >= self.held_frame_cap

    async def _enqueue_backlog(
        self,
        websocket: Any,
        held: deque[tuple[str, asyncio.Future[None]]],
        raws: list[str],
    ) -> None:
        """Queue another backlog behind the one already writing to ``websocket``."""
        loop = asyncio.get_running_loop()
        futures: list[asyncio.Future[None]] = []
        try:
            for raw in raws:
                await self._refuse_expired(websocket, held)
                if self._queue_full(held):
                    await self._expire_replay(websocket, held)
                    raise TimeoutError("outbound replay queue is full")
                future: asyncio.Future[None] = loop.create_future()
                held.append((raw, future))
                futures.append(future)
            for future in futures:
                await self._await_held(websocket, held, future)
        finally:
            for future in futures:
                _withdraw(future)

    async def _flush_held(
        self, websocket: Any, held: deque[tuple[str, asyncio.Future[None]]]
    ) -> None:
        """Write queued frames whose callers are still waiting."""
        while True:
            if not held:
                return
            await self._refuse_expired(websocket, held)
            raw, future = held.popleft()
            if future.cancelled() or future.done():
                continue
            try:
                await self._write(websocket, raw)
            except BaseException as exc:
                self._fail_inflight(future, exc)
                raise
            if not future.done():
                future.set_result(None)

    async def _await_held(
        self,
        websocket: Any,
        held: deque[tuple[str, asyncio.Future[None]]],
        future: asyncio.Future[None],
    ) -> None:
        """Wait until replay writes this frame, fails it, or spends its budget.

        The wait does not depend on whether the frame is still queued: the
        replay pops a frame before it writes it, and a frame whose replay has
        ended is already written or failed. A healthy backlog may take longer
        than one write deadline. It may not take longer than the replay budget.
        Past that budget the reader is closed with 1013 and every frame still
        waiting fails.
        """
        if not future.done():
            await asyncio.wait({future}, timeout=self._remaining(websocket))
        if future.done():
            await future
            return
        await self._expire_replay(websocket, held)
        raise TimeoutError("outbound replay budget")

    async def _await_fanout(
        self,
        websocket: Any,
        held: deque[tuple[str, asyncio.Future[None]]],
        future: asyncio.Future[None],
    ) -> None:
        """Wait one write deadline for a fan-out frame queued behind a replay.

        A frame written in time returns. A frame still queued stays queued and
        raises :class:`OutboundFrameDeferred`, unless the replay budget is
        spent, which closes the reader with 1013 as for any other waiter.
        """
        try:
            await asyncio.wait({future}, timeout=min(self.send_timeout, self._remaining(websocket)))
        except BaseException:
            _withdraw(future)
            raise
        if future.done():
            await future
            return
        if self._over_budget(websocket):
            await self._expire_replay(websocket, held)
            raise TimeoutError("outbound replay budget")
        future.add_done_callback(_retrieve_outcome)
        raise OutboundFrameDeferred("frame queued behind this socket's replay")

    def _remaining(self, websocket: Any) -> float:
        """Seconds left in this socket's replay budget, or 0 with no replay."""
        deadline = self._replay_deadlines.get(websocket)
        if deadline is None:
            return 0.0
        return max(0.0, deadline - asyncio.get_running_loop().time())

    def _over_budget(self, websocket: Any) -> bool:
        """Report whether this socket's replay budget is already spent."""
        return self._remaining(websocket) <= 0.0

    async def _refuse_expired(
        self, websocket: Any, held: deque[tuple[str, asyncio.Future[None]]]
    ) -> None:
        """Close a reader whose replay budget is spent or whose hold was dropped."""
        if websocket in self._replay_holds and not self._over_budget(websocket):
            return
        await self._expire_replay(websocket, held)
        raise TimeoutError("outbound replay budget")

    async def _expire_replay(
        self, websocket: Any, held: deque[tuple[str, asyncio.Future[None]]]
    ) -> None:
        """Fail every frame still waiting and close the slow reader with 1013."""
        if self._replay_holds.get(websocket) is held:
            self._replay_holds.pop(websocket, None)
            self._replay_deadlines.pop(websocket, None)
        self._fail_held(held)
        await self._close_for_replay(websocket)

    async def _close_for_replay(self, websocket: Any) -> None:
        """Close a reader that spent its replay budget or filled its queue."""
        with suppress(Exception):
            await asyncio.wait_for(
                websocket.close(code=1013, reason="outbound replay budget"),
                timeout=self.close_timeout,
            )
        self._abort(websocket)

    def _fail_inflight(self, future: asyncio.Future[None], exc: BaseException) -> None:
        """Fail one popped frame when its write does not finish."""
        if future.done():
            return
        if isinstance(exc, Exception):
            future.set_exception(exc)
            return
        future.set_exception(
            ConnectionError("mailbox replay stopped before this frame was written")
        )

    def _fail_held(self, held: deque[tuple[str, asyncio.Future[None]]]) -> None:
        """Fail every live frame still waiting after the backlog stops."""
        reason = ConnectionError("mailbox replay stopped before this frame was written")
        for _, future in held:
            if not future.done():
                future.set_exception(reason)
        held.clear()

    async def _write(self, websocket: Any, raw: str) -> None:
        """Write one frame or close a stalled peer with code 1013."""
        operation = asyncio.create_task(websocket.send(raw))
        try:
            completed, _ = await asyncio.wait({operation}, timeout=self.send_timeout)
            if completed:
                await operation
                return
            with suppress(Exception):
                await asyncio.wait_for(
                    websocket.close(code=1013, reason="outbound delivery timeout"),
                    timeout=self.close_timeout,
                )
            self._abort(websocket)
            raise TimeoutError("outbound delivery timeout")
        finally:
            if not operation.done():
                self._abort(websocket)
                operation.cancel()
            await asyncio.gather(operation, return_exceptions=True)
