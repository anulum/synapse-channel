# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — bounded streaming response regressions

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

import pytest

from synapse_channel.core.streaming import (
    ABORT,
    CHUNK,
    DONE,
    OPEN,
    StreamBounds,
    StreamConsumer,
    StreamError,
    StreamFrame,
    StreamOutcome,
    StreamProducer,
    encode_stream_frame,
    parse_stream_frame,
)

# ---------- StreamBounds ----------


def test_stream_bounds_defaults_are_positive() -> None:
    bounds = StreamBounds()
    assert bounds.max_chunks > 0
    assert bounds.max_chunk_bytes > 0
    assert bounds.max_total_bytes > 0
    assert bounds.ttl_seconds > 0
    assert bounds.cancel_join_seconds > 0


def test_stream_bounds_normalise_integer_durations_to_float() -> None:
    bounds = StreamBounds(ttl_seconds=2, cancel_join_seconds=1)
    assert bounds.ttl_seconds == 2.0 and type(bounds.ttl_seconds) is float
    assert bounds.cancel_join_seconds == 1.0 and type(bounds.cancel_join_seconds) is float


@pytest.mark.parametrize(
    "bounds",
    [
        lambda: StreamBounds(max_chunks=0),
        lambda: StreamBounds(max_chunks=-2),
        lambda: StreamBounds(max_chunks=True),
        lambda: StreamBounds(max_chunks=False),
        lambda: StreamBounds(max_chunk_bytes=0),
        lambda: StreamBounds(max_chunk_bytes=True),
        lambda: StreamBounds(max_total_bytes=-1),
        lambda: StreamBounds(max_total_bytes=True),
        lambda: StreamBounds(ttl_seconds=0.0),
        lambda: StreamBounds(ttl_seconds=-0.0),
        lambda: StreamBounds(ttl_seconds=-1.0),
        lambda: StreamBounds(ttl_seconds=True),
        lambda: StreamBounds(ttl_seconds=False),
        lambda: StreamBounds(ttl_seconds=float("nan")),
        lambda: StreamBounds(ttl_seconds=float("inf")),
        lambda: StreamBounds(ttl_seconds=float("-inf")),
        lambda: StreamBounds(ttl_seconds=10**400),
        lambda: StreamBounds(cancel_join_seconds=0.0),
        lambda: StreamBounds(cancel_join_seconds=-0.5),
        lambda: StreamBounds(cancel_join_seconds=True),
        lambda: StreamBounds(cancel_join_seconds=float("nan")),
        lambda: StreamBounds(cancel_join_seconds=float("inf")),
        lambda: StreamBounds(cancel_join_seconds=10**400),
    ],
)
def test_stream_bounds_reject_non_positive_bool_and_non_finite(
    bounds: Callable[[], StreamBounds],
) -> None:
    with pytest.raises(StreamError) as exc_info:
        bounds()
    assert exc_info.value.reason_code == "invalid_bounds"


@pytest.mark.parametrize(
    ("field", "bad_value"),
    [
        ("max_chunks", 1.5),
        ("max_chunks", "4"),
        ("max_chunk_bytes", 2.5),
        ("max_total_bytes", float("inf")),
        ("ttl_seconds", "5"),
        ("ttl_seconds", None),
        ("cancel_join_seconds", "1"),
    ],
)
def test_stream_bounds_reject_wrong_runtime_types(field: str, bad_value: Any) -> None:
    kwargs: dict[str, Any] = {field: bad_value}
    with pytest.raises(StreamError) as exc_info:
        StreamBounds(**kwargs)
    assert exc_info.value.reason_code == "invalid_bounds"


# ---------- encode / parse ----------


def test_encode_parse_round_trip() -> None:
    frame = StreamFrame("S1", 2, CHUNK, "hello")
    assert parse_stream_frame(encode_stream_frame(frame)) == frame


def test_frame_order_survives_a_distinct_journal_cursor_and_lite_relay() -> None:
    """The dedicated counter survives journal stamping and the real relay codec."""
    from synapse_channel.core.relay import decode_lite, encode_lite

    frame = StreamFrame("S1", 2, CHUNK, "hello")
    message = encode_stream_frame(frame)
    assert message["stream_seq"] == message["seq"] == 2
    message["seq"] = 917
    relayed = decode_lite(encode_lite(message))
    assert relayed["seq"] == 917 and relayed["stream_seq"] == 2
    assert parse_stream_frame(relayed) == frame


