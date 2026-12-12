# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — planning-event reader, chain, and frozen vectors
"""A planning event is signed, chained, and free of authority."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from invalid_arguments import invalid_arguments
from synapse_channel.contracts.planning_event import (
    DOMAIN,
    PlanningEventError,
    event_digest,
    read_chain,
    read_event,
    rebuild_index,
    signed_message,
    upcast,
)
from synapse_channel.core.signature_suite import SUITE_ED25519, SuiteKey, b64

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "waist" / "planning_event_v1_vectors.json"
SEED = bytes(range(1, 33))


def _document() -> dict[str, Any]:
    return cast(dict[str, Any], json.loads(FIXTURE.read_text(encoding="utf-8")))


def _keys() -> dict[str, tuple[str, bytes]]:
    key = SuiteKey(SUITE_ED25519, SEED)
    return {key.key_id(): (key.suite, key.public_bytes())}


def test_frozen_vectors_read_and_rebuild_one_index() -> None:
    document = _document()
    events = [entry["document"] for entry in document["events"]]
    read = read_chain(events, _keys())
    index = rebuild_index(read)
    assert hashlib.sha256(index).hexdigest() == document["index_sha256"]
    assert rebuild_index(read) == index
    assert read[0]["prev"] is None
    assert read[1]["prev"] == event_digest(events[0])
    assert read[1]["kind"] == "state_derived"


def _resign(document: dict[str, Any]) -> dict[str, Any]:
    key = SuiteKey(SUITE_ED25519, SEED)
    bare = {name: value for name, value in document.items() if name != "signature"}
    signature = key.sign(DOMAIN, signed_message(bare))
    bare["signature"] = {"suite": key.suite, "key_id": key.key_id(), "signature": b64(signature)}
    return bare


def test_python_checker_accepts_the_fixture() -> None:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT / "src")
    subprocess.run(
        [sys.executable, "tools/planning_event_vectors.py", "--check"],
        cwd=ROOT,
        check=True,
        env=env,
    )


def test_unsigned_broken_and_underived_events_are_refused() -> None:
    document = _document()
    keys = _keys()
    created = document["events"][0]["document"]
    named = {item["name"]: item for item in document["negatives"]}
    with pytest.raises(PlanningEventError, match="unsigned event"):
        read_event(named["unsigned"]["document"], previous=None, keys=keys)
    with pytest.raises(PlanningEventError, match="broken prev"):
        read_event(named["broken_prev"]["document"], previous=created, keys=keys)
    with pytest.raises(PlanningEventError, match="state without a derivation"):
        read_event(named["underived"]["document"], previous=created, keys=keys)


def test_version_zero_upcasts_without_changing_the_input_or_adding_a_field() -> None:
    stored = {"schema_version": 0, "id": "same"}
    lifted = upcast(stored)
    again = upcast(stored)
    assert stored["schema_version"] == 0
    assert lifted == again == {"schema_version": 1, "id": "same"}
    assert upcast({"schema_version": 1, "id": "same"})["schema_version"] == 1
    with pytest.raises(PlanningEventError, match="unknown schema version"):
        upcast({"schema_version": 2})
    with pytest.raises(PlanningEventError, match="schema_version must be an integer"):
        upcast({"schema_version": True})


def test_a_body_that_grants_is_refused_and_a_bad_shape_is_named(
    pytestconfig: pytest.Config,
) -> None:
    document = _document()
    granted = _resign({**document["events"][0]["document"], "body": {"approve": True}})
    with pytest.raises(PlanningEventError, match="no authority"):
        read_event(granted, previous=None, keys=_keys())
    timed = _resign(
        {**document["events"][0]["document"], "body": {"title": "spine"}, "at_ms": True}
    )
    with pytest.raises(PlanningEventError, match="at_ms"):
        read_event(timed, previous=None, keys=_keys())
    bad: Any = {"not": "a list"}
    with pytest.raises(PlanningEventError, match="chain must be a list"):
        with invalid_arguments(pytestconfig, "contracts.planning_event", "events"):
            read_chain(bad, _keys())
    bad_event: Any = "event"
    with pytest.raises(PlanningEventError, match="event must be an object"):
        with invalid_arguments(pytestconfig, "contracts.planning_event", "event"):
            read_event(bad_event, previous=None, keys=_keys())


def test_malformed_fields_and_a_broken_chain_are_named() -> None:
    document = _document()
    created = document["events"][0]["document"]
    derived = document["events"][1]["document"]
    digest = "ab" * 32
    samples = [
        ({**created, "id": "not-a-ulid"}, None, "ULID"),
        ({**created, "item": "nope"}, None, "item must"),
        ({**created, "author": "bad author"}, None, "author"),
        ({**created, "refs": [""]}, None, "refs"),
        ({**created, "refs": "task:T-1"}, None, "refs"),
        ({**created, "body": ["no"]}, None, "body must"),
        ({**created, "kind": "nope"}, None, "unknown enum"),
        ({**created, "prev": digest}, None, "broken prev"),
        ({**created, "at_ms": "now"}, None, "at_ms"),
        ({**created, "at_ms": -1}, None, "at_ms"),
        ({**created, "critical": ["extra"]}, None, "unsupported critical"),
        (
            {**derived, "body": {"derivation": {"source": "nope", "digests": [digest]}}},
            created,
            "derivation",
        ),
        (
            {**derived, "body": {"derivation": {"source": "core", "digests": []}}},
            created,
            "derivation",
        ),
        (
            {**derived, "body": {"derivation": {"source": "core", "digests": ["zz"]}}},
            created,
            "derivation",
        ),
        ({**derived}, None, "broken prev"),
        ({**derived, "item": "ACAACS:SYNAPSE-CHANNEL:PLAN-0002"}, created, "broken prev"),
    ]
    for raw, previous, message in samples:
        with pytest.raises(PlanningEventError, match=message):
            read_event(_resign(raw), previous=previous, keys=_keys())
    signed = _resign(dict(created))
    signed["signature"] = {"suite": 1, "key_id": "k", "signature": "x"}
    with pytest.raises(PlanningEventError, match="unsigned event"):
        read_event(signed, previous=None, keys=_keys())
    unknown = _resign(dict(created))
    unknown["signature"]["key_id"] = "missing"
    with pytest.raises(PlanningEventError, match="unknown author key"):
        read_event(unknown, previous=None, keys=_keys())
    mismatched = _resign(dict(created))
    mismatched["signature"]["suite"] = "other"
    with pytest.raises(PlanningEventError, match="unknown author key"):
        read_event(mismatched, previous=None, keys=_keys())
    garbled = _resign(dict(created))
    garbled["signature"]["signature"] = "!!!!"
    with pytest.raises(PlanningEventError, match="unsigned event"):
        read_event(garbled, previous=None, keys=_keys())
    flipped = _resign(dict(created))
    text = flipped["signature"]["signature"]
    flipped["signature"]["signature"] = ("A" if text[0] != "A" else "B") + text[1:]
    with pytest.raises(PlanningEventError, match="signature does not verify"):
        read_event(flipped, previous=None, keys=_keys())
