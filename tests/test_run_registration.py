# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests of the registration record of one governed run
"""Check the record against its schema and its shared vectors, and give it to a real hub."""

from __future__ import annotations

import copy
import hashlib
import json
import sqlite3
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

import jsonschema
import pytest

from cli_e2e_helpers import isolated_hub, run_cli
from synapse_channel.cli import main
from synapse_channel.core.aef_canonical import IJSON_MAX_INTEGER, canonical_json
from synapse_channel.core.plan_spine import bind_plan_spine
from synapse_channel.core.run_registration import (
    RUN_REGISTRATION_CONTRACT,
    RUN_ROLES,
    run_registration_fault,
)

_ROOT = Path(__file__).resolve().parents[1]
_SCHEMA = json.loads(
    (_ROOT / f"docs/contracts/closed/{RUN_REGISTRATION_CONTRACT}.schema.json").read_text("utf-8")
)
_VECTORS = json.loads(
    (_ROOT / "tests/fixtures/run_registration_v1_vectors.json").read_text("utf-8")
)["vectors"]
_ACCEPTED = json.loads(_VECTORS[0]["canonical"])
_SENTENCE = "Task 'suite-registered' registration of a run is refused: "


def _record(**changes: Any) -> dict[str, Any]:
    """Return a copy of the accepted record; ``changes`` replace fields of it."""
    return {**copy.deepcopy(_ACCEPTED), **changes}


def _bind(record: Mapping[str, Any], **more: Any) -> tuple[str | None, str | None]:
    """Present ``record`` with its task and item; return the kept digest and the refusal."""
    presented = {"task_id": "suite-registered", "plan_item": "ABC-1", **more}
    spine, reason = bind_plan_spine(intake_doc=dict(record), **presented)
    return None if spine is None else spine.registration_sha256, reason


def _objects(value: Mapping[str, Any], place: tuple[str, ...] = ()) -> Iterator[tuple[str, ...]]:
    """Yield the place of every object of a record, the record itself first."""
    yield place
    for name, inner in value.items():
        if isinstance(inner, dict):
            yield from _objects(inner, (*place, name))


def _at(record: dict[str, Any], place: tuple[str, ...]) -> dict[str, Any]:
    """Return the object at ``place`` of ``record``."""
    for name in place:
        record = record[name]
    return record


@pytest.mark.parametrize("vector", _VECTORS, ids=lambda vector: vector["name"])
def test_the_shared_vectors_get_the_agreed_answer(vector: dict[str, Any]) -> None:
    """The bytes are canonical, and a refusal names the place in the contract's words."""
    record, raw = json.loads(vector["canonical"]), vector["canonical"].encode()
    assert canonical_json(record) == raw
    assert hashlib.sha256(raw).hexdigest() == vector["sha256"]

    digest, reason = _bind(record)

    if vector["refused"] is None:
        assert (digest, reason) == (vector["sha256"], None)
    else:
        assert (digest, reason) == (None, f"{_SENTENCE}{vector['refused']}.")


def test_no_field_may_be_missing_and_none_may_be_added() -> None:
    """At every level the check and the published schema give the same answer."""
    schema = jsonschema.Draft202012Validator(_SCHEMA)
    assert schema.is_valid(_ACCEPTED)
    tried = 0
    for place in _objects(_ACCEPTED):
        for name in (*_at(_record(), place), None):
            record = _record()
            changed = _at(record, place)
            if name is None:
                changed["unknown"] = 1
            else:
                del changed[name]
            fault = run_registration_fault(record)
            assert fault is not None
            assert "unknown" not in fault
            assert (".".join((*place, name)) in fault) if name else ("does not name" in fault)
            assert not schema.is_valid(record), (place, name)
            tried += 1
    assert tried == 53


