# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — dashboard live snapshot and durable delta streaming
"""Emit the existing bounded NDJSON snapshot and durable-feed stream."""

from __future__ import annotations

import time
import uuid as uuid
from collections.abc import Callable
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlencode

from synapse_channel.dashboard_live_transport import (
    LIVE_TRANSPORT_CHANNELS as LIVE_TRANSPORT_CHANNELS,
)
from synapse_channel.dashboard_live_transport import (
    LIVE_TRANSPORT_CONTENT_TYPE as LIVE_TRANSPORT_CONTENT_TYPE,
)
from synapse_channel.dashboard_live_transport import (
    LIVE_TRANSPORT_PATH as LIVE_TRANSPORT_PATH,
)
from synapse_channel.dashboard_live_transport import (
    LiveFrameSequence as LiveFrameSequence,
)
from synapse_channel.dashboard_live_transport import (
    LiveTransportCursor as LiveTransportCursor,
)
from synapse_channel.dashboard_live_transport import (
    decode_feed_response as decode_feed_response,
)
from synapse_channel.dashboard_live_transport import (
    parse_diagnostic_cycles as parse_diagnostic_cycles,
)
from synapse_channel.dashboard_live_transport import (
    parse_live_query,
)
from synapse_channel.dashboard_live_transport import (
    snapshot_fingerprint as snapshot_fingerprint,
)
from synapse_channel.dashboard_scope import DashboardScope, parse_scope, scoped_document

if TYPE_CHECKING:
    from synapse_channel.dashboard import DashboardSnapshot
    from synapse_channel.dashboard_feed_serving import FeedResponse
    from synapse_channel.dashboard_http_contracts import FrameSender as FrameSender
    from synapse_channel.dashboard_http_pages import ResponseWriter
    from synapse_channel.dashboard_scope_groups import ScopeGroups


READER_LEFT_ERRORS: tuple[type[OSError], ...] = (
    BrokenPipeError,
    ConnectionResetError,
    ConnectionAbortedError,
    TimeoutError,
)
"""What writing to a reader that has left raises; Windows reports it as an abort.

A page that closes or moves on is not an error of the server: the live stream and
every ordinary response end quietly on these, rather than printing a traceback.
"""


@dataclass(frozen=True)
class LiveStreamBindings:
    """Bounded collection and HTTP I/O owned by one admitted live request.

    Attributes
    ----------
    fetch : Callable[[], DashboardSnapshot]
        Existing snapshot callback.
    unavailable_error : type[Exception]
        Existing authored snapshot failure type.
    feed : Callable[[str, str], FeedResponse | None]
        Existing feed callback.
    feed_specs : Callable[[], tuple[tuple[str, str], ...]]
        Late-bound channel paths.
    a2a_state_file : Path | None
        Optional existing read-side A2A projection input.
    start : Callable[[], None]
        Owner callback that writes the headers.
    write : Callable[[bytes], object]
        Owner callback that writes bytes.
    flush : Callable[[], None]
        Owner callback that flushes the stream.
    refuse : ResponseWriter
        Owner writer for a pre-stream HTTP refusal.
    scope_groups : ScopeGroups | None, default=None
        The groups the dashboard declares, which a ``group:`` scope names; ``None``
        when the start named no groups file.
    wait_next : Callable[[float], bool] | None, default=None
        Optional shutdown-aware cadence waiter receiving the pause duration in
        seconds and returning ``True`` when the owning server is shutting down so
        the stream stops promptly instead of blocking the full cadence.
    """

    fetch: Callable[[], DashboardSnapshot]
    unavailable_error: type[Exception]
    feed: Callable[[str, str], FeedResponse | None]
    feed_specs: Callable[[], tuple[tuple[str, str], ...]]
    a2a_state_file: Path | None
    start: Callable[[], None]
    write: Callable[[bytes], object]
    flush: Callable[[], None]
    refuse: ResponseWriter
    scope_groups: ScopeGroups | None = None
    wait_next: Callable[[float], bool] | None = None


