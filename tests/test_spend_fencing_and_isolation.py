# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — epoch fencing, pool isolation and the spend ledger's lifecycle limits
"""A grant binds to its pool and owner; peers cannot touch pools they may not use.

Real ledgers and real operator signatures throughout:

- a grant with no valid pool, a low epoch, another pool or a superseded owner is
  never usable;
- a revocation whose cause the new owner cannot record is refused before anything
  is written, and the ledger stays readable;
- an unknown pool, an ungranted caller or a settlement of someone else's reservation
  writes no event, no stored answer and no cached state;
- the pool's unit, billing surface, account and tax basis are fixed after a grant;
- a seal never releases recorded usage, and a fenced or replaced owner never settles;
- revocation key ids and trusted keys are checked.
"""

from __future__ import annotations

import base64
import json
import sqlite3
from contextlib import closing
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest

from invalid_arguments import invalid_arguments
from synapse_channel.core.spend_epoch import (
    OwnerRevocation,
    SpendEpochError,
    sign_owner_revocation,
    usable_grant,
    verify_owner_revocation,
)
from synapse_channel.core.spend_ledger import NOT_ADMITTED, SpendLedger, SpendLedgerError
from test_multihub_identity_grant import FOLLOWER
from test_spend_failover import KEYS, NEW_OWNER, OPERATOR_KEY, _body, _copy, _old_owner
from test_spend_ledger import OWNER, PEER, T0, _config, _ledger, _request, _settle
from test_spend_peer_e2e import _reserve
from test_spend_seal_release import _ATTEMPT_A, _INTENT, _OP_ID, _configured, _make_seal

TRUSTED = {"operator-1": KEYS[0]["public_key"]}
LATER = (T0 + timedelta(hours=1)).isoformat()
NEXT_WINDOW = {"window_starts_at": "2026-11-01T00:00:00Z", "window_ends_at": "2026-12-01T00:00:00Z"}


def _revocation(revoked: int, new_owner: str, pool_id: str = "pool-a") -> OwnerRevocation:
    checkpoint = {"epoch": revoked, "sequence": 3, "digest": "0" * 64}
    body = _body(checkpoint, pool_id=pool_id, new_owner_hub_id=new_owner)
    return verify_owner_revocation(sign_owner_revocation(body, OPERATOR_KEY, "operator-1"), TRUSTED)


def _grant(**overrides: Any) -> dict[str, Any]:
    grant: dict[str, Any] = {"admitted": True, "pool_id": "pool-a", "epoch": 2, "expires_at": LATER}
    grant.update(overrides)
    return {key: value for key, value in grant.items() if value is not None}


def _signed_without_the_cap(body: dict[str, Any]) -> dict[str, object]:
    """Sign ``body`` as another tool might, without the signer's own cause limit."""
    payload = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    signature = OPERATOR_KEY.sign(payload.encode())
    return {
        "revocation": body,
        "key_id": "operator-1",
        "signature": base64.b64encode(signature).decode("ascii"),
    }


def _rows(ledger: SpendLedger) -> tuple[int, int]:
    with closing(sqlite3.connect(f"file:{ledger.path}?mode=ro", uri=True)) as connection:
        events = connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        operations = connection.execute("SELECT COUNT(*) FROM operations").fetchone()[0]
    return int(events), int(operations)


@pytest.mark.parametrize(
    "grant",
    [
        _grant(pool_id=None, epoch=1),
        _grant(pool_id="", epoch=1),
        _grant(pool_id="bad id", epoch=1),
        _grant(pool_id=7, epoch=1),
        _grant(epoch=0),
        _grant(pool_id="pool-other", epoch=-5),
    ],
    ids=["no-pool", "empty-pool", "bad-pool", "number-pool", "epoch-0", "negative-epoch"],
)
def test_a_grant_without_a_valid_pool_or_epoch_is_never_usable(grant: dict[str, Any]) -> None:
    """Missing, empty or malformed pools and epochs below 1 fail closed, even unrevoked."""
    fence = _revocation(1, NEW_OWNER)
    assert usable_grant(grant, [fence], now=T0) is False
    assert usable_grant(grant, [], now=T0) is False
    assert usable_grant(_grant(), [fence], now=T0) is True


