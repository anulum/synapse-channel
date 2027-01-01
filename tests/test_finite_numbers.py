# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — numbers of a document that are no finite float
"""A number that a float cannot hold is answered, not raised."""

from __future__ import annotations

import json
import sys

import pytest

from synapse_channel.core.finite_numbers import finite_float, finite_number


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("0", 0.0),
        ("-7", -7.0),
        ("2.5", 2.5),
        (str(int(sys.float_info.max)), sys.float_info.max),
        (str(2**1024), None),
        ("-1" + "0" * 400, None),
        ("1e999", None),
        ("NaN", None),
        ("true", None),
        ("null", None),
        ('"1"', None),
        ("[1]", None),
    ],
)
def test_a_decoded_value_is_a_finite_float_or_nothing(text: str, number: float | None) -> None:
    """Every value that JSON can carry gets an answer, also an integer beyond a float."""
    value = json.loads(text)
    result = finite_float(value)
    assert result == number
    assert result is None or type(result) is float
    assert finite_number(value) is (None if number is None else value)


def test_a_number_above_the_exact_integers_of_a_float_is_kept_unrounded() -> None:
    """A comparison needs the number that was written, not its nearest float."""
    written = 2**53 + 1
    assert finite_float(written) == 2**53
    assert finite_number(written) == written