@pytest.mark.parametrize(
    ("place", "value"),
    [
        ("run_id", ""),
        ("run_id", "x" * 257),
        ("run_id", 1),
        ("level", "isolated"),
        ("trust_root", "c" * 64),
        ("trust_root.expires_at_ms", 0),
        ("trust_root.expires_at_ms", IJSON_MAX_INTEGER + 1),
        ("trust_root.expires_at_ms", True),
        ("intent_sha256", "a" * 63),
        ("intent_sha256", "a" * 64 + "\n"),
        ("candidate.id", "a" * 41),
        ("candidate.id", "a" * 40 + "\n"),
        ("candidate.id", "a" * 64 + "\n"),
        ("roles.observer", "OBSERVE"),
        ("roles.observer", "OBSERVE/two words"),
        ("roles.observer", "OBSERVE/one\n"),
        ("roles.observer", "A/" + "b" * 255),
        ("custody.max_request_bytes", "1048576"),
        ("limits.attempts", 0),
        ("limits.attempts", 3),
    ],
)
def test_a_value_of_another_form_is_refused_at_its_place(place: str, value: object) -> None:
    """The refusal names the field and repeats nothing of the value; the schema agrees."""
    *outer, name = place.split(".")
    record = _record()
    _at(record, tuple(outer))[name] = value
    assert (run_registration_fault(record) or "").startswith(f"{place} ")
    assert not jsonschema.Draft202012Validator(_SCHEMA).is_valid(record)


def test_the_longest_and_the_largest_values_are_accepted() -> None:
    """The limits themselves belong to the contract."""
    record = _record(run_id="ž" * 256, rules="line\nbreak")
    record["trust_root"]["expires_at_ms"] = IJSON_MAX_INTEGER
    record["custody"]["max_request_bytes"] = 1
    record["candidate"]["id"] = "a" * 64
    record["limits"]["attempts"] = 1
    assert run_registration_fault(record) is None
    assert jsonschema.Draft202012Validator(_SCHEMA).is_valid(record)
    assert tuple(_SCHEMA["properties"]["roles"]["required"]) == RUN_ROLES


def test_a_record_of_another_task_or_item_is_refused() -> None:
    """One record belongs to one task, also when the item was kept by an earlier write."""
    digest = _VECTORS[0]["sha256"]
    assert _bind(_ACCEPTED, task_id="other") == (
        None,
        "Task 'other' registration of a run is refused: it names another task.",
    )
    assert _bind(_ACCEPTED, plan_item="ABC-2")[1] == f"{_SENTENCE}it names another plan item."
    kept = {"task_id": "suite-registered", "current_item": "ABC-1", "current_digest": digest}
    assert bind_plan_spine(intake_doc=_record(), **kept) == (None, None)
    changed = bind_plan_spine(intake_doc=_record(run_id="run-2"), **kept)
    assert changed[1] is not None
    assert "does not match the intake document" in changed[1]


def test_an_intake_document_of_another_kind_is_not_read() -> None:
    """Only a document that calls itself a registration of a run must be one."""
    for contract in (None, "synapse.run-registration.v2", 1):
        digest, reason = _bind({"contract": contract, "note": "anything"})
        assert reason is None
        assert digest is not None


def test_the_command_registers_a_run_with_a_hub(tmp_path: Path) -> None:
    """The hub keeps the digest, refuses a second record, and says why."""
    named = tmp_path / "run.json"
    declare = ("task", "declare", "suite-registered", "--title", "One governed change")
    with isolated_hub(tmp_path) as hub:

        def present(text: str, item: str = "ABC-1") -> tuple[int, str]:
            named.write_text(text, encoding="utf-8")
            done = run_cli(
                *(*declare, "--plan-item", item, "--intake-doc", str(named)), uri=hub.uri
            )
            return done.returncode, done.output

        code, said = present(json.dumps(_record(run_id="")))
        assert (code, "run_id has a value" in said) == (1, True), said
        code, said = present(json.dumps(_ACCEPTED, indent=2))
        assert code == 0, said
        code, said = present(json.dumps(_record(run_id="run-2")))
        assert (code, "does not match the intake document" in said) == (1, True), said
    journal = sqlite3.connect(hub.db_path)
    try:
        rows = journal.execute("SELECT payload FROM events WHERE kind = 'ledger_task'").fetchall()
    finally:
        journal.close()
    kept = [json.loads(row[0]) for row in rows]
    assert [(task["plan_item"], task["registration_sha256"]) for task in kept] == [
        ("ABC-1", _VECTORS[0]["sha256"])
    ]


@pytest.mark.parametrize(
    "text", ["", "[]", '{"a": 1, "a": 2}', '{"a": 1.5}', '{"a": "' + "x" * 65536 + '"}']
)
def test_the_command_reads_one_strict_object(
    text: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file with anything else is refused before the hub is asked."""
    named = tmp_path / "run.json"
    named.write_text(text, encoding="utf-8")
    assert main(["task", "declare", "T", "--plan-item", "A", "--intake-doc", str(named)]) == 2
    assert "cannot read the intake document" in capsys.readouterr().err
