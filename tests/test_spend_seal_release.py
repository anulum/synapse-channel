# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — attempt-bound spend reservation release by operation seal
"""Tests for attempt-bound grants and seal-based no-effect exposure release."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from synapse_channel.cli import build_parser
from synapse_channel.core.attempt_markers import LANDED, AttemptMarker
from synapse_channel.core.journal import EventKind
from synapse_channel.core.operation_seals import SealRecord
from synapse_channel.core.persistence import EventStore
from synapse_channel.core.spend_ledger import SpendLedger, SpendLedgerError
from synapse_channel.core.spend_pool import SpendPoolError, validate_request
from synapse_channel.core.spend_seal_release import (
    find_journal_seal_document,
    parse_seal_release_request,
)
from test_multihub_identity_grant import FOLLOWER
from test_spend_peer_e2e import OWNER, _pool, _reserve

_OP_ID = "op-release-1"
_INTENT = hashlib.sha256(b'{"action":"deploy","target":"prod"}').hexdigest()
_ATTEMPT_A = "a" * 32
_ATTEMPT_B = "b" * 32


def _make_seal(
    operation_id: str,
    attempt_id: str,
    intent_sha256: str,
    *,
    stop_seq: int | None = None,
    object_format: str = "sha256",
) -> dict[str, Any]:
    marker = AttemptMarker(operation_id, attempt_id, intent_sha256)
    rec = SealRecord(
        attempt_id=attempt_id,
        marker_ref=marker.ref,
        object_format=object_format,
        marker_object=marker.objects(object_format).sealed,
        observation=LANDED,
        stop_seq=stop_seq,
    )
    return rec.to_payload()


def _configured(tmp_path: Path) -> tuple[SpendLedger, Path, datetime]:
    home = tmp_path / "spend"
    home.mkdir(mode=0o700, exist_ok=True)
    db = home / "ledger.sqlite3"
    ledger = SpendLedger(db, owner_hub_id=OWNER)
    t0 = datetime(2026, 11, 28, 12, 0, 0, tzinfo=UTC)
    ledger.configure(
        _pool(
            hard_bound="50",
            window_starts_at=(t0 - timedelta(hours=1)).isoformat(),
            window_ends_at=(t0 + timedelta(hours=6)).isoformat(),
            grantees=[{"hub": FOLLOWER, "project": "PROJ"}],
        ),
        now=t0,
    )
    return ledger, db, t0


def _cli(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    code: int = args.func(args)
    return code


def test_expired_unsealed_keeps_counting_and_seal_releases_once_live_and_cold(
    tmp_path: Path,
) -> None:
    """Expiry never releases exposure; a valid seal releases once, idempotently, across restart."""
    ledger, db, t0 = _configured(tmp_path)
    grant = ledger.reserve(
        FOLLOWER,
        _reserve(key="k-att", upper_bound="20", wall_seconds=60, attempt_id=_ATTEMPT_A),
        now=t0,
    )
    assert grant["admitted"] is True
    rid = str(grant["reservation_id"])

    # Past expires_at with no seal: state is expired AND outstanding() still counts 20.
    t_past = t0 + timedelta(minutes=10)
    status_exp = ledger.status("pool-a", now=t_past)
    assert status_exp["outstanding"] == "20"
    v_exp = ledger.verify_reservation(
        FOLLOWER, {"pool_id": "pool-a", "reservation_id": rid}, now=t_past
    )
    assert isinstance(v_exp["reservation"], dict)
    assert v_exp["reservation"]["state"] == "expired"
    assert v_exp["reservation"]["attempt_id"] == _ATTEMPT_A
    assert v_exp["reservation"]["remaining_exposure"] == "20"

    # Journal holds an unrelated declaration/seal plus a valid seal for _ATTEMPT_A (no stop_seq).
    journal = EventStore(tmp_path / "journal.sqlite3")
    try:
        journal.append(EventKind.CHAT, {"text": "unrelated"}, durable=True)
        journal.append(
            EventKind.OPERATION_DECLARED,
            {"operation_id": "op-no-intent"},
            durable=True,
        )
        journal.append(
            EventKind.OPERATION_DECLARED,
            {"operation_id": _OP_ID, "intent_sha256": _INTENT},
            durable=True,
        )
        # Malformed / unrelated seals must be skipped cleanly without releasing.
        journal.append(EventKind.OPERATION_SEALED, {"operation_id": 123}, durable=True)
        journal.append(
            EventKind.OPERATION_SEALED,
            {"operation_id": "op-missing-decl", **_make_seal(_OP_ID, _ATTEMPT_A, _INTENT)},
            durable=True,
        )
        journal.append(
            EventKind.OPERATION_SEALED,
            {"operation_id": _OP_ID, "attempt_id": "not-hex"},
            durable=True,
        )
        journal.append(
            EventKind.OPERATION_SEALED,
            {"operation_id": _OP_ID, **_make_seal(_OP_ID, _ATTEMPT_B, _INTENT)},
            durable=True,
        )
        # Forged marker object for _ATTEMPT_A fails seal_mismatch and never releases.
        journal.append(
            EventKind.OPERATION_SEALED,
            {
                "operation_id": _OP_ID,
                **_make_seal(_OP_ID, _ATTEMPT_A, _INTENT),
                "marker_object": "0" * 64,
            },
            durable=True,
        )
        assert (
            find_journal_seal_document(
                journal, pool_id="pool-a", reservation_id=rid, attempt_id=_ATTEMPT_A
            )
            is None
        )
        with pytest.raises(SpendLedgerError, match="no valid operation seal"):
            ledger.release_by_journal_seal("pool-a", rid, journal=journal, now=t_past)

        # Now append the real OPERATION_SEALED row matching record_operation()'s top-level layout.
        journal.append(
            EventKind.OPERATION_SEALED,
            {"operation_id": _OP_ID, **_make_seal(_OP_ID, _ATTEMPT_A, _INTENT)},
            durable=True,
        )
        first = ledger.release_by_journal_seal("pool-a", rid, journal=journal, now=t_past)
        assert first == {
            "released": True,
            "reservation_id": rid,
            "attempt_id": _ATTEMPT_A,
            "idempotent": False,
        }
        events_after_first = len(ledger.audit("pool-a"))

        # Repeating with the exact same seal is idempotent and appends no second event.
        second = ledger.release_by_journal_seal("pool-a", rid, journal=journal, now=t_past)
        assert second == {
            "released": True,
            "reservation_id": rid,
            "attempt_id": _ATTEMPT_A,
            "idempotent": True,
        }
        assert len(ledger.audit("pool-a")) == events_after_first
    finally:
        journal.close()

    # Live state + cold reopen both report outstanding=0 and state=released_no_effect.
    for instance in (ledger, SpendLedger(db, owner_hub_id=OWNER)):
        assert instance.status("pool-a", now=t_past)["outstanding"] == "0"
        v_rel = instance.verify_reservation(
            FOLLOWER, {"pool_id": "pool-a", "reservation_id": rid}, now=t_past
        )
        assert isinstance(v_rel["reservation"], dict)
        assert v_rel["reservation"]["state"] == "released_no_effect"
        assert v_rel["reservation"]["remaining_exposure"] == "0"


def test_seal_with_stop_seq_and_cli_release_by_seal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Seals carrying stop_seq also qualify and synapse spend release-by-seal runs locally."""
    ledger, db, t0 = _configured(tmp_path)
    grant = ledger.reserve(
        FOLLOWER,
        _reserve(key="k-cli", upper_bound="15", wall_seconds=60, attempt_id=_ATTEMPT_A),
        now=t0,
    )
    rid = str(grant["reservation_id"])
    doc = {
        "pool_id": "pool-a",
        "reservation_id": rid,
        "operation_id": _OP_ID,
        "intent_sha256": _INTENT,
        "seal": _make_seal(_OP_ID, _ATTEMPT_A, _INTENT, stop_seq=42),
    }
    doc_file = tmp_path / "release.json"
    doc_file.write_text(json.dumps(doc), encoding="utf-8")
    doc_file.chmod(0o600)

    rc = _cli(
        [
            "spend",
            "release-by-seal",
            "--ledger",
            str(db),
            "--hub-id",
            OWNER,
            "--file",
            str(doc_file),
        ]
    )
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["released"] is True and out["idempotent"] is False
    assert ledger.status("pool-a", now=t0)["outstanding"] == "0"


