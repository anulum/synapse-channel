# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — stated uncertainty of repeated runs, checked against Student's distribution

from __future__ import annotations

import math

import pytest

from synapse_channel.benchmark.uncertainty import (
    COVERAGE_PROBABILITY,
    coverage_factor,
    evaluate_runs,
    uncertainty_to_json,
)

#: The entries of the published table; a gap in it follows the entry before.
_TABLE = (*range(1, 21), 25, 30, 35, 40, 45, 50, 100)


def _confidence(factor: float, degrees: int) -> float:
    """Integrate Student's density from ``-factor`` to ``factor`` with Simpson's rule."""
    scale = math.exp(math.lgamma((degrees + 1) / 2) - math.lgamma(degrees / 2))
    scale /= math.sqrt(degrees * math.pi)

    def density(x: float) -> float:
        return float(scale * (1.0 + x * x / degrees) ** (-(degrees + 1) / 2))

    steps = 4000
    width = factor / steps
    inner = sum((4 if step % 2 else 2) * density(step * width) for step in range(1, steps))
    return 2.0 * width / 3.0 * (density(0.0) + inner + density(factor))


@pytest.mark.parametrize("degrees", _TABLE)
def test_each_factor_gives_the_stated_level_of_confidence(degrees: int) -> None:
    factor = coverage_factor(degrees)
    rounding = 0.0005 if degrees == 100 else 0.005
    assert _confidence(factor - rounding, degrees) <= COVERAGE_PROBABILITY
    assert _confidence(factor + rounding, degrees) >= COVERAGE_PROBABILITY


@pytest.mark.parametrize(("degrees", "entry"), [(21, 20), (24, 20), (29, 25), (99, 50), (999, 100)])
def test_a_gap_in_the_table_takes_the_larger_factor(degrees: int, entry: int) -> None:
    assert coverage_factor(degrees) == coverage_factor(entry)
    assert _confidence(coverage_factor(degrees), degrees) >= COVERAGE_PROBABILITY


@pytest.mark.parametrize("values", [[], [1.0]])
def test_fewer_than_two_runs_state_no_uncertainty(values: list[float]) -> None:
    with pytest.raises(ValueError, match=f"at least two runs, got {len(values)}"):
        evaluate_runs(values)


def test_a_worked_example() -> None:
    # Five runs with the mean 10 and the squared deviations 4 + 1 + 0 + 1 + 4 = 10:
    # s = sqrt(10 / 4), u = s / sqrt(5) = sqrt(0.5), U = 2.78 u.
    evaluated = evaluate_runs([8.0, 9.0, 10.0, 11.0, 12.0])
    assert evaluated.mean == pytest.approx(10.0)
    assert evaluated.standard_uncertainty == pytest.approx(math.sqrt(0.5))
    assert evaluated.expanded_uncertainty == pytest.approx(2.78 * math.sqrt(0.5))
    assert uncertainty_to_json(evaluated) == {
        "standard_uncertainty": evaluated.standard_uncertainty,
        "expanded_uncertainty": evaluated.expanded_uncertainty,
        "coverage_factor": 2.78,
        "coverage_probability": 0.95,
        "degrees_of_freedom": 4,
    }


def test_equal_runs_have_no_spread() -> None:
    evaluated = evaluate_runs([3.0, 3.0, 3.0])
    assert (evaluated.mean, evaluated.expanded_uncertainty) == (3.0, 0.0)
