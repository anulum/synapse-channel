# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2027 Miroslav Šotek. All rights reserved.
# © Code 2020–2027 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE CHANNEL — read a number of a frame or a document as a finite one
"""Read a number that somebody else wrote, without an exception for a large one.

A JSON integer may have more digits than a float can hold. ``float`` and
``math.isfinite`` raise ``OverflowError`` for it instead of giving an answer, so
a check written with them alone lets one wrong number escape as an exception.

:mod:`synapse_channel.core.numeric_coercion` also turns text into a number and
bounds the result. The functions here take a number as it is or not at all.
"""

from __future__ import annotations

import math


def finite_number(value: object) -> int | float | None:
    """Return ``value`` itself when a finite float can stand for it, else ``None``.

    Use it where the number is compared or kept: an integer above 2**53 may be
    rounded when it becomes a float, and a comparison with a limit then changes.

    Parameters
    ----------
    value : object
        Decoded value of any type. A boolean is not a number here.

    Returns
    -------
    int | float | None
        The unchanged number, or ``None`` for another type, a value that is not
        finite and an integer outside the range of a float.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return value if math.isfinite(value) else None
    except OverflowError:
        return None


def finite_float(value: object) -> float | None:
    """Return ``value`` as a finite float, or ``None`` when it is not one.

    Parameters
    ----------
    value : object
        Decoded value of any type. A boolean is not a number here.

    Returns
    -------
    float | None
        The number, or ``None`` for another type, a value that is not finite and
        an integer outside the range of a float.
    """
    number = finite_number(value)
    return None if number is None else float(number)
