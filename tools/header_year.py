# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — the year in the header of a generated file
"""Give a generated file the year in which its content last changed.

The copyright lines of a file end with the year of its last change. A generator
that writes one fixed year names the wrong one after the turn of the year. One
that writes the present year changes files whose content is the same, so a
comparison of the committed file with a new one fails on the first of January.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime

FIRST_END_YEAR = 2026
"""The end year of the oldest header that a generator of this repository wrote."""


def dated_text(render: Callable[[int], str], existing: str | None, now: datetime) -> str:
    """Return the text of a generated file with the year of its last change.

    Parameters
    ----------
    render : Callable[[int], str]
        Writes the whole text with this end year in the header.
    existing : str | None
        The present text of the file, or ``None`` when there is none.
    now : datetime
        Aware time of the generation; its UTC year counts.

    Returns
    -------
    str
        The present text when the content is the same, else a text of this year.
    """
    year = now.astimezone(UTC).year
    for earlier in range(FIRST_END_YEAR, year):
        if existing == render(earlier):
            return existing
    return render(year)
