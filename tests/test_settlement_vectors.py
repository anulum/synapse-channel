# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the kept vectors of the settlement messages still hold
"""Other programs read these vectors, so the code has to go on agreeing with them.

A real hub wrote them (``tests/_generate_settlement_vectors.py``). Here the bundles are read
with the reader of the page, and the rows are read back into a new journal.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import bundle_page_reader as page
from synapse_channel.core.coordination_settlement import (
    CoordinationSettlementLedger,
    compute_admission_digest,
)
from synapse_channel.core.forensic_bundle import verify_forensic_bundle
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.settlement_requests import (
    SettlementRequestError,
    decode_admission_request,
    decode_custody_request,
    decode_settlement_query,
    decode_withdrawal_request,
)
from synapse_channel.core.signature_suite import TrustedKey

DOCUMENT = json.loads(
    (Path(__file__).parent / "fixtures" / "waist" / "settlement_v2_vectors.json").read_text(
        encoding="utf-8"
    )
)
JOURNALS = {journal["name"]: journal for journal in DOCUMENT["journals"]}
((KEY_ID, SUITE, PUBLIC),) = (
    (key["key_id"], key["suite"], base64.urlsafe_b64decode(key["public_key"]))
    for key in DOCUMENT["trust"]["keys"]
)
DECODERS = {
    "operation_admission": decode_admission_request,
    "operation_custody": decode_custody_request,
    "operation_custody_withdrawal": decode_withdrawal_request,
    "operation_settlement": decode_settlement_query,
}
REFUSALS = {
    "before-the-end": "attempt_not_ended",
    "old-observation": "stale_state",
    "by-the-executor": "actor_forbidden",
    "unknown-field": "invalid_request",
    "another-admission": "admission_digest_mismatch",
    "same-verdict": "redundant_verdict",
    "later-admission": "admission_digest_mismatch",
    "unclear": "observation_not_decisive",
    "not-admitted": "no_admitted_row",
    "third-verdict": "correction_limit_reached",
    "nothing-kept": "no_retained_custody",
}


def exchanges() -> Iterator[dict[str, Any]]:
    """Yield every exchange of both journals."""
    for journal in JOURNALS.values():
        yield from journal["exchanges"]


@pytest.mark.parametrize("name", sorted(JOURNALS))
def test_each_bundle_verifies_and_holds_the_rows(name: str) -> None:
    """The reader of the page and the verifier of the package both accept the bundle."""
    journal = JOURNALS[name]
    rows = page.read_rows(journal["bundle"], PUBLIC)
    verified = verify_forensic_bundle(journal["bundle"], {KEY_ID: TrustedKey(SUITE, PUBLIC)})
    assert verified.bundle_digest == page.digest_of(journal["bundle"])
    assert (verified.level, verified.suite, verified.stub_count) == ("full", page.HYBRID, 0)
    assert verified.scope == f"attempt:op-1:{journal['attempt_id']}"
    for exchange in journal["exchanges"]:
        seq = exchange["answer"]["seq"]
        assert exchange["journal"] == rows.get(seq), exchange["name"]


def test_every_admission_has_the_published_digest() -> None:
    """Twelve members, sorted, without white space; the protocol of the page and the code."""
    covered = 0
    for exchange in exchanges():
        if exchange["type"] != "operation_admission" or exchange["journal"] is None:
            continue
        row = exchange["journal"]["row"]
        members = {key: row[key] for key in row if key not in ("task_id", "schema")}
        kept = members.pop("admission_sha256")
        message = page.canonical({"domain": row["schema"], **members})
        assert len(members) == 11
        assert hashlib.sha256(message).hexdigest() == kept == compute_admission_digest(row)
        assert exchange["answer"]["admission_sha256"] == kept
        covered += 1
    assert covered == 4


@pytest.mark.parametrize("name", sorted(JOURNALS))
def test_the_verified_observation_names_the_declared_content(name: str) -> None:
    """A reader can compare what was observed with what was declared, digest by digest."""
    rows = [entry["row"] for entry in page.read_rows(JOURNALS[name]["bundle"], PUBLIC).values()]
    ((declared, observed),) = (
        (row["sha256"], seen["evidence"])
        for row in rows
        for seen in rows
        if "snapshot_epoch" in row and seen.get("result") == "verified"
    )
    assert observed == {"observed_sha256": declared, "requested_sha256": declared}


def test_the_requests_decode_and_the_refusals_leave_no_row() -> None:
    """Only the request with an unknown field does not decode."""
    refused = {}
    for exchange in exchanges():
        decode, answer = DECODERS[exchange["type"]], exchange["answer"]
        if exchange["name"] == "unknown-field":
            with pytest.raises(SettlementRequestError):
                decode(exchange["request"])
        else:
            decode(exchange["request"])
        if answer["answer"] not in ("recorded", "already_recorded", "status"):
            refused[exchange["name"]] = answer["answer"]
            assert (answer["seq"], exchange["journal"]) == (0, None)
    assert refused == REFUSALS


@pytest.mark.parametrize("name", sorted(JOURNALS))
def test_the_rows_give_the_same_status_in_a_new_journal(name: str, tmp_path: Path) -> None:
    """What the hub said last about the attempt follows from the rows of the bundle alone."""
    journal = JOURNALS[name]
    said = journal["exchanges"][-1]["answer"]
    assert said["answer"] == "status"
    store = EventStore(tmp_path / "again.db")
    try:
        for seq, event in sorted(page.read_rows(journal["bundle"], PUBLIC).items()):
            assert store.append(event["kind"], event["row"], durable=True) == seq
        ledger = CoordinationSettlementLedger(store)
        status = ledger.settlement_status("op-1", journal["attempt_id"])
        state = ledger.attempt_state("op-1", journal["attempt_id"])
    finally:
        store.close()
    assert (status.eligible, status.reason) == (said["eligible"], said["reason"])
    assert (status.admission_sha256, status.admission_count) == (
        said["admission_sha256"],
        said["admission_index"],
    )
    assert (status.latest_observation_seq, status.custody_disposition, state) == (
        said["observation_seq"],
        said["custody_disposition"],
        said["attempt_state"],
    )
