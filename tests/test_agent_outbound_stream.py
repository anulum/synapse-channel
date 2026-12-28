# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — outbound streaming-response wiring regressions

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import close_agents, connect_agent, running_hub
from synapse_channel.core.activity_streams import stream_activity
from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.journal import EventKind
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.streaming import (
    StreamBounds,
    StreamConsumer,
    StreamError,
    StreamOutcome,
    parse_stream_frame,
)


def _reassemble(
    messages: list[dict[str, Any]], stream_id: str, *, bounds: StreamBounds | None = None
) -> StreamConsumer:
    consumer = StreamConsumer(stream_id, bounds=bounds)
    frames = sorted(
        (
            frame
            for message in messages
            if (frame := parse_stream_frame(message)) is not None and frame.stream_id == stream_id
        ),
        key=lambda frame: frame.seq,
    )
    for frame in frames:
        consumer.accept(frame)
    return consumer


async def test_stream_reply_delivers_a_reassemblable_bounded_stream() -> None:
    outcomes: list[StreamOutcome] = []
    async with running_hub(SynapseHub()) as (_hub, uri):
        receiver = await connect_agent("RX", uri)
        sender = await connect_agent("TX", uri)
        try:
            stream_id = await sender.agent.stream_reply(
                ["foo", "bar "], target="RX", on_outcome=outcomes.append
            )
            await receiver.recorder.wait_for(
                lambda message: (
                    message.get("kind") == "stream" and message.get("frame_type") == "done"
                )
            )
        finally:
            await close_agents(sender, receiver)

    consumer = _reassemble(receiver.recorder.messages, stream_id)
    assert consumer.text == "foobar "
    assert consumer.closed is True
    assert consumer.aborted is False
    assert outcomes == [
        StreamOutcome(
            stream_id=stream_id,
            status="completed",
            chunks_sent=2,
            bytes_sent=7,
            abort_sent=False,
            upstream_stopped=True,
            abort_reason="",
        )
    ]


async def test_stream_lifetime_expires_aborts_upstream_and_keeps_release_custody_separate(
    tmp_path: Path,
) -> None:
    """Expired streams interrupt stalled async sources, emit abort, and never release tasks."""
    bounds = StreamBounds(ttl_seconds=HANG_GUARD_SECONDS, cancel_join_seconds=HANG_GUARD_SECONDS)
    now = [0.0]
    outcomes: list[StreamOutcome] = []
    cancel_called = False
    finally_ran = False
    after_pulled = False

    def cancel_upstream() -> None:
        nonlocal cancel_called
        cancel_called = True

    async def stalled_chunks() -> AsyncIterator[str]:
        nonlocal finally_ran, after_pulled
        try:
            now[0] = HANG_GUARD_SECONDS - 0.04  # so much of the lifetime is left for the stall
            yield "before "
            await asyncio.sleep(2 * HANG_GUARD_SECONDS)
            after_pulled = True
            yield "after"
        finally:
            finally_ran = True

    store = EventStore(tmp_path / "events.db")
    try:
        async with running_hub(SynapseHub(journal=store, anti_rollback_checkpoint=False)) as (
            _,
            uri,
        ):
            receiver = await connect_agent("RX", uri)
            sender = await connect_agent("TX", uri)
            try:
                with pytest.raises(StreamError, match="ttl_seconds") as exc_info:
                    await sender.agent.stream_reply(
                        stalled_chunks(),
                        target="RX",
                        stream_id="ttl-live-stream",
                        bounds=bounds,
                        cancel=cancel_upstream,
                        on_outcome=outcomes.append,
                        clock=lambda: now[0],
                    )
                await receiver.recorder.wait_for(
                    lambda message: (
                        message.get("stream_id") == "ttl-live-stream"
                        and message.get("frame_type") == "abort"
                    )
                )

                assert cancel_called is True
                assert finally_ran is True
                assert after_pulled is False  # the stall was cut, not waited for
                outcome = exc_info.value.outcome
                assert outcome == outcomes[0]
                assert outcome == StreamOutcome(
                    stream_id="ttl-live-stream",
                    status="aborted",
                    chunks_sent=1,
                    bytes_sent=len(b"before "),
                    abort_sent=True,
                    upstream_stopped=True,
                    abort_reason="ttl_exceeded",
                )

                chat_rows = [
                    row
                    for row in store.iter_events(kinds=[EventKind.CHAT])
                    if (frame := parse_stream_frame(row.payload)) is not None
                    and frame.stream_id == "ttl-live-stream"
                ]
                frames = [parse_stream_frame(row.payload) for row in chat_rows]
                assert [f.frame_type for f in frames if f is not None] == [
                    "open",
                    "chunk",
                    "abort",
                ]
                assert [f.text for f in frames if f is not None and f.frame_type == "chunk"] == [
                    "before "
                ]
                terminal_activity = stream_activity(
                    chat_rows[-1].payload,
                    "RX",
                    seq=chat_rows[-1].seq,
                    ts=chat_rows[-1].ts,
                )
                assert terminal_activity is not None and terminal_activity.terminal is True
                assert not list(store.iter_events(kinds=[EventKind.RELEASE]))

                # Final result and release custody remain explicit caller actions.
                await sender.agent.claim("task-separate", paths=["src/a.py"])
                await sender.recorder.wait_for(lambda m: m.get("type") == "claim_granted")
                await sender.agent.send_message("chat", target="RX", payload="final result")
                await receiver.recorder.wait_for(lambda m: m.get("payload") == "final result")
                await sender.agent.release("task-separate")
                await sender.recorder.wait_for(lambda m: m.get("type") == "release_granted")
                assert len(list(store.iter_events(kinds=[EventKind.RELEASE]))) == 1
            finally:
                await close_agents(sender, receiver)

        consumer = _reassemble(receiver.recorder.messages, "ttl-live-stream", bounds=bounds)
        assert consumer.closed is True
        assert consumer.aborted is True
        assert consumer.abort_reason == "ttl_exceeded"
        assert consumer.text == "before "
    finally:
        store.close()