def test_wrong_attempt_empty_attempt_closed_and_malformed_seals_never_release(
    tmp_path: Path,
) -> None:
    """Unbound grants, wrong attempts, forged seals, and already-closed reservations fail closed."""
    ledger, _db, t0 = _configured(tmp_path)

    # Invalid attempt_id on reserve request is refused.
    with pytest.raises(SpendPoolError, match="attempt_id"):
        validate_request(_reserve(key="k-bad", attempt_id="not-32-hex"))

    # Legacy/unbound grant (no attempt_id -> folds "") can never be released by seal.
    g_unbound = ledger.reserve(FOLLOWER, _reserve(key="k-unbound", upper_bound="10"), now=t0)
    rid_unbound = str(g_unbound["reservation_id"])
    seal_a = _make_seal(_OP_ID, _ATTEMPT_A, _INTENT)
    with pytest.raises(SpendLedgerError, match="not bound to an attempt"):
        ledger.release_by_seal(
            {
                "pool_id": "pool-a",
                "reservation_id": rid_unbound,
                "operation_id": _OP_ID,
                "intent_sha256": _INTENT,
                "seal": seal_a,
            },
            now=t0,
        )

    journal = EventStore(tmp_path / "empty_journal.sqlite3")
    try:
        assert (
            find_journal_seal_document(
                journal, pool_id="pool-a", reservation_id=rid_unbound, attempt_id=""
            )
            is None
        )
        with pytest.raises(SpendLedgerError, match="not bound to an attempt"):
            ledger.release_by_journal_seal("pool-a", rid_unbound, journal=journal, now=t0)
        with pytest.raises(SpendLedgerError, match="no such reservation"):
            ledger.release_by_journal_seal("pool-a", "rsv-missing", journal=journal, now=t0)
        with pytest.raises(SpendLedgerError):
            ledger.release_by_journal_seal("bad pool", rid_unbound, journal=journal, now=t0)
    finally:
        journal.close()

    # Attempt-bound grant cannot be released by another attempt's seal or a forged seal.
    g_bound = ledger.reserve(
        FOLLOWER,
        _reserve(key="k-bound", upper_bound="10", attempt_id=_ATTEMPT_A),
        now=t0,
    )
    rid_bound = str(g_bound["reservation_id"])
    with pytest.raises(SpendLedgerError, match="does not match the reservation's attempt_id"):
        ledger.release_by_seal(
            {
                "pool_id": "pool-a",
                "reservation_id": rid_bound,
                "operation_id": _OP_ID,
                "intent_sha256": _INTENT,
                "seal": _make_seal(_OP_ID, _ATTEMPT_B, _INTENT),
            },
            now=t0,
        )
    with pytest.raises(SpendLedgerError, match="no such reservation"):
        ledger.release_by_seal(
            {
                "pool_id": "pool-a",
                "reservation_id": "rsv-unknown",
                "operation_id": _OP_ID,
                "intent_sha256": _INTENT,
                "seal": seal_a,
            },
            now=t0,
        )

    # Already settled reservation cannot be closed again by seal.
    ledger.settle(
        FOLLOWER,
        {
            "pool_id": "pool-a",
            "reservation_id": rid_bound,
            "usage_ref": "u1",
            "amount": "5",
            "provenance": "billed",
            "final": True,
        },
        now=t0,
    )
    with pytest.raises(SpendLedgerError, match="already closed"):
        ledger.release_by_seal(
            {
                "pool_id": "pool-a",
                "reservation_id": rid_bound,
                "operation_id": _OP_ID,
                "intent_sha256": _INTENT,
                "seal": seal_a,
            },
            now=t0,
        )

    # Parse/validation errors in parse_seal_release_request.
    for bad in (
        "not-a-dict",
        {
            "pool_id": "bad pool",
            "reservation_id": "r1",
            "operation_id": _OP_ID,
            "intent_sha256": _INTENT,
            "seal": seal_a,
        },
        {
            "pool_id": "pool-a",
            "reservation_id": "r1",
            "operation_id": _OP_ID,
            "intent_sha256": "short",
            "seal": seal_a,
        },
        {
            "pool_id": "pool-a",
            "reservation_id": "r1",
            "operation_id": _OP_ID,
            "intent_sha256": _INTENT,
            "seal": {**seal_a, "marker_object": "0" * 64},
        },
    ):
        with pytest.raises(ValueError):
            parse_seal_release_request(bad)
        with pytest.raises(SpendLedgerError):
            ledger.release_by_seal(bad, now=t0)
