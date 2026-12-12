# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — cross-host multi-hub event-log wire codec tests

from __future__ import annotations

import json
from typing import Any, cast

import pytest

from invalid_arguments import invalid_arguments
from synapse_channel.core.multihub_wire import (
    AFTER_SEQ_FIELD,
    EVENTS_FIELD,
    JOURNAL_INSTANCE_FIELD,
    KIND_FIELD,
    LIMIT_FIELD,
    LOG_END_SEQ_FIELD,
    NEXT_CURSOR_FIELD,
    PAYLOAD_FIELD,
    SEQ_FIELD,
    TS_FIELD,
    LogRequest,
    LogSnapshot,
    MultiHubWireError,
    decode_log_request,
    decode_log_snapshot,
    decode_stored_event,
    encode_log_request,
    encode_log_snapshot,
    encode_stored_event,
)
from synapse_channel.core.persistence import StoredEvent
from synapse_channel.core.persistence_store_format import JournalInstance


def _event(seq: int, *, ts: float = 1.5, kind: str = "chat") -> StoredEvent:
    """Return a stored event with a small chat payload for round-trip tests."""
    return StoredEvent(seq=seq, ts=ts, kind=kind, payload={"text": f"hello-{seq}"})


# --- stored event ------------------------------------------------------------------------


def test_encode_stored_event_emits_canonical_fields() -> None:
    body = encode_stored_event(_event(7, ts=12.0, kind="finding"))
    assert body == {
        SEQ_FIELD: 7,
        TS_FIELD: 12.0,
        KIND_FIELD: "finding",
        PAYLOAD_FIELD: {"text": "hello-7"},
    }


def test_stored_event_round_trips() -> None:
    event = _event(3)
    assert decode_stored_event(encode_stored_event(event)) == event


def test_encode_stored_event_coerces_integer_timestamp_to_float() -> None:
    body = encode_stored_event(StoredEvent(seq=1, ts=2, kind="chat", payload={}))
    assert body[TS_FIELD] == 2.0
    assert isinstance(body[TS_FIELD], float)


def test_encode_stored_event_rejects_negative_seq() -> None:
    with pytest.raises(MultiHubWireError, match="seq must not be negative"):
        encode_stored_event(StoredEvent(seq=-1, ts=1.0, kind="chat", payload={}))


def test_decode_stored_event_rejects_non_mapping() -> None:
    with pytest.raises(MultiHubWireError, match="event body must be a JSON object"):
        decode_stored_event(["not", "a", "mapping"])


def test_decode_stored_event_accepts_integer_timestamp() -> None:
    body = {SEQ_FIELD: 1, TS_FIELD: 4, KIND_FIELD: "chat", PAYLOAD_FIELD: {}}
    assert decode_stored_event(body).ts == 4.0


@pytest.mark.parametrize(
    ("mutation", "match"),
    [
        ({SEQ_FIELD: "x"}, "seq must be an integer"),
        ({SEQ_FIELD: True}, "seq must be an integer"),
        ({SEQ_FIELD: -2}, "seq must not be negative"),
        ({TS_FIELD: "soon"}, "ts must be a number"),
        ({TS_FIELD: True}, "ts must be a number"),
        ({KIND_FIELD: 5}, "kind must be a string"),
        ({PAYLOAD_FIELD: "flat"}, "payload body must be a JSON object"),
    ],
)
def test_decode_stored_event_rejects_bad_fields(mutation: dict[str, object], match: str) -> None:
    body: dict[str, object] = {SEQ_FIELD: 1, TS_FIELD: 1.0, KIND_FIELD: "chat", PAYLOAD_FIELD: {}}
    body.update(mutation)
    with pytest.raises(MultiHubWireError, match=match):
        decode_stored_event(body)


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_decode_stored_event_rejects_non_finite_timestamp(token: str) -> None:
    # json.loads accepts the NaN/Infinity tokens, so a peer's wire body can carry a
    # non-finite ts. It must be rejected: a nan ts compares unequal to everything and
    # breaks the deterministic (ts, hub_id, seq) merge order, so two hubs folding the
    # same events in different receive orders would diverge.
    body = json.loads(f'{{"seq": 1, "ts": {token}, "kind": "chat", "payload": {{}}}}')
    with pytest.raises(MultiHubWireError, match="ts must be a finite number"):
        decode_stored_event(body)