async def test_stream_reply_refuses_to_exceed_its_bounds_and_aborts_sync_source() -> None:
    closed = False
    pulled_fourth = False

    def sync_chunks() -> Iterator[str]:
        nonlocal closed, pulled_fourth
        try:
            yield "a"
            yield "b"
            yield "c"
            pulled_fourth = True
            yield "d"
        finally:
            closed = True

    async with running_hub(SynapseHub()) as (_hub, uri):
        receiver = await connect_agent("RX", uri)
        sender = await connect_agent("TX", uri)
        try:
            with pytest.raises(StreamError, match="max_chunks") as exc_info:
                await sender.agent.stream_reply(
                    sync_chunks(),
                    target="RX",
                    stream_id="bounded-sync",
                    bounds=StreamBounds(max_chunks=2),
                )
            await receiver.recorder.wait_for(
                lambda m: m.get("stream_id") == "bounded-sync" and m.get("frame_type") == "abort"
            )
        finally:
            await close_agents(sender, receiver)

    assert closed is True
    assert pulled_fourth is False
    assert exc_info.value.outcome == StreamOutcome(
        stream_id="bounded-sync",
        status="aborted",
        chunks_sent=2,
        bytes_sent=2,
        abort_sent=True,
        upstream_stopped=True,
        abort_reason="max_chunks_exceeded",
    )
    consumer = _reassemble(receiver.recorder.messages, "bounded-sync")
    assert consumer.closed is True
    assert consumer.aborted is True
    assert consumer.abort_reason == "max_chunks_exceeded"
    assert consumer.text == "ab"


async def test_stream_reply_sync_generator_close_failure_reports_unknown_stop() -> None:
    def failing_close_chunks() -> Iterator[str]:
        try:
            yield "a"
            yield "b"
        finally:
            raise RuntimeError("close failed")

    async with running_hub(SynapseHub()) as (_hub, uri):
        receiver = await connect_agent("RX", uri)
        sender = await connect_agent("TX", uri)
        try:
            with pytest.raises(StreamError, match="cancel_join_seconds") as exc_info:
                await sender.agent.stream_reply(
                    failing_close_chunks(),
                    target="RX",
                    stream_id="sync-close-fail",
                    bounds=StreamBounds(max_chunks=1),
                )
            await receiver.recorder.wait_for(
                lambda m: m.get("stream_id") == "sync-close-fail" and m.get("frame_type") == "abort"
            )
        finally:
            await close_agents(sender, receiver)

    assert exc_info.value.outcome == StreamOutcome(
        stream_id="sync-close-fail",
        status="unknown_stop",
        chunks_sent=1,
        bytes_sent=1,
        abort_sent=True,
        upstream_stopped=False,
        abort_reason="max_chunks_exceeded",
    )