@pytest.mark.parametrize("value", [None, True, False, 1.5, "2", [], -1])
def test_a_bad_dedicated_counter_never_falls_back_to_a_valid_legacy_counter(
    value: object,
) -> None:
    """A malformed dedicated field cannot borrow a plausible journal/legacy cursor."""
    message = {"kind": "stream", "stream_id": "S1", "seq": 0, "frame_type": OPEN}
    assert parse_stream_frame(message | {"stream_seq": value}) is None


@pytest.mark.parametrize("value", [None, [], "bad", float("inf")])
def test_invalid_legacy_counter_is_refused_without_an_exception(value: object) -> None:
    """Legacy values that cannot be converted fail closed, including numeric overflow."""
    message = {"kind": "stream", "stream_id": "S1", "seq": value, "frame_type": OPEN}
    assert parse_stream_frame(message) is None


def test_legacy_journal_offset_is_not_guessed() -> None:
    """A legacy opening frame stamped by a journal cannot stand in for counter zero."""
    frame = parse_stream_frame(
        {"kind": "stream", "stream_id": "S1", "seq": 917, "frame_type": OPEN}
    )
    assert frame is not None
    with pytest.raises(StreamError, match="out-of-order"):
        StreamConsumer("S1").accept(frame)


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "note", "stream_id": "S1", "seq": 0, "frame_type": OPEN},
        {"kind": "stream", "stream_id": "", "seq": 0, "frame_type": OPEN},
        {"kind": "stream", "stream_id": "S1", "seq": 0, "frame_type": "bogus"},
        {"kind": "stream", "stream_id": "S1", "seq": "x", "frame_type": OPEN},
        {"kind": "stream", "stream_id": "S1", "seq": -1, "frame_type": OPEN},
    ],
)
def test_parse_rejects_malformed(payload: dict[str, object]) -> None:
    assert parse_stream_frame(payload) is None


# ---------- StreamProducer ----------


def test_producer_requires_non_empty_id() -> None:
    with pytest.raises(StreamError):
        StreamProducer("   ")


def test_producer_open_chunk_done_sequence_is_ordered() -> None:
    producer = StreamProducer("S1")
    frames = [producer.open(), producer.chunk("a"), producer.chunk("b"), producer.done()]
    assert [f.seq for f in frames] == [0, 1, 2, 3]
    assert [f.frame_type for f in frames] == [OPEN, CHUNK, CHUNK, DONE]


def test_producer_rejects_double_open_and_chunk_before_open() -> None:
    producer = StreamProducer("S1")
    with pytest.raises(StreamError, match="not open"):
        producer.chunk("early")
    producer.open()
    with pytest.raises(StreamError, match="already opened"):
        producer.open()


def test_producer_enforces_chunk_byte_and_count_and_total_bounds() -> None:
    producer = StreamProducer(
        "S1", bounds=StreamBounds(max_chunks=2, max_chunk_bytes=4, max_total_bytes=6)
    )
    producer.open()
    with pytest.raises(StreamError, match="max_chunk_bytes"):
        producer.chunk("toolong")
    producer.chunk("ab")  # 2 bytes
    producer.chunk("abcd")  # 4 bytes -> total 6
    with pytest.raises(StreamError, match="max_chunks"):
        producer.chunk("x")


def test_producer_enforces_total_byte_bound_before_count() -> None:
    producer = StreamProducer(
        "S1", bounds=StreamBounds(max_chunks=10, max_chunk_bytes=8, max_total_bytes=4)
    )
    producer.open()
    producer.chunk("abc")  # 3 bytes
    with pytest.raises(StreamError, match="max_total_bytes"):
        producer.chunk("bb")  # would be 5 > 4