def test_decode_stored_event_rejects_a_double_overflowing_timestamp() -> None:
    # A JSON integer too large for a double is valid JSON (it passes the decoder), but
    # float()/math.isfinite() of it raise OverflowError. It must be rejected as a
    # malformed body, not crash the codec.
    body = {SEQ_FIELD: 1, TS_FIELD: 10**400, KIND_FIELD: "chat", PAYLOAD_FIELD: {}}
    with pytest.raises(MultiHubWireError, match="ts must be a finite number"):
        decode_stored_event(body)


def test_decode_stored_event_copies_payload() -> None:
    payload = {"text": "shared"}
    decoded = decode_stored_event(
        {SEQ_FIELD: 1, TS_FIELD: 1.0, KIND_FIELD: "chat", PAYLOAD_FIELD: payload}
    )
    payload["text"] = "mutated"
    assert decoded.payload == {"text": "shared"}


# --- log request -------------------------------------------------------------------------


def test_encode_log_request_includes_limit() -> None:
    assert encode_log_request(LogRequest(after_seq=5, limit=10)) == {
        AFTER_SEQ_FIELD: 5,
        LIMIT_FIELD: 10,
    }


def test_encode_log_request_uncapped_emits_null_limit() -> None:
    assert encode_log_request(LogRequest(after_seq=0)) == {AFTER_SEQ_FIELD: 0, LIMIT_FIELD: None}


def test_log_request_round_trips_with_limit() -> None:
    request = LogRequest(after_seq=12, limit=4)
    assert decode_log_request(encode_log_request(request)) == request


def test_log_request_round_trips_without_limit() -> None:
    request = LogRequest(after_seq=12)
    assert decode_log_request(encode_log_request(request)) == request


def test_encode_log_request_rejects_negative_after_seq() -> None:
    with pytest.raises(MultiHubWireError, match="after_seq must not be negative"):
        encode_log_request(LogRequest(after_seq=-1))


def test_encode_log_request_rejects_negative_limit() -> None:
    with pytest.raises(MultiHubWireError, match="limit must not be negative"):
        encode_log_request(LogRequest(after_seq=0, limit=-3))


def test_decode_log_request_rejects_non_mapping() -> None:
    with pytest.raises(MultiHubWireError, match="request body must be a JSON object"):
        decode_log_request(7)


def test_decode_log_request_rejects_missing_after_seq() -> None:
    with pytest.raises(MultiHubWireError, match="after_seq must be an integer"):
        decode_log_request({LIMIT_FIELD: 5})


def test_decode_log_request_rejects_non_integer_limit() -> None:
    with pytest.raises(MultiHubWireError, match="limit must be an integer"):
        decode_log_request({AFTER_SEQ_FIELD: 0, LIMIT_FIELD: "lots"})


def test_decode_log_request_absent_limit_is_none() -> None:
    assert decode_log_request({AFTER_SEQ_FIELD: 9}).limit is None


# --- log snapshot ------------------------------------------------------------------------


def test_encode_log_snapshot_emits_events_and_cursor() -> None:
    snapshot = LogSnapshot(events=(_event(1), _event(2)), next_cursor=2)
    body = encode_log_snapshot(snapshot)
    assert body[NEXT_CURSOR_FIELD] == 2
    assert body[LOG_END_SEQ_FIELD] is None
    assert [event[SEQ_FIELD] for event in body[EVENTS_FIELD]] == [1, 2]


def test_log_snapshot_round_trips() -> None:
    snapshot = LogSnapshot(events=(_event(4), _event(5), _event(6)), next_cursor=6, log_end_seq=9)
    assert decode_log_snapshot(encode_log_snapshot(snapshot)) == snapshot


def test_decode_log_snapshot_accepts_older_snapshots_without_log_end() -> None:
    snapshot = decode_log_snapshot({EVENTS_FIELD: [], NEXT_CURSOR_FIELD: 3})
    assert snapshot == LogSnapshot(events=(), next_cursor=3)


def test_empty_log_snapshot_round_trips() -> None:
    snapshot = LogSnapshot(events=(), next_cursor=3)
    assert decode_log_snapshot(encode_log_snapshot(snapshot)) == snapshot


def test_encode_log_snapshot_rejects_negative_cursor() -> None:
    with pytest.raises(MultiHubWireError, match="next_cursor must not be negative"):
        encode_log_snapshot(LogSnapshot(events=(), next_cursor=-1))


