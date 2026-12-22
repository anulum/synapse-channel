# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — outbound bounded streaming-response helpers
"""Outbound streaming-response helpers for the reusable client.

A worker or long-running task sends an incremental reply as a bounded stream:
one ``open`` frame, ordered ``chunk`` frames, and a terminal ``done`` (or
``abort``) frame, each carried as a chat envelope tagged with the stream id.
:meth:`AgentStreamMixin.stream_reply` enforces the configured
:class:`~synapse_channel.core.streaming.StreamBounds` count, byte and monotonic
``ttl_seconds`` ceilings, interrupts stalled async sources at the deadline,
runs owned upstream cancellation and iterator close within
``cancel_join_seconds``, emits a caller-safe terminal ``abort`` frame after
``open`` when a stream fails or is cancelled, and records a
:class:`~synapse_channel.core.streaming.StreamOutcome` distinguishing
``"completed"``, ``"aborted"`` and ``"unknown_stop"``.

These chat frames can be journalled; no final task result or release receipt is
automatically created by this helper.
"""

from __future__ import annotations

import asyncio
import inspect
import secrets
import time
from collections.abc import AsyncIterable, AsyncIterator, Awaitable, Callable, Iterable, Iterator
from dataclasses import dataclass

from synapse_channel.client.agent_outbound_types import _OutboundAgent
from synapse_channel.core.protocol import MessageType
from synapse_channel.core.streaming import (
    StreamBounds,
    StreamError,
    StreamFrame,
    StreamOutcome,
    StreamProducer,
    StreamStatus,
    encode_stream_frame,
)

__all__ = ["AgentStreamMixin"]


async def _await_ok(pending: Awaitable[object]) -> bool:
    """Await ``pending`` and report whether it completed without raising."""
    try:
        await pending
    except Exception:
        return False
    return True


async def _run_bounded(pending: Awaitable[object], *, timeout: float) -> bool:
    """Run an awaitable up to ``timeout`` seconds without blocking past the bound."""
    task = asyncio.create_task(_await_ok(pending))
    _done, still_pending = await asyncio.wait({task}, timeout=timeout)
    if still_pending:
        task.cancel()
        return False
    return task.result()