def test_producer_enforces_ttl_deadline_and_permits_post_expiry_abort() -> None:
    now = [10.0]
    bounds = StreamBounds(ttl_seconds=2.0)
    producer = StreamProducer("S1", bounds=bounds, clock=lambda: now[0])
    assert producer.opened is False
    assert producer.closed is False
    assert producer.expired is False
    assert producer.remaining_seconds() == 2.0
    producer.check_deadline()

    producer.open()
    assert producer.opened is True
    assert producer.expired is False
    now[0] = 10.5
    assert producer.remaining_seconds() == pytest.approx(1.5)
    assert producer.chunk("ok").text == "ok"

    now[0] = 12.0
    assert producer.expired is True
    assert producer.remaining_seconds() == 0.0
    with pytest.raises(StreamError, match="ttl_seconds") as chunk_err:
        producer.chunk("late")
    assert chunk_err.value.reason_code == "ttl_exceeded"
    with pytest.raises(StreamError, match="ttl_seconds") as done_err:
        producer.done()
    assert done_err.value.reason_code == "ttl_exceeded"
    assert producer.closed is False

    abort_frame = producer.abort("ttl_exceeded")
    assert abort_frame == StreamFrame("S1", 2, ABORT, "ttl_exceeded")
    assert producer.closed is True
    assert producer.expired is False
    assert producer.remaining_seconds() == 0.0


def test_producer_rejects_non_finite_clock_readings() -> None:
    now = [float("nan")]
    producer = StreamProducer("S1", clock=lambda: now[0])
    with pytest.raises(StreamError, match="non-finite") as open_err:
        producer.open()
    assert open_err.value.reason_code == "clock_invalid"
    assert producer.opened is False

    now[0] = 5.0
    producer.open()
    now[0] = float("inf")
    with pytest.raises(StreamError, match="non-finite") as check_err:
        producer.check_deadline()
    assert check_err.value.reason_code == "clock_invalid"


def test_producer_abort_collapses_reason_and_blocks_reuse() -> None:
    producer = StreamProducer("S1")
    producer.open()
    frame = producer.abort("gave   up\nnow")
    assert frame.frame_type == ABORT
    assert frame.text == "gave up now"
    with pytest.raises(StreamError, match="already closed"):
        producer.done()
    with pytest.raises(StreamError, match="not open"):
        producer.chunk("after")


def test_producer_close_before_open_raises() -> None:
    with pytest.raises(StreamError, match="not open"):
        StreamProducer("S1").done()


def test_producer_stream_helper_builds_full_sequence_and_closes_generator_on_error() -> None:
    frames = StreamProducer("S1").stream(["x", "y"])
    assert [f.frame_type for f in frames] == [OPEN, CHUNK, CHUNK, DONE]

    closed = False
    pulled_after = False

    def chunks() -> Iterator[str]:
        nonlocal closed, pulled_after
        try:
            yield "one"
            yield "two"
            pulled_after = True
            yield "three"
        finally:
            closed = True

    producer = StreamProducer("S2", bounds=StreamBounds(max_chunks=1))
    with pytest.raises(StreamError, match="max_chunks"):
        producer.stream(chunks())
    assert closed is True
    assert pulled_after is False


def test_stream_outcome_holds_terminal_fields() -> None:
    outcome = StreamOutcome(
        stream_id="S1",
        status="aborted",
        chunks_sent=1,
        bytes_sent=5,
        abort_sent=True,
        upstream_stopped=True,
        abort_reason="ttl_exceeded",
    )
    err = StreamError("expired", reason_code="ttl_exceeded", outcome=outcome)
    assert err.outcome == outcome and err.reason_code == "ttl_exceeded"


# ---------- StreamConsumer ----------


def test_consumer_requires_non_empty_id() -> None:
    with pytest.raises(StreamError):
        StreamConsumer("   ")


def test_consumer_reassembles_a_full_stream() -> None:
    producer = StreamProducer("S1")
    consumer = StreamConsumer("S1")
    types = [consumer.accept(frame) for frame in producer.stream(["foo", "bar"])]
    assert types == [OPEN, CHUNK, CHUNK, DONE]
    assert consumer.text == "foobar"
    assert consumer.opened is True
    assert consumer.closed is True
    assert consumer.aborted is False
    assert consumer.expired is False
    assert consumer.remaining_seconds() == 0.0


def test_consumer_records_abort_reason() -> None:
    producer = StreamProducer("S1")
    consumer = StreamConsumer("S1")
    consumer.accept(producer.open())
    consumer.accept(producer.chunk("partial"))
    assert consumer.accept(producer.abort("timeout")) == ABORT
    assert consumer.aborted is True and consumer.abort_reason == "timeout"
    assert consumer.text == "partial"


