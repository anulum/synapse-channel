# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — released public multi-hub views stay frozen and compose
"""Every released public view stays available and frozen, and an older follower reads a newer one.

View ``public-v3`` serves one more field than ``public-v2``: ``dead_lettered`` on an immediate
delivery receipt, which the fleet-health dead-letter count reads. A view that grows is not
covered by upgrading followers first, because a follower that stored a row under the older
view would compare it with the newer row and see a difference. So every released view stays
callable by version and frozen to the recorded tables in
``tests/fixtures/released_public_views.json``, and an older follower's own view of a newer row
is exactly the row it would have read before.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from synapse_channel.core.delivery_receipts import immediate_receipt_payload
from synapse_channel.core.fleet_health import build_local_fleet_health
from synapse_channel.core.journal import EventKind
from synapse_channel.core.multihub_equivocation import (
    event_fingerprint,
    validate_content_bound_batch,
)
from synapse_channel.core.multihub_merge import HubEvent, tag_events
from synapse_channel.core.multihub_public_view import (
    PUBLIC_VIEW_VERSION,
    PUBLIC_VIEW_VERSIONS,
    is_withheld,
    public_event_view,
)
from synapse_channel.core.persistence import EventStore, StoredEvent

_ROOT = Path(__file__).resolve().parent.parent
_RECORD = _ROOT / "tests" / "fixtures" / "released_public_views.json"
_PEER = "syn-b"
_UNLISTED = "a_kind_added_tomorrow"
_KINDS = sorted(
    {value for name, value in vars(EventKind).items() if name.isupper() and isinstance(value, str)}
    | {_UNLISTED}
)


def _recorded_views() -> dict[str, dict[str, Any]]:
    """Return the recorded table of every released view."""
    document = json.loads(_RECORD.read_text(encoding="utf-8"))
    assert set(document) == {"schema_version", "views"}
    assert document["schema_version"] == "synapse-public-views.v1"
    views = document["views"]
    assert tuple(views) == PUBLIC_VIEW_VERSIONS, "record every released view, oldest first"
    return dict(views)


def _probe_keys() -> set[str]:
    """Return every recorded field plus private and neighbouring keys no view may pass."""
    keys = {"request_key", "quota_principal", "via_peer", "target", "recipients", "reason"}
    for table in _recorded_views().values():
        for fields in table["served_fields"].values():
            keys.update(fields)
    return keys


def _expected(
    table: dict[str, Any], version: str, kind: str, payload: dict[str, Any]
) -> dict[str, Any]:
    """Return what the recorded table says ``version`` serves for one probe payload."""
    if kind in table["whole_kinds"]:
        return payload
    if kind in table["served_fields"]:
        return {key: payload[key] for key in table["served_fields"][kind] if key in payload}
    if kind in table["operation_kinds"]:
        private = set(table["operation_private_fields"])
        return {key: value for key, value in payload.items() if key not in private}
    return {"_withheld": version}


def test_an_immediate_receipt_serves_its_dead_letter_flag_only_from_public_v3() -> None:
    """``public-v3`` adds ``dead_lettered`` to the immediate receipt and to no other kind."""
    receipts = (
        EventKind.DELIVERY_RECEIPT_IMMEDIATE,
        EventKind.DELIVERY_RECEIPT_DEFERRED,
        EventKind.DELIVERY_RECEIPT_EXPIRED,
        EventKind.DELIVERY_RECEIPT_REQUESTED,
    )
    payload = {"delivered": False, "message_seq": 4, "dead_lettered": True, "target": "bob"}
    for kind in receipts:
        event = StoredEvent(seq=1, ts=1.0, kind=kind, payload=payload)
        assert set(public_event_view(event, version="public-v2").payload) == {
            "delivered",
            "message_seq",
        }
        expected = {"delivered", "message_seq"}
        if kind == EventKind.DELIVERY_RECEIPT_IMMEDIATE:
            expected.add("dead_lettered")
        assert set(public_event_view(event, version="public-v3").payload) == expected, kind


@pytest.mark.parametrize("version", PUBLIC_VIEW_VERSIONS)
def test_every_released_view_serves_exactly_its_recorded_table(version: str) -> None:
    """Probe every kind: each released view matches its recorded table, field for field."""
    table = _recorded_views()[version]
    payload = dict.fromkeys(_probe_keys(), "probe")
    for kind in _KINDS:
        view = public_event_view(
            StoredEvent(seq=5, ts=5.5, kind=kind, payload=payload), version=version
        )
        assert view.payload == _expected(table, version, kind, payload), (version, kind)
        assert (view.seq, view.ts, view.kind) == (5, 5.5, kind)


def test_the_default_view_is_the_current_version_and_an_unknown_one_is_refused() -> None:
    """The default is ``public-v3``; a version nobody released raises ``ValueError``."""
    event = StoredEvent(
        seq=2, ts=2.0, kind=EventKind.DELIVERY_RECEIPT_IMMEDIATE, payload={"dead_lettered": True}
    )
    assert public_event_view(event) == public_event_view(event, version=PUBLIC_VIEW_VERSION)
    with pytest.raises(ValueError, match="unknown public view version 'public-v9'"):
        public_event_view(event, version="public-v9")


def _withheld_kinds() -> frozenset[str]:
    """Return the kinds no released view serves with a payload."""
    served: set[str] = set()
    for table in _recorded_views().values():
        served.update(table["served_fields"], table["operation_kinds"], table["whole_kinds"])
    return frozenset(_KINDS) - served


def _payload_corpus() -> list[dict[str, Any]]:
    """Return every probe key alone, all of them together, the empty payload and both stubs."""
    keys = sorted(_probe_keys() | {"_withheld", "free_text"})
    corpus: list[dict[str, Any]] = [{}, dict.fromkeys(keys, "probe")]
    corpus += [{key: True} for key in keys]
    corpus += [{"_withheld": version} for version in PUBLIC_VIEW_VERSIONS]
    corpus.append({"_withheld": "public-v2", "dead_lettered": True, "request_key": "k"})
    return corpus


@pytest.mark.parametrize("kind", _KINDS)
def test_the_views_compose_across_versions(kind: str) -> None:
    """An older view of a newer row is the older view of the raw row; views are idempotent."""
    for payload in _payload_corpus():
        event = StoredEvent(seq=3, ts=3.0, kind=kind, payload=payload)
        old = public_event_view(event, version="public-v2")
        new = public_event_view(event, version="public-v3")
        assert public_event_view(new, version="public-v2") == old, payload
        assert public_event_view(old, version="public-v2") == old, payload
        assert public_event_view(new, version="public-v3") == new, payload
        if kind in _withheld_kinds():
            assert new.payload == {"_withheld": "public-v3"}
            assert old.payload == {"_withheld": "public-v2"}
            assert public_event_view(old, version="public-v3").payload == new.payload


def test_a_stub_of_every_released_view_is_withheld_and_nothing_else_is() -> None:
    """A stub stored under an older view stays recognisable; a look-alike never is."""
    for version in PUBLIC_VIEW_VERSIONS:
        stub = StoredEvent(seq=1, ts=1.0, kind=EventKind.CHAT, payload={"_withheld": version})
        assert is_withheld(stub), version
    for payload in (
        {"_withheld": "public-v9"},
        {"_withheld": "public-v3", "text": "x"},
        {"text": "public-v3"},
        {},
    ):
        assert not is_withheld(StoredEvent(seq=1, ts=1.0, kind=EventKind.CHAT, payload=payload))


def _dead_letter_journal(path: Path) -> tuple[StoredEvent, ...]:
    """Return an owner's journal with a dead-lettered immediate receipt and a withheld kind."""
    store = EventStore(path)
    store.append(
        EventKind.DELIVERY_RECEIPT_IMMEDIATE,
        immediate_receipt_payload(
            sender="alice",
            target="bob",
            message_id=7,
            message_seq=1,
            delivered=False,
            recipients=(),
            reason="no live recipient",
            dead_lettered=True,
        ),
    )
    store.append(EventKind.OPERATOR_RELAY, {"approver_principal": "op:alice"})
    store.append(EventKind.TASK_UPDATE, {"task_id": "t1", "status": "open", "via_peer": "syn-c"})
    rows = tuple(store.read_all())
    store.close()
    return rows