async def test_stream_reply_bounded_join_timeout_and_cancel_hooks() -> None:
    gate = asyncio.Event()
    now = [0.0]
    async_cancel_ran = False

    async def async_cancel() -> None:
        nonlocal async_cancel_ran
        async_cancel_ran = True
        await asyncio.sleep(0)

    class HangingAsyncSource:
        def __init__(self) -> None:
            self._emitted = False

        def __aiter__(self) -> HangingAsyncSource:
            return self

        async def __anext__(self) -> str:
            if not self._emitted:
                self._emitted = True
                now[0] = HANG_GUARD_SECONDS - 0.02  # so much of the lifetime is left
                return "first"
            await gate.wait()
            return "never"

        async def aclose(self) -> None:
            await gate.wait()

    def failing_sync_cancel() -> None:
        raise RuntimeError("cancel hook failed")

    async with running_hub(SynapseHub()) as (_hub, uri):
        receiver = await connect_agent("RX", uri)
        sender = await connect_agent("TX", uri)
        try:
            with pytest.raises(StreamError, match="cancel_join_seconds") as timeout_err:
                await sender.agent.stream_reply(
                    HangingAsyncSource(),
                    target="RX",
                    stream_id="join-timeout",
                    bounds=StreamBounds(ttl_seconds=HANG_GUARD_SECONDS, cancel_join_seconds=0.5),
                    cancel=async_cancel,
                    clock=lambda: now[0],
                )
            assert not gate.is_set()  # the source still hangs in its close
            await receiver.recorder.wait_for(
                lambda m: m.get("stream_id") == "join-timeout" and m.get("frame_type") == "abort"
            )
            assert async_cancel_ran is True
            assert timeout_err.value.outcome == StreamOutcome(
                stream_id="join-timeout",
                status="unknown_stop",
                chunks_sent=1,
                bytes_sent=5,
                abort_sent=True,
                upstream_stopped=False,
                abort_reason="ttl_exceeded",
            )

            with pytest.raises(StreamError, match="cancel_join_seconds") as cancel_err:
                await sender.agent.stream_reply(
                    ["a", "b"],
                    target="RX",
                    stream_id="sync-cancel-fail",
                    bounds=StreamBounds(max_chunks=1),
                    cancel=failing_sync_cancel,
                )
            assert cancel_err.value.outcome is not None
            assert cancel_err.value.outcome.status == "unknown_stop"
            assert cancel_err.value.outcome.upstream_stopped is False
            assert cancel_err.value.outcome.abort_sent is True
            gate.set()
            await asyncio.sleep(0)
        finally:
            gate.set()
            await close_agents(sender, receiver)


async def test_stream_reply_async_close_failure_after_done_reports_unknown_stop() -> None:
    outcomes: list[StreamOutcome] = []

    class FailingCloseAsyncSource:
        def __init__(self) -> None:
            self._done = False

        def __aiter__(self) -> FailingCloseAsyncSource:
            return self

        async def __anext__(self) -> str:
            if self._done:
                raise StopAsyncIteration
            self._done = True
            return "only"

        async def aclose(self) -> None:
            raise RuntimeError("post-done close failure")

    async with running_hub(SynapseHub()) as (_hub, uri):
        receiver = await connect_agent("RX", uri)
        sender = await connect_agent("TX", uri)
        try:
            with pytest.raises(StreamError, match="cancel_join_seconds") as exc_info:
                await sender.agent.stream_reply(
                    FailingCloseAsyncSource(),
                    target="RX",
                    stream_id="post-done-close-fail",
                    bounds=StreamBounds(cancel_join_seconds=0.1),
                    on_outcome=outcomes.append,
                )
            await receiver.recorder.wait_for(
                lambda m: (
                    m.get("stream_id") == "post-done-close-fail" and m.get("frame_type") == "done"
                )
            )
        finally:
            await close_agents(sender, receiver)

    assert exc_info.value.reason_code == "teardown_failed"
    assert exc_info.value.outcome == outcomes[0]
    assert exc_info.value.outcome == StreamOutcome(
        stream_id="post-done-close-fail",
        status="unknown_stop",
        chunks_sent=1,
        bytes_sent=4,
        abort_sent=False,
        upstream_stopped=False,
        abort_reason="",
    )


