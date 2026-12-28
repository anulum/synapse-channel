# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the closed forms of the four settlement requests
"""A settlement request has exactly its fields, and each field exactly its form."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import pytest

from synapse_channel.core.settlement_requests import (
    MAX_INTEGER,
    MAX_KEY,
    MAX_WITHDRAWAL_REASON,
    SettlementRequestError,
    decode_admission_request,
    decode_custody_request,
    decode_settlement_query,
    decode_withdrawal_request,
)

ENVELOPE = {"sender": "ADM/r", "target": "System", "type": "t", "payload": "", "timestamp": 1.0}
ATTEMPT = {"task_id": "T1", "operation_id": "op-1", "attempt_id": "a" * 32}
ADMISSION = {
    **ATTEMPT,
    "observation_seq": 7,
    "admission_index": 0,
    "parent_generation": 0,
    "verdict": "admitted",
    "reason": "",
    "evidence_bundle_sha256": "5" * 64,
    "statement_sha256": "6" * 64,
    "idem_key": "k",
}
CUSTODY = {
    **ATTEMPT,
    "admission_sha256": "7" * 64,
    "candidate_id": "commit:" + "1" * 40,
    "custody_id": "result-" + "2" * 32,
    "manifest_sha256": "3" * 64,
    "request_sha256": "4" * 64,
    "idem_key": "k",
}
WITHDRAWAL = {**ATTEMPT, "admission_sha256": "7" * 64, "reason": "moved", "idem_key": "k"}
QUERY = {"operation_id": "op-1", "attempt_id": "a" * 32}

Decoder = Callable[[Mapping[str, Any]], object]
REQUESTS: dict[str, tuple[Decoder, dict[str, Any]]] = {
    "admission": (decode_admission_request, ADMISSION),
    "custody": (decode_custody_request, CUSTODY),
    "withdrawal": (decode_withdrawal_request, WITHDRAWAL),
    "query": (decode_settlement_query, QUERY),
}


@pytest.mark.parametrize("name", REQUESTS)
def test_a_right_request_keeps_every_field_as_it_stands(name: str) -> None:
    """The envelope of the connection is passed over; the fields arrive unchanged."""
    decode, right = REQUESTS[name]
    request = decode({**ENVELOPE, **right})
    assert {field: getattr(request, field) for field in right} == right


@pytest.mark.parametrize("name", REQUESTS)
def test_a_request_without_a_field_or_with_another_one_is_refused(name: str) -> None:
    """Take away each field in turn, then add one that the request does not know."""
    decode, right = REQUESTS[name]
    for field in right:
        with pytest.raises(SettlementRequestError, match=f"lacks {field}"):
            decode({key: value for key, value in right.items() if key != field})
    with pytest.raises(SettlementRequestError, match="does not know"):
        decode({**right, "authenticated": True})


WRONG: dict[str, tuple[str, tuple[Any, ...]]] = {
    "task_id": ("admission", ("", "T\n", "T" * 257, 1, None)),
    "operation_id": ("admission", ("", "op 1", "op-1\n", "o" * 129, 1)),
    "attempt_id": ("query", ("a" * 31, "a" * 33, "A" * 32, "a" * 32 + "\n", 1)),
    "observation_seq": ("admission", (0, -1, True, 1.0, "7", MAX_INTEGER + 1)),
    "admission_index": ("admission", (-1, False, "0", None)),
    "parent_generation": ("admission", (-1, 0.0, None)),
    "verdict": ("admission", ("Admitted", "", None, ["admitted"])),
    "reason": ("admission", ("not empty", None, 0)),
    "evidence_bundle_sha256": ("admission", ("5" * 63, "G" * 64, "5" * 64 + "\n", None)),
    "statement_sha256": ("admission", ("", "sha256:" + "6" * 57)),
    "idem_key": ("custody", ("", " ", "k" * (MAX_KEY + 1), "k\x00", None)),
    "admission_sha256": ("custody", ("7" * 65, None)),
    "candidate_id": ("custody", ("1" * 40, "commit:" + "1" * 39, "tree:" + "1" * 40)),
    "custody_id": ("custody", ("2" * 32, "result-" + "2" * 31)),
    "manifest_sha256": ("custody", ("3" * 63,)),
    "request_sha256": ("custody", ("4" * 63,)),
}
"""For each field a request that has it, and values that the field cannot have."""


@pytest.mark.parametrize("field", WRONG)
def test_a_field_of_the_wrong_form_is_named(field: str) -> None:
    """The refusal says which field is wrong and never repeats the value."""
    name, values = WRONG[field]
    decode, right = REQUESTS[name]
    for value in values:
        with pytest.raises(SettlementRequestError) as refused:
            decode({**right, field: value})
        words = "empty reason" if field == "reason" else field
        assert words in str(refused.value), (value, refused.value)


def test_a_refusal_needs_a_reason_of_one_word() -> None:
    """Only the form of the reason is checked; the word belongs to who refuses."""
    refused = {**ADMISSION, "verdict": "refused"}
    longest = "a" * 64
    for word in ("effect_absent", "x9", longest):
        assert decode_admission_request({**refused, "reason": word}).reason == word
    for wrong in ("", "Effect", "two words", "9x", f"{longest}a", "word\n", None):
        with pytest.raises(SettlementRequestError, match="reason must be one lower-case word"):
            decode_admission_request({**refused, "reason": wrong})


def test_a_withdrawal_says_in_words_why() -> None:
    """The reason is a sentence for a person: bounded, and on one line."""
    longest = "ä" * MAX_WITHDRAWAL_REASON
    assert decode_withdrawal_request({**WITHDRAWAL, "reason": longest}).reason == longest
    for text in ("", "  ", f"{longest}a", "two\nlines", "\x7f", 3):
        with pytest.raises(SettlementRequestError, match="reason"):
            decode_withdrawal_request({**WITHDRAWAL, "reason": text})
