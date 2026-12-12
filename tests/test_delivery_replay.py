# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — startup replay verification for delivery intents
"""Corrupt the real SQLite journal and require fail-closed hub-store reopening."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Literal

import pytest

from synapse_channel.core.delivery_modes import (
    DeliveryRefusal,
    DeliveryStage,
    parse_delivery_intent,
)
from synapse_channel.core.delivery_persistence import DELIVERY_ACCEPTED, DELIVERY_TRANSITION
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.protocol import MAX_DOCUMENT_DEPTH


def _seed(path: Path) -> str:
    """Commit one valid queued request through the public event-store path."""
    intent = parse_delivery_intent(
        {
            "type": "delivery_request",
            "target": "P/receiver",
            "protocol_version": 3,
            "request_id": "req-1",
            "idempotency_key": "idem-1",
            "target_incarnation": "a" * 64,
            "mode": "next_turn",
            "allowed_fallbacks": [],
            "task_id": "T-1",
            "body": "Continue the reviewed work.",
            "deadline": 160.0,
        },
        sender="P/author",
        origin_hub="hub-1",
        now=100.0,
    )
    key = intent.operation_key
    with EventStore(path) as store:
        result = store.delivery.create(
            intent,
            selected_mode="next_turn",
            quality="emulated",
            offer={
                "type": "delivery_offer",
                "operation_key": key,
                "notification_id": f"delivery:{key}:1",
                "target": intent.target,
                "target_incarnation": intent.target_incarnation,
                "body": intent.body,
            },
        )
        assert result.disposition == "inserted"
    return key


def _change_event(path: Path, seq: int, changes: dict[str, Any]) -> None:
    """Simulate a damaged or tampered persisted event outside the hub."""
    with closing(sqlite3.connect(path)) as connection, connection:
        row = connection.execute("SELECT payload FROM events WHERE seq = ?", (seq,)).fetchone()
        assert row is not None
        payload = json.loads(row[0])
        payload.update(changes)
        connection.execute(
            "UPDATE events SET payload = ? WHERE seq = ?",
            (json.dumps(payload), seq),
        )


@pytest.mark.parametrize(
    "damage",
    ["wrong_profile", "missing_queued", "wrong_aggregate", "wrong_notification", "duplicate_queue"],
)
def test_reopen_rejects_incompatible_delivery_history(tmp_path: Path, damage: str) -> None:
    """A checksum-looking table is insufficient when the event chain disagrees."""
    path = tmp_path / "hub.db"
    key = _seed(path)
    if damage == "wrong_profile":
        _change_event(path, 1, {"profile": 999})
    else:
        with closing(sqlite3.connect(path)) as connection, connection:
            if damage == "missing_queued":
                connection.execute("DELETE FROM events WHERE seq = 2")
            elif damage == "wrong_aggregate":
                connection.execute(
                    "UPDATE delivery_requests SET stage = 'completed' WHERE operation_key = ?",
                    (key,),
                )
            elif damage == "wrong_notification":
                connection.execute(
                    "UPDATE delivery_notifications SET audience = 'P/attacker' "
                    "WHERE operation_key = ?",
                    (key,),
                )
            else:
                queued = connection.execute("SELECT payload FROM events WHERE seq = 2").fetchone()
                assert queued is not None
                connection.execute(
                    "INSERT INTO events (ts, kind, payload) VALUES (1.0, ?, ?)",
                    ("delivery_intent_queued", queued[0]),
                )
    with pytest.raises(DeliveryRefusal) as failure:
        EventStore(path)
    assert failure.value.code == "replay_incompatible"


def test_unmodified_delivery_history_reopens(tmp_path: Path) -> None:
    """The same verifier admits an unchanged request and its queued offer."""
    path = tmp_path / "hub.db"
    key = _seed(path)
    with EventStore(path) as store:
        row = store.delivery.get(key)
        assert row is not None
        assert row.stage == "queued"


@pytest.mark.parametrize(
    ("sequence", "field", "value"),
    [
        (1, "operation_key", "not-a-key"),
        (1, "request.profile", 4),
        (1, "request.sender", ""),
        (1, "request.origin_hub", ""),
        (1, "request.request_id", ""),
        (1, "request.request_id", "forged-request"),
        (1, "request.idempotency_key", ""),
        (1, "request.deadline", True),
        (1, "request.deadline", 10**400),
        (1, "request.deadline", float("nan")),
        (1, "request.deadline", 160),
        (1, "request.mode", "unknown"),
        (1, "request.allowed_fallbacks", "not-a-list"),
        (1, "request.extra", "unexpected"),
        (1, "digest", "0" * 64),
        (1, "receiving_hub", ""),
        (1, "receiving_hub", "different-hub"),
        (2, "profile", 3),
        (2, "ordinal", 4),
        (2, "ordinal", True),
        (2, "ordinal", 1.0),
        (2, "stage", "completed"),
        (2, "selected_mode", "interrupt"),
        (2, "quality", "unknown"),
        (2, "notification_id", "wrong"),
    ],
)
def test_reopen_refuses_tampered_request_or_queue_field(
    tmp_path: Path, sequence: int, field: str, value: object
) -> None:
    """Every control field in a committed admission remains replay-verifiable."""
    path = tmp_path / "hub.db"
    _seed(path)
    with closing(sqlite3.connect(path)) as connection, connection:
        row = connection.execute("SELECT payload FROM events WHERE seq = ?", (sequence,)).fetchone()
        assert row is not None
        payload = json.loads(row[0])
        if field.startswith("request."):
            payload["request"][field.removeprefix("request.")] = value
        else:
            payload[field] = value
        connection.execute(
            "UPDATE events SET payload = ? WHERE seq = ?",
            (json.dumps(payload), sequence),
        )
    with pytest.raises(DeliveryRefusal) as failure:
        EventStore(path)
    assert failure.value.code == "replay_incompatible"


@pytest.mark.parametrize("raw", ["{invalid", "[]", "null"])
def test_reopen_refuses_non_object_delivery_event(tmp_path: Path, raw: str) -> None:
    """Malformed event JSON cannot be projected into a plausible queue."""
    path = tmp_path / "hub.db"
    _seed(path)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("UPDATE events SET payload = ? WHERE seq = 1", (raw,))
    with pytest.raises(DeliveryRefusal) as failure:
        EventStore(path)
    assert failure.value.code == "replay_incompatible"


def test_reopen_refuses_an_overdepth_event_without_rewriting_it(tmp_path: Path) -> None:
    """Apply the document bound before replaying stored event content."""
    path = tmp_path / "hub.db"
    key = _seed(path)
    levels = MAX_DOCUMENT_DEPTH - 1
    note = "[" * levels + '"fixture"' + "]" * levels
    with closing(sqlite3.connect(path)) as connection, connection:
        row = connection.execute("SELECT payload FROM events WHERE seq = 1").fetchone()
        assert row is not None
        prefix = row[0][:-1] + ',"note":'
        connection.execute("UPDATE events SET payload = ? WHERE seq = 1", (prefix + note + "}",))
    with EventStore(path) as store:
        reopened = store.delivery.get(key)
        assert reopened is not None and reopened.stage == "queued"

    overdepth = prefix + "[" + note + "]}"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("UPDATE events SET payload = ? WHERE seq = 1", (overdepth,))
    with pytest.raises(DeliveryRefusal, match="stored delivery event is not valid JSON") as caught:
        EventStore(path)
    assert caught.value.code == "replay_incompatible"
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute("SELECT payload FROM events WHERE seq = 1").fetchone() == (
            overdepth,
        )


def test_reopen_refuses_unaudited_receiver_on_a_legacy_accepted_event(tmp_path: Path) -> None:
    """A profile-three accepted row cannot impersonate explicit owner recovery."""
    path = tmp_path / "hub.db"
    _seed(path)
    _change_event(path, 1, {"profile": 3, "receiving_hub": "hub-1"})
    with pytest.raises(DeliveryRefusal) as failure:
        EventStore(path)
    assert failure.value.code == "replay_incompatible"


def test_reopen_refuses_duplicate_admission_event(tmp_path: Path) -> None:
    """A second accepted event cannot replay as a new request or overwrite the first."""
    path = tmp_path / "hub.db"
    _seed(path)
    with closing(sqlite3.connect(path)) as connection, connection:
        accepted = connection.execute("SELECT kind, payload FROM events WHERE seq = 1").fetchone()
        assert accepted is not None
        connection.execute("INSERT INTO events (ts, kind, payload) VALUES (1.0, ?, ?)", accepted)
    with pytest.raises(DeliveryRefusal) as failure:
        EventStore(path)
    assert failure.value.code == "replay_incompatible"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("ordinal", 9),
        ("ordinal", 2.0),
        ("prior_stage", "accepted"),
        ("mutation_id", ""),
        ("mutation_digest", "invalid"),
        ("actor", "P/attacker"),
        ("source", "hub"),
        ("stage", "completed"),
        ("evidence", "invalid"),
        ("cancel_requested", True),
        ("boundary_delivered", False),
        ("explicitly_acknowledged", True),
        ("notification_id", "wrong"),
    ],
)
def test_reopen_refuses_tampered_stage_evidence(tmp_path: Path, field: str, value: object) -> None:
    """An event/aggregate mismatch or forged recipient stage blocks startup."""
    path = tmp_path / "hub.db"
    key = _seed(path)
    with EventStore(path) as store:
        store.delivery.advance(
            key,
            stage="boundary_delivered",
            mutation_id="boundary-1",
            mutation_digest="b" * 64,
            actor="P/receiver",
            source="recipient",
            evidence={"boundary": "turn-1"},
        )
    _change_event(path, 3, {field: value})
    with pytest.raises(DeliveryRefusal) as failure:
        EventStore(path)
    assert failure.value.code == "replay_incompatible"


@pytest.mark.parametrize(
    ("stage", "changes"),
    [
        ("expired", {"source": "recipient"}),
        ("expired", {"source": "unknown"}),
        ("expired", {"actor": "P/attacker"}),
        ("expired", {"profile": "4"}),
        ("expired", {"profile": 3}),
        ("superseded", {"source": "unknown"}),
        ("cancel_requested", {"actor": "P/attacker"}),
        ("cancel_requested", {"source": "recipient"}),
    ],
)
def test_reopen_refuses_forged_deadline_or_cancellation_authority(
    tmp_path: Path,
    stage: Literal["expired", "superseded", "cancel_requested"],
    changes: dict[str, object],
) -> None:
    """Hub deadline and sender cancellation records retain their exact authority."""
    path = tmp_path / "hub.db"
    key = _seed(path)
    with EventStore(path) as store:
        if stage in ("expired", "superseded"):
            store.delivery.advance(
                key,
                stage=stage,
                mutation_id="deadline-1",
                mutation_digest="d" * 64,
                actor="hub-1",
                source="hub",
                evidence={"reason_code": "deadline_elapsed"},
            )
        else:
            store.delivery.request_cancel(
                key,
                mutation_id="cancel-1",
                mutation_digest="c" * 64,
                actor="P/author",
            )
    with EventStore(path) as reopened:
        reopened.delivery.verify_replay()
    _change_event(path, 3, changes)
    with pytest.raises(DeliveryRefusal) as failure:
        EventStore(path)
    assert failure.value.code == "replay_incompatible"


def test_reopen_refuses_reused_mutation_identity_after_a_real_ack(tmp_path: Path) -> None:
    """Two committed recipient transitions cannot share an id after tampering."""
    path = tmp_path / "hub.db"
    key = _seed(path)
    with EventStore(path) as store:
        transitions: tuple[tuple[DeliveryStage, str], ...] = (
            ("boundary_delivered", "boundary-1"),
            ("acknowledged", "ack-1"),
        )
        for stage, mutation_id in transitions:
            store.delivery.advance(
                key,
                stage=stage,
                mutation_id=mutation_id,
                mutation_digest=("b" if stage == "boundary_delivered" else "a") * 64,
                actor="P/receiver",
                source="recipient",
                evidence={"boundary": "turn-1"}
                if stage == "boundary_delivered"
                else {"receipt_id": "ack-1"},
            )
    _change_event(path, 4, {"mutation_id": "boundary-1"})
    with pytest.raises(DeliveryRefusal) as failure:
        EventStore(path)
    assert failure.value.code == "replay_incompatible"


@pytest.mark.parametrize(
    ("table", "statement"),
    [
        ("mutations", "DELETE FROM delivery_mutations"),
        ("notifications", "DELETE FROM delivery_notifications"),
        (
            "frame",
            'UPDATE delivery_notifications SET frame_json = \'{"operation_key":"wrong"}\'',
        ),
        ("malformed_frame", "UPDATE delivery_notifications SET frame_json = '[]'"),
        ("receiving_hub", "UPDATE delivery_requests SET receiving_hub = 'changed-hub'"),
        ("storage_profile", "UPDATE delivery_requests SET storage_profile = 3"),
    ],
)
def test_reopen_refuses_damaged_indexes_and_outbox(
    tmp_path: Path, table: str, statement: str
) -> None:
    """The append-only event stream remains authoritative over indexes/outbox."""
    path = tmp_path / "hub.db"
    key = _seed(path)
    if table == "mutations":
        with EventStore(path) as store:
            store.delivery.advance(
                key,
                stage="boundary_delivered",
                mutation_id="boundary-1",
                mutation_digest="b" * 64,
                actor="P/receiver",
                source="recipient",
                evidence={"boundary": "turn-1"},
            )
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(statement)
    with pytest.raises(DeliveryRefusal) as failure:
        EventStore(path)
    assert failure.value.code == "replay_incompatible"


def _insert_event(path: Path, kind: str, payload: dict[str, Any]) -> None:
    """Append one forged delivery event outside the hub."""
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            "INSERT INTO events (ts, kind, payload) VALUES (1.0, ?, ?)",
            (kind, json.dumps(payload)),
        )


def test_reopen_refuses_a_second_request_reusing_the_idempotency_key(tmp_path: Path) -> None:
    """A forged second admission with its own request id but the same idempotency key fails."""
    path = tmp_path / "hub.db"
    _seed(path)
    with closing(sqlite3.connect(path)) as connection, connection:
        row = connection.execute("SELECT payload FROM events WHERE seq = 1").fetchone()
    assert row is not None
    forged = json.loads(row[0])
    request = forged["request"]
    request["request_id"] = "req-2"
    forged["operation_key"] = hashlib.sha256(
        json.dumps(
            [request["origin_hub"], request["sender"], "req-2"],
            ensure_ascii=True,
            separators=(",", ":"),
        ).encode("ascii")
    ).hexdigest()
    digest_request = {field: value for field, value in request.items() if field != "profile"}
    forged["digest"] = hashlib.sha256(
        json.dumps(digest_request, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode(
            "ascii"
        )
    ).hexdigest()
    _insert_event(path, DELIVERY_ACCEPTED, forged)
    with pytest.raises(DeliveryRefusal, match="duplicate delivery idempotency key"):
        EventStore(path)


def test_reopen_refuses_a_transition_without_a_queued_request(tmp_path: Path) -> None:
    """A transition for an operation the stream never admitted fails."""
    path = tmp_path / "hub.db"
    _seed(path)
    _insert_event(
        path,
        DELIVERY_TRANSITION,
        {"profile": 4, "operation_key": "f" * 64, "ordinal": 2, "prior_stage": "queued"},
    )
    with pytest.raises(DeliveryRefusal, match="lacks a queued predecessor"):
        EventStore(path)


def test_reopen_refuses_a_transition_to_an_unknown_stage(tmp_path: Path) -> None:
    """A contiguous transition naming a stage outside the lifecycle fails."""
    path = tmp_path / "hub.db"
    key = _seed(path)
    _insert_event(
        path,
        DELIVERY_TRANSITION,
        {
            "profile": 4,
            "operation_key": key,
            "ordinal": 2,
            "prior_stage": "queued",
            "stage": "teleported",
            "mutation_id": "mutation-1",
            "mutation_digest": "a" * 64,
        },
    )
    with pytest.raises(DeliveryRefusal, match="delivery transition violates its lifecycle"):
        EventStore(path)


def test_reopen_refuses_a_missing_aggregate_row(tmp_path: Path) -> None:
    """Deleting the indexed aggregate of an admitted request is detected."""
    path = tmp_path / "hub.db"
    key = _seed(path)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("DELETE FROM delivery_requests WHERE operation_key = ?", (key,))
    with pytest.raises(DeliveryRefusal, match="aggregate count differs"):
        EventStore(path)


@pytest.mark.parametrize(
    ("ordinal", "field", "value"),
    [
        (1, "target", "P/other"),
        (1, "target_incarnation", "b" * 64),
        (1, "type", "delivery_status"),
        (1, "body", "changed"),
        (1, "selected_mode", "interrupt"),
        (1, "request_id", "req-2"),
        (1, "protocol_version", 3.0),
        (2, "audience", "P/other"),
        (2, "stage", "completed"),
        (2, "type", "delivery_offer"),
        (2, "source", "hub"),
        (2, "request_id", "req-2"),
        (2, "target_incarnation", "b" * 64),
        (2, "protocol_version", 3.0),
        (2, "cancel_requested", 0),
        (2, "event_seq", 4),
        (2, "event_seq", float("inf")),
    ],
)
def test_reopen_rejects_divergent_notification_content(
    tmp_path: Path, ordinal: int, field: str, value: object
) -> None:
    """Retain the original journal on refusal even when both notification IDs still agree."""
    path = tmp_path / "hub.db"
    key = _seed(path)
    with EventStore(path) as store:
        store.delivery.advance(
            key,
            stage="boundary_delivered",
            mutation_id="boundary-1",
            mutation_digest="b" * 64,
            actor="P/receiver",
            source="recipient",
            evidence={"boundary": "turn-1"},
        )
    identity = f"delivery:{key}:{ordinal}"
    select = "SELECT frame_json FROM delivery_notifications WHERE notification_id = ?"
    with closing(sqlite3.connect(path)) as connection, connection:
        frame = json.loads(connection.execute(select, (identity,)).fetchone()[0])
        frame[field] = value
        damaged = json.dumps(frame)
        connection.execute(
            "UPDATE delivery_notifications SET frame_json = ? WHERE notification_id = ?",
            (damaged, identity),
        )
    with pytest.raises(DeliveryRefusal) as failure:
        EventStore(path)
    assert failure.value.code == "replay_incompatible"
    with closing(sqlite3.connect(path)) as connection:
        assert connection.execute(select, (identity,)).fetchone() == (damaged,)


@pytest.mark.parametrize("field", ["request_id", "task_id"])
def test_outcome_correlation_is_verified_again_on_reopen(tmp_path: Path, field: str) -> None:
    """Reject an outcome that now refers to a different request or task."""
    path = tmp_path / "hub.db"
    key = _seed(path)
    outcome = {"request_id": "req-1", "task_id": "T-1"}
    with EventStore(path) as store:
        store.delivery.advance(
            key,
            stage="boundary_delivered",
            mutation_id="boundary-1",
            mutation_digest="b" * 64,
            actor="P/receiver",
            source="recipient",
            evidence={"boundary": "turn-1"},
        )
        store.delivery.advance(
            key,
            stage="failed",
            mutation_id="failure-1",
            mutation_digest="f" * 64,
            actor="P/receiver",
            source="recipient",
            evidence=outcome,
        )
    with EventStore(path) as store:
        store.delivery.verify_replay()
    _change_event(path, 4, {"evidence": {**outcome, field: "different"}})
    with pytest.raises(DeliveryRefusal) as failure:
        EventStore(path)
    assert failure.value.code == "replay_incompatible"


def test_replay_refuses_noncanonical_kind_under_case_insensitive_collation(tmp_path: Path) -> None:
    """Accept only exact event names even when SQLite returns a case-insensitive match."""
    path = tmp_path / "hub.db"
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute(
            "CREATE TABLE events (seq INTEGER PRIMARY KEY AUTOINCREMENT, "
            "ts REAL NOT NULL, kind TEXT COLLATE NOCASE NOT NULL, payload TEXT NOT NULL)"
        )
    _seed(path)
    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("UPDATE events SET kind = upper(kind) WHERE seq = 1")
    with pytest.raises(DeliveryRefusal, match="event kind is unknown") as failure:
        EventStore(path)
    assert failure.value.code == "replay_incompatible"


@pytest.mark.parametrize("field", ["request_id", "task_id"])
def test_boundary_evidence_cannot_change_its_delivery_on_reopen(tmp_path: Path, field: str) -> None:
    """Accept an omitted identifier but refuse a conflicting identifier in the same row."""
    path = tmp_path / "hub.db"
    key = _seed(path)
    with EventStore(path) as store:
        store.delivery.advance(
            key,
            stage="boundary_delivered",
            mutation_id="boundary-1",
            mutation_digest="b" * 64,
            actor="P/receiver",
            source="recipient",
            evidence={"boundary": "turn-1"},
        )
    with EventStore(path) as reopened:
        reopened.delivery.verify_replay()
    _change_event(path, 3, {"evidence": {"boundary": "turn-1", field: "different"}})
    with pytest.raises(DeliveryRefusal) as failure:
        EventStore(path)
    assert failure.value.code == "replay_incompatible"