def test_a_caller_binds_the_grant_to_its_pool_and_to_the_owner_that_answered() -> None:
    """``expected_pool_id`` and ``owner_hub_id`` refuse another pool and a superseded owner."""
    first = _revocation(1, NEW_OWNER)
    second = _revocation(2, "hub-third")
    elsewhere = _revocation(1, "hub-fourth", pool_id="pool-b")
    other_pool = _grant(pool_id="pool-other", epoch=1)
    assert usable_grant(other_pool, [first], now=T0) is True  # no fence names pool-other
    assert usable_grant(other_pool, [first], now=T0, expected_pool_id="pool-a") is False
    assert usable_grant(_grant(), [first], now=T0, expected_pool_id="pool-a") is True

    assert usable_grant(_grant(), [first], now=T0, owner_hub_id=OWNER) is False
    assert usable_grant(_grant(), [first], now=T0, owner_hub_id=NEW_OWNER) is True
    third = _grant(epoch=3)
    for fences in ([first, second], [second, first]):
        assert usable_grant(third, fences, now=T0, owner_hub_id=NEW_OWNER) is False
        assert usable_grant(third, fences, now=T0, owner_hub_id="hub-third") is True
    assert usable_grant(_grant(), [elsewhere], now=T0, owner_hub_id=OWNER) is True
    assert usable_grant(_grant(), [], now=T0, owner_hub_id=OWNER) is True


def test_a_cause_the_new_owner_cannot_record_is_refused_before_anything_is_written(
    tmp_path: Path,
) -> None:
    """A verified 495-character cause is refused before any write; the ledger stays readable."""
    old = _old_owner(tmp_path)
    old.reserve(PEER, _request(), now=T0)
    checkpoint = old.checkpoint("pool-a")
    too_long = _signed_without_the_cap(_body(checkpoint, cause="c" * 495))
    assert verify_owner_revocation(too_long, TRUSTED).cause == "c" * 495

    new = _copy(old, tmp_path)
    before = new.audit("pool-a")
    with pytest.raises(SpendLedgerError) as refused:
        new.fail_over("pool-a", too_long, now=T0)
    reopened = SpendLedger(new.path, owner_hub_id=NEW_OWNER)
    assert reopened.status("pool-a", now=T0)["epoch"] == 1
    assert reopened.checkpoint("pool-a") == checkpoint
    assert reopened.audit("pool-a") == before
    assert "shorter cause" in str(refused.value)


def test_a_revocation_is_signed_only_with_a_cause_the_new_owner_can_record(
    tmp_path: Path,
) -> None:
    """The signer caps the cause at 490 characters, and 490 fails over as ``failover: <cause>``."""
    old = _old_owner(tmp_path)
    checkpoint = old.checkpoint("pool-a")
    with pytest.raises(SpendEpochError, match="at most 490"):
        sign_owner_revocation(_body(checkpoint, cause="c" * 491), OPERATOR_KEY, "operator-1")
    new = _copy(old, tmp_path)
    longest = sign_owner_revocation(_body(checkpoint, cause="c" * 490), OPERATOR_KEY, "operator-1")
    assert new.fail_over("pool-a", longest, now=T0)["epoch"] == 2
    fresh = SpendLedger(new.path, owner_hub_id=NEW_OWNER)
    assert fresh.status("pool-a", now=T0)["epoch"] == 2
    configs = [e["body"] for e in fresh.audit("pool-a") if e["kind"] == "pool_config"]
    assert configs[-1]["cause"] == "failover: " + "c" * 490