async def test_stream_reply_disconnected_transport_reports_unknown_stop_and_receiver_stalls() -> (
    None
):
    async with running_hub(SynapseHub()) as (_hub, uri):
        receiver = await connect_agent("RX", uri)
        sender_pre_open = await connect_agent("TX0", uri)
        sender_mid = await connect_agent("TX1", uri)
        sender_done = await connect_agent("TX2", uri)
        try:
            # Case 1: disconnected before open; owned closable iterator still closed.
            await close_agents(sender_pre_open)
            pre_open_outcomes: list[StreamOutcome] = []

            class ClosableSyncSource:
                def __init__(self) -> None:
                    self.closed = False

                def __iter__(self) -> ClosableSyncSource:
                    return self

                def __next__(self) -> str:
                    return "never"

                def close(self) -> None:
                    self.closed = True

            pre_open_source = ClosableSyncSource()
            with pytest.raises(StreamError, match="disconnected") as pre_open_err:
                await sender_pre_open.agent.stream_reply(
                    pre_open_source,
                    target="RX",
                    stream_id="pre-open-drop",
                    on_outcome=pre_open_outcomes.append,
                )
            assert pre_open_source.closed is True
            assert pre_open_err.value.outcome == pre_open_outcomes[0]
            assert pre_open_outcomes == [
                StreamOutcome(
                    stream_id="pre-open-drop",
                    status="unknown_stop",
                    chunks_sent=0,
                    bytes_sent=0,
                    abort_sent=False,
                    upstream_stopped=True,
                    abort_reason="transport_disconnected",
                )
            ]

            # Case 2: open + chunk sent, then sender drops before chunk 2 exceeds max_chunks.
            async def mid_drop_chunks() -> AsyncIterator[str]:
                yield "partial"
                await receiver.recorder.wait_for(
                    lambda m: m.get("stream_id") == "mid-drop" and m.get("frame_type") == "chunk"
                )
                await close_agents(sender_mid)
                yield "overflow"

            with pytest.raises(StreamError, match="not confirmed sent") as mid_err:
                await sender_mid.agent.stream_reply(
                    mid_drop_chunks(),
                    target="RX",
                    stream_id="mid-drop",
                    bounds=StreamBounds(max_chunks=1, cancel_join_seconds=0.1),
                )
            assert mid_err.value.outcome == StreamOutcome(
                stream_id="mid-drop",
                status="unknown_stop",
                chunks_sent=1,
                bytes_sent=7,
                abort_sent=False,
                upstream_stopped=True,
                abort_reason="max_chunks_exceeded",
            )

            # Receiver holds an open stream without a terminal frame and detects stall via TTL.
            now = [100.0]
            stalled_consumer = StreamConsumer(
                "mid-drop", bounds=StreamBounds(ttl_seconds=1.0), clock=lambda: now[0]
            )
            for message in receiver.recorder.messages:
                frame = parse_stream_frame(message)
                if frame is not None and frame.stream_id == "mid-drop":
                    stalled_consumer.accept(frame)
            assert stalled_consumer.closed is False
            assert stalled_consumer.text == "partial"
            now[0] = 101.0
            with pytest.raises(StreamError, match="ttl_seconds"):
                stalled_consumer.check_deadline()

            # Case 3: sender drops right before send_done (producer already closed).
            done_outcomes: list[StreamOutcome] = []

            async def drop_before_done() -> AsyncIterator[str]:
                yield "one"
                await receiver.recorder.wait_for(
                    lambda m: m.get("stream_id") == "done-drop" and m.get("frame_type") == "chunk"
                )
                await close_agents(sender_done)

            with pytest.raises(StreamError, match="not confirmed sent") as done_err:
                await sender_done.agent.stream_reply(
                    drop_before_done(),
                    target="RX",
                    stream_id="done-drop",
                    bounds=StreamBounds(cancel_join_seconds=0.1),
                    on_outcome=done_outcomes.append,
                )
            assert done_err.value.outcome == done_outcomes[0]
            assert done_outcomes == [
                StreamOutcome(
                    stream_id="done-drop",
                    status="unknown_stop",
                    chunks_sent=1,
                    bytes_sent=3,
                    abort_sent=False,
                    upstream_stopped=True,
                    abort_reason="transport_disconnected",
                )
            ]
        finally:
            await close_agents(sender_pre_open, sender_mid, sender_done, receiver)


