# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — a homogeneous approval batch is granted whole or not at all
"""A batch of reversible approvals is checked before any note is written."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from invalid_arguments import invalid_arguments
from synapse_channel.core.aef_canonical import canonical_json
from synapse_channel.core.approval_batch import (
    BatchDecision,
    OpenApproval,
    decide_homogeneous_batch,
)
from synapse_channel.core.approvals import parse_approval_note
from synapse_channel.core.persistence import EventStore

_ONE = "a" * 64
_TWO = "b" * 64
_TEMPLATE = "c" * 64


def _item(
    digest: str,
    *,
    effect_class: str = "reversible",
    template_digest: str = _TEMPLATE,
    scope: str = "project:P",
    tenant_id: str = "P",
    policy_generation: int = 3,
    requested_at: float = 10.0,
    open_: bool = True,
) -> OpenApproval:
    return OpenApproval(
        digest,
        effect_class,
        template_digest,
        scope,
        tenant_id,
        policy_generation,
        requested_at,
        open_,
    )


def _sign(digests: list[str]) -> tuple[bytes, bytes]:
    private = Ed25519PrivateKey.generate()
    signature = private.sign(canonical_json(digests))
    public = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return signature, public


def _decide(
    store: EventStore,
    digests: list[str],
    lookup: dict[str, OpenApproval],
    *,
    signature: bytes | None = None,
    public_key: bytes | None = None,
    max_batch_size: int = 4,
    min_review_seconds: float = 30.0,
    now: float = 100.0,
    approver: str = "P/ada",
) -> BatchDecision:
    signed, key = _sign(digests)
    return decide_homogeneous_batch(
        store,
        approver,
        digests,
        lookup,
        signature=signed if signature is None else signature,
        public_key=key if public_key is None else public_key,
        max_batch_size=max_batch_size,
        min_review_seconds=min_review_seconds,
        now=now,
    )


def _notes(store: EventStore) -> list[dict[str, object]]:
    return [dict(row.payload) for row in store.read_since(0)]


def test_a_clean_batch_journals_each_item_and_names_the_batch(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        lookup = {_ONE: _item(_ONE, requested_at=10.0), _TWO: _item(_TWO, requested_at=40.0)}
        decision = _decide(store, [_ONE, _TWO], lookup, now=100.0, min_review_seconds=30.0)
        notes = _notes(store)
    finally:
        store.close()
    assert decision.granted is True
    assert decision.subjects == (_ONE, _TWO)
    assert decision.review_elapsed == pytest.approx(60.0)
    assert decision.review_fast is False
    assert len(notes) == 2
    parsed = []
    for note in notes:
        item = parse_approval_note(str(note["text"]))
        assert item is not None
        parsed.append(item)
    assert [item["state"] for item in parsed] == ["approved", "approved"]
    assert {item["reason"] for item in parsed} == {f"batch {decision.batch_id}"}
    assert {item["subject"] for item in parsed} == {f"sha256:{_ONE}", f"sha256:{_TWO}"}


def test_a_fast_batch_is_one_dwell_from_the_latest_request(tmp_path: Path) -> None:
    """An old item does not make a batch that only just became whole look reviewed."""
    store = EventStore(tmp_path / "hub.db")
    try:
        lookup = {_ONE: _item(_ONE, requested_at=0.0), _TWO: _item(_TWO, requested_at=90.0)}
        decision = _decide(store, [_ONE, _TWO], lookup, now=100.0, min_review_seconds=30.0)
    finally:
        store.close()
    assert decision.granted is True
    assert decision.review_elapsed == pytest.approx(10.0)
    assert decision.review_fast is True


@pytest.mark.parametrize("effect_class", ["restorable", "one_way", "extend"])
def test_a_restorable_item_refuses_the_whole_batch(tmp_path: Path, effect_class: str) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        lookup = {_ONE: _item(_ONE), _TWO: _item(_TWO, effect_class=effect_class)}
        decision = _decide(store, [_ONE, _TWO], lookup)
        notes = _notes(store)
    finally:
        store.close()
    assert decision.granted is False
    assert decision.reason == "a batch item is not reversible"
    assert notes == []


def test_a_batch_that_mixes_templates_writes_nothing(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        lookup = {_ONE: _item(_ONE), _TWO: _item(_TWO, template_digest="d" * 64)}
        decision = _decide(store, [_ONE, _TWO], lookup)
        notes = _notes(store)
    finally:
        store.close()
    assert decision.reason == "a batch mixes intent templates"
    assert notes == []


def test_a_batch_that_mixes_scope_tenant_or_policy_writes_nothing(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        scope = _decide(
            store, [_ONE, _TWO], {_ONE: _item(_ONE), _TWO: _item(_TWO, scope="project:Q")}
        )
        tenant = _decide(store, [_ONE, _TWO], {_ONE: _item(_ONE), _TWO: _item(_TWO, tenant_id="Q")})
        generation = _decide(
            store, [_ONE, _TWO], {_ONE: _item(_ONE), _TWO: _item(_TWO, policy_generation=4)}
        )
        notes = _notes(store)
    finally:
        store.close()
    assert scope.reason == "a batch mixes scopes"
    assert tenant.reason == "a batch mixes tenants"
    assert generation.reason == "a batch mixes policy generations"
    assert notes == []


def test_a_closed_or_unknown_item_writes_nothing(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        closed = _decide(store, [_ONE], {_ONE: _item(_ONE, open_=False)})
        missing = _decide(store, [_ONE], {})
        notes = _notes(store)
    finally:
        store.close()
    assert closed.reason == missing.reason == "a batch item is not open"
    assert notes == []


def test_a_bad_signature_writes_nothing(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    try:
        decision = _decide(store, [_ONE], {_ONE: _item(_ONE)}, signature=b"x" * 64)
        short = _decide(store, [_ONE], {_ONE: _item(_ONE)}, public_key=b"y" * 16)
        notes = _notes(store)
    finally:
        store.close()
    assert decision.reason == short.reason == "the batch signature does not verify"
    assert notes == []


def test_shape_refusals_write_nothing(tmp_path: Path) -> None:
    store = EventStore(tmp_path / "hub.db")
    lookup = {_ONE: _item(_ONE), _TWO: _item(_TWO)}
    try:
        empty = _decide(store, [], lookup)
        oversized = _decide(store, [_ONE, _TWO], lookup, max_batch_size=1)
        repeated = _decide(store, [_ONE, _ONE], lookup)
        person = _decide(store, [_ONE], {_ONE: _item(_ONE)}, approver="")
        notes = _notes(store)
    finally:
        store.close()
    assert empty.reason == "a batch needs 1 to 4 items"
    assert oversized.reason == "a batch needs 1 to 1 items"
    assert repeated.reason == "a batch item repeats"
    assert person.reason == "the batch needs a person"
    assert notes == []


def test_malformed_fields_are_refused_before_a_write(
    tmp_path: Path, pytestconfig: pytest.Config
) -> None:
    store = EventStore(tmp_path / "hub.db")
    lookup = {_ONE: _item(_ONE)}
    try:
        flagged = _decide(store, [_ONE], lookup, max_batch_size=cast(int, True))
        tiny = _decide(store, [_ONE], lookup, max_batch_size=0)
        with invalid_arguments(pytestconfig, "core.approval_batch", "min_review_seconds"):
            review = _decide(store, [_ONE], lookup, min_review_seconds=cast(float, "no"))
        boolean_review = _decide(store, [_ONE], lookup, min_review_seconds=cast(float, True))
        negative = _decide(store, [_ONE], lookup, min_review_seconds=-1.0)
        beyond = _decide(store, [_ONE], lookup, min_review_seconds=10**400)
        endless = _decide(store, [_ONE], lookup, min_review_seconds=float("inf"))
        late = _decide(store, [_ONE], lookup, now=10**400)
        with invalid_arguments(pytestconfig, "core.approval_batch", "now"):
            clock = _decide(store, [_ONE], lookup, now=cast(float, None))
        digest = _decide(store, ["ZZ"], {})
        with invalid_arguments(
            pytestconfig, "core.approval_batch", "ordered", "ordered", "ordered"
        ):
            alien = _decide(store, cast(list[str], [1]), {})
        generation = _decide(store, [_ONE], {_ONE: _item(_ONE, policy_generation=0)})
        flagged_generation = _decide(
            store, [_ONE], {_ONE: _item(_ONE, policy_generation=cast(int, True))}
        )
        control = _decide(store, [_ONE], lookup, approver="P/\n")
        notes = _notes(store)
    finally:
        store.close()
    assert flagged.reason == tiny.reason == "max_batch_size must be an integer of at least 1"
    assert review.reason == boolean_review.reason == negative.reason == beyond.reason
    assert endless.reason == beyond.reason
    assert review.reason == "min_review_seconds must be a non-negative number"
    assert clock.reason == late.reason == "the decision time must be a number"
    assert digest.reason == alien.reason == "each item digest must be 64 lower-case hex characters"
    assert generation.reason == flagged_generation.reason
    assert generation.reason == "a policy generation must be an integer of at least 1"
    assert control.reason == "the batch needs a person"
    assert notes == []


@pytest.mark.parametrize("position", [0, 1])
@pytest.mark.parametrize("requested_at", [float("nan"), float("inf"), float("-inf"), 10**400])
def test_a_request_without_a_finite_time_ends_the_batch(
    tmp_path: Path, position: int, requested_at: float
) -> None:
    lookup = {_ONE: _item(_ONE), _TWO: _item(_TWO)}
    digest = [_ONE, _TWO][position]
    lookup[digest] = _item(digest, requested_at=requested_at)
    store = EventStore(tmp_path / "hub.db")
    try:
        decision = _decide(store, [_ONE, _TWO], lookup)
        notes = _notes(store)
    finally:
        store.close()
    assert (decision.granted, notes) == (False, [])
    assert decision.reason == "the time of a request must be a finite number"


def test_a_review_longer_than_a_float_can_hold_ends_the_batch(tmp_path: Path) -> None:
    lookup = {_ONE: _item(_ONE, requested_at=-1.7e308)}
    store = EventStore(tmp_path / "hub.db")
    try:
        decision = _decide(store, [_ONE], lookup, now=1.7e308)
        notes = _notes(store)
    finally:
        store.close()
    assert (decision.granted, notes) == (False, [])
    assert decision.reason == "the time of the review must be a finite number"


@pytest.mark.parametrize(
    ("requested_at", "now", "minimum", "elapsed", "fast"),
    [
        (0, 2**53, 2**53 + 1, 2.0**53, True),
        (0, 2**53, 2**53, 2.0**53, False),
        (2**53, 2**53 + 1, 1, 1.0, False),
        (2**53, 2**53 + 1, 2, 1.0, True),
    ],
    ids=["one-below", "equal", "one-second", "one-second-of-two"],
)
def test_the_review_is_measured_with_the_times_as_written(
    tmp_path: Path, requested_at: int, now: int, minimum: int, elapsed: float, fast: bool
) -> None:
    """Neighbouring whole numbers above 2**53 would fall together as floats."""
    lookup = {_ONE: _item(_ONE, requested_at=requested_at)}
    store = EventStore(tmp_path / "hub.db")
    try:
        decision = _decide(store, [_ONE], lookup, now=now, min_review_seconds=minimum)
    finally:
        store.close()
    assert (decision.granted, decision.review_elapsed, decision.review_fast) == (
        True,
        elapsed,
        fast,
    )
