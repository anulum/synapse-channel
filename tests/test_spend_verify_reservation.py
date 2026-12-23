# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — spend reservation verification and query exit-code parity
"""Contract tests for ``SpendLedger.verify_reservation``, ``verify`` wire action, and query exit."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from hang_guard import HANG_GUARD_SECONDS
from hub_e2e_helpers import running_hub
from synapse_channel.cli import build_parser
from synapse_channel.core.spend_epoch import sign_owner_revocation
from synapse_channel.core.spend_ledger import SpendLedger
from synapse_channel.core.spend_pool import fold
from synapse_channel.core.spend_transport import request_spend
from test_multihub_identity_grant import FOLLOWER, IDENTITY_KEY
from test_spend_failover import KEYS, OPERATOR_KEY, _body
from test_spend_peer_e2e import OWNER, _hub, _material, _pool, _reserve


def _write_json(path: Path, document: object) -> str:
    path.write_text(json.dumps(document), encoding="utf-8")
    path.chmod(0o600)
    return str(path)


def _cli(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    code: int = args.func(args)
    return code


def _configured_ledger(
    tmp_path: Path,
    *,
    grantees: list[dict[str, str]] | None = None,
    fixed_fee: str = "1.5",
    minimum_charge: str = "5",
    hard_bound: str = "100",
    unit: str = "USD",
    tax: str = "pre_tax",
) -> tuple[SpendLedger, Path, datetime]:
    home = tmp_path / "spend"
    home.mkdir(mode=0o700, exist_ok=True)
    db = home / "ledger.sqlite3"
    ledger = SpendLedger(db, owner_hub_id=OWNER)
    now = datetime(2026, 11, 28, 12, 0, 0, tzinfo=UTC)
    pool_doc = _pool(
        unit=unit,
        hard_bound=hard_bound,
        window_starts_at=(now - timedelta(hours=1)).isoformat(),
        window_ends_at=(now + timedelta(hours=6)).isoformat(),
        cost_basis={"tax": tax, "fixed_fee": fixed_fee, "minimum_charge": minimum_charge},
        grantees=grantees or [{"hub": FOLLOWER, "project": "PROJ"}],
        revocation_keys=KEYS,
    )
    ledger.configure(pool_doc, now=now)
    return ledger, db, now


def test_verify_reservation_states_precedence_and_folded_pricing(tmp_path: Path) -> None:
    """Verify every state, precedence order, exact expiry boundary, and folded grant pricing."""
    ledger, _db, t0 = _configured_ledger(tmp_path, fixed_fee="2", minimum_charge="5")

    # 1. Open -> partial settlement -> remaining exposure & overrun -> final settlement -> revoked
    grant = ledger.reserve(
        FOLLOWER,
        _reserve(key="k-open", upper_bound="10", wall_seconds=600, task="t-1", operation="op-1"),
        now=t0,
    )
    assert grant["admitted"] is True
    rid = str(grant["reservation_id"])
    doc = {"pool_id": "pool-a", "reservation_id": rid}

    # Open state carries folded binding fields + grant-time pricing + exact remaining_exposure.
    v_open = ledger.verify_reservation(FOLLOWER, doc, now=t0 + timedelta(seconds=599))
    assert v_open["found"] is True
    res = v_open["reservation"]
    assert isinstance(res, dict)
    assert res["reservation_id"] == rid
    assert res["pool_id"] == "pool-a"
    assert res["state"] == "open"
    assert res["exposure"] == "12"
    assert res["settled"] == "0"
    assert res["remaining_exposure"] == "12"
    assert res["requested_upper"] == "10"
    assert res["minimum_charge"] == "5"
    assert res["fixed_fee"] == "2"
    assert res["unit"] == "USD"
    assert res["epoch"] == 1
    assert res["seat"] == "PROJ/alice"
    assert res["project"] == "PROJ"
    assert res["task"] == "t-1"
    assert res["operation"] == "op-1"
    assert res["overrun_open"] is False

    # Exact expiry boundary: now == expires_at is expired (not open).
    expires_at = datetime.fromisoformat(str(res["expires_at"]))
    v_exp = ledger.verify_reservation(FOLLOWER, doc, now=expires_at)
    assert v_exp["found"] is True and isinstance(v_exp["reservation"], dict)
    assert v_exp["reservation"]["state"] == "expired"

    # Partial settlement reduces remaining_exposure; overrun sets overrun_open=True.
    s1 = ledger.settle(
        FOLLOWER,
        {
            "pool_id": "pool-a",
            "reservation_id": rid,
            "usage_ref": "u1",
            "amount": "4",
            "provenance": "billed",
            "final": False,
        },
        now=t0 + timedelta(seconds=10),
    )
    assert s1["settled"] is True
    v_partial = ledger.verify_reservation(FOLLOWER, doc, now=t0 + timedelta(seconds=20))
    assert isinstance(v_partial["reservation"], dict)
    assert v_partial["reservation"]["settled"] == "4"
    assert v_partial["reservation"]["remaining_exposure"] == "8"
    assert v_partial["reservation"]["overrun_open"] is False

    # Overrunning final settlement marks settled + overrun_open=True; later reconciliation
    # makes closed_by = reconciliation (last closing event).
    s2 = ledger.settle(
        FOLLOWER,
        {
            "pool_id": "pool-a",
            "reservation_id": rid,
            "usage_ref": "u2",
            "amount": "11",
            "provenance": "billed",
            "final": True,
        },
        now=t0 + timedelta(seconds=30),
    )
    assert s2["settled"] is True and s2["overrun"] is True
    v_settled = ledger.verify_reservation(FOLLOWER, doc, now=expires_at + timedelta(hours=1))
    assert isinstance(v_settled["reservation"], dict)
    assert v_settled["reservation"]["state"] == "settled"
    assert v_settled["reservation"]["overrun_open"] is True
    assert v_settled["reservation"]["remaining_exposure"] == "0"

    # Reconciling the overrunning settled reservation moves state to reconciled.
    ledger.reconcile(
        {
            "pool_id": "pool-a",
            "reservation_id": rid,
            "amount": "15",
            "evidence_ref": "inv-1",
            "cause": "provider invoice reconciled",
        },
        now=t0 + timedelta(seconds=40),
    )
    v_reconciled = ledger.verify_reservation(FOLLOWER, doc, now=expires_at + timedelta(hours=2))
    assert isinstance(v_reconciled["reservation"], dict)
    assert v_reconciled["reservation"]["state"] == "reconciled"
    assert v_reconciled["reservation"]["overrun_open"] is False

    # 2. Second reservation stays settled after epoch revocation; third reservation
    #    is open, then revoked beats expired when both apply!
    g2 = ledger.reserve(
        FOLLOWER,
        _reserve(key="k-settle", upper_bound="8", wall_seconds=60),
        now=t0 + timedelta(seconds=50),
    )
    rid2 = str(g2["reservation_id"])
    ledger.settle(
        FOLLOWER,
        {
            "pool_id": "pool-a",
            "reservation_id": rid2,
            "usage_ref": "u-final",
            "amount": "6",
            "provenance": "billed",
            "final": True,
        },
        now=t0 + timedelta(seconds=55),
    )
    g3 = ledger.reserve(
        FOLLOWER,
        _reserve(key="k-revoke", upper_bound="8", wall_seconds=60),
        now=t0 + timedelta(seconds=60),
    )
    rid3 = str(g3["reservation_id"])
    cp = ledger.checkpoint("pool-a")
    revocation = sign_owner_revocation(_body(cp), OPERATOR_KEY, "operator-1")
    ledger.record_revocation("pool-a", revocation, now=t0 + timedelta(seconds=70))

    # Settled beats revoked and expired.
    v2 = ledger.verify_reservation(
        FOLLOWER, {"pool_id": "pool-a", "reservation_id": rid2}, now=t0 + timedelta(hours=3)
    )
    assert isinstance(v2["reservation"], dict) and v2["reservation"]["state"] == "settled"
    # Revoked beats expired.
    v3 = ledger.verify_reservation(
        FOLLOWER, {"pool_id": "pool-a", "reservation_id": rid3}, now=t0 + timedelta(hours=3)
    )
    assert isinstance(v3["reservation"], dict) and v3["reservation"]["state"] == "revoked"


def test_verify_reservation_hides_membership_and_appends_no_event(tmp_path: Path) -> None:
    """Wrong caller, unknown id, unknown pool, and bad document return identical found=False."""
    ledger, _db, t0 = _configured_ledger(tmp_path)
    grant = ledger.reserve(FOLLOWER, _reserve(key="k-mem"), now=t0)
    rid = str(grant["reservation_id"])
    cp_before = ledger.checkpoint("pool-a")

    indistinguishable = [
        ledger.verify_reservation(
            "hub-other", {"pool_id": "pool-a", "reservation_id": rid}, now=t0
        ),
        ledger.verify_reservation(
            FOLLOWER, {"pool_id": "pool-a", "reservation_id": "rsv-none"}, now=t0
        ),
        ledger.verify_reservation(
            FOLLOWER, {"pool_id": "pool-missing", "reservation_id": rid}, now=t0
        ),
        ledger.verify_reservation(FOLLOWER, {"pool_id": "pool-a"}, now=t0),
        ledger.verify_reservation(FOLLOWER, "not-a-dict", now=t0),
        ledger.verify_reservation(FOLLOWER, {"pool_id": "", "reservation_id": rid}, now=t0),
        ledger.verify_reservation(
            FOLLOWER, {"pool_id": "pool-a", "reservation_id": "bad id"}, now=t0
        ),
    ]
    assert all(ans == {"found": False} for ans in indistinguishable)
    # Valid read also appends nothing: checkpoint is byte-identical before and after.
    ok = ledger.verify_reservation(FOLLOWER, {"pool_id": "pool-a", "reservation_id": rid}, now=t0)
    assert ok["found"] is True
    assert ledger.checkpoint("pool-a") == cp_before


def test_legacy_grant_folds_missing_binding_fields_closed() -> None:
    """Older grants lacking project/task/operation/requested_upper fold empty and fail closed."""
    t0 = datetime(2026, 11, 28, 12, 0, 0, tzinfo=UTC)
    state = fold(
        [
            {
                "kind": "pool_config",
                "body": _pool(
                    window_starts_at=(t0 - timedelta(hours=1)).isoformat(),
                    window_ends_at=(t0 + timedelta(hours=1)).isoformat(),
                ),
            },
            {
                "kind": "grant",
                "body": {
                    "reservation_id": "rsv-legacy",
                    "caller": FOLLOWER,
                    "seat": "PROJ/alice",
                    "exposure": "20",
                    "epoch": 1,
                    "expires_at": (t0 + timedelta(minutes=10)).isoformat(),
                },
            },
        ]
    )
    cloned = state.clone()
    item = cloned.reservations["rsv-legacy"]
    assert item.project == ""
    assert item.task == ""
    assert item.operation == ""
    assert item.requested_upper == Decimal(0)
    assert item.unit == "USD"
    assert item.closed_by is None
    # A binding check for a real task/operation fails closed against empty strings.
    assert item.task != "t1"
    assert item.operation != "call"


def test_local_cli_verify_and_class_a_positive_units(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """synapse spend verify defaults --caller to <hub-id>/local and supports positive unit pools."""
    local_caller = f"{OWNER}/local"
    ledger, db, t0 = _configured_ledger(
        tmp_path,
        grantees=[{"hub": local_caller, "project": "PROJ"}],
        fixed_fee="0",
        minimum_charge="1",
        unit="gpu_second",
        tax="not_applicable",
    )
    now = datetime.now(UTC)
    pool_doc = _pool(
        unit="gpu_second",
        hard_bound="100",
        window_starts_at=(now - timedelta(hours=1)).isoformat(),
        window_ends_at=(now + timedelta(hours=6)).isoformat(),
        cost_basis={"tax": "not_applicable", "fixed_fee": "0", "minimum_charge": "1"},
        grantees=[{"hub": local_caller, "project": "PROJ"}],
    )
    ledger.configure(pool_doc, now=now)
    grant = ledger.reserve(
        local_caller,
        _reserve(key="k-local", unit="gpu_second", tax="not_applicable", upper_bound="10"),
        now=now,
    )
    assert grant["admitted"] is True
    rid = str(grant["reservation_id"])
    verify_file = _write_json(tmp_path / "v.json", {"pool_id": "pool-a", "reservation_id": rid})

    # Default --caller (<hub-id>/local) finds open reservation -> exit 0.
    rc_open = _cli(
        ["spend", "verify", "--ledger", str(db), "--hub-id", OWNER, "--file", verify_file]
    )
    out_open = json.loads(capsys.readouterr().out)
    assert rc_open == 0
    assert out_open["found"] is True
    assert out_open["reservation"]["state"] == "open"
    assert out_open["reservation"]["unit"] == "gpu_second"

    # Explicit mismatched --caller -> found=False, exit 1.
    rc_other = _cli(
        [
            "spend",
            "verify",
            "--ledger",
            str(db),
            "--hub-id",
            OWNER,
            "--caller",
            "other/local",
            "--file",
            verify_file,
        ]
    )
    out_other = json.loads(capsys.readouterr().out)
    assert rc_other == 1 and out_other == {"found": False}

    # After final settlement -> found=True, state=settled, exit 1.
    ledger.settle(
        local_caller,
        {
            "pool_id": "pool-a",
            "reservation_id": rid,
            "usage_ref": "u-local",
            "amount": "3",
            "provenance": "measured",
            "final": True,
        },
        now=now,
    )
    rc_closed = _cli(
        ["spend", "verify", "--ledger", str(db), "--hub-id", OWNER, "--file", verify_file]
    )
    out_closed = json.loads(capsys.readouterr().out)
    assert rc_closed == 1
    assert out_closed["found"] is True and out_closed["reservation"]["state"] == "settled"

    # Local audit command exercises the remaining spend CLI dispatch arm and confirms no verify row.
    rc_audit = _cli(["spend", "audit", "--ledger", str(db), "--hub-id", OWNER, "--pool", "pool-a"])
    audit_rows = json.loads(capsys.readouterr().out)
    assert rc_audit == 0 and all(row["kind"] != "verify" for row in audit_rows)


async def test_wire_verify_round_trip_non_grantee_refusal_and_query_exit_parity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Wire verify round-trips, hides from non-grantees, and keeps query exit parity."""
    _granted, spare, trust = _material(tmp_path)
    key_file = tmp_path / "granted.pem"
    home = tmp_path / "spend-e2e"
    home.mkdir(mode=0o700)
    ledger = SpendLedger(home / "ledger.sqlite3", owner_hub_id=OWNER)
    ledger.configure(_pool(hard_bound="30"), now=datetime.now(UTC))

    async with running_hub(_hub(trust, ledger)) as (_hub_ref, uri):
        base = ["spend", "request", "--uri", uri, "--local-id", FOLLOWER, "--timeout", "5"]
        signing = ["--peer-identity-key", str(key_file), "--peer-identity-key-id", IDENTITY_KEY]

        # 1. Granted reserve -> query exits 0 and prints the stored grant.
        rc_res = await asyncio.to_thread(
            _cli,
            [
                *base,
                "reserve",
                "--file",
                _write_json(tmp_path / "r1.json", _reserve(key="k-ok", upper_bound="20")),
                *signing,
            ],
        )
        grant = json.loads(capsys.readouterr().out)
        assert rc_res == 0 and grant["admitted"] is True
        rid = str(grant["reservation_id"])

        q_ok = _write_json(
            tmp_path / "q1.json",
            {
                "pool_id": "pool-a",
                "seat": "PROJ/alice",
                "task": "t1",
                "operation": "call",
                "key": "k-ok",
            },
        )
        rc_q_ok = await asyncio.to_thread(_cli, [*base, "query", "--file", q_ok, *signing])
        q_ok_out = json.loads(capsys.readouterr().out)
        assert rc_q_ok == 0
        assert q_ok_out["found"] is True and q_ok_out["response"]["admitted"] is True

        # 2. Refused reserve (bound exceeded) -> query prints stored refusal AND exits 1!
        rc_ref = await asyncio.to_thread(
            _cli,
            [
                *base,
                "reserve",
                "--file",
                _write_json(tmp_path / "r2.json", _reserve(key="k-refused", upper_bound="25")),
                *signing,
            ],
        )
        ref_out = json.loads(capsys.readouterr().out)
        assert rc_ref == 1 and ref_out["admitted"] is False

        q_ref = _write_json(
            tmp_path / "q2.json",
            {
                "pool_id": "pool-a",
                "seat": "PROJ/alice",
                "task": "t1",
                "operation": "call",
                "key": "k-refused",
            },
        )
        rc_q_ref = await asyncio.to_thread(_cli, [*base, "query", "--file", q_ref, *signing])
        q_ref_out = json.loads(capsys.readouterr().out)
        assert rc_q_ref == 1
        assert q_ref_out["found"] is True and q_ref_out["response"]["admitted"] is False

        # Missing query key -> exits 1.
        q_miss = _write_json(
            tmp_path / "q3.json",
            {
                "pool_id": "pool-a",
                "seat": "PROJ/alice",
                "task": "t1",
                "operation": "call",
                "key": "k-missing",
            },
        )
        rc_q_miss = await asyncio.to_thread(_cli, [*base, "query", "--file", q_miss, *signing])
        assert rc_q_miss == 1 and json.loads(capsys.readouterr().out) == {"found": False}

        # 3. Wire verify round trip: open -> exit 0; non-grantee -> found=False; settled -> exit 1.
        v_doc = {"pool_id": "pool-a", "reservation_id": rid}
        v_file = _write_json(tmp_path / "vf.json", v_doc)
        rc_v_open = await asyncio.to_thread(_cli, [*base, "verify", "--file", v_file, *signing])
        v_open_out = json.loads(capsys.readouterr().out)
        assert rc_v_open == 0
        assert v_open_out["found"] is True and v_open_out["reservation"]["state"] == "open"

        # Non-granted peer gets uniform {"found": False} without reaching the ledger.
        non_grantee = await request_spend(
            "verify", v_doc, uri=uri, local_id=FOLLOWER, signer=spare, timeout=HANG_GUARD_SECONDS
        )
        assert non_grantee == {"found": False}

        # Settle final, then wire verify returns found=True, state=settled, CLI exits 1.
        rc_set = await asyncio.to_thread(
            _cli,
            [
                *base,
                "settle",
                "--file",
                _write_json(
                    tmp_path / "s.json",
                    {
                        "pool_id": "pool-a",
                        "reservation_id": rid,
                        "usage_ref": "u-wire",
                        "amount": "5",
                        "provenance": "billed",
                        "final": True,
                    },
                ),
                *signing,
            ],
        )
        capsys.readouterr()
        assert rc_set == 0

        rc_v_closed = await asyncio.to_thread(_cli, [*base, "verify", "--file", v_file, *signing])
        v_closed_out = json.loads(capsys.readouterr().out)
        assert rc_v_closed == 1
        assert v_closed_out["found"] is True and v_closed_out["reservation"]["state"] == "settled"