def test_an_older_follower_reads_a_public_v3_owner_as_it_read_a_public_v2_owner(
    tmp_path: Path,
) -> None:
    """A ``public-v2`` follower's own view of ``public-v3`` rows is the ``public-v2`` history."""
    raw = _dead_letter_journal(tmp_path / "owner.db")
    served_by_old_owner = tuple(public_event_view(event, version="public-v2") for event in raw)
    served_by_new_owner = tuple(public_event_view(event, version="public-v3") for event in raw)
    assert served_by_new_owner[0].payload["dead_lettered"] is True
    read_by_old_follower = tuple(
        public_event_view(event, version="public-v2") for event in served_by_new_owner
    )

    assert read_by_old_follower == served_by_old_owner
    old_tagged = tag_events(_PEER, served_by_old_owner)
    new_tagged = tag_events(_PEER, read_by_old_follower)
    assert [event_fingerprint(e) for e in old_tagged] == [event_fingerprint(e) for e in new_tagged]
    staged: dict[tuple[str, int], HubEvent] = {}
    validate_content_bound_batch(staged, old_tagged, peer_id=_PEER, after_seq=0)
    validate_content_bound_batch(staged, new_tagged, peer_id=_PEER, after_seq=0)


def test_fleet_health_sees_a_mirrored_dead_letter_only_through_public_v3(tmp_path: Path) -> None:
    """The dead-letter count of a mirror needs the flag ``public-v3`` serves."""
    raw = _dead_letter_journal(tmp_path / "owner.db")
    newer = [public_event_view(event, version="public-v3") for event in raw]
    older = [public_event_view(event, version="public-v2") for event in raw]

    seen = build_local_fleet_health(newer, generated_at=10.0)
    unseen = build_local_fleet_health(older, generated_at=10.0)

    assert (seen.dead_lettered_messages, seen.level) == (1, "amber")
    assert (unseen.dead_lettered_messages, unseen.level) == (0, "green")


def test_the_view_versions_are_pinned_and_the_served_bit_is_documented() -> None:
    """The versions are a reviewed change, and the docs name the bit ``public-v3`` adds."""
    assert PUBLIC_VIEW_VERSIONS == ("public-v2", "public-v3")
    assert PUBLIC_VIEW_VERSION == "public-v3"
    text = (_ROOT / "docs" / "multi-hub-sync.md").read_text(encoding="utf-8")
    row = next(
        line for line in text.splitlines() if line.startswith("| `delivery_receipt_immediate`")
    )
    assert "`dead_lettered`" in row and "public-v3" in row
    assert '{"_withheld": "public-v3"}' in text