def test_an_unknown_pool_an_ungranted_caller_or_another_callers_reservation_writes_nothing(
    tmp_path: Path,
) -> None:
    """Another pool's chain digest, the stored answers and the cache stay out of reach."""
    ledger = _ledger(tmp_path)
    ledger.configure(
        _config(pool_id="pool-b", grantees=[{"hub": "hub-b", "project": "PROJ"}]), now=T0
    )
    held = ledger.reserve("hub-b", _request(pool_id="pool-b"), now=T0)
    assert held["admitted"] is True
    checkpoint = ledger.checkpoint("pool-b")
    rows = _rows(ledger)

    for caller, request in (
        (PEER, _request(pool_id="pool-b", key="probe-1")),
        (PEER, _request(pool_id="pool-z", key="probe-2")),
        (PEER, _request(project="OTHER", key="probe-3")),
        ("hub-stranger", _request(key="probe-4")),
    ):
        assert ledger.reserve(caller, request, now=T0) == {
            "admitted": False,
            "reason": NOT_ADMITTED,
        }
        assert ledger.reserve(caller, request, now=T0) == {
            "admitted": False,
            "reason": NOT_ADMITTED,
        }
    held_id = str(held["reservation_id"])
    for document in (
        _settle(held_id, pool_id="pool-b"),
        _settle("rsv-invented", pool_id="pool-b"),
        _settle("rsv-invented", pool_id="pool-z"),
    ):
        assert ledger.settle(PEER, document, now=T0) == {"settled": False, "reason": NOT_ADMITTED}

    assert ledger.checkpoint("pool-b") == checkpoint
    assert _rows(ledger) == rows
    assert ledger.audit("pool-z") == []
    assert "pool-z" not in ledger._pool_cache
    assert ledger.peer_status(PEER, {"pool_id": "pool-y"}, now=T0) == {"found": False}
    assert "pool-y" not in ledger._pool_cache
    assert ledger.settle("hub-b", _settle(held_id, pool_id="pool-b"), now=T0)["settled"] is True


def test_the_pool_identity_is_fixed_once_a_reservation_was_granted(tmp_path: Path) -> None:
    """No identity change after a grant, even resolved and in a new window: no unlike sums."""
    ledger = _ledger(tmp_path)
    ledger.configure(_config(unit="EUR", cause="corrected before any grant"), now=T0)
    ledger.configure(_config(cause="back to dollars"), now=T0)
    grant = ledger.reserve(PEER, _request(upper_bound="38"), now=T0)  # exposure 39
    ledger.settle(PEER, _settle(str(grant["reservation_id"]), amount="30"), now=T0)
    assert ledger.status("pool-a", now=T0)["outstanding"] == "0"

    for change in (
        {"unit": "EUR"},
        {"unit": "EUR", **NEXT_WINDOW},
        {"account_ref": "acct-ref-2"},
        {"billing_surface": "batch"},
        {"cost_basis": {"tax": "post_tax", "fixed_fee": "1", "minimum_charge": "2"}},
    ):
        with pytest.raises(SpendLedgerError, match="once the pool has granted"):
            ledger.configure(_config(cause="identity change", **change), now=T0)
    ledger.configure(_config(hard_bound="200", cause="a new window", **NEXT_WINDOW), now=T0)
    status = ledger.status("pool-a", now=T0)
    assert (status["unit"], status["revision"], status["hard_bound"]) == ("USD", 4, "200")


def test_a_seal_never_releases_a_reservation_with_recorded_usage(tmp_path: Path) -> None:
    """Partial usage and an open overrun are settled or reconciled, never released."""
    ledger, _db, t0 = _configured(tmp_path)
    seal = _make_seal(_OP_ID, _ATTEMPT_A, _INTENT)
    for key, amount in (("k-partial", "5"), ("k-overrun", "30")):
        grant = ledger.reserve(
            FOLLOWER, _reserve(key=key, upper_bound="10", attempt_id=_ATTEMPT_A), now=t0
        )
        rid = str(grant["reservation_id"])
        usage = {"usage_ref": "u1", "amount": amount, "provenance": "billed", "final": False}
        settled = ledger.settle(
            FOLLOWER, {"pool_id": "pool-a", "reservation_id": rid, **usage}, now=t0
        )
        assert settled["settled"] is True
        release = {
            "pool_id": "pool-a",
            "reservation_id": rid,
            "operation_id": _OP_ID,
            "intent_sha256": _INTENT,
            "seal": seal,
        }
        with pytest.raises(SpendLedgerError, match="recorded usage"):
            ledger.release_by_seal(release, now=t0)
    assert [e for e in ledger.audit("pool-a") if e["kind"] == "release_no_effect"] == []
    assert ledger.status("pool-a", now=t0)["overruns"] != []