async def _close_iterator(source_iter: object, *, join_seconds: float) -> bool:
    """Close an owned async or sync iterator within ``join_seconds``."""
    aclose: Callable[[], Awaitable[object]] | None = getattr(source_iter, "aclose", None)
    if callable(aclose):
        return await _run_bounded(aclose(), timeout=join_seconds)
    close = getattr(source_iter, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            return False
    return True


async def _run_cancel(cancel: Callable[[], object] | None, *, join_seconds: float) -> bool:
    """Invoke an optional upstream cancel hook within ``join_seconds``."""
    if cancel is None:
        return True
    try:
        result = cancel()
    except Exception:
        return False
    if inspect.isawaitable(result):
        return await _run_bounded(result, timeout=join_seconds)
    return True


async def _stop_upstream(
    source_iter: object,
    *,
    cancel: Callable[[], object] | None,
    join_seconds: float,
) -> bool:
    """Run upstream cancellation and iterator close, returning whether both succeeded."""
    cancelled = await _run_cancel(cancel, join_seconds=join_seconds)
    closed = await _close_iterator(source_iter, join_seconds=join_seconds)
    return cancelled and closed


def _record_outcome(
    outcome: StreamOutcome,
    on_outcome: Callable[[StreamOutcome], None] | None,
) -> StreamOutcome:
    """Forward ``outcome`` to an optional observer and return it."""
    if on_outcome is not None:
        on_outcome(outcome)
    return outcome


async def _next_async_chunk(
    iterator: AsyncIterator[str], producer: StreamProducer
) -> tuple[bool, str]:
    """Pull one async chunk under the remaining monotonic ``ttl_seconds`` deadline."""
    producer.check_deadline()
    try:
        text = await asyncio.wait_for(anext(iterator), timeout=producer.remaining_seconds())
    except StopAsyncIteration:
        return False, ""
    except TimeoutError as exc:
        msg = f"stream exceeded ttl_seconds {producer.bounds.ttl_seconds}"
        raise StreamError(msg, reason_code="ttl_exceeded") from exc
    return True, text


@dataclass
class _OutboundRun:
    """Mutable send state for one outbound stream execution."""

    agent: _OutboundAgent
    producer: StreamProducer
    target: str
    channel: str
    open_sent: bool = False
    chunks_sent: int = 0
    bytes_sent: int = 0

    async def send_open(self) -> None:
        """Emit the opening frame and mark the wire stream open."""
        await _emit_frame(
            self.agent, self.producer.open(), target=self.target, channel=self.channel
        )
        self.open_sent = True

    async def send_chunk(self, text: str) -> None:
        """Validate and emit one chunk frame, then advance confirmed counters."""
        frame = self.producer.chunk(text)
        await _emit_frame(self.agent, frame, target=self.target, channel=self.channel)
        self.chunks_sent += 1
        self.bytes_sent += len(text.encode("utf-8"))

    async def send_done(self) -> None:
        """Validate deadline and emit the terminal ``done`` frame."""
        await _emit_frame(
            self.agent, self.producer.done(), target=self.target, channel=self.channel
        )

    async def drain_sync(self, iterator: Iterator[str]) -> None:
        """Drain a synchronous chunk iterator while checking the stream deadline."""
        while True:
            self.producer.check_deadline()
            try:
                text = next(iterator)
            except StopIteration:
                return
            await self.send_chunk(text)

    async def drain_async(self, iterator: AsyncIterator[str]) -> None:
        """Drain an asynchronous chunk iterator with per-pull deadline interruption."""
        while True:
            has_item, text = await _next_async_chunk(iterator, self.producer)
            if not has_item:
                return
            await self.send_chunk(text)

    async def try_emit_abort(self, reason: str) -> bool:
        """Send a bounded best-effort terminal ``abort`` frame when open and unclosed."""
        if not self.open_sent or self.producer.closed:
            return False
        frame = self.producer.abort(reason)
        return await _run_bounded(
            _emit_frame(self.agent, frame, target=self.target, channel=self.channel),
            timeout=self.producer.bounds.cancel_join_seconds,
        )

    async def abort(
        self,
        source_iter: object,
        *,
        reason: str,
        cancel: Callable[[], object] | None,
        on_outcome: Callable[[StreamOutcome], None] | None,
    ) -> StreamOutcome:
        """Stop owned upstream work, emit best-effort abort and record the outcome."""
        upstream_stopped = await _stop_upstream(
            source_iter,
            cancel=cancel,
            join_seconds=self.producer.bounds.cancel_join_seconds,
        )
        abort_sent = await self.try_emit_abort(reason)
        status: StreamStatus = "aborted" if (abort_sent and upstream_stopped) else "unknown_stop"
        return _record_outcome(
            StreamOutcome(
                stream_id=self.producer.stream_id,
                status=status,
                chunks_sent=self.chunks_sent,
                bytes_sent=self.bytes_sent,
                abort_sent=abort_sent,
                upstream_stopped=upstream_stopped,
                abort_reason=reason,
            ),
            on_outcome,
        )


def _format_stream_failure(exc: StreamError, run: _OutboundRun, outcome: StreamOutcome) -> str:
    """Append truthful teardown or abort-delivery caveats to a stream refusal."""
    detail = str(exc)
    if not outcome.upstream_stopped:
        detail = (
            f"{detail}; upstream teardown exceeded or failed within "
            f"cancel_join_seconds {run.producer.bounds.cancel_join_seconds}"
        )
    if run.open_sent and not outcome.abort_sent:
        detail = f"{detail}; terminal abort frame was not confirmed sent"
    return detail


async def _finalise_completed(
    run: _OutboundRun,
    source_iter: object,
    *,
    on_outcome: Callable[[StreamOutcome], None] | None,
) -> str:
    """Close an exhausted source after ``done`` and record the final outcome."""
    sid = run.producer.stream_id
    join_seconds = run.producer.bounds.cancel_join_seconds
    upstream_stopped = await _close_iterator(source_iter, join_seconds=join_seconds)
    status: StreamStatus = "completed" if upstream_stopped else "unknown_stop"
    outcome = _record_outcome(
        StreamOutcome(
            stream_id=sid,
            status=status,
            chunks_sent=run.chunks_sent,
            bytes_sent=run.bytes_sent,
            abort_sent=False,
            upstream_stopped=upstream_stopped,
            abort_reason="",
        ),
        on_outcome,
    )
    if not upstream_stopped:
        msg = f"stream upstream close exceeded or failed within cancel_join_seconds {join_seconds}"
        raise StreamError(msg, reason_code="teardown_failed", outcome=outcome)
    return sid


async def _drive_stream(
    run: _OutboundRun,
    source_iter: object,
    drain: Callable[[], Awaitable[None]],
    *,
    cancel: Callable[[], object] | None,
    on_outcome: Callable[[StreamOutcome], None] | None,
) -> str:
    """Drive open, chunk drain, done and bounded teardown for one stream run."""
    try:
        await run.send_open()
        await drain()
        await run.send_done()
    except StreamError as exc:
        outcome = await run.abort(
            source_iter,
            reason=exc.reason_code,
            cancel=cancel,
            on_outcome=on_outcome,
        )
        detail = _format_stream_failure(exc, run, outcome)
        raise StreamError(detail, reason_code=exc.reason_code, outcome=outcome) from exc
    except asyncio.CancelledError:
        await run.abort(
            source_iter,
            reason="cancelled",
            cancel=cancel,
            on_outcome=on_outcome,
        )
        raise
    except Exception as exc:
        outcome = await run.abort(
            source_iter,
            reason="upstream_error",
            cancel=cancel,
            on_outcome=on_outcome,
        )
        exc.add_note(f"stream_outcome={outcome.status}")
        raise
    return await _finalise_completed(run, source_iter, on_outcome=on_outcome)


class AgentStreamMixin:
    """Send a bounded streaming response as ordered, chat-carried frames."""

    async def stream_reply(
        self: _OutboundAgent,
        chunks: Iterable[str] | AsyncIterable[str],
        *,
        target: str = "all",
        stream_id: str = "",
        bounds: StreamBounds | None = None,
        channel: str = "",
        cancel: Callable[[], object] | None = None,
        clock: Callable[[], float] = time.monotonic,
        on_outcome: Callable[[StreamOutcome], None] | None = None,
    ) -> str:
        """Emit a bounded ``open``/``chunk``…/``done`` stream over the chat path.

        Parameters
        ----------
        chunks : Iterable[str] | AsyncIterable[str]
            Ordered body chunks to stream. Stalled async sources are interrupted
            at ``bounds.ttl_seconds``; owned sync or async iterators are closed
            within ``bounds.cancel_join_seconds``.
        target : str, default="all"
            Recipient agent name, or ``"all"``. Defaults to ``"all"``.
        stream_id : str, default=""
            Stream id to use; a random url-safe id is generated when empty.
        bounds : StreamBounds | None, default=None
            Count, byte, monotonic lifetime and teardown join ceilings; defaults
            apply when omitted.
        channel : str, default=""
            Private channel to scope the stream to its members.
        cancel : Callable[[], object] | None, default=None
            Optional sync or async upstream cancellation hook invoked on bound
            overflow, deadline expiry, task cancellation or upstream error.
        clock : Callable[[], float], default=time.monotonic
            Monotonic clock used to measure ``ttl_seconds``. Defaults to
            :func:`time.monotonic`.
        on_outcome : Callable[[StreamOutcome], None] | None, default=None
            Optional observer receiving the terminal :class:`StreamOutcome` on
            completion, abort, cancellation or unknown stop.

        Returns
        -------
        str
            The stream id every frame was tagged with.

        Raises
        ------
        synapse_channel.core.streaming.StreamError
            If a chunk or completion violates the configured ceilings, exceeds
            ``ttl_seconds``, or if post-completion iterator close fails within
            ``cancel_join_seconds``. ``error.outcome`` records whether upstream
            teardown and terminal ``abort`` delivery succeeded (``"aborted"``)
            or remain unconfirmed (``"unknown_stop"``). Final task results and
            release receipts remain separate caller actions.
        """
        sid = stream_id.strip() or secrets.token_urlsafe(12)
        producer = StreamProducer(sid, bounds=bounds, clock=clock)
        run = _OutboundRun(self, producer, target, channel)
        if isinstance(chunks, AsyncIterable):
            async_iter = aiter(chunks)
            return await _drive_stream(
                run,
                async_iter,
                lambda: run.drain_async(async_iter),
                cancel=cancel,
                on_outcome=on_outcome,
            )
        sync_iter = iter(chunks)
        return await _drive_stream(
            run,
            sync_iter,
            lambda: run.drain_sync(sync_iter),
            cancel=cancel,
            on_outcome=on_outcome,
        )


async def _emit_frame(
    agent: _OutboundAgent, frame: StreamFrame, *, target: str, channel: str
) -> None:
    """Send one stream frame as a chat envelope carrying the frame fields."""
    if agent.connection is None:
        msg = "stream cannot send while agent is disconnected"
        raise StreamError(msg, reason_code="transport_disconnected")
    extra: dict[str, object] = dict(encode_stream_frame(frame))
    if channel:
        extra["channel"] = channel
    await agent.send_message(MessageType.CHAT, target=target, payload=frame.text, **extra)
