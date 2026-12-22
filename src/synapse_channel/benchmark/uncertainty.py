# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — stated uncertainty of repeated benchmark runs
"""Uncertainty of a measured value, from the spread of repeated runs.

One run says nothing about how far the next one would land. This module turns
the values of several runs into their mean and a Type A evaluation of its
uncertainty after the *Guide to the Expression of Uncertainty in Measurement*
(JCGM 100:2008, 4.2 and G.3): the standard uncertainty is the standard
deviation of the runs divided by the square root of their number, and the
expanded uncertainty multiplies it by the coverage factor of Student's
distribution for a level of confidence of 95 %.

The evaluation covers what varies between the runs, such as scheduler load. It
says nothing about an effect that is the same in all of them, for example a
slow disk or a CPU governor; the host context of a scorecard names those.
"""

from __future__ import annotations

import math
import statistics
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

COVERAGE_PROBABILITY = 0.95
"""Level of confidence of every expanded uncertainty stated here."""

_COVERAGE_FACTORS = (
    *((1, 12.71), (2, 4.30), (3, 3.18), (4, 2.78), (5, 2.57), (6, 2.45), (7, 2.36)),
    *((8, 2.31), (9, 2.26), (10, 2.23), (11, 2.20), (12, 2.18), (13, 2.16), (14, 2.14)),
    *((15, 2.13), (16, 2.12), (17, 2.11), (18, 2.10), (19, 2.09), (20, 2.09)),
    *((25, 2.06), (30, 2.04), (35, 2.03), (40, 2.02), (45, 2.01), (50, 2.01), (100, 1.984)),
)
"""Degrees of freedom and coverage factor for 95 %, from Table G.2 of the Guide."""


@dataclass(frozen=True)
class RunUncertainty:
    """The mean of one quantity over several runs and its stated uncertainty.

    Attributes
    ----------
    mean : float
        Arithmetic mean of the runs, the best estimate of the quantity.
    standard_uncertainty : float
        Standard deviation of that mean, a Type A evaluation.
    degrees_of_freedom : int
        Number of runs minus one.
    coverage_factor : float
        Factor of Student's distribution for :data:`COVERAGE_PROBABILITY`.
    """

    mean: float
    standard_uncertainty: float
    degrees_of_freedom: int
    coverage_factor: float

    @property
    def expanded_uncertainty(self) -> float:
        """Half-width of the interval around the mean that is stated as ``±``."""
        return self.coverage_factor * self.standard_uncertainty


def coverage_factor(degrees_of_freedom: int) -> float:
    """Return the coverage factor for a level of confidence of 95 %.

    Between two entries of the table the smaller number of degrees of freedom
    is used. Its factor is the larger one, so a gap in the table never makes
    the stated uncertainty smaller.

    Parameters
    ----------
    degrees_of_freedom : int
        Number of runs minus one; at least one.

    Returns
    -------
    float
        The factor by which the standard uncertainty is multiplied.

    Raises
    ------
    ValueError
        When there is no degree of freedom.
    """
    if degrees_of_freedom < 1:
        msg = f"an uncertainty needs at least two runs, got {degrees_of_freedom + 1}"
        raise ValueError(msg)
    entry = bisect_right(_COVERAGE_FACTORS, degrees_of_freedom, key=lambda row: row[0]) - 1
    return _COVERAGE_FACTORS[entry][1]


def evaluate_runs(values: Sequence[float]) -> RunUncertainty:
    """Evaluate the uncertainty of the mean of independent runs.

    Parameters
    ----------
    values : Sequence[float]
        One value of the same quantity from each run. Fewer than two are
        refused by :func:`coverage_factor`.

    Returns
    -------
    RunUncertainty
        The mean and its uncertainty.
    """
    factor = coverage_factor(len(values) - 1)
    return RunUncertainty(
        mean=statistics.fmean(values),
        standard_uncertainty=statistics.stdev(values) / math.sqrt(len(values)),
        degrees_of_freedom=len(values) - 1,
        coverage_factor=factor,
    )


def uncertainty_to_json(evaluated: RunUncertainty) -> dict[str, float | int]:
    """Return the uncertainty of one quantity as a JSON object.

    Parameters
    ----------
    evaluated : RunUncertainty
        The evaluated runs. The mean stands beside the object, not in it.

    Returns
    -------
    dict[str, float | int]
        Standard and expanded uncertainty with everything needed to check them.
    """
    return {
        "standard_uncertainty": evaluated.standard_uncertainty,
        "expanded_uncertainty": evaluated.expanded_uncertainty,
        "coverage_factor": evaluated.coverage_factor,
        "coverage_probability": COVERAGE_PROBABILITY,
        "degrees_of_freedom": evaluated.degrees_of_freedom,
    }