def test_a_fenced_or_replaced_owner_refuses_settlement(tmp_path: Path) -> None:
    """A fenced owner refuses and audits; a hub another hub replaced refuses and writes nothing."""
    old = _old_owner(tmp_path)
    grant = old.reserve(PEER, _request(), now=T0)
    rid = str(grant["reservation_id"])
    signed = sign_owner_revocation(_body(old.checkpoint("pool-a")), OPERATOR_KEY, "operator-1")
    new = _copy(old, tmp_path)
    new.fail_over("pool-a", signed, now=T0)
    old.record_revocation("pool-a", signed, now=T0)

    refused = {"settled": False, "reason": NOT_ADMITTED}
    assert old.settle(PEER, _settle(rid, amount="4"), now=T0) == refused
    assert [e["body"]["reason"] for e in old.audit("pool-a") if e["kind"] == "refusal"] == [
        "epoch_revoked"
    ]
    assert new.settle(PEER, _settle(rid, amount="4"), now=T0)["settled"] is True

    moved = _ledger(tmp_path)
    held = moved.reserve(PEER, _request(), now=T0)
    moved.configure(_config(owner_hub_id="hub-elsewhere", epoch=2, cause="moved"), now=T0)
    checkpoint = moved.checkpoint("pool-a")
    assert moved.settle(PEER, _settle(str(held["reservation_id"])), now=T0) == refused
    assert moved.reserve(PEER, _request(key="k-moved"), now=T0)["reason"] == NOT_ADMITTED
    assert [e for e in moved.audit("pool-a") if e["kind"] == "refusal"] == []
    assert moved.checkpoint("pool-a") == checkpoint


def test_a_standby_copy_writes_nothing_and_settles_once_it_takes_over(tmp_path: Path) -> None:
    """Early calls to a standby leave its checkpoint intact, so the signed fail-over still applies.

    The refused settlement and reservation store no answer either: after the fail-over the
    peer's retry under the same usage ref and key is decided, not replayed as a refusal.
    """
    old = _old_owner(tmp_path)
    grant = old.reserve(PEER, _request(), now=T0)
    checkpoint = old.checkpoint("pool-a")
    signed = sign_owner_revocation(_body(checkpoint), OPERATOR_KEY, "operator-1")
    standby = _copy(old, tmp_path)
    rows = _rows(standby)

    early = _settle(str(grant["reservation_id"]), usage_ref="u-early", amount="4", final=False)
    refused = {"settled": False, "reason": NOT_ADMITTED}
    assert standby.settle(PEER, early, now=T0) == refused
    assert standby.reserve(PEER, _request(key="k-early"), now=T0)["reason"] == NOT_ADMITTED
    assert standby.checkpoint("pool-a") == checkpoint
    assert _rows(standby) == rows

    assert standby.fail_over("pool-a", signed, now=T0)["epoch"] == 2
    settled = standby.settle(PEER, early, now=T0)
    assert settled["settled"] is True and settled["usage_ref"] == "u-early"
    retried = standby.reserve(PEER, _request(key="k-early"), now=T0)
    assert retried["admitted"] is True and retried["epoch"] == 2


def test_a_standby_replays_the_old_owners_stored_answers_unchanged(tmp_path: Path) -> None:
    """A retry the old owner already answered gets that answer from the standby's copy.

    The stored answer replays before the non-owner refusal, so a peer that lost the old
    owner's reply recovers it from the standby, and the copy still matches the checkpoint.
    """
    old = _old_owner(tmp_path)
    granted = old.reserve(PEER, _request(key="k-held"), now=T0)
    usage = _settle(str(granted["reservation_id"]), usage_ref="u-held", amount="3", final=False)
    settled = old.settle(PEER, usage, now=T0)
    assert granted["admitted"] is True and settled["settled"] is True
    checkpoint = old.checkpoint("pool-a")
    standby = _copy(old, tmp_path)

    assert standby.reserve(PEER, _request(key="k-held"), now=T0) == granted
    assert standby.settle(PEER, usage, now=T0) == settled
    assert standby.checkpoint("pool-a") == checkpoint