async def test_stream_reply_cancellation_and_upstream_error_emit_safe_aborts() -> None:
    async with running_hub(SynapseHub()) as (_hub, uri):
        receiver = await connect_agent("RX", uri)
        sender = await connect_agent("TX", uri)
        try:
            # Caller cancels task mid-stream.
            cancel_outcomes: list[StreamOutcome] = []
            chunk_sent = asyncio.Event()
            cancel_finally = False

            async def cancellable_chunks() -> AsyncIterator[str]:
                nonlocal cancel_finally
                try:
                    yield "hello"
                    chunk_sent.set()
                    await asyncio.sleep(5.0)
                finally:
                    cancel_finally = True

            task = asyncio.create_task(
                sender.agent.stream_reply(
                    cancellable_chunks(),
                    target="RX",
                    stream_id="cancel-stream",
                    bounds=StreamBounds(ttl_seconds=10.0, cancel_join_seconds=0.5),
                    on_outcome=cancel_outcomes.append,
                )
            )
            await chunk_sent.wait()
            await receiver.recorder.wait_for(
                lambda m: m.get("stream_id") == "cancel-stream" and m.get("frame_type") == "chunk"
            )
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            await receiver.recorder.wait_for(
                lambda m: m.get("stream_id") == "cancel-stream" and m.get("frame_type") == "abort"
            )
            assert cancel_finally is True
            assert cancel_outcomes == [
                StreamOutcome(
                    stream_id="cancel-stream",
                    status="aborted",
                    chunks_sent=1,
                    bytes_sent=5,
                    abort_sent=True,
                    upstream_stopped=True,
                    abort_reason="cancelled",
                )
            ]
            cancelled_consumer = _reassemble(receiver.recorder.messages, "cancel-stream")
            assert cancelled_consumer.aborted is True
            assert cancelled_consumer.abort_reason == "cancelled"

            # Upstream error emits fixed caller-safe abort token without leaking exception text.
            error_outcomes: list[StreamOutcome] = []

            async def crashing_chunks() -> AsyncIterator[str]:
                yield "prefix"
                raise RuntimeError("secret-provider-stack-detail")

            with pytest.raises(RuntimeError, match="secret-provider-stack-detail") as crash_err:
                await sender.agent.stream_reply(
                    crashing_chunks(),
                    target="RX",
                    stream_id="error-stream",
                    on_outcome=error_outcomes.append,
                )
            await receiver.recorder.wait_for(
                lambda m: m.get("stream_id") == "error-stream" and m.get("frame_type") == "abort"
            )
            assert "stream_outcome=aborted" in getattr(crash_err.value, "__notes__", [])
            assert error_outcomes == [
                StreamOutcome(
                    stream_id="error-stream",
                    status="aborted",
                    chunks_sent=1,
                    bytes_sent=6,
                    abort_sent=True,
                    upstream_stopped=True,
                    abort_reason="upstream_error",
                )
            ]
            error_consumer = _reassemble(receiver.recorder.messages, "error-stream")
            assert error_consumer.aborted is True
            assert error_consumer.abort_reason == "upstream_error"
            assert all(
                "secret-provider-stack-detail" not in str(message)
                for message in receiver.recorder.messages
            )
        finally:
            await close_agents(sender, receiver)