def test_encode_log_snapshot_rejects_negative_log_end() -> None:
    with pytest.raises(MultiHubWireError, match="log_end_seq must not be negative"):
        encode_log_snapshot(LogSnapshot(events=(), next_cursor=0, log_end_seq=-1))


def test_decode_log_snapshot_rejects_non_mapping() -> None:
    with pytest.raises(MultiHubWireError, match="snapshot body must be a JSON object"):
        decode_log_snapshot("nope")


@pytest.mark.parametrize("events", ["a string", b"bytes", 7, {"not": "a list"}])
def test_decode_log_snapshot_rejects_non_list_events(events: object) -> None:
    with pytest.raises(MultiHubWireError, match="snapshot 'events' must be a list of events"):
        decode_log_snapshot({EVENTS_FIELD: events, NEXT_CURSOR_FIELD: 0})


def test_decode_log_snapshot_propagates_bad_event() -> None:
    with pytest.raises(MultiHubWireError, match="seq must be an integer"):
        decode_log_snapshot({EVENTS_FIELD: [{SEQ_FIELD: "x"}], NEXT_CURSOR_FIELD: 0})


def test_decode_log_snapshot_rejects_missing_cursor() -> None:
    with pytest.raises(MultiHubWireError, match="next_cursor must be an integer"):
        decode_log_snapshot({EVENTS_FIELD: []})


def test_decode_log_snapshot_rejects_bad_log_end() -> None:
    with pytest.raises(MultiHubWireError, match="log_end_seq must be an integer"):
        decode_log_snapshot({EVENTS_FIELD: [], NEXT_CURSOR_FIELD: 0, LOG_END_SEQ_FIELD: "later"})


def test_log_snapshot_journal_instance_round_trips_and_omission_is_none() -> None:
    inst_zero = JournalInstance(instance="0123456789abcdef" * 2, floor=0)
    inst_max = JournalInstance(instance="fedcba9876543210" * 2, floor=2**63 - 1)
    for inst in (inst_zero, inst_max):
        snap = LogSnapshot(events=(_event(1),), next_cursor=1, log_end_seq=1, journal_instance=inst)
        encoded = encode_log_snapshot(snap)
        assert encoded[JOURNAL_INSTANCE_FIELD] == {"instance": inst.instance, "floor": inst.floor}
        assert decode_log_snapshot(encoded) == snap

    none_snap = LogSnapshot(events=(), next_cursor=0)
    assert encode_log_snapshot(none_snap)[JOURNAL_INSTANCE_FIELD] is None
    assert decode_log_snapshot({EVENTS_FIELD: [], NEXT_CURSOR_FIELD: 0}).journal_instance is None
    assert (
        decode_log_snapshot(
            {EVENTS_FIELD: [], NEXT_CURSOR_FIELD: 0, JOURNAL_INSTANCE_FIELD: None}
        ).journal_instance
        is None
    )


@pytest.mark.parametrize(
    ("bad_instance", "match"),
    [
        ("not-an-instance", "must be a JournalInstance or None"),
        (JournalInstance(instance="a" * 31, floor=0), "32 lower-case hex digits"),
        (JournalInstance(instance="a" * 33, floor=0), "32 lower-case hex digits"),
        (JournalInstance(instance="A" * 32, floor=0), "32 lower-case hex digits"),
        (JournalInstance(instance="g" * 32, floor=0), "32 lower-case hex digits"),
        (JournalInstance(instance="a" * 32, floor=-1), "must not be negative"),
        (JournalInstance(instance="a" * 32, floor=True), "must be an integer"),
        (JournalInstance(instance="a" * 32, floor=2**63), "must not exceed"),
    ],
)
def test_encode_log_snapshot_rejects_invalid_journal_instance(
    bad_instance: object, match: str, pytestconfig: pytest.Config
) -> None:
    snap = LogSnapshot(events=(), next_cursor=0, journal_instance=cast(Any, bad_instance))
    expected = ("instance",) if isinstance(bad_instance, str) else ()
    with pytest.raises(MultiHubWireError, match=match):
        with invalid_arguments(pytestconfig, "core.multihub_wire", *expected):
            encode_log_snapshot(snap)


