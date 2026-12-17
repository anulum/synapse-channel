# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — coercion of untrusted numeric fields to bounded int/float
"""Coercion of an untrusted numeric field to a bounded ``int``/``float``.

Two numeric-coercion contracts live in the hub and must not be conflated:

* **Tolerant** — a client-supplied *limit* or *cursor* that should be read
  as leniently as ``int()``/``float()`` do (a numeric string, a truncating float, even a
  ``bool``) and fall back to a caller default when it is unusable. Use
  :func:`safe_int` / :func:`safe_float`.
* **Strict guard field** (:func:`optional_int_field` here, and
  ``finding_coercion._opt_int`` / ``_opt_float``) — a field that must be a genuine finite
  number or count as *absent*, so a stray ``true`` or ``"5"`` is rejected rather than
  coerced. The two contracts stay separate functions by design; a guard field is never
  read with the tolerant helpers directly.

Both contracts reject the non-finite hazard: ``json.loads`` yields ``inf``/``nan`` from the
``Infinity``/``NaN`` tokens, and a JSON integer too large for a double overflows on
``float``. ``int(inf)`` raises ``OverflowError`` and ``int(nan)`` raises ``ValueError``, so
an unguarded conversion of a hostile numeric field would drop the requester's connection.
"""

from __future__ import annotations

import math
from typing import Any, overload

__all__ = ["optional_int_field", "safe_float", "safe_int"]


@overload
def safe_int(
    value: Any,
    *,
    default: int,
    min_value: int | None = ...,
    max_value: int | None = ...,
    allow_bool: bool = ...,
) -> int: ...


@overload
def safe_int(
    value: Any,
    *,
    default: None = ...,
    min_value: int | None = ...,
    max_value: int | None = ...,
    allow_bool: bool = ...,
) -> int | None: ...


def safe_int(
    value: Any,
    *,
    default: int | None = None,
    min_value: int | None = None,
    max_value: int | None = None,
    allow_bool: bool = True,
) -> int | None:
    """Coerce ``value`` to ``int``, or return ``default`` when it cannot be.

    Reads ``value`` as leniently as ``int()`` (a numeric string, a truncating float, and
    by default a ``bool``). Set ``allow_bool=False`` for fields where ``true``/``false``
    must be treated as absent. ``TypeError``/``ValueError`` (non-numeric) and
    ``OverflowError`` (a non-finite float such as a JSON ``1e400`` decoded to ``inf``)
    fall back to ``default``. A successfully coerced result is clamped into
    ``[min_value, max_value]`` when those bounds are given; ``default`` is returned
    unclamped, so pass an in-range default.

    Parameters
    ----------
    value : Any
        The field to coerce.
    default : int | None, default=None
        Returned when ``value`` cannot be coerced. Defaults to ``None``.
    min_value : int | None, default=None
        Inclusive lower clamp of a coerced value; ``None`` for none.
    max_value : int | None, default=None
        Inclusive upper clamp of a coerced value; ``None`` for none.
    allow_bool : bool, default=True
        Whether booleans follow Python's integer coercion. Defaults to ``True``.

    Returns
    -------
    int | None
        The coerced, clamped value, or ``default``.
    """
    if not allow_bool and isinstance(value, bool):
        return default
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if min_value is not None and result < min_value:
        result = min_value
    if max_value is not None and result > max_value:
        result = max_value
    return result


@overload
def safe_float(
    value: Any, *, default: float, finite: bool = ..., allow_bool: bool = ...
) -> float: ...


@overload
def safe_float(
    value: Any, *, default: None = ..., finite: bool = ..., allow_bool: bool = ...
) -> float | None: ...


def safe_float(
    value: Any,
    *,
    default: float | None = None,
    finite: bool = True,
    allow_bool: bool = True,
) -> float | None:
    """Coerce ``value`` to ``float``, or return ``default`` when it cannot be.

    ``TypeError``/``ValueError``/``OverflowError`` (the last from a JSON integer too large
    for a double) fall back to ``default``. Set ``allow_bool=False`` for fields where
    ``true``/``false`` must be treated as absent. When ``finite`` (the default) a
    coerced ``inf``/``nan`` is rejected to ``default`` too, so a non-finite value never
    enters an ordering or window comparison.

    Parameters
    ----------
    value : Any
        The field to coerce.
    default : float | None, default=None
        Returned when ``value`` cannot be coerced (or is non-finite under ``finite``).
    finite : bool, default=True
        Reject a coerced ``inf``/``nan`` to ``default``. Defaults to ``True``.
    allow_bool : bool, default=True
        Whether booleans follow Python's float coercion. Defaults to ``True``.

    Returns
    -------
    float | None
        The coerced value, or ``default``.
    """
    if not allow_bool and isinstance(value, bool):
        return default
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if finite and not math.isfinite(result):
        return default
    return result


def optional_int_field(data: dict[str, Any], key: str) -> int | None:
    """Read an optional integer guard field from a decoded message, or ``None``.

    The strict contract: booleans and non-numeric values are treated as absent so
    a stray ``true`` or a numeric string is never read as a guard value; a
    non-finite float (``inf``/``nan``, which a JSON ``1e400`` decodes to) is
    treated as absent too, since ``int()`` of it raises and would otherwise escape
    the frame handler as an unhandled error.

    Parameters
    ----------
    data : dict[str, Any]
        The decoded message.
    key : str
        The field to read.

    Returns
    -------
    int | None
        The integer value, or ``None`` when the field is absent, not numeric,
        or a non-finite float.
    """
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return safe_int(value, default=None, allow_bool=False)