async def test_journalled_stream_resumes_from_a_midstream_cursor_over_the_real_hub(
    tmp_path: Path,
) -> None:
    """A reconnected recipient keeps frame order across paged durable inbox replay."""
    store = EventStore(tmp_path / "resume.db")
    try:
        hub = SynapseHub(journal=store, anti_rollback_checkpoint=False)
        async with running_hub(hub) as (_, uri):
            receiver = await connect_agent("RX", uri)
            sender = await connect_agent("TX", uri)
            try:
                await sender.agent.send_message("chat", target="RX", payload="before stream")
                await receiver.recorder.wait_for(lambda m: m.get("payload") == "before stream")
                stream_id = await sender.agent.stream_reply(["A", "B", "C"], target="RX")
                await receiver.recorder.wait_for(
                    lambda m: m.get("stream_id") == stream_id and m.get("frame_type") == "done"
                )
                live = [m for m in receiver.recorder.messages if m.get("stream_id") == stream_id]
                consumer = StreamConsumer(stream_id)
                for message in live[:2]:
                    frame = parse_stream_frame(message)
                    assert frame is not None
                    consumer.accept(frame)
                cursor = int(live[1]["seq"])
                assert not consumer.closed and consumer.text == "A"
                assert cursor != int(live[1]["stream_seq"])
                await close_agents(receiver)
                resumed = await connect_agent("RX", uri)
                try:
                    for page_index in range(3):
                        request_id = f"stream-page-{page_index}"
                        await resumed.agent.send_message(
                            "history_request",
                            target="System",
                            request_id=request_id,
                            inbox_query={
                                "version": 1,
                                "identity": "RX",
                                "hub_id": hub.hub_id,
                                "since_seq": cursor,
                                "limit": 1,
                            },
                        )

                        def expected_page(
                            message: dict[str, Any], *, correlation: str = request_id
                        ) -> bool:
                            """Match this page's response without sharing the next loop's id."""
                            return message.get("request_id") == correlation

                        response = await resumed.recorder.wait_for(expected_page)
                        page = response["inbox_page"]
                        assert page["available"] is True and len(page["messages"]) == 1
                        message = page["messages"][0]
                        assert message["stream_seq"] == page_index + 2
                        assert int(message["seq"]) > cursor
                        frame = parse_stream_frame(message)
                        assert frame is not None
                        consumer.accept(frame)
                        cursor = int(page["cursor"])
                    assert consumer.closed and consumer.text == "ABC"
                finally:
                    await close_agents(resumed)
            finally:
                await close_agents(sender, receiver)
    finally:
        store.close()


async def test_stream_reply_delivers_channel_frames_to_an_invited_member() -> None:
    """The invited member receives the complete stream with its channel and target."""
    channel = "ops"
    async with running_hub() as (_hub, uri), AsyncExitStack() as clients:
        sender = await connect_agent("TX", uri)
        clients.push_async_callback(sender.close)
        receiver = await connect_agent("RX", uri)
        clients.push_async_callback(receiver.close)
        await sender.agent.channel_create(channel)
        await sender.recorder.wait_for(
            lambda row: (
                row.get("type") == "channel_result"
                and row.get("channel") == channel
                and row.get("members") == ["TX"]
            )
        )
        await sender.agent.channel_invite(channel, "RX")
        await sender.recorder.wait_for(
            lambda row: (
                row.get("type") == "channel_result"
                and row.get("channel") == channel
                and row.get("ok") is True
                and "invited" in row["payload"]
            )
        )
        await receiver.agent.channel_join(channel)
        await receiver.recorder.wait_for(
            lambda row: (
                row.get("type") == "channel_result"
                and row.get("channel") == channel
                and row.get("members") == ["RX", "TX"]
            )
        )
        stream_id = await sender.agent.stream_reply(["one ", "two"], target="RX", channel=channel)
        await receiver.recorder.wait_for(
            lambda row: row.get("stream_id") == stream_id and row.get("frame_type") == "done"
        )
        frames = [row for row in receiver.recorder.messages if row.get("stream_id") == stream_id]

    assert [frame["frame_type"] for frame in frames] == ["open", "chunk", "chunk", "done"]
    assert all(
        frame["kind"] == "stream" and frame["target"] == "RX" and frame["channel"] == channel
        for frame in frames
    )
    reply = _reassemble(frames, stream_id)
    assert reply.closed and reply.text == "one two"