@pytest.mark.parametrize(
    ("raw_instance", "match"),
    [
        ("not-a-map", "journal_instance body must be a JSON object"),
        (["list"], "journal_instance body must be a JSON object"),
        ({"instance": "a" * 32}, "must contain exactly 'instance' and 'floor'"),
        ({"floor": 0}, "must contain exactly 'instance' and 'floor'"),
        (
            {"instance": "a" * 32, "floor": 0, "extra": 1},
            "must contain exactly 'instance' and 'floor'",
        ),
        ({"instance": 123, "floor": 0}, "journal_instance.instance must be a string"),
        ({"instance": "a" * 31, "floor": 0}, "32 lower-case hex digits"),
        ({"instance": "a" * 33, "floor": 0}, "32 lower-case hex digits"),
        ({"instance": "A" * 32, "floor": 0}, "32 lower-case hex digits"),
        ({"instance": "z" * 32, "floor": 0}, "32 lower-case hex digits"),
        ({"instance": "a" * 32, "floor": True}, "journal_instance.floor must be an integer"),
        ({"instance": "a" * 32, "floor": "0"}, "journal_instance.floor must be an integer"),
        ({"instance": "a" * 32, "floor": 1.5}, "journal_instance.floor must be an integer"),
        ({"instance": "a" * 32, "floor": None}, "journal_instance.floor must be an integer"),
        ({"instance": "a" * 32, "floor": -1}, "journal_instance.floor must not be negative"),
        ({"instance": "a" * 32, "floor": 2**63}, "journal_instance.floor must not exceed"),
    ],
)
def test_decode_log_snapshot_rejects_invalid_journal_instance(
    raw_instance: object, match: str
) -> None:
    with pytest.raises(MultiHubWireError, match=match):
        decode_log_snapshot(
            {EVENTS_FIELD: [], NEXT_CURSOR_FIELD: 0, JOURNAL_INSTANCE_FIELD: raw_instance}
        )


@pytest.mark.parametrize(
    ("raw_instance", "match"),
    [
        ({}, "must contain exactly 'instance' and 'floor'"),
        ([], "journal_instance body must be a JSON object"),
        (0, "journal_instance body must be a JSON object"),
        (False, "journal_instance body must be a JSON object"),
        ("", "journal_instance body must be a JSON object"),
    ],
)
def test_decode_log_snapshot_rejects_falsy_non_null_journal_instance(
    raw_instance: object, match: str
) -> None:
    with pytest.raises(MultiHubWireError, match=match):
        decode_log_snapshot(
            {EVENTS_FIELD: [], NEXT_CURSOR_FIELD: 0, JOURNAL_INSTANCE_FIELD: raw_instance}
        )


@pytest.mark.parametrize(
    ("raw_event", "match"),
    [
        ({"seq": 1, "ts": 1.0, "kind": "", "payload": {}}, "non-empty"),
        ({"seq": 1, "ts": 1.0, "kind": "claim\ud800", "payload": {}}, "UTF-8"),
        ({"seq": 1, "ts": 1.0, "kind": "claim", "payload": {"task_id": "\ud800"}}, "UTF-8"),
        ({"seq": 1, "ts": 1.0, "kind": "claim", "payload": {"\ud800": "v"}}, "UTF-8"),
        ({"seq": 1, "ts": 1.0, "kind": "claim", "payload": {"items": ["\ud800"]}}, "UTF-8"),
        ({"seq": 1, "ts": 1.0, "kind": "claim", "payload": {"score": float("nan")}}, "finite"),
        ({"seq": 1, "ts": 1.0, "kind": "claim", "payload": {"score": float("inf")}}, "finite"),
    ],
)
def test_decode_stored_event_rejects_empty_kind_surrogates_and_non_finite_payload(
    raw_event: dict[str, object], match: str
) -> None:
    """Wire event decoding rejects malformed kinds, UTF-16 surrogates, and non-finite floats."""
    with pytest.raises(MultiHubWireError, match=match):
        decode_stored_event(raw_event)


def test_parse_frame_rejects_non_utf8_bytes_as_fetch_error() -> None:
    """Non-UTF-8 binary frames raise MultiHubFetchError instead of raw UnicodeDecodeError."""
    from synapse_channel.core.multihub_transport import MultiHubFetchError, _parse_frame

    with pytest.raises(MultiHubFetchError, match="UTF-8"):
        _parse_frame(b"\xff\xfe")
    decoded = decode_stored_event(
        {
            "seq": 1,
            "ts": 1.0,
            "kind": "claim",
            "payload": {"score": 1.5, "tags": ["ok", 2], "meta": None},
        }
    )
    assert decoded.payload == {"score": 1.5, "tags": ["ok", 2], "meta": None}
