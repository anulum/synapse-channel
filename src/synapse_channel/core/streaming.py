# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — bounded streaming response frames for incremental replies
"""A bounded streaming-response path for worker replies and long-running progress.

A single chat reply is fine for a short answer, but a long generation or a
long-running task wants to deliver its output incrementally. This module defines
that as an explicit, *bounded* sequence of frames carried over the existing
WebSocket message path — an ``open`` frame, ordered ``chunk`` frames, and a
terminal ``done`` or ``abort`` frame, all tagged with one stream id.

The bounds are the point. A stream declares a :class:`StreamBounds` ceiling
(integer chunk count, per-chunk bytes, total bytes, finite positive
``ttl_seconds`` and ``cancel_join_seconds``). :class:`StreamProducer` refuses
frames that exceed its ceilings or elapsed monotonic lifetime, while still
permitting a terminal ``abort`` frame after expiry. :class:`StreamConsumer`
checks parsed frames against its own configured limits, sequence and elapsed
monotonic lifetime, exposes :meth:`StreamConsumer.check_deadline` for stalled
open streams, and accepts a terminal ``abort`` frame after expiry so the abort
reason closes the stream cleanly. Bounds are not transmitted or negotiated by
the hub.

Retention is deliberately shallow: a stream is *transient* coordination, not
durable task state. The frames ride the chat path and are subject to the same
relay and journal retention as chat, so intermediate chunks can persist as chat
records. They are not automatically reassembled into replayed task state.
The caller separately records a final result and release receipt; streaming
does not create either. A future tranche may add a
non-journalled stream message type for fully ephemeral delivery.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal

from synapse_channel.core.errors import SynapseError

STREAM_FRAME_KIND = "stream"
"""Marker identifying a message payload as a stream frame."""

OPEN = "open"
"""Frame type opening a stream."""

CHUNK = "chunk"
"""Frame type carrying one ordered body chunk."""

DONE = "done"
"""Terminal frame type marking a complete stream."""

ABORT = "abort"
"""Terminal frame type marking a stream the producer gave up on."""

_FRAME_TYPES = frozenset({OPEN, CHUNK, DONE, ABORT})

StreamStatus = Literal["completed", "aborted", "unknown_stop"]
"""Terminal disposition status of an outbound bounded stream."""


@dataclass(frozen=True)
class StreamOutcome:
    """Recorded terminal disposition of an outbound bounded stream.

    Attributes
    ----------
    stream_id : str
        Stable identifier shared by every emitted frame of the stream.
    status : StreamStatus
        ``"completed"`` when ``done`` was sent and owned iterator close
        finished within ``cancel_join_seconds``; ``"aborted"`` when the stream
        stopped early, owned upstream cancellation and iterator close finished
        within ``cancel_join_seconds``, and the terminal ``abort`` frame was
        handed to the outbound transport; ``"unknown_stop"`` when owned
        upstream teardown timed out or raised, or when emitting the terminal
        frame failed so upstream stop or downstream abort delivery is
        unconfirmed.
    chunks_sent : int
        Number of ``chunk`` frames handed to the outbound transport.
    bytes_sent : int
        Cumulative UTF-8 byte length across sent ``chunk`` frames.
    abort_sent : bool
        Whether a terminal ``abort`` frame was handed to the transport.
    upstream_stopped : bool
        Whether owned upstream cancellation and iterator close finished within
        ``cancel_join_seconds`` without raising or timing out.
    abort_reason : str, default=""
        Caller-safe terminal abort reason token, or ``""`` when not aborted.
    """

    stream_id: str
    status: StreamStatus
    chunks_sent: int
    bytes_sent: int
    abort_sent: bool
    upstream_stopped: bool
    abort_reason: str = ""


class StreamError(SynapseError, ValueError):
    """Raised when a stream operation violates its declared bounds, lifetime or order.

    The constructor initialises a stream error with a caller-safe reason code
    and optional outcome.

    Parameters
    ----------
    message : str
        Human-readable refusal detail.
    reason_code : str, default="stream_error"
        Stable machine-readable reason code suitable for terminal abort frames.
    outcome : StreamOutcome | None, default=None
        Recorded terminal outcome when raised by an outbound stream driver.

    Attributes
    ----------
    code : str, default="stream"
        Stable classification of every stream failure; the specific refusal
        is carried by ``reason_code``.
    """

    code: str = "stream"

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = "stream_error",
        outcome: StreamOutcome | None = None,
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.outcome = outcome


def _validate_positive_int(name: str, value: object) -> None:
    """Reject booleans, non-integers and non-positive integer ceilings."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        msg = f"stream {name} must be a positive integer"
        raise StreamError(msg, reason_code="invalid_bounds")


