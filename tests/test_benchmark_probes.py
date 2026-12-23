# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — benchmark probe regressions over real surfaces

from __future__ import annotations

import asyncio

import pytest

from cli_e2e_helpers import free_port
from synapse_channel.benchmark.probes import (
    PROBES,
    _connect_ready_agent,
    _MessageWaiter,
    _percentiles_ms,
    combine_runs,
    probe_claim_grant,
    probe_durable_claim_grant,
    probe_encode_lite,
    probe_event_store_append,
    probe_event_store_replay,
    probe_hub_roundtrip,
    probe_state_deepcopy,
    run_probes,
)


def test_event_store_append_measures_durable_writes() -> None:
    result = probe_event_store_append(5)
    assert result.name == "event-store-append"
    assert result.iterations == 5
    assert result.duration_seconds > 0
    assert result.metrics["events_per_second"] > 0
    assert result.metrics["p95_ms"] >= result.metrics["p50_ms"] > 0


def test_event_store_replay_rebuilds_every_live_claim() -> None:
    result = probe_event_store_replay(7)
    assert result.metrics["live_claims_rebuilt"] == 7.0
    assert result.metrics["events_per_second"] > 0


def test_encode_lite_reports_a_real_byte_reduction() -> None:
    result = probe_encode_lite(10)
    assert 0 < result.metrics["lite_bytes"] < result.metrics["raw_bytes"]
    assert 0 < result.metrics["lite_to_raw_ratio"] < 1
    assert result.metrics["extension_fields_preserved"] == 10.0
    assert result.metrics["messages_per_second"] > 0


def test_hub_roundtrip_exercises_a_real_websocket() -> None:
    result = probe_hub_roundtrip(3)
    assert result.iterations == 3
    assert result.metrics["roundtrips_per_second"] > 0
    assert result.metrics["p50_ms"] > 0


def test_claim_grant_round_trips_the_coordination_core() -> None:
    result = probe_claim_grant(3)
    assert result.iterations == 3
    assert result.metrics["claims_per_second"] > 0
    assert result.metrics["p95_ms"] >= result.metrics["p50_ms"] > 0


def test_durable_claim_grant_measures_scheduler_lag() -> None:
    result = probe_durable_claim_grant(3)
    assert result.name == "durable-claim-grant"
    assert result.iterations == 3
    assert result.metrics["claims_per_second"] > 0
    assert result.metrics["p95_ms"] >= result.metrics["p50_ms"] > 0
    assert result.metrics["event_loop_lag_p95_ms"] >= 0
    assert result.metrics["event_loop_lag_max_ms"] >= result.metrics["event_loop_lag_p95_ms"]


def test_state_deepcopy_measures_copy_on_write_cost() -> None:
    result = probe_state_deepcopy(5)
    assert result.name == "state-deepcopy"
    assert result.iterations == 5
    assert result.metrics["copies_per_second"] > 0
    assert result.metrics["p95_ms"] >= result.metrics["p50_ms"] > 0
    # the seeded busy fleet must actually populate the state that is copied
    assert result.metrics["live_claims"] == 250.0


def test_run_probes_preserves_order_and_applies_overrides() -> None:
    results = run_probes(["encode-lite", "event-store-append"], iterations=4)
    assert [result.name for result in results] == ["encode-lite", "event-store-append"]
    assert all(result.iterations == 4 for result in results)


def test_run_probes_uses_registry_defaults_without_override() -> None:
    (result,) = run_probes(["encode-lite"])
    assert result.iterations == PROBES["encode-lite"][0]


def test_run_probes_refuses_unknown_names_and_bad_iterations() -> None:
    with pytest.raises(ValueError, match="unknown probe"):
        run_probes(["nonesuch"])
    with pytest.raises(ValueError, match="iterations must be positive"):
        run_probes(["encode-lite"], iterations=0)


def test_several_runs_repeat_the_list_and_state_an_uncertainty() -> None:
    results = run_probes(["encode-lite", "event-store-append"], iterations=4, runs=3)
    assert [result.name for result in results] == ["encode-lite", "event-store-append"]
    for result in results:
        assert (result.iterations, result.runs) == (4, 3)
        assert set(result.uncertainty) == set(result.metrics)
        assert all(value.degrees_of_freedom == 2 for value in result.uncertainty.values())
        assert result.metrics == {name: v.mean for name, v in result.uncertainty.items()}
        assert result.duration_seconds > 0.0
    assert results[0].uncertainty["messages_per_second"].standard_uncertainty > 0.0


def test_one_run_is_returned_unchanged() -> None:
    (measured,) = run_probes(["encode-lite"], iterations=4)
    assert (measured.runs, measured.uncertainty) == (1, {})
    assert combine_runs([measured]) is measured


@pytest.mark.parametrize("runs", [0, -1])
def test_a_count_of_runs_below_one_is_refused(runs: int) -> None:
    with pytest.raises(ValueError, match=f"runs must be positive, got {runs}"):
        run_probes(["encode-lite"], iterations=1, runs=runs)


def test_percentiles_of_a_single_sample_collapse() -> None:
    metrics = _percentiles_ms([0.002])
    assert metrics["p50_ms"] == pytest.approx(2.0)
    assert metrics["p95_ms"] == pytest.approx(2.0)


def test_connect_ready_agent_times_out_without_a_hub() -> None:
    async def attempt() -> None:
        await _connect_ready_agent(_MessageWaiter(), free_port(), attempts=1)

    with pytest.raises(TimeoutError, match="did not receive the hub welcome"):
        asyncio.run(attempt())