def test_a_query_for_an_invented_pool_caches_nothing(tmp_path: Path) -> None:
    """``query`` reads, finds nothing and keeps no state for a pool that is not configured."""
    ledger = _ledger(tmp_path)
    ledger.query(
        PEER, {"pool_id": "pool-a", "seat": "PROJ/alice", "task": "t", "operation": "o", "key": "k"}
    )
    cached = set(ledger._pool_cache)
    for index in range(5):
        document = {
            "pool_id": f"invented-q-{index}",
            "seat": "PROJ/alice",
            "task": "t1",
            "operation": "call-1",
            "key": "k1",
        }
        assert ledger.query("hub-stranger", document) == {"found": False}
    assert set(ledger._pool_cache) == cached == {"pool-a"}


@pytest.mark.parametrize("owner_hub_id", [None, "hub-A", "hub-B"])
def test_an_equivocating_latest_revocation_makes_no_grant_usable(owner_hub_id: str | None) -> None:
    """Two verified revocations of the latest epoch naming different owners fail closed.

    The answer does not depend on their order. A later single revocation settles it.
    """
    to_a, to_b = _revocation(1, "hub-A"), _revocation(1, "hub-B")
    for fences in ([to_a, to_b], [to_b, to_a]):
        assert usable_grant(_grant(), fences, now=T0, owner_hub_id=owner_hub_id) is False
    settled = _revocation(2, "hub-C")
    for fences in ([to_a, to_b, settled], [settled, to_b, to_a]):
        assert usable_grant(_grant(epoch=3), fences, now=T0, owner_hub_id="hub-C") is True
        assert usable_grant(_grant(epoch=3), fences, now=T0) is True
        assert usable_grant(_grant(epoch=3), fences, now=T0, owner_hub_id="hub-A") is False


@pytest.mark.parametrize("key_id", ["", "bad id", "x" * 200])
def test_a_revocation_is_signed_only_under_a_plain_key_id(key_id: str) -> None:
    """An empty or malformed key id is refused before signing."""
    checkpoint = {"epoch": 1, "sequence": 3, "digest": "0" * 64}
    with pytest.raises(SpendEpochError, match="key_id"):
        sign_owner_revocation(_body(checkpoint), OPERATOR_KEY, key_id)


@pytest.mark.parametrize(
    ("keys", "match"),
    [
        (["not", "a", "mapping"], "map key ids"),
        ({"operator-1": 12345}, "base64 text"),
        ({"operator-1": b"bytes"}, "base64 text"),
    ],
)
def test_malformed_trusted_keys_fail_as_a_revocation_error(
    keys: Any, match: str, pytestconfig: pytest.Config
) -> None:
    """Trusted keys that are not a mapping of base64 text raise ``SpendEpochError``."""
    checkpoint = {"epoch": 1, "sequence": 3, "digest": "0" * 64}
    signed = sign_owner_revocation(_body(checkpoint), OPERATOR_KEY, "operator-1")
    with pytest.raises(SpendEpochError, match=match):
        with invalid_arguments(pytestconfig, "core.spend_epoch", "keys"):
            verify_owner_revocation(signed, keys)


@pytest.mark.parametrize(
    "public",
    [
        "!" + KEYS[0]["public_key"] + "!",
        KEYS[0]["public_key"][:20] + "\n" + KEYS[0]["public_key"][20:],
        KEYS[0]["public_key"][:-1] + " =",
    ],
    ids=["stray-marks", "embedded-newline", "embedded-space"],
)
def test_a_trusted_key_is_strict_base64(public: str) -> None:
    """A trusted key with characters outside the base64 alphabet never verifies a revocation."""
    checkpoint = {"epoch": 1, "sequence": 3, "digest": "0" * 64}
    signed = sign_owner_revocation(_body(checkpoint), OPERATOR_KEY, "operator-1")
    assert verify_owner_revocation(signed, TRUSTED).key_id == "operator-1"
    with pytest.raises(SpendEpochError, match="does not verify"):
        verify_owner_revocation(signed, {"operator-1": public})