def _validate_positive_duration(name: str, value: object) -> float:
    """Reject booleans, non-numeric values, non-finite values and non-positive durations."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        msg = f"stream {name} must be a finite positive duration"
        raise StreamError(msg, reason_code="invalid_bounds")
    try:
        seconds = float(value)
    except OverflowError as exc:
        msg = f"stream {name} must be a finite positive duration"
        raise StreamError(msg, reason_code="invalid_bounds") from exc
    if not math.isfinite(seconds) or seconds <= 0.0:
        msg = f"stream {name} must be a finite positive duration"
        raise StreamError(msg, reason_code="invalid_bounds")
    return seconds


def _read_clock(clock: Callable[[], float]) -> float:
    """Read a finite monotonic timestamp from ``clock``."""
    reading = float(clock())
    if not math.isfinite(reading):
        msg = "stream clock returned a non-finite reading"
        raise StreamError(msg, reason_code="clock_invalid")
    return reading


@dataclass(frozen=True)
class StreamBounds:
    """Validated count, byte, lifetime and teardown join ceilings for one stream.

    Attributes
    ----------
    max_chunks : int, default=256
        Positive integer maximum number of ``chunk`` frames before finishing.
    max_chunk_bytes : int, default=16384
        Positive integer maximum UTF-8 byte length of a single chunk body.
    max_total_bytes : int, default=1048576
        Positive integer maximum cumulative UTF-8 byte length across chunks.
    ttl_seconds : float, default=300.0
        Finite positive monotonic lifetime enforced from ``open`` by
        :class:`StreamProducer`, :class:`StreamConsumer` and outbound drivers.
    cancel_join_seconds : float, default=1.0
        Finite positive bounded wait for owned upstream cancellation, iterator
        close and best-effort terminal ``abort`` delivery.
    """

    max_chunks: int = 256
    max_chunk_bytes: int = 16384
    max_total_bytes: int = 1048576
    ttl_seconds: float = 300.0
    cancel_join_seconds: float = 1.0

    def __post_init__(self) -> None:
        """Validate positive integer ceilings and finite positive durations."""
        _validate_positive_int("max_chunks", self.max_chunks)
        _validate_positive_int("max_chunk_bytes", self.max_chunk_bytes)
        _validate_positive_int("max_total_bytes", self.max_total_bytes)
        ttl = _validate_positive_duration("ttl_seconds", self.ttl_seconds)
        join = _validate_positive_duration("cancel_join_seconds", self.cancel_join_seconds)
        object.__setattr__(self, "ttl_seconds", ttl)
        object.__setattr__(self, "cancel_join_seconds", join)


@dataclass(frozen=True)
class StreamFrame:
    """One frame of a stream.

    Attributes
    ----------
    stream_id : str
        Stable id shared by every frame of one stream.
    seq : int
        Zero-based frame sequence number; the ``open`` frame is ``0``.
    frame_type : str
        One of ``open``, ``chunk``, ``done``, or ``abort``.
    text : str, default=""
        Chunk body for a ``chunk`` frame, an abort reason for ``abort``, else "".
    """

    stream_id: str
    seq: int
    frame_type: str
    text: str = ""


def encode_stream_frame(frame: StreamFrame) -> dict[str, Any]:
    """Return the canonical message payload for a stream frame.

    Parameters
    ----------
    frame : StreamFrame
        The frame to serialise.

    Returns
    -------
    dict[str, Any]
        Payload carrying the stream marker and frame fields. ``stream_seq``
        preserves frame order when a journal hub replaces ``seq`` with its
        durable row cursor; the legacy ``seq`` is also emitted for old readers
        on journal-less paths.
    """
    return {
        "kind": STREAM_FRAME_KIND,
        "stream_id": frame.stream_id,
        "stream_seq": frame.seq,
        "seq": frame.seq,
        "frame_type": frame.frame_type,
        "text": frame.text,
    }


def parse_stream_frame(payload: dict[str, Any]) -> StreamFrame | None:
    """Parse a message payload into a stream frame.

    Parameters
    ----------
    payload : dict[str, Any]
        A received message payload.

    Returns
    -------
    StreamFrame | None
        The parsed frame, or ``None`` when the payload is not a well-formed stream
        frame (wrong marker, unknown type, missing id, failed sequence conversion
        or negative sequence). ``stream_seq`` takes precedence and must be a
        non-boolean integer. Its absence uses legacy ``seq`` conversion without
        guessing a journal offset. If a journal hub replaced a legacy frame's
        counter, ordered reassembly refuses it rather than inferring lost order.
    """
    if str(payload.get("kind", "")) != STREAM_FRAME_KIND:
        return None
    stream_id = str(payload.get("stream_id", "")).strip()
    frame_type = str(payload.get("frame_type", ""))
    if not stream_id or frame_type not in _FRAME_TYPES:
        return None
    if "stream_seq" in payload:
        value = payload["stream_seq"]
        if isinstance(value, bool) or not isinstance(value, int):
            return None
        seq = value
    else:
        legacy = payload.get("seq")
        if legacy is None:
            return None
        try:
            seq = int(legacy)
        except (TypeError, ValueError, OverflowError):
            return None
    if seq < 0:
        return None
    return StreamFrame(
        stream_id=stream_id,
        seq=seq,
        frame_type=frame_type,
        text=str(payload.get("text", "")),
    )


class StreamProducer:
    """Build a bounded, ordered, deadline-enforced sequence of frames for one stream.

    The producer enforces :class:`StreamBounds` ceilings and monotonic
    ``ttl_seconds`` from :meth:`open`: a chunk past the count, byte or lifetime
    ceiling, or a :meth:`done` call after expiry, raises :class:`StreamError`
    instead of emitting. :meth:`abort` remains permitted while open so an
    expired or failing sender can still emit a terminal abort frame.
    """

    def __init__(
        self,
        stream_id: str,
        *,
        bounds: StreamBounds | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        cleaned = stream_id.strip()
        if not cleaned:
            msg = "stream id must be non-empty"
            raise StreamError(msg, reason_code="invalid_stream_id")
        self.stream_id = cleaned
        self.bounds = bounds or StreamBounds()
        self._clock = clock
        self._seq = 0
        self._chunks = 0
        self._total_bytes = 0
        self._opened = False
        self._closed = False
        self._opened_at: float | None = None

    @property
    def opened(self) -> bool:
        """Return whether the opening frame was emitted."""
        return self._opened

    @property
    def closed(self) -> bool:
        """Return whether a terminal frame (``done`` or ``abort``) was emitted."""
        return self._closed

    @property
    def expired(self) -> bool:
        """Return whether an open, unclosed stream has reached ``ttl_seconds``."""
        if self._closed or self._opened_at is None:
            return False
        return (_read_clock(self._clock) - self._opened_at) >= self.bounds.ttl_seconds

    def remaining_seconds(self) -> float:
        """Return remaining monotonic lifetime in seconds.

        Returns
        -------
        float
            ``0.0`` once closed or expired, ``bounds.ttl_seconds`` before
            :meth:`open`, or the non-negative remainder while open.
        """
        if self._closed:
            return 0.0
        if self._opened_at is None:
            return self.bounds.ttl_seconds
        elapsed = _read_clock(self._clock) - self._opened_at
        return max(0.0, self.bounds.ttl_seconds - elapsed)

    def check_deadline(self) -> None:
        """Raise :class:`StreamError` when an open stream has exceeded ``ttl_seconds``."""
        if self.expired:
            msg = f"stream exceeded ttl_seconds {self.bounds.ttl_seconds}"
            raise StreamError(msg, reason_code="ttl_exceeded")

    def _next_seq(self) -> int:
        seq = self._seq
        self._seq += 1
        return seq

    def open(self) -> StreamFrame:
        """Emit the opening frame and start the monotonic lifetime clock."""
        if self._opened:
            msg = "stream already opened"
            raise StreamError(msg, reason_code="invalid_order")
        opened_at = _read_clock(self._clock)
        self._opened = True
        self._opened_at = opened_at
        return StreamFrame(self.stream_id, self._next_seq(), OPEN)

    def chunk(self, text: str) -> StreamFrame:
        """Emit one body chunk, enforcing lifetime, count and byte ceilings."""
        if not self._opened or self._closed:
            msg = "stream is not open"
            raise StreamError(msg, reason_code="invalid_order")
        self.check_deadline()
        size = len(text.encode("utf-8"))
        if size > self.bounds.max_chunk_bytes:
            msg = f"chunk of {size} bytes exceeds max_chunk_bytes {self.bounds.max_chunk_bytes}"
            raise StreamError(msg, reason_code="max_chunk_bytes_exceeded")
        if self._chunks >= self.bounds.max_chunks:
            msg = f"stream exceeded max_chunks {self.bounds.max_chunks}"
            raise StreamError(msg, reason_code="max_chunks_exceeded")
        if self._total_bytes + size > self.bounds.max_total_bytes:
            msg = f"stream exceeded max_total_bytes {self.bounds.max_total_bytes}"
            raise StreamError(msg, reason_code="max_total_bytes_exceeded")
        self._chunks += 1
        self._total_bytes += size
        return StreamFrame(self.stream_id, self._next_seq(), CHUNK, text)

    def done(self) -> StreamFrame:
        """Emit the terminal ``done`` frame while within the stream lifetime."""
        return self._close(DONE, "", enforce_deadline=True)

    def abort(self, reason: str = "") -> StreamFrame:
        """Emit the terminal ``abort`` frame with an optional reason."""
        return self._close(ABORT, " ".join(reason.split()), enforce_deadline=False)

    def _close(self, frame_type: str, text: str, *, enforce_deadline: bool) -> StreamFrame:
        if not self._opened:
            msg = "stream is not open"
            raise StreamError(msg, reason_code="invalid_order")
        if self._closed:
            msg = "stream already closed"
            raise StreamError(msg, reason_code="invalid_order")
        if enforce_deadline:
            self.check_deadline()
        self._closed = True
        return StreamFrame(self.stream_id, self._next_seq(), frame_type, text)

    def stream(self, chunks: Iterable[str]) -> list[StreamFrame]:
        """Produce a full open/chunk.../done frame list and close owned iterators."""
        iterator = iter(chunks)
        frames = [self.open()]
        try:
            for text in iterator:
                frames.append(self.chunk(text))
            frames.append(self.done())
        finally:
            close = getattr(iterator, "close", None)
            if callable(close):
                close()
        return frames


class StreamConsumer:
    """Reassemble a bounded, ordered, deadline-checked stream on the receiving side.

    The consumer validates the matching stream id, strict in-order sequence, the
    open-before-chunk discipline, and its own configured count, byte and
    monotonic ``ttl_seconds`` ceilings. Call :meth:`check_deadline` while
    waiting for frames to detect a stalled open stream. Terminal ``abort``
    frames remain accepted after expiry so abort reasons close the stream.
    """

    def __init__(
        self,
        stream_id: str,
        *,
        bounds: StreamBounds | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        cleaned = stream_id.strip()
        if not cleaned:
            msg = "stream id must be non-empty"
            raise StreamError(msg, reason_code="invalid_stream_id")
        self.stream_id = cleaned
        self.bounds = bounds or StreamBounds()
        self._clock = clock
        self._expected_seq = 0
        self._opened = False
        self._closed = False
        self._opened_at: float | None = None
        self._chunks = 0
        self._total_bytes = 0
        self._parts: list[str] = []
        self.aborted = False
        self.abort_reason = ""

    @property
    def text(self) -> str:
        """Return the body reassembled from chunks accepted so far."""
        return "".join(self._parts)

    @property
    def opened(self) -> bool:
        """Return whether the opening frame was accepted."""
        return self._opened

    @property
    def closed(self) -> bool:
        """Return whether a terminal frame (done or abort) was accepted."""
        return self._closed

    @property
    def expired(self) -> bool:
        """Return whether an open, unclosed stream has reached ``ttl_seconds``."""
        if self._closed or self._opened_at is None:
            return False
        return (_read_clock(self._clock) - self._opened_at) >= self.bounds.ttl_seconds

    def remaining_seconds(self) -> float:
        """Return remaining monotonic lifetime in seconds before stall expiry."""
        if self._closed:
            return 0.0
        if self._opened_at is None:
            return self.bounds.ttl_seconds
        elapsed = _read_clock(self._clock) - self._opened_at
        return max(0.0, self.bounds.ttl_seconds - elapsed)

    def check_deadline(self) -> None:
        """Raise :class:`StreamError` if an open stream has exceeded ``ttl_seconds``."""
        if self.expired:
            msg = f"stream exceeded ttl_seconds {self.bounds.ttl_seconds}"
            raise StreamError(msg, reason_code="ttl_exceeded")

    def accept(self, frame: StreamFrame) -> str:
        """Apply one frame in order and return its type.

        Parameters
        ----------
        frame : StreamFrame
            Next frame of this stream; it must carry the expected sequence.

        Returns
        -------
        str
            The type of the accepted frame.

        Raises
        ------
        StreamError
            If the frame is for another stream, out of order, arrives after the
            stream closed, opens twice, chunks before open, exceeds
            ``ttl_seconds`` (for ``chunk`` or ``done``), or breaks a bound.
        """
        if frame.stream_id != self.stream_id:
            msg = f"frame for stream {frame.stream_id!r} on consumer {self.stream_id!r}"
            raise StreamError(msg, reason_code="wrong_stream")
        if self._closed:
            msg = "stream already closed"
            raise StreamError(msg, reason_code="invalid_order")
        if frame.seq != self._expected_seq:
            msg = f"out-of-order frame seq {frame.seq}, expected {self._expected_seq}"
            raise StreamError(msg, reason_code="invalid_order")
        # Only advance the expected sequence once the frame is accepted, so a
        # rejected frame (chunk before open, expiry, bound overflow) does not
        # desync the consumer's idea of the next sequence number.
        if frame.frame_type == OPEN:
            result = self._accept_open()
        elif frame.frame_type == CHUNK:
            result = self._accept_chunk(frame.text)
        else:
            result = self._accept_terminal(frame)
        self._expected_seq += 1
        return result

    def _accept_open(self) -> str:
        if self._opened:
            msg = "stream opened twice"
            raise StreamError(msg, reason_code="invalid_order")
        opened_at = _read_clock(self._clock)
        self._opened = True
        self._opened_at = opened_at
        return OPEN

    def _accept_chunk(self, text: str) -> str:
        if not self._opened:
            msg = "chunk before open"
            raise StreamError(msg, reason_code="invalid_order")
        self.check_deadline()
        size = len(text.encode("utf-8"))
        if size > self.bounds.max_chunk_bytes or self._chunks >= self.bounds.max_chunks:
            msg = "stream chunk exceeds declared bounds"
            raise StreamError(msg, reason_code="bounds_exceeded")
        if self._total_bytes + size > self.bounds.max_total_bytes:
            msg = "stream exceeded max_total_bytes"
            raise StreamError(msg, reason_code="max_total_bytes_exceeded")
        self._chunks += 1
        self._total_bytes += size
        self._parts.append(text)
        return CHUNK

    def _accept_terminal(self, frame: StreamFrame) -> str:
        if not self._opened:
            msg = "terminal frame before open"
            raise StreamError(msg, reason_code="invalid_order")
        if frame.frame_type == DONE:
            self.check_deadline()
        self._closed = True
        if frame.frame_type == ABORT:
            self.aborted = True
            self.abort_reason = frame.text
        return frame.frame_type
