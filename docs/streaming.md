<!--
SPDX-License-Identifier: AGPL-3.0-or-later
Commercial license available
© Concepts 1996–2026 Miroslav Šotek. All rights reserved.
© Code 2020–2026 Miroslav Šotek. All rights reserved.
ORCID: 0009-0009-3560-0851
Contact: www.anulum.li | protoscience@anulum.li
-->

# Bounded streaming responses

A single chat reply is right for a short answer. A long generation or a
long-running task wants to deliver its output incrementally, and Synapse supports
that as an explicit, **bounded** stream: one `open` frame, ordered `chunk`
frames, and a terminal `done` or `abort` frame, all tagged with one stream id.

## Transport: WebSocket frames, not SSE

Streams are WebSocket frames carried over the hub's existing chat path. The hub
is already a WebSocket bus that routes typed envelopes, so a stream is a sequence
of chat-carried frames rather than a new transport. Server-Sent Events would
require a separate one-way HTTP endpoint, and MCP/A2A streaming is specific to
those bridges; the core stream rides the connection an agent already holds. Each
frame is an ordinary chat envelope with stream metadata (`kind: "stream"`, a
`stream_id`, a `stream_seq`, a `frame_type`, and the chunk `text`), so a non-stream
client simply sees chat frames it can ignore.

`stream_seq` is the zero-based frame counter. The sender also emits legacy
`seq` for old readers on journal-less paths. A journal-backed hub assigns
`seq` its durable row cursor; the stream decoder therefore prefers
`stream_seq`. It accepts legacy `seq` only when the dedicated field is absent.
A malformed dedicated field is refused without falling back. Old frames whose
counter was overwritten by a journal cannot be reconstructed by guessing an
offset. Journal cursors and stream order have separate meanings.

## Bounds and lifetime enforcement

A stream declares a `StreamBounds` ceiling and refuses invalid or exceeded budgets:

- `max_chunks` — positive non-boolean integer limit on `chunk` frames;
- `max_chunk_bytes` — positive non-boolean integer UTF-8 byte ceiling per chunk;
- `max_total_bytes` — positive non-boolean integer cumulative body size ceiling;
- `ttl_seconds` — finite positive monotonic lifetime measured from `open`;
- `cancel_join_seconds` — finite positive bounded wait for upstream cancellation,
  iterator close and terminal `abort` delivery.

`StreamBounds` rejects booleans, non-integers on count/byte ceilings, non-positive
values, `NaN`, and infinities.

`StreamProducer` and `StreamConsumer` measure monotonic elapsed time from `open`
against `ttl_seconds` (bounds are local to each side and are not carried in wire
frames or negotiated by the hub). Both refuse post-deadline `chunk` and `done`
frames. `StreamConsumer.check_deadline()` raises `StreamError` when an open
stream stalls past `ttl_seconds` without a terminal frame. Terminal `abort`
frames remain permitted after expiry on both producer and consumer so a late
abort reason closes the receiver cleanly.

## Sending and receiving

The Python `agent.stream_reply` helper is the qualified end-to-end enforcement
profile. It accepts either a synchronous `Iterable[str]` or an asynchronous
`AsyncIterable[str]`, interrupts stalled async pulls at `ttl_seconds`, invokes
an optional `cancel` hook and closes owned iterators within
`cancel_join_seconds`, emits a caller-safe terminal `abort` frame after `open`
on bound overflow, deadline expiry, task cancellation or upstream failure (without
forwarding raw upstream exception text onto the wire), and reports a
`StreamOutcome` (`completed`, `aborted`, or `unknown_stop` when upstream teardown
or abort delivery cannot be confirmed).

<!-- example: illustrates live-hub -->
```python
stream_id = await agent.stream_reply(
    ["partial ", "answer ", "text"],
    target="planner",
)
```

A receiver reassembles the frames it sees and checks for stalled streams:

<!-- example: illustrates fragment -->
```python
from synapse_channel.core.streaming import StreamConsumer, parse_stream_frame

consumer = StreamConsumer(stream_id)
for message in received_messages:  # the agent's inbound chat frames
    frame = parse_stream_frame(message)
    if frame is not None and frame.stream_id == stream_id:
        consumer.accept(frame)  # raises on a bound, lifetime or order violation
consumer.check_deadline()  # raises if still open past ttl_seconds
if consumer.closed and not consumer.aborted:
    use(consumer.text)  # the reassembled body
```

## Retention is shallow and explicit

A stream is **transient** coordination, not durable task state. The frames use
ordinary chat transport. Intermediate chunks and terminal `abort` frames can be
stored in the chat journal and relay log under their configured retention.
Replaying task state does not automatically reassemble a stream body. The
application must separately persist its **final reply and release receipt**;
`stream_reply` does not create them or prove receipt by a consumer. A fully
non-journalled stream message type — ephemeral delivery that never touches the
relay log — is a deliberate later tranche, called out here so the retention
boundary is explicit today.

The lite relay file is an observation surface; reading it does not send frames
to another hub. An explicit application bridge can decode its full envelopes
and re-submit stream fields through SDK chat, preserving `stream_seq` while the
destination hub assigns a new journal `seq`. The human-readable `synapse relay`
output is not a complete stream-frame export. Multi-hub log observation also
does not automatically deliver a stream to a recipient or reassemble its body.

## Enforcement matrix and boundaries

- **Python SDK (`StreamBounds`, `StreamProducer`, `StreamConsumer`, `agent.stream_reply`):**
  qualified enforcement profile for count/byte ceilings, monotonic `ttl_seconds`
  deadlines, stall checks (`check_deadline()`), bounded upstream cancellation
  (`cancel_join_seconds`), caller-safe automatic `abort` frames, and
  `StreamOutcome` (`completed`, `aborted`, `unknown_stop`).
- **Hub transport and journal:** routes and journals chat-carried stream
  envelopes without negotiating `StreamBounds` or running a hub-side stream
  timer; waiter and MCP activity notifications treat `done` and `abort` as
  terminal stream events.
- **CLI and observation tools (`synapse relay`, multi-hub logs):** inspect
  recorded envelopes without reassembling streams, enforcing deadlines or
  cancelling upstream producers.
- **TypeScript/JavaScript client (`docs/js-client.md`):** preserves and forwards
  stream metadata only; it supplies no stream reassembly, deadline or upstream
  cancellation engine.
- **Task results and release custody:** streams are **transient, not durable task
  state**, even though chat frames can persist in the journal. Record final
  results and release receipts separately.
- **Transport:** streams use **the existing WebSocket chat path**, not a new SSE
  endpoint or an always-on streaming service; they add no new local-core
  dependency.