def _frame_sender(ports: LiveStreamBindings, frames: LiveFrameSequence) -> FrameSender:
    """Return the sender that encodes one frame of this stream, writes it and flushes it."""

    def send(
        kind: str,
        *,
        channel: str | None = None,
        status: str | None = None,
        data: object | None = None,
        detail: str | None = None,
    ) -> None:
        """Write and flush one complete NDJSON frame."""
        ports.write(
            frames.encode(
                kind,
                sent_at=int(time.time() * 1000),
                channel=channel,
                status=status,
                data=data,
                detail=detail,
            )
        )
        ports.flush()

    return send


def _send_snapshot(
    ports: LiveStreamBindings, send: FrameSender, previous: str | None, scope: DashboardScope
) -> str | None:
    """Publish an actual change of the scoped snapshot, or its error/unchanged status."""
    try:
        snapshot = ports.fetch()
    except (ports.unavailable_error, TimeoutError) as exc:
        send("channel", channel="snapshot", status="error", detail=str(exc))
        return previous
    document = scoped_document(snapshot, scope, a2a_state_file=ports.a2a_state_file)
    fingerprint = snapshot_fingerprint(document)
    if fingerprint == previous:
        send("channel", channel="snapshot", status="unchanged")
    else:
        send("channel", channel="snapshot", status="live", data=document)
        previous = fingerprint
    return previous


def _send_feeds(
    ports: LiveStreamBindings,
    send: FrameSender,
    cursors: LiveTransportCursor,
    scope: DashboardScope,
) -> None:
    """Emit each durable delta under ``scope`` and advance only its successful cursor.

    The scope reaches each feed as it would on the feed's own route, so an
    event-backed channel keeps the scope's rows and every other says it was not
    scoped (:mod:`synapse_channel.dashboard_feed_scope`).
    """
    scoped = "" if scope.kind == "all" else "&" + urlencode({"scope": scope.text})
    for channel, path in ports.feed_specs():
        response = ports.feed(path, cursors.query(channel) + scoped)
        if response is None:
            send("channel", channel=channel, status="absent", detail="feed unavailable")
            continue
        status, data, detail = decode_feed_response(response)
        send("channel", channel=channel, status=status, data=data, detail=detail)
        if status == "live" and isinstance(data, dict):
            cursors.advance(channel, data)


def serve_dashboard_live(query: str, ports: LiveStreamBindings) -> None:
    """Validate the diagnostic bound, then emit the original live stream lifecycle.

    Parameters
    ----------
    query : str
        Admitted query string: an optional diagnostic cycle limit and an optional
        ``scope`` (:mod:`synapse_channel.dashboard_scope`) for the snapshot and
        the event-backed feed channels.
    ports : LiveStreamBindings
        Existing response, snapshot and durable-feed owners for this request.
    """
    try:
        cycle_limit, scope_values = parse_live_query(query)
        scope = parse_scope(scope_values, ports.scope_groups)
    except ValueError as exc:
        ports.refuse(HTTPStatus.BAD_REQUEST, f"{exc}\n".encode(), content_type="text/plain")
        return
    ports.start()
    send = _frame_sender(ports, LiveFrameSequence(uuid.uuid4().hex))
    cursors = LiveTransportCursor()
    previous: str | None = None
    try:
        send(
            "hello",
            status="live",
            data={"channels": list(LIVE_TRANSPORT_CHANNELS), "cadence_ms": 2000},
        )
        cycles = 0
        while cycle_limit is None or cycles < cycle_limit:
            cycles += 1
            previous = _send_snapshot(ports, send, previous, scope)
            _send_feeds(ports, send, cursors, scope)
            if cycle_limit is None or cycles < cycle_limit:
                if ports.wait_next is not None:
                    if ports.wait_next(2.0):
                        return
                else:
                    time.sleep(2.0)
        send("close", status="complete", detail="bounded diagnostic stream complete")
    except READER_LEFT_ERRORS:
        return
