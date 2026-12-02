# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — the hub serves the counts of spend refusals that write nothing
"""A pool owner counts the requests it refuses without writing, and the hub serves the totals.

- invented pools, ungranted callers, foreign settlements and calls to a non-owner count, under four
  fixed reasons;
- the ledger file, its rows and its checkpoint do not change;
- one warning line per reason, not one per request;
- the totals appear in ``/metrics`` and ``/health`` only when the hub owns a ledger.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

import pytest

from synapse_channel.core.hub import SynapseHub
from synapse_channel.core.metrics import collect_hub_metrics, health_snapshot, render_prometheus
from synapse_channel.core.spend_ledger import NOT_ADMITTED, SpendLedger
from test_spend_fencing_and_isolation import _rows
from test_spend_ledger import PEER, T0, _config, _ledger, _request, _settle

REFUSED = {"admitted": False, "reason": NOT_ADMITTED}
LINE = "spend requests refused without a record"


def _lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [record.getMessage() for record in caplog.records if LINE in record.getMessage()]


def _file_bytes(ledger: SpendLedger) -> tuple[str, int]:
    wal = Path(f"{ledger.path}-wal")
    digest = hashlib.sha256(ledger.path.read_bytes()).hexdigest()
    return digest, wal.stat().st_size if wal.exists() else 0


def test_the_ledger_counts_what_it_refuses_without_writing_and_nothing_else(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Invented pools, ungranted callers and foreign settlements count; the file stays as it was."""
    caplog.set_level(logging.WARNING, logger="synapse.hub")
    ledger = _ledger(tmp_path)
    ledger.configure(
        _config(pool_id="pool-b", grantees=[{"hub": "hub-b", "project": "PROJ"}]), now=T0
    )
    held = ledger.reserve("hub-b", _request(pool_id="pool-b"), now=T0)
    granted = ledger.reserve(PEER, _request(), now=T0)
    assert ledger.reserve(PEER, _request(key="k-unit", unit="EUR"), now=T0) == REFUSED  # audited
    assert ledger.reserve(PEER, _request(), now=T0) == granted  # a stored answer replays
    elsewhere = {"owner_hub_id": "hub-elsewhere", "cause": "owned elsewhere"}
    ledger.configure(_config(pool_id="pool-c", **elsewhere), now=T0)
    ledger.configure(_config(pool_id="pool-d"), now=T0)
    moved = ledger.reserve(PEER, _request(pool_id="pool-d", key="k-moved"), now=T0)
    ledger.configure(_config(pool_id="pool-d", epoch=2, **elsewhere), now=T0)
    checkpoint = ledger.checkpoint("pool-b")  # truncates the WAL
    rows, before = _rows(ledger), _file_bytes(ledger)

    for index in range(120):
        request = _request(pool_id=f"pool-invented-{index}", key=f"k{index}")
        assert ledger.reserve(PEER, request, now=T0) == REFUSED
    for caller, request in (
        (PEER, _request(pool_id="pool-b", key="probe-b")),
        (PEER, _request(project="OTHER", key="probe-project")),
        ("hub-stranger", _request(key="probe-stranger")),
    ):
        assert ledger.reserve(caller, request, now=T0) == REFUSED
    refused = {"settled": False, "reason": NOT_ADMITTED}
    held_id = str(held["reservation_id"])
    assert ledger.settle(PEER, _settle(held_id, pool_id="pool-b"), now=T0) == refused
    assert ledger.settle(PEER, _settle("rsv-invented"), now=T0) == refused
    assert ledger.settle(PEER, _settle(held_id, pool_id="pool-gone"), now=T0) == refused
    assert ledger.reserve(PEER, _request(pool_id="pool-c", key="probe-c"), now=T0) == REFUSED
    moved_id = str(moved["reservation_id"])
    assert ledger.settle(PEER, _settle(moved_id, pool_id="pool-d"), now=T0) == refused

    assert ledger.reserve(PEER, {"pool_id": "pool-invented-malformed"}, now=T0) == REFUSED
    assert ledger.settle(PEER, {"pool_id": "pool-b"}, now=T0) == refused  # malformed: not counted
    assert ledger.unrecorded_refusals() == {
        "unknown_pool": 121,
        "caller_not_granted": 3,
        "foreign_reservation": 2,
        "not_owner": 2,
    }
    assert _file_bytes(ledger) == before
    assert _rows(ledger) == rows
    assert ledger.checkpoint("pool-b") == checkpoint
    assert SpendLedger(ledger.path, owner_hub_id=ledger.owner_hub_id).unrecorded_refusals() == {
        "unknown_pool": 0,
        "caller_not_granted": 0,
        "foreign_reservation": 0,
        "not_owner": 0,
    }
    assert sorted(line.split(" for ")[1].split(" since")[0] for line in _lines(caplog)) == [
        "caller_not_granted",
        "foreign_reservation",
        "not_owner",
        "unknown_pool",
    ]


def test_the_hub_serves_the_totals_only_when_it_owns_a_spend_ledger(tmp_path: Path) -> None:
    """``/metrics`` gets one counter per reason and ``/health`` the same totals."""
    from prometheus_client.parser import text_string_to_metric_families

    bare = SynapseHub()
    assert not any("spend_unrecorded" in metric.name for metric in collect_hub_metrics(bare))
    assert "spend_unrecorded_refusals" not in health_snapshot(bare)

    ledger = _ledger(tmp_path)
    ledger.reserve(PEER, _request(pool_id="pool-z"), now=T0)
    ledger.reserve("hub-stranger", _request(), now=T0)
    ledger.reserve("hub-stranger", _request(key="k2"), now=T0)
    hub = SynapseHub(spend_ledger=ledger)
    metrics = {metric.name: metric for metric in collect_hub_metrics(hub)}
    assert {name: metrics[name].value for name in metrics if "spend_unrecorded" in name} == {
        "synapse_spend_unrecorded_unknown_pool_total": 1,
        "synapse_spend_unrecorded_caller_not_granted_total": 2,
        "synapse_spend_unrecorded_foreign_reservation_total": 0,
        "synapse_spend_unrecorded_not_owner_total": 0,
    }
    assert {metrics[name].metric_type for name in metrics if "spend_unrecorded" in name} == {
        "counter"
    }
    assert health_snapshot(hub)["spend_unrecorded_refusals"] == {
        "unknown_pool": 1,
        "caller_not_granted": 2,
        "foreign_reservation": 0,
        "not_owner": 0,
    }
    families = {
        family.name: family
        for family in text_string_to_metric_families(render_prometheus(collect_hub_metrics(hub)))
    }
    family = families["synapse_spend_unrecorded_caller_not_granted"]
    assert family.type == "counter"
    assert [sample.value for sample in family.samples if sample.name.endswith("_total")] == [2.0]