def test_consumer_enforces_ttl_stall_detection_and_accepts_post_expiry_abort() -> None:
    now = [20.0]
    bounds = StreamBounds(ttl_seconds=1.5)
    consumer = StreamConsumer("S1", bounds=bounds, clock=lambda: now[0])
    assert consumer.opened is False
    assert consumer.expired is False
    assert consumer.remaining_seconds() == 1.5
    consumer.check_deadline()

    assert consumer.accept(StreamFrame("S1", 0, OPEN)) == OPEN
    now[0] = 20.5
    assert consumer.remaining_seconds() == pytest.approx(1.0)
    assert consumer.accept(StreamFrame("S1", 1, CHUNK, "part")) == CHUNK

    now[0] = 21.5
    assert consumer.expired is True
    assert consumer.remaining_seconds() == 0.0
    with pytest.raises(StreamError, match="ttl_seconds") as stall_err:
        consumer.check_deadline()
    assert stall_err.value.reason_code == "ttl_exceeded"

    with pytest.raises(StreamError, match="ttl_seconds"):
        consumer.accept(StreamFrame("S1", 2, CHUNK, "late"))
    with pytest.raises(StreamError, match="ttl_seconds"):
        consumer.accept(StreamFrame("S1", 2, DONE))
    assert consumer.closed is False
    assert consumer.text == "part"

    assert consumer.accept(StreamFrame("S1", 2, ABORT, "ttl_exceeded")) == ABORT
    assert consumer.closed is True
    assert consumer.aborted is True
    assert consumer.abort_reason == "ttl_exceeded"
    assert consumer.text == "part"
    assert consumer.expired is False


def test_consumer_rejects_non_finite_clock_readings() -> None:
    now = [float("nan")]
    consumer = StreamConsumer("S1", clock=lambda: now[0])
    with pytest.raises(StreamError, match="non-finite"):
        consumer.accept(StreamFrame("S1", 0, OPEN))
    assert consumer.opened is False


def test_consumer_rejects_foreign_stream_id() -> None:
    consumer = StreamConsumer("S1")
    with pytest.raises(StreamError, match="consumer"):
        consumer.accept(StreamFrame("OTHER", 0, OPEN))


def test_consumer_rejects_out_of_order_and_post_close() -> None:
    producer = StreamProducer("S1")
    consumer = StreamConsumer("S1")
    consumer.accept(producer.open())
    with pytest.raises(StreamError, match="out-of-order"):
        consumer.accept(StreamFrame("S1", 5, CHUNK, "skip"))
    consumer.accept(producer.chunk("a"))
    consumer.accept(producer.done())
    with pytest.raises(StreamError, match="already closed"):
        consumer.accept(StreamFrame("S1", 3, DONE))


def test_consumer_rejects_double_open_and_chunk_before_open() -> None:
    consumer = StreamConsumer("S1")
    with pytest.raises(StreamError, match="before open"):
        consumer.accept(StreamFrame("S1", 0, CHUNK, "x"))
    consumer.accept(StreamFrame("S1", 0, OPEN))
    with pytest.raises(StreamError, match="opened twice"):
        consumer.accept(StreamFrame("S1", 1, OPEN))


def test_consumer_enforces_bounds() -> None:
    consumer = StreamConsumer(
        "S1", bounds=StreamBounds(max_chunks=1, max_chunk_bytes=4, max_total_bytes=4)
    )
    consumer.accept(StreamFrame("S1", 0, OPEN))
    with pytest.raises(StreamError, match="declared bounds"):
        consumer.accept(StreamFrame("S1", 1, CHUNK, "toolong"))


def test_consumer_enforces_total_bytes_bound() -> None:
    consumer = StreamConsumer(
        "S1", bounds=StreamBounds(max_chunks=10, max_chunk_bytes=8, max_total_bytes=4)
    )
    consumer.accept(StreamFrame("S1", 0, OPEN))
    consumer.accept(StreamFrame("S1", 1, CHUNK, "abc"))
    with pytest.raises(StreamError, match="max_total_bytes"):
        consumer.accept(StreamFrame("S1", 2, CHUNK, "bb"))


def test_consumer_rejects_terminal_before_open() -> None:
    consumer = StreamConsumer("S1")
    with pytest.raises(StreamError, match="terminal frame before open"):
        consumer.accept(StreamFrame("S1", 0, DONE))
