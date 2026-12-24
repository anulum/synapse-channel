# SPDX-License-Identifier: AGPL-3.0-or-later
# Commercial license available
# © Concepts 1996–2026 Miroslav Šotek. All rights reserved.
# © Code 2020–2026 Miroslav Šotek. All rights reserved.
# ORCID: 0009-0009-3560-0851
# Contact: www.anulum.li | protoscience@anulum.li
# SYNAPSE_CHANNEL — tests of the year in the header of a generated file
"""A generated file names the year in which its content last changed."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from tools.check_structure_budget import parse_ledger, render_ledger
from tools.header_year import dated_text

LAST = datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)
FIRST = datetime(2027, 1, 1, tzinfo=UTC)
WEST = datetime(2026, 12, 31, 19, tzinfo=timezone(timedelta(hours=-5)))
EAST = datetime(2027, 1, 1, 0, 59, 59, tzinfo=timezone(timedelta(hours=1)))
LATER = datetime(2029, 6, 1, tzinfo=UTC)


def _text(content: str) -> Callable[[int], str]:
    """Return the renderer of a small file with ``content``."""
    return lambda year: f"© Code 2020–{year} Miroslav Šotek\n{content}\n"


@pytest.mark.parametrize("existing", [None, "", _text("another")(2026), _text("same")(2025)])
def test_a_new_or_changed_file_names_the_utc_year_of_the_change(existing: str | None) -> None:
    """The year turns at midnight in UTC, wherever the machine stands."""
    render = _text("same")
    years = [2026, 2026, 2027, 2027, 2029]
    for now, year in zip((LAST, EAST, FIRST, WEST, LATER), years, strict=True):
        assert dated_text(render, existing, now) == render(year)


@pytest.mark.parametrize("year", [2026, 2027])
def test_a_file_with_the_same_content_keeps_its_year(year: int) -> None:
    """A new run in a later year writes the committed bytes again."""
    render = _text("same")
    assert dated_text(render, render(year), LATER) == render(year)


def test_the_ledger_of_the_structure_budget_keeps_its_year() -> None:
    """The real renderer writes one year into both lines and nowhere else."""
    committed = Path(__file__).resolve().parents[1] / "tools" / "structure_budget.toml"
    ledger = parse_ledger(committed.read_text(encoding="utf-8"))

    def render(year: int) -> str:
        return render_ledger(ledger, year)

    assert render(2027) == render(2026).replace("–2026 Miroslav", "–2027 Miroslav")
    assert render(2026).count("–2026 Miroslav") == 2
    assert dated_text(render, render(2026), FIRST) == render(2026)
    assert dated_text(render, render(2026) + "# changed\n", FIRST) == render(2027)
